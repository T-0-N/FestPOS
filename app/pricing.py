"""Zeitpreise und Happy Hour (F7): ein anderer Preis für ein Produkt oder eine Kategorie an bestimmten Wochentagen und
zu einer Uhrzeit, z.B. «Bier 4.– am Sonntag 17–19 Uhr» oder «Kinderteller −20 % vor 18 Uhr».

Regel (Tabelle price_rules): Produkt ODER Kategorie, Wochentage (Ziffern 1=Mo … 7=So), von–bis (HH:MM; bis kleiner als
von = über Mitternacht), fester Preis in Rappen ODER Prozent Rabatt, Name (z.B. «Happy Hour»), aktiv. Gilt eine Regel
fürs Produkt selbst, zählt sie vor einer für seine Kategorie; gelten mehrere, die günstigste.

Gerechnet wird mit der Uhr des Servers – beim Anlegen der Bestellung (orders.create_order) und für die Preisliste der
Handhelds (bootstrap, alle 20 Sekunden und sofort, wenn sich der Stand der Regeln ändert: /api/phone/status
«prices»). Wer genau an der Grenze kassiert, bekommt den Preis des Servers; die Abweichung steht wie bei jeder
Preisänderung im Protokoll und im Tagesabschluss («Preis beim Kassieren anders als gebucht»). Quittungen und Bons
zeigen den gebuchten Preis – an ihnen ändert sich nichts.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import i18n, ledger_base as lb
from .core import admin, current_user, db, rt
from .store import Store

TIME_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
DAYS_RE = re.compile(r"^[1-7]{1,7}$")


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def matches(rule: dict, now: datetime) -> bool:
    """Gilt die Regel jetzt? Über Mitternacht (bis < von): ab «von» am genannten Tag bis «bis» am Folgetag."""
    if not rule.get("active"):
        return False
    start, end = _minutes(rule["start"]), _minutes(rule["end"])
    t = now.hour * 60 + now.minute
    day = str(now.isoweekday())
    prev = str((now.isoweekday() + 5) % 7 + 1)               # gestern (für die Zeit nach Mitternacht)
    days = rule.get("days") or "1234567"
    if start < end:
        return day in days and start <= t < end
    if start == end:                                         # ganzer Tag
        return day in days
    return (day in days and t >= start) or (prev in days and t < end)


def rules(store: Store) -> list[dict]:
    return store.query("SELECT * FROM price_rules ORDER BY id")


def active_now(store: Store, now: datetime | None = None) -> list[dict]:
    now = now or datetime.now()
    return [r for r in rules(store) if matches(r, now)]


def _apply(rule: dict, base: int) -> int:
    """Preis nach der Regel. Prozent: auf 5 Rappen gerundet, halbe aufwärts (nur Ganzzahlen) – Bon, Quittung und Karte
    zeigen sonst «2.98» (Bier 3.50 −15 %). Entscheid: Rabattpreise wie alle Preise im 5-Rappen-Raster. Nie über dem
    Grundpreis (ein Preis ausserhalb des Rasters, z.B. 1.23 mit 0 %, würde sonst aufgerundet)."""
    if rule["kind"] == "percent":
        cents_x100 = base * (100 - int(rule["value"]))
        return min(base, max(0, (cents_x100 + 250) // 500 * 5))
    return max(0, int(rule["value"]))


def price_of(product: dict, active: list[dict]) -> tuple[int, dict | None]:
    """(Preis jetzt, Regel oder None) für ein Produkt mit price_cents und category_id."""
    base = int(product["price_cents"])
    own = [r for r in active if r.get("product_id") == product["id"]]
    cat = [r for r in active if r.get("product_id") is None and r.get("category_id") is not None
           and r["category_id"] == product.get("category_id")]
    best: tuple[int, dict | None] = (base, None)
    for r in own or cat:
        p = _apply(r, base)
        if best[1] is None or p < best[0]:
            best = (p, r)
    return best


def signature(store: Store, now: datetime | None = None) -> str:
    """Kurzer Stand der jetzt geltenden Regeln – ändert er sich, lädt das Handheld die Preisliste sofort neu."""
    ids = [(r["id"], r["kind"], r["value"]) for r in active_now(store, now)]
    return hashlib.sha256(json.dumps(ids).encode()).hexdigest()[:12] if ids else ""


def apply_to_products(store: Store, products: list[dict], now: datetime | None = None) -> list[dict]:
    """Preisliste: price_cents = Preis jetzt, base_price_cents = normaler Preis, promo = Name der Regel (oder None)."""
    act = active_now(store, now)
    out = []
    for p in products:
        price, rule = price_of(p, act) if act else (p["price_cents"], None)
        out.append({**p, "price_cents": price, "base_price_cents": p["price_cents"],
                    "promo": (rule.get("name") or "") if rule else None})
    return out


# -- Verwaltung (Recht «Produkte») --------------------------------------------------------------------------------
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
MAX_RULES = 100


class RuleIn(BaseModel):
    name: str = Field(default="", max_length=40)
    product_id: int | None = None
    category_id: int | None = None
    days: str = Field(default="1234567", max_length=7)
    start: str = Field(default="00:00", max_length=5)
    end: str = Field(default="00:00", max_length=5)
    kind: str = Field(default="price", pattern="^(price|percent)$")
    value: int = Field(ge=0, le=1_000_000)
    active: bool = True


def _check(r: RuleIn) -> tuple:
    if (r.product_id is None) == (r.category_id is None):
        raise HTTPException(422, i18n.t("err.price.target"))
    days = "".join(sorted(set(r.days)))
    if not DAYS_RE.match(days):
        raise HTTPException(422, i18n.t("err.price.days"))
    if not TIME_RE.match(r.start) or not TIME_RE.match(r.end):
        raise HTTPException(422, i18n.t("err.price.time"))
    if r.kind == "percent" and not 1 <= r.value <= 100:
        raise HTTPException(422, i18n.t("err.price.percent"))
    st = rt.store
    if r.product_id is not None and not st.query_one("SELECT id FROM products WHERE id=?", (r.product_id,)):
        raise HTTPException(404, i18n.t("err.price.target"))
    if r.category_id is not None and not st.query_one("SELECT id FROM categories WHERE id=?", (r.category_id,)):
        raise HTTPException(404, i18n.t("err.price.target"))
    return (" ".join(r.name.split()), r.product_id, r.category_id, days, r.start, r.end, r.kind, r.value, int(r.active))


def _who(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "?"


@admin_router.get("/price-rules")
async def list_rules():
    def run():
        act = {r["id"] for r in active_now(rt.store)}
        return {"rules": [{**r, "active": bool(r["active"]), "now": r["id"] in act} for r in rules(rt.store)]}
    return await db(run)


@admin_router.post("/price-rules")
async def add_rule(r: RuleIn, request: Request):
    def run():
        vals = _check(r)
        if len(rules(rt.store)) >= MAX_RULES:
            raise HTTPException(409, i18n.t("err.price.too_many", count=MAX_RULES))
        res = rt.store.batch([("INSERT INTO price_rules(name, product_id, category_id, days, start, end, kind, value, active) "
                               "VALUES (?,?,?,?,?,?,?,?,?) RETURNING id", vals),
                              lb.audit_stmt(_who(request), "price_rule", op="add", rule=list(vals))], transaction=True)
        return res[0].rows[0]["id"]
    return {"id": await db(run)}


@admin_router.put("/price-rules/{rid}")
async def edit_rule(rid: int, r: RuleIn, request: Request):
    def run():
        vals = _check(r)
        res = rt.store.batch([("UPDATE price_rules SET name=?, product_id=?, category_id=?, days=?, start=?, end=?, kind=?, "
                               "value=?, active=? WHERE id=?", (*vals, rid)),
                              lb.audit_if_changed_stmt(_who(request), "price_rule", op="edit", id=rid, rule=list(vals))],
                             transaction=True)
        if not res[0].rows_affected:
            raise HTTPException(404, i18n.t("err.price.unknown"))
    await db(run)
    return {"ok": True}


@admin_router.delete("/price-rules/{rid}")
async def delete_rule(rid: int, request: Request):
    res = await db(rt.store.batch, [("DELETE FROM price_rules WHERE id=?", (rid,)),
                                    lb.audit_if_changed_stmt(_who(request), "price_rule", op="delete", id=rid)], True)
    if not res[0].rows_affected:
        raise HTTPException(404, i18n.t("err.price.unknown"))
    return {"ok": True}
