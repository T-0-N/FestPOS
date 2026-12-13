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


def test_phone_sends_rights_targets_and_sender(client, monkeypatch):
    """T91: Mitteilung vom Handheld. Ohne persönliche Anmeldung nur mit der Gerätefunktion «Mitteilungen senden»; mit
    Anmeldung die gewählten Rollen (Standard Festleitung). Ziel: alle oder ein anderes Handheld; das sendende bekommt
    die eigene nicht; beim Empfang und in der Verwaltung steht, wer von welchem Handheld gesendet hat."""
    a, b, c = _cert(client, "XCover 1"), _cert(client, "XCover 2"), _cert(client, "XCover 3")
    body = {"text": "Raclette ist aus", "minutes": 15}
    _as_phone(monkeypatch, a)
    assert client.get("/api/phone/status").json()["msg_send"] is False
    assert client.post("/api/phone/messages", json=body).status_code == 403
    assert client.get("/api/phone/messages/targets").status_code == 403
    r = client.put(f"/api/admin/devices/functions/{a['device_id']}", auth=AUTH, json={"order": "table", "messages": True})
    assert r.status_code == 200, r.text
    assert client.get("/api/phone/status").json()["msg_send"] is True
    assert [p["name"] for p in client.get("/api/phone/messages/targets").json()["phones"]] == ["XCover 2", "XCover 3"]
    all_id = client.post("/api/phone/messages", json=body).json()["id"]
    one_id = client.post("/api/phone/messages", json={**body, "text": "Tisch 4 wartet", "target": b["device_id"]}).json()["id"]
    assert client.post("/api/phone/messages", json={**body, "target": a["device_id"]}).status_code == 422   # sich selbst
    assert client.post("/api/phone/messages", json={**body, "target": "dev-x"}).status_code == 422
    assert client.post("/api/phone/messages", json={**body, "text": "   "}).status_code == 422
    got_b = {m["id"]: m for m in _phone_msgs(client, monkeypatch, b)}
    assert got_b[all_id]["from"] == "XCover 1" and got_b[all_id]["by"] == "" and one_id in got_b
    assert one_id not in {m["id"] for m in _phone_msgs(client, monkeypatch, c)}
    assert all_id not in {m["id"] for m in _phone_msgs(client, monkeypatch, a)}        # die eigene nicht
    assert [m["text"] for m in client.get("/api/status", auth=AUTH).json()["messages"]] == ["Raclette ist aus"]
    listed = {m["id"]: m for m in client.get("/api/admin/messages", auth=AUTH).json()["messages"]}
    assert listed[all_id]["from_device"] == "XCover 1" and listed[one_id]["target_name"] == "XCover 2"
    log = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "message"]
    assert len(log) == 2 and log[0]["actor"] == "XCover 1"

    # persönliche Anmeldung: die Gerätefunktion zählt nicht mehr, sondern die Rolle (Standard Festleitung)
    assert client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True, "staff_hours": 12,
                                                             "staff_pin_len": 4}).status_code == 200
    ids = {}
    for name, short, role, pin in (("Lea", "LEA", "lead", "2580"), ("Anna", "AN", "service", "4826")):
        r = client.post("/api/admin/staff", auth=AUTH, json={"name": name, "short": short, "role": role, "pin": pin})
        assert r.status_code == 200, r.text
        ids[name] = (r.json()["id"], pin)
    _as_phone(monkeypatch, a)
    assert client.get("/api/phone/status").json()["msg_send"] is False              # niemand angemeldet
    tok = {n: client.post("/api/phone/staff/login", json={"id": sid, "pin": pin}).json()["token"] for n, (sid, pin) in ids.items()}
    assert client.get("/api/phone/status", headers={"X-Festpos-Staff": tok["Lea"]}).json()["msg_send"] is True
    assert client.get("/api/phone/status", headers={"X-Festpos-Staff": tok["Anna"]}).json()["msg_send"] is False
    assert client.post("/api/phone/messages", json=body, headers={"X-Festpos-Staff": tok["Anna"]}).status_code == 403
    r = client.put("/api/admin/settings", auth=AUTH, json={"msg_roles": ["service", "lead", "chef"]})
    assert r.status_code == 200, r.text
    assert client.get("/api/admin/settings", auth=AUTH).json()["msg_roles"] == '["lead", "service"]'
    mid = client.post("/api/phone/messages", json={**body, "text": "Kasse 2 braucht Münz"},
                      headers={"X-Festpos-Staff": tok["Anna"]}).json()["id"]
    got = {m["id"]: m for m in _phone_msgs(client, monkeypatch, b)}
    assert (got[mid]["by"], got[mid]["role"], got[mid]["from"]) == ("Anna", "service", "XCover 1")

    # mit Anmeldung zählt nur die Rolle: Gerätefunktion aus, Festleitung sendet trotzdem
    r = client.put(f"/api/admin/devices/functions/{a['device_id']}", auth=AUTH, json={"order": "table", "messages": False})
    assert r.status_code == 200, r.text
    _as_phone(monkeypatch, a)
    assert client.get("/api/phone/status", headers={"X-Festpos-Staff": tok["Lea"]}).json()["msg_send"] is True
    assert client.post("/api/phone/messages", json={**body, "text": "Pause"},
                       headers={"X-Festpos-Staff": tok["Lea"]}).status_code == 200

    # Ziele: nur Handhelds mit gültigem Zertifikat (abgelaufen zählt nicht)
    from app import main
    main.store.execute("UPDATE device_certs SET expires_at='2020-01-01' WHERE device_id=?", (c["device_id"],))
    phones = client.get("/api/phone/messages/targets", headers={"X-Festpos-Staff": tok["Lea"]}).json()["phones"]
    assert [p["name"] for p in phones] == ["XCover 2"]
