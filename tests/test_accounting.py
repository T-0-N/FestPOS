"""Buchhaltungs-Export: Journal pro Abschluss geht auf (Durchlaufkonto null), MWST-Satz, Zahlart, Trinkgeld, Differenz."""
from __future__ import annotations

import csv
import io
from collections import defaultdict

from tests.test_api import AUTH
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture


def _balances(rows: list[dict]) -> dict:
    bal: dict = defaultdict(int)
    for r in rows:
        bal[r["debit"]] += r["cents"]
        bal[r["credit"]] -= r["cents"]
    return bal


def _parse(text: str, delim: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(text.lstrip("﻿")), delimiter=delim))


def test_journal_balances_and_formats(client, shop):  # noqa: F811
    from app import accounting, core
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": "CHE-123.456.789 MWST"})
    client.put("/api/admin/settings", auth=AUTH, json={"payment_mode": "optional"})
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], payment="cash")       # 13.00
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}], payment="card")      # 8.00
    _order(client, [{"product_id": shop["Mineral"], "qty": 1}])                        # 4.00, ohne Zahlart = Kasse
    c = client.post("/api/admin/closings", auth=AUTH, json={"float_cents": 10000, "counted_cents": 11650,
                                                            "card_cents": 800}).json()
    assert c["difference_cents"] == 11650 - (10000 + 2500 - 800) == -50              # 0.50 Fehlbetrag
    st = core.rt.store
    rows = accounting.journal(st, 1, 1)
    acc = accounting.accounts(st)
    bal = _balances(rows)
    assert bal[acc["clearing"]] == 0                                                 # Durchlaufkonto geht auf
    assert -bal[acc["revenue"]] == 2500                                              # Ertrag (Haben)
    assert bal[acc["card"]] == 800 and bal[acc["cash"]] == 1700 - 50                 # bar + ohne Zahlart − Fehlbetrag
    assert bal[acc["difference"]] == 50                                             # Aufwand (Soll)
    assert all(r["doc"] == "FP-1" for r in rows) and {r["vat"] for r in rows if r["credit"] == acc["revenue"]} == {"V81"}

    banana = client.get("/api/admin/accounting/journal?first=1&last=1&fmt=banana", auth=AUTH)
    assert banana.status_code == 200 and banana.headers["content-disposition"].endswith('festpos-buchungen-0001.txt"')
    b = _parse(banana.text, "\t")
    assert list(b[0]) == ["Date", "Doc", "Description", "AccountDebit", "AccountCredit", "Amount", "VatCode"]
    assert b[0]["Date"].count("-") == 2 and all("." in r["Amount"] for r in b)
    plain = client.get("/api/admin/accounting/journal?first=1&last=1&fmt=csv", auth=AUTH)
    p = _parse(plain.content.decode("utf-8"), ";")
    assert list(p[0]) == ["Datum", "Beleg", "Text", "Soll", "Haben", "Betrag", "MWST-Code"] and p[0]["Datum"][2] == "."
    assert client.get("/api/admin/accounting/journal?first=5&last=9", auth=AUTH).status_code == 404
    assert client.get("/api/admin/accounting/journal?first=3&last=1", auth=AUTH).status_code == 422


def test_accounts_setting_and_tips(client, shop):  # noqa: F811
    from app import accounting, core
    assert client.put("/api/admin/accounting", auth=AUTH, json={"accounts": {"cash": "10 00"}}).status_code == 422
    r = client.put("/api/admin/accounting", auth=AUTH, json={"accounts": {"cash": "1001", "tips": "2061", "x": "1"}})
    assert r.status_code == 422                                                      # unbekanntes Konto
    r = client.put("/api/admin/accounting", auth=AUTH, json={"accounts": {"cash": "1001", "tips": "2061"}})
    assert r.status_code == 200 and r.json()["accounts"]["cash"] == "1001"
    # Trinkgeld bar ausbezahlt: Soll Trinkgeld, Haben Kasse
    _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")
    client.post("/api/admin/closings", auth=AUTH, json={"tip_out_cents": 300})
    rows = accounting.journal(core.rt.store, 1, 1)
    assert any(r["debit"] == "2061" and r["credit"] == "1001" and r["cents"] == 300 for r in rows)
    assert _balances(rows)["1098"] == 0
