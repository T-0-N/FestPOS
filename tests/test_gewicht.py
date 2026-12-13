"""T68: Verkauf nach Gewicht – Preis pro kg, Gewicht in Gramm pro Position, Betrag auf 5 Rappen gerundet."""
from __future__ import annotations

import uuid

from app.orders import request_hash, weight_price, weight_text
from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture


def test_weight_price_rounding():
    assert weight_price(3200, 350) == 1120                 # 11.20
    assert weight_price(3200, 333) == 1065                 # 10.656 -> 10.65
    assert weight_price(3200, 334) == 1070                 # 10.688 -> 10.70
    assert weight_price(1000, 25) == 25 and weight_price(1000, 1) == 0
    assert weight_price(100, 250) == 25 and weight_price(1000, 2) == 0 and weight_price(1000, 3) == 5   # 2.5 Rp -> 5
    assert weight_text(350) == "350 g" and weight_text(1000) == "1 kg" and weight_text(1250) == "1.25 kg"
    q = {(1, (), "", "", 0): 2}
    assert request_hash("5", q, test=False, no_print=False) == request_hash("5", {(1, (), "", ""): 2}, test=False, no_print=False)
    assert request_hash("5", q, test=False, no_print=False) != \
        request_hash("5", {(1, (), "", "", 350): 2}, test=False, no_print=False)


def _cheese(client):
    cats = client.get("/api/admin/categories", auth=AUTH).json()
    r = client.post("/api/admin/products", auth=AUTH, json={"name": "Alpkäse", "price_cents": 3200,
                                                            "category_id": cats[0]["id"], "by_weight": True})
    assert r.status_code == 200
    return r.json()["id"]


def test_weight_orders(client, shop):  # noqa: F811
    from app import main, print_service as ps
    st = main.store
    pid = _cheese(client)
    prods = {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    assert prods["Alpkäse"]["by_weight"] == 1
    boot = {p["name"]: p for p in client.get("/api/bootstrap").json()["products"]}
    assert boot["Alpkäse"]["by_weight"] == 1 and boot["Bier 5dl"]["by_weight"] == 0
    # ohne «by_weight» im PUT: unverändert (z.B. Schalter «aktiv» in der Liste)
    p = prods["Alpkäse"]
    client.put(f"/api/admin/products/{pid}", auth=AUTH, json={"name": p["name"], "price_cents": 3200,
                                                             "category_id": p["category_id"], "active": True})
    assert st.scalar("SELECT by_weight FROM products WHERE id=?", (pid,)) == 1

    def post(lines, cu=None):
        return client.post("/api/orders", json={"client_uuid": cu or str(uuid.uuid4()), "table": "5", "device": "XCover 1",
                                                "lines": lines, "payment": "cash"})
    # Gewicht fehlt / bei normalem Produkt: abgelehnt
    assert post([{"product_id": pid, "qty": 1}]).status_code == 422
    assert post([{"product_id": shop["Bier 5dl"], "qty": 1, "grams": 300}]).status_code == 422
    assert post([{"product_id": pid, "qty": 1, "grams": 100_001}]).status_code == 422
    cu = str(uuid.uuid4())
    lines = [{"product_id": pid, "qty": 1, "grams": 350}, {"product_id": pid, "qty": 2, "grams": 1250},
             {"product_id": pid, "qty": 1, "grams": 350}, {"product_id": shop["Bier 5dl"], "qty": 1}]
    r = post(lines, cu)
    assert r.status_code == 200, r.text
    j = r.json()
    items = st.query("SELECT name, price_cents, qty, grams, options FROM order_items WHERE order_id=? ORDER BY line_no",
                     (j["order_id"],))
    cheese = [i for i in items if i["name"] == "Alpkäse"]
    assert sorted((i["grams"], i["qty"], i["price_cents"]) for i in cheese) == [(350, 2, 1120), (1250, 2, 4000)]
    assert {i["options"] for i in cheese} == {"350 g à 32.00/kg", "1.25 kg à 32.00/kg"}
    beer = next(i for i in items if i["name"] == "Bier 5dl")
    assert j["total_cents"] == 2 * 1120 + 2 * 4000 + beer["price_cents"]
    assert post(lines, cu).json()["order_id"] == j["order_id"]                          # Wiederholung: dieselbe
    assert post([{**lines[0], "grams": 351}, *lines[1:]], cu).status_code != 200           # anderer Inhalt: abgelehnt
    # Bon zeigt Gewicht und Preis pro kg; Prüfsumme gültig
    job = st.query_one("SELECT * FROM print_jobs WHERE order_id=? AND kind IN ('table','single')", (j["order_id"],))
    bon = ps.render_job(st, job, ps.load_printers(st)).decode("cp858", "replace")
    assert "350 g à 32.00/kg" in bon
    cid = client.post("/api/admin/closings", auth=AUTH, json={}).json()["id"]
    assert client.get(f"/api/admin/closings/{cid}/verify", auth=AUTH).json()["ok"] is True
    csv = client.get(f"/api/admin/closings/{cid}/csv", auth=AUTH).content.decode("utf-8-sig")
    assert "1.25 kg à 32.00/kg" in csv
    # QR-Bestellung zeigt keine Produkte nach Gewicht; CSV-Export und -Import kennen die Spalte
    text = client.get("/api/admin/export/products.csv", auth=AUTH).content.decode("utf-8-sig").splitlines()
    assert text[0].endswith(";nach_gewicht;ean") and any(x.startswith("Alpkäse;32.00") and x.endswith(";ja;") for x in text)


def test_weight_csv_import(client, shop):  # noqa: F811
    from app import main
    csv = "Name;Preis;nach_gewicht\nBergkäse;36.00;ja\nBier 5dl;6.50;nein\n".encode()
    r = client.post("/api/admin/import/products?commit=true", auth=AUTH, files={"file": ("p.csv", csv)})
    assert r.status_code == 200, r.text
    rows = {r["name"]: r for r in main.store.query("SELECT name, by_weight FROM products")}
    assert rows["Bergkäse"]["by_weight"] == 1 and rows["Bier 5dl"]["by_weight"] == 0
    csv = "Name;Preis;nach_gewicht\nBergkäse;36.00;\n".encode()                          # leer = nein
    r = client.post("/api/admin/import/products", auth=AUTH, files={"file": ("p.csv", csv)}).json()
    assert r["rows"][0]["changes"]["by_weight"][:2] == [True, False]
