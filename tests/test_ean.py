"""T67: Strichcode pro Produkt – Format und Prüfziffer, eindeutig, Verwaltung, CSV, Bestell-App (bootstrap)."""
from __future__ import annotations

import pytest

from app import ean
from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture


def test_clean_and_check_digit():
    assert ean.clean("7610000123451") == "7610000123451"
    assert ean.clean(" 7 610000 123451 ") == "7610000123451"
    assert ean.clean("") is None and ean.clean(None) is None
    assert ean.clean("96385074") == "96385074"                   # EAN-8
    assert ean.clean("036000291452") == "036000291452"           # UPC-A
    for bad in ("7610000123452", "12345", "76100001234x1"):
        with pytest.raises(ValueError):
            ean.clean(bad)


def test_ean_admin_bootstrap_and_csv(client, shop):  # noqa: F811
    prods = {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    beer, mineral = prods["Bier 5dl"], prods["Mineral"]
    body = {k: beer[k] for k in ("name", "price_cents", "category_id", "printer_id", "active", "sort")}
    r = client.put(f"/api/admin/products/{beer['id']}", auth=AUTH, json={**body, "ean": "7610000123452"})
    assert r.status_code == 422 and "Prüfziffer" in r.json()["detail"]
    assert client.put(f"/api/admin/products/{beer['id']}", auth=AUTH, json={**body, "ean": "7610000123451"}).status_code == 200
    body2 = {k: mineral[k] for k in ("name", "price_cents", "category_id", "printer_id", "active", "sort")}
    r = client.put(f"/api/admin/products/{mineral['id']}", auth=AUTH, json={**body2, "ean": "7610000123451"})
    assert r.status_code == 409 and "Bier 5dl" in r.json()["detail"]
    # ohne «ean» im PUT: unverändert; "" löscht
    assert client.put(f"/api/admin/products/{beer['id']}", auth=AUTH, json=body).status_code == 200
    boot = {p["name"]: p for p in client.get("/api/bootstrap").json()["products"]}
    assert boot["Bier 5dl"]["ean"] == "7610000123451" and boot["Mineral"]["ean"] is None
    text = client.get("/api/admin/export/products.csv", auth=AUTH).content.decode("utf-8-sig").splitlines()
    assert text[0].endswith(";ean") and any(x.startswith("Bier 5dl;") and x.endswith(";7610000123451") for x in text)
    # CSV: doppelt in der Datei oder bei einem anderen Produkt -> Fehler; Prüfziffer falsch -> Fehler
    csv = "Name;Preis;EAN\nMineral;4.00;7610000123451\nKaffee;3.50;96385074\nTee;3.00;96385075\n".encode()
    r = client.post("/api/admin/import/products", auth=AUTH, files={"file": ("p.csv", csv)}).json()
    errs = {x["name"]: x["errors"] for x in r["rows"]}
    assert "Bier 5dl" in errs["Mineral"][0] and not errs["Kaffee"] and "Prüfziffer" in errs["Tee"][0]
    csv = "Name;Preis;EAN\nBier 5dl;6.50;\nMineral;4.00;7610000123451\n".encode()     # umhängen: zuerst leeren
    r = client.post("/api/admin/import/products", auth=AUTH, files={"file": ("p.csv", csv)}).json()
    assert any("Bier 5dl" in e for e in r["rows"][1]["errors"])
    csv = "Name;Preis;EAN\nBier 5dl;6.50;\n".encode()
    assert client.post("/api/admin/import/products?commit=true", auth=AUTH, files={"file": ("p.csv", csv)}).status_code == 200
    csv = "Name;Preis;EAN\nMineral;4.00;7610000123451\nKaffee neu;3.50;96385074\n".encode()
    assert client.post("/api/admin/import/products?commit=true", auth=AUTH, files={"file": ("p.csv", csv)}).status_code == 200
    boot = {p["name"]: p for p in client.get("/api/bootstrap").json()["products"]}
    assert boot["Mineral"]["ean"] == "7610000123451" and boot["Kaffee neu"]["ean"] == "96385074"
    assert boot["Bier 5dl"]["ean"] is None
