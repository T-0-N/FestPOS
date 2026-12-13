"""T70: Gästeanzeige – Kopplung pro Handheld, Stand der Bezahlseite, Abfrage der Anzeige (Zugang wie Statusanzeige)."""
from __future__ import annotations

from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture


def test_customer_display(client, shop, monkeypatch):  # noqa: F811
    from app import devices, kunde, main
    st = main.store
    st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
               "VALUES ('XCover 1', 'abc', '2026-01-01T10:00:00', '2036-01-01', 'dev-a')")
    st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
               "VALUES ('XCover 2', 'def', '2026-01-01T10:00:00', '2036-01-01', 'dev-b')")
    pay = {"state": "pay", "title": "Tisch 12", "total": 4000, "due": 4000,
           "items": [{"qty": 2, "name": "Bier 5dl", "amount": 1300}, {"qty": 1, "name": "Alpkäse", "opt": "350 g à 32.00/kg",
                                                                      "amount": 1120}]}
    assert client.post("/api/phone/kunde", json=pay).json() == {"ok": False}          # ohne Zertifikat: nichts
    monkeypatch.setattr(devices, "client_cert", lambda request: {"name": "XCover 1", "serial": "abc", "days_left": 900})
    assert client.get("/api/bootstrap").json()["customer_display"] is False
    assert client.post("/api/phone/kunde", json=pay).json() == {"ok": False}          # nicht gekoppelt
    s = client.get("/api/admin/kunde", auth=AUTH).json()
    assert {d["id"]: d["on"] for d in s["devices"]} == {"dev-a": False, "dev-b": False}
    s = client.put("/api/admin/kunde", auth=AUTH, json={"devices": ["dev-a"]}).json()
    assert [d["id"] for d in s["devices"] if d["on"]] == ["dev-a"]
    assert client.get("/api/bootstrap").json()["customer_display"] is True

    # Anzeige: zuerst Ruhe, mit Logo-Angaben; fremdes oder nicht gekoppeltes Gerät: 404
    v = client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()
    assert v["state"] == "idle" and "logo" in v and v["currency"] == "CHF"
    assert client.get("/api/kunde", params={"g": "dev-b"}, auth=AUTH).status_code == 404
    assert client.get("/api/kunde", params={"g": "dev-x"}, auth=AUTH).status_code == 404
    assert client.post("/api/phone/kunde", json=pay).json() == {"ok": True}
    v = client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()
    assert v["state"] == "pay" and v["due"] == 4000 and v["items"][1]["opt"] == "350 g à 32.00/kg" and v["change"] is None
    client.post("/api/phone/kunde", json={**pay, "given": 5000, "change": 1000})
    assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()["change"] == 1000
    assert client.post("/api/phone/kunde", json={**pay, "state": "other"}).status_code == 422
    assert client.post("/api/phone/kunde", json={**pay, "state": "cart"}).json() == {"ok": True}   # T90: Warenkorb
    assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()["state"] == "cart"
    # alter Stand (Handheld aus): Ruhe
    st.execute("UPDATE customer_display SET at='2026-01-01T10:00:00'")
    assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()["state"] == "idle"
    # ausschalten: Stand gelöscht, Anzeige 404; Protokoll
    client.put("/api/admin/kunde", auth=AUTH, json={"devices": []})
    assert st.scalar("SELECT COUNT(*) FROM customer_display") == 0
    assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).status_code == 404
    log = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "customer_display"]
    assert len(log) == 2
    assert kunde.device_of(st, "abc") is None
