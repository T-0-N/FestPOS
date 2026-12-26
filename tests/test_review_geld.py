"""Review-Befunde Geld (NIEDRIG): Gutschein auf Rechnung (R19), Rechnung bei geändertem Stand (R20), Zeichensatz im
QR-Code (R21), camt in Teilen und doppelt (R27), Spalten der Abrechnung (R23/R24), Freibillett für die andere
Vorstellung (R26), Abschluss mit Bestellung samt Storno während des Lesens (R46), «storniert» ohne Storno (R47)."""
from __future__ import annotations

import csv
import uuid

from app import rechnung
from tests.test_api import AUTH
from tests.test_ledger import _order, _storno, shop  # noqa: F401 – Fixture
from tests.test_rechnung import CFG, TO, _camt
from tests.test_selfuse import phone  # noqa: F401 – Fixture
from tests.test_vouchers import _make, _redeem


def _st():
    from app import core
    return core.rt.store


def _invoice(client, oid):
    return client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO})


def test_voucher_refused_on_invoiced_order(client, shop, phone):  # noqa: F811
    """R19: Bestellung schon auf Rechnung -> kein Gutschein (sonst doppelt verrechnet); Rechnung storniert -> wieder."""
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True})
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    oid, u = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    inv = _invoice(client, oid)
    assert inv.status_code == 200, inv.text
    code = _make(client, kind="value", value_cents=500, valid_until="2099-12-31")[0]
    r = _redeem(client, code, u)
    assert r.status_code == 409, r.text
    assert _st().scalar("SELECT COUNT(*) FROM order_payments") == 0
    assert client.put(f"/api/admin/invoices/{inv.json()['id']}/cancel", auth=AUTH, json={}).status_code == 200
    assert _redeem(client, code, u).status_code == 200


def test_invoice_fails_when_order_changes_meanwhile(client, shop, monkeypatch):  # noqa: F811
    """R20: zwischen Lesen und Schreiben eine Teilzahlung bzw. ein Storno -> keine Rechnung mit altem Betrag."""
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    real = rechnung._next

    for change in ("pay", "storno"):
        oid, _u = _order(client, [{"product_id": shop["Bratwurst"], "qty": 2}])

        def late(store, cfg, oid=oid, change=change):
            if change == "pay":
                store.execute("INSERT INTO order_payments(key, order_id, amount_cents, payment, tip_cents, created_at) "
                              "VALUES (?,?,?,?,0,'2026-12-20T10:00:00')", ("bar-" + uuid.uuid4().hex[:8], oid, 500, "cash"))
            else:
                store.execute("INSERT INTO cancellations(client_uuid, order_id, reason, amount_cents, created_at) "
                              "VALUES (?,?,?,?,'2026-12-20T10:00:00')", (str(uuid.uuid4()), oid, "wrong", 800))
            return real(store, cfg)
        monkeypatch.setattr(rechnung, "_next", late)
        r = _invoice(client, oid)
        assert r.status_code == 409 and "geändert" in r.json()["detail"], (change, r.text)
        assert _st().scalar("SELECT COUNT(*) FROM invoices WHERE order_id=?", (oid,)) == 0
        monkeypatch.setattr(rechnung, "_next", real)
        if change == "storno":                                  # danach mit dem neuen Stand: geht
            assert _invoice(client, oid).status_code == 200


def test_invoice_rejects_characters_outside_the_qr_charset(client, shop):  # noqa: F811
    """R21: Emojis oder andere Schriften kommen nicht in den QR-Code; Umlaute, «ß», «Ș» und «€» schon."""
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    oid, _u = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    for bad in ({"to": {**TO, "name": "Erika 🎉"}}, {"to": {**TO, "town": "Αθήνα"}}, {"to": TO, "message": "Danke ✓"}):
        r = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, **bad})
        assert r.status_code == 422 and "QR-Code" in r.json()["detail"], r.text
    assert client.put("/api/admin/invoices/config", auth=AUTH, json={**CFG, "name": "Verein ☕"}).status_code == 422
    ok = {"to": {**TO, "name": "Zoë Straße-Ștefan"}, "message": "Danke für 10 € Spende"}
    r = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, **ok})
    assert r.status_code == 200, r.text


def test_camt_sums_parts_and_ignores_duplicates(client, shop):  # noqa: F811
    """R27: zwei Teilzahlungen auf dieselbe Referenz -> bezahlt; dieselbe Buchung zweimal -> nur einmal gelistet."""
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    a = _invoice(client, _order(client, [{"product_id": shop["Bratwurst"], "qty": 2}])[0]).json()
    b = _invoice(client, _order(client, [{"product_id": shop["Mineral"], "qty": 1}])[0]).json()
    part = a["amount_cents"] // 2 - 100
    xml = _camt([(a["reference"], part), (a["reference"], a["amount_cents"] - part),
                 (b["reference"], b["amount_cents"]), (b["reference"], b["amount_cents"])])
    r = client.post("/api/admin/invoices/camt", auth=AUTH, content=xml).json()
    assert sorted(x["invoice"] for x in r["paid"]) == sorted([a["id"], b["id"]]) and not r["amount"], r
    paid = {x["id"]: x for x in client.get("/api/admin/invoices", auth=AUTH, params={"status": "paid"}).json()["invoices"]}
    assert paid[a["id"]]["paid_cents"] == a["amount_cents"] and paid[b["id"]]["paid_cents"] == b["amount_cents"]


def test_settlement_columns_and_global_dialect():
    """R24: «Amount paid» ist ein Betrag, «Transaction ID» und «Fee» nicht; R23: csv.excel bleibt unverändert."""
    from app import abrechnung
    assert abrechnung._amount_col(["Date", "Transaction ID", "Amount paid"]) == 2
    assert abrechnung._amount_col(["Datum", "Betrag", "Transaktionsgebühr"]) == 1
    assert abrechnung._amount_col(["ID", "Fee", "Amount"]) == 2
    assert abrechnung._amount_col(["Datum", "BetragMwSt", "Betrag"]) == 2      # MWST auch mitten im Namen
    before = csv.excel.delimiter
    rows = abrechnung._rows(b"a;b\n1;2\n")                      # Sniffer mit einer Spalte je Zeile scheitert nicht
    rows = abrechnung._rows(b"x\ny\n")
    assert rows and csv.excel.delimiter == before == ","


def test_free_pass_for_the_other_show_of_the_day(client, shop, monkeypatch):  # noqa: F811
    """R26: zwei Vorstellungen am selben Tag: das Freibillett für die eine gilt nicht für die andere."""
    from app import freibillette
    from tests.test_freibillette import _check, _code, _create
    from tests.test_tickets import _setup, festtag
    _setup(client)
    for at in ("14:00", "20:00"):
        assert client.post("/api/admin/tickets/shows", auth=AUTH, json={"day": festtag(), "time": at}).status_code == 200
    today = {r["time"]: r for r in _st().query("SELECT * FROM ticket_shows WHERE day=?", (festtag(),))}
    early, late = today["14:00"], today["20:00"]
    _create(client, count=1, entries=2, show_id=late["id"])                # Nummer 1
    shows = {s["id"]: s for s in _st().query("SELECT * FROM ticket_shows")}
    monkeypatch.setattr(freibillette, "current_show", lambda store: shows[early["id"]])
    assert _check(client, _code(1))["state"] == "wrong_show"
    assert _st().scalar("SELECT used_at FROM ticket_free WHERE nr=1") is None
    monkeypatch.setattr(freibillette, "current_show", lambda store: shows[late["id"]])
    assert _check(client, _code(1))["state"] == "valid"


def test_closing_keeps_storno_with_its_late_order(client, shop, monkeypatch):  # noqa: F811
    """R46 (verworfen): Bestellung samt Storno kommt, während der Abschluss liest. Der Fingerabdruck (T45) enthält die
    offenen Bestellungen: der Abschluss rechnet neu, Bestellung und Storno landen nie getrennt."""
    from app import selfuse
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    real = selfuse.with_vat
    done = []

    def late(store):
        if not done:                                            # nach «top», vor den übrigen Abfragen
            done.append(1)
            store.execute("INSERT INTO orders(client_uuid, table_label, total_cents, created_at, payment) "
                          "VALUES (?,?,?,?,?)", (str(uuid.uuid4()), "9", 800, "2026-12-20T10:00:00", "cash"))
            oid = store.scalar("SELECT MAX(id) FROM orders")
            store.execute("INSERT INTO cancellations(client_uuid, order_id, reason, amount_cents, created_at) "
                          "VALUES (?,?,?,?,'2026-12-20T10:00:01')", (str(uuid.uuid4()), oid, "wrong", 800))
        return real(store)
    monkeypatch.setattr(selfuse, "with_vat", late)
    r = client.post("/api/admin/closings", auth=AUTH, json={})
    assert r.status_code == 200, r.text
    st = _st()
    late_oid = st.scalar("SELECT MAX(id) FROM orders")
    cid = st.scalar("SELECT closing_id FROM orders WHERE id=?", (late_oid,))
    assert cid is not None                                      # nach dem Neurechnen dabei, nicht liegen gelassen
    assert st.scalar("SELECT closing_id FROM cancellations WHERE order_id=?", (late_oid,)) == cid


def test_zero_total_without_storno_is_not_shown_as_cancelled(client, shop, phone):  # noqa: F811
    """R47: Total 0 ohne Storno (z.B. Depot verrechnet) -> «open»; mit Storno -> «storno»."""
    from app import ledger
    oid, u = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    _st().execute("UPDATE orders SET total_cents=0 WHERE id=?", (oid,))
    assert ledger.order_states(_st(), [u])[u] == "open"
    oid2, u2 = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    assert _storno(client, oid2).status_code == 200
    assert ledger.order_states(_st(), [u2])[u2] == "storno"


def test_camt_same_booking_with_and_without_bank_reference():
    """R27: dieselbe Buchung einmal mit, einmal ohne Referenz der Bank zählt einmal; zwei Buchungen mit gleichem Betrag
    und verschiedenen Referenzen der Bank zählen zweimal."""
    e = {"ref": "RF18539007547034", "cents": 5000, "date": "2026-12-03", "currency": "CHF"}
    once = rechnung._combine([{**e, "bank_ref": "B1"}, {**e, "bank_ref": None}])
    assert [x["cents"] for x in once] == [5000]
    once = rechnung._combine([{**e, "bank_ref": None}, {**e, "bank_ref": "B1"}])
    assert [x["cents"] for x in once] == [5000]
    twice = rechnung._combine([{**e, "bank_ref": "B1"}, {**e, "bank_ref": "B2"}, {**e, "bank_ref": "B1"}])
    assert [x["cents"] for x in twice] == [10000]


def test_zero_price_order_fully_cancelled_is_storno(client, shop, phone):  # noqa: F811
    """R47: Storno einer Bestellung mit Total 0 (Storno-Betrag 0) gilt als «storno»."""
    from app import ledger
    oid, u = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    st = _st()
    st.execute("UPDATE orders SET total_cents=0 WHERE id=?", (oid,))
    st.execute("INSERT INTO cancellations(client_uuid, order_id, reason, amount_cents, created_at) "
               "VALUES (?,?,?,0,'2026-12-20T10:00:00')", (str(uuid.uuid4()), oid, "wrong"))
    assert ledger.order_states(st, [u])[u] == "storno"


def test_camt_combine_independent_of_order():
    """Nachtrag CodeRabbit: Ein Eintrag ohne Bank-Referenz neben zwei verschiedenen mit zählt nicht – in jeder
    Reihenfolge zwei Buchungen."""
    import itertools
    from app import rechnung
    e = {"ref": "RF18000000000000000000000001", "cents": 5000, "date": "2026-12-01", "currency": "CHF"}
    for order in itertools.permutations([None, "B1", "B2"]):
        got = rechnung._combine([{**e, "bank_ref": b} for b in order])
        assert [(g["cents"], g["parts"]) for g in got] == [(10000, 2)], order
