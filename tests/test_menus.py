"""Menüs aus Bestandteilen (optional): Auswahl als Pflicht-Option, Bestandteile mit Preis 0 an ihre Station, Umsatz und
MWST auf dem Menü, Restmenge bei den Bestandteilen, Storno nimmt die Bestandteile mit."""
from __future__ import annotations

import uuid

from tests.test_api import AUTH
from tests.test_ledger import _storno, shop  # noqa: F401 – Fixture
from tests.test_selfuse import phone  # noqa: F401 – Fixture


def _menu(client, shop):  # noqa: F811
    cats = client.get("/api/admin/categories", auth=AUTH).json()
    r = client.post("/api/admin/products", auth=AUTH, json={"name": "Menü Wurst & Getränk", "price_cents": 1100,
                                                             "category_id": cats[0]["id"]})
    mid = r.json()["id"]
    client.put(f"/api/admin/products/{mid}/options", auth=AUTH, json={"groups": [{"name": "Senf", "choices": ["mit Senf", "ohne Senf"]}]})
    body = {"parts": [{"pid": shop["Bratwurst"], "qty": 1}],
            "choices": [{"name": "Getränk", "pids": [shop["Bier 5dl"], shop["Mineral"]], "qty": 1}]}
    r = client.put(f"/api/admin/products/{mid}/menu", auth=AUTH, json=body)
    assert r.status_code == 200, r.text
    assert r.json()["options"]["groups"][1:] == [{"name": "Getränk", "choices": ["Bier 5dl", "Mineral"], "required": True,
                                              "multi": False}]
    return mid


def _order(client, lines):
    body = {"client_uuid": str(uuid.uuid4()), "table": "5", "device": "XCover 1", "lines": lines}
    r = client.post("/api/orders", json=body)
    assert r.status_code == 200, r.text
    return r.json()


def test_menu_order_bons_revenue_stock(client, shop, phone):  # noqa: F811
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True})
    mid = _menu(client, shop)
    assert client.get("/api/bootstrap").json()["menus"] is None                       # ausgeschaltet
    client.put("/api/admin/settings", auth=AUTH, json={"menus_enabled": True})
    assert client.get("/api/bootstrap").json()["menus"] == [mid]
    assert client.get("/api/nav").json()["menus"] is True
    client.put(f"/api/admin/products/{shop['Bratwurst']}/stock", auth=AUTH, json={"stock": 5})
    r = _order(client, [{"product_id": mid, "qty": 2, "options": ["Mineral", "ohne Senf"]}])
    assert r["total_cents"] == 2200 and not r["warnings"]
    from app import core
    by = {i["name"]: i for i in core.rt.store.query("SELECT * FROM order_items WHERE order_id=?", (r["order_id"],))}
    assert by["Menü Wurst & Getränk"]["price_cents"] == 1100 and by["Menü Wurst & Getränk"]["printer_id"] is None
    assert by["Bratwurst"]["qty"] == 2 and by["Bratwurst"]["price_cents"] == 0
    assert by["Bratwurst"]["options"] == "ohne Senf, (Menü Wurst & Getränk)"
    assert by["Mineral"]["qty"] == 2 and by["Mineral"]["options"] == "(Menü Wurst & Getränk)"
    assert by["Bratwurst"]["menu_line"] == by["Menü Wurst & Getränk"]["line_no"]
    stations = {j["station_id"] for j in core.rt.store.query("SELECT * FROM print_jobs WHERE order_id=?", (r["order_id"],))}
    assert stations == {by["Bratwurst"]["printer_id"], by["Mineral"]["printer_id"]}
    assert core.rt.store.scalar("SELECT stock FROM products WHERE id=?", (shop["Bratwurst"],)) == 3
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["net"] == 2200 and sum(v["gross"] for v in s["by_vat"]) == 2200
    # zu wenig Bratwurst für 4 Menüs: abgelehnt, nichts angelegt
    body = {"client_uuid": str(uuid.uuid4()), "table": "5", "lines": [{"product_id": mid, "qty": 4, "options": ["Bier 5dl"]}]}
    assert client.post("/api/orders", json=body).status_code == 422
    # Storno des Menüs nimmt die Bestandteile mit
    assert _storno(client, r["order_id"], {1: 1}).status_code == 200
    gone = {x["item_id"]: x["qty"] for x in core.rt.store.query(
        "SELECT ci.item_id, ci.qty FROM cancellation_items ci JOIN order_items i ON i.id=ci.item_id WHERE i.order_id=?",
        (r["order_id"],))}
    assert gone == {by["Menü Wurst & Getränk"]["id"]: 1, by["Bratwurst"]["id"]: 1, by["Mineral"]["id"]: 1}


def test_menu_admin_rules(client, shop, phone):  # noqa: F811
    mid = _menu(client, shop)
    assert client.put(f"/api/admin/products/{mid}/menu", auth=AUTH,
                      json={"parts": [{"pid": mid}]}).status_code == 422                 # sich selbst
    assert client.put(f"/api/admin/products/{shop['Mineral']}/menu", auth=AUTH,
                      json={"parts": [{"pid": mid}]}).status_code == 422                 # verschachtelt
    assert client.put(f"/api/admin/products/{shop['Mineral']}/menu", auth=AUTH,
                      json={"parts": [{"pid": 9999}]}).status_code == 422
    lst = client.get("/api/admin/menus", auth=AUTH).json()
    assert lst["menus"][0]["id"] == mid and lst["menus"][0]["menu"]["choices"][0]["name"] == "Getränk"
    # kein Menü mehr: Auswahl-Option verschwindet, eigene Optionen bleiben
    r = client.put(f"/api/admin/products/{mid}/menu", auth=AUTH, json={"parts": [], "choices": []})
    assert r.json()["menu"] is None and [g["name"] for g in r.json()["options"]["groups"]] == ["Senf"]
    assert client.get("/api/admin/menus", auth=AUTH).json()["menus"] == []


def test_component_renamed_deleted_or_missing(client, shop, phone):  # noqa: F811
    client.put("/api/admin/settings", auth=AUTH, json={"menus_enabled": True})
    mid = _menu(client, shop)
    prods = {p["id"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    m = prods[shop["Mineral"]]
    # umbenannt: die Auswahl des Menüs heisst mit
    r = client.put(f"/api/admin/products/{m['id']}", auth=AUTH, json={"name": "Mineralwasser", "price_cents": m["price_cents"],
                   "category_id": m["category_id"], "printer_id": m["printer_id"], "single_ticket": False, "active": True})
    assert r.status_code == 200, r.text
    opts = client.get("/api/admin/products", auth=AUTH).json()
    g = next(p for p in opts if p["id"] == mid)["options"]["groups"]
    assert ["Bier 5dl", "Mineralwasser"] in [x["choices"] for x in g]
    r = _order(client, [{"product_id": mid, "qty": 1, "options": ["Mineralwasser"]}])
    assert not r["warnings"]
    # Bestandteil eines Menüs löschen: abgelehnt
    assert client.delete(f"/api/admin/products/{shop['Bratwurst']}", auth=AUTH).status_code == 409
    # Auswahl, die es nicht (mehr) gibt (z.B. altes Handy): angenommen, aber gemeldet und im Protokoll
    r = _order(client, [{"product_id": mid, "qty": 1, "options": ["Mineral"]}])
    assert any("Getränk" in w for w in r["warnings"])
    acts = [e["action"] for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"]]
    assert "menu_missing" in acts
