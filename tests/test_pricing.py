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


@pytest.mark.parametrize("base,pct,want", [(350, 15, 300), (450, 10, 405), (330, 15, 280), (650, 50, 325),
                                           (550, 25, 415), (5, 90, 0), (1000, 100, 0), (123, 0, 123), (3, 1, 3), (123, 10, 110)])
def test_percent_rounds_to_five_rappen(base, pct, want):
    """Prozent-Rabatt im 5-Rappen-Raster, halbe aufwärts: 3.50 −15 % = 2.975 -> 3.00 (nicht 2.98)."""
    from app import pricing
    rule = {"id": 1, "product_id": 1, "category_id": None, "kind": "percent", "value": pct}
    assert pricing.price_of({"id": 1, "price_cents": base, "category_id": None}, [rule])[0] == want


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
    assert in_cat and all(menu[n]["price"] == (full[n] * 50 + 250) // 500 * 5 for n in in_cat)


def test_offline_order_gets_the_price_of_its_capture_time(client, shop, monkeypatch):  # noqa: F811
    """R25: Eine ohne Netz aufgenommene Bestellung, die erst nach der Happy Hour ankommt, bekommt den Preis zur Zeit
    der Aufnahme (höchstens 2 h zurück); eine sofort gesendete wie bisher den Preis zur Uhr des Pi."""
    import time
    import uuid
    from datetime import timedelta

    from app import orders
    bier = shop["Bier 5dl"]
    now = datetime.now()
    start = (now - timedelta(minutes=50)).strftime("%H:%M")
    end = (now - timedelta(minutes=10)).strftime("%H:%M")          # kurz nach Mitternacht: «Bis» vor «Von», alle Tage
    client.post("/api/admin/price-rules", auth=AUTH, json={"name": "HH", "product_id": bier, "days": "1234567",
                                                           "start": start, "end": end, "kind": "price", "value": 400})

    def order(ms_ago, skew_ms=0, sent=True):
        """ms_ago: so lange vor dem Senden aufgenommen; skew_ms: so viel geht die Uhr des Handys falsch."""
        now_ms = int(time.time() * 1000) + skew_ms
        body = {"client_uuid": str(uuid.uuid4()), "table": "5", "lines": [{"product_id": bier, "qty": 1}],
                "client_at": now_ms - ms_ago}
        if sent:
            body["client_sent"] = now_ms
        r = client.post("/api/orders", json=body)
        assert r.status_code == 200, r.text
        return r.json()["total_cents"]
    assert order(30 * 60 * 1000) == 400                                   # vor 30 min aufgenommen: Happy Hour
    assert order(30 * 60 * 1000, skew_ms=-7200 * 1000) == 400             # auch mit einer Handy-Uhr 2 h falsch
    assert order(0) == 650                                                # jetzt: Normalpreis
    assert order(0, skew_ms=-30 * 60 * 1000) == 650                       # Uhr 30 min zurück, gleich gesendet
    assert order(30 * 60 * 1000, sent=False) == 650                       # ältere App ohne client_sent: Uhr des Pi
    assert order(3 * 3600 * 1000) == 650                                  # zu alt: Uhr des Pi
    t0 = 1_767_261_600_000                                                # beliebiger Zeitpunkt (ms)
    now = datetime(2026, 1, 1, 10, 30).astimezone()
    assert orders.price_time(t0, t0 + 30_000, now) is None                # gleich gesendet
    assert orders.price_time(t0, t0 + 30 * 60_000, now) == datetime(2026, 1, 1, 10, 0)
    assert orders.price_time(t0, t0 - 60_000, now) is None                # Senden vor der Aufnahme: unplausibel
    assert orders.price_time(t0, None, now) is None and orders.price_time(None, t0, now) is None
    assert orders.price_time(0, 10 ** 18, now) is None and orders.price_time(10 ** 18, 0, now) is None   # kein 500
