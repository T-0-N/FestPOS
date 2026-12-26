"""Eigenverbrauch der Helfer (F1, optional): eine Bestellung wird an der Kasse als «Eigenverbrauch» gebucht – Bons und
Restmenge wie immer, aber kein Geld in die Kasse. Im Tagesabschluss eigene Zeile (Zahlart «selfuse»), das erwartete
Bargeld rechnet sie nicht mit, der Export bucht sie auf ein eigenes Konto.

Einstellungen (Verwaltung › Kasse & App › Kasse › Zusatzfunktionen):
  selfuse_enabled  Eigenverbrauch an der Kasse anbieten (Standard aus)
  selfuse_quota    mit Kontingent: nur für Helfer aus der Liste, pro Festtag höchstens so viele Stück pro Kategorie
  selfuse_vat      mit MWST (Standard, wie verkauft) oder ohne – ohne zählt der Eigenverbrauch im Abschluss nicht zur MWST

Helfer (Tabelle helpers): Name, Gruppe, Kontingent {Kategorie-ID: Stück pro Festtag}, aktiv. Gebucht wird in
selfuse_uses (Bestellung, Helfer oder freier Name). Ein Festtag beginnt um DAY_START Uhr (Feste dauern über Mitternacht).
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import devices, i18n, ledger_base as lb
from .core import admin, current_user, db, rt
from .store import Store, now_iso

router = APIRouter()
# Kontingent prüfen und buchen nacheinander (zwei Handhelds, derselbe Helfer): die Handhelds reden mit dem Pi, der die
# Adresse trägt – die Sperre in diesem Prozess gibt die verständliche Meldung. Beim Wechsel der Adresse auf einen anderen
# Pi kann ein zweiter Prozess zugleich buchen: darum prüft zusätzlich der Schreibbefehl selbst (quota_guard)
_BOOK = threading.Lock()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
DAY_START = 6


def enabled(store: Store) -> bool:
    return store.setting("selfuse_enabled", "0") == "1"


def quota_on(store: Store) -> bool:
    return enabled(store) and store.setting("selfuse_quota", "0") == "1"


def with_vat(store: Store) -> bool:
    return store.setting("selfuse_vat", "1") != "0"


def day_start(now: datetime | None = None) -> str:
    now = now or datetime.now()
    start = now.replace(hour=DAY_START, minute=0, second=0, microsecond=0)
    if now < start:
        start -= timedelta(days=1)
    return start.strftime("%Y-%m-%dT%H:%M:%S")


def _quota(raw) -> dict[str, int]:
    try:
        q = json.loads(raw or "{}")
    except ValueError:
        return {}
    return {str(k): int(v) for k, v in (q or {}).items() if str(k).isdigit() and isinstance(v, int) and v >= 0}


def used_today(store: Store, helper_id: int, skip_order: int = 0) -> dict[str, int]:
    """Stück pro Kategorie (ID als Text), die dieser Helfer seit Beginn des Festtags als Eigenverbrauch hatte.
    skip_order: diese Bestellung nicht mitzählen (nochmals gesendet, Antwort verloren)."""
    rows = store.query(
        "SELECT p.category_id AS cat, SUM(i.qty - COALESCE((SELECT SUM(ci.qty) FROM cancellation_items ci "
        "WHERE ci.item_id=i.id), 0)) AS n FROM selfuse_uses u JOIN orders o ON o.id=u.order_id "
        "JOIN order_items i ON i.order_id=o.id LEFT JOIN products p ON p.id=i.product_id "
        "WHERE u.helper_id=? AND o.id<>? AND o.created_at>=? AND o.test=0 AND o.payment='selfuse' GROUP BY p.category_id",
        (helper_id, skip_order, day_start()))
    return {str(r["cat"]): int(r["n"] or 0) for r in rows if r["cat"] is not None}


def helpers_for_phone(store: Store) -> list[dict]:
    cats = {str(c["id"]): c["name"] for c in store.query("SELECT id, name FROM categories")}
    out = []
    for h in store.query("SELECT * FROM helpers WHERE active=1 ORDER BY name COLLATE NOCASE"):
        q, used = _quota(h["quota"]), used_today(store, h["id"])
        out.append({"id": h["id"], "name": h["name"], "group": h["grp"] or "",
                    "left": [{"category": cats.get(k, "?"), "left": max(0, v - used.get(k, 0)), "of": v}
                             for k, v in q.items() if k in cats]})
    return out


def _check_quota(store: Store, helper_id: int, order_id: int) -> None:
    h = store.query_one("SELECT * FROM helpers WHERE id=? AND active=1", (helper_id,))
    if not h:
        raise HTTPException(404, i18n.t("err.selfuse.helper"))
    q = _quota(h["quota"])
    if not q:
        return                                              # Helfer ohne Kontingent
    used = used_today(store, helper_id, order_id)
    want: dict[str, int] = {}
    for r in store.query("SELECT p.category_id AS cat, i.qty FROM order_items i LEFT JOIN products p ON p.id=i.product_id "
                         "WHERE i.order_id=?", (order_id,)):
        if r["cat"] is not None:
            want[str(r["cat"])] = want.get(str(r["cat"]), 0) + int(r["qty"])
    cats = {str(c["id"]): c["name"] for c in store.query("SELECT id, name FROM categories")}
    over = [cats.get(k, "?") for k, n in want.items() if used.get(k, 0) + n > q.get(k, 0)]
    if over:
        raise HTTPException(409, i18n.t("err.selfuse.quota", name=h["name"], list=", ".join(over)))


_USED_CAT = ("(SELECT COALESCE(SUM(i.qty - COALESCE((SELECT SUM(ci.qty) FROM cancellation_items ci WHERE "
             "ci.item_id=i.id), 0)), 0) FROM selfuse_uses u JOIN orders o ON o.id=u.order_id JOIN order_items i ON "
             "i.order_id=o.id LEFT JOIN products p ON p.id=i.product_id WHERE u.helper_id=? AND o.id<>? AND "
             "o.created_at>=? AND o.test=0 AND o.payment='selfuse' AND p.category_id=?)")


def quota_guard(store: Store, helper_id: int, order_id: int) -> tuple[str, tuple] | None:
    """Kontingent als SQL-Bedingung für den Schreibbefehl der Zahlart (wie used_today + diese Bestellung ≤ Kontingent,
    pro Kategorie dieser Bestellung). None = Helfer ohne Kontingent."""
    h = store.query_one("SELECT quota FROM helpers WHERE id=?", (helper_id,))
    q = _quota(h["quota"]) if h else {}
    if not q:
        return None
    want: dict[str, int] = {}
    for r in store.query("SELECT p.category_id AS cat, i.qty FROM order_items i LEFT JOIN products p ON p.id=i.product_id "
                         "WHERE i.order_id=?", (order_id,)):
        if r["cat"] is not None:
            want[str(r["cat"])] = want.get(str(r["cat"]), 0) + int(r["qty"])
    if not want:
        return None
    start = day_start()
    conds, args = [], []
    for cat, n in sorted(want.items()):
        conds.append(f"{_USED_CAT} + ? <= ?")
        args += [helper_id, order_id, start, int(cat), n, q.get(cat, 0)]
    return " AND ".join(conds), tuple(args)


# -- Handheld -----------------------------------------------------------------------------------------------------
class SelfuseIn(BaseModel):
    client_uuid: str = Field(min_length=8, max_length=64)
    helper_id: int | None = None
    name: str = Field(default="", max_length=60)


@router.get("/api/phone/helpers", dependencies=[Depends(devices.phone_only)])
async def phone_helpers():
    if not await db(enabled, rt.store):
        raise HTTPException(409, i18n.t("err.selfuse.off"))
    return {"quota": await db(quota_on, rt.store), "helpers": await db(helpers_for_phone, rt.store)}


@router.post("/api/orders/selfuse", dependencies=[Depends(devices.phone_only)])
async def phone_selfuse(s: SelfuseIn, request: Request):
    info = devices.client_cert(request) or {}
    who = f"device:{lb.device_label(info.get('name'), request.headers.get('X-Festpos-Device', '')[:60] or None) or '?'}"

    def run():
        st = rt.store
        if not enabled(st):
            raise HTTPException(409, i18n.t("err.selfuse.off"))
        o = st.query_one("SELECT id, closing_id, tab_id, test, payment FROM orders WHERE client_uuid=?", (s.client_uuid,))
        if not o:
            raise HTTPException(404, i18n.t("err.selfuse.order"))
        if o["closing_id"] or o["tab_id"] or o["payment"] == "payrexx":   # Karte/TWINT bestätigt: bleibt so
            raise HTTPException(409, i18n.t("err.selfuse.closed"))
        if st.scalar("SELECT 1 FROM order_payments WHERE order_id=? AND undone_at IS NULL LIMIT 1", (o["id"],)):
            raise HTTPException(409, i18n.t("err.selfuse.parts"))
        name = " ".join(s.name.split())
        guard = None
        if quota_on(st):
            if not s.helper_id:
                raise HTTPException(422, i18n.t("err.selfuse.pick"))
            _check_quota(st, s.helper_id, o["id"])
            name = st.scalar("SELECT name FROM helpers WHERE id=?", (s.helper_id,)) or name
            guard = quota_guard(st, s.helper_id, o["id"])
        from .ledger import LedgerError, set_payment
        # «für wen» im selben Batch wie die Zahlart und nur, wenn sie griff: lehnt das Kontingent ab, bleibt auch eine
        # schon gebuchte Bestellung beim bisherigen Helfer (sonst zählte sie beim neuen über das Kontingent hinaus)
        whom = ("INSERT INTO selfuse_uses(order_id, helper_id, name, created_at, by_who) SELECT ?,?,?,?,? "
                "WHERE changes() > 0 ON CONFLICT(order_id) DO UPDATE SET helper_id=excluded.helper_id, name=excluded.name",
                (o["id"], s.helper_id if quota_on(st) else None, name or None, now_iso(), who[:80]))
        try:
            set_payment(st, payment="selfuse", order_id=o["id"], actor=who, guard=guard, then=whom)
        except LedgerError as e:
            if guard and s.helper_id:                     # inzwischen anderswo gebucht: Kontingent erreicht?
                _check_quota(st, s.helper_id, o["id"])
            raise HTTPException(e.status, str(e)) from None
        return {"ok": True, "name": name}
    def locked():
        with _BOOK:
            return run()
    return await db(locked)


def period(store: Store, order_ids: list[int]) -> dict:
    """Für den Tagesabschluss: Eigenverbrauch pro Helfer/Name (Bestellungen mit Zahlart «selfuse»)."""
    if not order_ids:
        return {"count": 0, "cents": 0, "vat": with_vat(store), "list": []}
    marks = ",".join("?" * len(order_ids))
    rows = store.query(
        f"SELECT o.id, o.total_cents - COALESCE((SELECT SUM(c.amount_cents) FROM cancellations c WHERE c.order_id=o.id), 0) "
        f"AS net, COALESCE(u.name, '') AS name FROM orders o LEFT JOIN selfuse_uses u ON u.order_id=o.id "
        f"WHERE o.id IN ({marks}) AND o.payment='selfuse'", tuple(order_ids))
    per: dict[str, dict] = {}
    for r in rows:
        e = per.setdefault(r["name"], {"name": r["name"], "count": 0, "cents": 0})
        e["count"] += 1
        e["cents"] += int(r["net"] or 0)
    return {"count": len(rows), "cents": sum(e["cents"] for e in per.values()), "vat": with_vat(store),
            "list": sorted(per.values(), key=lambda e: (-e["cents"], e["name"].lower()))}


# -- Verwaltung: Helferliste (Recht «Produkte») ----------------------------------------------------------------------
class HelperIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    group: str = Field(default="", max_length=40)
    quota: dict[str, int] = Field(default_factory=dict)       # {Kategorie-ID: Stück pro Festtag}
    active: bool = True


def _who(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "?"


def _clean(h: HelperIn) -> tuple:
    quota = {str(k): int(v) for k, v in h.quota.items() if str(k).isdigit() and 0 <= int(v) <= 99}
    return (" ".join(h.name.split()), " ".join(h.group.split()) or None, json.dumps(quota), int(h.active))


@admin_router.get("/helpers")
async def list_helpers():
    def run():
        rows = rt.store.query("SELECT * FROM helpers ORDER BY name COLLATE NOCASE")
        return {"helpers": [{"id": r["id"], "name": r["name"], "group": r["grp"] or "", "quota": _quota(r["quota"]),
                             "active": bool(r["active"]), "used": used_today(rt.store, r["id"])} for r in rows],
                "enabled": enabled(rt.store), "quota_on": quota_on(rt.store)}
    return await db(run)


@admin_router.post("/helpers")
async def add_helper(h: HelperIn, request: Request):
    vals = _clean(h)
    try:
        r = await db(rt.store.batch, [("INSERT INTO helpers(name, grp, quota, active) VALUES (?,?,?,?) RETURNING id", vals),
                                      lb.audit_stmt(_who(request), "helper", op="add", name=vals[0])], True)
    except Exception as e:  # noqa: BLE001
        if "UNIQUE" in str(e) or getattr(e, "is_unique_violation", False):
            raise HTTPException(409, i18n.t("err.selfuse.exists")) from None
        raise
    return {"id": r[0].rows[0]["id"]}


@admin_router.put("/helpers/{hid}")
async def edit_helper(hid: int, h: HelperIn, request: Request):
    vals = _clean(h)
    r = await db(rt.store.batch, [("UPDATE helpers SET name=?, grp=?, quota=?, active=? WHERE id=?", (*vals, hid)),
                                  lb.audit_if_changed_stmt(_who(request), "helper", op="edit", name=vals[0])], True)
    if not r[0].rows_affected:
        raise HTTPException(404, i18n.t("err.selfuse.helper"))
    return {"ok": True}


@admin_router.delete("/helpers/{hid}")
async def delete_helper(hid: int, request: Request):
    r = await db(rt.store.batch, [("DELETE FROM helpers WHERE id=?", (hid,)),
                                  lb.audit_if_changed_stmt(_who(request), "helper", op="delete", id=hid)], True)
    if not r[0].rows_affected:
        raise HTTPException(404, i18n.t("err.selfuse.helper"))
    return {"ok": True}
