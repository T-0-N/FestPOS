"""Review-Befunde zum Kassenbuch: Storno und Depot (R9), Storno am Handy bei offenen Tischen (R43), Sammelrechnung
eines Tisches stornieren (R17), Storno zuerst gegen Bargeld (R18), Übungsbestellungen löschen (R58)."""
from __future__ import annotations

import uuid

from tests.test_api import AUTH
from tests.test_depot import _setup as _depot_setup
from tests.test_ledger import _order, _storno, shop  # noqa: F401 – Fixture
from tests.test_rechnung import CFG, TO
from tests.test_selfuse import phone  # noqa: F401 – Fixture
from tests.test_vouchers import _make, _redeem


def _st():
    from app import core
    return core.rt.store


def test_partial_storno_goes_against_cash_first(client, shop, phone):  # noqa: F811
    """R18 (Entscheid): 2 × Bratwurst 16.00, 8.00 Gutschein + 8.00 bar, eine Bratwurst storniert -> bar 0, Gutschein 8."""
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True})
    oid, u = _order(client, [{"product_id": shop["Bratwurst"], "qty": 2}])
    code = _make(client, kind="value", value_cents=800, valid_until="2099-12-31")[0]
    assert _redeem(client, code, u).json()["cents"] == 800
    r = client.post("/api/orders/payments", json={"client_uuid": u, "payments": [
        {"key": "bar-" + uuid.uuid4().hex[:8], "amount_cents": 800, "payment": "cash"}]})
    assert r.status_code == 200, r.text
    assert _storno(client, oid, {1: 1}).status_code == 200
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"].get("voucher") == 800 and not s["by_payment"].get("cash")     # bisher je 4.00
    # alles storniert: nichts mehr, der Gutschein ist wieder gültig (wie bisher)
    assert _storno(client, oid).status_code == 200
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert not s["by_payment"].get("voucher") and not s["by_payment"].get("cash")


def test_split_order_reduces_cash_then_card_and_never_voucher_first():
    from app.ledger_calc import _tab_split
    pays = [("voucher", 500), ("card", 700), ("cash", 300)]
    assert dict(_tab_split(1500, pays)) == {"voucher": 500, "card": 700, "cash": 300}
    assert dict(_tab_split(1300, pays)) == {"voucher": 500, "card": 700, "cash": 100}
    assert dict(_tab_split(900, pays)) == {"voucher": 500, "card": 400}
    assert dict(_tab_split(300, pays)) == {"voucher": 300}                          # mehr storniert als bar + Karte
    assert dict(_tab_split(2000, pays)) == {"voucher": 500, "card": 700, "cash": 300, "none": 500}


def test_storno_never_negative_with_depot_return(client, shop, phone):  # noqa: F811
    """R9: verrechnete Depot-Rückgabe allein stornieren (negativer Storno) oder nur das Bier (Total negativ): nein."""
    kid = _depot_setup(client, shop)
    r = client.post("/api/orders", json={"client_uuid": str(uuid.uuid4()), "table": "5", "device": "XCover 1",
                                         "lines": [{"product_id": shop["Bier 5dl"], "qty": 1}],
                                         "depot_back": {str(kid): 3}, "payment": "cash"})
    assert r.status_code == 200 and r.json()["total_cents"] == 250          # 6.50 + 2.00 Depot − 3 × 2.00 zurück
    oid = r.json()["order_id"]
    items = client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()["items"]
    back = next(i["line_no"] for i in items if i["price_cents"] < 0)
    beer = next(i["line_no"] for i in items if i["name"] == "Bier 5dl")
    for lines in ({back: 3}, {beer: 1}, {back: 1}):
        r = _storno(client, oid, lines)
        assert r.status_code == 422 and "Depot-Rückgabe" in r.json()["detail"], (lines, r.text)
    assert _st().scalar("SELECT COUNT(*) FROM cancellations") == 0
    r = _storno(client, oid)                                                 # alles: 2.50 zurück
    assert r.status_code == 200 and r.json()["amount_cents"] == 250


def test_phone_storno_refuses_orders_of_a_tab(client, shop, phone):  # noqa: F811
    """R43: Bestellung eines offenen Tisches nur am Tisch stornieren, nach dem Abrechnen nur in der Verwaltung."""
    from app import tabs
    client.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "any"})
    client.put("/api/admin/devices/role", auth=AUTH, json={"name": "XCover 1", "role": "storno"})
    oid, cu = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], table="7")
    tid = _st().scalar("SELECT tab_id FROM orders WHERE id=?", (oid,))
    assert tid
    body = {"client_uuid": str(uuid.uuid4()), "order_uuid": cu, "lines": [{"line_no": 1, "qty": 1}], "reason": "wrong"}
    r = client.post("/api/orders/storno", json=body)
    assert r.status_code == 409 and "am Tisch stornieren" in r.json()["detail"]
    tabs.pay(_st(), tab_id=tid, key="bar-r43-0001", amount=1300, payment="cash")
    assert client.post(f"/api/tabs/{tid}/close", json={}).status_code == 200
    r = client.post("/api/orders/storno", json=body)
    assert r.status_code == 409 and "Verwaltung" in r.json()["detail"]
    client.put("/api/admin/settings", auth=AUTH, json={"table_word": "Platz"})
    r = client.post("/api/orders/storno", json=body)
    assert r.status_code == 409 and "Dieser Platz ist" in r.json()["detail"]   # Bezeichnung aus dem Anlass
    assert _st().scalar("SELECT COUNT(*) FROM cancellations") == 0
    r = _storno(client, oid, {1: 1})                                        # Verwaltung: weiterhin
    assert r.status_code == 200, r.text


def _tab_invoice(client, shop, table="7"):  # noqa: F811
    from app.orders import create_order
    client.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "any"})
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    create_order(_st(), client_uuid=str(uuid.uuid4()), table_label=table,
                 lines=[{"product_id": shop["Bier 5dl"], "qty": 2}])
    tid = _st().scalar("SELECT id FROM tabs WHERE closed_at IS NULL AND table_label=?", (table,))
    r = client.post("/api/admin/invoices", auth=AUTH, json={"tab_id": tid, "to": TO})
    assert r.status_code == 200, r.text
    return tid, r.json()


def test_cancel_tab_invoice_reopens_the_tab(client, shop):  # noqa: F811
    """R17: Sammelrechnung stornieren -> Zahlung «Rechnung» zurück, Tisch wieder offen, neu verrechnen geht."""
    tid, inv = _tab_invoice(client, shop)
    assert _st().scalar("SELECT closed_at FROM tabs WHERE id=?", (tid,))
    r = client.put(f"/api/admin/invoices/{inv['id']}/cancel", auth=AUTH, json={"reason": "falsche Adresse"})
    assert r.status_code == 200 and r.json()["tab_reopened"] is True
    tab = _st().query_one("SELECT closed_at, open_key FROM tabs WHERE id=?", (tid,))
    assert tab["closed_at"] is None and tab["open_key"] == "0:7"
    assert _st().scalar("SELECT undone_at FROM tab_payments WHERE key=?", (f"invoice-{inv['id']}",))
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert not s["by_payment"].get("invoice")                               # keine Forderung ohne Rechnung
    assert client.put(f"/api/admin/invoices/{inv['id']}/cancel", auth=AUTH, json={}).status_code == 409
    r = client.post("/api/admin/invoices", auth=AUTH, json={"tab_id": tid, "to": TO})     # neue Rechnung
    assert r.status_code == 200 and r.json()["amount_cents"] == 1300
    acts = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "invoice_cancel"]
    assert len(acts) == 1


def test_cancel_tab_invoice_when_table_is_open_again(client, shop):  # noqa: F811
    """R17: am selben Tisch läuft schon ein neuer Tisch -> ablehnen, nichts geändert."""
    from app.orders import create_order
    tid, inv = _tab_invoice(client, shop)
    create_order(_st(), client_uuid=str(uuid.uuid4()), table_label="7", lines=[{"product_id": shop["Mineral"], "qty": 1}])
    r = client.put(f"/api/admin/invoices/{inv['id']}/cancel", auth=AUTH, json={})
    assert r.status_code == 409 and "Tisch 7" in r.json()["detail"]
    client.put("/api/admin/settings", auth=AUTH, json={"table_word": "Platz"})
    r = client.put(f"/api/admin/invoices/{inv['id']}/cancel", auth=AUTH, json={})
    assert r.status_code == 409 and "An Platz 7" in r.json()["detail"] and "Tisch" not in r.json()["detail"]
    assert _st().scalar("SELECT status FROM invoices WHERE id=?", (inv["id"],)) == "open"
    assert _st().scalar("SELECT closed_at FROM tabs WHERE id=?", (tid,))
    assert _st().scalar("SELECT undone_at FROM tab_payments WHERE key=?", (f"invoice-{inv['id']}",)) is None


def test_cancel_tab_invoice_after_closing_keeps_the_tab_closed(client, shop):  # noqa: F811
    """R17: schon im Abschluss: nur die Rechnung stornieren (wie bei einer Bestellung)."""
    tid, inv = _tab_invoice(client, shop)
    assert client.post("/api/admin/closings", auth=AUTH, json={"float_cents": 0, "counted_cents": 0}).status_code == 200
    r = client.put(f"/api/admin/invoices/{inv['id']}/cancel", auth=AUTH, json={})
    assert r.status_code == 200 and r.json()["tab_reopened"] is False
    assert _st().scalar("SELECT closed_at FROM tabs WHERE id=?", (tid,))
    assert _st().scalar("SELECT undone_at FROM tab_payments WHERE key=?", (f"invoice-{inv['id']}",)) is None


def test_deleting_test_orders_takes_their_card_payments(client, shop, phone):  # noqa: F811
    """R58: die Nummer einer gelöschten Übungsbestellung wird wieder vergeben – ihre Kartenzahlung darf nicht an der
    nächsten echten Bestellung landen."""
    from app import rechnung
    from app.store import now_iso
    client.put("/api/admin/settings", auth=AUTH, json={"test_enabled": True, "test_pin": "1357"})
    oid, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}], test=True)
    _st().execute("INSERT INTO payrexx_payments(key, order_id, amount_cents, status, test, created_at) "
                  "VALUES ('prx-test-0001', ?, 650, 'confirmed', 1, ?)", (oid, now_iso()))
    r = client.post("/api/admin/test-orders/delete?confirm=JA", auth=AUTH)
    assert r.status_code == 200 and r.json()["deleted_orders"] == 1
    assert _st().scalar("SELECT COUNT(*) FROM payrexx_payments") == 0
    real, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}])
    assert real == oid                                                       # gleiche Nummer
    assert _st().scalar(rechnung.PAYREXX_PAID, (real,)) is None
    # eine alte, übrig gebliebene Übungszahlung deckt eine echte Bestellung nicht
    _st().execute("INSERT INTO payrexx_payments(key, order_id, amount_cents, status, test, created_at) "
                  "VALUES ('prx-test-0002', ?, 650, 'confirmed', 1, ?)", (real, now_iso()))
    assert _st().scalar(rechnung.PAYREXX_PAID, (real,)) is None
    from app.ledger import _PRX_CONFIRMED
    assert _st().scalar("SELECT " + _PRX_CONFIRMED, (real,)) == 0
