"""Hinweis zur Verantwortung des Betreibers (T47).

FestPOS gibt keine Gewähr, dass ein Einsatz dem geltenden Recht entspricht – dafür ist allein der Betreiber
verantwortlich (README, Anleitung). Die Verwaltung zeigt den Hinweis in der Übersicht, bis ein Admin ihn bestätigt
(«Gelesen»); bestätigt wird mit Zeit und Name im Protokoll. Ändert sich der Hinweis, wird NOTICE_VERSION erhöht und er
erscheint einmal neu. Die Bestätigung sperrt nichts – sie hält nur fest, dass der Hinweis gesehen wurde.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, Request

from . import ledger_base as lb
from .core import admin, current_user, db, rt
from .store import Store, now_iso

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
NOTICE_VERSION = 1
ACK_KEY = "operator_notice_ack"          # {"version": 1, "at": "…", "by": "…"}


def ack(store: Store) -> dict | None:
    try:
        d = json.loads(store.setting(ACK_KEY, "") or "null")
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def open_(store: Store) -> bool:
    """Hinweis noch nicht (in dieser Fassung) bestätigt."""
    a = ack(store)
    return not a or int(a.get("version") or 0) < NOTICE_VERSION


@admin_router.get("/notice")
async def get_notice():
    def run():
        return {"version": NOTICE_VERSION, "ack": ack(rt.store), "open": open_(rt.store)}
    return await db(run)


@admin_router.post("/notice/ack")
async def post_ack(request: Request):
    """Nur Admin: Hinweis gelesen (Protokoll «notice_ack»)."""
    who = (current_user(request) or {}).get("name") or "?"
    rec = {"version": NOTICE_VERSION, "at": now_iso(), "by": who}
    await db(rt.store.batch, [
        ("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         (ACK_KEY, json.dumps(rec))),
        lb.audit_stmt(who, "notice_ack", version=NOTICE_VERSION)])
    return {"version": NOTICE_VERSION, "ack": rec, "open": False}
