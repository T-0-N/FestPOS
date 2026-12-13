"""T53: Hilfe für die MWST-Abrechnung – Periode aus Tagesabschlüssen, effektiv oder Saldosteuersatz, Rechte."""
from __future__ import annotations

from datetime import date, timedelta

from tests.test_api import AUTH
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture

TODAY = date.today().isoformat()


def _rep(client, **q):
    q = {"von": TODAY, "bis": TODAY, **q}
    r = client.get("/api/admin/vat/report", auth=AUTH, params=q)
    assert r.status_code == 200, r.text
    return r


def test_effective_and_saldo(client, shop):  # noqa: F811
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": "CHE-116.281.710 MWST"})
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], payment="cash")       # 13.00
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}], payment="card")      # 8.00
    r = _rep(client).json()
    assert r["closings"] == [] and r["open_orders"] == 2 and r["rows"] == []           # noch nicht abgeschlossen
    cid = client.post("/api/admin/closings", auth=AUTH, json={}).json()["id"]
    r = _rep(client).json()
    assert r["closings"] == [cid] and r["open_orders"] == 0 and r["method"] == "effective"
    assert r["rows"] == [{"code": "normal", "bp": 810, "gross": 2100, "vat": 157, "net": 1943, "ziffer": "303",
                          "extra": 0, "saldo_bp": None, "saldo_tax": None}]
    assert r["total"] == 2100 and r["without_vat"] == 0 and r["tax_effective"] == 157 and r["tax_saldo"] is None
    assert r["saldo_missing"] == ["normal"]
    # Saldosteuersatz einstellen (nur Admin, Protokoll)
    c = client.put("/api/admin/vat/report", auth=AUTH, json={"method": "saldo", "saldo": {"normal": 510, "x": 5}})
    assert c.status_code == 200 and c.json() == {"method": "saldo", "saldo": {"normal": 510}}
    r = _rep(client).json()
    assert r["method"] == "saldo" and r["rows"][0]["saldo_tax"] == 107 and r["tax_saldo"] == 107   # 21.00 × 5.1 %
    assert _rep(client, method="effective").json()["method"] == "effective"
    csv = _rep(client, fmt="csv")
    assert f"festpos-mwst-{TODAY}_{TODAY}.csv" in csv.headers["content-disposition"]
    text = csv.content.decode("utf-8-sig")
    assert "Ohne Gewähr" in text and "21.00" in text and "1.07" in text
    old = (date.today() - timedelta(days=100)).isoformat()
    assert _rep(client, von=old, bis=old).json()["closings"] == []
    assert any(e["action"] == "vat_report" for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"])


def test_dates_and_rights(client):
    for von, bis in (("x", TODAY), (TODAY, "2000-01-01"), ("2020-01-01", "2026-12-31")):
        assert client.get("/api/admin/vat/report", auth=AUTH, params={"von": von, "bis": bis}).status_code == 422
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    lead = _hdr(client, "Lea")
    assert client.get("/api/admin/vat/report", headers=lead, params={"von": TODAY, "bis": TODAY}).status_code == 200
    assert client.put("/api/admin/vat/report", headers=lead, json={"method": "saldo"}).status_code == 403


def test_extra_revenue_and_input_tax(client, shop):  # noqa: F811
    """T53: Umsätze ausserhalb FestPOS (Satz am Ende der Periode) und Vorsteuer – nur in der Berechnung, nicht gespeichert."""
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True})
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], payment="cash")       # 13.00 normal
    client.post("/api/admin/closings", auth=AUTH, json={})
    r = _rep(client, extra="normal:108100,reduced:10260", vorsteuer=2000, method="effective").json()
    rows = {x["code"]: x for x in r["rows"]}
    assert rows["normal"]["gross"] == 1300 + 108100 and rows["normal"]["extra"] == 108100
    assert rows["reduced"]["gross"] == 10260 and rows["reduced"]["bp"] == 260 and rows["reduced"]["vat"] == 260
    assert r["extra_total"] == 118360 and r["total"] == 1300 + 118360 and r["vorsteuer"] == 2000
    assert r["tax_due"] == r["tax_effective"] - 2000
    assert _rep(client, extra="normal:100", vorsteuer=500, method="saldo").json()["vorsteuer"] == 0   # nur effektiv
    text = _rep(client, extra="normal:108100", vorsteuer=2000, method="effective", fmt="csv").content.decode("utf-8-sig")
    assert "davon_ausserhalb_festpos;1081.00" in text and "vorsteuer;20.00" in text
    for bad in ("gold:100", "normal:-5", "normal:abc"):
        assert client.get("/api/admin/vat/report", auth=AUTH,
                          params={"von": TODAY, "bis": TODAY, "extra": bad}).status_code == 422
    assert client.get("/api/admin/settings", auth=AUTH).json().get("vat_report") in (None, "")   # nichts gespeichert
