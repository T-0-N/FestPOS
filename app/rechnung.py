"""Zahlart «auf Rechnung» mit QR-Rechnung (T58).

Eine Bestellung (ohne offenen Tisch, ohne Teilzahlungen) bekommt eine Rechnung mit fortlaufender Nummer, Empfänger
(Name und Adresse) und Zahlteil mit Swiss QR Code nach den Angaben des Betreibers (IBAN bzw. QR-IBAN, Name und
Adresse). Die Zahlart der Bestellung wird «Rechnung» – im Kassensturz kein Bargeld. Offene Posten bleiben in der
Verwaltung, bis sie als bezahlt markiert sind (von Hand oder über den Abgleich mit einer camt.054-Datei der Bank).

Die Rechnung speichert ihre Positionen (Stand beim Erstellen): sie bleibt lesbar, auch wenn die Bestellungen später
gelöscht werden. Empfänger sind Personendaten (DSG) – sie gehören ins Archiv und werden mit der Saison gelöscht.
Ob Rechnung und Zahlteil den Vorgaben von Bank und MWST genügen, prüft der Betreiber (T47) – FestPOS rechnet nur
mit den eingetragenen Angaben, ohne Gewähr.
"""
from __future__ import annotations

import io
import json
import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import pdf_font  # Zahlteil mit der eingebauten Helvetica, Zeichen umgeschrieben (R67)
from . import devices, ledger_base as lb
from .core import admin, current_user, db, rt
from .i18n import t
from .store import Stmt, Store, StoreError, now_iso

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
router = APIRouter()                                     # Handheld: Zahlart «Rechnung» mit Empfänger

KEY = "invoice_cfg"
DEFAULT_DAYS = 30
MAX_CAMT = 5 * 1024 * 1024
_ALNUM = re.compile(r"^[A-Za-z0-9]*$")


# -- IBAN und Referenzen ----------------------------------------------------------------------------------
def iban_norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "").upper()


def iban_ok(iban: str) -> bool:
    """Prüfziffer (ISO 13616, Modulo 97); für die QR-Rechnung nur CH und LI mit 21 Zeichen."""
    v = iban_norm(iban)
    if not re.fullmatch(r"(CH|LI)\d{2}[0-9A-Z]{17}", v):
        return False
    num = "".join(str(int(ch, 36)) for ch in v[4:] + v[:4])
    return int(num) % 97 == 1


def is_qr_iban(iban: str) -> bool:
    """QR-IBAN: Institutsnummer (Stelle 5–9) 30000–31999 – dann ist eine QR-Referenz (QRR) nötig."""
    v = iban_norm(iban)
    return len(v) == 21 and v[4:9].isdigit() and 30000 <= int(v[4:9]) <= 31999


_MOD10 = (0, 9, 4, 6, 8, 2, 7, 1, 3, 5)


def mod10(digits: str) -> int:
    """Prüfziffer der QR-Referenz (Modulo 10 rekursiv)."""
    carry = 0
    for d in digits:
        carry = _MOD10[(carry + int(d)) % 10]
    return (10 - carry) % 10


def qrr(prefix: str, no: int) -> str:
    body = f"{prefix}{no:0{26 - len(prefix)}d}"
    return body + str(mod10(body))


def scor(prefix: str, no: int) -> str:
    """Creditor Reference (ISO 11649): RF + 2 Prüfziffern + Referenz (höchstens 21 Zeichen)."""
    body = f"{prefix}{no:08d}".upper()
    num = int("".join(str(int(ch, 36)) for ch in body + "RF00"))
    return f"RF{98 - num % 97:02d}{body}"


def ref_ok(ref: str) -> bool:
    r = ref.replace(" ", "").upper()
    if r.startswith("RF"):
        return int("".join(str(int(ch, 36)) for ch in r[4:] + r[:4])) % 97 == 1
    return len(r) == 27 and r.isdigit() and mod10(r[:26]) == int(r[26])


def ref_pretty(ref: str) -> str:
    """Zur Anzeige: QRR 2+5×5 Ziffern, RF in Vierergruppen."""
    if not ref:
        return ""
    if ref.startswith("RF"):
        return " ".join(ref[i:i + 4] for i in range(0, len(ref), 4))
    return ref[:2] + " " + " ".join(ref[i:i + 5] for i in range(2, len(ref), 5))


# -- Einstellungen ----------------------------------------------------------------------------------------
class Party(BaseModel):
    name: str = Field(min_length=1, max_length=70)
    street: str = Field(default="", max_length=70)
    house_no: str = Field(default="", max_length=16)
    zip: str = Field(min_length=1, max_length=16)
    town: str = Field(min_length=1, max_length=35)
    country: str = Field(default="CH", pattern=r"^[A-Z]{2}$")


class Config(Party):
    iban: str = Field(min_length=15, max_length=34)
    ref_prefix: str = Field(default="", max_length=10)     # Kunden-Identifikation der Bank (nur Ziffern bei QR-IBAN)
    days: int = Field(default=DEFAULT_DAYS, ge=0, le=180)  # zahlbar innert Tagen
    text: str = Field(default="", max_length=300)          # Text unter den Positionen (z.B. Dank, Kontakt)


def config(store: Store) -> dict | None:
    try:
        c = json.loads(store.setting(KEY) or "null")
    except ValueError:
        return None
    return c if isinstance(c, dict) and c.get("iban") else None


def creditor_of(store: Store, inv: dict) -> dict | None:
    """Konto und Adresse der Rechnung, wie beim Erstellen (ältere Rechnungen: die aktuellen Einstellungen). Eine
    spätere Änderung (z. B. QR-IBAN statt IBAN) gilt nur für neue Rechnungen – sonst passt die Referenz nicht mehr."""
    try:
        c = json.loads(inv.get("creditor") or "null")
    except ValueError:
        c = None
    return c if isinstance(c, dict) and c.get("iban") else config(store)


def _clean(s: str) -> str:
    return " ".join((s or "").split())


def _sps_ok(ch: str) -> bool:
    """Zeichensatz der Swiss Payment Standards für den QR-Code: Basic Latin, Latin-1, Latin Extended-A, Ș ș Ț ț, €."""
    c = ord(ch)
    return 0x20 <= c <= 0x7E or 0xA0 <= c <= 0x17F or 0x218 <= c <= 0x21B or c == 0x20AC


def check_chars(*texts: str) -> None:
    """Name, Adresse und Mitteilung kommen in den QR-Code: andere Zeichen (Emojis, andere Schriften) lehnen manche
    Bank-Apps ab – lieber gleich beim Erfassen sagen, welches Zeichen nicht geht."""
    for s in texts:
        bad = next((ch for ch in _clean(s) if not _sps_ok(ch)), None)
        if bad is not None:
            raise HTTPException(422, t("err.invoice.charset", char=bad))


def _check_party(to: Party, message: str = "") -> None:
    check_chars(to.name, to.street, to.house_no, to.zip, to.town, message)


# -- Rechnung erstellen ------------------------------------------------------------------------------------
def order_lines(store: Store, order_id: int) -> tuple[dict, list[dict]]:
    """Bestellung und offene Positionen (nach Storno) -> (Bestellung, [{name, qty, price, amount, vat_code, vat_bp}])."""
    o = store.query_one("SELECT * FROM orders WHERE id=?", (order_id,))
    if not o:
        raise HTTPException(404, t("err.ledger.order_unknown"))
    items = store.query("SELECT i.id, i.name, i.options, i.price_cents, i.qty, i.vat_code, i.vat_bp, i.menu_line, "
                        "COALESCE((SELECT SUM(ci.qty) FROM cancellation_items ci WHERE ci.item_id=i.id), 0) AS cq, "
                        "COALESCE((SELECT SUM(ci.amount_cents) FROM cancellation_items ci WHERE ci.item_id=i.id), 0) AS ca "
                        "FROM order_items i WHERE i.order_id=? ORDER BY i.line_no, i.id", (order_id,))
    out = []
    for i in items:
        qty, amount = i["qty"] - i["cq"], i["price_cents"] * i["qty"] - i["ca"]
        if amount == 0 and (qty <= 0 or i["menu_line"] is not None or i["price_cents"] == 0):
            continue
        name = i["name"] + (f" ({i['options']})" if i["options"] else "")
        out.append({"name": name, "qty": qty, "price": i["price_cents"], "amount": amount,
                    "vat_code": i["vat_code"], "vat_bp": i["vat_bp"]})
    return o, out


# über Payrexx bezahlt (bestätigt und nicht ganz zurückerstattet): keine Rechnung, nicht zweimal verrechnen.
# Zählt nur ausgeführte Rückerstattungen (refunded_cents) – nicht offene, unklare oder fehlgeschlagene Aufträge wie
# REFUNDED_SQL. Voll zurückerstattet: Die Verwaltung ändert die Zahlart und kann dann eine Rechnung erstellen.
PAYREXX_PAID = ("SELECT 1 FROM payrexx_payments p WHERE p.order_id=? AND p.status='confirmed' "
                "AND p.amount_cents > p.refunded_cents AND p.test=(SELECT test FROM orders WHERE id=p.order_id)")


def _check_order(store: Store, o: dict) -> None:
    if o["test"]:
        raise HTTPException(409, t("err.invoice.test"))
    if o["tab_id"]:
        raise HTTPException(409, t("err.invoice.tab"))
    if store.scalar("SELECT COUNT(*) FROM order_payments WHERE order_id=? AND undone_at IS NULL", (o["id"],)):
        raise HTTPException(409, t("err.invoice.split"))
    if o["closing_id"] and o["payment"] != "invoice":      # abgeschlossen: Zahlart lässt sich nicht mehr ändern
        raise HTTPException(409, t("err.invoice.closed"))
    if store.scalar("SELECT COUNT(*) FROM invoices WHERE order_id=? AND status<>'cancelled'", (o["id"],)):
        raise HTTPException(409, t("err.invoice.exists"))
    if o["payment"] == "payrexx" or store.scalar(PAYREXX_PAID, (o["id"],)):   # nicht zweimal verrechnen
        raise HTTPException(409, t("err.invoice.paid"))


def _next(store: Store, cfg: dict) -> tuple[int, str, str, str]:
    """Nummer, Referenz, Referenzart und Fälligkeit der nächsten Rechnung."""
    due = (date.today() + timedelta(days=int(cfg.get("days", DEFAULT_DAYS)))).isoformat()
    qr = is_qr_iban(cfg["iban"])
    floor = int(store.setting("invoice_no_floor", "0") or 0)       # nach dem Saison-Abschluss: Nummern nie doppelt
    no = max(int(store.scalar("SELECT COALESCE(MAX(id), 0) FROM invoices") or 0), floor) + 1
    ref = qrr(cfg.get("ref_prefix", ""), no) if qr else scor(cfg.get("ref_prefix", ""), no)
    return no, ref, "QRR" if qr else "SCOR", due


def _record(store: Store, no: int, ref: str, ref_type: str, due: str, to: Party, message: str, actor: str | None,
            amount: int, lines: list[dict], **extra) -> dict:
    to_d = {k: _clean(v) for k, v in to.model_dump().items()}
    return {"id": no, **extra, "created_at": now_iso(), "by_user": actor, **{f"to_{k}": v for k, v in to_d.items()},
            "amount_cents": amount, "currency": store.setting("currency", "CHF") or "CHF", "ref_type": ref_type,
            "reference": ref, "due_date": due, "message": _clean(message)[:140] or None,
            "lines": json.dumps(lines, ensure_ascii=False), "status": "open",
            "creditor": json.dumps(config(store), ensure_ascii=False)}     # Vereinsangaben beim Erstellen


def _insert_stmt(rec: dict) -> Stmt:
    cols = list(rec)
    return f"INSERT INTO invoices({', '.join(cols)}) VALUES ({','.join('?' * len(cols))})", tuple(rec.values())


def create(store: Store, order_id: int, to: Party, message: str, actor: str | None) -> dict:
    cfg = config(store)
    if not cfg:
        raise HTTPException(409, t("err.invoice.no_config"))
    _check_party(to, message)
    n_cancel = int(store.scalar("SELECT COUNT(*) FROM cancellations WHERE order_id=?", (order_id,)) or 0)  # vor den Positionen
    o, lines = order_lines(store, order_id)
    _check_order(store, o)
    amount = sum(x["amount"] for x in lines)
    if amount <= 0:
        raise HTTPException(409, t("err.invoice.zero"))
    no, ref, ref_type, due = _next(store, cfg)
    rec = _record(store, no, ref, ref_type, due, to, message, actor, amount, lines,
                  order_id=o["id"], order_no=o["id"], order_at=o["created_at"])
    cols = list(rec)
    # created_at nur, solange die Bestellung offen ist (oder schon auf Rechnung), nicht über Payrexx bezahlt und noch
    # im gelesenen Stand (kein neues Storno, keine Teilzahlung, keinem Tisch zugeordnet): ändert sich das inzwischen,
    # wird es NULL und die ganze Transaktion scheitert (NOT NULL)
    marks = ",".join("(SELECT ? WHERE EXISTS(SELECT 1 FROM orders WHERE id=? AND (closing_id IS NULL OR "
                     "payment='invoice') AND COALESCE(payment, '')<>'payrexx' AND tab_id IS NULL) AND NOT EXISTS("
                     + PAYREXX_PAID + ") AND NOT EXISTS(SELECT 1 FROM order_payments WHERE order_id=? AND undone_at "
                     "IS NULL) AND (SELECT COUNT(*) FROM cancellations WHERE order_id=?)=?)" if c == "created_at" else "?"
                     for c in cols)
    vals = [x for c, v in rec.items()
            for x in ((v, o["id"], o["id"], o["id"], o["id"], n_cancel) if c == "created_at" else (v,))]
    stmts = [(f"INSERT INTO invoices({', '.join(cols)}) VALUES ({marks})", tuple(vals))]
    if o["payment"] != "invoice":
        stmts.append(("UPDATE orders SET payment='invoice' WHERE id=? AND closing_id IS NULL", (o["id"],)))
        stmts.append(lb.audit_if_changed_stmt(actor, "payment", order=o["id"], old=o["payment"], new="invoice"))
    stmts.append(lb.audit_stmt(actor, "invoice_create", invoice=no, order=o["id"], amount=amount))
    try:
        store.batch(stmts, transaction=True)
    except StoreError as e:
        if e.is_unique_violation:                          # gleichzeitig erstellt: nochmals versuchen lassen
            raise HTTPException(409, t("err.invoice.busy")) from None
        if "NOT NULL" in str(e) and "created_at" in str(e):  # inzwischen abgeschlossen oder mit Karte bezahlt
            paid = store.scalar("SELECT 1 FROM orders WHERE id=? AND payment='payrexx'", (o["id"],)) or store.scalar(
                PAYREXX_PAID, (o["id"],))
            if paid:
                raise HTTPException(409, t("err.invoice.paid")) from None
            if store.scalar("SELECT 1 FROM orders WHERE id=? AND closing_id IS NOT NULL AND payment<>'invoice'", (o["id"],)):
                raise HTTPException(409, t("err.invoice.closed")) from None
            raise HTTPException(409, t("err.invoice.changed")) from None
        raise
    return public(store.query_one("SELECT * FROM invoices WHERE id=?", (no,)) or {})


def tab_lines(store: Store, tab_id: int) -> list[dict]:
    """Alle Positionen eines Tisches nach Storno, gleiche zusammengefasst (Name, Optionen, Preis, MWST)."""
    merged: dict[tuple, dict] = {}
    for r in store.query("SELECT id FROM orders WHERE tab_id=? ORDER BY id", (tab_id,)):
        for x in order_lines(store, r["id"])[1]:
            k = (x["name"], x["price"], x["vat_code"], x["vat_bp"])
            m = merged.setdefault(k, {**x, "qty": 0, "amount": 0})
            m["qty"] += x["qty"]
            m["amount"] += x["amount"]
    return [x for x in merged.values() if x["amount"] or x["qty"]]


def create_for_tab(store: Store, tab_id: int, to: Party, message: str, actor: str | None) -> dict:
    """Sammelrechnung für einen offenen Tisch (T58): der offene Rest wird als Zahlung «Rechnung» gebucht und der Tisch
    geschlossen; die Rechnung zeigt alle Positionen und zieht ab, was schon bezahlt ist."""
    from . import tabs as tabs_mod
    cfg = config(store)
    if not cfg:
        raise HTTPException(409, t("err.invoice.no_config"))
    _check_party(to, message)
    tab = store.query_one("SELECT * FROM tabs WHERE id=?", (tab_id,))
    if not tab:
        raise HTTPException(404, t("err.tab.unknown"))
    if tab["test"]:
        raise HTTPException(409, t("err.invoice.test"))
    if tab["closed_at"]:
        raise HTTPException(409, t("err.tab.closed"))
    s = tabs_mod._sums(store, [tab_id])[tab_id]
    if s["open"] <= 0:
        raise HTTPException(409, t("err.invoice.zero"))
    lines = tab_lines(store, tab_id)
    if s["paid"]:
        lines.append({"name": t("ledger.invoice.paid_before"), "qty": 1, "price": -s["paid"], "amount": -s["paid"],
                      "vat_code": None, "vat_bp": None})
    first = store.query_one("SELECT MIN(created_at) AS at FROM orders WHERE tab_id=?", (tab_id,)) or {}
    no, ref, ref_type, due = _next(store, cfg)
    rec = _record(store, no, ref, ref_type, due, to, message, actor, s["open"], lines, tab_id=tab_id,
                  tab_label=tab["table_label"], order_at=first.get("at"))
    # Zahlung «Rechnung», Rechnung und Schliessen des Tischs in EINER Transaktion: alles oder nichts. Die Zahlung nur,
    # solange der Tisch derselbe ist wie beim Lesen (sonst stimmten Positionen und Betrag nicht überein); alles
    # Weitere nur, wenn die Zahlung in diesem Batch gebucht wurde.
    key = f"invoice-{no}"
    same, same_args = tabs_mod._same_state(tab_id, s)
    paid_here = ("EXISTS (SELECT 1 FROM tab_payments WHERE key=?)", (key,))
    pay = ("INSERT INTO tab_payments(key, tab_id, amount_cents, payment, tip_cents, by_user, created_at) "
           f"SELECT ?,?,?,'invoice',0,?,? WHERE EXISTS (SELECT 1 FROM tabs WHERE id=? AND closed_at IS NULL) "
           f"AND {same} AND ? <= {tabs_mod.LIMIT_SQL}",
           (key, tab_id, s["open"], actor, now_iso(), tab_id, *same_args, s["open"], *tabs_mod.limit_args(tab_id)))
    ins, ins_args = _insert_stmt(rec)
    n = len(rec)
    stmts = [pay, (ins.replace(f"VALUES ({','.join('?' * n)})", f"SELECT {','.join('?' * n)} WHERE {paid_here[0]}"),
                   (*ins_args, *paid_here[1]))]
    for audit in (lb.audit_stmt(actor, "invoice_create", invoice=no, tab=tab_id, table=tab["table_label"],
                                amount=s["open"]),
                  lb.audit_stmt(actor, "tab_pay", tab=tab_id, table=tab["table_label"], amount=s["open"],
                                payment="invoice", tip=0, test=False)):
        stmts.append((audit[0].replace(" VALUES (?,?,?,?)", f" SELECT ?,?,?,? WHERE {paid_here[0]}"),
                      (*audit[1], *paid_here[1])))
    kinds = {r["payment"] for r in store.query("SELECT DISTINCT payment FROM tab_payments WHERE tab_id=? AND "
                                                "undone_at IS NULL", (tab_id,))} | {"invoice"}
    stmts += tabs_mod.close_stmts(tab, {**s, "paid": s["paid"] + s["open"], "open": 0}, actor or "?", now_iso(), kinds)
    # Sicherung: gebucht, aber nicht geschlossen darf es nie geben – NOT NULL bricht dann die ganze Transaktion ab
    stmts += [("INSERT INTO settings(key, value) VALUES ('invoice_guard', (SELECT 'ok' WHERE NOT "
               f"{paid_here[0]} OR EXISTS (SELECT 1 FROM tabs WHERE id=? AND closed_at IS NOT NULL))) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (*paid_here[1], tab_id)),
              ("DELETE FROM settings WHERE key='invoice_guard'", ())]
    try:
        res = store.batch(stmts, transaction=True)
    except StoreError as e:
        if e.is_unique_violation:
            raise HTTPException(409, t("err.invoice.busy")) from None
        if "NOT NULL" in str(e):
            raise HTTPException(409, t("err.tab.changed")) from None
        raise
    if not res[0].rows_affected:                           # inzwischen bestellt, bezahlt oder geschlossen: nichts gebucht
        raise HTTPException(409, t("err.tab.changed"))
    return public(store.query_one("SELECT * FROM invoices WHERE id=?", (no,)) or {})


def remind(store: Store, iid: int, actor: str | None) -> dict:
    """Zahlungserinnerung (T58): zählt hoch und hält das Datum fest; das PDF (?erinnerung=1) zeigt sie. Gebühren und
    Verzugszins setzt FestPOS keine – das entscheidet der Betreiber."""
    res = store.batch([("UPDATE invoices SET reminders=reminders+1, reminded_at=? WHERE id=? AND status='open'",
                        (now_iso(), iid)),
                       lb.audit_if_changed_stmt(actor, "invoice_reminder", invoice=iid)], transaction=True)
    if not res[0].rows_affected:
        if not store.query_one("SELECT 1 FROM invoices WHERE id=?", (iid,)):
            raise HTTPException(404)
        raise HTTPException(409, t("err.invoice.not_open"))
    return public(store.query_one("SELECT * FROM invoices WHERE id=?", (iid,)) or {})


# -- Handheld: «auf Rechnung» wählen ---------------------------------------------------------------------
def phone_request(store: Store, client_uuid: str, name: str, actor: str) -> dict:
    """Zahlart «Rechnung» vom Handheld (T58): nur der Name des Empfängers (orders.invoice_to); Adresse und QR-Rechnung
    erstellt der Kassier in der Verwaltung. Dieselben Regeln wie beim Erstellen (ganze Bestellung, kein offener Tisch,
    keine Übung). Der Name steht nicht im Protokoll (Personendaten, DSG) – nur bei der Bestellung."""
    if not config(store):
        raise HTTPException(409, t("err.invoice.no_config"))
    o = store.query_one("SELECT * FROM orders WHERE client_uuid=?", (client_uuid,))
    if not o:
        raise HTTPException(404, t("err.ledger.order_unknown"))
    _check_order(store, o)
    name = _clean(name)[:70]
    if not name:
        raise HTTPException(422, t("err.invoice.name"))
    # dieselbe Bedingung in der Änderung: inzwischen abgeschlossen oder über Payrexx bezahlt -> nichts ändern, 409
    res = store.batch([("UPDATE orders SET payment='invoice', invoice_to=? WHERE id=? AND closing_id IS NULL "
                  "AND COALESCE(payment, '')<>'payrexx' AND NOT EXISTS(" + PAYREXX_PAID + ")", (name, o["id"], o["id"])),
                 lb.audit_if_changed_stmt(actor, "payment", order=o["id"], old=o["payment"], new="invoice")],
                transaction=True)
    if res[0].rows_affected != 1:                          # keine Zeile geändert (auch bei schon gleichem Stand)
        now = store.query_one("SELECT payment FROM orders WHERE id=?", (o["id"],)) or {}
        paid = now.get("payment") == "payrexx" or store.scalar(PAYREXX_PAID, (o["id"],))
        raise HTTPException(409, t("err.invoice.paid" if paid else "err.invoice.closed"))
    return {"ok": True, "order_id": o["id"]}


class PhoneInvoiceIn(BaseModel):
    client_uuid: str = Field(min_length=8, max_length=64)
    name: str = Field(min_length=1, max_length=70)


@router.post("/api/orders/invoice", dependencies=[Depends(devices.phone_only)])
async def phone_invoice(p: PhoneInvoiceIn, request: Request):
    cert = devices.client_cert(request)
    actor = f"device:{lb.device_label(cert['name'] if cert else None, None) or '?'}"
    return await db(phone_request, rt.store, p.client_uuid, p.name, actor)


def public(r: dict) -> dict:
    r = dict(r)
    r["lines"] = json.loads(r.get("lines") or "[]")
    r["reference_pretty"] = ref_pretty(r.get("reference") or "")
    r["overdue"] = r.get("status") == "open" and (r.get("due_date") or "9") < date.today().isoformat()
    return r


# -- Zahlteil (Swiss QR Code) -----------------------------------------------------------------------------
def _addr(p: dict) -> list[str]:
    """Adresse in der Struktur S (seit Version 2.3 die einzige): Name, Strasse, Nr., PLZ, Ort, Land."""
    return ["S", p["name"], p.get("street", ""), p.get("house_no", ""), p["zip"], p["town"], p.get("country", "CH")]


def qr_payload(cfg: dict, inv: dict) -> str:
    to = {k[3:]: v for k, v in inv.items() if k.startswith("to_")}
    rows = ["SPC", "0200", "1", iban_norm(cfg["iban"]), *_addr(cfg), *[""] * 7,
            f"{inv['amount_cents'] // 100}.{inv['amount_cents'] % 100:02d}", inv["currency"],
            *(_addr(to) if to.get("name") else [""] * 7),
            inv["ref_type"], inv["reference"] or "", (inv.get("message") or "")[:140], "EPD"]
    return "\n".join(_clean(x) for x in rows)


def _day(iso: str | None) -> str:
    """2026-12-05 -> 05.12.2026"""
    v = (iso or "")[:10]
    return f"{v[8:10]}.{v[5:7]}.{v[:4]}" if len(v) == 10 else "–"


def _money(cents: int) -> str:
    s = f"{abs(cents) // 100:,}".replace(",", " ")
    return f"{'-' if cents < 0 else ''}{s}.{abs(cents) % 100:02d}"


def pdf(store: Store, inv: dict, reminder: bool = False) -> bytes:
    """A4: Rechnung oben, Zahlteil mit Empfangsschein unten (105 mm). reminder: als Zahlungserinnerung (T58)."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import simpleSplit

    from .qr import qr_matrix

    cfg = creditor_of(store, inv)
    if not cfg:
        raise HTTPException(409, t("err.invoice.no_config"))
    W, H = A4
    buf = io.BytesIO()
    c = pdf_font.standard_canvas(buf, pagesize=A4)            # Zahlteil: echte Helvetica (Style Guide)
    c.setTitle(t("ledger.invoice.title", no=inv["id"]))
    left, right = 20 * mm, W - 20 * mm
    to = {k[3:]: v for k, v in inv.items() if k.startswith("to_")}

    def block(lines: list[str], x: float, y: float, size: float = 10, lead: float = 1.3) -> float:
        c.setFont("Helvetica", size)
        for s in lines:
            if s:
                c.drawString(x, y, s)
                y -= size * lead
        return y

    def street(p: dict) -> str:
        return " ".join(x for x in (p.get("street"), p.get("house_no")) if x)

    def town(p: dict) -> str:
        return " ".join(x for x in ((p.get("country") or "CH") + "-" + p["zip"] if p.get("country", "CH") != "CH"
                                    else p["zip"], p["town"]) if x)

    # Kopf: Absender links oben, Empfänger rechts (Fenster rechts, wie in der Schweiz üblich)
    y = block([cfg["name"], street(cfg), town(cfg)], left, H - 20 * mm, 9)
    vat_no = store.setting("vat_number", "") if lb.vat_enabled(store) else ""
    if vat_no:
        block([t("ledger.invoice.vat_number", number=vat_no)], left, y, 9)
    block([to["name"], street(to), town(to)], 120 * mm, H - 50 * mm, 11)
    y = H - 85 * mm
    c.setFont("Helvetica-Bold", 15)
    c.drawString(left, y, t("ledger.invoice.reminder_title", no=inv["id"]) if reminder
                 else t("ledger.invoice.title", no=inv["id"]))
    word = t("bon.word.seat" if store.setting("table_word", "Tisch") == "Platz" else "bon.word.table")
    ref_line = (t("ledger.invoice.tab", word=word, table=inv["tab_label"], date=_day(inv.get("order_at")))
                if inv.get("tab_label") else
                t("ledger.invoice.order", no=f"#{inv['order_no']:04d}" if inv.get("order_no") else "–",
                  date=_day(inv.get("order_at"))))
    head_lines = ([t("ledger.invoice.date", date=_day(inv.get("reminded_at") or now_iso())),
                   t("ledger.invoice.reminder_of", date=_day(inv["created_at"]), due=_day(inv["due_date"]))]
                  if reminder else
                  [t("ledger.invoice.date", date=_day(inv["created_at"])), t("ledger.invoice.due", date=_day(inv["due_date"]))])
    y = block([*head_lines, ref_line], left, y - 8 * mm, 9.5)
    y -= 4 * mm
    c.setFont("Helvetica-Bold", 9)
    cols = (left, left + 14 * mm, right - 30 * mm, right)
    c.drawString(cols[0], y, t("ledger.invoice.col_qty"))
    c.drawString(cols[1], y, t("ledger.invoice.col_item"))
    c.drawRightString(cols[2], y, t("ledger.invoice.col_price"))
    c.drawRightString(cols[3], y, t("ledger.invoice.col_amount"))
    y -= 2 * mm
    c.setLineWidth(0.5)
    c.line(left, y, right, y)
    y -= 4.5 * mm
    lines = inv["lines"] if isinstance(inv["lines"], list) else json.loads(inv["lines"] or "[]")
    letters: dict[tuple, str] = {}
    for x in lines:
        if x.get("vat_bp") is not None:
            letters.setdefault((x.get("vat_code") or "normal", x["vat_bp"]), "ABCDEFGH"[len(letters) % 8])
    c.setFont("Helvetica", 9.5)
    for x in lines:
        if y < 120 * mm:                                   # Platz für den Zahlteil: weitere Positionen auf Seite 2
            c.showPage()
            y = H - 25 * mm
            c.setFont("Helvetica", 9.5)
        name = simpleSplit(pdf_font.latin(x["name"]), pdf_font.STANDARD["Helvetica"], 9.5, cols[2] - cols[1] - 25 * mm)
        c.drawString(cols[0], y, str(x["qty"]))
        c.drawString(cols[1], y, name[0] if name else "")
        c.drawRightString(cols[2], y, _money(x["price"]))
        mark = letters.get((x.get("vat_code") or "normal", x.get("vat_bp")), "")
        c.drawRightString(cols[3] - (3 * mm if letters else 0), y, _money(x["amount"]))
        if mark:
            c.drawString(cols[3] - 2 * mm, y, mark)
        y -= 4.8 * mm
    slip_top = 110 * mm                                    # darunter: Trennlinie (105 mm) und Zahlteil

    def room(h: float, y: float) -> float:                 # Summen und Texte nie über die Trennlinie: sonst Seite 2
        if y - h >= slip_top:
            return y
        c.showPage()
        return H - 25 * mm

    y = room(9 * mm + 4 * mm * len(letters), y)
    c.setLineWidth(0.5)
    c.line(left, y + 2.5 * mm, right, y + 2.5 * mm)
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(cols[1], y - 1 * mm, t("ledger.invoice.total", currency=inv["currency"]))
    c.drawRightString(cols[3] - (3 * mm if letters else 0), y - 1 * mm, _money(inv["amount_cents"]))
    y -= 7 * mm
    if letters:                                            # MWST pro Satz (enthalten)
        sums: dict[tuple, int] = {}
        for x in lines:
            k = (x.get("vat_code") or "normal", x.get("vat_bp"))
            if k in letters:
                sums[k] = sums.get(k, 0) + x["amount"]
        c.setFont("Helvetica", 8.5)
        for k, g in sums.items():
            v, _n = lb.vat_split(g, k[1])
            c.drawString(cols[1], y, t("ledger.invoice.vat_line", letter=letters[k], rate=f"{k[1] / 100:.1f}",
                                       amount=_money(g), vat=_money(v)))
            y -= 4 * mm
    y -= 2 * mm
    for text in (t("ledger.invoice.reminder_text") if reminder else None, inv.get("message"), cfg.get("text")):
        for s in simpleSplit(pdf_font.latin(text or ""), pdf_font.STANDARD["Helvetica"], 9, right - left)[:4]:
            y = room(4.2 * mm, y)
            c.setFont("Helvetica", 9)
            c.drawString(left, y, s)
            y -= 4.2 * mm
        y -= 1.5 * mm if text else 0
    if inv.get("status") == "cancelled":
        c.saveState()
        c.setFont("Helvetica-Bold", 40)
        c.setFillGray(0.75)
        c.translate(W / 2, H / 2)
        c.rotate(30)
        c.drawCentredString(0, 0, t("ledger.invoice.cancelled_mark"))
        c.restoreState()

    # Zahlteil: Empfangsschein 62 mm, Zahlteil 148 mm, Höhe 105 mm (Trennlinie mit Hinweis)
    c.setLineWidth(0.3)
    c.setDash(2, 2)
    c.line(0, 105 * mm, W, 105 * mm)
    c.line(62 * mm, 0, 62 * mm, 105 * mm)
    c.setDash()
    c.setFont("Helvetica", 7)
    c.drawCentredString(W / 2, 106.5 * mm, t("ledger.qrbill.separate"))
    amount = _money(inv["amount_cents"])
    acc = [ref_pretty_iban(cfg["iban"]), cfg["name"], street(cfg), town(cfg)]
    payer = [to["name"], street(to), town(to)]

    def part(x: float, top: float, head: float, val: float, width: float, receipt: bool) -> float:
        y = top

        def field(label: str, values: list[str]) -> None:
            nonlocal y
            c.setFont("Helvetica-Bold", head)
            c.drawString(x, y, label)
            y -= head * 1.35
            c.setFont("Helvetica", val)
            for s in values:
                for part_ in simpleSplit(pdf_font.latin(s), pdf_font.STANDARD["Helvetica"], val, width) if s else []:
                    c.drawString(x, y, part_)
                    y -= val * 1.25
            y -= val * 0.6

        field(t("ledger.qrbill.account"), acc)
        field(t("ledger.qrbill.reference"), [ref_pretty(inv["reference"] or "")])
        if not receipt and inv.get("message"):
            field(t("ledger.qrbill.info"), [inv["message"]])
        field(t("ledger.qrbill.payable_by"), payer)
        return y

    c.setFont("Helvetica-Bold", 11)
    c.drawString(5 * mm, 95 * mm, t("ledger.qrbill.receipt"))
    part(5 * mm, 88 * mm, 6, 8, 52 * mm, True)
    for x0, size_h, size_v in ((5 * mm, 6, 8),):
        c.setFont("Helvetica-Bold", size_h)
        c.drawString(x0, 33 * mm, t("ledger.qrbill.currency"))
        c.drawString(x0 + 15 * mm, 33 * mm, t("ledger.qrbill.amount"))
        c.setFont("Helvetica", size_v)
        c.drawString(x0, 29 * mm, inv["currency"])
        c.drawString(x0 + 15 * mm, 29 * mm, amount)
    c.setFont("Helvetica-Bold", 6)
    c.drawRightString(57 * mm, 17 * mm, t("ledger.qrbill.acceptance"))

    c.setFont("Helvetica-Bold", 11)
    c.drawString(67 * mm, 95 * mm, t("ledger.qrbill.payment_part"))
    # QR-Code 46 × 46 mm, Fehlerkorrektur M, Schweizer Kreuz 7 × 7 mm in der Mitte
    m = qr_matrix(qr_payload(cfg, inv), "M")
    n = len(m)
    size = 46 * mm
    cell = size / n
    qx, qy = 67 * mm, 42 * mm
    c.setFillColorRGB(0, 0, 0)
    for r, row in enumerate(m):
        for col, dark in enumerate(row):
            if dark:
                c.rect(qx + col * cell, qy + size - (r + 1) * cell, cell, cell, stroke=0, fill=1)
    cx, cy = qx + size / 2, qy + size / 2
    c.setFillColorRGB(1, 1, 1)
    c.rect(cx - 3.5 * mm, cy - 3.5 * mm, 7 * mm, 7 * mm, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    c.rect(cx - 3.0 * mm, cy - 3.0 * mm, 6 * mm, 6 * mm, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.rect(cx - 0.6 * mm, cy - 2.0 * mm, 1.2 * mm, 4.0 * mm, stroke=0, fill=1)
    c.rect(cx - 2.0 * mm, cy - 0.6 * mm, 4.0 * mm, 1.2 * mm, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica-Bold", 8)
    c.drawString(67 * mm, 33 * mm, t("ledger.qrbill.currency"))
    c.drawString(82 * mm, 33 * mm, t("ledger.qrbill.amount"))
    c.setFont("Helvetica", 10)
    c.drawString(67 * mm, 28.5 * mm, inv["currency"])
    c.drawString(82 * mm, 28.5 * mm, amount)
    part(118 * mm, 95 * mm, 8, 10, 87 * mm, False)
    c.save()
    return buf.getvalue()


def ref_pretty_iban(iban: str) -> str:
    v = iban_norm(iban)
    return " ".join(v[i:i + 4] for i in range(0, len(v), 4))


# -- Abgleich mit camt.054 --------------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _first(*els: ET.Element | None) -> ET.Element | None:
    """Erstes gefundenes Element (nicht «or»: ein Element ohne Kinder gilt in Python als falsch)."""
    return next((e for e in els if e is not None), None)


def _find(el: ET.Element, *path: str) -> ET.Element | None:
    cur: ET.Element | None = el
    for p in path:
        if cur is None:
            return None
        cur = next((ch for ch in cur if _local(ch.tag) == p), None)
    return cur


def parse_camt(data: bytes) -> list[dict]:
    """camt.054 (auch camt.053): Gutschriften mit strukturierter Referenz -> [{ref, cents, date}]."""
    if len(data) > MAX_CAMT or b"<!ENTITY" in data or b"<!DOCTYPE" in data:
        raise HTTPException(422, t("err.invoice.camt"))
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise HTTPException(422, t("err.invoice.camt")) from None
    out = []
    for ntry in root.iter():
        if _local(ntry.tag) != "Ntry":
            continue
        ind = _find(ntry, "CdtDbtInd")
        if ind is None or (ind.text or "").strip() != "CRDT":
            continue
        day = _first(_find(ntry, "BookgDt", "Dt"), _find(ntry, "ValDt", "Dt"))
        for tx in ntry.iter():
            if _local(tx.tag) != "TxDtls":
                continue
            ref = None
            for el in tx.iter():
                if _local(el.tag) == "CdtrRefInf":
                    r = _find(el, "Ref")
                    if r is not None and r.text:
                        ref = r.text.replace(" ", "").upper()
            amt = _first(_find(tx, "Amt"), _find(tx, "AmtDtls", "TxAmt", "Amt"), _find(ntry, "Amt"))
            if not ref or amt is None or not amt.text:
                continue
            try:
                cents = round(float(amt.text) * 100)
            except ValueError:
                continue
            bank = _find(tx, "Refs", "AcctSvcrRef")              # Referenz der Bank zur Buchung, falls vorhanden
            out.append({"ref": ref, "cents": cents, "date": (day.text or "")[:10] if day is not None else None,
                        "currency": (amt.get("Ccy") or "").strip().upper() or None,
                        "bank_ref": (bank.text or "").strip() or None if bank is not None else None})
    return out


def _combine(entries: list[dict]) -> list[dict]:
    """Gleiche Buchung mehrfach in der Datei (z.B. Tages- und Sammelauszug) nur einmal; mehrere Zahlungen auf dieselbe
    Referenz (in Teilen bezahlt) zusammenzählen – sonst landet jede Teilzahlung unter «Betrag zu klein»."""
    # Gleiche Referenz, gleicher Betrag, gleicher Tag gilt als dieselbe Buchung – ausser sie haben verschiedene
    # Referenzen der Bank: jede verschiedene zählt einmal. Fehlt sie überall, zählt die Gruppe einmal; einer ohne
    # Referenz neben solchen mit zählt nicht dazu (zu wenig lässt die Rechnung offen, zu viel markierte sie still als
    # bezahlt). Unabhängig von der Reihenfolge in der Datei.
    groups: dict[tuple, tuple[dict, set]] = {}
    for e in entries:
        k = (e["ref"], e["cents"], e.get("date"), e.get("currency"))
        first, banks = groups.setdefault(k, (e, set()))
        if e.get("bank_ref") is not None:
            banks.add(e["bank_ref"])
    out: dict[tuple, dict] = {}
    for e, banks in groups.values():
        n = len(banks) or 1
        g = out.get((e["ref"], e.get("currency")))
        if g is None:
            out[(e["ref"], e.get("currency"))] = {**{k: v for k, v in e.items() if k != "bank_ref"},
                                                  "cents": e["cents"] * n, "parts": n}
        else:
            g["cents"] += e["cents"] * n
            g["parts"] += n
            g["date"] = max(filter(None, (g.get("date"), e.get("date"))), default=None)
    return list(out.values())


def match_camt(store: Store, entries: list[dict], actor: str | None) -> dict:
    res: dict[str, list] = {"paid": [], "already": [], "amount": [], "currency": [], "unknown": []}
    stmts = []
    for e in _combine(entries):
        inv = store.query_one("SELECT id, amount_cents, status, currency FROM invoices WHERE reference=?", (e["ref"],))
        if not inv:
            res["unknown"].append(e)
        elif inv["status"] != "open":
            res["already"].append({**e, "invoice": inv["id"]})
        elif e.get("currency") and e["currency"] != (inv["currency"] or "CHF"):   # andere Währung: bleibt offen
            res["currency"].append({**e, "invoice": inv["id"], "expected": inv["currency"]})
        elif e["cents"] < inv["amount_cents"]:
            res["amount"].append({**e, "invoice": inv["id"], "expected": inv["amount_cents"]})
        else:
            stmts.append(("UPDATE invoices SET status='paid', paid_at=?, paid_cents=?, paid_note=? "
                          "WHERE id=? AND status='open'", (e["date"] or date.today().isoformat(), e["cents"], "camt", inv["id"])))
            res["paid"].append({**e, "invoice": inv["id"]})
    stmts.append(lb.audit_stmt(actor, "invoice_camt", paid=[x["invoice"] for x in res["paid"]],
                               amount=[x["invoice"] for x in res["amount"]],
                               currency=[x["invoice"] for x in res["currency"]], unknown=len(res["unknown"])))
    store.batch(stmts, transaction=True)
    return res


# -- Routen -----------------------------------------------------------------------------------------------
def _who(request: Request) -> str | None:
    from .ledger import actor_of
    return actor_of(request)


@admin_router.get("/invoices/config")
async def get_config():
    c = await db(config, rt.store)
    return {"config": c, "qr_iban": bool(c) and is_qr_iban(c["iban"])}


@admin_router.put("/invoices/config")
async def put_config(cfg: Config, request: Request):
    """Nur Admin: Konto und Adresse des Betreibers für den Zahlteil."""
    iban = iban_norm(cfg.iban)
    if not iban_ok(iban):
        raise HTTPException(422, t("err.invoice.iban"))
    pre = cfg.ref_prefix.strip().upper()
    if (is_qr_iban(iban) and not pre.isdigit() and pre) or not _ALNUM.fullmatch(pre):
        raise HTTPException(422, t("err.invoice.prefix"))
    _check_party(cfg)
    data = {**{k: _clean(v) if isinstance(v, str) else v for k, v in cfg.model_dump().items()}, "iban": iban,
            "ref_prefix": pre}
    await db(rt.store.batch, [
        ("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         (KEY, json.dumps(data, ensure_ascii=False))),
        lb.audit_stmt((current_user(request) or {}).get("name"), "invoice_config", iban=iban[:4] + "…" + iban[-4:],
                      qr=is_qr_iban(iban))])
    return {"config": data, "qr_iban": is_qr_iban(iban)}


class InvoiceIn(BaseModel):
    order_id: int | None = None
    tab_id: int | None = None                              # Sammelrechnung für einen offenen Tisch
    to: Party
    message: str = Field(default="", max_length=140)


@admin_router.post("/invoices")
async def create_invoice(i: InvoiceIn, request: Request):
    if (i.order_id is None) == (i.tab_id is None):
        raise HTTPException(422, t("err.invoice.which"))
    if i.tab_id is not None:
        return await db(create_for_tab, rt.store, i.tab_id, i.to, i.message, _who(request))
    return await db(create, rt.store, i.order_id, i.to, i.message, _who(request))


@admin_router.get("/invoices")
async def list_invoices(status: str = "open", order_id: int | None = None):
    def run():
        where, args = [], []
        if order_id is not None:
            where.append("order_id=?")
            args.append(order_id)
        elif status in ("open", "paid", "cancelled"):
            where.append("status=?")
            args.append(status)
        # offene Rechnung, deren Bestellung inzwischen über Payrexx bezahlt ist: melden (nicht zweimal einziehen)
        # voll zurückerstattet zählt nicht (der Gast schuldet die Rechnung wieder), teilweise schon: Verwaltung klärt
        sql = ("SELECT *, EXISTS(" + PAYREXX_PAID.replace("?", "invoices.order_id") + ") AS payrexx_paid FROM invoices" + (" WHERE " + " AND ".join(where) if where else "")
               + " ORDER BY id DESC LIMIT 500")
        rows = [public(r) for r in rt.store.query(sql, tuple(args))]
        tot = rt.store.query_one("SELECT COUNT(*) AS n, COALESCE(SUM(amount_cents), 0) AS cents FROM invoices "
                                 "WHERE status='open'") or {}
        return {"invoices": rows, "open": {"count": tot.get("n") or 0, "cents": tot.get("cents") or 0},
                "ready": config(rt.store) is not None, "table_word": rt.store.setting("table_word", "Tisch")}
    return await db(run)


@admin_router.get("/invoices/{iid}/pdf")
async def invoice_pdf(iid: int, erinnerung: bool = False):
    r = await db(rt.store.query_one, "SELECT * FROM invoices WHERE id=?", (iid,))
    if not r:
        raise HTTPException(404)
    erinnerung = erinnerung and bool(r.get("reminders"))      # ohne Mahnung: normale Rechnung, auch im Dateinamen
    data = await db(pdf, rt.store, public(r), erinnerung)
    name = f"festpos-erinnerung-{iid}.pdf" if erinnerung else f"festpos-rechnung-{iid}.pdf"
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@admin_router.post("/invoices/{iid}/reminder")
async def invoice_reminder(iid: int, request: Request):
    return await db(remind, rt.store, iid, _who(request))


class PaidIn(BaseModel):
    paid_at: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    paid_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    note: str = Field(default="", max_length=200)


@admin_router.put("/invoices/{iid}/paid")
async def invoice_paid(iid: int, p: PaidIn, request: Request):
    def run():
        r = rt.store.query_one("SELECT amount_cents, status FROM invoices WHERE id=?", (iid,))
        if not r:
            raise HTTPException(404)
        if r["status"] != "open":
            raise HTTPException(409, t("err.invoice.not_open"))
        cents = r["amount_cents"] if p.paid_cents is None else p.paid_cents
        rt.store.batch([("UPDATE invoices SET status='paid', paid_at=?, paid_cents=?, paid_note=? WHERE id=? AND status='open'",
                         (p.paid_at, cents, _clean(p.note) or None, iid)),
                        lb.audit_stmt(_who(request), "invoice_paid", invoice=iid, at=p.paid_at, cents=cents)],
                       transaction=True)
        return public(rt.store.query_one("SELECT * FROM invoices WHERE id=?", (iid,)) or {})
    return await db(run)


class ReasonIn(BaseModel):
    reason: str = Field(default="", max_length=200)


@admin_router.put("/invoices/{iid}/open")
async def invoice_reopen(iid: int, request: Request):
    """Bezahlt zurücknehmen (z.B. falsch zugeordnet)."""
    res = await db(rt.store.batch, [
        ("UPDATE invoices SET status='open', paid_at=NULL, paid_cents=NULL, paid_note=NULL WHERE id=? AND status='paid'", (iid,)),
        lb.audit_if_changed_stmt(_who(request), "invoice_reopen", invoice=iid)], transaction=True)
    if not res[0].rows_affected:
        raise HTTPException(409, t("err.invoice.not_paid"))
    return {"ok": True}


def cancel(store: Store, iid: int, reason: str, actor: str | None) -> dict:
    """Rechnung stornieren: die Nummer bleibt (Lücken gibt es nicht). Rechnung zu einer Bestellung: die Bestellung behält
    die Zahlart «Rechnung» – zum Ändern im Journal die Zahlart wechseln (solange nicht abgeschlossen) oder eine neue
    Rechnung erstellen. Sammelrechnung eines Tisches, der noch in keinem Abschluss ist: die Zahlung «Rechnung» wird
    zurückgenommen und der Tisch wieder geöffnet – im selben Batch (sonst bliebe eine Forderung ohne Rechnung stehen,
    und der Tisch liesse sich weder neu verrechnen noch anders abrechnen)."""
    inv = store.query_one("SELECT id, tab_id, status FROM invoices WHERE id=?", (iid,))
    if not inv:
        raise HTTPException(404)
    ts, note = now_iso(), _clean(reason) or None
    tab = store.query_one("SELECT * FROM tabs WHERE id=?", (inv["tab_id"],)) if inv["tab_id"] else None
    # Tisch schon in einem Abschluss: dort ist die Zahlung «Rechnung» gezählt – nur die Rechnung stornieren (wie bei
    # einer Bestellung); den Rest regelt eine Korrektur
    reopen = bool(tab) and not store.scalar("SELECT 1 FROM orders WHERE tab_id=? AND closing_id IS NOT NULL LIMIT 1",
                                           (tab["id"],))
    # alles nur, solange die Rechnung offen ist und (Tisch) keine Bestellung in einem Abschluss – geprüft im Schreibbefehl;
    # die Rechnung selbst zuletzt, damit die Bedingung für die Schritte am Tisch noch gilt
    cond_sql = "EXISTS (SELECT 1 FROM invoices WHERE id=? AND status='open')"
    cond_args: tuple = (iid,)
    if reopen:
        cond_sql += " AND NOT EXISTS (SELECT 1 FROM orders WHERE tab_id=? AND closing_id IS NOT NULL)"
        cond_args += (inv["tab_id"],)
    stmts: list[Stmt] = []
    if reopen and tab:
        from . import tabs as tabs_mod
        stmts += [(f"UPDATE tab_payments SET undone_at=? WHERE key=? AND tab_id=? AND undone_at IS NULL AND {cond_sql}",
                   (ts, f"invoice-{iid}", tab["id"], *cond_args)),
                  # offen wie vorher; ist am Tisch inzwischen ein neuer Tisch offen, scheitert der Batch (open_key)
                  (f"UPDATE tabs SET closed_at=NULL, closed_by=NULL, close_reason=NULL, open_key=? WHERE id=? AND "
                   f"closed_at IS NOT NULL AND {cond_sql}",
                   (tabs_mod.open_key(tab["table_label"], bool(tab["test"])), tab["id"], *cond_args)),
                  (f"UPDATE orders SET payment=NULL WHERE tab_id=? AND payment='invoice' AND closing_id IS NULL AND "
                   f"{cond_sql}", (tab["id"], *cond_args))]
    first = len(stmts)
    stmts += [(f"UPDATE invoices SET status='cancelled', cancelled_at=?, paid_note=? WHERE id=? AND {cond_sql}",
               (ts, note, iid, *cond_args)),
              lb.audit_if_changed_stmt(actor, "invoice_cancel", invoice=iid, reason=_clean(reason),
                                       **({"tab_reopened": True} if reopen else {}))]
    try:
        res = store.batch(stmts, transaction=True)
    except StoreError as e:
        if e.is_unique_violation and tab:
            word = t("app.word.seat.one" if store.setting("table_word", "Tisch") == "Platz" else "app.word.table.one")
            raise HTTPException(409, t("err.invoice.tab_reopen", word=word, table=tab["table_label"])) from None
        raise
    if not res[first].rows_affected:
        if reopen and store.scalar("SELECT 1 FROM orders WHERE tab_id=? AND closing_id IS NOT NULL LIMIT 1",
                                   (inv["tab_id"],)):
            return cancel(store, iid, reason, actor)          # eben abgeschlossen: wie eine Bestellung stornieren
        raise HTTPException(409, t("err.invoice.not_open"))
    return {"ok": True, "tab_reopened": reopen}


@admin_router.put("/invoices/{iid}/cancel")
async def invoice_cancel(iid: int, b: ReasonIn, request: Request):
    return await db(cancel, rt.store, iid, b.reason, _who(request))


@admin_router.post("/invoices/camt")
async def invoice_camt(request: Request):
    if request.headers.get("content-type", "").startswith("multipart/"):      # Verwaltung: Datei-Upload
        form = await request.form()
        f = form.get("file")
        data = await f.read(MAX_CAMT + 1) if f is not None and hasattr(f, "read") else b""
    else:
        data = await request.body()
    entries = await db(parse_camt, data)                  # bis 5 MB XML: nicht im Event-Loop
    return await db(match_camt, rt.store, entries, _who(request))
