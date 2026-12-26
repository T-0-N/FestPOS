"""Gästeanzeige (T70): ein zweiter Bildschirm (altes Handy, Tablet, Bildschirm am Pi), dem Gast zugewandt.

Gekoppelt mit einem Handheld (Verwaltung › Kasse & App › Kasse › Gästeanzeige): solange das Handheld die Bezahlseite
zeigt, sieht der Gast Betrag und Positionen, nach «Gegeben» Total, Erhalten und Rückgeld; sonst Logo und Willkommen.
T90: Schon beim Aufnehmen (Warenkorb, noch nicht gesendet) sieht der Gast die angetippten Positionen und das Total,
mit dem Vermerk «noch nicht bestellt».
Das Handheld meldet seinen Stand (nur eingeschaltete Handhelds, nur bei einer Änderung) – gespeichert wird nur der
letzte Stand pro Handheld (Tabelle customer_display, für alle Pi gleich), nichts davon zählt für Umsatz oder Abschluss.
Die Seite kunde.html fragt alle 1–2 Sekunden ab; Zugriff wie die Statusanzeige (Pi selbst, Gerät mit Zertifikat oder
angemeldet).
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import threading
import time

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import device_ids, devices, ledger_base as lb
from .core import admin, current_user, db, logo_info, rt
from .status import status_access
from .store import Store

router = APIRouter()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
SETTING = "customer_display_devices"     # Geräte-IDs der Handhelds mit Gästeanzeige
STALE_S = 15 * 60                        # älterer Stand: Ruhe (Handheld ausgeschaltet, Akku leer)
WRITE_EVERY_S = 2.0                      # R70: höchstens so oft pro Handheld in die Datenbank (Raft, alle Pi)
log = logging.getLogger("festpos")

# R70: Der letzte Stand jedes Handhelds liegt im Speicher dieses Pi (die Gästeanzeige fragt meist hier nach). In die
# Datenbank – für eine Anzeige an einem anderen Pi – geht er beim Wechsel der Seite (Ruhe/Warenkorb/Bezahlen) sofort,
# sonst höchstens alle WRITE_EVERY_S; der letzte Stand einer schnellen Folge wird danach nachgetragen.
# Zeitstempel mit Mikrosekunden: ein älterer Stand überschreibt in der Datenbank nie einen neueren (auch nicht von einem
# anderen Pi oder einem verspäteten Schreiben); scheitert das Schreiben, folgen bis zu RETRIES weitere Versuche.
_lock = threading.Lock()
_mem: dict[str, dict] = {}               # Geräte-ID -> {"data", "at", "kind", "saved", "tries"}
_last_write: dict[str, float] = {}
_timers: dict[str, threading.Timer] = {}
_order: dict[str, threading.Lock] = {}     # pro Handheld: Meldungen in der Reihenfolge ihres Eintreffens übernehmen
RETRIES = 5


def devices_on(store: Store) -> set[str]:
    try:
        raw = json.loads(store.setting(SETTING, "[]") or "[]")
    except ValueError:
        return set()
    return {str(x) for x in raw} if isinstance(raw, list) else set()


def device_of(store: Store, serial: str | None) -> str | None:
    """Geräte-ID des Handhelds, falls es eine Gästeanzeige hat."""
    did = device_ids.device_id_of(store, serial) if serial else None
    return did if did and did in devices_on(store) else None


def state(store: Store) -> dict:
    on = devices_on(store)
    lins = device_ids.lineages(store)
    rows = sorted(({"id": k, "name": x["name"], "on": k in on} for k, x in lins.items() if not x["removed"]),
                  key=lambda d: (d["name"] or "").lower())
    return {"devices": rows}


class Line(BaseModel):
    qty: int = Field(ge=-999, le=999)
    name: str = Field(max_length=60)
    opt: str | None = Field(default=None, max_length=120)
    amount: int = Field(ge=-10_000_000, le=10_000_000)


class StateIn(BaseModel):
    """Stand am Handheld. state: idle (Ruhe) | cart (Warenkorb, noch nicht gesendet) | pay (zu bezahlen, evtl. mit
    Gegeben/Rückgeld)."""
    state: str = Field(pattern=r"^(idle|cart|pay)$")
    title: str | None = Field(default=None, max_length=60)
    items: list[Line] = Field(default_factory=list, max_length=100)
    total: int = Field(default=0, ge=0, le=100_000_000)
    due: int = Field(default=0, ge=0, le=100_000_000)            # noch zu bezahlen (Teilzahlungen abgezogen)
    given: int | None = Field(default=None, ge=0, le=100_000_000)
    change: int | None = Field(default=None, ge=0, le=100_000_000)
    paid: bool = False                                             # schon bezahlt (Zahlart gewählt)


@router.post("/api/phone/kunde", dependencies=[Depends(devices.phone_only)])
async def phone_state(s: StateIn, request: Request):
    """Handheld meldet den Stand seiner Bezahlseite. Ohne Gästeanzeige: nichts gespeichert (ok: false)."""
    info = devices.client_cert(request)

    def run():
        did = device_of(rt.store, info["serial"] if info else None)
        if not did:
            return {"ok": False}
        _remember(did, json.dumps(s.model_dump(), ensure_ascii=False), s.state)
        return {"ok": True}
    return await db(run)


def _stamp(prev: str | None = None) -> str:
    """Zeit eines Stands: UTC (kein Rücksprung am Ende der Sommerzeit) und pro Handheld immer grösser als der letzte –
    auch wenn die Uhr des Pi zurückgestellt wird. Sonst lehnte die Datenbank den neueren Stand als «älter» ab."""
    now = dt.datetime.now(dt.timezone.utc)
    if prev and prev.endswith("+00:00"):
        try:
            now = max(now, dt.datetime.fromisoformat(prev) + dt.timedelta(microseconds=1))
        except ValueError:
            pass
    return now.isoformat(timespec="microseconds")


def _arm(did: str, delay: float) -> None:
    """Nachtragen in delay Sekunden (aufrufen mit _lock; ein Zeitgeber pro Handheld genügt)."""
    if did not in _timers:
        t = threading.Timer(max(delay, 0.05), _flush, (did,))
        t.daemon = True
        _timers[did] = t
        t.start()


def _stored_at(did: str) -> tuple[bool, str | None]:
    """Zeit des gespeicherten Stands – Startwert, wenn dieser Pi das Handheld noch nicht kennt (Neustart, anderer
    Leader): auch dann ist der nächste Stand neuer, wenn die Uhr inzwischen zurückgestellt wurde. -> (gelesen, Zeit)"""
    try:
        return True, rt.store.scalar("SELECT at FROM customer_display WHERE device_id=?", (did,))
    except Exception:  # noqa: BLE001 – Anzeige: beim nächsten Stand nochmals lesen
        return False, None


def _remember(did: str, data: str, kind: str) -> None:
    with _lock:
        order = _order.setdefault(did, threading.Lock())
    with order:                                          # zwei Meldungen gleichzeitig: keine überholt die andere
        with _lock:
            known = _mem.get(did, {}).get("seeded", False)
        seeded, stored = (True, None) if known else _stored_at(did)
        with _lock:
            prev = _mem.get(did)
            utc = [a for a in ((prev or {}).get("at"), stored) if a and a.endswith("+00:00")]
            _mem[did] = {"data": data, "at": _stamp(max(utc) if utc else None), "kind": kind, "saved": False,
                         "tries": 0, "seeded": seeded}
            wait = WRITE_EVERY_S - (time.monotonic() - _last_write.get(did, -WRITE_EVERY_S))
            if not (prev is None or prev["kind"] != kind or wait <= 0):
                _arm(did, wait)
                return
    _write(did)


def _write(did: str) -> None:
    """Schreibt den Stand im Speicher; als gespeichert gilt nur genau dieser Stand, und nur wenn es geklappt hat."""
    with _lock:
        e = _mem.get(did)
        if not e or e["saved"]:
            return
        unseeded = not e.get("seeded", True)
    if unseeded:                                          # Startwert fehlt noch (Lesen gescheitert): jetzt nachholen
        ok, stored = _stored_at(did)
        with _lock:
            e = _mem.get(did)
            if ok and e and not e.get("seeded", True):
                e["seeded"] = True
                if stored and stored.endswith("+00:00") and stored >= e["at"]:
                    e["at"] = _stamp(stored)
            elif not ok and e and not e["saved"]:         # ohne Startwert nicht schreiben: die Datenbank könnte den
                e["tries"] += 1                           # Stand als «älter» ablehnen – später nochmals
                if e["tries"] <= RETRIES:
                    _arm(did, WRITE_EVERY_S)
                return
    with _lock:
        e = _mem.get(did)
        if not e or e["saved"]:
            return
        _last_write[did] = time.monotonic()
        data, at = e["data"], e["at"]
    try:
        # nur für eine (noch) eingeschaltete Gästeanzeige, und nie über einen neueren Stand
        rt.store.execute("INSERT INTO customer_display(device_id, data, at) SELECT ?,?,? WHERE EXISTS (SELECT 1 FROM "
                         "settings s, json_each(s.value) j WHERE s.key=? AND j.value=?) ON CONFLICT(device_id) "
                         "DO UPDATE SET data=excluded.data, at=excluded.at WHERE excluded.at >= customer_display.at "
                         "OR customer_display.at NOT LIKE '%+00:00'",     # Zeile von vor dem Update: Ortszeit
                         (did, data, at, SETTING, did))
    except Exception:  # noqa: BLE001 – Anzeige: später nochmals versuchen
        with _lock:
            e = _mem.get(did)
            if e and e["at"] == at and not e["saved"]:
                e["tries"] += 1
                if e["tries"] <= RETRIES:
                    _arm(did, WRITE_EVERY_S)
        log.warning("Gästeanzeige: Stand nicht gespeichert", exc_info=True)
        return
    with _lock:
        e = _mem.get(did)
        if e and e["at"] == at:
            e["saved"] = True


def _flush(did: str) -> None:
    with _lock:
        _timers.pop(did, None)
        wait = WRITE_EVERY_S - (time.monotonic() - _last_write.get(did, -WRITE_EVERY_S))
        if wait > 0:                                     # inzwischen sofort geschrieben: Abstand einhalten
            e = _mem.get(did)
            if e and not e["saved"]:
                _arm(did, wait)
            return
    _write(did)


def _older(row_at: str, mem_at: str) -> bool:
    """Stand der Datenbank nicht neuer als der hier? Ortszeit von vor dem Update gilt als älter."""
    return not row_at.endswith("+00:00") or row_at <= mem_at


def view(store: Store, device_id: str) -> dict:
    lins = device_ids.lineages(store)
    if device_id not in lins or device_id not in devices_on(store):
        raise HTTPException(404)
    row = store.query_one("SELECT data, at FROM customer_display WHERE device_id=?", (device_id,))
    with _lock:
        mem = _mem.get(device_id)
    # hier gemeldet und neuer als die Datenbank. Gespeichert, aber die Zeile fehlt: an einem anderen Pi ausgeschaltet
    # (gelöscht) – dann nicht mehr zeigen, bis das Handheld einen neuen Stand meldet
    if mem and (_older(row["at"], mem["at"]) if row else not mem["saved"]):
        row = {"data": mem["data"], "at": mem["at"]}
    data: dict = {"state": "idle"}
    if row:
        try:
            at = dt.datetime.fromisoformat(row["at"])
            fresh = (dt.datetime.now(at.tzinfo) - at).total_seconds() < STALE_S
        except ValueError:
            fresh = False
        if fresh:
            data = json.loads(row["data"])
    return {**data, **logo_info(store), "event_name": store.setting("event_name"),
            "currency": store.setting("currency", "CHF")}


@router.get("/api/kunde", dependencies=[Depends(status_access)])
async def kunde_get(g: str = Query(min_length=1, max_length=64)):
    return await db(view, rt.store, g)


class PairIn(BaseModel):
    devices: list[str] = Field(default_factory=list, max_length=500)


@admin_router.get("/kunde")
async def kunde_admin_get():
    return await db(state, rt.store)


@admin_router.put("/kunde")
async def kunde_admin_put(v: PairIn, request: Request):
    def run():
        on = sorted({k[:64] for k in v.devices})
        rt.store.batch([("INSERT INTO settings(key,value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                         (SETTING, json.dumps(on))),
                        ("DELETE FROM customer_display WHERE device_id NOT IN (SELECT value FROM json_each(?))",
                         (json.dumps(on),)), device_ids.fn_rev_bump(),
                        lb.audit_stmt((current_user(request) or {}).get("name"), "customer_display", devices=on)])
        with _lock:
            for k in set(_mem) - set(on):
                _mem.pop(k, None)
        return state(rt.store)
    return await db(run)
