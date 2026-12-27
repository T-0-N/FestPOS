"""Kassenbuch: Zahlart, Storno (als Gegenbuchung), Tagesabschluss mit Kassensturz und Abrechnung pro Handy,
MWST-Auswertung, Prüfung der Prüfsummen, Protokoll und Rollen der Handys.

Grundsätze
  * Eine gesendete Bestellung ist ein Verkauf. Sie wird nie geändert oder gelöscht, Korrekturen sind Stornos
    (wer, wann, warum, welche Positionen). Das Bedienungspersonal muss dafür nichts tun.
  * Die Zahlart ist freiwillig (Einstellung «Zahlart an der Kasse»: aus / freiwillig / Pflicht). Beim Abschluss
    trägt die Festleitung die Summen von Karte (SumUp) und TWINT aus deren Abrechnung ein, der Rest ist Bargeld.
  * Der Tagesabschluss fasst alle offenen Bestellungen zusammen, bekommt eine fortlaufende Nummer und eine
    Prüfsumme, die mit dem vorherigen Abschluss verkettet ist. Er enthält alle Bestellungen als CSV und bleibt
    auch nach «Alle Bestellungen löschen» erhalten (10 Jahre aufbewahren: PDF und CSV herunterladen).
Grundlagen (Prüfsummen, MWST, Protokolleintrag): ledger_base.py · Rechnung ohne Datenbank (Auswertung, Kassensturz,
CSV): ledger_calc.py · PDF des Abschlusses: ledger_pdf.py
"""
from __future__ import annotations

import base64
import gzip
import hashlib
import hmac
import json
import re
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from . import devices, i18n, pools, receipts, tips
from . import ledger_base as lb
from .core import admin, current_user, db, log, rt
from .i18n import t
from .ledger_calc import (CORRECTION_DEVICE, CSV_HEADER, _alloc_orders, _ranges, _tab_split,  # noqa: F401
                          apply_corrections, cash_check, money, period_csv, summarize)
from .ledger_pdf import PAY_KEYS, VAT_KEYS, _dt, _who, closing_pdf  # noqa: F401 – Aufteilung: ledger_calc, ledger_pdf
from .store import Stmt, Store, StoreError, now_iso

router = APIRouter()                                     # Handy (Gerätezertifikat)
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])


class LedgerError(Exception):
    def __init__(self, msg: str, status: int = 422):
        super().__init__(msg)
        self.status = status


def _http(e: LedgerError) -> HTTPException:
    return HTTPException(e.status, str(e))


def actor_of(request: Request) -> str:
    """Wer handelt: Benutzer der Verwaltung, sonst das Handy (Name aus dem Gerätezertifikat)."""
    u = current_user(request)
    if u:
        return u.get("name") or "?"
    info = devices.client_cert(request)
    return f"device:{info['name']}" if info else "device:?"


# -- Zahlart ----------------------------------------------------------------------------------------------
def payment_mode(store: Store) -> str:
    m = store.setting("payment_mode", "off")
    return m if m in lb.PAYMENT_MODES else "off"


def set_payment(store: Store, *, payment: str | None, client_uuid: str | None = None, order_id: int | None = None,
                actor: str | None = None, guard: tuple[str, tuple] | None = None, then: Stmt | None = None) -> int:
    """Zahlart setzen (nur offene Bestellungen). Mit actor: Änderung durch die Verwaltung -> Protokoll.
    guard: zusätzliche SQL-Bedingung, geprüft im Schreibbefehl (z.B. Kontingent beim Eigenverbrauch). Gilt sie nicht,
    bleibt die Zahlart und es kommt LedgerError 409 (der Aufrufer meldet den Grund) – auch wenn die Zahlart schon
    dieselbe war. then: Befehl direkt nach dem UPDATE im selben Batch, mit «WHERE changes() > 0» geschrieben (gilt
    also nur, wenn das UPDATE griff) und ändert dann genau eine Zeile (z.B. «für wen» beim Eigenverbrauch)."""
    if payment is not None and payment not in lb.PAYMENTS:
        raise LedgerError(t("err.ledger.payment"))
    where, arg = ("client_uuid=?", client_uuid) if client_uuid else ("id=?", order_id)
    row = store.query_one(f"SELECT id, payment, closing_id FROM orders WHERE {where}", (arg,))
    if not row:
        raise LedgerError(t("err.ledger.order_unknown"), 404)
    if row["closing_id"]:
        raise LedgerError(t("err.ledger.closed"), 409)
    if actor is None and row["payment"] == "payrexx" and payment != "payrexx":
        return row["id"]          # vom Handheld: eine bestätigte Kartenzahlung bleibt (versehentlich «Bar» getippt)
    live = "SELECT 1 FROM invoices WHERE order_id=? AND status<>'cancelled'"
    if payment != "invoice" and store.scalar(live, (row["id"],)):   # T58: zuerst die Rechnung stornieren
        raise LedgerError(t("err.ledger.invoice_open"), 409)
    g_sql, g_args = guard or ("1", ())
    stmts: list[Stmt] = [("UPDATE orders SET payment=? WHERE id=? AND closing_id IS NULL"
                          + ("" if payment == "invoice" else f" AND NOT EXISTS({live})") + f" AND ({g_sql})",
                          ((payment, row["id"]) if payment == "invoice" else (payment, row["id"], row["id"])) + tuple(g_args))]
    if then:
        stmts.append(then)
    if actor and row["payment"] != payment:              # changes(): das UPDATE bzw. then (nur, wenn das UPDATE griff)
        stmts.append(lb.audit_if_changed_stmt(actor, "payment", order=row["id"], old=row["payment"], new=payment))
    res = store.batch(stmts, transaction=True)
    if not res[0].rows_affected:                         # nichts geändert, auch wenn die Zahlart schon stimmt
        now = store.query_one("SELECT closing_id FROM orders WHERE id=?", (row["id"],)) or {}
        if now.get("closing_id"):
            raise LedgerError(t("err.ledger.closed"), 409)
        if payment != "invoice" and store.scalar(live, (row["id"],)):
            raise LedgerError(t("err.ledger.invoice_open"), 409)
        raise LedgerError(t("err.ledger.changed"), 409)  # guard galt nicht (der Aufrufer meldet den Grund)
    return row["id"]


# -- Storno -----------------------------------------------------------------------------------------------
def cancelled_qty(store: Store, order_id: int) -> dict[int, int]:
    rows = store.query("SELECT ci.item_id, SUM(ci.qty) AS q FROM cancellation_items ci "
                       "JOIN cancellations c ON c.id=ci.cancellation_id WHERE c.order_id=? GROUP BY ci.item_id",
                       (order_id,))
    return {r["item_id"]: int(r["q"] or 0) for r in rows}


def reason_text(code: str, note: str | None) -> str:
    """Grund in der Standardsprache (steht so im Abschluss und auf dem Storno-Bon)."""
    base = i18n.t(f"ledger.reason.{code}" if code in lb.REASONS else "ledger.reason.other", i18n.default_lang())
    note = " ".join((note or "").split())[:80]
    return f"{base}: {note}" if note else base


CLOSED_MEANWHILE = "NOT NULL constraint failed: cancellations.order_id"   # siehe cancel()
GUARD_FAILED = "NOT NULL constraint failed: cancellations.created_at"      # siehe cancel(guard=…)


class GuardFailed(LedgerError):
    """T43: die Bedingung des Aufrufers (guard) galt beim Schreiben nicht mehr – nichts storniert."""


def _cancel_qty(items: list[dict], done: dict[int, int], lines: dict[int, int] | None) -> dict[int, int]:
    """Was storniert wird: {item_id: Menge}. items: Positionen der Bestellung, done: schon Storniertes je Position."""
    by_line = {i["line_no"]: i for i in items}
    want: dict[int, int] = {}                             # item_id -> Menge
    if lines is None:
        for i in items:
            left = i["qty"] - done.get(i["id"], 0)
            if left > 0:
                want[i["id"]] = left
    else:
        for line_no, qty in lines.items():
            it = by_line.get(line_no)
            if not it:
                raise LedgerError(t("err.ledger.line_unknown", line=line_no))
            left = it["qty"] - done.get(it["id"], 0)
            if qty > left:
                raise LedgerError(t("err.ledger.too_many", name=it["name"], count=left))
            if qty > 0:
                want[it["id"]] = qty
    for i in items:                                    # Menü storniert: seine Bestandteile mit (Bons, Küchen-Monitor)
        m = by_line.get(i.get("menu_line")) if i.get("menu_line") else None
        if m and m["id"] in want and i["id"] not in want:
            q = min(i["qty"] - done.get(i["id"], 0), want[m["id"]] * (i["qty"] // max(m["qty"], 1)))
            if q > 0:
                want[i["id"]] = q
    if not want:
        raise LedgerError(t("err.ledger.nothing_left"))
    return want


def _cancel_bons(store: Store, order_id: int, affected: set[int], *, full: bool, bons: bool, client_uuid: str,
                 ts: str) -> tuple[list[Stmt], set[int]]:
    """Schreibbefehle für die Storno-Bons -> (Befehle, Drucker). affected: Stationen der stornierten Positionen."""
    stmts: list[Stmt] = []
    # Storno-Bons: an die Stationen der stornierten Positionen – nur wo für diese Bestellung etwas gedruckt
    # wird oder wurde. Ganz storniert: noch nicht gedruckte Bons zurückhalten, dort braucht es keinen Storno-Bon.
    jobs = store.query("SELECT station_id, status FROM print_jobs WHERE order_id=? AND kind IN ('table','single')",
                       (order_id,))
    had = {j["station_id"] for j in jobs if j["status"] != "cancelled"}
    # failed = Renderfehler, nichts gedruckt (T38): wie pending – kein Storno-Bon, beim ganzen Storno zurückhalten
    printed = {j["station_id"] for j in jobs if j["status"] not in ("pending", "failed", "cancelled")}
    targets = affected & (printed if full else had) if bons else set()
    if full and bons:
        stmts.append(("UPDATE print_jobs SET status='cancelled', last_error=?, error_code='storno' "
                      "WHERE order_id=? AND status IN ('pending','failed') AND kind IN ('table','single')",
                      (i18n.t("srv.job.storno", i18n.default_lang()), order_id)))
    for st in sorted(targets):
        stmts.append(("INSERT INTO print_jobs(order_id, station_id, printer_id, kind, note, created_at) "
                      "VALUES (?,?,?,'storno',?,?)", (order_id, st, st, client_uuid, ts)))
    return stmts, targets


def cancel(store: Store, *, order_id: int, lines: dict[int, int] | None, reason: str, note: str | None = None,
           by_user: str | None = None, by_device: str | None = None, client_uuid: str, bons: bool = True,
           guard: tuple[str, tuple] | None = None, collect: list | None = None, back: set[int] | None = None,
           _attempt: int = 0) -> dict:
    """Storno als Gegenbuchung. lines: {Position (line_no): Menge}, None = alles, was noch offen ist.
    Druckt an jeder betroffenen Station einen Storno-Bon. Ist die ganze Bestellung storniert und ein Bon noch
    gar nicht gedruckt, wird dieser stattdessen zurückgehalten (kein Bon und Storno-Bon für nichts).
    Zwei Stornos derselben Bestellung zugleich (Handy und Verwaltung): «seq» ist pro Bestellung eindeutig – nur der
    erste gilt, der zweite rechnet mit dem neuen Stand nochmals (nie mehr storniert als bestellt).
    bons=False: keine Storno-Bons und nichts zurückhalten (offener Tisch «nicht bezahlt»: die Gäste haben gegessen).
    back: Positionen (line_no) mit «Ware noch da» – Restmenge bzw. Vorrat zählt wieder hoch, beim Menü auch seine
    Bestandteile. Ohne Angabe bleibt der Bestand (die Küche hat vielleicht schon gekocht); Übungen zählen nie."""
    dup = store.query_one("SELECT id, order_id, amount_cents FROM cancellations WHERE client_uuid=?", (client_uuid,))
    if dup:
        return {"id": dup["id"], "order_id": dup["order_id"], "amount_cents": dup["amount_cents"], "duplicate": True,
                "printer_ids": []}
    order = store.query_one("SELECT * FROM orders WHERE id=?", (order_id,))
    if not order:
        raise LedgerError(t("err.ledger.order_unknown"), 404)
    if order["closing_id"]:
        raise LedgerError(t("err.ledger.closed"), 409)
    # zuerst die laufende Nummer, DANN den Stand lesen: wer danach storniert, hat diese Nummer schon belegt
    seq = int(store.scalar("SELECT MAX(COALESCE(MAX(seq), 0), COUNT(*)) FROM cancellations WHERE order_id=?",
                           (order_id,)) or 0) + 1
    items = store.query("SELECT * FROM order_items WHERE order_id=? ORDER BY line_no, id", (order_id,))
    done = cancelled_qty(store, order_id)
    want = _cancel_qty(items, done, lines)
    by_id = {i["id"]: i for i in items}
    amount = sum(by_id[iid]["price_cents"] * q for iid, q in want.items())
    # R9: nie ein negativer Storno (nur die Depot-Rückgabe) und nie mehr als noch offen (Produkte ohne die verrechnete
    # Depot-Rückgabe) – sonst würde das Total negativ. Gleichzeitige Stornos rechnen über «seq» mit dem neuen Stand.
    before = int(store.scalar("SELECT COALESCE(SUM(amount_cents), 0) FROM cancellations WHERE order_id=?",
                              (order_id,)) or 0)
    if amount < 0 or amount > order["total_cents"] - before:
        raise LedgerError(t("err.ledger.storno_depot"))
    full = all(done.get(i["id"], 0) + want.get(i["id"], 0) >= i["qty"] for i in items)
    ts = now_iso()
    rtext = reason_text(reason, note)
    row = {"client_uuid": client_uuid, "order_uuid": order["client_uuid"], "created_at": ts, "reason": rtext,
           "by_user": by_user, "by_device": by_device, "amount_cents": amount}
    clines = [{"line_no": by_id[iid]["line_no"], "qty": q, "amount_cents": by_id[iid]["price_cents"] * q}
              for iid, q in want.items()]
    digest = lb.cancel_digest(row, clines)
    # order_id nur, solange die Bestellung offen ist – sonst NULL und der ganze Batch scheitert: ein Abschluss
    # zwischen der Prüfung oben und hier lässt kein Storno zu einer abgeschlossenen Bestellung zurück
    # guard (T43): SQL-Bedingung des Aufrufers, geprüft im Schreibbefehl – gilt sie nicht, bleibt created_at leer und
    # der ganze Batch scheitert (z.B. «Nicht bezahlt»: nur, solange am Tisch keine Zahlung steht)
    g_sql, g_args = guard or ("1", ())
    stmts: list[Stmt] = [("INSERT INTO cancellations(client_uuid, order_id, reason, by_user, by_device, amount_cents, created_at, "
              "digest, seq) VALUES (?,(SELECT id FROM orders WHERE id=? AND closing_id IS NULL),?,?,?,?,"
              f"CASE WHEN {g_sql} THEN ? END,?,?) RETURNING id",
              (client_uuid, order_id, rtext, by_user, by_device, amount, *g_args, ts, digest, seq))]
    returned = {iid for iid in want if not order["test"] and by_id[iid]["stock_from"] is not None
                and {by_id[iid]["line_no"], by_id[iid]["menu_line"]} & (back or set())}
    stmts += [("INSERT INTO cancellation_items(cancellation_id, item_id, qty, amount_cents, stock_back) VALUES "
               "((SELECT id FROM cancellations WHERE client_uuid=?),?,?,?,?)",
               (client_uuid, iid, q, by_id[iid]["price_cents"] * q, q if iid in returned else 0)) for iid, q in want.items()]
    stmts += pools.back_stmts([(by_id[iid], want[iid]) for iid in returned])
    affected = {by_id[iid]["printer_id"] for iid in want if by_id[iid]["printer_id"]}
    bon_stmts, targets = _cancel_bons(store, order_id, affected, full=full, bons=bons, client_uuid=client_uuid, ts=ts)
    stmts += bon_stmts
    stmts.append(lb.audit_stmt(by_user or f"device:{by_device}", "storno", order=order_id, amount=amount,
                               reason=rtext, full=full, test=bool(order["test"]),
                               **({"stock_back": sum(want[iid] for iid in returned)} if returned else {})))
    # T37: Online-Bestellung (QR am Tisch) -> Rückerstattungsauftrag im selben Batch; ein doppelt gesendetes Storno
    # findet ihn schon vor, nichts geht zwischen Storno und Rückerstattung verloren
    from . import gast
    stmts += gast.storno_refund_stmts(store, order_id, amount, client_uuid, by_user or f"device:{by_device}")
    if full:                                           # F1: ganz storniert -> eingelöste Gutscheine wieder gültig
        from . import vouchers
        stmts += vouchers.restore_for_order(store, order_id)
    from . import tickets                              # T69: stornierte Tickets -> Platz wieder frei bzw. reserviert
    stmts += tickets.storno_stmts(store, list(want))
    if collect is not None:                            # T43: nur sammeln – der Aufrufer schreibt alles in einem Batch
        collect.extend(stmts)
        return {"id": None, "order_id": order_id, "amount_cents": amount, "full": full, "printer_ids": sorted(targets)}
    try:
        res = store.batch(stmts, transaction=True)
    except StoreError as e:
        if e.is_unique_violation and e.index == 0 and _attempt < 5:      # gleiche Anfrage oder anderer Storno zugleich
            return cancel(store, order_id=order_id, lines=lines, reason=reason, note=note, by_user=by_user,
                          by_device=by_device, client_uuid=client_uuid, bons=bons, guard=guard, back=back,
                          _attempt=_attempt + 1)
        if CLOSED_MEANWHILE in str(e):
            raise LedgerError(t("err.ledger.closed"), 409) from None
        if GUARD_FAILED in str(e):
            raise GuardFailed(t("err.tab.changed"), 409) from None
        raise
    return {"id": res[0].rows[0]["id"], "order_id": order_id, "amount_cents": amount, "full": full,
            "printer_ids": sorted(targets)}


def order_detail(store: Store, order_id: int) -> dict | None:
    o = store.query_one(f"SELECT o.*, {lb.TABLE_SQL} AS table_now FROM orders o WHERE o.id=?", (order_id,))
    if not o:
        return None
    o["table_label"] = o.pop("table_now")
    items = store.query("SELECT id, line_no, product_id, name, price_cents, qty, options, note, delivery, vat_code, vat_bp "
                        "FROM order_items WHERE order_id=? ORDER BY line_no, id", (order_id,))
    done = cancelled_qty(store, order_id)
    stocked = pools.returnable(store, [order_id])              # Storno: hier «Ware noch da» anbieten
    for i in items:
        i["cancelled"] = done.get(i["id"], 0)
        i["counted"] = (order_id, i["line_no"]) in stocked
    cancels = store.query("SELECT id, reason, by_user, by_device, amount_cents, created_at FROM cancellations "
                          "WHERE order_id=? ORDER BY id", (order_id,))
    storno = sum(c["amount_cents"] for c in cancels)
    o.pop("digest", None)
    o["device"] = lb.device_label(o.pop("device_cert", None), o.get("device"))
    return {**o, "items": items, "cancellations": cancels, "storno_cents": storno,
            "net_cents": o["total_cents"] - storno, "receipts": receipts.of_order(store, o["client_uuid"])}


# -- Offener Zeitraum, Auswertung -------------------------------------------------------------------------
def _open_rows(store: Store) -> dict:
    from . import selfuse
    return {
        "selfuse_no_vat": not selfuse.with_vat(store),                     # Eigenverbrauch ohne MWST (F1)
        "orders": store.query("SELECT * FROM orders WHERE closing_id IS NULL AND test=0 ORDER BY id"),
        "items": store.query("SELECT i.*, dk.name AS depot_name FROM order_items i JOIN orders o ON o.id=i.order_id "
                             "LEFT JOIN depot_kinds dk ON dk.id=i.depot_id "
                             "WHERE o.closing_id IS NULL AND o.test=0 ORDER BY i.order_id, i.line_no, i.id"),
        "cancels": store.query("SELECT c.*, o.client_uuid AS order_uuid FROM cancellations c "
                               "JOIN orders o ON o.id=c.order_id "
                               "WHERE c.closing_id IS NULL AND o.test=0 ORDER BY c.id"),
        "citems": store.query("SELECT ci.*, i.line_no, i.name, i.price_cents, i.vat_code, i.vat_bp, i.order_id, "
                              "i.depot_id, dk.name AS depot_name "
                              "FROM cancellation_items ci JOIN cancellations c ON c.id=ci.cancellation_id "
                              "JOIN order_items i ON i.id=ci.item_id JOIN orders o ON o.id=c.order_id "
                              "LEFT JOIN depot_kinds dk ON dk.id=i.depot_id "
                              "WHERE c.closing_id IS NULL AND o.test=0 ORDER BY ci.id"),
        "receipts": store.query("SELECT * FROM receipts WHERE closing_id IS NULL AND test=0 ORDER BY id"),
        "rcopies": store.query("SELECT c.id, c.receipt_id FROM receipt_copies c JOIN receipts r ON r.id=c.receipt_id "
                               "WHERE c.closing_id IS NULL AND r.test=0 ORDER BY c.id"),
        # offene Tische (app/tabs.py): Zahlungen der Tische, deren Bestellungen in diesem Zeitraum liegen
        "tab_pay": store.query("SELECT p.*, t.table_label FROM tab_payments p JOIN tabs t ON t.id=p.tab_id "
                               "WHERE p.undone_at IS NULL AND t.test=0 AND p.tab_id IN (SELECT tab_id FROM orders "
                               "WHERE closing_id IS NULL AND test=0 AND tab_id IS NOT NULL) ORDER BY p.id"),
        # Teilzahlungen sofort kassierter Bestellungen (Teilen/Einzeln mit Zahlart pro Person)
        "order_pay": store.query("SELECT p.* FROM order_payments p JOIN orders o ON o.id=p.order_id "
                                 "WHERE p.undone_at IS NULL AND o.closing_id IS NULL AND o.test=0 ORDER BY p.id"),
        # T45: Korrekturen früherer Tage (Rückerstattung einer schon abgeschlossenen Bestellung)
        "corrections": store.query("SELECT * FROM corrections WHERE closing_id IS NULL ORDER BY id"),
        # F2: Depot zurück, bar ausbezahlt (ohne Bestellung)
        "depot_ret": store.query("SELECT * FROM depot_returns WHERE closing_id IS NULL AND test=0 ORDER BY id"),
    }


# T45: alles, was der Abschluss liest und was sich während des Rechnens ändern kann, als ein Fingerabdruck. Steht er
# beim Schreiben nicht mehr gleich, wird neu gerechnet (wie bei Stornos und Trinkgeld): bestätigte Kartenzahlungen,
# Zahlarten offener Bestellungen, Tischzahlungen, Rückerstattungsaufträge, offene Korrekturen.
FINGERPRINT_SQL = (
    "(SELECT COUNT(*) || '/' || COALESCE(SUM(id * 7 + amount_cents), 0) || '/' || COALESCE(SUM(refunded_cents), 0) "
    "FROM payrexx_payments WHERE status='confirmed' AND test=0) || '|' || "
    # jede offene Bestellung mit ihrer Zahlart (keine gewichtete Summe: zwei Änderungen könnten sich aufheben)
    "(SELECT COALESCE(group_concat(x, ','), '') FROM (SELECT id || ':' || COALESCE(payment, '') AS x FROM orders "
    "WHERE closing_id IS NULL AND test=0 ORDER BY id)) || '|' || "
    "(SELECT COUNT(*) || '/' || COALESCE(SUM(amount_cents), 0) || '/' || COALESCE(SUM(tip_cents), 0) "
    "FROM tab_payments WHERE undone_at IS NULL) || '|' || "
    "(SELECT COUNT(*) || '/' || COALESCE(SUM(amount_cents), 0) || '/' || COALESCE(SUM(id * (CASE payment WHEN 'cash' "
    "THEN 1 WHEN 'card' THEN 2 WHEN 'twint' THEN 3 WHEN 'other' THEN 4 WHEN 'payrexx' THEN 5 ELSE 0 END)), 0) "
    "FROM order_payments WHERE undone_at IS NULL) || '|' || "
    "(SELECT COUNT(*) || '/' || COALESCE(SUM(amount_cents), 0) FROM gast_refunds) || '|' || "
    "(SELECT COUNT(*) || '/' || COALESCE(MAX(id), 0) FROM corrections WHERE closing_id IS NULL) || '|' || "
    "(SELECT COUNT(*) || '/' || COALESCE(MAX(id), 0) FROM depot_returns WHERE closing_id IS NULL AND test=0)")


def payrexx_waiting(store: Store) -> list[dict]:
    """T45 (Entscheid: B1): offene Kartenzahlungen sperren den Tagesabschluss – erst bestätigen oder
    abbrechen (am Handy oder hier in der Verwaltung)."""
    return store.query("SELECT p.id, p.order_id, p.amount_cents, p.device, p.created_at, o.table_label "
                       "FROM payrexx_payments p LEFT JOIN orders o ON o.id=p.order_id "
                       "WHERE p.status='waiting' AND p.test=0 ORDER BY p.id")


def payrexx_late_open(store: Store) -> list[dict]:
    """T46 (Entscheid: C): Kartenzahlungen, nach dem Abschluss bestätigt, zu einer bar abgeschlossenen
    Bestellung – die Seite Tagesabschluss fragt, ob der Gast bar bezahlt hat. Sperrt den Abschluss nicht."""
    return store.query("SELECT p.id, p.order_id, p.amount_cents, p.tip_cents, p.paid_at, o.table_label, o.closing_id "
                       "FROM payrexx_payments p JOIN orders o ON o.id=p.order_id WHERE p.late='open' ORDER BY p.id")


def open_summary(store: Store) -> dict:
    rows = _open_rows(store)
    s = summarize(rows, _test_ids(store, rows))
    from . import payrexx as payrexx_mod
    s["payrexx"] = payrexx_mod.period(store, [o["id"] for o in rows["orders"]])    # T13
    s["tips"] = tips.period(store, rows["orders"])                                  # Trinkgeld (app/tips.py)
    apply_corrections(s, rows)                                                      # T45: frühere Tage
    from . import anomalies, selfuse
    s["anomalies"] = anomalies.find(store, rows)                                    # S2: Auffälligkeiten
    s["selfuse"] = selfuse.period(store, [o["id"] for o in rows["orders"]])         # F1: Eigenverbrauch
    from . import kds
    s["kds"] = kds.period_stats(store, [o["id"] for o in rows["orders"]])           # T65: Zeit bis «Fertig»
    s["no_cash"] = no_cash(s)                                                       # F1: nicht im Bargeld
    _by_staff(store, s, rows)                                                       # Abrechnung pro Person
    s["tips_enabled"] = tips.enabled(store)
    s["payrexx_waiting"] = payrexx_waiting(store)                                   # T45: sperrt den Abschluss
    s["payrexx_late"] = payrexx_late_open(store)                                    # T46: zu entscheiden
    s["max_cancel"] = max((c["id"] for c in rows["cancels"]), default=0)
    s["receipts_enabled"] = receipts.enabled(store)
    from . import tabs as tabs_mod
    s["open_tabs"] = tabs_mod.count_open(store)                                     # offene Tische: Abschluss gesperrt
    return s


def _by_staff(store: Store, s: dict, rows: dict) -> None:
    """Persönliche Anmeldung (app/staff.py): wer wie viel kassiert hat – nur, wenn es Bestellungen mit Anmeldung gibt
    (sonst bleibt die Auswertung wie bisher)."""
    from . import staff
    per = staff.settlement(store, rows)
    if per:
        s["by_staff"] = per


def _test_ids(store: Store, rows: dict) -> set[int]:
    ids = [o["id"] for o in rows["orders"]]
    if not ids:
        return set()
    return {r["id"] for r in store.query("SELECT id FROM orders WHERE id BETWEEN ? AND ? AND (test=1 OR closing_id "
                                          "IS NOT NULL)", (min(ids), max(ids)))}


def _pack(data: bytes) -> str:
    return base64.b64encode(gzip.compress(data, mtime=0)).decode()


def _unpack(text: str) -> bytes:
    return gzip.decompress(base64.b64decode(text))


_CLOSING_FIELDS = ("id", "created_at", "by_user", "period_from", "period_to", "first_order", "last_order", "orders",
                   "gross_cents", "storno_cents", "net_cents", "float_cents", "counted_cents", "card_cents",
                   "twint_cents", "other_cents", "expected_cents", "difference_cents", "note")


CHAIN_V2 = "h2:"          # Kette mit Schlüssel (HMAC); ältere Abschlüsse haben reines SHA-256 (64 Zeichen)


def chain_hash(record: dict, summary_json: str, csv_bytes: bytes, prev_hash: str | None, legacy: bool = False) -> str:
    """Prüfsumme des Abschlusses: über seine Zahlen, die Auswertung, die CSV und den vorherigen Abschluss.
    Mit dem Kassenbuch-Schlüssel (HMAC, «h2:Kennung:…»): wer die Datenbank ersetzen kann (z.B. eine veränderte
    Sicherung einspielt), kann einen Abschluss samt Kette nicht unbemerkt neu rechnen. legacy: wie vor 2026-10."""
    body = {k: record.get(k) for k in _CLOSING_FIELDS}
    data = ((prev_hash or "").encode() + b"\0" + lb.canon(body) + b"\0" + summary_json.encode() + b"\0" +
            hashlib.sha256(csv_bytes).hexdigest().encode())
    if legacy:
        return hashlib.sha256(data).hexdigest()
    return CHAIN_V2 + lb.keyed_hash(b"festpos-closing\0" + data)


CHAIN_HEAD = "closing_head"   # Einstellung: «Schlüssel-Kennung:HMAC» über Nummer und Prüfsumme des letzten Abschlusses


def chain_head(cid: int, chain: str) -> str:
    return lb.keyed_hash(f"festpos-closing-head\0{int(cid)}\0{chain}".encode())


def paper_code(chain: str | None) -> str:
    """Kontrollcode für Papier (Abschluss-Bon, PDF): kurz aus der Prüfsumme, 16 Zeichen in Vierergruppen
    («K7QD-2MXA-…»). Die Prüfsumme eines Abschlusses enthält die aller früheren (Kette): stimmt der Code vom Papier
    noch und ist die Kette ganz, ist dieser und jeder frühere Abschluss unverändert – auch für jemanden, der den
    Schlüssel der Kette hat (Admin, Sicherung), denn das Papier lässt sich nicht neu rechnen."""
    if not chain:
        return ""
    raw = base64.b32encode(hashlib.sha256(b"festpos-paper\0" + chain.encode()).digest()).decode()[:16]
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


def norm_code(code: str) -> str:
    """Eingabe vom Papier: Leerzeichen, Bindestriche und Kleinschreibung egal; 0/1/8 wie O/I/B (Base32 hat sie nicht)."""
    c = "".join(ch for ch in code.upper() if ch.isalnum())
    c = c.translate(str.maketrans("018", "OIB"))
    return "-".join(c[i:i + 4] for i in range(0, len(c), 4))


def check_chain_hash(r: dict, csv_bytes: bytes, keyed_before: bool = False) -> str:
    """ok | legacy (alte Art ohne Schlüssel, stimmt) | other_key (mit einem früheren Schlüssel, nicht prüfbar) | bad.
    keyed_before: ein früherer Abschluss hat schon die Art mit Schlüssel – dann kann dieser nicht von einer alten
    Version stammen (sonst liesse sich ein Abschluss einfach ohne Schlüssel neu rechnen)."""
    stored = r["chain_hash"] or ""
    if stored.startswith(CHAIN_V2):
        if stored[len(CHAIN_V2):].partition(":")[0] != lb.key_id():
            return "other_key"
        good = chain_hash(r, r["summary"], csv_bytes, r["prev_hash"])
        return "ok" if hmac.compare_digest(good, stored) else "bad"
    if keyed_before:
        return "bad"
    return "legacy" if chain_hash(r, r["summary"], csv_bytes, r["prev_hash"], legacy=True) == stored else "bad"


class ClosingIn(BaseModel):
    float_cents: int | None = Field(default=None, ge=0, le=100_000_000)      # Wechselgeld zu Beginn
    counted_cents: int | None = Field(default=None, ge=0, le=100_000_000)    # gezähltes Bargeld
    card_cents: int | None = Field(default=None, ge=0, le=100_000_000)       # Karte laut SumUp-Abrechnung
    twint_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    other_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    tip_out_cents: int | None = Field(default=None, ge=0, le=100_000_000)    # Trinkgeld bar ans Personal ausbezahlt
    note: str = Field(default="", max_length=300)


STORNO_MEANWHILE = "NOT NULL constraint failed: closings.created_at"   # siehe create_closing()


def create_closing(store: Store, actor: str, c: ClosingIn, _attempt: int = 0) -> dict:
    from . import tabs as tabs_mod
    n_open = tabs_mod.count_open(store)
    if n_open:                                         # offene Tische zuerst abrechnen oder ausbuchen (app/tabs.py)
        raise LedgerError(t("err.tab.closing_open", count=n_open), 409)
    waiting = payrexx_waiting(store)
    if waiting:                                        # T45/B1: offene Kartenzahlung zuerst bestätigen oder abbrechen
        raise LedgerError(t("err.ledger.payrexx_waiting", count=len(waiting)), 409)
    max_tip = tips.max_id(store)                       # vor dem Lesen: kommt danach ein Trinkgeld, wird neu gerechnet
    fingerprint = store.scalar(f"SELECT {FINGERPRINT_SQL}")                     # T45: ebenso Zahlungen, Korrekturen
    rows = _open_rows(store)
    if not rows["orders"] and not rows["cancels"] and not rows["corrections"] and not rows["depot_ret"]:
        raise LedgerError(t("err.ledger.nothing_to_close"), 409)
    s = summarize(rows, _test_ids(store, rows))
    from . import payrexx as payrexx_mod
    s["payrexx"] = payrexx_mod.period(store, [o["id"] for o in rows["orders"]])    # T13: eigene Zeile
    tip = tips.period(store, rows["orders"])                                        # Trinkgeld: eigene Zeilen
    tip_list = tip.pop("list")
    s["tips"] = {**tip, "paid_out": c.tip_out_cents}
    apply_corrections(s, rows)                                                      # T45: frühere Tage
    from . import anomalies, selfuse
    s["anomalies"] = anomalies.find(store, rows)                                    # S2: Auffälligkeiten
    s["by_hour"] = by_hour(rows["orders"])                                          # F3: Saison-Auswertung
    s["selfuse"] = selfuse.period(store, [o["id"] for o in rows["orders"]])         # F1: Eigenverbrauch
    from . import kds
    s["kds"] = kds.period_stats(store, [o["id"] for o in rows["orders"]])           # T65: Zeit bis «Fertig»
    _by_staff(store, s, rows)                                                       # Abrechnung pro Person
    tip = s["tips"]
    expected, diff = cash_check(s["net"], float_cents=c.float_cents, counted=c.counted_cents, card=c.card_cents,
                                twint=c.twint_cents, other=c.other_cents, payrexx=s["payrexx"]["cents"],
                                tip=tip["total"], tip_out=c.tip_out_cents, no_cash=no_cash(s),
                                depot=(s.get("depot") or {}).get("saldo", 0))
    last = store.query_one("SELECT id, chain_hash, sig FROM closings ORDER BY id DESC LIMIT 1")
    no = (last["id"] if last else 0) + 1
    rec = {"id": no, "created_at": now_iso(), "by_user": actor, "period_from": s["period_from"],
           "period_to": s["period_to"], "first_order": s["first_order"], "last_order": s["last_order"],
           "orders": s["orders"], "gross_cents": s["gross"], "storno_cents": s["storno"], "net_cents": s["net"],
           "float_cents": c.float_cents, "counted_cents": c.counted_cents, "card_cents": c.card_cents,
           "twint_cents": c.twint_cents, "other_cents": c.other_cents, "expected_cents": expected,
           "difference_cents": diff, "note": " ".join(c.note.split()) or None}
    s["vat_enabled"] = lb.vat_enabled(store)
    s["vat_number"] = store.setting("vat_number", "") or None
    s["event_name"] = store.setting("event_name", "")
    s["currency"] = store.setting("currency", "CHF")
    summary_json = json.dumps(s, ensure_ascii=False, sort_keys=True)
    csv_bytes = period_csv(rows, tip_list)
    prev = last["chain_hash"] if last else None
    h = chain_hash(rec, summary_json, csv_bytes, prev)
    sig = lb.sign_closing(rec, summary_json, csv_bytes, last["sig"] if last else None)     # T50
    last_order = s["last_order"] or 0
    max_cancel = max((x["id"] for x in rows["cancels"]), default=0)
    max_receipt = max((x["id"] for x in rows["receipts"]), default=0)
    max_rcopy = max((x["id"] for x in rows["rcopies"]), default=0)
    cols = list(rec) + ["summary", "orders_csv", "prev_hash", "chain_hash", "sig"]
    vals = list(rec.values()) + [summary_json, _pack(csv_bytes), prev, h, sig]
    # Kam während der Berechnung ein Storno zu einer der Bestellungen dazu, fehlte es in den Summen, die
    # Bestellung wäre aber abgeschlossen: dann bleibt created_at leer, der Batch scheitert und es wird neu gerechnet
    marks = ["?"] * len(cols)
    at = cols.index("created_at")
    marks[at] = ("CASE WHEN EXISTS(SELECT 1 FROM cancellations x JOIN orders o ON o.id=x.order_id WHERE "
                 "x.closing_id IS NULL AND x.id>? AND o.closing_id IS NULL AND o.test=0 AND o.id<=?) "
                 "OR EXISTS(SELECT 1 FROM tips x JOIN orders o ON o.id=x.order_id WHERE x.id>? AND "
                 "o.closing_id IS NULL AND o.test=0 AND o.id<=?) "
                 # T40: inzwischen ein Tisch eröffnet (Prüfung oben ist vorbei) -> neu rechnen, dann «offene Tische»
                 "OR EXISTS(SELECT 1 FROM orders o JOIN tabs tb ON tb.id=o.tab_id WHERE o.closing_id IS NULL AND "
                 "o.test=0 AND o.id<=? AND tb.closed_at IS NULL) "
                 # T45: Zahlungen, Zahlarten, Rückerstattungen oder Korrekturen geändert, oder eine Kartenzahlung offen
                 f"OR ({FINGERPRINT_SQL}) <> ? "
                 "OR EXISTS(SELECT 1 FROM payrexx_payments WHERE status='waiting' AND test=0) THEN NULL ELSE ? END")
    vals[at:at] = [max_cancel, last_order, max_tip, last_order, last_order, fingerprint]
    max_corr = max((x["id"] for x in rows["corrections"]), default=0)
    stmts = [(f"INSERT INTO closings({', '.join(cols)}) VALUES ({', '.join(marks)})", tuple(vals)),
             ("UPDATE orders SET closing_id=? WHERE closing_id IS NULL AND test=0 AND id<=?", (no, last_order)),
             ("UPDATE cancellations SET closing_id=? WHERE closing_id IS NULL AND id<=? AND order_id IN "
              "(SELECT id FROM orders WHERE test=0)", (no, max_cancel)),
             ("UPDATE receipts SET closing_id=? WHERE closing_id IS NULL AND test=0 AND id<=?", (no, max_receipt)),
             ("UPDATE receipt_copies SET closing_id=? WHERE closing_id IS NULL AND id<=? AND receipt_id IN "
              "(SELECT id FROM receipts WHERE test=0)", (no, max_rcopy)),
             ("UPDATE corrections SET closing_id=? WHERE closing_id IS NULL AND id<=?", (no, max_corr)),   # T45
             ("UPDATE depot_returns SET closing_id=? WHERE closing_id IS NULL AND test=0 AND id<=?",       # F2
              (no, max((x["id"] for x in rows["depot_ret"]), default=0))),
             # T45: diese Kartenzahlungen sind in diesem Abschluss gezählt – nie später nochmals «früherer Tage»
             ("UPDATE payrexx_payments SET closing_id=? WHERE closing_id IS NULL AND status='confirmed' AND test=0 "
              "AND order_id IN (SELECT id FROM orders WHERE closing_id=?)", (no, no)),
             # … und nachträglich bestätigte (Korrektur late_payment, eben in diesem Abschluss gebucht)
             ("UPDATE payrexx_payments SET closing_id=? WHERE closing_id IS NULL AND EXISTS (SELECT 1 FROM corrections c "
              "WHERE c.kind='late_payment' AND c.key = 'late:' || payrexx_payments.id AND c.closing_id=?)", (no, no)),
             # Ende der Kette mit Schlüssel: auch der letzte Abschluss lässt sich nicht ohne Schlüssel neu rechnen
             ("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
              (CHAIN_HEAD, chain_head(no, h))),
             # T50: ab hier ist jeder Abschluss signiert – eine fehlende Signatur ist dann entfernt, nicht «alt»
             ("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO NOTHING", (lb.SIGN_FROM, str(no))),
             lb.audit_stmt(actor, "closing", closing=no, orders=s["orders"], net=s["net"], difference=diff)]
    from . import staff
    stmts += staff.closing_stmts(store)                # persönliche Anmeldung: auf Wunsch alle abmelden
    try:
        store.batch(stmts, transaction=True)
    except StoreError as e:
        if STORNO_MEANWHILE in str(e):
            if _attempt < 3:
                return create_closing(store, actor, c, _attempt + 1)
            raise LedgerError(t("err.ledger.closing_busy"), 409) from None
        if e.is_unique_violation:
            raise LedgerError(t("err.ledger.closing_busy"), 409) from None
        raise
    log.info("Tagesabschluss %d: %d Bestellungen, netto %s", no, s["orders"], money(s["net"]))
    return closing_public(store.query_one("SELECT * FROM closings WHERE id=?", (no,)) or {})


def sign_from(store: Store) -> int | None:
    """Nummer des ersten signierten Abschlusses (T50), sonst None."""
    v = store.setting(lb.SIGN_FROM, "") or ""
    return int(v) if v.isdigit() else None


def no_cash(s: dict) -> int:
    """Eigenverbrauch, Gutscheine und Rechnungen (T58): gebucht, aber kein Geld in der Kasse (F1)."""
    bp = s.get("by_payment") or {}
    return int(bp.get("selfuse", 0)) + int(bp.get("voucher", 0)) + int(bp.get("invoice", 0))


def by_hour(orders: list[dict]) -> dict[str, dict]:
    """Bestellungen und Betrag (vor Storno) pro Stunde («18»: 18:00–18:59) – für die Saison-Auswertung (F3)."""
    out: dict[str, dict] = {}
    for o in orders:
        e = out.setdefault(str(o["created_at"])[11:13], {"orders": 0, "gross": 0})
        e["orders"] += 1
        e["gross"] += int(o["total_cents"])
    return dict(sorted(out.items()))


def closing_public(r: dict) -> dict:
    out = {k: r.get(k) for k in _CLOSING_FIELDS}
    out["chain_hash"] = r["chain_hash"]
    out["paper_code"] = paper_code(r["chain_hash"])
    out["summary"] = json.loads(r["summary"])
    return out


def verify_closing(store: Store, cid: int) -> dict:
    """Prüfsumme neu rechnen (aus den gespeicherten Zahlen, der Auswertung und der CSV) und die Kette prüfen."""
    r = store.query_one("SELECT * FROM closings WHERE id=?", (cid,))
    if not r:
        raise LedgerError(t("err.ledger.closing_unknown"), 404)
    prev = store.query_one("SELECT chain_hash FROM closings WHERE id<? ORDER BY id DESC LIMIT 1", (cid,))
    try:
        csv_bytes = _unpack(r["orders_csv"])
    except (ValueError, OSError):
        return {"ok": False, "hash_ok": False, "chain_ok": False, "state": "bad"}
    keyed_before = bool(store.scalar("SELECT 1 FROM closings WHERE id<? AND chain_hash LIKE ? LIMIT 1",
                                     (cid, CHAIN_V2 + "%")))
    state = check_chain_hash(r, csv_bytes, keyed_before)
    head = store.setting(CHAIN_HEAD, "")
    last = store.scalar("SELECT MAX(id) FROM closings")
    if head and cid == last and state in ("ok", "legacy"):          # der letzte: passt er zum Ende der Kette?
        if head.partition(":")[0] != lb.key_id():
            state = "other_key"
        elif not hmac.compare_digest(head, chain_head(cid, r["chain_hash"])):
            state = "bad"
    hash_ok = state in ("ok", "legacy")
    chain_ok = (r["prev_hash"] or None) == (prev["chain_hash"] if prev else None)
    psig = store.scalar("SELECT sig FROM closings WHERE id<? ORDER BY id DESC LIMIT 1", (cid,))
    signed_before = bool(store.scalar("SELECT 1 FROM closings WHERE id<? AND sig IS NOT NULL AND sig<>'' LIMIT 1", (cid,)))
    sig = lb.check_closing_sig(lb.public_key(), r, r["summary"], csv_bytes, psig, sign_from(store), signed_before)
    if sig == "bad" and state == "other_key":                   # anderer Schlüssel: nicht prüfbar, nicht falsch
        sig = "other_key"
    return {"ok": hash_ok and chain_ok and sig != "bad", "hash_ok": hash_ok, "chain_ok": chain_ok, "state": state,
            "chain_hash": r["chain_hash"], "sig": sig}


def verify_paper(store: Store, cid: int, code: str) -> dict:
    """Kontrollcode vom Papier (Abschluss-Bon, PDF) prüfen: passt er zur gespeicherten Prüfsumme dieses Abschlusses
    und ist die Kette von Abschluss 1 bis hier ganz (jeder verweist auf den vorherigen, jede Prüfsumme stimmt)?
    -> {match, chain_ok, closings (geprüft), bad (Nummern, die nicht stimmen)}"""
    r = store.query_one("SELECT id, chain_hash FROM closings WHERE id=?", (cid,))
    if not r:
        raise LedgerError(t("err.ledger.closing_unknown"), 404)
    want = paper_code(r["chain_hash"])                 # als Bytes: Umlaute im Eingetippten geben «falsch», keinen Fehler
    match = bool(want) and hmac.compare_digest(norm_code(code).encode(), want.encode())
    bad = []
    for x in store.query("SELECT id FROM closings WHERE id<=? ORDER BY id", (cid,)):
        v = verify_closing(store, x["id"])
        if not v["ok"] and v["state"] != "other_key":          # früherer Schlüssel: nicht prüfbar, nicht falsch
            bad.append(x["id"])
    return {"match": match, "chain_ok": not bad, "closings": cid, "bad": bad[:30]}


# -- Handy: Zahlart und Storno ----------------------------------------------------------------------------
class PaymentIn(BaseModel):
    client_uuid: str = Field(min_length=8, max_length=64)
    # nie «payrexx» vom Handy: das setzt nur der Server, wenn eine Kartenzahlung bestätigt ist (Review 2026-11, S9)
    payment: str = Field(pattern="^(cash|card|twint|other)$")


@router.post("/api/orders/payment", dependencies=[Depends(devices.phone_only)])
async def phone_payment(p: PaymentIn):
    try:
        await db(set_payment, rt.store, payment=p.payment, client_uuid=p.client_uuid)
    except LedgerError as e:
        raise _http(e) from None
    return {"ok": True}


# -- Handy: Stand der eigenen Bestellungen für den Verlauf --------------------------------------------
# Der Verlauf liegt auf dem Handy (letzte 40). Tagesabschluss oder «Bestellungen löschen» auf dem Pi kennt er nicht –
# darum fragt die App hier nach: pro Kennung nur der Stand, nie der Inhalt (die Kennungen sind zufällig, 128 Bit).
STATUS_MAX = 60
UUID_RE = r"^[A-Za-z0-9_-]{8,64}$"


class StatusIn(BaseModel):
    uuids: list[str] = Field(default_factory=list, max_length=STATUS_MAX)


def order_states(store: Store, uuids: list[str]) -> dict[str, str]:
    """-> {Kennung: open | storno (ganz storniert) | tab_done (Tisch abgerechnet) | closed (im Tagesabschluss) |
    gone (auf dem Pi nicht mehr da: gelöscht oder nie angekommen)}"""
    out = dict.fromkeys(uuids, "gone")
    if not uuids:
        return out
    ph = ",".join("?" * len(uuids))
    for r in store.query(
            f"SELECT o.client_uuid AS u, o.closing_id, o.total_cents, t.closed_at AS tab_closed, "
            f"COALESCE((SELECT SUM(c.amount_cents) FROM cancellations c WHERE c.order_id=o.id), 0) AS cancelled, "
            f"EXISTS(SELECT 1 FROM cancellations c WHERE c.order_id=o.id) AS has_cancel "
            f"FROM orders o LEFT JOIN tabs t ON t.id=o.tab_id WHERE o.client_uuid IN ({ph})", tuple(uuids)):
        # «storno» nur mit Storno: Total 0 ohne (Depot verrechnet, Gratis-Produkt) ist eine gewöhnliche Bestellung
        out[r["u"]] = ("closed" if r["closing_id"] else "storno" if r["has_cancel"] and r["total_cents"] - r["cancelled"] <= 0
                       else "tab_done" if r["tab_closed"] else "open")
    return out


def order_tables(store: Store, uuids: list[str]) -> dict[str, str]:
    """{Kennung: Tisch} für Bestellungen an (auch schon abgerechneten) offenen Tischen – der Verlauf am Handheld folgt so einem Tischwechsel."""
    if not uuids:
        return {}
    return {r["u"]: r["label"] for r in store.query(
        "SELECT o.client_uuid AS u, tb.table_label AS label FROM orders o JOIN tabs tb ON tb.id=o.tab_id "
        f"WHERE o.client_uuid IN ({','.join('?' * len(uuids))})", tuple(uuids))}


@router.post("/api/orders/status", dependencies=[Depends(devices.phone_only)])
async def phone_order_states(s: StatusIn):
    uuids = list(dict.fromkeys(u for u in s.uuids if re.match(UUID_RE, u)))
    return {"states": await db(order_states, rt.store, uuids), "tables": await db(order_tables, rt.store, uuids)}


class TipIn(BaseModel):
    client_uuid: str = Field(min_length=8, max_length=64)
    tip_cents: int = Field(ge=0, le=tips.MAX_CENTS)                      # Summe der Bestellung (ohne Payrexx)


class OrderPayIn(BaseModel):
    key: str = Field(min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    amount_cents: int = Field(ge=1, le=10_000_000)
    payment: str | None = Field(default=None, pattern="^(cash|card|twint|other|payrexx|voucher)$")   # voucher: nur bestehende
    tip_cents: int = Field(default=0, ge=0, le=tips.MAX_CENTS)
    person: int | None = Field(default=None, ge=1, le=99)
    items: dict[str, int] | None = None


class OrderPaysIn(BaseModel):
    client_uuid: str = Field(min_length=8, max_length=64)
    payments: list[OrderPayIn] = Field(default_factory=list, max_length=99)


PART_TOO_MUCH = "NOT NULL constraint failed: order_payments.created_at"     # siehe set_order_payments()
UNDO_CLOSED = "NOT NULL constraint failed: audit_log.at"                     # ebenso (Rücknahme nach dem Abschluss)
# Netto einer Bestellung und ihre gültigen Teilzahlungen – als SQL im Schreibbefehl (wie tabs.LIMIT_SQL)
_ORDER_NET = ("((SELECT total_cents FROM orders WHERE id=?) - COALESCE((SELECT SUM(amount_cents) FROM cancellations "
              "WHERE order_id=?), 0))")
_ORDER_PAID = "COALESCE((SELECT SUM(amount_cents) FROM order_payments WHERE order_id=? AND undone_at IS NULL), 0)"


# «payrexx» gilt nur, soweit bestätigte Kartenzahlungen der Bestellung die Teilzahlungen «payrexx» decken (Review 2026-11,
# S9: diese Zahlart setzt sonst nur der Server). Geprüft im Schreibbefehl: zwei Anfragen zugleich können dieselbe
# Kartenzahlung nicht zweimal belegen, und im selben Batch zurückgenommene Teilzahlungen zählen schon nicht mehr.
# nur Zahlungen derselben Art (Übung/echt) wie die Bestellung: eine übrig gebliebene Übungszahlung deckt nichts (R58)
_PRX_CONFIRMED = ("COALESCE((SELECT SUM(x.amount_cents - x.tip_cents) FROM payrexx_payments x WHERE x.order_id=? "
                  "AND x.status='confirmed' AND x.test=(SELECT test FROM orders WHERE id=x.order_id)), 0)")
_PRX_USED = ("COALESCE((SELECT SUM(amount_cents) FROM order_payments WHERE order_id=? AND undone_at IS NULL "
             "AND payment='payrexx'), 0)")


def set_order_payments(store: Store, uuid: str, pays: list[OrderPayIn], device: str, _attempt: int = 0) -> dict:
    """Alle Teilzahlungen einer sofort kassierten Bestellung: neue eintragen, fehlende als zurückgenommen
    markieren – jede Änderung im Protokoll. Abgeschlossene Bestellung: 409. Zusammen höchstens das Total (gerundet).
    Geprüft wird im Schreibbefehl selbst: ein Storno oder Abschluss zwischen Lesen und Schreiben lässt keine
    Überzahlung und keine Teilzahlung an einer abgeschlossenen Bestellung zurück (der ganze Batch scheitert)."""
    order = store.query_one("SELECT id, total_cents, closing_id, tab_id, test FROM orders WHERE client_uuid=?", (uuid,))
    if not order:
        raise LedgerError(t("err.ledger.order_unknown"), 404)
    if order["tab_id"]:
        raise LedgerError(t("err.ledger.order_tab"), 409)                # offener Tisch: über /api/tabs/…/pay
    oid = order["id"]
    have = {r["key"]: r for r in store.query("SELECT key, amount_cents, payment, undone_at FROM order_payments "
                                              "WHERE order_id=?", (oid,))}
    want = {p.key: p for p in pays}
    new = [p for k, p in want.items() if k not in have]
    # Gutscheine (F1) setzt nur der Server beim Einlösen: das Handheld legt keine an und nimmt keine zurück
    if any(p.payment == "voucher" for p in new):
        raise LedgerError(t("err.voucher.client"), 422)
    gone = [k for k, r in have.items() if k not in want and r["undone_at"] is None and r["payment"] != "voucher"]
    if not new and not gone:
        return {"ok": True, "changed": 0}
    if order["closing_id"]:
        raise LedgerError(t("err.ledger.closed"), 409)
    if new:                                            # Schlüssel einer anderen Bestellung: 409 (vor der Obergrenze)
        marks = ",".join("?" * len(new))
        if store.scalar(f"SELECT 1 FROM order_payments WHERE key IN ({marks}) AND order_id<>? LIMIT 1",
                        (*(p.key for p in new), oid)):
            raise LedgerError(t("err.ledger.pay_key_used"), 409)
    ts = now_iso()
    actor = f"device:{device}"
    stmts: list[Stmt] = []
    for k in gone:                                     # zuerst zurücknehmen: danach ist wieder Platz für neue
        # Protokoll nur, wenn die Rücknahme etwas änderte – und dann mit leerer Zeit (der Batch scheitert), falls die
        # Bestellung inzwischen abgeschlossen ist: auch eine reine Rücknahme prüft den Abschluss beim Schreiben
        audit_sql, audit_args = lb.audit_if_changed_stmt(actor, "order_part_undo", order=oid,
                                                         amount=have[k]["amount_cents"], payment=have[k]["payment"])
        stmts += [("UPDATE order_payments SET undone_at=? WHERE key=? AND order_id=? AND undone_at IS NULL", (ts, k, oid)),
                  (audit_sql.replace("SELECT ?,?,?,?", "SELECT CASE WHEN (SELECT closing_id FROM orders WHERE id=?) IS NULL "
                                     "THEN ? END,?,?,?"), (oid, *audit_args))]
    for p in new:
        # created_at bleibt leer (der Batch scheitert), wenn die Bestellung inzwischen abgeschlossen ist oder alle
        # Teilzahlungen zusammen mehr als das Total wären (bar auf 5 Rappen gerundet: höchstens das gerundete Total).
        # «payrexx» ohne bestätigte Deckung: NULL = wie die Zahlart der Bestellung
        stmts += [("INSERT INTO order_payments(key, order_id, amount_cents, payment, tip_cents, person, items, by_device, "
                   f"created_at) SELECT ?,?,?, CASE WHEN ?='payrexx' AND ? + {_PRX_USED} > {_PRX_CONFIRMED} THEN NULL "
                   f"ELSE ? END, ?,?,?,?, CASE WHEN ? + {_ORDER_PAID} <= MAX({_ORDER_NET}, ({_ORDER_NET} + 2) / 5 * 5) AND "
                   "(SELECT closing_id FROM orders WHERE id=?) IS NULL THEN ? END",
                   (p.key, oid, p.amount_cents, p.payment, p.amount_cents, oid, oid, p.payment, p.tip_cents, p.person,
                    json.dumps(p.items) if p.items else None, device, p.amount_cents, oid, oid, oid, oid, oid, oid, ts)),
                  lb.audit_stmt(actor, "order_part_pay", order=oid, amount=p.amount_cents, payment=p.payment,
                                person=p.person)]
        if p.payment == "payrexx":                     # nur wenn der Schreibbefehl eben auf «wie die Bestellung» fiel
            audit = lb.audit_stmt(actor, "order_part_payrexx_unconfirmed", order=oid, amount=p.amount_cents)
            stmts.append((audit[0].replace(" VALUES (?,?,?,?)", " SELECT ?,?,?,? WHERE (SELECT payment FROM "
                                           "order_payments WHERE key=?) IS NULL"), (*audit[1], p.key)))
    try:
        store.batch(stmts, transaction=True)
    except StoreError as e:
        if UNDO_CLOSED in str(e):                      # Rücknahme, aber inzwischen abgeschlossen
            raise LedgerError(t("err.ledger.closed"), 409) from None
        if PART_TOO_MUCH in str(e):
            if store.scalar("SELECT closing_id FROM orders WHERE id=?", (oid,)):
                raise LedgerError(t("err.ledger.closed"), 409) from None
            if _attempt < 1:                           # gleiche Anfrage zugleich (NOT NULL vor UNIQUE): neu lesen
                return set_order_payments(store, uuid, pays, device, _attempt + 1)
            raise LedgerError(t("err.ledger.paid_too_much"), 422) from None
        if e.is_unique_violation:                      # gleiche Anfrage zugleich: neu lesen; Schlüssel anderswo: 409
            if _attempt < 1:
                return set_order_payments(store, uuid, pays, device, _attempt + 1)
            raise LedgerError(t("err.ledger.pay_key_used"), 409) from None
        raise
    return {"ok": True, "changed": len(new) + len(gone)}


@router.post("/api/orders/payments", dependencies=[Depends(devices.phone_only)])
async def phone_order_payments(p: OrderPaysIn, request: Request):
    """Teilzahlungen einer Bestellung (Teilen pro Person, Einzeln, Rückgeld): jeweils alle, die am Handy gelten."""
    info = devices.client_cert(request)
    device = lb.device_label(info["name"] if info else None, _app_name(request)) or "?"
    try:
        return await db(set_order_payments, rt.store, p.client_uuid, p.payments, device)
    except LedgerError as e:
        raise _http(e) from None


@router.post("/api/orders/tip", dependencies=[Depends(devices.phone_only)])
async def phone_tip(p: TipIn, request: Request):
    """Trinkgeld einer Bestellung (bar, Karte, TWINT – mit Payrexx steht es bei der Zahlung). Ersetzt den alten Wert."""
    info = devices.client_cert(request)
    res = await db(tips.set_tip, rt.store, client_uuid=p.client_uuid, amount=p.tip_cents,
                   device=lb.device_label(info["name"] if info else None, _app_name(request)))
    if res == "unknown":
        raise HTTPException(404, t("err.ledger.order_unknown"))
    if res == "closed":
        raise HTTPException(409, t("err.ledger.closed"))
    return {"ok": True}


class StornoLine(BaseModel):
    line_no: int = Field(ge=1, le=10000)
    qty: int = Field(ge=1, le=999)
    back: bool = False                                          # «Ware noch da»: zählt wieder in den Bestand


def back_lines(lines: list[StornoLine] | None) -> set[int]:
    return {x.line_no for x in lines or () if x.back}


class PhoneStornoIn(BaseModel):
    client_uuid: str = Field(min_length=8, max_length=64)
    order_uuid: str = Field(min_length=8, max_length=64)
    lines: list[StornoLine] | None = Field(default=None, max_length=200)     # None = alles
    reason: str = Field(pattern="^(" + "|".join(lb.REASONS) + ")$")
    note: str = Field(default="", max_length=80)


def _app_name(request: Request) -> str:
    """Name, den die Bedienung in der App eingetragen hat (Kopf X-Festpos-Device, wie bei der Bestellung)."""
    from urllib.parse import unquote
    return " ".join(unquote(request.headers.get("X-Festpos-Device", "")).split())[:40]


async def _storno_device(request: Request) -> dict:
    """Storno am Handy nur mit der Rolle «Bedienung + Storno» oder «Festleitung» (Verwaltung › Geräte, Name aus dem
    Zertifikat)."""
    info = devices.client_cert(request)
    if not info or await db(lb.device_role, rt.store, info) not in lb.STORNO_ROLES:
        raise HTTPException(403, t("err.ledger.no_storno_right"))
    return info


@router.get("/api/orders/lines", dependencies=[Depends(devices.phone_only)])
async def phone_order_lines(request: Request, uuid: str = Query(min_length=8, max_length=64)):
    """Positionen einer Bestellung mit dem, was schon storniert ist – für das Storno-Fenster am Handy.
    Die Positionen (line_no) sortiert der Server selbst; die Reihenfolge am Handy passt nicht dazu."""
    await _storno_device(request)

    def run():
        oid = rt.store.scalar("SELECT id FROM orders WHERE client_uuid=?", (uuid,))
        return order_detail(rt.store, oid) if oid else None
    d = await db(run)
    if not d:
        raise HTTPException(404, t("err.ledger.order_unknown"))
    return {"order_id": d["id"], "closed": bool(d["closing_id"]), "test": bool(d["test"]), "payment": d["payment"],
            "total_cents": d["total_cents"], "storno_cents": d["storno_cents"], "net_cents": d["net_cents"],
            "items": [{k: i[k] for k in ("line_no", "product_id", "name", "options", "note", "price_cents", "qty", "cancelled",
                                        "counted")}
                      for i in d["items"]]}


@router.post("/api/orders/storno", dependencies=[Depends(devices.phone_only)])
async def phone_storno(s: PhoneStornoIn, request: Request):
    """Storno am Handy – nur mit der Rolle «Bedienung + Storno» (Verwaltung › Geräte)."""
    info = await _storno_device(request)
    o = await db(rt.store.query_one, "SELECT o.id, o.tab_id, tb.closed_at FROM orders o LEFT JOIN tabs tb ON "
                 "tb.id=o.tab_id WHERE o.client_uuid=?", (s.order_uuid,))
    if not o:
        raise HTTPException(404, t("err.ledger.order_unknown"))
    oid = o["id"]
    # R43: Bestellung eines offenen Tisches nur am Tisch stornieren (dort gelten «Einzeln» bezahlt und «nie mehr als
    # offen»); ein abgerechneter Tisch ist bezahlt – stornieren nur in der Verwaltung. Beim
    # Zusammenlegen wechselt tab_id zu einem anderen offenen Tisch (tabs.move) – die Regel bleibt dieselbe.
    if o["tab_id"] and not await db(rt.store.scalar, "SELECT 1 FROM cancellations WHERE client_uuid=?",
                                    (s.client_uuid,)):
        seat = await db(rt.store.setting, "table_word", "Tisch") == "Platz"
        word = t("app.word.seat.one" if seat else "app.word.table.one")
        raise HTTPException(409, t("err.ledger.storno_tab_closed" if o["closed_at"] else "err.ledger.storno_at_tab",
                                   word=word))
    lines = {x.line_no: x.qty for x in s.lines} if s.lines else None
    try:
        res = await db(cancel, rt.store, order_id=oid, lines=lines, reason=s.reason, note=s.note,
                       by_device=lb.device_label(info["name"], _app_name(request)), client_uuid=s.client_uuid,
                       back=back_lines(s.lines))
    except LedgerError as e:
        raise _http(e) from None
    for pid in res["printer_ids"]:
        rt.spooler.notify(pid)
    await db(_gast_refund, oid)
    return res


def _gast_refund(order_id: int) -> None:
    """T22/T37: Storno einer Online-Bestellung – den Rückerstattungsauftrag (im Storno-Batch angelegt) gleich senden.
    Auch bei einem Duplikat: war der erste Versuch unterbrochen, geht das Geld jetzt zurück."""
    from . import gast
    gast.process_for_order(order_id)


# -- Quittung (app/receipts.py) ------------------------------------------------------------------------------
class ReceiptItem(BaseModel):
    product_id: int = Field(ge=1)
    qty: int = Field(ge=1, le=999)
    options: str | None = Field(default=None, max_length=300)


REQ_ID = r"^[A-Za-z0-9-]{8,64}$"


class ShareIn(BaseModel):
    person: int = Field(ge=1, le=99)
    persons: int | None = Field(default=None, ge=1, le=99)
    amount: int = Field(ge=1, le=10_000_000)


class PhoneReceiptIn(BaseModel):
    order_uuid: str | None = Field(default=None, min_length=8, max_length=64)
    tab_id: int | None = Field(default=None, ge=1)                          # offener Tisch: über alle Bestellungen
    payment: str | None = Field(default=None, pattern="^(cash|card|twint|other|payrexx)$")   # Tisch: Zahlart an der Kasse
    request_id: str = Field(pattern=REQ_ID)                                   # gleiche Nummer = gleiche Quittung
    items: list[ReceiptItem] | None = Field(default=None, max_length=200)   # None = ganze Bestellung (was offen ist)
    part: int | None = Field(default=None, ge=1, le=99)                      # Person bei «Einzeln»
    copy_of: int | None = Field(default=None, ge=1)                          # Kopie dieser Quittung (id)
    share: ShareIn | None = None                                             # Teilen: Anteil einer Person


async def _receipt_reply(res: dict) -> dict:
    """Drucker wecken. (Über CHF 400 mit MWST verlangt receipts.issue Name und Ort – am Handy gar nicht.)"""
    if rt.spooler and res.get("printer_id"):
        rt.spooler.notify(res["printer_id"])
    return res


@router.post("/api/orders/receipt", dependencies=[Depends(devices.phone_only)])
async def phone_receipt(r: PhoneReceiptIn, request: Request):
    """Quittung am Handy: ganze Bestellung, die Positionen einer Person (Einzeln) oder eine Kopie."""
    info = devices.client_cert(request)
    by = lb.device_label(info["name"] if info else None, _app_name(request)) or "?"
    oid = None
    if r.tab_id:                                       # offener Tisch: nur wer ihn abrechnen darf (app/tabs.py)
        from . import tabs as tabs_mod
        tab = await db(rt.store.query_one, "SELECT * FROM tabs WHERE id=?", (r.tab_id,))
        if not tab:
            raise HTTPException(404, t("err.tab.unknown"))
        if not await db(tabs_mod.may_settle, rt.store, tab, info):
            raise HTTPException(403, t("err.tab.no_right", owner=tab.get("owner_name") or "?"))
    else:
        oid = await db(rt.store.scalar, "SELECT id FROM orders WHERE client_uuid=?", (r.order_uuid or "",))
        if not oid:
            raise HTTPException(404, t("err.receipt.order_not_yet"))
    try:
        if r.copy_of:
            src = await db(receipts.source, rt.store, order_id=oid, tab_id=r.tab_id)
            if await db(rt.store.scalar, "SELECT order_uuid FROM receipts WHERE id=?", (r.copy_of,)) != src["key"]:
                raise receipts.ReceiptError(t("err.receipt.unknown"), 404)
            res = await db(receipts.copies, rt.store, [r.copy_of], request_id=r.request_id, by_device=by)
        else:
            res = await db(receipts.issue, rt.store, order_id=oid, tab_id=r.tab_id, request_id=r.request_id, part=r.part,
                           by_device=by, payment=r.payment, share=r.share.model_dump() if r.share else None,
                           items=[i.model_dump() for i in r.items] if r.items is not None else None)
    except receipts.ReceiptError as e:
        raise HTTPException(e.status, str(e)) from None
    return await _receipt_reply(res)


class AdminReceiptIn(BaseModel):
    request_id: str = Field(pattern=REQ_ID)
    copy_of: int | None = Field(default=None, ge=1)
    recipient: str = Field(default="", max_length=300)                       # ältere Form: Zeilen (Skripte)
    recipient_name: str = Field(default="", max_length=48)       # über CHF 400 mit MWST: Name … (48 = eine Bonzeile)
    recipient_place: str = Field(default="", max_length=48)      # … und Ort des Gastes (Art. 26 MWSTG)


@admin_router.post("/orders/{oid}/receipt")
async def admin_receipt(oid: int, r: AdminReceiptIn, request: Request):
    """Quittung in der Verwaltung: was von der Bestellung noch nicht quittiert ist (sonst Kopien) oder eine Kopie."""
    try:
        if r.copy_of:
            order = await db(rt.store.query_one, "SELECT client_uuid, tab_id FROM orders WHERE id=?", (oid,))
            keys = await db(receipts.keys_of_order, rt.store, order) if order else []
            if await db(rt.store.scalar, "SELECT order_uuid FROM receipts WHERE id=?", (r.copy_of,)) not in keys:
                raise receipts.ReceiptError(t("err.receipt.unknown"), 404)
            res = await db(receipts.copies, rt.store, [r.copy_of], request_id=r.request_id, by_user=actor_of(request))
        else:
            name, place = " ".join(r.recipient_name.split()), " ".join(r.recipient_place.split())
            if bool(name) != bool(place):                  # Name UND Ort (T-0-N/FestPOS#12) – nicht nur eines
                raise receipts.ReceiptError(t("err.receipt.name_place"), 422)
            res = await db(receipts.issue, rt.store, order_id=oid, request_id=r.request_id, by_user=actor_of(request),
                           recipient=f"{name}\n{place}" if name else r.recipient)
    except receipts.ReceiptError as e:
        raise HTTPException(e.status, str(e)) from None
    return await _receipt_reply(res)


# -- Verwaltung --------------------------------------------------------------------------------------------
@admin_router.get("/orders")
async def list_orders(scope: str = Query("open", pattern="^(open|all)$"), q: str = Query("", max_length=40),
                      limit: int = Query(300, ge=1, le=2000)):
    where = ["1=1"] if scope == "all" else ["o.closing_id IS NULL"]
    args: list = []
    if q.strip():
        qs = q.strip()
        if qs.lstrip("#").isdigit():
            where.append(f"(o.id=? OR {lb.TABLE_SQL}=? COLLATE NOCASE)")
            args += [int(qs.lstrip("#")), qs]
        else:
            where.append(f"({lb.TABLE_SQL} LIKE ? OR o.device LIKE ? OR o.device_cert LIKE ?)")
            args += [f"%{qs}%", f"%{qs}%", f"%{qs}%"]
    rows = await db(rt.store.query, f"""
        SELECT o.id, o.created_at, {lb.TABLE_SQL} AS table_label, o.device, o.device_cert, o.total_cents, o.test, o.payment, o.closing_id,
               o.no_print, o.takeaway,
               COALESCE((SELECT SUM(amount_cents) FROM cancellations c WHERE c.order_id=o.id), 0) AS storno_cents,
               (SELECT SUM(qty) FROM order_items i WHERE i.order_id=o.id AND i.depot_id IS NULL) AS items
        FROM orders o WHERE {' AND '.join(where)} ORDER BY o.id DESC LIMIT ?""", (*args, limit))
    for r in rows:                                   # «XCover101 (Bedienung)»: Gerät und Name aus der App
        r["device"] = lb.device_label(r.pop("device_cert"), r["device"])
    return {"orders": rows, "payment_mode": await db(payment_mode, rt.store)}


@admin_router.get("/orders/{oid}")
async def get_order(oid: int):
    d = await db(order_detail, rt.store, oid)
    if not d:
        raise HTTPException(404, t("err.ledger.order_unknown"))
    d["receipt_enabled"] = await db(receipts.enabled, rt.store)
    return d


class AdminStornoIn(BaseModel):
    client_uuid: str = Field(min_length=8, max_length=64)
    lines: list[StornoLine] | None = Field(default=None, max_length=200)
    reason: str = Field(pattern="^(" + "|".join(lb.REASONS) + ")$")
    note: str = Field(default="", max_length=80)


@admin_router.post("/orders/{oid}/storno")
async def admin_storno(oid: int, s: AdminStornoIn, request: Request):
    lines = {x.line_no: x.qty for x in s.lines} if s.lines else None
    try:
        res = await db(cancel, rt.store, order_id=oid, lines=lines, reason=s.reason, note=s.note,
                       by_user=actor_of(request), client_uuid=s.client_uuid, back=back_lines(s.lines))
    except LedgerError as e:
        raise _http(e) from None
    for pid in res["printer_ids"]:
        rt.spooler.notify(pid)
    await db(_gast_refund, oid)
    return res


class AdminPaymentIn(BaseModel):
    payment: str | None = Field(default=None, pattern="^(" + "|".join(lb.PAYMENTS) + ")$")


@admin_router.put("/orders/{oid}/payment")
async def admin_payment(oid: int, p: AdminPaymentIn, request: Request):
    try:
        await db(set_payment, rt.store, payment=p.payment, order_id=oid, actor=actor_of(request))
    except LedgerError as e:
        raise _http(e) from None
    return {"ok": True}


@admin_router.get("/closings/open")
async def closing_open():
    s = await db(open_summary, rt.store)
    return {"summary": s, "payment_mode": await db(payment_mode, rt.store),
            "vat_enabled": await db(lb.vat_enabled, rt.store),
            "currency": await db(rt.store.setting, "currency", "CHF")}


@admin_router.post("/closings")
async def closing_create(c: ClosingIn, request: Request):
    try:
        return await db(create_closing, rt.store, actor_of(request), c)
    except LedgerError as e:
        raise _http(e) from None


@admin_router.get("/closings")
async def closing_list():
    rows = await db(rt.store.query, f"SELECT {', '.join(_CLOSING_FIELDS)}, chain_hash FROM closings ORDER BY id DESC")
    return {"closings": [{**r, "paper_code": paper_code(r["chain_hash"])} for r in rows]}


@admin_router.get("/closings/{cid}/pdf")
async def closing_pdf_get(cid: int):
    r = await db(rt.store.query_one, "SELECT * FROM closings WHERE id=?", (cid,))
    if not r:
        raise HTTPException(404, t("err.ledger.closing_unknown"))
    pdf = await db(closing_pdf, r)
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="abschluss-{cid:04d}.pdf"'})


@admin_router.get("/closings/{cid}/csv")
async def closing_csv_get(cid: int):
    r = await db(rt.store.query_one, "SELECT orders_csv FROM closings WHERE id=?", (cid,))
    if not r:
        raise HTTPException(404, t("err.ledger.closing_unknown"))
    return Response(_unpack(r["orders_csv"]), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="abschluss-{cid:04d}.csv"'})


@admin_router.get("/closings/signing-key")
async def closings_signing_key(fmt: str = Query("json", pattern="^(json|pem)$")):
    """T50: öffentlicher Schlüssel der Abschluss-Signaturen (nicht geheim) – für Revisionsstelle oder Treuhand."""
    def run():
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        pub = lb.public_key()
        pem = Ed25519PublicKey.from_public_bytes(pub).public_bytes(Encoding.PEM, PublicFormat.SubjectPublicKeyInfo)
        return pub, pem
    pub, pem = await db(run)
    if fmt == "pem":
        return Response(pem, media_type="application/x-pem-file",
                        headers={"Content-Disposition": 'attachment; filename="festpos-pruefschluessel.pem"'})
    import base64
    return {"public_key": base64.b64encode(pub).decode(), "fingerprint": lb.fingerprint(pub), "pem": pem.decode()}


@admin_router.get("/closings/{cid}/verify")
async def closing_verify(cid: int):
    try:
        return await db(verify_closing, rt.store, cid)
    except LedgerError as e:
        raise _http(e) from None


class PaperIn(BaseModel):
    code: str = Field(min_length=4, max_length=40)


@admin_router.post("/closings/{cid}/paper")
async def closing_paper(cid: int, p: PaperIn, request: Request):
    """S3: Kontrollcode vom Abschluss-Bon oder PDF prüfen (steht im Protokoll)."""
    try:
        res = await db(verify_paper, rt.store, cid, p.code)
    except LedgerError as e:
        raise _http(e) from None
    await db(lb.audit, rt.store, actor_of(request), "closing_paper", closing=cid, match=res["match"], chain=res["chain_ok"])
    return res


class ClosingBonIn(BaseModel):
    printer_id: int


@admin_router.post("/closings/{cid}/bon")
async def closing_bon(cid: int, b: ClosingBonIn):
    """S3: Abschluss-Bon mit Kontrollcode drucken (über die Warteschlange – der Code ist kein Geheimnis)."""
    from . import print_service as ps

    def run() -> int:
        if not rt.store.query_one("SELECT id FROM closings WHERE id=?", (cid,)):
            raise HTTPException(404, t("err.ledger.closing_unknown"))
        if b.printer_id not in ps.load_printers(rt.store):
            raise HTTPException(404, t("err.printer.not_found"))
        return ps.enqueue_closing(rt.store, b.printer_id, cid)
    return {"job": await db(run)}


@admin_router.get("/audit")
async def audit_list(q: str = Query("", max_length=60), limit: int = Query(300, ge=1, le=2000), sec: bool = False):
    if sec:                                              # nur Sicherheitsereignisse (T-0-N/FestPOS#11)
        from .sicherheit import ACTIONS
        like = f"%{q.strip()}%"
        rows = await db(rt.store.query, f"SELECT * FROM audit_log WHERE action IN ({','.join('?' * len(ACTIONS))}) "
                                        "AND (actor LIKE ? OR action LIKE ? OR details LIKE ?) ORDER BY id DESC LIMIT ?",
                        (*ACTIONS, like, like, like, limit))
    elif q.strip():
        like = f"%{q.strip()}%"
        rows = await db(rt.store.query, "SELECT * FROM audit_log WHERE actor LIKE ? OR action LIKE ? OR details LIKE ? "
                                        "ORDER BY id DESC LIMIT ?", (like, like, like, limit))
    else:
        rows = await db(rt.store.query, "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,))
    for r in rows:
        try:
            r["details"] = json.loads(r["details"] or "{}")
        except ValueError:
            r["details"] = {}
    return {"entries": rows}


# -- MWST ---------------------------------------------------------------------------------------------------
@admin_router.get("/vat")
async def vat_get():
    def run():
        number = rt.store.setting("vat_number", "")
        return {"enabled": lb.vat_enabled(rt.store), "number": number, "number_problem": lb.uid_problem(number),
                "takeaway": rt.store.setting("takeaway_enabled", "0") == "1",
                "rates": rt.store.query("SELECT id, code, rate_bp, valid_from FROM vat_rates ORDER BY code, valid_from"),
                "current": lb.vat_rates_on(rt.store), "codes": list(lb.VAT_CODES), "today": date.today().isoformat()}
    return await db(run)


class VatIn(BaseModel):
    enabled: bool
    number: str = Field(default="", max_length=40, pattern=r"^[\w .\-]*$")
    takeaway: bool | None = None                          # T52: Umschalter «Mitnehmen / vor Ort» (None = unverändert)


@admin_router.put("/vat")
async def vat_put(v: VatIn, request: Request):
    number = " ".join(v.number.split())
    await db(rt.store.batch, [
        ("INSERT INTO settings(key,value) VALUES ('vat_enabled', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         ("1" if v.enabled else "0",)),
        ("INSERT INTO settings(key,value) VALUES ('vat_number', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
         (number,)),
        *([("INSERT INTO settings(key,value) VALUES ('takeaway_enabled', ?) ON CONFLICT(key) DO UPDATE SET "
            "value=excluded.value", ("1" if v.takeaway else "0",))] if v.takeaway is not None else []),
        lb.audit_stmt(actor_of(request), "vat", enabled=v.enabled, number=number,
                      **({"takeaway": v.takeaway} if v.takeaway is not None else {}))])
    return await vat_get()


class VatRateIn(BaseModel):
    code: str = Field(pattern="^(" + "|".join(lb.VAT_CODES) + ")$")
    rate_bp: int = Field(ge=0, le=9999)
    valid_from: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


@admin_router.post("/vat/rates")
async def vat_rate_add(v: VatRateIn, request: Request):
    try:
        date.fromisoformat(v.valid_from)
    except ValueError:
        raise HTTPException(422, t("err.ledger.date")) from None
    try:
        await db(rt.store.batch, [
            ("INSERT INTO vat_rates(code, rate_bp, valid_from) VALUES (?,?,?)", (v.code, v.rate_bp, v.valid_from)),
            lb.audit_stmt(actor_of(request), "vat_rate", code=v.code, rate_bp=v.rate_bp, valid_from=v.valid_from)])
    except StoreError as e:
        if e.is_unique_violation:
            raise HTTPException(409, t("err.ledger.rate_exists")) from None
        raise
    return await vat_get()


@admin_router.delete("/vat/rates/{rid}")
async def vat_rate_delete(rid: int, request: Request):
    """Nur künftige Sätze lassen sich löschen (vergangene gehören zu gespeicherten Bestellungen)."""
    r = await db(rt.store.query_one, "SELECT * FROM vat_rates WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404)
    if r["valid_from"] <= date.today().isoformat():
        raise HTTPException(409, t("err.ledger.rate_in_use"))
    await db(rt.store.batch, [("DELETE FROM vat_rates WHERE id=?", (rid,)),
                              lb.audit_stmt(actor_of(request), "vat_rate_delete", **r)])
    return await vat_get()


class ProductVatIn(BaseModel):
    vat_code: str | None = Field(default=None, pattern="^(" + "|".join(lb.VAT_CODES) + ")$")
    vat_code_takeaway: str | None = Field(default=None, pattern="^(" + "|".join(lb.VAT_CODES) + ")$")   # T52


@admin_router.put("/products/{pid}/vat")
async def product_vat(pid: int, v: ProductVatIn, request: Request):
    """Satz vor Ort; mit vat_code_takeaway auch den Satz beim Mitnehmen (nicht mitgeschickt = unverändert)."""
    take = "vat_code_takeaway" in v.model_fields_set
    sql = "UPDATE products SET vat_code=?" + (", vat_code_takeaway=?" if take else "") + " WHERE id=?"
    args = (v.vat_code, v.vat_code_takeaway, pid) if take else (v.vat_code, pid)
    res = await db(rt.store.batch, [(sql, args),
                                    lb.audit_stmt(actor_of(request), "product_vat", product=pid, vat_code=v.vat_code,
                                                  **({"vat_code_takeaway": v.vat_code_takeaway} if take else {}))])
    if not res[0].rows_affected:
        raise HTTPException(404)
    return {"ok": True, "vat_code": v.vat_code, **({"vat_code_takeaway": v.vat_code_takeaway} if take else {})}


# -- Rollen der Handys ---------------------------------------------------------------------------------------
class DeviceRoleIn(BaseModel):
    device: str | None = Field(default=None, pattern=r"^[0-9A-Za-z]{1,64}$")   # Geräte-ID (Zertifikat oder Handy, T1)
    name: str | None = Field(default=None, min_length=1, max_length=40)       # alte Form: Gerätename
    role: str = Field(pattern="^(" + "|".join(lb.DEVICE_ROLES) + ")$")


def _set_device_role(d: DeviceRoleIn, actor: str) -> str | None:
    """Rolle speichern: Gerät mit Zertifikat in device_role_ids, Handy ohne Zertifikat beim Handy (geht beim Verknüpfen
    ans Gerät über). Alte Form mit Namen: das gültige Gerät dieses Namens, sonst wie früher device_roles. -> Name"""
    from . import device_ids
    items = device_ids.phones_raw(rt.store)
    phone = next((x for x in items if x.get("kind") == "phone" and d.device and x.get("id") == d.device), None)
    did = phone.get("cert") if phone else d.device
    if d.device and not phone and d.device not in device_ids.lineages(rt.store):
        raise HTTPException(404, t("err.device.not_found"))
    if not d.device:
        did = devices.device_by_name(d.name or "")
        phone = None if did else next((x for x in items if x.get("kind") == "phone"
                                       and device_ids.norm(x.get("name")) == device_ids.norm(d.name)), None)
        if not did and phone and phone.get("cert"):
            did = phone["cert"]
    audit = lambda name: lb.audit_stmt(actor, "device_role", name=name, role=d.role)  # noqa: E731
    if did:
        name = device_ids.lineages(rt.store).get(did, {}).get("name") or d.name
        rt.store.batch([*devices.set_role(did, d.role), audit(name)])
        return name
    if phone:
        phone["role"] = d.role
        rt.store.batch([device_ids.save_phones(items), audit(phone.get("name"))])
        return phone.get("name")
    if not d.name:
        raise HTTPException(422, t("err.device.not_found"))
    rt.store.batch([("INSERT INTO device_roles(name, role) VALUES (?,?) ON CONFLICT(name) DO UPDATE SET role=excluded.role",
                     (d.name, d.role)), audit(d.name)])
    return d.name


@admin_router.put("/devices/role")
async def device_role_put(d: DeviceRoleIn, request: Request):
    name = await db(_set_device_role, d, actor_of(request))
    return {"ok": True, "name": name}


def open_orders(store: Store) -> int:
    return int(store.scalar("SELECT COUNT(*) FROM orders WHERE closing_id IS NULL AND test=0") or 0)

