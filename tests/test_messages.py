"""F6: Mitteilungen der Festleitung an die Handhelds (und an alle auch auf der Statusanzeige)."""
from __future__ import annotations

import pytest

from tests.test_api import AUTH, make_device_ca


@pytest.fixture(autouse=True)
def device_ca(client, tmp_path):
    import app.main as main
    crt, key, _ = make_device_ca(tmp_path)
    main.Config.device_ca, main.Config.device_ca_key = str(crt), str(key)


def _cert(client, name):
    r = client.post("/api/admin/devices/cert", auth=AUTH, json={"name": name})
    assert r.status_code == 200, r.text
    return {**r.json(), "name": name}


def _as_phone(monkeypatch, cert):
    from app import devices
    monkeypatch.setattr(devices, "client_cert", lambda request: {"name": cert["name"], "serial": cert["serial"],
                                                                  "days_left": 900} if cert else None)


def _phone_msgs(client, monkeypatch, cert):
    _as_phone(monkeypatch, cert)
    r = client.get("/api/phone/status", headers={"X-Festpos-Device": "Anna"})
    assert r.status_code == 200, r.text
    return r.json()["messages"]


def test_send_to_all_and_one_seen_and_end(client, monkeypatch):
    a, b = _cert(client, "XCover 1"), _cert(client, "XCover 2")
    r = client.post("/api/admin/messages", auth=AUTH, json={"text": "  Raclette   ist aus ", "minutes": 30})
    assert r.status_code == 200, r.text
    all_id = r.json()["id"]
    one_id = client.post("/api/admin/messages", auth=AUTH, json={"text": "Tisch 12 reklamiert",
                                                                 "target": a["device_id"]}).json()["id"]
    got_a = {m["id"]: m for m in _phone_msgs(client, monkeypatch, a)}
    got_b = {m["id"]: m for m in _phone_msgs(client, monkeypatch, b)}
    assert got_a[all_id]["text"] == "Raclette ist aus" and got_a[all_id]["by"] == "admin" and one_id in got_a
    assert all_id in got_b and one_id not in got_b                                 # nur an XCover 1
    # Statusanzeige: nur die Mitteilung an alle
    status = client.get("/api/status", auth=AUTH).json()
    assert [m["text"] for m in status["messages"]] == ["Raclette ist aus"]
    # «OK» am Handheld -> Verwaltung sieht, wer gelesen hat (zweimal zählt einmal)
    _as_phone(monkeypatch, a)
    for _ in range(2):
        assert client.post(f"/api/phone/messages/{all_id}/seen", headers={"X-Festpos-Device": "Anna"}).status_code == 200
    assert client.post("/api/phone/messages/999/seen").status_code == 404
    listed = {m["id"]: m for m in client.get("/api/admin/messages", auth=AUTH).json()["messages"]}
    assert listed[all_id]["seen"] == ["XCover 1 (Anna)"] and listed[one_id]["target_name"] == "XCover 1"
    # zurückziehen: weg auf Handhelds und Statusanzeige, bleibt in der Liste (nicht aktiv)
    assert client.post(f"/api/admin/messages/{all_id}/end", auth=AUTH).status_code == 200
    assert client.post(f"/api/admin/messages/{all_id}/end", auth=AUTH).status_code == 404
    assert all_id not in {m["id"] for m in _phone_msgs(client, monkeypatch, b)}
    assert client.get("/api/status", auth=AUTH).json()["messages"] == []
    listed = {m["id"]: m for m in client.get("/api/admin/messages", auth=AUTH).json()["messages"]}
    assert listed[all_id]["active"] is False and listed[one_id]["active"] is True
    log = [e["action"] for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"]]
    assert log.count("message") == 2 and "message_end" in log


def test_expiry_validation_and_roles(client, monkeypatch):
    from app import core
    assert client.post("/api/admin/messages", auth=AUTH, json={"text": "   "}).status_code == 422
    assert client.post("/api/admin/messages", auth=AUTH, json={"text": "x", "minutes": 2}).status_code == 422
    mid = client.post("/api/admin/messages", auth=AUTH, json={"text": "Bald vorbei", "minutes": 5}).json()["id"]
    core.rt.store.execute("UPDATE messages SET expires_at='2000-01-01T00:00:00' WHERE id=?", (mid,))
    assert _phone_msgs(client, monkeypatch, None) == []                               # abgelaufen
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Vera", "role": "view", "password": UPW})
    assert client.post("/api/admin/messages", headers=_hdr(client, "Vera"), json={"text": "Hallo"}).status_code == 403
