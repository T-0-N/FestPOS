"""T62: Preislisten-Vorlagen (Vorschau ohne Fehler, Drucker der Anlage eingesetzt) und Karte «Erster Anlass»."""
from __future__ import annotations

from app import einstieg
from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture


def test_templates_import_clean(client, shop):  # noqa: F811
    printers = [p["name"] for p in client.get("/api/admin/printers", auth=AUTH).json()]
    for key in einstieg.TEMPLATES:
        csv = client.get(f"/api/admin/import/vorlage/{key}.csv", auth=AUTH)
        assert csv.status_code == 200 and "{bar}" not in csv.text and printers[0] in csv.text
        r = client.post(f"/api/admin/import/products?vorlage={key}", auth=AUTH).json()
        assert r["summary"]["ok"] and not r["summary"]["error"], (key, r)
        assert r["summary"]["new"] + r["summary"]["update"] == next(x["count"] for x in einstieg.template_list() if x["key"] == key)
    assert client.get("/api/admin/import/vorlage/fremd.csv", auth=AUTH).status_code == 404
    assert client.post("/api/admin/import/products?vorlage=fremd", auth=AUTH).status_code == 404
    assert client.post("/api/admin/import/products", auth=AUTH).status_code == 422
    r = client.post("/api/admin/import/products?vorlage=bar&commit=true", auth=AUTH).json()
    assert r["committed"]
    from app.core import rt
    p = rt.store.query_one("SELECT p.min_age, p.options, c.name AS cat FROM products p JOIN categories c ON c.id=p.category_id "
                           "WHERE p.name='Longdrink'")
    assert p["min_age"] == 18 and p["cat"] == "Drinks" and "Tonic" in p["options"]


def test_first_steps(client, shop):  # noqa: F811
    d = client.get("/api/admin/first-steps", auth=AUTH).json()
    st = {s["key"]: s["done"] for s in d["steps"]}
    assert d["show"] and st["printers"] and st["prices"] and not st["closing"] and not st["notice"]
    assert {t["key"] for t in d["templates"]} == set(einstieg.TEMPLATES)
    client.post("/api/admin/notice/ack", auth=AUTH)
    assert next(s for s in client.get("/api/admin/first-steps", auth=AUTH).json()["steps"] if s["key"] == "notice")["done"]
    assert client.post("/api/admin/first-steps/hide", auth=AUTH, json={}).status_code == 200
    assert client.get("/api/admin/first-steps", auth=AUTH).json()["show"] is False
