"""Passkeys (WebAuthn) für die Verwaltung (S5): ein simulierter Authenticator mit eigenem Schlüssel."""
from __future__ import annotations

import base64
import hashlib
import json
import struct

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519

from tests.test_api import AUTH
from tests.test_twofa import PW, _bearer, _code, _login, _setup, ada, clock  # noqa: F401 – Fixtures

BASE = "https://festpos.local:8443"
ORIGIN = BASE


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def cbor(v) -> bytes:
    """Kleiner CBOR-Encoder für den Test (Ganzzahlen, Bytes, Text, Maps)."""
    def head(major: int, n: int) -> bytes:
        if n < 24:
            return bytes([major << 5 | n])
        for info, size in ((24, 1), (25, 2), (26, 4), (27, 8)):
            if n < 1 << (8 * size):
                return bytes([major << 5 | info]) + n.to_bytes(size, "big")
        raise ValueError(n)
    if isinstance(v, bool) or v is None:
        return bytes([0xF5 if v is True else 0xF4 if v is False else 0xF6])
    if isinstance(v, int):
        return head(0, v) if v >= 0 else head(1, -1 - v)
    if isinstance(v, bytes):
        return head(2, len(v)) + v
    if isinstance(v, str):
        b = v.encode()
        return head(3, len(b)) + b
    if isinstance(v, dict):
        return head(5, len(v)) + b"".join(cbor(k) + cbor(x) for k, x in v.items())
    raise TypeError(type(v))


class Authenticator:
    def __init__(self, kind: str = "es256", rp: str = "festpos.local"):
        self.kind, self.rp = kind, rp
        self.key = ec.generate_private_key(ec.SECP256R1()) if kind == "es256" else ed25519.Ed25519PrivateKey.generate()
        self.cred = hashlib.sha256(kind.encode() + bytes(8)).digest()
        self.count = 0

    def cose(self) -> dict:
        pub = self.key.public_key()
        if self.kind == "es256":
            n = pub.public_numbers()
            return {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        from cryptography.hazmat.primitives import serialization
        raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        return {1: 1, 3: -8, -1: 6, -2: raw}

    def _ad(self, flags: int, extra: bytes = b"") -> bytes:
        return hashlib.sha256(self.rp.encode()).digest() + bytes([flags]) + struct.pack(">I", self.count) + extra

    def create(self, opts: dict, origin: str = ORIGIN) -> dict:
        cd = json.dumps({"type": "webauthn.create", "challenge": opts["publicKey"]["challenge"], "origin": origin}).encode()
        att = bytes(16) + struct.pack(">H", len(self.cred)) + self.cred + cbor(self.cose())
        obj = cbor({"fmt": "none", "attStmt": {}, "authData": self._ad(0x41 | 0x04, att)})
        return {"client_data": _b64u(cd), "attestation": _b64u(obj)}

    def get(self, opts: dict, origin: str = ORIGIN, bump: int = 1) -> dict:
        self.count += bump
        cd = json.dumps({"type": "webauthn.get", "challenge": opts["publicKey"]["challenge"], "origin": origin}).encode()
        ad = self._ad(0x05)
        data = ad + hashlib.sha256(cd).digest()
        sig = self.key.sign(data, ec.ECDSA(hashes.SHA256())) if self.kind == "es256" else self.key.sign(data)
        return {"token": opts["token"], "cred_id": _b64u(self.cred), "client_data": _b64u(cd), "auth_data": _b64u(ad),
                "signature": _b64u(sig)}


def _confirmed(client, hdr, secret, clock):  # noqa: F811
    r = client.post(BASE + "/api/admin/me/confirm", headers=hdr, json={"password": PW, "code": _code(secret, clock)})
    assert r.status_code == 200, r.text
    return _bearer(r.json()["token"])


def _register(client, hdr, a: Authenticator, secret, clock, name="Laptop", code=None):  # noqa: F811
    opts = client.post(BASE + "/api/admin/me/passkeys/options", headers=hdr)
    assert opts.status_code == 200, opts.text
    o = opts.json()
    assert o["publicKey"]["rp"]["id"] == "festpos.local" and o["publicKey"]["attestation"] == "none"
    return client.post(BASE + "/api/admin/me/passkeys", headers=hdr,
                       json={"token": o["token"], "name": name, "password": PW,
                             "code": _code(secret, clock) if code is None else code, **a.create(o)})


@pytest.mark.parametrize("kind", ["es256", "ed25519"])
def test_register_login_and_confirm_with_passkey(client, ada, clock, kind):  # noqa: F811
    hdr = _bearer(ada["token"])
    # ohne zweiten Faktor keine Passkeys; unter der IP-Adresse geht es nicht (Browser)
    assert client.post(BASE + "/api/admin/me/passkeys/options", headers=hdr).status_code == 409
    secret, _ = _setup(client, hdr, clock)
    assert client.post("https://192.168.55.10:8443/api/admin/me/passkeys/options", headers=hdr).status_code == 409
    listing = client.get("https://192.168.55.10:8443/api/admin/me/passkeys", headers=hdr).json()
    assert listing["usable_here"] is False and listing["passkeys"] == []
    a = Authenticator(kind)
    assert _register(client, hdr, a, secret, clock, code="").status_code == 422      # Passwort UND Code nötig
    r = _register(client, hdr, a, secret, clock)
    assert r.status_code == 200, r.text
    assert client.get(BASE + "/api/admin/me/passkeys", headers=hdr).json()["passkeys"][0]["name"] == "Laptop"
    assert _register(client, hdr, a, secret, clock).status_code == 409             # derselbe Passkey nochmals

    # Anmeldung: zweiter Schritt mit Passkey statt Code
    step = _login(client, "Ada").json()
    assert step["second_step"] and step["passkey"] is True
    o = client.post(BASE + "/api/admin/login/passkey/options", json={"pending": step["pending"]}).json()
    assert o["publicKey"]["allowCredentials"][0]["id"] == _b64u(a.cred)
    r = client.post(BASE + "/api/admin/login/passkey", json={"pending": step["pending"], **a.get(o)})
    assert r.status_code == 200 and r.json()["token"], r.text
    # dieselbe Antwort nochmals (Zähler steigt nicht) -> abgelehnt
    again = {"pending": step["pending"], **a.get(o, bump=0)}
    assert client.post(BASE + "/api/admin/login/passkey", json=again).status_code == 401
    # andere Seite (Phishing: anderer Name/Herkunft) -> abgelehnt
    o = client.post(BASE + "/api/admin/login/passkey/options", json={"pending": step["pending"]}).json()
    assert client.post(BASE + "/api/admin/login/passkey",
                       json={"pending": step["pending"], **a.get(o, origin="https://festpos-login.example")}).status_code == 401

    # kritische Aktion bestätigen mit Passwort und Passkey
    tok = r.json()["token"]
    h2 = _bearer(tok)
    o = client.post(BASE + "/api/admin/me/confirm/passkey/options", headers=h2).json()
    c = client.post(BASE + "/api/admin/me/confirm", headers=h2, json={"password": PW, "passkey": a.get(o)})
    assert c.status_code == 200, c.text
    o = client.post(BASE + "/api/admin/me/confirm/passkey/options", headers=h2).json()
    assert client.post(BASE + "/api/admin/me/confirm", headers=h2,
                       json={"password": "falsch-falsch", "passkey": a.get(o)}).status_code == 422
    log = [e["action"] for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"]]
    assert "passkey_add" in log


def test_wrong_key_challenge_and_cleanup(client, ada, clock):  # noqa: F811
    hdr = _bearer(ada["token"])
    secret, _ = _setup(client, hdr, clock)
    a, other = Authenticator("es256"), Authenticator("es256")
    other.cred = a.cred                                                               # gleiche Kennung, anderer Schlüssel
    assert _register(client, hdr, a, secret, clock).status_code == 200
    step = _login(client, "Ada").json()
    o = client.post(BASE + "/api/admin/login/passkey/options", json={"pending": step["pending"]}).json()
    assert client.post(BASE + "/api/admin/login/passkey", json={"pending": step["pending"], **other.get(o)}).status_code == 401
    # Challenge eines anderen Zwecks (Bestätigen) gilt nicht für die Anmeldung
    h_conf = _confirmed(client, hdr, secret, clock)
    oc = client.post(BASE + "/api/admin/me/confirm/passkey/options", headers=h_conf).json()
    assert client.post(BASE + "/api/admin/login/passkey", json={"pending": step["pending"], **a.get(oc)}).status_code == 409
    # Registrieren braucht das Passwort
    o = client.post(BASE + "/api/admin/me/passkeys/options", headers=hdr).json()
    b = Authenticator("ed25519")
    assert client.post(BASE + "/api/admin/me/passkeys", headers=hdr,
                       json={"token": o["token"], "password": "falsch-falsch", "code": _code(secret, clock),
                             **b.create(o)}).status_code == 422
    # zweiten Faktor ausschalten: Passkeys weg (Admin muss ihn haben -> Rolle «lead» zum Ausschalten)
    from app import core
    uid = core.rt.store.scalar("SELECT id FROM users WHERE name='Ada'")
    assert core.rt.store.scalar("SELECT COUNT(*) FROM passkeys WHERE user_id=?", (uid,)) == 1
    r = client.put(f"/api/admin/users/{uid}", auth=AUTH, json={"totp_reset": True})
    assert r.status_code == 200, r.text
    assert core.rt.store.scalar("SELECT COUNT(*) FROM passkeys WHERE user_id=?", (uid,)) == 0


def test_cbor_decoder_rejects_garbage():
    from app.passkey import CborError, cbor_decode
    assert cbor_decode(cbor({1: 2, -2: b"x", "a": "b"}))[0] == {1: 2, -2: b"x", "a": "b"}
    for bad in (b"", b"\x5f", b"\x59\xff", bytes([0x81] * 40) + b"\x00"):
        with pytest.raises(CborError):
            cbor_decode(bad)


def test_name_published_only_where_the_vip_is(tmp_path):
    """deploy/festpos-name: «festpos.local» nur auf dem Pi, der die VIP trägt (mDNS-Hosts-Datei von avahi)."""
    import os
    import subprocess
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    env, hosts = tmp_path / "env", tmp_path / "avahi" / "hosts"
    fake = tmp_path / "bin"
    fake.mkdir()
    (fake / "ip").write_text("#!/bin/sh\necho '2: eth0    inet 10.20.0.11/22 brd 10.20.3.255 scope global eth0'\n"
                             "echo '2: eth0    inet 10.20.0.10/22 scope global secondary eth0'\n")
    (fake / "ip").chmod(0o755)
    for vip, want in (("10.20.0.10", "10.20.0.10 festpos.local"), ("10.20.0.1", ""), ("10.20.0.110", "")):
        env.write_text(f'FESTPOS_NODE="a"\nFESTPOS_VIP="{vip}"\nFESTPOS_CLUSTER_SECRET="x"\n')
        r = subprocess.run(["bash", str(root / "deploy" / "festpos-name")], capture_output=True, text=True, timeout=30,
                           env={**os.environ, "PATH": f"{fake}:{os.environ['PATH']}", "FESTPOS_ENV": str(env),
                                "FESTPOS_AVAHI_HOSTS": str(hosts),
                                "FESTPOS_NAME_EINMAL": "1"})
        assert r.returncode == 0, r.stderr
        lines = [x for x in hosts.read_text().splitlines() if not x.startswith("#")]
        assert lines == [want]


def test_challenge_only_once_even_without_counter_and_delete_needs_confirm(client, ada, clock):  # noqa: F811
    """Passkeys, die nicht zählen (Zähler 0, z.B. synchronisierte), lassen sich nicht zweimal vorspielen; Löschen ist
    eine kritische Aktion."""
    hdr = _bearer(ada["token"])
    secret, _ = _setup(client, hdr, clock)
    a = Authenticator("es256")
    a.count = 0
    assert _register(client, hdr, a, secret, clock).status_code == 200
    step = _login(client, "Ada").json()
    o = client.post(BASE + "/api/admin/login/passkey/options", json={"pending": step["pending"]}).json()
    answer = {"pending": step["pending"], **a.get(o, bump=0)}
    assert client.post(BASE + "/api/admin/login/passkey", json=answer).status_code == 200
    assert client.post(BASE + "/api/admin/login/passkey", json=answer).status_code == 401   # dieselbe Antwort nochmals
    pid = client.get(BASE + "/api/admin/me/passkeys", headers=hdr).json()["passkeys"][0]["id"]
    assert client.delete(BASE + f"/api/admin/me/passkeys/{pid}", headers=hdr).status_code == 428
    h_conf = _confirmed(client, hdr, secret, clock)
    assert client.delete(BASE + f"/api/admin/me/passkeys/{pid}", headers=h_conf).status_code == 200


def test_cbor_map_key_must_be_scalar():
    from app.passkey import CborError, cbor_decode
    with pytest.raises(CborError):
        cbor_decode(bytes([0xA1, 0x80, 0x01]))                                         # {[]: 1}
