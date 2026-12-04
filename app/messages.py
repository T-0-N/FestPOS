"""Mitteilungen an die Handhelds (F6): Die Festleitung schickt eine kurze Meldung («Raclette aus», «Tisch 12 reklamiert»)
an alle Handhelds oder an eines; die Statusanzeige zeigt Meldungen an alle ebenfalls.

Die Handhelds holen sie mit der Statuszeile (/api/phone/status, alle 10 Sekunden) und zeigen sie als Fenster mit «OK»
(Vibration); «OK» meldet das Gerät zurück – die Verwaltung sieht, wer gelesen hat. Eine Meldung gilt bis zu ihrem
Ablauf (Standard 60 Minuten) oder bis sie zurückgezogen wird. Tabellen messages und message_seen (schema.sql).
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import device_ids, devices, i18n, ledger_base as lb
from .core import admin, current_user, db, rt
from .store import Store, now_iso

router = APIRouter()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
MAX_ACTIVE = 20


def _active_sql() -> str:
    return "ended_at IS NULL AND expires_at > ?"


def active(store: Store) -> list[dict]:
    return store.query(f"SELECT * FROM messages WHERE {_active_sql()} ORDER BY id DESC LIMIT {MAX_ACTIVE}", (now_iso(),))


def for_device(store: Store, device_id: str | None) -> list[dict]:
    """Aktive Meldungen für dieses Handheld (an alle oder an sein Gerät): {id, text, at, by}."""
    out = []
    for m in active(store):
        if m["target"] and m["target"] != device_id:
            continue
        out.append({"id": m["id"], "text": m["text"], "at": m["created_at"], "by": m["by_user"] or ""})
    return out


def for_status(store: Store) -> list[dict]:
    """Statusanzeige: aktive Meldungen an alle."""
    return [{"id": m["id"], "text": m["text"], "at": m["created_at"]} for m in active(store) if not m["target"]]


def phone_messages(request: Request) -> list[dict]:
    info = devices.client_cert(request)
    did = device_ids.device_id_of(rt.store, info["serial"]) if info else None
    return for_device(rt.store, did)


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


# -- Verwaltung -------------------------------------------------------------------------------------------------
class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=200)
    target: str = Field(default="", max_length=64)            # "" = alle Handhelds, sonst Geräte-ID
    minutes: int = Field(default=60, ge=5, le=720)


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
        # Handhelds mit gültigem Gerätezertifikat (Name des neusten Zertifikats pro Gerät)
        phones = {r["device_id"]: r["name"] for r in rt.store.query(
            "SELECT device_id, name FROM device_certs WHERE device_id IS NOT NULL AND revoked_at IS NULL "
            "AND removed_at IS NULL ORDER BY id")}
        return {"messages": [{**m, "active": m["ended_at"] is None and m["expires_at"] > now,
                              "target_name": phones.get(m["target"], m["target"]) if m["target"] else "",
                              "seen": seen_by.get(m["id"], [])} for m in rows],
                "phones": [{"id": k, "name": v} for k, v in sorted(phones.items(), key=lambda x: x[1].lower())]}
    return await db(run)


@admin_router.post("/messages")
async def send(m: MessageIn, request: Request):
    text = " ".join(m.text.split())
    if not text:
        raise HTTPException(422, i18n.t("err.msg.empty"))
    until = (datetime.now() + timedelta(minutes=m.minutes)).strftime("%Y-%m-%dT%H:%M:%S")
    who = _who(request)

    def run():
        now = now_iso()
        # Höchstzahl im Schreibbefehl geprüft: zwei gleichzeitige Mitteilungen gehen nie über MAX_ACTIVE
        r = rt.store.batch([("INSERT INTO messages(text, target, by_user, created_at, expires_at) SELECT ?,?,?,?,? "
                             "WHERE (SELECT COUNT(*) FROM messages WHERE ended_at IS NULL AND expires_at > ?) < ? "
                             "RETURNING id", (text, m.target or None, who, now, until, now, MAX_ACTIVE)),
                            lb.audit_if_changed_stmt(who, "message", text=text, target=m.target or "alle",
                                                     minutes=m.minutes)], transaction=True)
        if not r[0].rows:
            raise HTTPException(409, i18n.t("err.msg.too_many", count=MAX_ACTIVE))
        return r[0].rows[0]["id"]
    return {"id": await db(run), "expires_at": until}


@admin_router.post("/messages/{mid}/end")
async def end(mid: int, request: Request):
    who = _who(request)
    res = await db(rt.store.execute, "UPDATE messages SET ended_at=? WHERE id=? AND ended_at IS NULL",
                   (now_iso(), mid))
    if not res.rows_affected:
        raise HTTPException(404, i18n.t("err.msg.unknown"))
    await db(lb.audit, rt.store, who, "message_end", id=mid)
    return {"ok": True, "at": time.time()}
