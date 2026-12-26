"""R76: Herunterfahren, Fully-Befehle, Kiosk-PIN, Fully-Vorlage und Einstellungen fürs Einrichten stehen im Protokoll –
ohne die geheimen Werte."""
from __future__ import annotations

import json

from tests.test_api import AUTH


def _audit(action: str) -> list[dict]:
    from app import core
    return [{**r, "details": json.loads(r["details"])} for r in core.rt.store.query(
        "SELECT actor, details FROM audit_log WHERE action=? ORDER BY id", (action,))]


def test_power_and_cancel_are_audited(client):
    r = client.post("/api/admin/system/power", auth=AUTH, json={"action": "reboot"})
    assert r.status_code == 200, r.text
    a = _audit("system_power")
    assert len(a) == 1 and a[0]["actor"] == "admin" and a[0]["details"]["what"] == "reboot"
    assert client.post("/api/admin/system/power/cancel", auth=AUTH).status_code == 200
    assert _audit("system_power_cancel")[0]["details"] == {"what": "reboot"}


def test_kiosk_pin_template_and_provision_without_secrets(client):
    assert client.put("/api/admin/fully/template/pin", auth=AUTH, json={"pin": "4711"}).status_code == 200
    assert client.put("/api/admin/fully/template/pin", auth=AUTH, json={"pin": "", "clear": True}).status_code == 200
    assert [x["details"] for x in _audit("fully_kiosk_pin")] == [{"cleared": False}, {"cleared": True}]
    body = {"apk_url": "https://example.org/fully-emm.apk", "checksum": "A" * 43, "code": "FFF", "ssid": "FestPOS",
            "security": "WPA", "wifi_password": "WLAN-Geheim", "apk_local": "0", "volume_key": "Lizenz-Geheim"}
    assert client.put("/api/admin/fully/provision", auth=AUTH, json=body).status_code == 200
    a = _audit("fully_provision")
    assert a[0]["details"] == {"wifi_password": True, "volume_key": "set"}
    from app import core
    log = json.dumps(core.rt.store.query("SELECT details FROM audit_log"))
    assert "4711" not in log and "WLAN-Geheim" not in log and "Lizenz-Geheim" not in log
