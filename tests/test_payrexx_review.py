"""Review 2026-12, Gruppe Payrexx: eine Transaktion bestätigt nur eine Zahlung (R1), eine Kartenzahlung höchstens, was
an der Bestellung noch offen ist (R45), Abgleich mit dem Payrexx-Export über Transaktion und Referenz (R2)."""
from __future__ import annotations

from app import abrechnung as ab
from tests.test_api import AUTH
from tests.test_gast import gast  # noqa: F401 – Fixture
from tests.test_gast_refunds import _paid_order
from tests.test_payrexx import _enable, _order, _result, _start_pay, pay  # noqa: F401 – Fixture


def _total(cu: str) -> int:
    from app import core
    return core.rt.store.scalar("SELECT total_cents FROM orders WHERE client_uuid=?", (cu,))


def _ref(p: dict) -> str:
    from app import payrexx
    row = payrexx._row(p["id"])
    return f"FestPOS-{row['order_id']:04d}-{row['id']}"


def _tap(p: dict, tx: str, ref: str | None = None, amount: int | None = None) -> dict:
    from app import payrexx
    row = payrexx._row(p["id"])
    cents = row["amount_cents"] if amount is None else amount
    return payrexx.tap_result(p["id"], row["link"], True, _result(f"{cents / 100:.2f}", _ref(row) if ref is None
                                                                  else ref, tx=tx), None)


def _audits(action: str) -> int:
    from app import core
    return core.rt.store.scalar("SELECT COUNT(*) FROM audit_log WHERE action=?", (action,))


def test_same_transaction_confirms_only_one_payment(client, pay):  # noqa: F811
    """R1: das Ergebnis einer echten Zahlung, an eine andere Zahlung gemeldet (wiederholt oder kopiert), bestätigt sie
    nicht – auch nicht als zweite Belastung einer schon bezahlten Zahlung."""
    from app import core, payrexx
    _enable(client)
    a_cu, b_cu, c_cu = _order(client), _order(client), _order(client)
    a = _start_pay(client, a_cu, _total(a_cu), key="r1-a-000001")
    b = _start_pay(client, b_cu, _total(b_cu), key="r1-b-000001")
    assert _tap(a, "TX-A")["status"] == "confirmed"
    v = _tap(b, "TX-A")
    assert v["status"] == "failed" and v["error"] == "tx_reused" and v["transaction"] is None
    assert core.rt.store.scalar("SELECT payment FROM orders WHERE client_uuid=?", (b_cu,)) != "payrexx"
    assert _audits("payrexx_tx_reused") == 1
    _tap(b, "TX-A")                                                     # nochmals: kein zweiter Eintrag
    assert _audits("payrexx_tx_reused") == 1
    # b zahlt wirklich (eigene Transaktion), danach nochmals die Meldung von a: keine «zweite Belastung» von b
    assert _tap(b, "TX-B")["status"] == "confirmed"
    _tap(b, "TX-A")
    assert core.rt.store.scalar("SELECT extra_tx FROM payrexx_payments WHERE id=?", (b["id"],)) is None
    # von Hand bestätigt, dann kommt die Transaktion einer anderen Zahlung: nicht übernehmen
    c = _start_pay(client, c_cu, _total(c_cu), key="r1-c-000001")
    payrexx.manual(c["id"], "admin")
    _tap(c, "TX-A")
    assert core.rt.store.query_one("SELECT transaction_id, extra_tx FROM payrexx_payments WHERE id=?", (c["id"],)) == {
        "transaction_id": None, "extra_tx": None}
    # eine echte zweite Belastung derselben Zahlung (andere Nummer) bleibt gemeldet (T43)
    _tap(a, "TX-A2")
    assert core.rt.store.scalar("SELECT extra_tx FROM payrexx_payments WHERE id=?", (a["id"],)) == "TX-A2"
    _tap(b, "TX-A2")                                                    # gehört jetzt zu a
    assert core.rt.store.scalar("SELECT extra_tx FROM payrexx_payments WHERE id=?", (b["id"],)) is None


def test_wrong_reference_is_not_confirmed(client, pay):  # noqa: F811
    """Andere Referenz: nie bezahlt. Fehlende Referenz bleibt zulässig (Entscheid, bis der Testplan zeigt, dass die
    Payrexx-App sie immer zurückgibt)."""
    _enable(client)
    a_cu, b_cu = _order(client), _order(client)
    a = _start_pay(client, a_cu, _total(a_cu), key="r1-ref-a-001")
    b = _start_pay(client, b_cu, _total(b_cu), key="r1-ref-b-001")
    assert _tap(a, "TX-R1", ref=_ref(b))["status"] == "failed"
    assert _audits("payrexx_mismatch") == 1
    assert _tap(b, "TX-R2", ref="")["status"] == "confirmed"


def test_two_persons_cannot_both_pay_the_whole_order(client, pay):  # noqa: F811
    """R45: pro Person höchstens, was noch offen ist – Kartenzahlungen anderer Personen (bestätigt oder offen) und
    Teilzahlungen mit anderer Zahlart zählen mit; Trinkgeld nicht."""
    _enable(client)
    cu = _order(client)
    total = _total(cu)
    half = total // 2
    p1 = _start_pay(client, cu, total, part="p1", key="r45-p1-0001")
    r = client.post("/api/phone/payrexx", json={"client_uuid": cu, "amount_cents": total, "part": "p2",
                                                "key": "r45-p2-0001"})
    from app.i18n import t
    assert r.status_code == 409 and r.json()["detail"] == t("err.payrexx.too_much"), r.text
    # p1 bricht ab und zahlt nur die Hälfte, mit Trinkgeld – p2 darf die andere Hälfte, nicht mehr
    assert client.post(f"/api/phone/payrexx/{p1['id']}/cancel").status_code == 200
    p1 = _start_pay(client, cu, half + 300, part="p1", key="r45-p1-0002")
    from app import core
    core.rt.store.execute("UPDATE payrexx_payments SET tip_cents=300 WHERE id=?", (p1["id"],))
    assert _tap(p1, "TX-45-1")["status"] == "confirmed"
    r = client.post("/api/phone/payrexx", json={"client_uuid": cu, "amount_cents": total - half + 5, "part": "p2",
                                                "key": "r45-p2-0002"})
    assert r.status_code == 409, r.text
    assert _start_pay(client, cu, total - half, part="p2", key="r45-p2-0003")["status"] == "waiting"


def test_card_payment_limited_by_other_parts_and_storno(client, pay):  # noqa: F811
    """R45: Teilzahlung bar und Storno senken, was mit Karte noch geht."""
    from app import core, ledger
    _enable(client)
    cu = _order(client)                                                 # 2 × Bier
    total = _total(cu)
    ledger.set_order_payments(core.rt.store, cu, [ledger.OrderPayIn(key="r45-cash-001", amount_cents=500,
                                                                    payment="cash")], "XCover 1")
    r = client.post("/api/phone/payrexx", json={"client_uuid": cu, "amount_cents": total, "part": "all",
                                                "key": "r45-all-0001"})
    assert r.status_code == 409, r.text
    oid = core.rt.store.scalar("SELECT id FROM orders WHERE client_uuid=?", (cu,))
    ledger.cancel(core.rt.store, order_id=oid, lines={1: 1}, reason="other", by_user="admin", client_uuid="r45-st-1")
    left = total - total // 2 - 500                                     # ein Bier storniert, 5.00 bar
    r = client.post("/api/phone/payrexx", json={"client_uuid": cu, "amount_cents": left + 5, "part": "p2",
                                                "key": "r45-p2-0001"})
    assert r.status_code == 409, r.text
    assert _start_pay(client, cu, left, part="p2", key="r45-p2-0002")["status"] == "waiting"


def test_no_card_payment_after_the_closing(client, pay):  # noqa: F811
    """R45: abgeschlossene Bestellung – keine neue Kartenzahlung (409), auch wenn der Betrag passt."""
    from app import core, ledger
    from app.i18n import t
    _enable(client)
    cu = _order(client)
    ledger.create_closing(core.rt.store, "admin", ledger.ClosingIn())
    r = client.post("/api/phone/payrexx", json={"client_uuid": cu, "amount_cents": _total(cu), "part": "all",
                                                "key": "r45-closed-01"})
    assert r.status_code == 409 and r.json()["detail"] == t("err.ledger.closed"), r.text


def test_parse_payrexx_export_with_reference_and_transaction():
    """R2: Spalten Referenz und Transaktion erkannt; alle Zeilen zählen als Payrexx (auch «Visa», «TWINT»)."""
    csv = ("Datum;Betrag;Status;Zahlungsmittel;Referenz;Transaktions-ID\n"
           "03.12.2026 20:00;13.00;bestätigt;Visa;FestPOS-0001-1;tx-aaa\n"
           "03.12.2026 20:05;6.50;bestätigt;TWINT;;tx-bbb\n")
    p = ab.parse(csv.encode("utf-8"), "payrexx")
    assert p["columns"]["ref"] == "Referenz" and p["columns"]["tx"] == "Transaktions-ID"
    assert [(x["kind"], x["cents"], x["keys"]) for x in p["pays"]] == [
        ("payrexx", 1300, ["tx-aaa", "FestPOS-0001-1"]), ("payrexx", 650, ["tx-bbb"])]
    assert ab.parse("Datum;Betrag\n03.12.2026 20:00;13.00\n".encode(), "card")["columns"]["tx"] is None


def test_match_by_transaction_or_reference_first():
    """R2: gleiche Transaktion oder Referenz (und gleicher Betrag) – unabhängig von der Zeit; was nur in der Kasse
    steht (z.B. eine erfundene Meldung), bleibt übrig."""
    kasse = [{"at": "2026-07-01T20:00:00", "cents": 1300, "ref": "#1", "tx": "tx-1", "keys": ["tx-1", "FestPOS-0001-1"]},
             {"at": "2026-07-01T20:01:00", "cents": 1300, "ref": "#2", "tx": "tx-fake", "keys": ["tx-fake",
                                                                                               "FestPOS-0002-2"]},
             {"at": "2026-07-01T20:30:00", "cents": 650, "ref": "#3", "tx": "", "manual": True,
              "keys": ["", "FestPOS-0003-3"]}]
    pays = [{"at": "2026-07-01T23:00:00", "cents": 1300, "tip": 0, "refund": False, "keys": ["tx-1"]},  # 3 h später
            {"at": "2026-07-01T20:31:00", "cents": 650, "tip": 0, "refund": False, "keys": ["FestPOS-0003-3"]},
            {"at": "2026-07-01T20:02:00", "cents": 999, "tip": 0, "refund": False, "keys": ["tx-fake"]}]  # Betrag anders
    m = ab.match(pays, kasse)
    assert m["keyed"] == 2 and m["matched"] == 2
    assert [k["ref"] for k in m["only_kasse"]] == ["#2"]
    assert [(p["cents"], p["ref"]) for p in m["only_file"]] == [(999, "tx-fake")]


def test_compare_payrexx_lists_card_payments_without_counterpart(client, pay):  # noqa: F811
    """R2: Abrechnung «Payrexx» – Kasse aus den bestätigten Kartenzahlungen; eine Zahlung ohne Gegenstück im Export
    (und eine von Hand bestätigte) steht unter «nur in der Kasse»."""
    from app import core, payrexx
    _enable(client)
    a_cu, b_cu = _order(client), _order(client)
    a = _start_pay(client, a_cu, _total(a_cu), key="r2-a-000001")
    b = _start_pay(client, b_cu, _total(b_cu), key="r2-b-000001")
    _tap(a, "tx-real")
    payrexx.manual(b["id"], "admin")
    at = core.rt.store.scalar("SELECT paid_at FROM payrexx_payments WHERE id=?", (a["id"],))
    csv = (f"Datum;Betrag;Status;Referenz;Transaktions-ID\n{at.replace('T', ' ')};{_total(a_cu) / 100:.2f};"
           f"bestätigt;{_ref(a)};tx-real\n")
    r = client.post("/api/admin/settlement", auth=AUTH, files={"file": ("p.csv", csv.encode())},
                    data={"kind": "payrexx"})
    assert r.status_code == 200, r.text
    x = r.json()["kinds"]["payrexx"]
    assert x["kasse"] == _total(a_cu) + _total(b_cu) and x["diff"] == -_total(b_cu)
    assert x["match"]["keyed"] == 1 and x["match"]["only_kasse_n"] == 1
    assert x["match"]["only_kasse"][0]["manual"] is True


# -- Rückmeldungen zum Pull Request ------------------------------------------------------------------------------------
def test_second_charge_never_takes_a_transaction_of_another_payment(client, pay, monkeypatch):  # noqa: F811
    """R1: auch das Vermerken einer zweiten Belastung prüft im Schreibbefehl, dass die Transaktion keiner anderen
    Zahlung gehört (zwei Meldungen zugleich: die Prüfung davor sah sie noch frei)."""
    from app import core, payrexx
    _enable(client)
    a_cu, b_cu = _order(client), _order(client)
    a = _start_pay(client, a_cu, _total(a_cu), key="r1-dbl-a-001")
    b = _start_pay(client, b_cu, _total(b_cu), key="r1-dbl-b-001")
    _tap(a, "TX-DA")
    _tap(b, "TX-DB")
    monkeypatch.setattr(payrexx, "_tx_elsewhere", lambda pid, tx: False)     # wie wenn a eben erst bestätigt wurde
    payrexx._double(payrexx._row(b["id"]), "TX-DA")
    assert core.rt.store.scalar("SELECT extra_tx FROM payrexx_payments WHERE id=?", (b["id"],)) is None
    assert _audits("payrexx_double") == 0


def test_split_person_cannot_hold_two_open_card_payments_over_the_balance(client, pay):  # noqa: F811
    """R45: beim Teilen («s…») gibt es keinen eindeutigen Index – zwei offene Kartenzahlungen derselben Person zählen
    beide gegen den offenen Betrag."""
    from app.i18n import t
    _enable(client)
    cu = _order(client)
    total = _total(cu)
    assert _start_pay(client, cu, total, part="s1", key="r45-s1-0001")["status"] == "waiting"
    r = client.post("/api/phone/payrexx", json={"client_uuid": cu, "amount_cents": total, "part": "s1",
                                                "key": "r45-s1-0002"})
    assert r.status_code == 409 and r.json()["detail"] == t("err.payrexx.too_much"), r.text


def test_same_key_racing_its_own_confirmation_returns_the_payment(client, pay, monkeypatch):  # noqa: F811
    """R45: kommt derselbe Knopf nochmals, während die erste Anfrage schon bezahlt wurde, und sieht die erste Abfrage
    den Schlüssel noch nicht: die bezahlte Zahlung zurück, kein falsches 409."""
    from app import core, payrexx
    _enable(client)
    cu = _order(client)
    first = _start_pay(client, cu, _total(cu), part="s1", key="r45-race-001")
    _tap(first, "TX-RACE")
    real, seen = core.rt.store.query_one, []

    def late_view(sql, args=()):
        if sql.startswith("SELECT * FROM payrexx_payments WHERE key=?") and not seen:
            seen.append(1)
            return None                                    # die erste Abfrage kam vor der ersten Anfrage
        return real(sql, args)
    monkeypatch.setattr(core.rt.store, "query_one", late_view)
    again = payrexx.start(cu, _total(cu), "s1", "r45-race-001", "XCover 1")
    assert seen and again["id"] == first["id"] and again["status"] == "confirmed"


def test_parse_rejects_negative_confirmation():
    """R2: «Non confirmé» / «Non confermato» zählen nie als erfolgreich, «confirmed» / «confermato» schon."""
    csv = ("date,amount,status\n2026-12-03 20:00,1.00,Non confirmé\n2026-12-03 20:01,2.00,Non confermato\n"
           "2026-12-03 20:02,3.00,confirmed\n2026-12-03 20:03,4.00,confermato\n2026-12-03 20:04,5.00,unbestätigt\n")
    p = ab.parse(csv.encode("utf-8"), "payrexx")
    assert [x["cents"] for x in p["pays"]] == [300, 400] and p["skipped"] == {"status": 3}


def test_refund_after_closing_listed_in_its_own_period(client, gast):  # noqa: F811
    """R2: eine Rückerstattung nach dem Abschluss (Korrektur) gehört in den neuen Zeitraum, auch wenn ihre Zahlung
    schon abgeschlossen ist; nach dem nächsten Abschluss nicht mehr."""
    from app import core, ledger
    _o, gid, _nr, _beer = _paid_order(client, gast)
    amount = core.rt.store.scalar("SELECT amount_cents FROM gast_orders WHERE id=?", (gid,))
    assert [k["cents"] for k in ab.payrexx_payments(core.rt.store)] == [amount]
    ledger.create_closing(core.rt.store, "admin", ledger.ClosingIn())
    assert ab.payrexx_payments(core.rt.store) == []
    assert client.post(f"/api/admin/gast/orders/{gid}/refund", auth=AUTH, json={}).status_code == 200
    assert [k["cents"] for k in ab.payrexx_payments(core.rt.store)] == [-amount]
    ledger.create_closing(core.rt.store, "admin", ledger.ClosingIn())
    assert ab.payrexx_payments(core.rt.store) == []


def test_rejected_partial_refund_leaves_failed_refunds_alone(client, gast):  # noqa: F811
    """R44: ein abgelehnter Teilbetrag sendet eine gescheiterte Rückerstattung nicht nebenbei nochmals."""
    from app import core
    _o, gid, _nr, _beer = _paid_order(client, gast)
    core.rt.store.execute("INSERT INTO gast_refunds(key, gast_id, amount_cents, why, status, created_at) "
                          "VALUES ('storno:x', ?, 100, 'test', 'failed', '2026-12-03T20:00:00')", (gid,))
    r = client.post(f"/api/admin/gast/orders/{gid}/refund", auth=AUTH, json={"amount_cents": 100})
    assert r.status_code == 409, r.text
    assert core.rt.store.scalar("SELECT status FROM gast_refunds WHERE gast_id=?", (gid,)) == "failed"
    assert gast.refunds == []
