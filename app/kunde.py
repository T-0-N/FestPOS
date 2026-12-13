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

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import device_ids, devices, ledger_base as lb
from .core import admin, current_user, db, logo_info, rt
from .status import status_access
from .store import Store, now_iso

router = APIRouter()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
SETTING = "customer_display_devices"     # Geräte-IDs der Handhelds mit Gästeanzeige
STALE_S = 15 * 60                        # älterer Stand: Ruhe (Handheld ausgeschaltet, Akku leer)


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
        rt.store.execute("INSERT INTO customer_display(device_id, data, at) VALUES (?,?,?) ON CONFLICT(device_id) "
                         "DO UPDATE SET data=excluded.data, at=excluded.at",
                         (did, json.dumps(s.model_dump(), ensure_ascii=False), now_iso()))
        return {"ok": True}
    return await db(run)


def view(store: Store, device_id: str) -> dict:
    lins = device_ids.lineages(store)
    if device_id not in lins or device_id not in devices_on(store):
        raise HTTPException(404)
    row = store.query_one("SELECT data, at FROM customer_display WHERE device_id=?", (device_id,))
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
        return state(rt.store)
    return await db(run)
