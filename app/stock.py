"""Ausverkauft und Restmenge.

Pro Produkt (Tabelle products):
  soldout     1 = von Hand als ausverkauft markiert (Verwaltung oder Handy mit der Rolle «Festleitung»)
  stock       Restmenge, NULL = ohne Bestand (Normalfall). Zählt beim Bestellen herunter (app/orders.py, im selben
              atomaren Batch wie die Bestellung); 0 = ausverkauft. Der CHECK (stock >= 0) in der Datenbank verhindert,
              dass zwei Handys gleichzeitig die letzten Stück verkaufen: die zweite Bestellung wird als Ganzes abgelehnt.
  stock_warn  ab dieser Restmenge warnt die Statusanzeige (NULL = nie)
Nicht verfügbar (Kachel grau, Server lehnt ab) = soldout oder stock = 0. Übungsbestellungen (Testmodus) prüfen mit,
zählen aber nicht herunter. Ein Storno bucht nur zurück, was mit «Ware noch da» markiert ist (sonst hat die Küche
vielleicht schon gekocht). Statt einer eigenen Restmenge kann ein Produkt aus einem gemeinsamen Vorrat zählen
(app/pools.py, dort auch die Vorschau «reicht bis»).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import devices, pools
from . import ledger_base as lb
from .core import admin, db, rt
from .i18n import t
from .store import Store, StoreError

router = APIRouter()                                     # Handy (Gerätezertifikat)
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

STOCK_MAX = 99_999


def available(p: dict) -> bool:
    return not p.get("soldout") and (p.get("stock") is None or p["stock"] > 0)


CHECK_MODES = ("off", "stock", "always")


def check_config(store: Store) -> dict:
    """Wartet das Handy vor dem Kassieren auf den Server? off = nie (sofort zur Kasse) | stock = nur, wenn ein Produkt
    mit Restmenge im Warenkorb ist | always = bei jeder Bestellung (Standard). wait = höchstens so viele Sekunden;
    kommt keine Antwort, geht es zur Kasse wie bisher. Der Server prüft in jedem Fall."""
    mode = store.setting("stock_check", "always")
    try:
        wait = max(1, min(10, int(store.setting("stock_check_wait", "2") or 2)))
    except ValueError:
        wait = 2
    return {"mode": mode if mode in CHECK_MODES else "always", "wait": wait}


def problems(products: dict[int, dict], need: dict[int, int]) -> list[dict]:
    """Alle Produkte, die nicht gehen: left = 0 (ausverkauft) oder die Restmenge, die noch da ist."""
    out = []
    for pid, qty in need.items():
        p = products[pid]
        if not available(p):
            out.append({"product_id": pid, "name": p["name"], "left": 0})
        elif p.get("stock") is not None and qty > p["stock"]:
            out.append({"product_id": pid, "name": p["name"], "left": p["stock"]})
    return sorted(out, key=lambda x: (x["left"] > 0, x["name"].lower()))


def message(probs: list[dict]) -> str:
    """«Ausverkauft: Bratwurst, Pommes; Von Bier 5dl hat es nur noch 1» – alle auf einmal."""
    out = [p["name"] for p in probs if p["left"] == 0]
    parts = [t("err.order.sold_out", names=", ".join(out))] if out else []
    parts += [t("err.order.stock_short", name=p["name"], count=p["left"]) for p in probs if p["left"] > 0]
    return "; ".join(parts)


def availability(store: Store) -> dict:
    """Für die Handys (alle paar Sekunden): ausverkaufte Produkte und Restmengen der Produkte mit Bestand."""
    rows = store.query("SELECT id, soldout, stock, stock_warn FROM products WHERE active=1 "
                       "AND (soldout=1 OR stock IS NOT NULL)")
    more = pools.for_phone(store)                        # Vorräte und Uhrzeiten, nur wenn in Gebrauch
    return {**({"more": more} if more else {}),
            "soldout": [r["id"] for r in rows if r["soldout"]],                  # von Hand (Restmenge 0 steht in stock)
            "stock": {str(r["id"]): r["stock"] for r in rows if r["stock"] is not None},
            "warn": {str(r["id"]): r["stock_warn"] for r in rows if r["stock"] is not None and r["stock_warn"] is not None}}


def status_list(store: Store) -> list[dict]:
    """Für Statusanzeige und Übersicht: ausverkaufte Produkte, Restmengen und Vorräte (mit unit) an der Warnschwelle
    oder solche, die voraussichtlich höchstens 30 Minuten reichen. until = Uhrzeit, wenn es eine Vorschau gibt."""
    fc = pools.product_forecasts(store)
    rows = store.query("SELECT id, name, soldout, stock, stock_warn FROM products WHERE active=1 AND "
                       "(soldout=1 OR stock IS NOT NULL) ORDER BY name")
    out = []
    for r in rows:
        f = fc.get(r["id"]) or {}
        if not available(r) or f.get("low") or (r["stock_warn"] is not None and r["stock"] <= r["stock_warn"]):
            out.append({"name": r["name"], "soldout": not available(r), "stock": r["stock"],
                        **({"until": f["until"]} if f else {})})
    out += [{"name": p["name"], "soldout": False, "stock": p["left"], "unit": p["unit"],
             **({"until": p["until"]} if "until" in p else {})} for p in pools.load(store) if p["low"]]
    return out


# -- Verwaltung -------------------------------------------------------------------------------------------------
class StockIn(BaseModel):
    soldout: bool = False
    stock: int | None = Field(default=None, ge=0, le=STOCK_MAX)        # None = ohne Bestand
    stock_warn: int | None = Field(default=None, ge=0, le=STOCK_MAX)   # None = keine Warnung
    pool_id: int | None = Field(default=None, ge=1)                    # aus diesem Vorrat statt eigener Restmenge
    pool_use: float | None = Field(default=None, gt=0, le=1000)        # Verbrauch pro Stück in der Einheit des Vorrats


@admin_router.put("/products/{pid}/stock")
async def product_stock(pid: int, s: StockIn, request: Request):
    from .ledger import actor_of                         # spät: ledger braucht orders, orders braucht stock
    stock = None if s.pool_id else s.stock
    warn = s.stock_warn if stock is not None else None
    name = await db(rt.store.scalar, "SELECT name FROM products WHERE id=?", (pid,))
    if name is None:
        raise HTTPException(404, t("err.product.not_found"))
    use, pool = None, {}
    if s.pool_id:
        pname = await db(rt.store.scalar, "SELECT name FROM stock_pools WHERE id=?", (s.pool_id,))
        use = pools.milli(s.pool_use or 0)
        if pname is None:
            raise HTTPException(404, t("err.pool.unknown"))
        if use <= 0:
            raise HTTPException(422, t("err.pool.use"))
        pool = {"pool": pname, "use": pools.units(use)}
    res = await db(rt.store.batch, [
        ("UPDATE products SET soldout=?, stock=?, stock_warn=?, pool_id=?, pool_use=? WHERE id=?",
         (int(s.soldout), stock, warn, s.pool_id, use, pid)),
        lb.audit_stmt(actor_of(request), "product_stock", product=pid, name=name, soldout=s.soldout, stock=stock, warn=warn,
                      **pool)])
    if not res[0].rows_affected:
        raise HTTPException(404, t("err.product.not_found"))
    return {"ok": True, "soldout": int(s.soldout), "stock": stock, "stock_warn": warn,
            **({"pool_id": s.pool_id, "pool_use": use} if s.pool_id else {})}


# -- Handy mit der Rolle «Festleitung» ------------------------------------------------------------------------
class SoldoutIn(BaseModel):
    soldout: bool


@router.post("/api/phone/products/{pid}/soldout", dependencies=[Depends(devices.phone_only)])
async def phone_soldout(pid: int, s: SoldoutIn, request: Request):
    """Ausverkauft markieren (oder wieder freigeben) am Handy – nur mit der Rolle «Festleitung» (Verwaltung › Geräte).
    Wieder freigeben setzt eine Restmenge 0 auf «ohne Bestand» zurück, sonst bliebe die Kachel grau."""
    from .ledger import _app_name
    info = devices.client_cert(request)
    if not info or await db(lb.device_role, rt.store, info) != "lead":
        raise HTTPException(403, t("err.stock.no_right"))
    name = await db(rt.store.scalar, "SELECT name FROM products WHERE id=?", (pid,))
    if name is None:
        raise HTTPException(404, t("err.product.not_found"))
    sql = ("UPDATE products SET soldout=1 WHERE id=?" if s.soldout else
           "UPDATE products SET soldout=0, stock=CASE WHEN stock=0 THEN NULL ELSE stock END WHERE id=?")
    res = await db(rt.store.batch, [
        (sql, (pid,)),
        lb.audit_stmt(f"device:{lb.device_label(info['name'], _app_name(request))}", "product_soldout",
                      product=pid, name=name, soldout=s.soldout)])
    if not res[0].rows_affected:
        raise HTTPException(404, t("err.product.not_found"))
    return {"ok": True, **await db(availability, rt.store)}


class PhoneStockIn(BaseModel):
    stock: int | None = Field(default=None, ge=0, le=99999)      # None = ohne Restmenge (wieder frei verkaufen)


@router.post("/api/phone/products/{pid}/stock", dependencies=[Depends(devices.phone_only)])
async def phone_stock(pid: int, s: PhoneStockIn, request: Request):
    """Restmenge am Handy setzen («Ausverkauft melden» lange drücken) – nur mit der Rolle «Festleitung».
    0 = ausverkauft (Bestand 0), eine Zahl = noch so viele (die Kachel ist wieder frei), None = ohne Restmenge."""
    from .ledger import _app_name
    info = devices.client_cert(request)
    if not info or await db(lb.device_role, rt.store, info) != "lead":
        raise HTTPException(403, t("err.stock.no_right"))
    row = await db(rt.store.query_one, "SELECT name, pool_id FROM products WHERE id=?", (pid,))
    if row is None:
        raise HTTPException(404, t("err.product.not_found"))
    name = row["name"]
    if row["pool_id"] and s.stock is not None:           # zählt aus dem Vorrat: dort die Menge ändern
        raise HTTPException(409, t("err.pool.product", name=name))
    # zur gleichen Zeit in der Verwaltung einem Vorrat zugeteilt: −1 scheitert am CHECK und damit der ganze Batch
    try:
        res = await db(rt.store.batch, [
            ("UPDATE products SET soldout=?, stock=CASE WHEN pool_id IS NULL OR ? IS NULL THEN ? ELSE -1 END WHERE id=?",
             (1 if s.stock == 0 else 0, s.stock, s.stock, pid)),
            lb.audit_stmt(f"device:{lb.device_label(info['name'], _app_name(request))}", "product_stock",
                          product=pid, name=name, soldout=s.stock == 0, stock=s.stock)])
    except StoreError as e:
        if "CHECK constraint failed" in str(e) and e.index == 0:
            raise HTTPException(409, t("err.pool.product", name=name)) from None
        raise
    if not res[0].rows_affected:
        raise HTTPException(404, t("err.product.not_found"))
    return {"ok": True, **await db(availability, rt.store)}
