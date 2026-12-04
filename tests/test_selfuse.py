"""F1: Eigenverbrauch der Helfer – optional, mit oder ohne Kontingent, mit oder ohne MWST."""
from __future__ import annotations

import pytest

from tests.test_api import AUTH, make_device_ca
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture


@pytest.fixture
def phone(client, monkeypatch, tmp_path):
    import app.main as main
    from app import devices
    crt, key, _ = make_device_ca(tmp_path)
    main.Config.device_ca, main.Config.device_ca_key = str(crt), str(key)
    monkeypatch.setattr(devices, "client_cert", lambda request: {"name": "XCover 1", "serial": "abc", "days_left": 900})


def _selfuse(client, uuid, **kw):
    return client.post("/api/orders/selfuse", json={"client_uuid": uuid, **kw})


def test_off_by_default_then_booked_without_cash(client, shop, phone):  # noqa: F811
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True})                 # MWST gilt ab der Bestellung
    oid, uuid = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    assert client.get("/api/bootstrap").json()["extras"] == {"selfuse": False, "selfuse_quota": False, "vouchers": False,
                                                             "depot": False, "menus": False}
    assert _selfuse(client, uuid).status_code == 409                                   # aus
    client.put("/api/admin/settings", auth=AUTH, json={"selfuse_enabled": True})
    assert client.get("/api/bootstrap").json()["extras"]["selfuse"] is True
    r = _selfuse(client, uuid, name="  Anna  ")
    assert r.status_code == 200 and r.json()["name"] == "Anna"
    assert client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()["payment"] == "selfuse"
    _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"]["selfuse"] == 1300 and s["no_cash"] == 1300
    assert s["selfuse"]["count"] == 1 and s["selfuse"]["list"] == [{"name": "Anna", "count": 1, "cents": 1300}]
    assert sum(v["gross"] for v in s["by_vat"]) == 1700                            # mit MWST (Standard)
    c = client.post("/api/admin/closings", auth=AUTH, json={"float_cents": 0, "counted_cents": 400}).json()
    assert c["expected_cents"] == 400 and c["difference_cents"] == 0                 # nur das Mineral ist Bargeld
    from app import accounting, core
    rows = accounting.journal(core.rt.store, 1, 1)
    acc = accounting.accounts(core.rt.store)
    assert any(r["debit"] == acc["selfuse"] and r["cents"] == 1300 for r in rows)


def test_without_vat(client, shop, phone):  # noqa: F811
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True})
    client.put("/api/admin/settings", auth=AUTH, json={"selfuse_enabled": True, "selfuse_vat": False})
    _, uuid = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    assert _selfuse(client, uuid).status_code == 200
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert sum(v["gross"] for v in s["by_vat"]) == 400 and s["net"] == 1700 and s["selfuse"]["vat"] is False
    client.post("/api/admin/closings", auth=AUTH, json={})
    from app import accounting, core
    rows = accounting.journal(core.rt.store, 1, 1)
    assert any(r["cents"] == 1300 and r["vat"] == "" and r["credit"] == accounting.accounts(core.rt.store)["revenue"]
               for r in rows)                                                     # Umsatz ohne MWST
    bal: dict = {}
    for r in rows:
        bal[r["debit"]] = bal.get(r["debit"], 0) + r["cents"]
        bal[r["credit"]] = bal.get(r["credit"], 0) - r["cents"]
    assert bal["1098"] == 0


def test_quota_per_helper_and_day(client, shop, phone):  # noqa: F811
    client.put("/api/admin/settings", auth=AUTH, json={"selfuse_enabled": True, "selfuse_quota": True})
    cats = {c["name"]: c["id"] for c in client.get("/api/admin/categories", auth=AUTH).json()}
    drinks = str(cats["Getränke"])
    r = client.post("/api/admin/helpers", auth=AUTH, json={"name": "Anna Muster", "group": "Service", "quota": {drinks: 3}})
    assert r.status_code == 200
    hid = r.json()["id"]
    assert client.post("/api/admin/helpers", auth=AUTH, json={"name": "anna muster"}).status_code == 409
    _, u1 = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    assert _selfuse(client, u1).status_code == 422                                      # Helfer nötig
    assert _selfuse(client, u1, helper_id=hid).status_code == 200
    h = client.get("/api/phone/helpers").json()["helpers"][0]
    assert h["left"] == [{"category": "Getränke", "left": 1, "of": 3}]
    _, u2 = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    r = _selfuse(client, u2, helper_id=hid)
    assert r.status_code == 409 and "Getränke" in r.json()["detail"]                 # 2 + 2 > 3
    assert client.get("/api/admin/helpers", auth=AUTH).json()["helpers"][0]["used"] == {drinks: 2}
    # anders bezahlt: zählt nicht mehr fürs Kontingent
    client.post("/api/orders/payment", json={"client_uuid": u1, "payment": "cash"})
    assert _selfuse(client, u2, helper_id=hid).status_code == 200
    assert client.get("/api/admin/helpers", auth=AUTH).json()["helpers"][0]["used"] == {drinks: 2}
    assert client.delete(f"/api/admin/helpers/{hid}", auth=AUTH).status_code == 200
    assert client.get("/api/nav").json()["extras"] is True                            # Seite «Helfer & Gutscheine»
