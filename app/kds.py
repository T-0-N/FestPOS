"""Küchen- und Bar-Monitor (F5): offene Bestellungen einer Station (Drucker) am Bildschirm, «Fertig» antippen; eine
Abholanzeige zeigt die fertigen Nummern für die Gäste.

Zusätzlich zu den Bons – fällt der Bildschirm aus, läuft die Küche mit Papier weiter. Seite kds.html?station=<Drucker>
(Monitor) bzw. kds.html?station=<Drucker>&ansicht=abholen (Abholnummern). Sehen dürfen wie bei der Statusanzeige: der
Bildschirm am Pi, Handhelds/Tablets mit Gerätezertifikat und die angemeldete Verwaltung; «Fertig» ebenso (Verwaltung
mit dem Recht «Druckaufträge»). Gespeichert in kds_done (Bestellung, Station, Zeit, wer) – nur der Zustand am Monitor,
die Bestellung selbst ändert sich nicht.

Gezeigt werden Bestellungen der letzten WINDOW_H Stunden mit Positionen für diese Station (nach Storno noch übrig),
die noch nicht fertig sind; Übungsbestellungen nur, wenn sie gedruckt werden («TEST»).

T65: Einstellungen pro Station (kds_config: Grenzen orange/rot, Tisch auf der Abholanzeige), einzelne Positionen
abhaken (kds_item_done, nur Anzeige), Hinweis, wenn die Bons der Station gerade an einen anderen Drucker gehen
(umgeleitet), offene Mengen pro Produkt (summary) und die Lieferzeitpunkte für den Filter. Zeit bis «Fertig» pro
Station steht im Tagesabschluss (period_stats) für die Auswertung der Saison.

T65 E4: Station «nur Monitor» (printers.monitor_only): Bons gehen nur auf Papier, wenn kein Monitor der Station offen
ist (kds_seen, höchstens alle SEEN_WRITE_S Sekunden geschrieben) – dann an den Ersatzdrucker (print_service).
T65 E11: «Meldung ans Handheld» pro Station: «Fertig» meldet dem Handheld, das bestellt hat, «Tisch 7 fertig»
(ready_for, über die Statuszeile der App).
"""
from __future__ import annotations

import json
import time
from collections import Counter
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import auth, i18n, ledger_base as lb
from .core import LOCAL_HOSTS, admin, current_user, db, rt
from .status import _device_viewer, status_access
from .store import Store, now_iso

router = APIRouter()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
WINDOW_H = 12
READY_MIN = 15                      # Abholanzeige: fertig seit höchstens so vielen Minuten
MAX_TICKETS = 60
REROUTE_MIN = 30                    # Hinweis «umgeleitet»: Bons dieser Station in den letzten so vielen Minuten
CONFIG_KEY = "kds_config"           # {"<Station>": {"warn": 10, "late": 20, "pickup_table": true}}
DEFAULTS = {"warn": 10, "late": 20, "pickup_table": True, "notify": False}
SEEN_WRITE_S = 15                   # E4: «Monitor offen» höchstens so oft in die Datenbank schreiben
ALIVE_S = 45                        # E4: so lange gilt ein Monitor nach der letzten Abfrage als offen
READY_NOTIFY_MIN = 10               # E11: Meldung «fertig» so lange an das Handheld
_seen_written: dict[int, float] = {}


def _configs(store: Store) -> dict:
    try:
        d = json.loads(store.setting(CONFIG_KEY, "{}") or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def config(store: Store, station: int) -> dict:
    """Einstellungen einer Station (Monitor): Grenzen orange/rot in Minuten, Tisch auf der Abholanzeige."""
    c = dict(DEFAULTS)
    got = _configs(store).get(str(station))
    if isinstance(got, dict):
        c.update({k: got[k] for k in DEFAULTS if k in got})
    return c


def _since(hours: float) -> str:
    return (datetime.now() - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S")


def stations(store: Store) -> list[dict]:
    return store.query("SELECT id, name FROM printers WHERE enabled=1 ORDER BY id")


def note_seen(store: Store, station: int) -> None:
    """E4: Monitor dieser Station ist offen (Abfrage der Karten). Gedrosselt, damit nicht jede Abfrage schreibt."""
    now = time.monotonic()
    if now - _seen_written.get(station, -1e9) < SEEN_WRITE_S:
        return
    _seen_written[station] = now
    store.execute("INSERT INTO kds_seen(station_id, seen_at) VALUES (?,?) ON CONFLICT(station_id) DO UPDATE "
                  "SET seen_at=excluded.seen_at", (station, now_iso()))


def is_monitor(request: Request) -> bool:
    """R29: Zählt diese Abfrage als offener Monitor? Nur der Bildschirm am Pi und Geräte mit Gerätezertifikat ohne
    Anmeldung (Tablet in der Küche) – nicht die Verwaltung, die eine Station kurz ansieht."""
    if request.headers.get("authorization"):              # angemeldet (auch am Pi): Verwaltung, kein Monitor
        return False
    if request.client and request.client.host in LOCAL_HOSTS:
        return True
    return _device_viewer(request)


def monitor_alive(store: Store, station: int) -> bool:
    """E4: Hat ein Monitor dieser Station in den letzten ALIVE_S Sekunden abgefragt?"""
    since = (datetime.now() - timedelta(seconds=ALIVE_S)).strftime("%Y-%m-%dT%H:%M:%S")
    return bool(store.scalar("SELECT 1 FROM kds_seen WHERE station_id=? AND seen_at>=?", (station, since)))


def ready_for(store: Store, cert_name: str | None) -> list[dict]:
    """E11: Bestellungen dieses Handhelds, die an einer Station mit «Meldung ans Handheld» in den letzten
    READY_NOTIFY_MIN Minuten fertig wurden -> [{id, table, pickup, counter, station}]. Ohne solche Station: keine Abfrage."""
    if not cert_name:
        return []
    on = [int(k) for k, v in _configs(store).items() if str(k).isdigit() and isinstance(v, dict) and v.get("notify")]
    if not on:
        return []
    rows = store.query(
        f"SELECT d.order_id, d.station_id, {lb.TABLE_SQL} AS table_label, o.pickup_no, o.counter, p.name "
        "FROM kds_done d JOIN orders o ON o.id=d.order_id "
        f"JOIN printers p ON p.id=d.station_id WHERE o.device_cert=? AND d.done_at>=? "
        f"AND d.station_id IN ({','.join('?' * len(on))}) ORDER BY d.done_at", (cert_name, _since(READY_NOTIFY_MIN / 60), *on))
    return [{"id": f"{r['order_id']}:{r['station_id']}", "table": r["table_label"], "pickup": r["pickup_no"],
             "counter": bool(r["counter"]), "station": r["name"]} for r in rows]


def _rerouted(store: Store, station: int) -> list[str]:
    """Drucker, auf die Bons dieser Station in den letzten REROUTE_MIN Minuten umgeleitet wurden (T65 E1). Die Karten
    bleiben an der Station (gekocht wird weiter dort) – der Monitor sagt nur, wo das Papier herauskommt."""
    return [r["name"] for r in store.query(
        "SELECT DISTINCT p.name FROM print_jobs j JOIN printers p ON p.id=j.printer_id WHERE j.station_id=? "
        "AND j.printer_id<>j.station_id AND j.created_at>=? ORDER BY p.name", (station, _since(REROUTE_MIN / 60)))]


def board(store: Store, station: int) -> dict:
    st = store.query_one("SELECT id, name FROM printers WHERE id=?", (station,))
    if not st:
        raise HTTPException(404, i18n.t("err.kds.station"))
    test_print = store.setting("test_print", "0") == "1"
    since = _since(WINDOW_H)
    items = store.query(
        f"SELECT i.id, i.order_id, i.qty, i.name, i.options, i.note, i.delivery, i.line_no, {lb.TABLE_SQL} AS table_label, "
        "o.pickup_no, o.counter, o.created_at, "
        "o.test, o.device, o.device_cert, COALESCE((SELECT SUM(ci.qty) FROM cancellation_items ci WHERE ci.item_id=i.id), 0) "
        "AS gone, EXISTS (SELECT 1 FROM kds_item_done x WHERE x.item_id=i.id) AS ok "
        "FROM order_items i JOIN orders o ON o.id=i.order_id WHERE i.printer_id=? AND o.created_at>=? "
        "AND o.no_print=0 AND (o.test=0 OR ?) AND NOT EXISTS (SELECT 1 FROM kds_done d WHERE d.order_id=o.id "
        "AND d.station_id=?) ORDER BY o.id, i.line_no", (station, since, int(test_print), station))
    tickets: dict[int, dict] = {}
    summary: Counter = Counter()
    for it in items:
        left = int(it["qty"]) - int(it["gone"] or 0)
        if left <= 0:
            continue
        t = tickets.setdefault(it["order_id"], {"order_id": it["order_id"], "table": it["table_label"],
                                                "pickup": it["pickup_no"],          # Mitnehmen (T52): Abholnummer
                                                "counter": bool(it["counter"]),     # Theke, vor Ort (T66)
                                                "at": it["created_at"], "test": bool(it["test"]), "items": [],
                                                "by": lb.device_label(it["device_cert"], it["device"])})
        t["items"].append({"id": it["id"], "qty": left, "name": it["name"], "options": it["options"], "note": it["note"],
                           "delivery": it["delivery"], "ok": bool(it["ok"])})
        if not it["ok"]:                                 # E8: offene Mengen pro Produkt (abgehakte zählen nicht)
            summary[it["name"]] += left
    # Abholanzeige: gleiche Regeln wie die Karten (keine Übung ohne Testdruck, nichts Nachgebuchtes, nur diese Station)
    ready = store.query(f"SELECT d.order_id, d.done_at, {lb.TABLE_SQL} AS table_label, o.pickup_no, o.counter "
                        "FROM kds_done d JOIN orders o ON o.id=d.order_id "
                        "WHERE d.station_id=? AND d.done_at>=? AND o.no_print=0 AND (o.test=0 OR ?) "
                        "AND EXISTS (SELECT 1 FROM order_items i WHERE i.order_id=o.id AND i.printer_id=d.station_id AND i.qty > "
                        "COALESCE((SELECT SUM(ci.qty) FROM cancellation_items ci WHERE ci.item_id=i.id), 0)) "
                        "ORDER BY d.done_at DESC LIMIT 30", (station, _since(READY_MIN / 60), int(test_print)))
    from .orders import delivery_times
    return {"station": st, "stations": stations(store), "tickets": list(tickets.values())[:MAX_TICKETS],
            "more": max(0, len(tickets) - MAX_TICKETS), "ready": ready, "server_time": now_iso(),
            "config": config(store, station), "rerouted": _rerouted(store, station), "times": delivery_times(store),
            "summary": [{"name": n, "qty": q} for n, q in sorted(summary.items(), key=lambda x: (-x[1], x[0].lower()))]}


def period_stats(store: Store, order_ids: list[int]) -> dict:
    """Zeit von der Bestellung bis «Fertig» pro Station (T65 E10) – für den Tagesabschluss und die Saison-Auswertung.
    -> {Stationsname: {n, sum_s, max_s, by_hour: {«18»: {n, sum_s, max_s}}}}; nur Bestellungen dieses Abschlusses, Übungen zählen nicht."""
    out: dict[str, dict] = {}
    for part in range(0, len(order_ids), 500):
        ids = order_ids[part:part + 500]
        rows = store.query(
            f"SELECT p.name, o.created_at, d.done_at FROM kds_done d JOIN orders o ON o.id=d.order_id "
            f"JOIN printers p ON p.id=d.station_id WHERE o.test=0 AND d.order_id IN ({','.join('?' * len(ids))})", tuple(ids))
        for r in rows:
            try:
                secs = int((datetime.fromisoformat(r["done_at"][:19]) - datetime.fromisoformat(r["created_at"][:19])).total_seconds())
            except ValueError:
                continue
            secs = max(0, secs)
            e = out.setdefault(r["name"], {"n": 0, "sum_s": 0, "max_s": 0, "by_hour": {}})
            e["n"] += 1
            e["sum_s"] += secs
            e["max_s"] = max(e["max_s"], secs)
            h = e["by_hour"].setdefault(str(r["created_at"])[11:13], {"n": 0, "sum_s": 0, "max_s": 0})
            h["n"] += 1
            h["sum_s"] += secs
            h["max_s"] = max(h["max_s"], secs)
    return dict(sorted(out.items()))


def screen(store: Store, request: Request) -> str:
    """Was der Bildschirm dieses Pi zeigen soll (T65 E2) – nur für den Pi selbst, sonst leer."""
    if not (request.client and request.client.host in LOCAL_HOSTS):
        return ""
    from . import display
    return display.view()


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
async def kds_board(request: Request, station: int = Query(ge=1), ansicht: str = Query("", max_length=12)):
    def run():
        out = board(rt.store, station)
        if ansicht != "abholen" and is_monitor(request):  # E4: Monitor (nicht Abholanzeige, nicht Verwaltung)
            note_seen(rt.store, station)
        out["screen"] = screen(rt.store, request)
        return out
    return await db(run)


@router.get("/api/kds/stations", dependencies=[Depends(status_access)])
async def kds_stations():
    return {"stations": await db(stations, rt.store)}


class DoneIn(BaseModel):
    order_id: int = Field(ge=1, le=2**31 - 1)
    station: int = Field(ge=1, le=2**31 - 1)


@router.post("/api/kds/done")
async def kds_done(d: DoneIn, request: Request):
    who = await db(_may_mark, request)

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
    await db(_may_mark, request)
    res = await db(rt.store.execute, "DELETE FROM kds_done WHERE order_id=? AND station_id=?", (d.order_id, d.station))
    if not res.rows_affected:
        raise HTTPException(404, i18n.t("err.kds.order"))
    return {"ok": True}


class ItemIn(BaseModel):
    item_id: int = Field(ge=1, le=2**31 - 1)
    station: int = Field(ge=1, le=2**31 - 1)
    ok: bool = True


@router.post("/api/kds/item")
async def kds_item(d: ItemIn, request: Request):
    """Eine Position abhaken bzw. wieder offen (T65 E6) – nur am Monitor, die Bestellung ändert sich nicht."""
    who = await db(_may_mark, request)

    def run():
        if not rt.store.query_one("SELECT 1 FROM order_items WHERE id=? AND printer_id=?", (d.item_id, d.station)):
            raise HTTPException(404, i18n.t("err.kds.order"))
        if d.ok:
            rt.store.execute("INSERT OR IGNORE INTO kds_item_done(item_id, station_id, done_at, by_who) VALUES (?,?,?,?)",
                             (d.item_id, d.station, now_iso(), who[:80]))
        else:
            rt.store.execute("DELETE FROM kds_item_done WHERE item_id=? AND station_id=?", (d.item_id, d.station))
    await db(run)
    return {"ok": True}


class ConfigIn(BaseModel):
    warn: int = Field(default=10, ge=1, le=240)               # Minuten bis orange
    late: int = Field(default=20, ge=1, le=480)               # Minuten bis rot
    pickup_table: bool = True                                 # Tisch auf der Abholanzeige
    notify: bool = False                                      # E11: «Fertig» meldet dem Handheld, das bestellt hat


@admin_router.get("/kds/{station}")
async def get_config(station: int):
    return await db(config, rt.store, station)


@admin_router.put("/kds/{station}")
async def put_config(station: int, c: ConfigIn, request: Request):
    if c.late <= c.warn:
        raise HTTPException(422, i18n.t("err.kds.limits"))

    def run():
        if not rt.store.query_one("SELECT 1 FROM printers WHERE id=?", (station,)):
            raise HTTPException(404, i18n.t("err.kds.station"))
        one = json.dumps(c.model_dump(), sort_keys=True)
        # nur diese Station ändern (json_set in der Datenbank): gleichzeitiges Speichern einer anderen Station bleibt
        rt.store.batch([("INSERT INTO settings(key,value) VALUES (?, json_object(?, json(?))) ON CONFLICT(key) DO UPDATE "
                         "SET value=json_set(CASE WHEN json_valid(value) THEN value ELSE '{}' END, ?, json(?))",
                         (CONFIG_KEY, str(station), one, f'$."{station}"', one)),
                        lb.audit_stmt((current_user(request) or {}).get("name"), "kds_config", station=station, **c.model_dump())],
                       transaction=True)
        return config(rt.store, station)
    return await db(run)
