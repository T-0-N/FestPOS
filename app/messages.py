"""Mitteilungen an die Handhelds (F6): Die Festleitung schickt eine kurze Meldung («Raclette aus», «Tisch 12 reklamiert»)
an alle Handhelds oder an eines; die Statusanzeige zeigt Meldungen an alle ebenfalls.

Die Handhelds holen sie mit der Statuszeile (/api/phone/status, alle 10 Sekunden) und zeigen sie als Fenster mit «OK»
(Vibration); «OK» meldet das Gerät zurück – die Verwaltung sieht, wer gelesen hat. Eine Meldung gilt bis zu ihrem
Ablauf (Standard 60 Minuten) oder bis sie zurückgezogen wird. Tabellen messages und message_seen (schema.sql).

T91: Auch ein Handheld kann Mitteilungen senden (Menü «Mitteilung senden»): mit persönlicher Anmeldung die Personen mit
einer der gewählten Rollen (Einstellung msg_roles, Standard Festleitung), ohne Anmeldung die Handhelds mit der
Gerätefunktion «Mitteilungen senden» (msg_devices, app/funktionen.py). Beim Empfang steht, wer von welchem Handheld
gesendet hat; das sendende Handheld bekommt seine eigene Mitteilung nicht.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import device_ids, devices, funktionen, i18n, ledger_base as lb, staff
from .core import admin, current_user, db, rt
from .store import Store, now_iso

router = APIRouter()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
MAX_ACTIVE = 20
ROLE_SETTING = "msg_roles"                    # T91: Rollen, die vom Handheld senden dürfen (JSON-Liste)


def _active_sql() -> str:
    return "ended_at IS NULL AND expires_at > ?"


def active(store: Store) -> list[dict]:
    return store.query(f"SELECT * FROM messages WHERE {_active_sql()} ORDER BY id DESC LIMIT {MAX_ACTIVE}", (now_iso(),))


def for_device(store: Store, device_id: str | None) -> list[dict]:
    """Aktive Meldungen für dieses Handheld (an alle oder an sein Gerät): {id, text, at, by, from, role}. Die eigene
    (von diesem Handheld gesendet) nicht."""
    out = []
    for m in active(store):
        if (m["target"] and m["target"] != device_id) or (device_id and m.get("from_device_id") == device_id):
            continue
        out.append({"id": m["id"], "text": m["text"], "at": m["created_at"], "by": m["by_user"] or "",
                    "from": m.get("from_device") or "", "role": m.get("from_role") or ""})
    return out


def for_status(store: Store) -> list[dict]:
    """Statusanzeige: aktive Meldungen an alle."""
    return [{"id": m["id"], "text": m["text"], "at": m["created_at"]} for m in active(store) if not m["target"]]


def phone_messages(request: Request) -> list[dict]:
    info = devices.client_cert(request)
    did = device_ids.device_id_of(rt.store, info["serial"]) if info else None
    return for_device(rt.store, did)


def send_roles(store: Store) -> set[str]:
    """Rollen, die mit persönlicher Anmeldung vom Handheld senden dürfen (nicht eingestellt: Festleitung)."""
    try:
        raw = json.loads(store.setting(ROLE_SETTING, "") or '["lead"]')
    except ValueError:
        raw = ["lead"]
    return {r for r in raw if r in staff.ROLES} if isinstance(raw, list) else {"lead"}


def may_send(store: Store, device_id: str | None) -> bool:
    """Darf dieses Handheld (bzw. die angemeldete Person) Mitteilungen senden? Mit persönlicher Anmeldung entscheidet
    die Rolle, sonst die Gerätefunktion. Ohne Gerätezertifikat nie."""
    if not device_id:
        return False
    if staff.mode_on(store):
        s = staff.current()
        return bool(s) and s["role"] in send_roles(store)
    return device_id in funktionen.msg_devices(store)


def phone_may_send(request: Request) -> bool:
    """Für /api/phone/status: Menüeintrag «Mitteilung senden» zeigen."""
    info = devices.client_cert(request)
    return may_send(rt.store, device_ids.device_id_of(rt.store, info["serial"]) if info else None)


def _phones(store: Store) -> dict[str, str]:
    """Handhelds mit gültigem Gerätezertifikat (nicht gesperrt, gelöscht oder abgelaufen): Geräte-ID -> Name des
    neusten gültigen Zertifikats."""
    day = device_ids.today()
    return {r["device_id"]: r["name"] for r in store.query(
        "SELECT device_id, name, revoked_at, removed_at, expires_at FROM device_certs WHERE device_id IS NOT NULL "
        "AND revoked_at IS NULL AND removed_at IS NULL ORDER BY id") if device_ids.cert_valid(r, day)}


def _insert(store: Store, *, text: str, target: str, who: str, until: str, minutes: int, sender: dict | None = None):
    """Mitteilung speichern (höchstens MAX_ACTIVE aktive, im Schreibbefehl geprüft) – Verwaltung und Handheld (T91)."""
    now = now_iso()
    src = sender or {}
    r = store.batch([("INSERT INTO messages(text, target, by_user, created_at, expires_at, from_device, from_device_id, "
                      "from_role) SELECT ?,?,?,?,?,?,?,? "
                      "WHERE (SELECT COUNT(*) FROM messages WHERE ended_at IS NULL AND expires_at > ?) < ? "
                      "RETURNING id", (text, target or None, who, now, until, src.get("device"), src.get("device_id"),
                                       src.get("role"), now, MAX_ACTIVE)),
                     lb.audit_if_changed_stmt(who or src.get("device") or "?", "message", text=text,
                                              target=target or "alle", minutes=minutes,
                                              **({"device": src["device"]} if src else {}))], transaction=True)
    if not r[0].rows:
        raise HTTPException(409, i18n.t("err.msg.too_many", count=MAX_ACTIVE))
    return r[0].rows[0]["id"]


def _until(minutes: int) -> str:
    return (datetime.now() + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S")


def _clean(text: str) -> str:
    out = " ".join(text.split())
    if not out:
        raise HTTPException(422, i18n.t("err.msg.empty"))
    return out


# -- Handheld: gelesen ------------------------------------------------------------------------------------------
@router.post("/api/phone/messages/{mid}/seen", dependencies=[Depends(devices.phone_only)])
async def seen(mid: int, request: Request):
    info = devices.client_cert(request) or {}
    did = await db(device_ids.device_id_of, rt.store, info.get("serial") or "") if info else None
    name = lb.device_label(info.get("name"), request.headers.get("X-Festpos-Device", "")[:60] or None) or "?"

    def run():
        m = rt.store.query_one("SELECT id, target FROM messages WHERE id=?", (mid,))
        # nur bestätigen, was an dieses Gerät ging (an alle oder genau an dieses); abgelaufen zählt noch
        if not m or (m["target"] and m["target"] != did):
            raise HTTPException(404, i18n.t("err.msg.unknown"))
        rt.store.execute("INSERT OR IGNORE INTO message_seen(message_id, device, device_id, at) VALUES (?,?,?,?)",
                         (mid, name, did or name, now_iso()))
    await db(run)
    return {"ok": True}


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=200)
    target: str = Field(default="", max_length=64)            # "" = alle Handhelds, sonst Geräte-ID
    minutes: int = Field(default=60, ge=5, le=720)


# -- Handheld: senden (T91) -------------------------------------------------------------------------------------
def _sender(request: Request) -> tuple[dict | None, str | None]:
    info = devices.client_cert(request)
    return info, (device_ids.device_id_of(rt.store, info["serial"]) if info else None)


@router.get("/api/phone/messages/targets", dependencies=[Depends(devices.phone_only)])
async def phone_targets(request: Request):
    """Handhelds, an die dieses Handheld senden kann (alle anderen mit gültigem Zertifikat)."""
    def run():
        info, did = _sender(request)
        if not may_send(rt.store, did):
            raise HTTPException(403, i18n.t("err.msg.not_allowed"))
        return {"phones": [{"id": k, "name": v} for k, v in sorted(_phones(rt.store).items(), key=lambda x: x[1].lower())
                           if k != did]}
    return await db(run)


@router.post("/api/phone/messages", dependencies=[Depends(devices.phone_only)])
async def phone_send(m: MessageIn, request: Request):
    text, until = _clean(m.text), _until(m.minutes)

    def run():
        info, did = _sender(request)
        if not info or not may_send(rt.store, did):
            raise HTTPException(403, i18n.t("err.msg.not_allowed"))
        if m.target and (m.target == did or m.target not in _phones(rt.store)):
            raise HTTPException(422, i18n.t("err.msg.target"))
        s = staff.current()
        return _insert(rt.store, text=text, target=m.target, who=s["label"] if s else "", until=until, minutes=m.minutes,
                       sender={"device": info["name"], "device_id": did, "role": s["role"] if s else ""})
    return {"id": await db(run), "expires_at": until}


# -- Verwaltung -------------------------------------------------------------------------------------------------


def _who(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "?"


@admin_router.get("/messages")
async def list_messages():
    def run():
        now = now_iso()
        # alle aktiven (zurückziehen muss immer gehen) und die letzten 30 dazu
        rows = rt.store.query("SELECT * FROM messages WHERE (ended_at IS NULL AND expires_at > ?) OR id IN "
                              "(SELECT id FROM messages ORDER BY id DESC LIMIT 30) ORDER BY id DESC", (now,))
        ids = [r["id"] for r in rows]
        seen_rows = rt.store.query(f"SELECT message_id, device FROM message_seen WHERE message_id IN "
                                   f"({','.join('?' * len(ids)) or 'NULL'}) ORDER BY at", tuple(ids))
        seen_by: dict[int, list[str]] = {}
        for s in seen_rows:
            seen_by.setdefault(s["message_id"], []).append(s["device"])
        phones = _phones(rt.store)                   # Handhelds mit gültigem Gerätezertifikat
        return {"messages": [{**m, "active": m["ended_at"] is None and m["expires_at"] > now,
                              "target_name": phones.get(m["target"], m["target"]) if m["target"] else "",
                              "seen": seen_by.get(m["id"], [])} for m in rows],
                "phones": [{"id": k, "name": v} for k, v in sorted(phones.items(), key=lambda x: x[1].lower())]}
    return await db(run)


@admin_router.post("/messages")
async def send(m: MessageIn, request: Request):
    text, until, who = _clean(m.text), _until(m.minutes), _who(request)
    return {"id": await db(_insert, rt.store, text=text, target=m.target, who=who, until=until, minutes=m.minutes),
            "expires_at": until}


@admin_router.post("/messages/{mid}/end")
async def end(mid: int, request: Request):
    who = _who(request)
    res = await db(rt.store.execute, "UPDATE messages SET ended_at=? WHERE id=? AND ended_at IS NULL",
                   (now_iso(), mid))
    if not res.rows_affected:
        raise HTTPException(404, i18n.t("err.msg.unknown"))
    await db(lb.audit, rt.store, who, "message_end", id=mid)
    return {"ok": True, "at": time.time()}
