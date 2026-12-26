"""Persönliche Anmeldung: Aktionen, die es nur mit Verbindung gibt, verlangen einen gültigen Ausweis (Review 2026-12,
R7, Entscheid: teilweise). Ohne ihn galt das Handheld als «Bedienung» ohne Namen – ein veränderter Client hätte so
an offenen Tischen, an der Ticketkasse oder beim Depot ohne Namen arbeiten können. Bestellung, Zahlung und Trinkgeld
aus dem Ausgang bleiben ohne Ausweis möglich (sonst blieben sie nach dem Abmelden hängen)."""
from __future__ import annotations

from tests.test_api import AUTH
from tests.test_staff import H, _add, _login, _order, on  # noqa: F401

ONLINE = ("/api/tabs", "/api/tabs/1/pay", "/api/tabs/1/close", "/api/orders/storno", "/api/orders/receipt",
          "/api/orders/invoice", "/api/orders/selfuse", "/api/depot/return", "/api/tickets/sell",
          "/api/tickets/check", "/api/phone/payrexx", "/api/phone/products/1/soldout", "/api/phone/kunde")
QUEUED = ("/api/orders/payment", "/api/orders/tip", "/api/orders/status", "/api/orders/payments")


def test_online_actions_need_valid_pass(on):  # noqa: F811
    sid = _add(on, "Anna", "AM")
    tok = _login(on, sid)["token"]
    for path in ONLINE:
        r = on.post(path, json={})
        assert r.status_code == 401 and r.json()["detail"]["code"] == "staff_login", (path, r.text)
        assert on.post(path, json={}, headers={H: "kaputt"}).status_code == 401, path      # ungültiger Ausweis
        assert on.post(path, json={}, headers={H: tok}).status_code != 401, path
    for path in QUEUED:                                                # Ausgang: ohne Ausweis wie bisher
        assert on.post(path, json={}).status_code != 401, path
    assert on.get("/api/tabs").status_code != 401                       # lesen: nicht betroffen
    assert _order(on).status_code == 200                               # Bestellung aus dem Ausgang ohne Ausweis
    # gesperrt: der Ausweis gilt nicht mehr
    assert on.put(f"/api/admin/staff/{sid}", auth=AUTH, json={"action": "block"}).status_code == 200
    assert on.post("/api/tabs", json={}, headers={H: tok}).status_code == 401
    # persönliche Anmeldung aus: nichts verlangt
    assert on.put("/api/admin/settings", auth=AUTH, json={"staff_login": False}).status_code == 200
    assert on.post("/api/tabs", json={}).status_code != 401


def test_without_personal_login_nothing_changes(client):
    for path in ONLINE:
        assert client.post(path, json={}).status_code != 401, path
