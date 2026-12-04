"""F7: Zeitpreise / Happy Hour – Regeln nach Tag und Uhrzeit, Preis beim Bestellen, Preisliste der Handhelds."""
from __future__ import annotations

from datetime import datetime

import pytest

from tests.test_api import AUTH
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture

SUN_18 = datetime(2026, 6, 14, 18, 30)          # Sonntag
MON_01 = datetime(2026, 6, 15, 1, 0)            # Montag nach Mitternacht


@pytest.mark.parametrize("rule,now,want", [
    ({"days": "7", "start": "17:00", "end": "19:00"}, SUN_18, True),
    ({"days": "6", "start": "17:00", "end": "19:00"}, SUN_18, False),
    ({"days": "7", "start": "18:30", "end": "19:00"}, SUN_18, True),           # Beginn zählt
    ({"days": "7", "start": "17:00", "end": "18:30"}, SUN_18, False),          # Ende nicht mehr
    ({"days": "7", "start": "22:00", "end": "02:00"}, MON_01, True),           # über Mitternacht: Tag des Beginns
    ({"days": "1", "start": "22:00", "end": "02:00"}, MON_01, False),
    ({"days": "1", "start": "00:00", "end": "00:00"}, MON_01, True),           # ganzer Tag
])
def test_matches(rule, now, want):
    from app import pricing
    assert pricing.matches({**rule, "active": 1}, now) is want
    assert pricing.matches({**rule, "active": 0}, now) is False


def test_product_before_category_and_cheapest():
    from app import pricing
    p = {"id": 1, "price_cents": 650, "category_id": 3}
    cat = {"id": 1, "product_id": None, "category_id": 3, "kind": "percent", "value": 50}
    own = {"id": 2, "product_id": 1, "category_id": None, "kind": "price", "value": 500}
    own2 = {"id": 3, "product_id": 1, "category_id": None, "kind": "price", "value": 450}
    assert pricing.price_of(p, [cat]) == (325, cat)
    assert pricing.price_of(p, [cat, own]) == (500, own)                     # Produkt vor Kategorie
    assert pricing.price_of(p, [own, own2]) == (450, own2)                   # die günstigste
    assert pricing.price_of(p, []) == (650, None)


def test_order_bootstrap_guest_and_admin(client, shop, monkeypatch):  # noqa: F811
    from app import pricing
    bier = shop["Bier 5dl"]
    r = client.post("/api/admin/price-rules", auth=AUTH, json={"name": "Happy Hour", "product_id": bier, "days": "7",
                                                               "start": "17:00", "end": "19:00", "kind": "price", "value": 400})
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    real = pricing.active_now
    monkeypatch.setattr(pricing, "active_now", lambda store, now=None: real(store, now or SUN_18))
    boot = {p["name"]: p for p in client.get("/api/bootstrap").json()["products"]}
    assert boot["Bier 5dl"]["price_cents"] == 400 and boot["Bier 5dl"]["base_price_cents"] == 650
    assert boot["Bier 5dl"]["promo"] == "Happy Hour" and boot["Mineral"]["promo"] is None
    oid, _ = _order(client, [{"product_id": bier, "qty": 2}])
    assert client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()["total_cents"] == 800
    assert client.get("/api/phone/status").json()["prices"] != ""                 # Handhelds laden neu
    rules = client.get("/api/admin/price-rules", auth=AUTH).json()["rules"]
    assert rules[0]["now"] is True and rules[0]["name"] == "Happy Hour"
    # ausserhalb der Zeit: normaler Preis
    monkeypatch.setattr(pricing, "active_now", lambda store, now=None: real(store, datetime(2026, 6, 14, 20, 0)))
    oid2, _ = _order(client, [{"product_id": bier, "qty": 1}])
    assert client.get(f"/api/admin/orders/{oid2}", auth=AUTH).json()["total_cents"] == 650
    assert client.get("/api/phone/status").json()["prices"] == ""
    # Prüfungen der Verwaltung
    bad = [{"product_id": bier, "category_id": 1}, {"days": "8", "product_id": bier}, {"start": "25:00", "product_id": bier},
           {"kind": "percent", "value": 0, "product_id": bier}]
    for b in bad:
        assert client.post("/api/admin/price-rules", auth=AUTH, json={"value": 100, **b}).status_code == 422, b
    assert client.put(f"/api/admin/price-rules/{rid}", auth=AUTH, json={"product_id": bier, "kind": "percent", "value": 10,
                                                                        "active": False}).status_code == 200
    assert client.delete(f"/api/admin/price-rules/{rid}", auth=AUTH).status_code == 200
    assert client.delete(f"/api/admin/price-rules/{rid}", auth=AUTH).status_code == 404
    log = [e["action"] for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"]]
    assert log.count("price_rule") == 3


def test_guest_menu_uses_time_price(client, shop, monkeypatch):  # noqa: F811
    from app import gast, pricing
    client.post("/api/admin/price-rules", auth=AUTH, json={"category_id": client.get("/api/admin/categories", auth=AUTH).json()[0]["id"],
                                                           "kind": "percent", "value": 50})
    monkeypatch.setattr(gast, "_check_table", lambda table, sig: table)
    real = pricing.active_now
    monkeypatch.setattr(pricing, "active_now", lambda store, now=None: real(store, SUN_18))
    menu = {p["name"]: p for p in gast.menu("5", "x")["products"]}
    full = {p["name"]: p["price_cents"] for p in client.get("/api/admin/products", auth=AUTH).json()}
    first_cat = client.get("/api/admin/categories", auth=AUTH).json()[0]["id"]
    in_cat = [p["name"] for p in client.get("/api/admin/products", auth=AUTH).json() if p["category_id"] == first_cat]
    assert in_cat and all(menu[n]["price"] == round(full[n] / 2) for n in in_cat)
