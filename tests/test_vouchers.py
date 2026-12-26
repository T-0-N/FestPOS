"""F1: Gutscheine – Wert (Rest bleibt gültig) und Produkt (einmal), optional, als Teilzahlung vom Server gebucht."""
from __future__ import annotations

import uuid

from tests.test_api import AUTH
from tests.test_ledger import _order, _storno, shop  # noqa: F401 – Fixture
from tests.test_selfuse import phone  # noqa: F401 – Fixture


def _make(client, **kw):
    r = client.post("/api/admin/vouchers", auth=AUTH, json=kw)
    assert r.status_code == 200, r.text
    return r.json()["codes"]


def _check(client, code, uuid_):
    return client.post("/api/orders/voucher/check", json={"code": code, "client_uuid": uuid_})


def _redeem(client, code, uuid_):
    return client.post("/api/orders/voucher", json={"code": code, "client_uuid": uuid_})


def _v(client, code):
    return next(v for v in client.get("/api/admin/vouchers", auth=AUTH).json()["vouchers"] if v["code"] == code)


def test_value_voucher_rest_and_closing(client, shop, phone):  # noqa: F811
    _, u1 = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])            # 13.00
    assert _redeem(client, "GS-AAAA-BBBB", u1).status_code == 409                    # ausgeschaltet
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True})
    assert client.get("/api/nav").json()["extras"] is True
    code = _make(client, kind="value", value_cents=2000, note="Sponsor", valid_until="2099-12-31")[0]
    assert code.startswith("GS-") and len(code) == 12
    assert _check(client, "gs aaaa bbbb", u1).status_code == 404
    r = _check(client, f"festpos-gutschein:{code.lower()}", u1).json()            # QR-Inhalt und Kleinschreibung
    assert r["cents"] == 1300 and r["left_after"] == 700 and r["open_after"] == 0
    r = _redeem(client, code, u1)
    assert r.status_code == 200 and r.json()["cents"] == 1300 and r.json()["key"].startswith("gs-")
    assert _redeem(client, code, u1).status_code == 409                                # nichts mehr offen
    assert _v(client, code)["left_cents"] == 700 and _v(client, code)["state"] == "open"
    # zweite Bestellung: Rest 7.00 an 13.00, der Rest wird bar bezahlt
    _, u2 = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    assert _redeem(client, code, u2).json()["cents"] == 700
    assert _v(client, code)["state"] == "used"
    assert _check(client, code, u2).json()["detail"] == "Dieser Gutschein ist schon eingelöst."
    k = "bar-" + uuid.uuid4().hex[:8]
    r = client.post("/api/orders/payments", json={"client_uuid": u2, "payments": [
        {"key": k, "amount_cents": 600, "payment": "cash"}]})
    assert r.status_code == 200, r.text
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"]["voucher"] == 2000 and s["no_cash"] == 2000
    c = client.post("/api/admin/closings", auth=AUTH, json={"float_cents": 0, "counted_cents": 600}).json()
    assert c["expected_cents"] == 600 and c["difference_cents"] == 0
    from app import accounting, core
    rows = accounting.journal(core.rt.store, 1, 1)
    assert any(r["debit"] == "2030" and r["cents"] == 2000 for r in rows)
    acts = [e["action"] for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"]]
    assert acts.count("voucher_redeem") == 2 and "voucher_create" in acts


def test_phone_cannot_fake_or_undo_voucher(client, shop, phone):  # noqa: F811
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True})
    code = _make(client, kind="value", value_cents=500)[0]
    oid, u = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    r = client.post("/api/orders/payments", json={"client_uuid": u, "payments": [
        {"key": "gs-falsch-123", "amount_cents": 1300, "payment": "voucher"}]})
    assert r.status_code == 422                                                       # nur der Server löst ein
    key = _redeem(client, code, u).json()["key"]
    r = client.post("/api/orders/payments", json={"client_uuid": u, "payments": []})   # Handy kennt sie (noch) nicht
    assert r.status_code == 200
    from app import core
    pays = core.rt.store.query("SELECT key FROM order_payments WHERE order_id=? AND undone_at IS NULL", (oid,))
    assert [p["key"] for p in pays] == [key]
    # Storno der ganzen Bestellung: Wert zurück auf den Gutschein
    assert _storno(client, oid).status_code == 200
    v = _v(client, code)
    assert v["left_cents"] == 500 and v["state"] == "open"


def test_product_voucher_expired_voided(client, shop, phone):  # noqa: F811
    from app import core
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True})
    pid = shop["Bier 5dl"]
    assert client.post("/api/admin/vouchers", auth=AUTH, json={"kind": "product"}).status_code == 422
    assert client.post("/api/admin/vouchers", auth=AUTH, json={"kind": "value"}).status_code == 422
    c1, c2, c3 = _make(client, kind="product", product_id=pid, count=3)
    _, u = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    assert "Bier 5dl" in _check(client, c1, u).json()["detail"]                       # nicht in der Bestellung
    _, u = _order(client, [{"product_id": pid, "qty": 1}, {"product_id": shop["Mineral"], "qty": 1}])
    r = _redeem(client, c1, u).json()
    assert r["cents"] == 650 and r["kind"] == "product" and r["product"] == "Bier 5dl"
    assert _check(client, c2, u).status_code == 409                                    # das eine Bier ist schon bezahlt
    assert _v(client, c1)["state"] == "used"
    vid = _v(client, c2)["id"]
    assert client.post(f"/api/admin/vouchers/{vid}/void", auth=AUTH).status_code == 200
    assert client.post(f"/api/admin/vouchers/{vid}/void", auth=AUTH).status_code == 404
    assert _check(client, c2, u).json()["detail"] == "Dieser Gutschein ist ungültig."
    core.rt.store.execute("UPDATE vouchers SET valid_until='2000-01-01' WHERE code=?", (c3,))
    assert _check(client, c3, u).json()["detail"] == "Dieser Gutschein ist abgelaufen."
    # Druck: Bon mit QR über die Warteschlange
    prn = client.get("/api/admin/printers", auth=AUTH).json()[0]["id"]
    r = client.post("/api/admin/vouchers/print", auth=AUTH, json={"printer_id": prn, "ids": [_v(client, c3)["id"]]})
    assert r.status_code == 200 and r.json()["jobs"] == 1
    from app import print_service as ps
    job = core.rt.store.query_one("SELECT * FROM print_jobs WHERE kind='voucher'")
    data = ps.render_job(core.rt.store, job, ps.load_printers(core.rt.store))
    assert b"GUTSCHEIN" in data and c3.encode() in data


def test_not_for_closed_or_selfuse_orders(client, shop, phone):  # noqa: F811
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True, "selfuse_enabled": True})
    code = _make(client, kind="value", value_cents=500)[0]
    _, u = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    assert client.post("/api/orders/selfuse", json={"client_uuid": u}).status_code == 200
    assert _check(client, code, u).status_code == 409
    _, u = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    client.post("/api/admin/closings", auth=AUTH, json={})
    assert _check(client, code, u).status_code == 409
    assert _check(client, code, "x" * 36).status_code == 404


def test_deleting_test_orders_gives_vouchers_back(client, shop, phone):  # noqa: F811
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True, "test_enabled": True, "test_pin": "2468"})
    code = _make(client, kind="value", value_cents=500)[0]
    pcode = _make(client, kind="product", product_id=shop["Mineral"])[0]
    _, u = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}, {"product_id": shop["Mineral"], "qty": 1}], test=True)
    assert _redeem(client, code, u).status_code == 200 and _redeem(client, pcode, u).status_code == 200
    assert _v(client, code)["left_cents"] == 0 and _v(client, pcode)["state"] == "used"
    assert client.post("/api/admin/test-orders/delete?confirm=JA", auth=AUTH).json()["deleted_orders"] == 1
    assert _v(client, code)["left_cents"] == 500 and _v(client, pcode)["state"] == "open"


def test_redeem_again_with_same_key_is_same_redemption(client, shop, phone):  # noqa: F811
    """Antwort verloren: derselbe Schlüssel meldet dieselbe Einlösung (nicht «schon eingelöst»), bucht nichts dazu."""
    from app import core
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True})
    code = _make(client, kind="value", value_cents=5000)[0]
    oid, u = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])          # 13.00
    key = "gs-" + uuid.uuid4().hex
    body = {"code": code, "client_uuid": u, "key": key}
    r1 = client.post("/api/orders/voucher", json=body)
    assert r1.status_code == 200 and r1.json()["key"] == key and r1.json()["cents"] == 1300
    r2 = client.post("/api/orders/voucher", json=body)                              # nochmals: dasselbe
    assert r2.status_code == 200, r2.text
    assert r2.json()["cents"] == 1300 and r2.json()["key"] == key and r2.json()["duplicate"] is True
    assert _v(client, code)["left_cents"] == 3700
    pays = core.rt.store.query("SELECT amount_cents FROM order_payments WHERE order_id=?", (oid,))
    assert [p["amount_cents"] for p in pays] == [1300]
    # derselbe Schlüssel bei einer anderen Bestellung: 409, nichts gebucht
    _, u2 = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}])
    r = client.post("/api/orders/voucher", json={"code": code, "client_uuid": u2, "key": key})
    assert r.status_code == 409 and _v(client, code)["left_cents"] == 3700
    # ohne Schlüssel (ältere App): wie bisher
    assert _redeem(client, code, u2).status_code == 200
    assert client.post("/api/orders/voucher", json={"code": code, "client_uuid": u2, "key": "kurz"}).status_code == 422


def test_same_key_at_the_same_time_answers_the_booking(client, shop, phone, monkeypatch):  # noqa: F811
    """Dieselbe Einlösung zweimal zugleich gesendet (Antwort verloren): die zweite Anfrage sah noch keine Buchung und
    wird danach abgelehnt («eingelöst») – sie meldet trotzdem die Buchung der ersten, nicht 409."""
    from app import vouchers
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True})
    code = _make(client, kind="product", product_id=shop["Bier 5dl"])[0]
    _, u = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}])
    body = {"code": code, "client_uuid": u, "key": "gs-" + uuid.uuid4().hex}
    assert client.post("/api/orders/voucher", json=body).status_code == 200
    real, calls = vouchers._redeemed, []

    def first_too_early(store, key, uuid_):           # erste Suche vor der Buchung der anderen Anfrage
        calls.append(key)
        return None if len(calls) == 1 else real(store, key, uuid_)
    monkeypatch.setattr(vouchers, "_redeemed", first_too_early)
    r = client.post("/api/orders/voucher", json=body)
    assert r.status_code == 200 and r.json()["duplicate"] is True, r.text
    assert len(calls) == 2
    # ohne Schlüssel oder mit einem anderen: weiterhin abgelehnt
    monkeypatch.undo()
    assert client.post("/api/orders/voucher", json={**body, "key": "gs-" + uuid.uuid4().hex}).status_code == 409


def test_two_product_vouchers_never_pay_the_same_item(client, shop, phone):  # noqa: F811
    """Zwei Produktgutscheine zugleich (beide sahen das Stück frei): der zweite scheitert im Schreibbefehl."""
    from app import core, vouchers
    client.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True})
    pid = shop["Bier 5dl"]
    c1, c2 = _make(client, kind="product", product_id=pid, count=2)
    oid, u = _order(client, [{"product_id": pid, "qty": 1}, {"product_id": shop["Mineral"], "qty": 2}])
    seen = vouchers.preview(core.rt.store, c2, u)                                   # was das zweite Handheld sah
    assert _redeem(client, c1, u).status_code == 200
    real = vouchers.preview
    vouchers.preview = lambda st, code, uuid_: seen if code == c2 else real(st, code, uuid_)
    try:
        r = _redeem(client, c2, u)
    finally:
        vouchers.preview = real
    assert r.status_code == 409 and "Bier 5dl" in r.json()["detail"]
    assert _v(client, c2)["state"] == "open"                                         # nichts eingelöst
    n = core.rt.store.scalar("SELECT COUNT(*) FROM order_payments WHERE order_id=? AND payment='voucher'", (oid,))
    assert n == 1
