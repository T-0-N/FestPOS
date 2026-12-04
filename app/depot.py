"""Depot (F2, optional): Becher, Teller … mit Depot. Pro Produkt eine Depot-Art (z.B. «Becher» CHF 2.–); bestellt der
Gast ein solches Produkt, kommt das Depot automatisch als eigene Zeile dazu – ohne MWST, ohne Bon, kein Umsatz.

Zurück an der Kasse («↩ Depot zurück»), Anzahl pro Art:
  - mit der Bestellung verrechnen: Zeilen mit negativem Betrag in der nächsten Bestellung (das Total bleibt ≥ 0),
  - auszahlen: eigene Buchung (Tabelle depot_returns) – Bargeld geht aus der Kasse.

Tagesabschluss: Depot ausgegeben, zurück (verrechnet und ausbezahlt) und Saldo – nicht im Umsatz, nicht in der MWST;
das erwartete Bargeld rechnet den Saldo mit. Export: auf das Konto «Depot» (Verbindlichkeit, Standard 2040).

Depot-Zeilen sind Positionen der Bestellung (order_items.depot_id, ohne Produkt und ohne Drucker) – so stimmen Total,
Teilzahlungen, Storno und Prüfsumme wie bei jeder anderen Position.
"""
from __future__ import annotations

from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import devices, i18n, ledger_base as lb
from .core import admin, current_user, db, rt
from .store import Store, StoreError, now_iso

router = APIRouter()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
MAX_QTY = 999


def enabled(store: Store) -> bool:
    return store.setting("depot_enabled", "0") == "1"


def kinds(store: Store, *, all_: bool = False) -> list[dict]:
    rows = store.query("SELECT id, name, cents, sort, active FROM depot_kinds ORDER BY sort, name, id")
    return [dict(r, active=bool(r["active"])) for r in rows if all_ or r["active"]]


def for_phone(store: Store) -> dict | None:
    """Bootstrap: Depot-Arten (nur eingeschaltet) und Depot pro Produkt {Produkt-ID: Art-ID}."""
    if not enabled(store):
        return None
    ks = kinds(store)
    ids = {k["id"] for k in ks}
    prod = {str(r["id"]): r["depot_id"] for r in store.query(
        "SELECT id, depot_id FROM products WHERE active=1 AND depot_id IS NOT NULL") if r["depot_id"] in ids}
    return {"kinds": [{"id": k["id"], "name": k["name"], "cents": k["cents"]} for k in ks], "products": prod}


def _line(k: dict, qty: int, back: bool) -> dict:
    return dict(delivery=None, delivery_rank=0, product_id=None, depot_id=k["id"],
                name=i18n.t("bon.depot.back" if back else "bon.depot.out", name=k["name"]),
                price_cents=-k["cents"] if back else k["cents"], qty=qty, printer_id=None, single_ticket=False, sort=0,
                options=None, opt_list=[], note=None, category=None, cat_sort=9999, vat_code=None, vat_bp=None)


def order_lines(store: Store, products: dict[int, dict], need: dict[int, int], back: dict[int, int] | None) -> list[dict]:
    """Depot-Zeilen einer Bestellung (nach den Produkten): pro Art zuerst ausgegeben, dann zurück.
    need: {Produkt-ID: Stück}; back: {Art-ID: Stück} zurückgegeben und verrechnet."""
    if not enabled(store):
        if back:
            raise ValueError(i18n.t("err.depot.off"))
        return []
    ks = {k["id"]: k for k in kinds(store)}
    out: dict[int, int] = defaultdict(int)
    for pid, qty in need.items():
        d = products[pid].get("depot_id")
        if d in ks:
            out[d] += qty
    lines = [_line(ks[d], out[d], False) for d in ks if out.get(d)]
    for d, qty in sorted((back or {}).items()):
        if d not in ks:
            raise ValueError(i18n.t("err.depot.kind"))
        if not 0 < qty <= MAX_QTY:
            raise ValueError(i18n.t("err.order.qty"))
    lines += [_line(ks[d], (back or {})[d], True) for d in ks if (back or {}).get(d)]
    return lines


# -- Auszahlen am Handheld ---------------------------------------------------------------------------------------
class ReturnIn(BaseModel):
    key: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")   # vom Handy: nochmals senden = gleich
    back: dict[int, int] = Field(min_length=1, max_length=20)
    test: bool = False


@router.post("/api/depot/return", dependencies=[Depends(devices.phone_only)])
async def phone_return(r: ReturnIn, request: Request):
    info = devices.client_cert(request) or {}
    who = lb.device_label(info.get("name"), request.headers.get("X-Festpos-Device", "")[:60] or None) or "?"

    def run():
        st = rt.store
        if not enabled(st):
            raise HTTPException(409, i18n.t("err.depot.off"))
        ks = {k["id"]: k for k in kinds(st)}
        if any(d not in ks for d in r.back):
            raise HTTPException(422, i18n.t("err.depot.kind"))
        if any(not 0 < q <= MAX_QTY for q in r.back.values()):
            raise HTTPException(422, i18n.t("err.order.qty"))
        prefix = r.key + ":"                               # genau dieser Schlüssel (LIKE: «_» passt auf alles)
        old = st.query_one("SELECT SUM(cents) AS c FROM depot_returns WHERE substr(key, 1, ?) = ?", (len(prefix), prefix))
        if old and old["c"] is not None:                       # schon gebucht (Antwort verloren): dasselbe melden
            return {"cents": -int(old["c"]), "duplicate": True}
        ts = now_iso()
        stmts = [("INSERT INTO depot_returns(key, depot_id, name, qty, cents, test, by_device, created_at) "
                  "VALUES (?,?,?,?,?,?,?,?)", (f"{r.key}:{d}", d, ks[d]["name"], q, -ks[d]["cents"] * q,
                                               int(r.test), who[:80], ts)) for d, q in sorted(r.back.items())]
        total = sum(ks[d]["cents"] * q for d, q in r.back.items())
        if not r.test:
            stmts.append(lb.audit_stmt(f"device:{who}", "depot_payout", cents=total,
                                       back={ks[d]["name"]: q for d, q in r.back.items()}))
        try:
            st.batch(stmts, transaction=True)
        except StoreError as e:
            if e.is_unique_violation:
                return {"cents": total, "duplicate": True}
            raise
        return {"cents": total, "duplicate": False}
    return await db(run)


def open_payouts(store: Store) -> list[dict]:
    return store.query("SELECT * FROM depot_returns WHERE closing_id IS NULL AND test=0 ORDER BY id")


def period(items: list[dict], citems: list[dict], payouts: list[dict]) -> dict | None:
    """Depot eines Zeitraums: ausgegeben, zurück (verrechnet / ausbezahlt), Saldo – None ohne Depot."""
    ks: dict[str, dict] = {}

    def k(name: str) -> dict:
        return ks.setdefault(name, {"name": name, "out": 0, "back": 0, "paid": 0, "cents": 0})
    out = back = paid = 0
    for i in items:
        if not i.get("depot_id"):
            continue
        e, c = k(i.get("depot_name") or i["name"]), i["price_cents"] * i["qty"]
        if c >= 0:
            e["out"] += i["qty"]
            out += c
        else:
            e["back"] += i["qty"]
            back -= c
        e["cents"] += c
    for ci in citems:                                  # stornierte Depot-Zeilen zählen nicht
        if not ci.get("depot_id"):
            continue
        e, c = k(ci.get("depot_name") or ci["name"]), ci["amount_cents"]
        if ci["price_cents"] >= 0:
            e["out"] -= ci["qty"]
            out -= c
        else:
            e["back"] -= ci["qty"]
            back += c
        e["cents"] -= c
    for p in payouts:
        e = k(p["name"])
        e["paid"] += p["qty"]
        paid -= p["cents"]
        e["cents"] += p["cents"]
    if not ks:
        return None
    in_orders = out - back
    return {"out": out, "back": back, "paid": paid, "in_orders": in_orders, "saldo": in_orders - paid,
            "kinds": sorted(ks.values(), key=lambda x: x["name"].lower())}


# -- Verwaltung -----------------------------------------------------------------------------------------------
class KindIn(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    cents: int = Field(ge=10, le=100_000)
    sort: int = 0
    active: bool = True


def _who(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "?"


@admin_router.get("/depot")
async def list_kinds():
    def run():
        st = rt.store
        used = {r["depot_id"]: r["n"] for r in st.query(
            "SELECT depot_id, COUNT(*) AS n FROM products WHERE depot_id IS NOT NULL GROUP BY depot_id")}
        return {"enabled": enabled(st), "kinds": [{**k, "products": used.get(k["id"], 0)} for k in kinds(st, all_=True)]}
    return await db(run)


@admin_router.post("/depot")
async def add_kind(k: KindIn, request: Request):
    name = " ".join(k.name.split())
    try:
        r = await db(rt.store.batch, [("INSERT INTO depot_kinds(name, cents, sort, active) VALUES (?,?,?,?) RETURNING id",
                                       (name, k.cents, k.sort, int(k.active))),
                                      lb.audit_stmt(_who(request), "depot_kind", name=name, cents=k.cents)])
    except StoreError as e:
        if e.is_unique_violation:
            raise HTTPException(409, i18n.t("err.depot.exists", name=name)) from None
        raise
    return {"id": r[0].rows[0]["id"]}


@admin_router.put("/depot/{kid}")
async def update_kind(kid: int, k: KindIn, request: Request):
    name = " ".join(k.name.split())
    try:
        r = await db(rt.store.batch, [("UPDATE depot_kinds SET name=?, cents=?, sort=?, active=? WHERE id=?",
                                       (name, k.cents, k.sort, int(k.active), kid)),
                                      lb.audit_if_changed_stmt(_who(request), "depot_kind", id=kid, name=name,
                                                               cents=k.cents, active=k.active)], True)
    except StoreError as e:
        if e.is_unique_violation:
            raise HTTPException(409, i18n.t("err.depot.exists", name=name)) from None
        raise
    if not r[0].rows_affected:
        raise HTTPException(404)
    return {"ok": True}


@admin_router.delete("/depot/{kid}")
async def delete_kind(kid: int, request: Request):
    r = await db(rt.store.batch, [("UPDATE products SET depot_id=NULL WHERE depot_id=?", (kid,)),
                                  ("DELETE FROM depot_kinds WHERE id=?", (kid,)),
                                  lb.audit_if_changed_stmt(_who(request), "depot_kind_delete", id=kid)], True)
    if not r[1].rows_affected:
        raise HTTPException(404)
    return {"ok": True}


class ProductDepotIn(BaseModel):
    depot_id: int | None = None


@admin_router.put("/products/{pid}/depot")
async def set_product_depot(pid: int, d: ProductDepotIn):
    if d.depot_id is not None and not await db(rt.store.scalar, "SELECT 1 FROM depot_kinds WHERE id=?", (d.depot_id,)):
        raise HTTPException(404, i18n.t("err.depot.kind"))
    r = await db(rt.store.execute, "UPDATE products SET depot_id=? WHERE id=?", (d.depot_id, pid))
    if not r.rows_affected:
        raise HTTPException(404)
    return {"ok": True, "depot_id": d.depot_id}
