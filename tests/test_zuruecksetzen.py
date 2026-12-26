"""festpos-zuruecksetzen (R113): Konfiguration und Zertifikate auf Werkszustand – mit FESTPOS_TEST_ROOT unter tmp_path,
ohne root. Die Datenbank ist ein nachgebildeter rqlite (Sicherung holen, Geräteliste leeren)."""
from __future__ import annotations

import hashlib
import http.server
import json
import os
import pwd
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

from tests.conftest import free_port

DEPLOY = Path(__file__).resolve().parent.parent / "deploy"
SCRIPT = DEPLOY / "festpos-zuruecksetzen"
pytestmark = pytest.mark.skipif(not shutil.which("openssl") or not shutil.which("curl"), reason="openssl/curl fehlt")

OLD_CONF = """# alte Datei
ADMIN_PASSWORD=Fest-Passwort-2026
CLUSTER_SECRET=bitte-aendern
NET_PREFIX=192.168.55
NET_CIDR=24
VIP=192.168.55.10
NODE_A_IP=192.168.55.11
NODE_B_IP=192.168.55.12
NODE_C_IP=192.168.55.13
TZ=Europe/Zurich
TUNNEL_TOKEN=altes-token-123
PHONE_CERTS=0
"""


class FakeRqlite:
    def __init__(self):
        self.posted: list[str] = []
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):                              # noqa: N802
                body = b"SQLite format 3\0" if self.path == "/db/backup" else b""
                self.send_response(200 if body else 404)
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):                             # noqa: N802
                n = int(self.headers.get("Content-Length") or 0)
                me.posted.append(self.rfile.read(n).decode())
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{"results":[{}]}')
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", free_port()), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"


@pytest.fixture
def pi(tmp_path):
    r = tmp_path / "root"
    user = pwd.getpwuid(os.getuid()).pw_name
    home = r / "home" / user
    for d in ("boot/firmware/festpos-tls", "etc", "root", "work"):
        (r / d).mkdir(parents=True)
    home.mkdir(parents=True)
    root_line = "" if user == "root" else f"root:x:0:0:root:{r}/root:/bin/bash\n"
    (r / "etc/passwd").write_text(f"{root_line}{user}:x:{os.getuid()}:{os.getgid()}::{home}:/bin/bash\n")
    (r / "boot/firmware/festpos.conf").write_text(OLD_CONF)
    (r / "boot/firmware/festpos-tls/server.key").write_text("alter-schluessel\n")
    (tmp_path / "pw").write_text("Kassen-Ordner-2026\n")
    db = FakeRqlite()
    env = {k: v for k, v in os.environ.items() if k not in ("BOOT", "BACKUP")}   # nichts vom Rechner
    env = {**env, "FESTPOS_TEST_ROOT": str(r), "SUDO_USER": user, "WORK": str(r / "work"), "RQLITE": db.url,
           "FESTPOS_CA_PASS_FILE": str(tmp_path / "pw")}
    yield r, home, env, db
    db.srv.shutdown()


def run(env: dict, answer: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT)], env=env, input=answer + "\n", capture_output=True, text=True, timeout=120)


def test_reset_keeps_access_and_network_renews_certs_and_backs_up(pi):
    r, home, env, db = pi
    p = run(env, "JA")
    assert p.returncode == 0, p.stdout + p.stderr
    conf = (r / "boot/firmware/festpos.conf").read_text()
    lines = dict(x.split("=", 1) for x in conf.splitlines() if "=" in x and not x.lstrip().startswith("#"))
    assert lines["ADMIN_PASSWORD"] == "Fest-Passwort-2026" and lines["VIP"] == "192.168.55.10"
    assert lines["TZ"] == "Europe/Zurich"
    assert "altes-token-123" not in conf and lines.get("PHONE_CERTS", "1") != "0"    # Zugang neu (R42)
    # Platzhalter: festgeschrieben aus dem ALTEN server.key – Prüfsummen und Anmeldungen bleiben gültig
    want = hashlib.sha256(b"festpos-cluster-secret\0alter-schluessel\n").hexdigest()
    assert lines["CLUSTER_SECRET"] == f"auto-{want}"
    tls = r / "boot/firmware/festpos-tls"
    assert {f.name for f in tls.iterdir()} == {"ca.crt", "server.crt", "server.key", "device-ca.crt", "device-ca.key"}
    assert (tls / "server.key").read_text() != "alter-schluessel\n"
    assert (home / "festpos-ca/ca.key").exists() and (home / "festpos-ca.crt").exists()
    (backup,) = (r / "root").glob("festpos-backup-*")
    assert (backup / "festpos.conf").read_text() == OLD_CONF
    assert (backup / "boot-festpos-tls/server.key").read_text() == "alter-schluessel\n"
    assert (backup / "datenbank.sqlite").read_bytes().startswith(b"SQLite format 3")
    assert json.loads(db.posted[-1]) == ["DELETE FROM device_certs"]


def test_reset_needs_ja_and_the_old_password(pi):
    r, _home, env, db = pi
    p = run(env, "ja bitte")
    assert p.returncode == 1 and "Abgebrochen" in p.stdout
    assert (r / "boot/firmware/festpos.conf").read_text() == OLD_CONF and not db.posted
    (r / "boot/firmware/festpos.conf").write_text(OLD_CONF.replace("ADMIN_PASSWORD=Fest-Passwort-2026\n", ""))
    p = run(env, "JA")
    assert p.returncode == 1 and "ADMIN_PASSWORD fehlt" in p.stdout
    assert not list((r / "root").glob("festpos-backup-*"))


def test_reset_backs_up_into_the_encrypted_area(pi):
    """Verschlüsselte Daten (T-0-N/FestPOS#3): die Sicherung gehört in den verschlüsselten Bereich, nie auf die Karte."""
    r, _home, env, _db = pi
    (r / "run/festpos-krypt").mkdir(parents=True)
    (r / "run/festpos-krypt/eingehaengt").write_text("")
    p = run(env, "JA")
    assert p.returncode == 0, p.stdout + p.stderr
    assert list((r / "var/lib/festpos").glob("zuruecksetzen-*")) and not list((r / "root").glob("festpos-backup-*"))
