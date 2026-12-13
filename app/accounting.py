"""Buchhaltungs-Export: Buchungsjournal der Tagesabschlüsse für die Vereinsbuchhaltung (Banana, ClubDesk, Excel).

Pro Abschluss ein Beleg «FP-<Nummer>», gebucht über ein Durchlaufkonto («Tagesumsatz»), damit Zahlart und MWST-Satz
sich nicht vermischen:
  Umsatz pro MWST-Satz      Soll Durchlauf      Haben Ertrag (mit MWST-Code)
  Zahlung pro Zahlart       Soll Zahlungskonto  Haben Durchlauf       (nicht erfasst = Kasse)
  Trinkgeld pro Zahlart     Soll Zahlungskonto  Haben Trinkgeld (Verbindlichkeit ans Personal)
  Trinkgeld bar ausbezahlt  Soll Trinkgeld      Haben Kasse
  Kassendifferenz           Überschuss: Soll Kasse / Haben Differenz, Fehlbetrag umgekehrt
Das Durchlaufkonto geht pro Abschluss auf null auf (bleibt durch Rundung etwas, gibt es eine eigene Zeile).
Konten einstellbar (Einstellung «acct_accounts», nur Admin), Standard nach dem KMU-Kontenrahmen.

Formate: «banana» – Tabulator, Spalten Date, Doc, Description, AccountDebit, AccountCredit, Amount, VatCode, Datum
JJJJ-MM-TT; «csv» – Semikolon, deutsche Spaltennamen, Datum TT.MM.JJJJ (z.B. für ClubDesk oder Excel). Beide mit Punkt
als Dezimalzeichen. Vor dem ersten echten Import mit einer Kopie der Buchhaltung ausprobieren.
"""
from __future__ import annotations

import csv
import io
import json

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import i18n, ledger_base as lb
from .core import admin, current_user, db, rt
from .store import Store

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
KEY = "acct_accounts"
DEFAULTS = {"cash": "1000", "card": "1091", "twint": "1092", "other": "1099", "payrexx": "1093",
            "clearing": "1098", "revenue": "3200", "revenue_reduced": "3210", "revenue_lodging": "3220",
            "tips": "2060", "difference": "3809", "selfuse": "5820", "voucher": "2030", "depot": "2040",
            "invoice": "1100"}                                      # T58: auf Rechnung = Forderung (Debitoren)
# MWST-Codes für den Import (Banana Schweiz: Umsatz mit Satz): Code des Satzes -> Kürzel
VAT_CODES = {"normal": "V81", "reduced": "V26", "lodging": "V38"}
ACCOUNT_RE = r"^[A-Za-z0-9.\-]{1,20}$"


def accounts(store: Store) -> dict:
    try:
        own = json.loads(store.setting(KEY) or "{}")
    except ValueError:
        own = {}
    return {k: str(own.get(k) or v) for k, v in DEFAULTS.items()}


def _pay_account(acc: dict, kind: str) -> str:
    return acc.get(kind) or acc["cash"]                      # nicht erfasst («none») = Kasse


def journal_of(closing: dict, acc: dict) -> list[dict]:
    """Buchungen eines Abschlusses (Zeile aus closings) -> [{date, doc, text, debit, credit, cents, vat}]."""
    s = json.loads(closing["summary"])
    date = str(closing.get("period_to") or closing["created_at"])[:10]
    doc = f"FP-{closing['id']}"
    head = i18n.t("ledger.acct.text.closing", no=closing["id"])
    out: list[dict] = []

    def add(text: str, debit: str, credit: str, cents: int, vat: str = "") -> None:
        if not cents:
            return
        if cents < 0:                                        # negativ (z.B. Rückerstattung): Seiten tauschen
            debit, credit, cents = credit, debit, -cents
        out.append({"date": date, "doc": doc, "text": f"{head} – {text}", "debit": debit, "credit": credit,
                    "cents": cents, "vat": vat})

    clearing = acc["clearing"]
    revenue = 0
    by_vat = s.get("by_vat") or []
    if by_vat and s.get("vat_enabled"):
        for v in by_vat:
            konto = {"reduced": acc["revenue_reduced"], "lodging": acc["revenue_lodging"]}.get(v["code"], acc["revenue"])
            add(i18n.t("ledger.acct.text.revenue_vat", rate=f"{v['bp'] / 100:.2f}".rstrip("0").rstrip(".")), clearing, konto,
                v["gross"], VAT_CODES.get(v["code"], ""))
            revenue += v["gross"]
        if s["net"] - revenue:                               # ohne MWST (z.B. Eigenverbrauch ohne MWST, F1)
            add(i18n.t("ledger.acct.text.revenue_novat"), clearing, acc["revenue"], s["net"] - revenue)
            revenue = s["net"]
    else:
        add(i18n.t("ledger.acct.text.revenue"), clearing, acc["revenue"], s["net"])
        revenue = s["net"]
    dep = s.get("depot") or {}                              # F2: Depot – Verbindlichkeit, kein Umsatz
    if dep.get("in_orders"):
        add(i18n.t("ledger.acct.text.depot"), clearing, acc["depot"], dep["in_orders"])
        revenue += dep["in_orders"]
    if dep.get("paid"):
        add(i18n.t("ledger.acct.text.depot_paid"), acc["depot"], acc["cash"], dep["paid"])
    paid = 0
    for kind, cents in (s.get("by_payment") or {}).items():
        add(i18n.t("ledger.acct.text.payment", kind=i18n.t(f"ledger.pay.{kind}") if kind in lb.PAYMENTS or kind == "none"
                   else kind), _pay_account(acc, kind), clearing, cents)
        paid += cents
    if revenue != paid:                                     # Rundung: Durchlaufkonto auf null
        add(i18n.t("ledger.acct.text.rest"), _pay_account(acc, "cash") if paid < revenue else clearing,
            clearing if paid < revenue else _pay_account(acc, "cash"), abs(revenue - paid))
    tips = s.get("tips") or {}
    for kind, cents in (tips.get("by_payment") or {}).items():
        add(i18n.t("ledger.acct.text.tip", kind=i18n.t(f"ledger.pay.{kind}") if kind in lb.PAYMENTS or kind == "none" else kind),
            _pay_account(acc, kind), acc["tips"], cents)
    add(i18n.t("ledger.acct.text.tip_out"), acc["tips"], acc["cash"], tips.get("paid_out") or 0)
    diff = closing.get("difference_cents")
    if diff:
        add(i18n.t("ledger.acct.text.difference"), acc["cash"], acc["difference"], diff)
    return out


def render(rows: list[dict], fmt: str) -> bytes:
    buf = io.StringIO()
    money = lambda c: f"{c / 100:.2f}"                       # noqa: E731
    if fmt == "banana":
        w = csv.writer(buf, delimiter="\t", lineterminator="\r\n")
        w.writerow(["Date", "Doc", "Description", "AccountDebit", "AccountCredit", "Amount", "VatCode"])
        for r in rows:
            w.writerow([r["date"], r["doc"], r["text"], r["debit"], r["credit"], money(r["cents"]), r["vat"]])
        return buf.getvalue().encode("utf-8")
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow([i18n.t("ledger.acct.col.date"), i18n.t("ledger.acct.col.doc"), i18n.t("ledger.acct.col.text"), i18n.t("ledger.acct.col.debit"),
                i18n.t("ledger.acct.col.credit"), i18n.t("ledger.acct.col.amount"), i18n.t("ledger.acct.col.vat")])
    for r in rows:
        y, m, d = r["date"].split("-")
        w.writerow([f"{d}.{m}.{y}", r["doc"], r["text"], r["debit"], r["credit"], money(r["cents"]), r["vat"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")      # mit BOM: Excel erkennt UTF-8


def journal(store: Store, first: int, last: int) -> list[dict]:
    acc = accounts(store)
    out: list[dict] = []
    for c in store.query("SELECT * FROM closings WHERE id BETWEEN ? AND ? ORDER BY id", (first, last)):
        out += journal_of(c, acc)
    return out


# -- Routen -----------------------------------------------------------------------------------------------------
@admin_router.get("/accounting/journal")
async def journal_get(first: int = Query(ge=1), last: int = Query(ge=1), fmt: str = Query("banana", pattern="^(banana|csv)$")):
    """Buchungsjournal der Abschlüsse first…last als Datei."""
    if last < first or last - first > 400:
        raise HTTPException(422, i18n.t("err.acct.range"))
    rows = await db(journal, rt.store, first, last)
    if not rows:
        raise HTTPException(404, i18n.t("err.acct.none"))
    ext = "txt" if fmt == "banana" else "csv"
    name = f"festpos-buchungen-{first:04d}-{last:04d}.{ext}" if first != last else f"festpos-buchungen-{first:04d}.{ext}"
    return Response(render(rows, fmt), media_type="text/plain; charset=utf-8" if fmt == "banana" else "text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@admin_router.get("/accounting")
async def accounting_get():
    return {"accounts": await db(accounts, rt.store), "defaults": DEFAULTS, "vat_codes": VAT_CODES}


class AccountsIn(BaseModel):
    accounts: dict[str, str] = Field(default_factory=dict)


@admin_router.put("/accounting")
async def accounting_put(a: AccountsIn, request: Request):
    import re
    bad = [k for k, v in a.accounts.items() if k not in DEFAULTS or (v and not re.match(ACCOUNT_RE, v.strip()))]
    if bad:
        raise HTTPException(422, i18n.t("err.acct.account", keys=", ".join(bad)))
    own = {k: v.strip() for k, v in a.accounts.items() if v and v.strip() and v.strip() != DEFAULTS[k]}
    who = (current_user(request) or {}).get("name") or "?"
    await db(rt.store.batch, [("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                               (KEY, json.dumps(own))), lb.audit_stmt(who, "acct_accounts", **own)])
    return {"accounts": await db(accounts, rt.store)}
