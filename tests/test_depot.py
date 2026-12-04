"""F2: Depot – optional, pro Produkt, eigene Zeile ohne MWST und ohne Bon, zurück verrechnet oder ausbezahlt."""
from __future__ import annotations

import uuid

from tests.test_api import AUTH
from tests.test_ledger import _storno, shop  # noqa: F401 – Fixture
from tests.test_selfuse import phone  # noqa: F401 – Fixture


def _setup(client, shop):  # noqa: F811
    client.put("/api/admin/settings", auth=AUTH, json={"depot_enabled": True})
    kid = client.post("/api/admin/depot", auth=AUTH, json={"name": "Becher", "cents": 200}).json()["id"]
    assert client.post("/api/admin/depot", auth=AUTH, json={"name": "becher", "cents": 300}).status_code == 409
    assert client.put(f"/api/admin/products/{shop['Bier 5dl']}/depot", auth=AUTH, json={"depot_id": kid}).status_code == 200
    return kid


def _order(client, lines, **kw):
    body = {"client_uuid": str(uuid.uuid4()), "table": "5", "device": "XCover 1", "lines": lines, **kw}
    return client.post("/api/orders", json=body), body["client_uuid"]


def test_off_by_default(client, shop, phone):  # noqa: F811
    kid = client.post("/api/admin/depot", auth=AUTH, json={"name": "Becher", "cents": 200}).json()["id"]
    client.put(f"/api/admin/products/{shop['Bier 5dl']}/depot", auth=AUTH, json={"depot_id": kid})
    assert client.get("/api/bootstrap").json()["depot"] is None
    r, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    assert r.json()["total_cents"] == 1300                                            # ausgeschaltet: kein Depot
    r, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}], depot_back={str(kid): 1})
    assert r.status_code == 422
    assert client.get("/api/nav").json()["extras"] is False


def test_order_with_depot_and_offset(client, shop, phone):  # noqa: F811
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True})
    kid = _setup(client, shop)
    boot = client.get("/api/bootstrap").json()["depot"]
    assert boot == {"kinds": [{"id": kid, "name": "Becher", "cents": 200}], "products": {str(shop["Bier 5dl"]): kid}}
    assert client.get("/api/nav").json()["extras"] is True
    r, u1 = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}, {"product_id": shop["Mineral"], "qty": 1}],
                   client_total=1700 + 400, payment="cash")
    assert r.status_code == 200 and r.json()["total_cents"] == 2100 and not r.json()["warnings"]
    oid = r.json()["order_id"]
    d = client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()
    dep = [i for i in d["items"] if i["name"] == "Depot Becher"]
    assert len(dep) == 1 and dep[0]["qty"] == 2 and dep[0]["price_cents"] == 200 and dep[0]["vat_bp"] is None
    from app import core
    jobs = core.rt.store.query("SELECT * FROM print_jobs WHERE order_id=?", (oid,))
    assert jobs and all(j["printer_id"] for j in jobs)                                 # kein Bon fürs Depot
    # zurück und verrechnet: 3 Becher an einer Bestellung mit 1 Bier
    r, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}], depot_back={str(kid): 3}, payment="cash")
    assert r.status_code == 200 and r.json()["total_cents"] == 650 + 200 - 600
    # mehr zurück als die Bestellung: ablehnen (auszahlen)
    r, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], depot_back={str(kid): 5})
    assert r.status_code == 422 and "auszahlen" in r.json()["detail"]
    # gleiche Kennung, anderes Depot: nicht still die alte Bestellung
    body = {"client_uuid": u1, "table": "5", "device": "XCover 1",
            "lines": [{"product_id": shop["Bier 5dl"], "qty": 2}, {"product_id": shop["Mineral"], "qty": 1}],
            "depot_back": {str(kid): 1}}
    assert client.post("/api/orders", json=body).status_code == 422
    # Auszahlen: 2 Becher, nochmals senden = gleich
    key = uuid.uuid4().hex
    r = client.post("/api/depot/return", json={"key": key, "back": {str(kid): 2}})
    assert r.status_code == 200 and r.json() == {"cents": 400, "duplicate": False}
    assert client.post("/api/depot/return", json={"key": key, "back": {str(kid): 2}}).json()["duplicate"] is True
    assert client.post("/api/depot/return", json={"key": uuid.uuid4().hex, "back": {"999": 1}}).status_code == 422
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["depot"]["out"] == 600 and s["depot"]["back"] == 600 and s["depot"]["paid"] == 400
    assert s["depot"]["saldo"] == -400 and s["depot"]["kinds"] == [{"name": "Becher", "out": 3, "back": 3, "paid": 2,
                                                                     "cents": -400}]
    assert s["net"] == 1700 + 650 and s["gross"] == 2350                               # kein Umsatz
    assert sum(v["gross"] for v in s["by_vat"]) == 2350
    assert all("Depot" not in p["name"] for p in s["by_product"])
    # erwartetes Bargeld: Umsatz + Depot-Saldo (2100 + 250 eingenommen, 400 ausbezahlt)
    c = client.post("/api/admin/closings", auth=AUTH, json={"float_cents": 0, "counted_cents": 1950}).json()
    assert c["expected_cents"] == 1950 and c["difference_cents"] == 0
    assert core.rt.store.scalar("SELECT COUNT(*) FROM depot_returns WHERE closing_id=1") == 1
    from app import accounting
    rows = accounting.journal(core.rt.store, 1, 1)
    bal: dict = {}
    for x in rows:
        bal[x["debit"]] = bal.get(x["debit"], 0) + x["cents"]
        bal[x["credit"]] = bal.get(x["credit"], 0) - x["cents"]
    assert bal["1098"] == 0 and bal["2040"] == 400                                     # Depot: 0 offen, 400 ausbezahlt
    pdf = client.get("/api/admin/closings/1/pdf", auth=AUTH)
    assert pdf.status_code == 200


def test_storno_takes_depot_back(client, shop, phone):  # noqa: F811
    _setup(client, shop)
    r, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}])
    oid = r.json()["order_id"]
    assert _storno(client, oid).status_code == 200
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["depot"]["out"] == 0 and s["depot"]["saldo"] == 0 and s["net"] == 0


def test_qr_and_test_orders_and_admin(client, shop, phone):  # noqa: F811
    kid = _setup(client, shop)
    client.put("/api/admin/settings", auth=AUTH, json={"test_mode": True})
    key = uuid.uuid4().hex
    assert client.post("/api/depot/return", json={"key": key, "back": {str(kid): 1}, "test": True}).status_code == 200
    from app import core
    assert core.rt.store.scalar("SELECT COUNT(*) FROM depot_returns WHERE test=0") == 0
    lst = client.get("/api/admin/depot", auth=AUTH).json()
    assert lst["enabled"] is True and lst["kinds"][0]["products"] == 1
    assert client.put(f"/api/admin/depot/{kid}", auth=AUTH, json={"name": "Becher", "cents": 300, "active": False}).status_code == 200
    assert client.get("/api/bootstrap").json()["depot"] == {"kinds": [], "products": {}}
    r, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}])
    assert r.json()["total_cents"] == 650                                             # Art inaktiv: kein Depot
    assert client.delete(f"/api/admin/depot/{kid}", auth=AUTH).status_code == 200
    assert core.rt.store.scalar("SELECT depot_id FROM products WHERE id=?", (shop["Bier 5dl"],)) is None
    assert client.put(f"/api/admin/products/{shop['Bier 5dl']}/depot", auth=AUTH, json={"depot_id": kid}).status_code == 404
