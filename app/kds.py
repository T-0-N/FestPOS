"""Küchen- und Bar-Monitor (F5): offene Bestellungen einer Station (Drucker) am Bildschirm, «Fertig» antippen; eine
Abholanzeige zeigt die fertigen Nummern für die Gäste.

Zusätzlich zu den Bons – fällt der Bildschirm aus, läuft die Küche mit Papier weiter. Seite kds.html?station=<Drucker>
(Monitor) bzw. kds.html?station=<Drucker>&ansicht=abholen (Abholnummern). Sehen dürfen wie bei der Statusanzeige: der
Bildschirm am Pi, Handhelds/Tablets mit Gerätezertifikat und die angemeldete Verwaltung; «Fertig» ebenso (Verwaltung
mit dem Recht «Druckaufträge»). Gespeichert in kds_done (Bestellung, Station, Zeit, wer) – nur der Zustand am Monitor,
die Bestellung selbst ändert sich nicht.

Gezeigt werden Bestellungen der letzten WINDOW_H Stunden mit Positionen für diese Station (nach Storno noch übrig),
die noch nicht fertig sind; Übungsbestellungen nur, wenn sie gedruckt werden («TEST»).
"""
from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import auth, i18n, ledger_base as lb
from .core import current_user, db, rt
from .status import _device_viewer, status_access
from .store import Store, now_iso

router = APIRouter()
WINDOW_H = 12
READY_MIN = 15                      # Abholanzeige: fertig seit höchstens so vielen Minuten
MAX_TICKETS = 60


def _since(hours: float) -> str:
    return (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S")


def stations(store: Store) -> list[dict]:
    return store.query("SELECT id, name FROM printers WHERE enabled=1 ORDER BY id")


def board(store: Store, station: int) -> dict:
    st = store.query_one("SELECT id, name FROM printers WHERE id=?", (station,))
    if not st:
        raise HTTPException(404, i18n.t("err.kds.station"))
    test_print = store.setting("test_print", "0") == "1"
    since = _since(WINDOW_H)
    items = store.query(
        "SELECT i.id, i.order_id, i.qty, i.name, i.options, i.note, i.delivery, i.line_no, o.table_label, o.created_at, "
        "o.test, o.device, o.device_cert, COALESCE((SELECT SUM(ci.qty) FROM cancellation_items ci WHERE ci.item_id=i.id), 0) "
        "AS gone FROM order_items i JOIN orders o ON o.id=i.order_id WHERE i.printer_id=? AND o.created_at>=? "
        "AND o.no_print=0 AND (o.test=0 OR ?) AND NOT EXISTS (SELECT 1 FROM kds_done d WHERE d.order_id=o.id "
        "AND d.station_id=?) ORDER BY o.id, i.line_no", (station, since, int(test_print), station))
    tickets: dict[int, dict] = {}
    for it in items:
        left = int(it["qty"]) - int(it["gone"] or 0)
        if left <= 0:
            continue
        t = tickets.setdefault(it["order_id"], {"order_id": it["order_id"], "table": it["table_label"],
                                                "at": it["created_at"], "test": bool(it["test"]), "items": [],
                                                "by": lb.device_label(it["device_cert"], it["device"])})
        t["items"].append({"qty": left, "name": it["name"], "options": it["options"], "note": it["note"],
                           "delivery": it["delivery"]})
    # Abholanzeige: gleiche Regeln wie die Karten (keine Übung ohne Testdruck, nichts Nachgebuchtes, nur diese Station)
    ready = store.query("SELECT d.order_id, d.done_at, o.table_label FROM kds_done d JOIN orders o ON o.id=d.order_id "
                        "WHERE d.station_id=? AND d.done_at>=? AND o.no_print=0 AND (o.test=0 OR ?) "
                        "AND EXISTS (SELECT 1 FROM order_items i WHERE i.order_id=o.id AND i.printer_id=d.station_id AND i.qty > "
                        "COALESCE((SELECT SUM(ci.qty) FROM cancellation_items ci WHERE ci.item_id=i.id), 0)) "
                        "ORDER BY d.done_at DESC LIMIT 30", (station, _since(READY_MIN / 60), int(test_print)))
    return {"station": st, "stations": stations(store), "tickets": list(tickets.values())[:MAX_TICKETS],
            "more": max(0, len(tickets) - MAX_TICKETS), "ready": ready, "server_time": now_iso()}


def _may_mark(request: Request) -> str:
    """Wer «Fertig» antippen darf -> Name fürs Protokoll. Gerät mit Zertifikat, Bildschirm am Pi oder Verwaltung (jobs)."""
    if not request.headers.get("authorization") and _device_viewer(request):
        from . import devices
        info = devices.client_cert(request) or {}
        return f"device:{info.get('name') or '?'}"
    status_access(request)                                  # Pi selbst oder angemeldet (sonst 401)
    u = current_user(request)
    if u is None:
        return "pi"
    if not auth.has(u, "jobs"):
        raise HTTPException(403, i18n.t("err.kds.forbidden"))
    return u.get("name") or "?"


@router.get("/api/kds", dependencies=[Depends(status_access)])
async def kds_board(station: int = Query(ge=1)):
    return await db(board, rt.store, station)


@router.get("/api/kds/stations", dependencies=[Depends(status_access)])
async def kds_stations():
    return {"stations": await db(stations, rt.store)}


class DoneIn(BaseModel):
    order_id: int = Field(ge=1, le=2**31 - 1)
    station: int = Field(ge=1, le=2**31 - 1)


@router.post("/api/kds/done")
async def kds_done(d: DoneIn, request: Request):
    who = _may_mark(request)

    def run():
        if not rt.store.query_one("SELECT id FROM orders WHERE id=?", (d.order_id,)):
            raise HTTPException(404, i18n.t("err.kds.order"))
        if not rt.store.query_one("SELECT 1 FROM order_items WHERE order_id=? AND printer_id=? LIMIT 1",
                                  (d.order_id, d.station)):     # nur Stationen, an die diese Bestellung geht
            raise HTTPException(404, i18n.t("err.kds.station"))
        rt.store.execute("INSERT OR IGNORE INTO kds_done(order_id, station_id, done_at, by_who) VALUES (?,?,?,?)",
                         (d.order_id, d.station, now_iso(), who[:80]))
    await db(run)
    return {"ok": True}


@router.post("/api/kds/undo")
async def kds_undo(d: DoneIn, request: Request):
    _may_mark(request)
    res = await db(rt.store.execute, "DELETE FROM kds_done WHERE order_id=? AND station_id=?", (d.order_id, d.station))
    if not res.rows_affected:
        raise HTTPException(404, i18n.t("err.kds.order"))
    return {"ok": True}
