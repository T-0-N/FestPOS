"""R114: bisher ungetestete Pfade – Verschlüsselung auf einem anderen Pi auslösen (krypt.peer_action), Sicherungs-
Passwort auf einen Bon (password_bon) und die Teile Geräte, Netz, Pi und Hinweis der einfachen Statusanzeige."""
from __future__ import annotations

import asyncio
import io
import json
import threading
import time
import urllib.error

import pytest
from fastapi import HTTPException

from tests.test_api import AUTH


# -- krypt.peer_action --------------------------------------------------------------------------------------------
@pytest.fixture
def peers(client, monkeypatch, tmp_path):
    from app import core, krypt
    monkeypatch.setattr(core.Config, "peers", ["https://192.168.55.11:8443", "https://192.168.55.12:8443"])
    monkeypatch.setattr(core.Config, "cluster_secret", "Geheim-Test-1234")
    ca = tmp_path / "ca.crt"
    ca.write_text("")
    monkeypatch.setattr(core.Config, "cafile", str(ca))
    monkeypatch.setattr(krypt.ssl, "create_default_context", lambda **k: None)
    core.rt.store.execute("INSERT INTO settings(key,value) VALUES ('node_info.b', ?) ON CONFLICT(key) DO UPDATE "
                          "SET value=excluded.value", (json.dumps({"ip": "192.168.55.12"}),))
    return krypt


def test_peer_action_only_to_known_pi_with_secret(peers, monkeypatch):
    sent = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout, context):
        sent.append(req)
        return Resp(b'{"ok": true, "restart": false}')
    monkeypatch.setattr(peers.urllib.request, "urlopen", urlopen)
    assert peers.peer_action("b", "umstellen", "R-123") == {"ok": True, "restart": False}
    req = sent[0]
    assert req.full_url == "https://192.168.55.12:8443/api/internal/krypt"
    assert req.get_header("X-festpos-secret") == "Geheim-Test-1234"
    assert json.loads(req.data) == {"action": "umstellen", "recovery": "R-123"}
    with pytest.raises(HTTPException) as e:                        # unbekannter Pi: kein beliebiges Ziel
        peers.peer_action("c", "umstellen")
    assert e.value.status_code == 503 and not sent[1:]


def test_peer_action_wrong_secret_and_pi_off(peers, monkeypatch):
    def refused(req, timeout, context):
        raise urllib.error.HTTPError(req.full_url, 403, "Forbidden", {}, io.BytesIO(b'{"detail": "falsches Geheimnis"}'))
    monkeypatch.setattr(peers.urllib.request, "urlopen", refused)
    with pytest.raises(HTTPException) as e:
        peers.peer_action("b", "bestaetigen")
    assert e.value.status_code == 403 and e.value.detail == "falsches Geheimnis"

    def off(req, timeout, context):
        raise OSError("Verbindung abgelehnt")
    monkeypatch.setattr(peers.urllib.request, "urlopen", off)
    with pytest.raises(HTTPException) as e:
        peers.peer_action("b", "bestaetigen")
    assert e.value.status_code == 503 and "B" in e.value.detail


def test_peer_action_without_secret_sends_nothing(peers, monkeypatch):
    from app import core
    monkeypatch.setattr(core.Config, "cluster_secret", "")
    monkeypatch.setattr(peers.urllib.request, "urlopen", lambda *a, **k: pytest.fail("darf nichts senden"))
    with pytest.raises(HTTPException) as e:
        peers.peer_action("b", "umstellen")
    assert e.value.status_code == 503


# -- Sicherungs-Passwort auf einen Bon ------------------------------------------------------------------------------
def test_password_bon_direct_audited_and_not_queued(client):
    from app import core
    from tests.fake_printer import FakePrinter
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True).start()
    p = asyncio.run_coroutine_threadsafe(FakePrinter().start(), loop).result()
    try:
        pid = client.post("/api/admin/printers", auth=AUTH, json={"name": "Büro", "host": "127.0.0.1", "port": p.port}).json()["id"]
        url = "/api/admin/backup/password/bon"
        assert client.post(url, json={"printer_id": pid}).status_code == 401                 # nur Admin
        assert client.post(url, auth=AUTH, json={"printer_id": 999}).status_code == 404
        pw = core.rt.store.setting("backup_password")
        assert pw
        jobs = core.rt.store.scalar("SELECT COUNT(*) FROM print_jobs")
        r = client.post(url, auth=AUTH, json={"printer_id": pid})
        assert r.status_code == 200 and r.json() == {"printed": True}
        for _ in range(100):
            if p.bons:
                break
            time.sleep(0.05)
        assert pw in p.bons[0]
        assert core.rt.store.scalar("SELECT COUNT(*) FROM print_jobs") == jobs          # nicht in der Warteschlange
        a = core.rt.store.query("SELECT actor, details FROM audit_log WHERE action='backup_password_bon'")
        assert len(a) == 1 and a[0]["actor"] == "admin" and pw not in a[0]["details"]
    finally:
        asyncio.run_coroutine_threadsafe(p.stop(), loop).result()
        loop.call_soon_threadsafe(loop.stop)


# -- einfache Statusanzeige: Geräte, Netz, Pi, Hinweis -------------------------------------------------------------
def test_status_simple_devices_network_pis_and_notice(client):
    from app import status_simple as ss
    s = {"version": "1.2.3", "event_name": "Fest <b>",
         "devices": [{"name": "Kasse <1>", "online": True, "battery": 8, "charging": False},
                     {"name": "Bar", "online": True, "outbox": 2},
                     {"name": "Einlass", "configured": True, "online": False, "ping": False},
                     {"name": "Küche", "online": True, "mac_alarm": True},
                     {"name": "Kiosk", "online": True, "fully": {"state": "ok", "data": {"kiosk": False}}}],
         "uplink": {"state": "down", "name": "Router <x>"}, "uplink_needed": True,
         "network": [{"name": "Drucker-Switch", "ok": False}, {"name": "AP", "ok": True}],
         "pis": [{"id": "a", "here": True, "reachable": True, "leader": True, "info": {"temp": 82}},
                 {"id": "b", "reachable": False},
                 {"id": "c", "reachable": True, "info": {"svc": {"rqlite": False}, "disk_free": 1, "disk_total": 100}}],
         "cluster": [{"reachable": True, "leader": True}, {"reachable": False}, {"reachable": True}],
         "notice": {"action": "poweroff", "left": 75}}
    html = ss.content(s)
    assert "<b>" not in html.split("</header>")[0].split('class="event">')[1].split("</span>")[0]     # maskiert
    assert "Kasse &lt;1&gt;" in html and "Router &lt;x&gt;" in html and "<1>" not in html
    assert '<span class="lamp bad">Router &lt;x&gt;</span>' in html                    # Router nötig: Problem
    assert '<span class="lamp bad">Drucker-Switch</span>' in html and '<span class="lamp ok">AP</span>' in html
    assert 'class="bat bad">8&nbsp;%' in html                                          # Akku leer, nicht am Laden
    assert html.count('class="lamp bad"') >= 4 and 'class="lamp wait">Bar' in html and 'class="lamp wait">Kiosk' in html
    assert '<div class="notice">' in html and "1:15" in html                            # Hinweis mit Countdown
    head = html.split("</header>")[0]
    assert 'class="bad"' in head                                                        # Probleme im Kopf
    ok = ss.content({"version": "1", "devices": [], "pis": [{"id": "a", "here": True, "reachable": True}],
                     "cluster": [{"reachable": True, "leader": True}]})
    assert '<header class="ok">' in ok and '<div class="notice">' not in ok
