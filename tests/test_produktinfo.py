"""T56/T57: Allergene und Altersgrenze pro Produkt – Verwaltung, CSV-Import und -Export, Aushang, Rechte."""
from __future__ import annotations

from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture
from tests.test_verfahren import _text


def _prods(client):
    return {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}


def test_set_info_and_poster(client, shop):  # noqa: F811
    pid = shop["Bier 5dl"]
    r = client.put(f"/api/admin/products/{pid}/info", auth=AUTH, json={"allergens": ["milk", "gluten"], "min_age": 16})
    assert r.status_code == 200 and r.json() == {"ok": True, "allergens": ["gluten", "milk"], "min_age": 16}
    assert _prods(client)["Bier 5dl"]["allergens"] == "gluten,milk"
    assert client.put(f"/api/admin/products/{shop['Mineral']}/info", auth=AUTH, json={"allergens": []}).status_code == 200
    assert _prods(client)["Mineral"]["allergens"] == "" and _prods(client)["Bratwurst"]["allergens"] is None
    assert client.put(f"/api/admin/products/{pid}/info", auth=AUTH, json={"allergens": ["gold"]}).status_code == 422
    assert client.put(f"/api/admin/products/{pid}/info", auth=AUTH, json={"min_age": 21}).status_code == 422
    assert client.put("/api/admin/products/9999/info", auth=AUTH, json={}).status_code == 404
    assert any(e["action"] == "product_info" for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"])
    pdf = client.get("/api/admin/export/allergene.pdf", auth=AUTH)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    text = _text(pdf.content)
    assert "Bier 5dl: Gluten, Milch · ab 16" in text and "Mineral: keine der 14" in text and "Bratwurst: keine Angabe" in text


def test_csv_roundtrip(client, shop):  # noqa: F811
    csv = "Name;Preis;Allergene;ab_alter\nBier 5dl;6.50;Gluten, Nüsse;18\nMineral;4.00;keine;\nBratwurst;8.00;;\n".encode()
    r = client.post("/api/admin/import/products?commit=true", auth=AUTH, files={"file": ("p.csv", csv)})
    assert r.status_code == 200, r.text
    p = _prods(client)
    assert (p["Bier 5dl"]["allergens"], p["Bier 5dl"]["min_age"]) == ("gluten,nuts", 18)
    assert p["Mineral"]["allergens"] == "" and p["Bratwurst"]["allergens"] is None and p["Mineral"]["min_age"] is None
    out = client.get("/api/admin/export/products.csv", auth=AUTH).content.decode("utf-8-sig")
    head = out.splitlines()[0].split(";")
    assert head[-4:] == ["allergene", "ab_alter", "nach_gewicht", "ean"]
    assert "Gluten, Schalenfrüchte;18" in out and "keine;" in out
    # unverändert wieder einlesen -> keine Änderung
    r = client.post("/api/admin/import/products", auth=AUTH, files={"file": ("p.csv", out.encode())})
    assert r.json()["summary"]["update"] == 0, r.json()
    bad = "Name;Preis;Allergene;ab_alter\nBier 5dl;6.50;Gold;12\n".encode()
    r = client.post("/api/admin/import/products", auth=AUTH, files={"file": ("p.csv", bad)})
    errs = " ".join(x for row in r.json()["rows"] for x in row["errors"])
    assert "Unbekanntes Allergen: Gold" in errs and "Altersgrenze «12»" in errs
    tpl = client.get("/api/admin/import/template.csv", auth=AUTH).content.decode("utf-8-sig")
    assert tpl.splitlines()[0].endswith("allergene;ab_alter;nach_gewicht;ean") and "Gluten;16;" in tpl


def test_rights(client, shop):  # noqa: F811
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Vera", "role": "view", "password": UPW})
    v = _hdr(client, "Vera")
    assert client.put(f"/api/admin/products/{shop['Bier 5dl']}/info", headers=v, json={"min_age": 16}).status_code == 403


def test_none_word_of_each_language():
    """Die Fehlermeldung nennt «aucun», «nessuno», «ingüns» – diese Wörter gelten als «ausdrücklich keine»."""
    from app import produktinfo
    for w in ("keine", "none", "aucun", "Nessuno", "ingüns"):
        assert produktinfo.parse_text(w) == "", w
