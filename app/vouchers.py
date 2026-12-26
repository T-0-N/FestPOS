"""Gutscheine (F1, optional): Wertgutscheine (z.B. CHF 20.–, Rest bleibt gültig) und Produktgutscheine (z.B. «1× Bier
5dl», einmal gültig), gedruckt mit QR. An der Kasse unter «Mehr …» per QR oder Code eingelöst.

Ein eingelöster Gutschein ist eine Teilzahlung der Bestellung (order_payments, Zahlart «voucher»). Den Schlüssel schickt
das Handheld mit (key): kam die Antwort nicht an, meldet derselbe Schlüssel nochmals dieselbe Einlösung, statt «schon
eingelöst» – sonst kassierte die Bedienung den Betrag ein zweites Mal. Ältere Apps ohne Schlüssel: Schlüssel vom Server.
der Rest wird wie immer bezahlt, der Tagesabschluss zählt «Gutschein» als eigene Zahlart (nicht im Bargeld), der Export
bucht auf das Konto «Gutscheine». Diese Teilzahlung nimmt das Handheld beim Abgleich seiner Teilzahlungen nie zurück
(ledger.set_order_payments) – zurück geht sie nur, wenn die ganze Bestellung storniert wird (Storno: Wert zurück).

Tabellen vouchers (Code, Art, Wert bzw. Produkt, Rest, gültig bis, Notiz) und voucher_uses (Einlösung: Bestellung,
Betrag, Schlüssel). Der Rest wird im Schreibbefehl geprüft (zwei Handhelds zugleich lösen nie mehr ein, als da ist).
"""
from __future__ import annotations

import json
import secrets
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import devices, i18n, ledger_base as lb
from .core import admin, current_user, db, rt
from .store import Store, StoreError, now_iso

router = APIRouter()
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"               # ohne 0/O, 1/I
MAX_CREATE = 500
STATE_ERR = {"used": "err.voucher.used", "expired": "err.voucher.expired", "voided": "err.voucher.voided"}


def enabled(store: Store) -> bool:
    return store.setting("vouchers_enabled", "0") == "1"


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(8))
    return f"GS-{raw[:4]}-{raw[4:]}"


def norm(code: str) -> str:
    """Eingabe oder QR («festpos-gutschein:GS-…» oder nur der Code) -> GS-XXXX-XXXX."""
    c = code.strip().upper()
    if ":" in c:
        c = c.rsplit(":", 1)[1]
    c = "".join(ch for ch in c if ch.isalnum()).translate(str.maketrans("01", "OI"))
    if len(c) == 10 and c.startswith("GS"):              # «GS» nur als Vorsilbe (der Code selbst kann so beginnen)
        c = c[2:]
    return f"GS-{c[:4]}-{c[4:8]}" if len(c) == 8 else ""


def _public(v: dict, store: Store, names: dict[int, str] | None = None) -> dict:
    if names is not None:                                  # Liste: Namen einmal geladen
        prod = {"name": names[v["product_id"]]} if v["product_id"] in names else None
    else:
        prod = store.query_one("SELECT name FROM products WHERE id=?", (v["product_id"],)) if v["product_id"] else None
    return {"id": v["id"], "code": v["code"], "kind": v["kind"], "value_cents": v["value_cents"], "left_cents": v["left_cents"],
            "product_id": v["product_id"], "product": prod["name"] if prod else None, "used": bool(v["used"]),
            "note": v["note"] or "", "valid_until": v["valid_until"], "voided": bool(v["voided_at"]),
            "created_at": v["created_at"]}


def state(v: dict) -> str:
    if v["voided_at"]:
        return "voided"
    if v["valid_until"] and v["valid_until"] < date.today().isoformat():
        return "expired"
    if (v["kind"] == "value" and v["left_cents"] <= 0) or (v["kind"] == "product" and v["used"]):
        return "used"
    return "open"


# -- Einlösen am Handheld -----------------------------------------------------------------------------------------
class CheckIn(BaseModel):
    code: str = Field(min_length=4, max_length=80)
    client_uuid: str = Field(min_length=8, max_length=64)
    key: str | None = Field(default=None, pattern=r"^gs-[A-Za-z0-9_-]{8,60}$")   # vom Handheld: nochmals = dieselbe


# Eine Bestellung mit gültiger Rechnung wird über die Rechnung bezahlt: ein Gutschein darauf wäre doppelt verrechnet
NO_INVOICE = "NOT EXISTS(SELECT 1 FROM invoices WHERE order_id=? AND status<>'cancelled')"


def _order(store: Store, uuid: str) -> dict:
    o = store.query_one("SELECT id, total_cents, closing_id, tab_id, payment FROM orders WHERE client_uuid=?", (uuid,))
    if not o:
        raise HTTPException(404, i18n.t("err.voucher.order"))
    if o["closing_id"] or o["tab_id"] or o["payment"] in ("selfuse", "payrexx"):
        raise HTTPException(409, i18n.t("err.voucher.order_state"))
    if not store.scalar("SELECT " + NO_INVOICE, (o["id"],)):   # schon auf Rechnung: nicht doppelt
        raise HTTPException(409, i18n.t("err.voucher.order_state"))
    return o


def _open_cents(store: Store, oid: int) -> int:
    return int(store.scalar(
        "SELECT (SELECT total_cents FROM orders WHERE id=?) - COALESCE((SELECT SUM(amount_cents) FROM cancellations "
        "WHERE order_id=?), 0) - COALESCE((SELECT SUM(amount_cents) FROM order_payments WHERE order_id=? "
        "AND undone_at IS NULL), 0)", (oid, oid, oid)) or 0)


def _product_item(store: Store, oid: int, pid: int) -> dict | None:
    """Eine Position der Bestellung mit diesem Produkt, von der noch ein Stück frei ist (nicht storniert, nicht schon
    mit einem Produktgutschein bezahlt) -> {id, price_cents} oder None."""
    for it in store.query("SELECT id, qty, price_cents FROM order_items WHERE order_id=? AND product_id=? ORDER BY line_no",
                          (oid, pid)):
        gone = int(store.scalar("SELECT COALESCE(SUM(qty), 0) FROM cancellation_items WHERE item_id=?", (it["id"],)) or 0)
        used = int(store.scalar("SELECT COUNT(*) FROM voucher_uses WHERE item_id=? AND undone_at IS NULL", (it["id"],)) or 0)
        if it["qty"] - gone - used > 0:
            return it
    return None


def preview(store: Store, code: str, uuid: str) -> dict:
    """Was dieser Gutschein bei dieser Bestellung bringt (noch nichts gebucht)."""
    if not enabled(store):
        raise HTTPException(409, i18n.t("err.voucher.off"))
    c = norm(code)
    v = store.query_one("SELECT * FROM vouchers WHERE code=?", (c,)) if c else None
    if not v:
        raise HTTPException(404, i18n.t("err.voucher.unknown"))
    st = state(v)
    if st != "open":
        raise HTTPException(409, i18n.t(STATE_ERR[st]))
    o = _order(store, uuid)
    open_cents = _open_cents(store, o["id"])
    if open_cents <= 0:
        raise HTTPException(409, i18n.t("err.voucher.nothing_open"))
    if v["kind"] == "value":
        cents, item = min(v["left_cents"], open_cents), None
    else:
        item = _product_item(store, o["id"], v["product_id"])
        if not item:
            raise HTTPException(409, i18n.t("err.voucher.no_product", name=_public(v, store)["product"] or "?"))
        cents = min(int(item["price_cents"]), open_cents)
    return {"voucher": _public(v, store), "cents": cents, "item_id": item["id"] if item else None,
            "left_after": (v["left_cents"] - cents) if v["kind"] == "value" else 0, "open_after": open_cents - cents}


def _redeemed(store: Store, key: str, uuid: str) -> dict | None:
    """Einlösung mit diesem Schlüssel schon gebucht (Antwort verloren)? -> dieselbe Antwort nochmals, sonst None.
    Derselbe Schlüssel bei einer anderen Bestellung: 409."""
    r = store.query_one("SELECT p.amount_cents, o.client_uuid, v.code, v.kind, v.product_id, v.left_cents, pr.name AS product "
                        "FROM order_payments p JOIN orders o ON o.id=p.order_id JOIN voucher_uses u ON u.pay_key=p.key "
                        "JOIN vouchers v ON v.id=u.voucher_id LEFT JOIN products pr ON pr.id=v.product_id WHERE p.key=?",
                        (key,))
    if not r:
        return None
    if r["client_uuid"] != uuid:
        raise HTTPException(409, i18n.t("err.ledger.pay_key_used"))
    return {"key": key, "cents": r["amount_cents"], "code": r["code"], "left_after": r["left_cents"], "kind": r["kind"],
            "product": r["product"], "product_id": r["product_id"], "duplicate": True}


@router.post("/api/orders/voucher/check", dependencies=[Depends(devices.phone_only)])
async def phone_check(c: CheckIn):
    return await db(preview, rt.store, c.code, c.client_uuid)


@router.post("/api/orders/voucher", dependencies=[Depends(devices.phone_only)])
async def phone_redeem(c: CheckIn, request: Request):
    info = devices.client_cert(request) or {}
    who = f"device:{lb.device_label(info.get('name'), request.headers.get('X-Festpos-Device', '')[:60] or None) or '?'}"

    def run():
        try:
            return book()
        except HTTPException:
            # abgelehnt («eingelöst», «nichts offen» …): war es dieselbe Einlösung, zugleich von einer anderen Anfrage
            # mit diesem Schlüssel gebucht (Antwort verloren, nochmals gesendet)? Dann deren Ergebnis
            if c.key and (done := _redeemed(rt.store, c.key, c.client_uuid)):
                return done
            raise

    def book():
        st = rt.store
        if c.key and (done := _redeemed(st, c.key, c.client_uuid)):
            return done                               # schon gebucht, die Antwort ging verloren
        p = preview(st, c.code, c.client_uuid)
        v, cents = p["voucher"], p["cents"]
        oid = st.scalar("SELECT id FROM orders WHERE client_uuid=?", (c.client_uuid,))
        key = c.key or "gs-" + secrets.token_hex(10)
        ts = now_iso()
        # Rest und offener Betrag im Schreibbefehl: zwei Handhelds zugleich lösen nie mehr ein, als da ist. Beim
        # Produktgutschein ebenso das Stück: zwei Gutscheine zugleich bezahlen nie dasselbe Stück
        item = p["item_id"]
        item_free = (" AND (SELECT qty FROM order_items WHERE id=?) - COALESCE((SELECT SUM(qty) FROM cancellation_items "
                     "WHERE item_id=?), 0) - (SELECT COUNT(*) FROM voucher_uses WHERE item_id=? AND undone_at IS NULL) > 0"
                     if item else "")
        guard = ("CASE WHEN ? <= (SELECT total_cents FROM orders WHERE id=?) - COALESCE((SELECT SUM(amount_cents) FROM "
                 "cancellations WHERE order_id=?), 0) - COALESCE((SELECT SUM(amount_cents) FROM order_payments WHERE "
                 f"order_id=? AND undone_at IS NULL), 0) AND (SELECT closing_id FROM orders WHERE id=?) IS NULL AND {NO_INVOICE}{item_free} "
                 "THEN ? END")
        upd = ("UPDATE vouchers SET left_cents=left_cents-? WHERE id=? AND left_cents>=? AND voided_at IS NULL", (cents, v["id"], cents)) \
            if v["kind"] == "value" else ("UPDATE vouchers SET used=1 WHERE id=? AND used=0 AND voided_at IS NULL", (v["id"],))
        items = None                                  # Positionen kennt das Handheld (eigene Nummern)
        stmts = [upd,
                 (f"INSERT INTO order_payments(key, order_id, amount_cents, payment, tip_cents, items, by_device, created_at) "
                  f"SELECT ?,?,?,'voucher',0,?,?, {guard} WHERE changes() > 0",
                  (key, oid, cents, json.dumps(items) if items else None, who[:80], cents, oid, oid, oid, oid, oid,
                   *((item,) * 3 if item else ()), ts)),
                 ("INSERT INTO voucher_uses(voucher_id, order_id, item_id, cents, pay_key, created_at, by_who) "
                  "SELECT ?,?,?,?,?,?,? WHERE changes() > 0", (v["id"], oid, p["item_id"], cents, key, ts, who[:80])),
                 lb.audit_if_changed_stmt(who, "voucher_redeem", code=v["code"], order=oid, cents=cents)]   # nur wenn eingelöst
        try:
            res = st.batch(stmts, transaction=True)
        except StoreError as e:
            if e.is_unique_violation and c.key and (done := _redeemed(st, c.key, c.client_uuid)):
                return done                           # dieselbe Einlösung zugleich nochmals gesendet
            if "NOT NULL" in str(e):
                if item and _product_item(st, oid, v["product_id"]) is None:     # Stück inzwischen anders bezahlt
                    raise HTTPException(409, i18n.t("err.voucher.no_product", name=v["product"] or "?")) from None
                raise HTTPException(409, i18n.t("err.voucher.nothing_open")) from None
            raise
        if not res[0].rows_affected or not res[1].rows_affected:
            raise HTTPException(409, i18n.t("err.voucher.used"))
        return {"key": key, "cents": cents, "code": v["code"], "left_after": p["left_after"],
                "kind": v["kind"], "product": v["product"], "product_id": v["product_id"]}
    return await db(run)


def restore_for_order(store: Store, order_id: int) -> list:
    """Ganze Bestellung storniert: Gutscheine wieder gültig (Wert zurück, Produkt wieder offen). -> Schreibbefehle."""
    out = []
    for u in store.query("SELECT u.id, u.voucher_id, u.cents, u.pay_key, v.kind FROM voucher_uses u JOIN vouchers v "
                         "ON v.id=u.voucher_id WHERE u.order_id=? AND u.undone_at IS NULL", (order_id,)):
        ts = now_iso()
        out += [("UPDATE vouchers SET left_cents=left_cents+? WHERE id=? AND kind='value'", (u["cents"], u["voucher_id"])),
                ("UPDATE vouchers SET used=0 WHERE id=? AND kind='product'", (u["voucher_id"],)),
                ("UPDATE voucher_uses SET undone_at=? WHERE id=?", (ts, u["id"])),
                ("UPDATE order_payments SET undone_at=? WHERE key=? AND undone_at IS NULL", (ts, u["pay_key"]))]
    return out


# -- Verwaltung (Recht «Produkte») ----------------------------------------------------------------------------------
class CreateIn(BaseModel):
    kind: str = Field(pattern="^(value|product)$")
    value_cents: int = Field(default=0, ge=0, le=1_000_000)
    product_id: int | None = None
    count: int = Field(default=1, ge=1, le=MAX_CREATE)
    note: str = Field(default="", max_length=80)
    valid_until: str = Field(default="", pattern=r"^(|\d{4}-\d{2}-\d{2})$")


def _who(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "?"


@admin_router.get("/vouchers")
async def list_vouchers():
    def run():
        rows = rt.store.query("SELECT * FROM vouchers ORDER BY id DESC LIMIT 2000")
        names = {r["id"]: r["name"] for r in rt.store.query("SELECT id, name FROM products")}
        out = []
        for v in rows:
            d = _public(v, rt.store, names)
            d["state"] = state(v)
            out.append(d)
        return {"vouchers": out, "enabled": enabled(rt.store)}
    return await db(run)


@admin_router.post("/vouchers")
async def create(c: CreateIn, request: Request):
    if c.kind == "value" and c.value_cents <= 0:
        raise HTTPException(422, i18n.t("err.voucher.value"))
    if c.kind == "product" and not c.product_id:
        raise HTTPException(422, i18n.t("err.voucher.product"))

    def run():
        st = rt.store
        if c.kind == "product" and not st.query_one("SELECT id FROM products WHERE id=?", (c.product_id,)):
            raise HTTPException(404, i18n.t("err.voucher.product"))
        ts, note = now_iso(), " ".join(c.note.split()) or None
        codes = []
        while len(codes) < c.count:
            code = new_code()
            if code not in codes and not st.scalar("SELECT 1 FROM vouchers WHERE code=?", (code,)):
                codes.append(code)
        st.batch([("INSERT INTO vouchers(code, kind, value_cents, left_cents, product_id, note, valid_until, created_at) "
                   "VALUES (?,?,?,?,?,?,?,?)", (code, c.kind, c.value_cents if c.kind == "value" else 0,
                                                c.value_cents if c.kind == "value" else 0,
                                                c.product_id if c.kind == "product" else None, note, c.valid_until or None, ts))
                  for code in codes] + [lb.audit_stmt(_who(request), "voucher_create", kind=c.kind, count=c.count,
                                                      value=c.value_cents, product=c.product_id, note=note)],
                 transaction=True)
        return codes
    return {"codes": await db(run)}


@admin_router.post("/vouchers/{vid}/void")
async def void(vid: int, request: Request):
    r = await db(rt.store.batch, [("UPDATE vouchers SET voided_at=? WHERE id=? AND voided_at IS NULL", (now_iso(), vid)),
                                  lb.audit_if_changed_stmt(_who(request), "voucher_void", id=vid)], True)
    if not r[0].rows_affected:
        raise HTTPException(404, i18n.t("err.voucher.unknown"))
    return {"ok": True}


class PrintIn(BaseModel):
    printer_id: int
    ids: list[int] = Field(min_length=1, max_length=MAX_CREATE)


@admin_router.post("/vouchers/print")
async def print_vouchers(p: PrintIn, request: Request):
    """Gutscheine als QR-Bons (über die Warteschlange; ein Gutschein ist so gut wie Bargeld – darum im Protokoll)."""
    from . import print_service as ps

    def run():
        if p.printer_id not in ps.load_printers(rt.store):
            raise HTTPException(404, i18n.t("err.printer.not_found"))
        ids = sorted(set(p.ids))
        have = {r["id"] for r in rt.store.query(f"SELECT id FROM vouchers WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))}
        if set(ids) - have:
            raise HTTPException(404, i18n.t("err.voucher.unknown"))
        ts = now_iso()
        rt.store.batch([("INSERT INTO print_jobs(station_id, printer_id, kind, note, created_at) VALUES (?,?,'voucher',?,?)",
                         (p.printer_id, p.printer_id, str(i), ts)) for i in ids]
                       + [lb.audit_stmt(_who(request), "voucher_print", count=len(ids), printer=p.printer_id)])
        return len(ids)
    return {"jobs": await db(run)}
