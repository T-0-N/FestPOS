"""R52: Gerätezertifikate an, aber device-ca.crt fehlt – der Pi sperrt das Bestellen statt es jedem Gerät im WLAN zu
erlauben. Die Verwaltung läuft weiter und zeigt den Grund (mit «Nur mit Gerätezertifikat»: gesperrt mit eigener
Meldung, tests/test_admin_cert.py); bewusst ohne Gerätezertifikate geht nur mit PHONE_CERTS=0."""
from __future__ import annotations

import json
import os
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from app import zertifikate
from tests.conftest import free_port

ROOT = Path(__file__).resolve().parent.parent


def _get(port: int, path: str, head: dict | None = None) -> tuple[int, dict]:
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with urllib.request.urlopen(f"https://127.0.0.1:{port}{path}", context=ctx, timeout=3) as r:
            if head is not None:
                head.update(r.headers)
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        if head is not None:
            head.update(e.headers)
        return e.code, json.loads(e.read() or b"{}")


def _serve(tmp_path: Path, phone_certs: str) -> tuple[subprocess.Popen, int, int]:
    certs = zertifikate.make_all("127.0.0.0/24", ["127.0.0.1"])
    for name in ("server.crt", "server.key"):
        (tmp_path / name).write_bytes(certs[name])
    admin, phone = free_port(), free_port()
    env = {**os.environ, "FESTPOS_DB": f"sqlite://{tmp_path}/b.db", "FESTPOS_ADMIN_PASSWORD": "geheim",
           "FESTPOS_STATIC": str(ROOT / "static"), "FESTPOS_NODE": "a", "FESTPOS_PHONE_CERTS": phone_certs,
           "FESTPOS_ADMIN_LISTEN": str(admin), "FESTPOS_PHONE_LISTEN": str(phone),
           "FESTPOS_TLS_CERT": str(tmp_path / "server.crt"), "FESTPOS_TLS_KEY": str(tmp_path / "server.key"),
           "FESTPOS_DEVICE_CA": str(tmp_path / "device-ca.crt")}                     # gibt es nicht
    env.pop("FESTPOS_PHONE_CERTS_MISSING", None)
    proc = subprocess.Popen([sys.executable, "-m", "app.serve"], cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    for _ in range(200):
        try:
            if _get(phone, "/api/health")[0] == 200 and _get(admin, "/api/health")[0] == 200:
                break
        except OSError:
            pass
        assert proc.poll() is None, "app.serve ist abgestürzt"
        time.sleep(0.1)
    return proc, admin, phone


def test_missing_device_ca_blocks_ordering_but_keeps_admin(tmp_path):
    proc, admin, phone = _serve(tmp_path, "1")
    try:
        head: dict = {}
        status, body = _get(phone, "/api/bootstrap", head)
        assert status == 503 and body["error_code"] == "phone_certs_missing"
        assert head.get("x-festpos-blocked") == "phone_certs_missing"         # die App liest das, ohne den Inhalt
        status, body = _get(phone, "/api/catalog")
        assert status == 503 and body["error_code"] == "phone_certs_missing"
        assert _get(phone, "/api/health")[0] == 200                              # Pi bleibt als «lebt» erkennbar
        assert _get(admin, "/api/bootstrap")[0] == 404                           # Verwaltungs-Port: kein Bestellen
    finally:
        proc.terminate()
        proc.wait(10)


def test_phone_certs_off_on_purpose_still_orders(tmp_path):
    proc, admin, phone = _serve(tmp_path, "0")
    try:
        status, body = _get(phone, "/api/bootstrap")
        assert status == 200 and body.get("error_code") is None
    finally:
        proc.terminate()
        proc.wait(10)


def test_overview_names_the_blocked_ordering(monkeypatch):
    from app import core
    monkeypatch.setattr(core.Config, "phone_certs", True)
    monkeypatch.setattr(core.Config, "phone_certs_problem", "Bestellen gesperrt: device-ca.crt fehlt")
    monkeypatch.setattr(core.Config, "phone_certs_missing", True)
    w = core.security_warnings()
    assert "phone_certs_missing" in w and "phone_certs_off" not in w
    monkeypatch.setattr(core.Config, "phone_certs_missing", False)
    monkeypatch.setattr(core.Config, "phone_certs_problem", "")
    assert not {"phone_certs_missing", "phone_certs_off"} & set(core.security_warnings())


def test_node_script_no_longer_opens_the_phone_port():
    """festpos-node.sh setzt bei fehlender device-ca.crt nicht mehr still PHONE_CERTS=0 (das öffnete den Handy-Port)."""
    text = (ROOT / "deploy" / "festpos-node.sh").read_text(encoding="utf-8")
    block = text.split('elif [ "${PHONE_CERTS:-1}" = 1 ]; then', 1)[1].split("\n  fi\n", 1)[0]
    assert "PHONE_CERTS=0\n" not in block.replace("PHONE_CERTS=0 in festpos.conf", "")
    assert "Bestellen gesperrt" in block
    assert 'rm -f "$ETC/tls/device-ca.crt"' in block          # keine alte Kopie aus einem früheren Start
