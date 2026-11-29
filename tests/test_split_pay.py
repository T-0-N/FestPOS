"""Teilen pro Person – Teilzahlungen sofort kassierter Bestellungen gehen an den Server (Zahlart pro
Person), zählen im Tagesabschluss nach ihrer Zahlart, lassen sich (jede, nicht nur die letzte) zurücknehmen."""
from __future__ import annotations

from tests.test_api import AUTH, setup_shop
from tests.test_ledger import _order, _pids, _storno


def _pays(c, cu, pays):
    return c.post("/api/orders/payments", json={"client_uuid": cu, "payments": pays})


def test_part_payments_count_by_their_payment_and_undo(client):
    setup_shop(client)
    shop = _pids(client)
    oid, cu = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}, {"product_id": shop["Mineral"], "qty": 1}],
                     payment="cash")                                          # 17.00
    p1 = {"key": "k-person-1", "amount_cents": 570, "payment": "cash", "person": 1}
    p2 = {"key": "k-person-2", "amount_cents": 565, "payment": "card", "person": 2}
    p3 = {"key": "k-person-3", "amount_cents": 565, "payment": "twint", "person": 3, "tip_cents": 50}
    assert _pays(client, cu, [p1, p2]).json() == {"ok": True, "changed": 2}
    assert _pays(client, cu, [p1, p2]).json()["changed"] == 0                   # nochmals: dieselben
    assert _pays(client, cu, [p1, p2, p3]).json()["changed"] == 1
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"] == {"cash": 570, "card": 565, "twint": 565}
    # Person 2 (nicht die letzte) zurück: ihr Anteil zählt wieder zur Zahlart der Bestellung (bar)
    assert _pays(client, cu, [p1, p3]).json()["changed"] == 1
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"] == {"cash": 1135, "twint": 565}
    log = client.get("/api/admin/audit?q=order_part", auth=AUTH).json()["entries"]
    assert {e["action"] for e in log} == {"order_part_pay", "order_part_undo"}
    # mehr als das Total: abgelehnt; unbekannte Bestellung: 404
    big = {"key": "k-person-9", "amount_cents": 1200, "payment": "cash", "person": 4}
    assert _pays(client, cu, [p1, p3, big]).status_code == 422
    assert _pays(client, "x" * 36, [p1]).status_code == 404
    assert _pays(client, cu, [{**p1, "payment": "gold"}]).status_code == 422
    # Storno nach Teilzahlungen: Summe stimmt weiter exakt
    assert _storno(client, oid, {2: 1}).status_code == 200                      # Mineral (4.00) storniert -> 13.00
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert sum(s["by_payment"].values()) == s["net"] == 1300
    # Abschluss: danach keine Änderung mehr
    r = client.post("/api/admin/closings", auth=AUTH, json={"float_cents": 0, "counted_cents": 0})
    assert r.status_code == 200, r.text
    assert _pays(client, cu, [p1]).status_code == 409


def test_reset_orders_removes_part_payments(client):
    from app import core
    setup_shop(client)
    client.put("/api/admin/settings", auth=AUTH, json={"test_enabled": True, "test_pin": "1357"})
    shop = _pids(client)
    _, cu = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], test=True)
    assert _pays(client, cu, [{"key": "k-test-0001", "amount_cents": 400, "payment": "cash"}]).status_code == 200
    assert client.post("/api/admin/test-orders/delete?confirm=JA", auth=AUTH).status_code == 200
    assert core.rt.store.scalar("SELECT COUNT(*) FROM order_payments") == 0


def test_part_payrexx_only_with_confirmed_payment(client):
    """«payrexx» als Zahlart einer Teilzahlung gilt nur, soweit eine bestätigte Kartenzahlung der Bestellung sie deckt –
    sonst zählt der Anteil wie die Bestellung (Review 2026-11, S9 auch für Teilzahlungen)."""
    from app import core
    setup_shop(client)
    shop = _pids(client)
    oid, cu = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}, {"product_id": shop["Mineral"], "qty": 1}],
                     payment="cash")                                          # 17.00
    p1 = {"key": "k-prx-0001", "amount_cents": 800, "payment": "payrexx", "person": 1}
    assert _pays(client, cu, [p1]).status_code == 200
    row = core.rt.store.query_one("SELECT payment FROM order_payments WHERE key='k-prx-0001'")
    assert row["payment"] is None                                              # nicht bestätigt: wie die Bestellung
    assert client.get("/api/admin/audit?q=order_part_payrexx_unconfirmed", auth=AUTH).json()["entries"]
    core.rt.store.execute("INSERT INTO payrexx_payments(key, order_id, part, amount_cents, tip_cents, status, test, "
                          "created_at) VALUES ('tap-1', ?, 'p2', 950, 50, 'confirmed', 0, '2026-01-01T12:00:00')", (oid,))
    p2 = {"key": "k-prx-0002", "amount_cents": 900, "payment": "payrexx", "person": 2, "tip_cents": 50}
    assert _pays(client, cu, [p1, p2]).status_code == 200
    assert core.rt.store.query_one("SELECT payment FROM order_payments WHERE key='k-prx-0002'")["payment"] == "payrexx"
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"] == {"cash": 800, "payrexx": 900}


def test_part_payments_checked_when_written(client):
    """Überzahlung und Abschluss werden im Schreibbefehl geprüft (nicht nur vorher), das Protokoll nennt nur, was
    wirklich geschah; ein Schlüssel einer anderen Bestellung wird nicht still übergangen."""
    from app import core, ledger
    setup_shop(client)
    shop = _pids(client)
    oid, cu = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")      # 4.00
    _, cu2 = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")
    assert _pays(client, cu2, [{"key": "k-other-001", "amount_cents": 400, "payment": "cash"}]).status_code == 200
    r = _pays(client, cu, [{"key": "k-other-001", "amount_cents": 400, "payment": "cash"}])
    assert r.status_code == 409                                                # Schlüssel gehört zur anderen Bestellung
    # Storno zwischen Prüfung und Schreiben: der Batch selbst lehnt ab
    real = core.rt.store.query_one

    def storno_meanwhile(sql, params=()):
        res = real(sql, params)
        if sql.startswith("SELECT id, total_cents, closing_id") and not core.rt.store.scalar(
                "SELECT 1 FROM cancellations WHERE client_uuid='c-meanwhile'"):
            core.rt.store.batch([("INSERT INTO cancellations(client_uuid, order_id, reason, amount_cents, created_at, seq) "
                                  "VALUES ('c-meanwhile', ?, 'x', 400, '2026-01-01T12:00:00', 1)", (oid,))])
        return res
    core.rt.store.query_one = storno_meanwhile
    try:
        p = ledger.OrderPayIn(key="k-race-0001", amount_cents=400, payment="cash")
        try:
            ledger.set_order_payments(core.rt.store, cu, [p], "XCover 1")
            raise AssertionError("Überzahlung angenommen")
        except ledger.LedgerError as e:
            assert e.status == 422
    finally:
        core.rt.store.query_one = real
    assert core.rt.store.scalar("SELECT COUNT(*) FROM order_payments WHERE order_id=?", (oid,)) == 0
    assert not client.get("/api/admin/audit?q=k-race", auth=AUTH).json()["entries"]
    pays = client.get("/api/admin/audit?q=order_part_pay", auth=AUTH).json()["entries"]
    assert len([e for e in pays if e["action"] == "order_part_pay"]) == 1     # nur die Zahlung der anderen Bestellung


def test_part_payrexx_checked_in_the_write(client):
    """Die Deckung durch bestätigte Kartenzahlungen prüft der Schreibbefehl: eine in derselben Anfrage ersetzte
    Teilzahlung zählt nicht mehr, eine zweite Belegung derselben Kartenzahlung fällt auf «wie die Bestellung»."""
    from app import core
    setup_shop(client)
    shop = _pids(client)
    oid, cu = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}, {"product_id": shop["Mineral"], "qty": 1}],
                     payment="cash")                                          # 17.00
    core.rt.store.execute("INSERT INTO payrexx_payments(key, order_id, part, amount_cents, tip_cents, status, test, "
                          "created_at) VALUES ('tap-9', ?, 'p1', 800, 0, 'confirmed', 0, '2026-01-01T12:00:00')", (oid,))
    a = {"key": "k-prx-a001", "amount_cents": 800, "payment": "payrexx", "person": 1}
    b = {"key": "k-prx-b001", "amount_cents": 800, "payment": "payrexx", "person": 1}
    assert _pays(client, cu, [a]).status_code == 200
    assert _pays(client, cu, [b]).status_code == 200                           # a ersetzt durch b: b ist gedeckt
    pay = lambda k: core.rt.store.scalar("SELECT payment FROM order_payments WHERE key=?", (k,))  # noqa: E731
    assert pay("k-prx-b001") == "payrexx"
    c = {"key": "k-prx-c001", "amount_cents": 500, "payment": "payrexx", "person": 2}
    assert _pays(client, cu, [b, c]).status_code == 200                        # dieselbe Kartenzahlung nochmals
    assert pay("k-prx-c001") is None
    log = client.get("/api/admin/audit?q=order_part_payrexx_unconfirmed", auth=AUTH).json()["entries"]
    assert len(log) == 1 and log[0]["details"]["amount"] == 500


def test_same_part_payment_twice_at_once_is_not_too_much(client):
    """Zwei gleiche Anfragen zugleich: die zweite sah noch keine Zahlung, ihr Schreibbefehl scheitert an der Obergrenze
    (NOT NULL vor UNIQUE) – nach einmal neu lesen ist es dieselbe Zahlung, kein «zu viel bezahlt»."""
    from app import core, ledger
    setup_shop(client)
    shop = _pids(client)
    _, cu = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")        # 4.00
    p = {"key": "k-twice-001", "amount_cents": 400, "payment": "cash"}
    assert _pays(client, cu, [p]).status_code == 200
    real, seen = core.rt.store.query, []

    def stale(sql, params=()):                         # die erste Lesung sieht die eben gebuchte Zahlung noch nicht
        if sql.startswith("SELECT key, amount_cents, payment, undone_at FROM order_payments") and not seen:
            seen.append(1)
            return []
        return real(sql, params)
    core.rt.store.query = stale
    try:
        res = ledger.set_order_payments(core.rt.store, cu, [ledger.OrderPayIn(**p)], "XCover 1")
    finally:
        core.rt.store.query = real
    assert res == {"ok": True, "changed": 0} and seen


def test_foreign_key_is_409_even_when_too_much(client):
    """Schlüssel einer anderen Bestellung: 409, auch wenn die Anfrage zugleich über dem Total liegt (sonst 422)."""
    setup_shop(client)
    shop = _pids(client)
    _, cu_x = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")      # 4.00
    _, cu_y = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")      # 4.00
    a = {"key": "k-foreign-a1", "amount_cents": 400, "payment": "cash"}
    b = {"key": "k-own-b0001", "amount_cents": 400, "payment": "cash"}
    assert _pays(client, cu_x, [a]).status_code == 200
    assert _pays(client, cu_y, [b]).status_code == 200
    assert _pays(client, cu_y, [b, a]).status_code == 409


def test_undo_checks_the_closing_when_written(client):
    """Eine reine Rücknahme prüft den Abschluss im Schreibbefehl: kommt er zwischen Lesen und Schreiben, 409 und nichts
    zurückgenommen (der Abschluss hat die Teilzahlung schon gezählt)."""
    from app import core, ledger
    setup_shop(client)
    shop = _pids(client)
    oid, cu = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")
    p = {"key": "k-undo-0001", "amount_cents": 400, "payment": "card"}
    assert _pays(client, cu, [p]).status_code == 200
    real = core.rt.store.query

    def closing_meanwhile(sql, params=()):             # nach dem Lesen der Teilzahlungen kommt der Abschluss
        res = real(sql, params)
        if sql.startswith("SELECT key, amount_cents, payment, undone_at FROM order_payments"):
            core.rt.store.execute("UPDATE orders SET closing_id=99 WHERE id=?", (oid,))
        return res
    core.rt.store.query = closing_meanwhile
    try:
        try:
            ledger.set_order_payments(core.rt.store, cu, [], "XCover 1")
            raise AssertionError("Rücknahme nach dem Abschluss angenommen")
        except ledger.LedgerError as e:
            assert e.status == 409
    finally:
        core.rt.store.query = real
    assert core.rt.store.scalar("SELECT undone_at FROM order_payments WHERE key='k-undo-0001'") is None


def test_part_payments_limit_is_the_cash_rounded_total(client):
    """Obergrenze der Teilzahlungen: das Total oder das auf 5 Rappen gerundete Total, nicht «Total + 4 Rappen»."""
    setup_shop(client)
    shop = _pids(client)
    _, cu = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")          # 4.00
    assert _pays(client, cu, [{"key": "k-round-404", "amount_cents": 404, "payment": "cash"}]).status_code == 422
    assert _pays(client, cu, [{"key": "k-round-400", "amount_cents": 400, "payment": "cash"}]).status_code == 200
