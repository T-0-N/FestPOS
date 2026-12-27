"""Gemeinsamer Vorrat und Vorschau «reicht bis».

Vorrat (Tabelle stock_pools): eine Menge, aus der mehrere Produkte zählen – Bier 3dl und 5dl aus demselben Fass.
  unit          l | pcs | port (Liter, Stück, Portionen)
  left_milli    was noch da ist, in Tausendsteln der Einheit (4.2 l = 4200): ganze Zahlen, keine Rundungsfehler
  warn_milli    ab hier warnen (NULL = keine Warnung), refill_milli = Knopf «+ 50 l» (NULL = kein Knopf)
Am Produkt: products.pool_id und pool_use (Verbrauch pro Stück in Tausendsteln). Ein Produkt zählt aus dem Vorrat ODER
hat eine eigene Restmenge (stock), nie beides.

Entscheid: Ein Vorrat sperrt nie. Schaum, Verschüttetes und das Einschenken zählt niemand, die Zahl ist eine Schätzung –
bei 0 wird nur gewarnt, bestellt werden kann weiterhin (sperren: Produkt von Hand «Ausverkauft»). Der Stand fällt
deshalb nie unter 0, und Auffüllen zählt immer die ganze Menge dazu.

Vorschau: Verbrauch der letzten 60 Minuten (ohne Übungen, ohne Nachgebuchtes, abzüglich «Ware noch da»), geteilt durch
die Zeit seit dem ersten dieser Verkäufe (mindestens 15 Minuten). Unter 5 Stück gibt es keine Vorschau. Sie gilt auch
für Produkte mit eigener Restmenge. Entscheid: Reicht es voraussichtlich höchstens 30 Minuten, wird gewarnt wie an
der Warnschwelle – nur, wenn «Warnen ab» ausgefüllt ist.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import devices
from . import ledger_base as lb
from .core import admin, db, rt
from .i18n import t
from .store import Store, StoreError, now_iso

router = APIRouter()                                     # Handy (Rolle «Festleitung»)
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

UNITS = ("l", "pcs", "port")
MAX = 99_999                                             # höchste Menge in der Einheit
WINDOW_MIN = 60                                          # so viele Minuten zurück zählt der Verkauf
SPAN_MIN = 15                                            # nie mit weniger Minuten rechnen (erste Bestellungen des Abends)
MIN_PIECES = 5                                           # darunter keine Vorschau
SOON_MIN = 30                                            # so knapp: warnen
FAR_MIN = 360                                            # weiter voraus sagt eine Uhrzeit nichts mehr
RATES_TTL = 20.0                                         # Sekunden: viele Handhelds fragen alle 10 s


def milli(x: float) -> int:
    return round(x * 1000)


def units(m: int | None) -> float | int | None:
    """4200 -> 4.2, 50000 -> 50"""
    if m is None:
        return None
    return m // 1000 if m % 1000 == 0 else m / 1000


# -- Vorschau ---------------------------------------------------------------------------------------------------
def _load_rates(store: Store, now: datetime) -> dict[int, dict]:
    since = (now - timedelta(minutes=WINDOW_MIN)).strftime("%Y-%m-%dT%H:%M:%S")
    until = now.strftime("%Y-%m-%dT%H:%M:%S")
    where = ("o.created_at>=? AND o.created_at<=? AND o.test=0 AND COALESCE(o.no_print, 0)=0 "
             "AND i.product_id IS NOT NULL")
    out = {r["pid"]: {"qty": int(r["q"]), "first": r["first"]} for r in store.query(
        "SELECT i.product_id AS pid, SUM(i.qty) AS q, MIN(o.created_at) AS first FROM orders o "
        f"JOIN order_items i ON i.order_id=o.id WHERE {where} GROUP BY i.product_id", (since, until))}
    for r in store.query("SELECT i.product_id AS pid, SUM(ci.stock_back) AS q FROM cancellations c "
                         "JOIN orders o ON o.id=c.order_id JOIN cancellation_items ci ON ci.cancellation_id=c.id "
                         f"JOIN order_items i ON i.id=ci.item_id WHERE ci.stock_back>0 AND {where} "
                         "GROUP BY i.product_id", (since, until)):
        if r["pid"] in out:
            out[r["pid"]]["qty"] -= int(r["q"])
    return out


def rates(store: Store) -> dict[int, dict]:
    """Verkauf der letzten Stunde je Produkt {id: {qty, first}} – höchstens alle 20 Sekunden neu gelesen."""
    hit = getattr(store, "_stock_rates", None)
    mono = time.monotonic()
    if hit and mono - hit[0] < RATES_TTL:
        return hit[1]
    data = _load_rates(store, datetime.now())
    store._stock_rates = (mono, data)                    # type: ignore[attr-defined]
    return data


def forecast(left_milli: int, uses: dict[int, int], sold: dict[int, dict], now: datetime) -> dict:
    """uses = {Produkt: Verbrauch pro Stück}. -> {} (keine Vorschau möglich), {far: True} (länger als 6 Stunden) oder
    {mins, until}: until = Uhrzeit «20:40», auf 5 Minuten abgerundet (lieber zu früh Nachschub holen)."""
    mine = [(sold[p], use) for p, use in uses.items() if p in sold and sold[p]["qty"] > 0]
    if left_milli <= 0 or sum(s["qty"] for s, _ in mine) < MIN_PIECES:
        return {}
    used = sum(s["qty"] * use for s, use in mine)
    if used <= 0:
        return {}
    first = datetime.fromisoformat(min(s["first"] for s, _ in mine))
    span = min(float(WINDOW_MIN), max(float(SPAN_MIN), (now - first).total_seconds() / 60))
    mins = left_milli * span / used
    if mins > FAR_MIN:
        return {"far": True}
    at = now + timedelta(minutes=mins)
    even = at.replace(minute=at.minute - at.minute % 5, second=0, microsecond=0)
    return {"mins": int(mins), "until": (even if even >= now else at).strftime("%H:%M")}


def is_low(left_milli: int, warn_milli: int | None, fc: dict) -> bool:
    return warn_milli is not None and (left_milli <= warn_milli or fc.get("mins", FAR_MIN) <= SOON_MIN)


# -- Lesen ------------------------------------------------------------------------------------------------------
def load(store: Store) -> list[dict]:
    """Alle Vorräte mit Produkten (auch inaktiven) und Vorschau."""
    rows = store.query("SELECT * FROM stock_pools ORDER BY name")
    if not rows:
        return []
    prods = store.query("SELECT id, name, active, pool_id, pool_use FROM products WHERE pool_id IS NOT NULL "
                        "ORDER BY sort, name")
    sold, now, out = rates(store), datetime.now(), []
    for r in rows:
        mine = [p for p in prods if p["pool_id"] == r["id"]]
        fc = forecast(r["left_milli"], {p["id"]: p["pool_use"] or 0 for p in mine}, sold, now)
        out.append({"id": r["id"], "name": r["name"], "unit": r["unit"], "left": units(r["left_milli"]),
                    "warn": units(r["warn_milli"]), "refill": units(r["refill_milli"]),
                    # leer gezählt: immer melden, auch ohne Warnschwelle – sonst steht unbemerkt eine 0
                    "low": bool(mine) and (r["left_milli"] <= 0 or is_low(r["left_milli"], r["warn_milli"], fc)),
                    "products": [{"id": p["id"], "name": p["name"], "active": bool(p["active"]),
                                  "use": units(p["pool_use"])} for p in mine], **fc})
    return out


def product_forecasts(store: Store) -> dict[int, dict]:
    """Produkte mit eigener Restmenge: {id: {until, mins, low}} – nur, wo es eine Uhrzeit gibt."""
    rows = store.query("SELECT id, stock, stock_warn FROM products WHERE active=1 AND soldout=0 AND stock>0")
    if not rows:
        return {}
    sold, now, out = rates(store), datetime.now(), {}
    for r in rows:
        fc = forecast(r["stock"] * 1000, {r["id"]: 1000}, sold, now)
        if "until" in fc:
            warn = None if r["stock_warn"] is None else r["stock_warn"] * 1000
            out[r["id"]] = {**fc, "low": is_low(r["stock"] * 1000, warn, fc)}
    return out


def for_phone(store: Store) -> dict | None:
    """Für die Handhelds: Vorräte und Uhrzeiten (None = nichts davon in Gebrauch)."""
    ps = [{k: p.get(k) for k in ("id", "name", "unit", "left", "warn", "refill", "low", "until")} for p in load(store)]
    fc = product_forecasts(store)
    if not ps and not fc:
        return None
    return {"pools": ps, "until": {str(k): v["until"] for k, v in fc.items()},
            "soon": sorted(k for k, v in fc.items() if v["low"])}


def source(p: dict | None) -> tuple[int | None, int | None]:
    """Woraus ein Produkt beim Verkauf zählt -> (stock_from, stock_use) der Bestellposition: (None, None) = nichts,
    (0, None) = eigene Restmenge, (Vorrat, Verbrauch pro Stück). Ein Storno bucht genau dorthin zurück, auch wenn das
    Produkt inzwischen anders zählt."""
    if p and p.get("pool_id"):
        return p["pool_id"], int(p.get("pool_use") or 0)
    return (0, None) if p and p.get("stock") is not None else (None, None)


def returnable(store: Store, order_ids: list[int]) -> set[tuple[int, int]]:
    """Positionen (Bestellung, line_no), bei denen «Ware noch da» etwas bewirkt: beim Verkauf gezählt, und die Restmenge
    bzw. der Vorrat gibt es noch – oder Menüs mit einem solchen Bestandteil."""
    if not order_ids:
        return set()
    rows = store.query("SELECT i.order_id, i.line_no, i.menu_line FROM order_items i JOIN orders o ON o.id=i.order_id "
                       "LEFT JOIN products p ON p.id=i.product_id "
                       f"WHERE i.order_id IN ({','.join('?' * len(order_ids))}) AND o.test=0 AND i.stock_from IS NOT NULL "
                       "AND ((i.stock_from=0 AND p.stock IS NOT NULL) OR i.stock_from IN (SELECT id FROM stock_pools))",
                       tuple(order_ids))
    return {(r["order_id"], n) for r in rows for n in (r["line_no"], r["menu_line"]) if n is not None}


# -- Schreiben: Bausteine für Bestellung und Storno (im selben Batch) ----------------------------------------------
def take_stmts(products: dict[int, dict], need: dict[int, int]) -> list:
    """Bestellung: Vorräte herunterzählen, nie unter 0 (und nie ablehnen)."""
    use: dict[int, int] = {}
    for pid, qty in need.items():
        p = products[pid]
        if p.get("pool_id"):
            use[p["pool_id"]] = use.get(p["pool_id"], 0) + qty * int(p.get("pool_use") or 0)
    return [("UPDATE stock_pools SET left_milli=MAX(0, left_milli-?) WHERE id=?", (m, k))
            for k, m in sorted(use.items()) if m > 0]


def back_stmts(items: list[tuple[dict, int]]) -> list:
    """Storno «Ware noch da»: (Bestellposition, Stück) zählen dort wieder hoch, woraus sie beim Verkauf gezählt haben.
    Gibt es die Restmenge oder den Vorrat nicht mehr, passiert nichts."""
    own: dict[int, int] = {}
    pool: dict[int, int] = {}
    for i, q in items:
        if i["stock_from"]:
            pool[i["stock_from"]] = pool.get(i["stock_from"], 0) + q * (i["stock_use"] or 0)
        elif i["product_id"]:
            own[i["product_id"]] = own.get(i["product_id"], 0) + q
    return ([("UPDATE products SET stock=stock+? WHERE id=? AND stock IS NOT NULL", (q, k)) for k, q in sorted(own.items())]
            + [("UPDATE stock_pools SET left_milli=left_milli+? WHERE id=?", (m, k)) for k, m in sorted(pool.items())])


# -- Verwaltung -------------------------------------------------------------------------------------------------
class PoolIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    unit: str = Field(default="l", pattern="^(" + "|".join(UNITS) + ")$")
    left: float | None = Field(default=None, ge=0, le=MAX)      # None = unverändert (der Zähler läuft inzwischen weiter)
    warn: float | None = Field(default=None, ge=0, le=MAX)      # None = keine Warnung
    refill: float | None = Field(default=None, gt=0, le=MAX)    # None = kein Knopf zum Auffüllen


class FillIn(BaseModel):
    key: str = Field(min_length=8, max_length=64)               # gleiche Nummer nochmals = nicht nochmals auffüllen
    add: float = Field(gt=0, le=MAX)


class LeftIn(BaseModel):
    left: float = Field(ge=0, le=MAX)


def _name(p: PoolIn, store: Store, pid: int | None = None) -> str:
    name = " ".join(p.name.split())
    if not name:
        raise HTTPException(422, t("err.pool.name"))
    if store.scalar("SELECT 1 FROM stock_pools WHERE name=? AND id IS NOT ?", (name, pid)):
        raise HTTPException(409, t("err.pool.exists", name=name))
    return name


def _get(store: Store, pid: int) -> dict:
    row = store.query_one("SELECT * FROM stock_pools WHERE id=?", (pid,))
    if not row:
        raise HTTPException(404, t("err.pool.unknown"))
    return row


def fill(store: Store, pid: int, f: FillIn, actor: str) -> None:
    """Auffüllen: zählt dazu. Kommt dieselbe Anfrage nochmals (Antwort ging verloren), passiert nichts – auch wenn
    inzwischen jemand anders aufgefüllt hat: jede Nummer steht einmal in stock_fills, alles in einem Batch."""
    p, m = _get(store, pid), milli(f.add)
    try:
        store.batch([("INSERT INTO stock_fills(pool_id, key, created_at) VALUES (?,?,?)", (pid, f.key, now_iso())),
                     ("UPDATE stock_pools SET left_milli=MIN(left_milli+?, ?) WHERE id=?", (m, MAX * 1000, pid)),
                     lb.audit_stmt(actor, "pool_fill", pool=pid, name=p["name"], add=units(m), unit=p["unit"])],
                    transaction=True)
    except StoreError as e:
        if not (e.is_unique_violation and e.index == 0):
            raise


def set_left(store: Store, pid: int, left: float, actor: str) -> None:
    p = _get(store, pid)
    store.batch([("UPDATE stock_pools SET left_milli=? WHERE id=?", (milli(left), pid)),
                 lb.audit_stmt(actor, "pool_set", pool=pid, name=p["name"], left=units(milli(left)), unit=p["unit"],
                               before=units(p["left_milli"]))], transaction=True)


@admin_router.get("/pools")
async def pools_list():
    return {"pools": await db(load, rt.store)}


@admin_router.post("/pools")
async def pool_create(p: PoolIn, request: Request):
    from .ledger import actor_of

    def run():
        name = _name(p, rt.store)
        res = rt.store.batch([
            ("INSERT INTO stock_pools(name, unit, left_milli, warn_milli, refill_milli, created_at) VALUES (?,?,?,?,?,?) "
             "RETURNING id", (name, p.unit, milli(p.left or 0), None if p.warn is None else milli(p.warn),
                              None if p.refill is None else milli(p.refill), now_iso())),
            lb.audit_stmt(actor_of(request), "pool_set", name=name, left=p.left or 0, unit=p.unit, warn=p.warn,
                          refill=p.refill)], transaction=True)
        return res[0].rows[0]["id"]
    return {"id": await db(run)}


@admin_router.put("/pools/{pid}")
async def pool_update(pid: int, p: PoolIn, request: Request):
    from .ledger import actor_of

    def run():
        old = _get(rt.store, pid)
        name = _name(p, rt.store, pid)
        left = None if p.left is None else milli(p.left)
        rt.store.batch([
            ("UPDATE stock_pools SET name=?, unit=?, left_milli=COALESCE(?, left_milli), warn_milli=?, refill_milli=? "
             "WHERE id=?", (name, p.unit, left, None if p.warn is None else milli(p.warn),
                            None if p.refill is None else milli(p.refill), pid)),
            lb.audit_stmt(actor_of(request), "pool_set", pool=pid, name=name, unit=p.unit, warn=p.warn, refill=p.refill,
                          **({} if left is None else {"left": units(left), "before": units(old["left_milli"])}))],
            transaction=True)
    await db(run)
    return {"ok": True}


@admin_router.delete("/pools/{pid}")
async def pool_delete(pid: int, request: Request):
    """Löschen: die Produkte darin sind danach wieder «ohne Bestand»."""
    from .ledger import actor_of

    def run():
        p = _get(rt.store, pid)
        rt.store.batch([("UPDATE products SET pool_id=NULL, pool_use=NULL WHERE pool_id=?", (pid,)),
                        ("DELETE FROM stock_fills WHERE pool_id=?", (pid,)),
                        ("DELETE FROM stock_pools WHERE id=?", (pid,)),
                        lb.audit_stmt(actor_of(request), "pool_delete", pool=pid, name=p["name"])], transaction=True)
    await db(run)
    return {"ok": True}


@admin_router.post("/pools/{pid}/fill")
async def pool_fill(pid: int, f: FillIn, request: Request):
    from .ledger import actor_of
    await db(fill, rt.store, pid, f, actor_of(request))
    return {"ok": True}


# -- Handy mit der Rolle «Festleitung» ----------------------------------------------------------------------------
async def _lead(request: Request) -> str:
    from .ledger import _app_name
    info = devices.client_cert(request)
    if not info or await db(lb.device_role, rt.store, info) != "lead":
        raise HTTPException(403, t("err.stock.no_right"))
    return f"device:{lb.device_label(info['name'], _app_name(request))}"


@router.post("/api/phone/pools/{pid}/fill", dependencies=[Depends(devices.phone_only)])
async def phone_fill(pid: int, f: FillIn, request: Request):
    from . import stock
    await db(fill, rt.store, pid, f, await _lead(request))
    return {"ok": True, **await db(stock.availability, rt.store)}


@router.post("/api/phone/pools/{pid}/left", dependencies=[Depends(devices.phone_only)])
async def phone_left(pid: int, x: LeftIn, request: Request):
    from . import stock
    await db(set_left, rt.store, pid, x.left, await _lead(request))
    return {"ok": True, **await db(stock.availability, rt.store)}
