"""Einstieg für neue Veranstalter (T62): Preislisten-Vorlagen und die Karte «Erster Anlass» in der Übersicht.

Vorlagen (`app/preislisten/*.csv`, Format wie der Import der Preisliste): Festwirtschaft, Bar, Kuchenstand, Hofladen –
Kategorien, Stationen, Optionen und **Beispielpreise**. Die Spalte «drucker» nennt `{bar}` bzw. `{kueche}`: beim
Laden werden daraus der erste bzw. letzte Drucker dieser Anlage (ohne Drucker: leer). MWST und Allergene bleiben leer –
die trägt der Betreiber selbst ein (T47). Eingelesen wird über den gewohnten Import mit Vorschau.

«Erster Anlass»: die Schritte bis zum ersten Fest mit ihrem Stand (erledigt oder offen) und einem Link zur Seite.
Verschwindet, wenn alles erledigt ist oder ein Admin sie ausblendet.
"""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

from . import ledger_base as lb
from .core import admin, current_user, db, rt
from .store import Store

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

DIR = Path(__file__).with_name("preislisten")
TEMPLATES = ("festwirtschaft", "bar", "kuchenstand", "hofladen")
HIDE_KEY = "first_steps_hidden"


def template_csv(store: Store, key: str) -> bytes:
    if key not in TEMPLATES:
        raise HTTPException(404, "")
    printers = [r["name"] for r in store.query("SELECT name FROM printers ORDER BY id")]
    text = (DIR / f"{key}.csv").read_text(encoding="utf-8")
    def cell(name: str) -> str:                        # als CSV-Feld: «Bar; links» bleibt ein Feld
        return '"' + name.replace('"', '""') + '"' if name else ""
    bar, kitchen = (cell(printers[0]), cell(printers[-1])) if printers else ("", "")
    return ("﻿" + text.replace("{bar}", bar).replace("{kueche}", kitchen)).encode("utf-8")


def template_list() -> list[dict]:
    return [{"key": k, "count": max(0, len((DIR / f"{k}.csv").read_text(encoding="utf-8").strip().splitlines()) - 1)}
            for k in TEMPLATES]


def steps(store: Store) -> list[dict]:
    """[{key, done, page}] in der Reihenfolge, wie man sie am besten erledigt."""
    from . import betreiber
    n = store.scalar
    return [{"key": k, "done": bool(done), "page": pg} for k, done, pg in (
        ("notice", not betreiber.open_(store), "overview"),
        ("event", (store.setting("event_name", "") or "").strip(), "pos/event"),
        ("printers", n("SELECT COUNT(*) FROM printers"), "devices/printers"),
        ("prices", n("SELECT COUNT(*) FROM products"), "products/import"),
        ("vat", n("SELECT 1 FROM audit_log WHERE action='vat' LIMIT 1"), "pos/kasse"),          # ein- oder ausgeschaltet
        ("phones", n("SELECT COUNT(*) FROM device_certs WHERE revoked_at IS NULL AND removed_at IS NULL"), "devices/list"),
        ("users", n("SELECT COUNT(*) FROM users"), "users"),
        ("test", n("SELECT 1 FROM audit_log WHERE action='test_on' LIMIT 1") or n(
            "SELECT COUNT(*) FROM orders WHERE test=1"), "pos/app"),
        ("checklist", n("SELECT 1 FROM audit_log WHERE action='pruefliste_pdf' LIMIT 1"), "closing"),
        ("closing", n("SELECT COUNT(*) FROM closings"), "closing"),
    )]


@admin_router.get("/first-steps")
async def first_steps():
    def run():
        st = steps(rt.store)
        hidden = rt.store.setting(HIDE_KEY, "0") == "1"
        return {"steps": st, "show": not hidden and not all(s["done"] for s in st), "templates": template_list()}
    return await db(run)


@admin_router.post("/first-steps/hide")
async def first_steps_hide(request: Request):
    who = (current_user(request) or {}).get("name")
    await db(rt.store.batch, [
        ("INSERT INTO settings(key,value) VALUES (?, '1') ON CONFLICT(key) DO UPDATE SET value='1'", (HIDE_KEY,)),
        lb.audit_stmt(who, "first_steps_hide")])
    return {"ok": True}


@admin_router.get("/import/vorlage/{key}.csv")
async def template_get(key: str):
    data = await db(template_csv, rt.store, key)
    return Response(data, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="preisliste-{key}.csv"'})
