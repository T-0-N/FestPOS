"""Gerätefunktionen (T80): was ein Handheld kann – an einer Stelle (Verwaltung › Geräte & Netz › Handhelds & PC).

Pro Handheld: Bestellen (am Tisch, an der Theke oder nicht), Ticketkasse, Ticketkontrolle, Gästeanzeige und
Mitteilungen senden. Gespeichert wird in den Einstellungen, die es schon vorher gab – die Zuordnungen von früher
gelten so unverändert weiter:
- Theke: counter_devices (app/mitnehmen.py),
- Ticketkasse und Nur-Einlass: ticket_devices, Ticketkontrolle: ticket_check_devices (app/tickets.py),
- Gästeanzeige: customer_display_devices (app/kunde.py),
- Mitteilungen senden: msg_devices (T91; nur ohne persönliche Anmeldung – sonst entscheidet die Rolle).

Regeln: «Nicht bestellen» geht nur mit Ticketkasse oder Ticketkontrolle; die Gästeanzeige braucht Bestellen.
«Ticketing auf allen Handhelds» (ticket_scope all, vor T80) wird beim ersten Ändern zu «alle Handhelds mit
Ticketkasse» – wie es bis dahin galt.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import device_ids, kunde, ledger_base as lb, mitnehmen, tickets
from .core import admin, current_user, db, rt
from .i18n import t
from .store import Store

admin_router = APIRouter(prefix="/api/admin/devices", dependencies=[Depends(admin)])

ORDER = ("table", "counter", "none")
MSG_SETTING = "msg_devices"


def _ids(store: Store, key: str) -> set[str]:
    try:
        raw = json.loads(store.setting(key, "[]") or "[]")
    except ValueError:
        return set()
    return {str(x) for x in raw} if isinstance(raw, list) else set()


def msg_devices(store: Store) -> set[str]:
    """Handhelds, die ohne persönliche Anmeldung Mitteilungen senden dürfen (T91)."""
    return _ids(store, MSG_SETTING)


def _live(store: Store) -> dict[str, dict]:
    return {k: x for k, x in device_ids.lineages(store).items() if not x["removed"]}


def of_device(store: Store, device_id: str, *, scope: str, per: dict[str, str], chk: set[str] | None,
              ctr: set[str], guest: set[str], msg: set[str]) -> dict:
    mode = "both" if scope == "all" else per.get(device_id, "off")
    return {"order": "none" if mode in ("only", "check") else "counter" if device_id in ctr else "table",
            "ticket_sell": mode in tickets.SELL,
            "ticket_check": (device_id in chk) if chk is not None else mode != "off",
            "guest": device_id in guest, "messages": device_id in msg}


def state(store: Store) -> dict:
    ctx = {"scope": tickets.scope(store), "per": tickets.per_device(store), "chk": tickets.check_devices(store),
           "ctr": mitnehmen.counter_devices(store), "guest": kunde.devices_on(store), "msg": msg_devices(store)}
    devs = {k: {"name": x["name"], **of_device(store, k, **ctx)} for k, x in _live(store).items()}
    return {"tickets": tickets.enabled(store), "qr": tickets.qr_on(store),
            "staff_login": store.setting("staff_login", "0") == "1", "devices": devs}


class FnIn(BaseModel):
    order: str = Field(pattern="^(table|counter|none)$")
    ticket_sell: bool = False
    ticket_check: bool = False
    guest: bool = False
    messages: bool = False


@admin_router.get("/functions")
async def functions_get():
    return await db(state, rt.store)


REV = device_ids.FN_REV                          # Zähler: jede Änderung der Zuordnungen erhöht ihn
TRIES = 3


@admin_router.put("/functions/{device_id}")
async def functions_put(device_id: str, v: FnIn, request: Request):
    def attempt(store: Store, live: dict) -> bool:
        """Einmal lesen und schreiben. Geschrieben wird nur, wenn seit dem Lesen niemand die Funktionen geändert hat
        (Zähler fn_rev unverändert – gilt auch zwischen den Pi im Cluster); sonst False (neu lesen)."""
        rev = store.setting(REV, "") or None
        per = tickets.per_device(store)
        if tickets.scope(store) == "all":            # vor T80: alle Handhelds mit Ticketkasse – so bleibt es
            per = {k: "both" for k in live}
        chk = tickets.check_devices(store)
        if chk is None:                              # vor T80: kontrollieren durfte, wer Ticketing hatte
            chk = {k for k, m in per.items() if m in tickets.MODES}
        mode = ("only" if v.order == "none" else "both") if v.ticket_sell else "check" if v.order == "none" else None
        if mode:
            per[device_id] = mode
        else:
            per.pop(device_id, None)
        flip = lambda s, on: (s | {device_id}) if on else (s - {device_id})   # noqa: E731
        chk = flip(chk, v.ticket_check)
        ctr = flip(mitnehmen.counter_devices(store), v.order == "counter")
        guest = flip(kunde.devices_on(store), v.guest)
        msg = flip(msg_devices(store), v.messages)
        same = "(SELECT value FROM settings WHERE key=?) IS ?"
        up = (f"INSERT INTO settings(key,value) SELECT ?, ? WHERE {same} "
              "ON CONFLICT(key) DO UPDATE SET value=excluded.value")
        sets = [("ticket_scope", "devices"), ("ticket_devices", json.dumps(per, sort_keys=True)),
                ("ticket_check_devices", json.dumps(sorted(chk))), ("counter_devices", json.dumps(sorted(ctr))),
                (kunde.SETTING, json.dumps(sorted(guest))), (MSG_SETTING, json.dumps(sorted(msg)))]
        res = store.batch([*[(up, (k, val, REV, rev)) for k, val in sets],
                           (f"DELETE FROM customer_display WHERE device_id NOT IN (SELECT value FROM json_each(?)) "
                            f"AND {same}", (json.dumps(sorted(guest)), REV, rev)),
                           # zuletzt: Zähler weiter (nur wenn er noch derselbe ist – sonst hat dieser Befehl nichts
                           # geschrieben, alle vorherigen auch nicht)
                           ("INSERT INTO settings(key,value) VALUES (?, ?) "
                            "ON CONFLICT(key) DO UPDATE SET value=excluded.value WHERE settings.value IS ?",
                            (REV, str(int(rev) + 1 if rev and rev.isdigit() else 1), rev))],
                          transaction=True)
        return bool(res[-1].rows_affected)

    def run():
        store = rt.store
        live = _live(store)
        if device_id not in live:
            raise HTTPException(404, t("err.fn.device"))
        if v.order == "none" and not (v.ticket_sell or v.ticket_check):
            raise HTTPException(422, t("err.fn.nothing"))
        if v.guest and v.order == "none":
            raise HTTPException(422, t("err.fn.guest"))
        for _ in range(TRIES):                       # gleichzeitig anderes Gerät gespeichert: neu lesen und anwenden
            if attempt(store, live):
                break
        else:
            raise HTTPException(409, t("err.fn.busy"))
        store.execute(*lb.audit_stmt((current_user(request) or {}).get("name"), "device_functions", device=device_id,
                                     name=live[device_id]["name"], **v.model_dump()))
        return state(store)
    return await db(run)
