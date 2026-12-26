"""T61: Abrechnung von Karte und TWINT als CSV einlesen – Zahlen- und Datumsformate, Spalten, Vergleich mit der Kasse."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException

from app import abrechnung as ab
from tests.test_api import AUTH
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture


def test_amounts_and_times():
    assert ab.parse_amount("1'234.50") == 123450 and ab.parse_amount("1.234,50") == 123450
    assert ab.parse_amount("CHF 12.50") == 1250 and ab.parse_amount("12,5") == 1250 and ab.parse_amount("-5,00") == -500
    assert ab.parse_amount("(5.00)") == -500 and ab.parse_amount("5.00-") == -500 and ab.parse_amount("1,234") == 123400
    assert ab.parse_amount("") is None and ab.parse_amount("abc") is None
    assert ab.parse_time("03.12.2026 19:45") == datetime(2026, 12, 3, 19, 45)
    assert ab.parse_time("2026-12-03T19:45:10.123+01:00") == datetime(2026, 12, 3, 19, 45, 10)
    assert ab.parse_time("03/12/2026") == datetime(2026, 12, 3) and ab.parse_time("gestern") is None


SUMUP = """Bericht;Transaktionen
Transaktions-ID;Datum;Zahlungsart;Status;Betrag inkl. MwSt.;Trinkgeld;Gebühr;Auszahlung;Währung
T1;{t1};Mastercard;Erfolgreich;21,00;1,00;0,32;20,68;CHF
T2;{t1};Visa;Fehlgeschlagen;8,00;0,00;0,00;0,00;CHF
T3;{t1};TWINT;Erfolgreich;6,50;0,00;0,10;6,40;CHF
T4;{t1};Visa;Rückerstattung;2,00;0,00;0,00;-2,00;CHF
T5;{t1};Visa;Erfolgreich;3,00;0,00;0,00;3,00;EUR
T6;{old};Visa;Erfolgreich;99,00;0,00;0,00;99,00;CHF
"""


def test_parse_columns_and_kinds():
    p = ab.parse(SUMUP.format(t1="03.12.2026 20:00", old="01.12.2026 20:00").encode("cp1252"), "card")
    assert p["columns"]["amount"] == "Betrag inkl. MwSt." and p["columns"]["type"] == "Zahlungsart"
    assert p["columns"]["tip"] == "Trinkgeld" and p["skipped"] == {"status": 1, "currency": 1}
    assert [(x["kind"], x["cents"], x["refund"]) for x in p["pays"]] == [
        ("card", 2100, False), ("twint", 650, False), ("card", -200, True), ("card", 9900, False)]
    plain = "date,amount,status\n2026-12-03 20:00,12.00,paid\n2026-12-03 20:05,4.50,failed\n"
    q = ab.parse(plain.encode(), "twint")
    assert [(x["kind"], x["cents"]) for x in q["pays"]] == [("twint", 1200)] and q["skipped"] == {"status": 1}
    st = ("date,amount,status\n2026-12-03 20:00,12.00,nicht bezahlt\n2026-12-03 20:01,3.00,incomplete\n"
          "2026-12-03 20:02,-2.00,refund failed\n2026-12-03 20:03,-1.00,refund\n2026-12-03 20:04,5.00,bezahlt\n")
    q = ab.parse(st.encode(), "card")
    assert [(x["cents"], x["refund"]) for x in q["pays"]] == [(-100, True), (500, False)] and q["skipped"] == {"status": 3}
    q = ab.parse(b"date,amount,status\n2026-12-03 20:00,4.00,unsuccessful\n2026-12-03 20:01,4.00,successful\n", "card")
    assert [x["cents"] for x in q["pays"]] == [400] and q["skipped"] == {"status": 1}
    # Betrag inkl. Trinkgeld: wird ohne Trinkgeld geführt (wie Betrag + Trinkgeld getrennt)
    q = ab.parse("Datum;Trinkgeld;Betrag inkl Trinkgeld\n03.12.2026 20:00;2.00;12.00\n".encode(), "card")
    assert [(x["cents"], x["tip"]) for x in q["pays"]] == [(1000, 200)], q
    q = ab.parse("Datum;Betrag inkl. Trinkgeld\n03.12.2026 20:00;12.00\n".encode(), "card")
    assert q["columns"]["tip"] is None and [(x["cents"], x["tip"]) for x in q["pays"]] == [(1200, 0)]
    q = ab.parse("Date;Tip;Total amount excluding tip\n03.12.2026 20:00;2.00;10.00\n".encode(), "card")
    assert [(x["cents"], x["tip"]) for x in q["pays"]] == [(1000, 200)], q              # ohne Trinkgeld: nichts abziehen
    q = ab.parse("Datum;Trinkgeld;Betrag inkl Trinkgeld\n03.12.2026 20:00;-2.00;-12.00\n".encode(), "card")
    assert [(x["cents"], x["tip"]) for x in q["pays"]] == [(-1000, -200)], q            # negativ ohne Stichwort
    q = ab.parse("Date;Tip;Total amount including tip (excluding fees)\n03.12.2026 20:00;2.00;12.00\n".encode(), "card")
    assert [(x["cents"], x["tip"]) for x in q["pays"]] == [(1000, 200)], q              # «excluding» gilt den Gebühren
    for h, inc in (("Montant pourboire compris", True), ("Montant pourboire non compris", False),
                   ("Importo mancia inclusa", True), ("Betrag inkl. MwSt. ohne Trinkgeld", False)):
        assert ab.tip_included(h) is inc, h
    for bad in (b"PK\x03\x04xlsx", b"Name;Ort\nA;B\n"):
        with pytest.raises(HTTPException):
            ab.parse(bad, "card")


def test_compare_with_register(client, shop):  # noqa: F811
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], payment="card")       # 13.00
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}], payment="twint")     # 8.00
    now = (datetime.now() + timedelta(minutes=1)).strftime("%d.%m.%Y %H:%M")
    old = (datetime.now() - timedelta(days=2)).strftime("%d.%m.%Y %H:%M")
    csv = SUMUP.format(t1=now, old=old).replace("21,00;1,00", "15,00;1,00").encode()
    r = client.post("/api/admin/settlement", auth=AUTH, files={"file": ("sumup.csv", csv)}, data={"kind": "card"})
    assert r.status_code == 200, r.text
    card, twint = r.json()["kinds"]["card"], r.json()["kinds"]["twint"]
    assert card["count"] == 3 and card["period"] == {"count": 2, "cents": 1300, "tip": 100, "before": 1}
    assert card["kasse"] == 1300 and card["diff"] == 100 and len(card["days"]) == 2    # Trinkgeld nur in der Datei
    assert twint["period"]["cents"] == 650 and twint["kasse"] == 800 and twint["diff"] == -150
    # an der Kasse erfasstes Trinkgeld: gleiche Grundlage wie die Trinkgeldspalte, keine Differenz
    client.put("/api/admin/settings", auth=AUTH, json={"tips_enabled": True})
    _, cu = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="card")      # 4.00
    assert client.post("/api/orders/tip", json={"client_uuid": cu, "tip_cents": 100}).status_code == 200
    csv2 = f"Datum;Betrag;Trinkgeld;Status\n{now};13,00;0,00;Erfolgreich\n{now};4,00;1,00;Erfolgreich\n".encode()
    card = client.post("/api/admin/settlement", auth=AUTH, files={"file": ("x.csv", csv2)},
                       data={"kind": "card"}).json()["kinds"]["card"]
    assert card["kasse"] == 1800 and card["period"]["tip"] == 100 and card["diff"] == 0
    acts = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "settlement_import"]
    assert len(acts) == 2
    assert client.post("/api/admin/settlement", auth=AUTH, files={"file": ("x.csv", b"")}).status_code == 422
    assert client.post("/api/admin/settlement", auth=AUTH, files={"file": ("x.csv", b"Datum;Betrag\n")}).status_code == 422


def test_match_per_payment():
    """T61: gleicher Betrag (auch mit Trinkgeld der Datei), nächste Zeit zuerst, höchstens 20 Minuten auseinander."""
    kasse = [{"at": "2026-07-01T20:00:00", "cents": 1300, "ref": "#1"},
             {"at": "2026-07-01T20:05:00", "cents": 1300, "ref": "#2"},
             {"at": "2026-07-01T21:00:00", "cents": 800, "ref": "#3"},
             {"at": "2026-07-01T22:00:00", "cents": 500, "ref": "Tisch 4"}]
    pays = [{"at": "2026-07-01T20:06:00", "cents": 1300, "tip": 0, "refund": False},     # -> #2 (näher)
            {"at": "2026-07-01T20:01:00", "cents": 1200, "tip": 100, "refund": False},   # mit Trinkgeld -> #1
            {"at": "2026-07-01T21:30:00", "cents": 800, "tip": 0, "refund": False},      # 30 min: zu weit
            {"at": "2026-07-01T23:00:00", "cents": -500, "tip": 0, "refund": True}]
    m = ab.match(pays, kasse)
    assert m["matched"] == 2 and m["only_file_n"] == 2 and m["only_kasse_n"] == 2
    assert [p["cents"] for p in m["only_file"]] == [800, -500]
    assert [k["ref"] for k in m["only_kasse"]] == ["#3", "Tisch 4"]


def test_match_takes_nearest_time():
    """Nur eine Zahlung, zwei gleiche Buchungen: die zeitlich nähere wird zugeordnet, nicht die erste der Liste."""
    kasse = [{"at": "2026-07-01T20:00:00", "cents": 1300, "ref": "#1"},
             {"at": "2026-07-01T20:05:00", "cents": 1300, "ref": "#2"}]
    m = ab.match([{"at": "2026-07-01T20:06:00", "cents": 1300, "tip": 0, "refund": False}], kasse)
    assert m["matched"] == 1 and [k["ref"] for k in m["only_kasse"]] == ["#1"]


def test_refund_separate_from_payment(client, shop):  # noqa: F811
    """Storno nach Kartenzahlung: Zahlung und Rückzahlung bleiben zwei Einträge (wie in der Datei des Terminals)."""
    import uuid

    from app import core, ledger
    oid, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], payment="card")       # 13.00
    ledger.cancel(core.rt.store, order_id=oid, lines={1: 1}, reason="wrong", by_user="Test",
                  client_uuid=str(uuid.uuid4()), bons=False)
    k = [x for x in ab.kasse_payments(core.rt.store, "card") if x["ref"] == f"#{oid}"]
    assert [x["cents"] for x in k] == [1300, -650]


def test_compare_lists_payments(client, shop):  # noqa: F811
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], payment="card")       # 13.00
    _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="card")        # 4.00
    now = (datetime.now() + timedelta(minutes=1)).strftime("%d.%m.%Y %H:%M")    # nach dem Beginn des Zeitraums
    csv = f"Datum;Betrag;Status\n{now};13,00;Erfolgreich\n{now};9,90;Erfolgreich\n".encode()
    r = client.post("/api/admin/settlement", auth=AUTH, files={"file": ("x.csv", csv)}, data={"kind": "card"})
    m = r.json()["kinds"]["card"]["match"]
    assert m["matched"] == 1 and m["min"] == ab.MATCH_MIN
    assert [p["cents"] for p in m["only_file"]] == [990]
    assert [(k["cents"], k["ref"][0]) for k in m["only_kasse"]] == [(400, "#")]


def test_refund_of_split_order_listed_per_kind(client, shop):  # noqa: F811
    """Storno einer Bestellung mit Teilzahlungen (Karte und bar): die Rückzahlung steht pro Zahlart in der Liste wie in
    der Auswertung – zuerst gegen Bargeld (R18), die Teile ergeben zusammen den Storno."""
    import uuid

    from app import core, ledger
    oid, cu = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], payment="cash")      # 13.00
    ledger.set_order_payments(core.rt.store, cu, [ledger.OrderPayIn(key="k-split-card", amount_cents=650, payment="card"),
                                                  ledger.OrderPayIn(key="k-split-cash", amount_cents=650, payment="cash")],
                              "XCover 1")
    ledger.cancel(core.rt.store, order_id=oid, lines={1: 1}, reason="wrong", by_user="Test",
                  client_uuid=str(uuid.uuid4()), bons=False)                                    # 6.50 zurück
    card = [x["cents"] for x in ab.kasse_payments(core.rt.store, "card") if x["ref"] == f"#{oid}"]
    cash = [x["cents"] for x in ab.kasse_payments(core.rt.store, "cash") if x["ref"] == f"#{oid}"]
    assert card == [650] and cash == [650, -650]
    by = ledger.open_summary(core.rt.store)["by_payment"]
    assert dict(by)["card"] == sum(card) and dict(by).get("cash", 0) == sum(cash)


def test_match_many_and_equal_times():
    """Viele gleiche Beträge: jede Zeit nur einmal gelesen (schnell); bei gleicher Zeit die erste Buchung zuerst."""
    import time
    kasse = [{"at": "2026-07-01T20:00:00", "cents": 1300, "ref": "#1"},
             {"at": "2026-07-01T20:00:00", "cents": 1300, "ref": "#2"}]
    m = ab.match([{"at": "2026-07-01T20:03:00", "cents": 1300, "tip": 0, "refund": False}], kasse)
    assert [k["ref"] for k in m["only_kasse"]] == ["#2"]
    base = datetime(2026, 7, 1, 18)
    at = [(base + timedelta(seconds=7 * i)).strftime("%Y-%m-%dT%H:%M:%S") for i in range(10_000)]
    kasse = [{"at": a, "cents": 500, "ref": f"#{i}"} for i, a in enumerate(at)]
    pays = [{"at": a, "cents": 500, "tip": 0, "refund": False} for a in at]
    t0 = time.monotonic()
    m = ab.match(pays, kasse)
    assert m["matched"] == 10_000 and m["only_kasse_n"] == 0 and time.monotonic() - t0 < 5


def test_refund_shares_follow_booking_order_not_local_time(monkeypatch):
    """Zwei Stornos einer Bestellung mit Teilzahlungen in der Nacht der Zeitumstellung (02:00–02:59 zweimal): die
    Anteile pro Zahlart hängen an der Reihenfolge der Buchung (id), nicht an der Ortszeit ohne Zone."""
    from app import ledger

    def rows(t1: str, t2: str) -> dict:
        return {"orders": [{"id": 1, "payment": "cash", "tab_id": None, "total_cents": 1000}],
                "order_pay": [{"order_id": 1, "payment": "card", "amount_cents": 100, "created_at": "2026-10-25T01:00:00"},
                              {"order_id": 1, "payment": "cash", "amount_cents": 900, "created_at": "2026-10-25T01:00:01"}],
                "tab_pay": [],
                "cancels": [{"id": 1, "order_id": 1, "amount_cents": 5, "created_at": t1},
                            {"id": 2, "order_id": 1, "amount_cents": 5, "created_at": t2}]}

    def refunds(t1: str, t2: str) -> dict[str, list[int]]:
        monkeypatch.setattr(ledger, "_open_rows", lambda store: rows(t1, t2))
        out = {}
        for kind in ("card", "cash"):
            by_at = {x["at"]: x["cents"] for x in ab.kasse_payments(None, kind) if x["cents"] < 0}
            out[kind] = [by_at.get(t1, 0), by_at.get(t2, 0)]                # pro Storno 1, 2
        return out

    plain = refunds("2026-10-25T02:10:00", "2026-10-25T02:50:00")
    assert sum(plain["card"]) + sum(plain["cash"]) == -10
    assert refunds("2026-10-25T02:50:00", "2026-10-25T02:10:00") == plain   # 2. Storno nach der Umstellung
