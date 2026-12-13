"""Mitnehmen mit Abholnummer (T52): Einstellungen in der Verwaltung (Kasse & App › Kasse › Mitnehmen).

Eingeschaltet zeigt die Tischeingabe am Handheld den Knopf «Mitnehmen». Eine solche Bestellung hat keinen Tisch: der
Server vergibt beim Speichern eine Abholnummer (pro Festtag ab 1, über alle Pi eindeutig, app/orders.py) und druckt –
wenn eingeschaltet – einen Abholbon für den Gast. Der Drucker dafür gilt für alle Handhelds; einzelne Handhelds
(z.B. am Kuchenstand) können einen anderen haben. MWST: der Satz beim Mitnehmen (Produkt bzw. Kategorie).

Theke (T66): einzelne Handhelds arbeiten ohne Tischnummer – jede Bestellung bekommt eine Abholnummer, vor Ort (MWST
wie am Tisch) oder, wenn «Mitnehmen» eingeschaltet ist und am Handheld gewählt, zum Mitnehmen. Gilt auch, wenn der
Knopf «Mitnehmen» aus ist.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import device_ids, ledger_base as lb
from .core import admin, current_user, db, rt
from .i18n import t
from .store import Store

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])


def per_device(store: Store) -> dict[str, int]:
    try:
        raw = json.loads(store.setting("pickup_printers", "{}") or "{}")
    except ValueError:
        return {}
    return {str(k): int(v) for k, v in raw.items() if str(v).isdigit() and int(v)} if isinstance(raw, dict) else {}


def counter_devices(store: Store) -> set[str]:
    """Handhelds an der Theke (T66): Geräte-IDs wie bei pickup_printers."""
    try:
        raw = json.loads(store.setting("counter_devices", "[]") or "[]")
    except ValueError:
        return set()
    return {str(x) for x in raw} if isinstance(raw, list) else set()


def is_counter(store: Store, serial: str | None) -> bool:
    """serial: Gerätezertifikat der Anfrage – gilt für das Gerät (Geräte-ID), auch nach neuem Zertifikat."""
    if not serial:
        return False
    device_id = device_ids.device_id_of(store, serial)
    return bool(device_id) and device_id in counter_devices(store)


def state(store: Store) -> dict:
    per = per_device(store)
    ctr = counter_devices(store)
    lins = device_ids.lineages(store)
    devices = sorted(({"id": k, "name": x["name"], "printer_id": per.get(k, 0), "counter": k in ctr} for k, x in lins.items()
                      if not x["removed"]), key=lambda d: (d["name"] or "").lower())
    return {"enabled": store.setting("takeaway_enabled", "0") == "1", "bon": store.setting("pickup_bon", "0") == "1",
            "printer_id": int(store.setting("pickup_printer_id", "0") or 0), "devices": devices,
            "printers": store.query("SELECT id, name FROM printers ORDER BY id")}


class PickupIn(BaseModel):
    enabled: bool
    bon: bool
    printer_id: int = Field(default=0, ge=0)
    devices: dict[str, int] = Field(default_factory=dict, max_length=500)   # Geräte-ID -> Drucker (0 = wie oben)
    counter: list[str] | None = Field(default=None, max_length=500)           # T66: Geräte-IDs an der Theke (None = gleich)


@admin_router.get("/pickup")
async def pickup_get():
    return await db(state, rt.store)


@admin_router.put("/pickup")
async def pickup_put(v: PickupIn, request: Request):
    def run():
        known = {r["id"] for r in rt.store.query("SELECT id FROM printers")}
        wanted = [v.printer_id, *v.devices.values()]
        if any(p and p not in known for p in wanted):
            raise HTTPException(400, t("err.pickup.printer"))
        if v.bon and not v.printer_id:
            raise HTTPException(400, t("err.pickup.no_printer"))
        per = {**per_device(rt.store), **{k[:64]: p for k, p in v.devices.items()}}
        per = {k: p for k, p in per.items() if p}
        ctr = sorted({k[:64] for k in v.counter}) if v.counter is not None else sorted(counter_devices(rt.store))
        up = "INSERT INTO settings(key,value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        # Theke nur, wenn mitgeschickt (seit T80 in den Gerätefunktionen) – sonst bleibt die Zuordnung unberührt
        ctr_stmts = [(up, ("counter_devices", json.dumps(ctr))), device_ids.fn_rev_bump()] if v.counter is not None else []
        rt.store.batch([
            (up, ("takeaway_enabled", "1" if v.enabled else "0")), (up, ("pickup_bon", "1" if v.bon else "0")),
            (up, ("pickup_printer_id", str(v.printer_id))), (up, ("pickup_printers", json.dumps(per, sort_keys=True))),
            *ctr_stmts,
            lb.audit_stmt((current_user(request) or {}).get("name"), "pickup", enabled=v.enabled, bon=v.bon,
                          printer=v.printer_id, devices=per, counter=ctr)])
        return state(rt.store)
    return await db(run)
