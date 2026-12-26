"""Passkeys (WebAuthn) für die Verwaltung – statt des Codes aus der Authenticator-App (S5).

Ein Passkey ersetzt den Code im zweiten Schritt der Anmeldung und beim Bestätigen kritischer Aktionen. Er ist an den
Namen der Seite gebunden und lässt sich darum nicht auf eine nachgemachte Seite «weitergeben» (Phishing). Grundlage
bleibt der zweite Faktor mit Code und Wiederherstellungs-Codes (twofa.py): Passkeys gibt es nur dazu, nicht statt.

Browser erlauben Passkeys nur unter einem Namen, nie unter einer IP-Adresse: die Verwaltung muss über
https://festpos.local:8443 offen sein (steht im Serverzertifikat; den Namen gibt der Pi mit der Adresse für Handhelds
und PC per mDNS bekannt, deploy/festpos-name). Unter der IP zeigt die Verwaltung einen Hinweis.

Geprüft wird ohne Zusatzpaket (cryptography ist dabei): Herkunft (origin), Name (rpId), Challenge (signiert, 2 Minuten
gültig), «Benutzer anwesend» und die Signatur. Gespeichert pro Passkey: Kennung, öffentlicher Schlüssel (DER),
Algorithmus, Zähler, Name, Zeitpunkte (Tabelle passkeys). Bescheinigungen des Herstellers (attestation) werden nicht
verlangt («none») – es zählt nur, dass der Benutzer den Passkey selbst angelegt hat (mit Passwort und Code).
Jede Challenge gilt nur einmal (Tabelle passkey_used, über alle Pi): auch ein Passkey, der nicht zählt (Zähler 0),
lässt sich so nicht ein zweites Mal vorspielen. Löschen ist eine kritische Aktion (frische Bestätigung, auth.py).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import struct
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import i18n, ledger_base as lb
from .core import admin, current_user, db, rt
from .store import StoreError, now_iso

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
CHALLENGE_S = 120
MAX_PER_USER = 10
ALGS = (-7, -8, -257)                     # ES256, EdDSA, RS256
NAME = "FestPOS"


# -- CBOR (nur was WebAuthn braucht) --------------------------------------------------------------------------------
class CborError(ValueError):
    pass


def cbor_decode(data: bytes, pos: int = 0, depth: int = 0) -> tuple[object, int]:
    """Ein CBOR-Element ab pos -> (Wert, nächste Position). Ganzzahlen, Bytes, Text, Listen, Maps, true/false/null."""
    if depth > 16 or pos >= len(data):
        raise CborError("cbor")
    ib = data[pos]
    major, info = ib >> 5, ib & 0x1F
    pos += 1
    if info < 24:
        val = info
    elif info in (24, 25, 26, 27):
        n = 1 << (info - 24)
        if pos + n > len(data):
            raise CborError("cbor")
        val = int.from_bytes(data[pos:pos + n], "big")
        pos += n
    else:
        raise CborError("cbor")                      # unbestimmte Länge: kommt bei WebAuthn nicht vor
    if major == 0:
        return val, pos
    if major == 1:
        return -1 - val, pos
    if major in (2, 3):
        if pos + val > len(data):
            raise CborError("cbor")
        raw = data[pos:pos + val]
        return (raw if major == 2 else raw.decode("utf-8")), pos + val
    if major == 4:
        out = []
        for _ in range(val):
            item, pos = cbor_decode(data, pos, depth + 1)
            out.append(item)
        return out, pos
    if major == 5:
        m: dict = {}
        for _ in range(val):
            k, pos = cbor_decode(data, pos, depth + 1)
            if not isinstance(k, (int, str, bytes)):     # Liste/Map als Schlüssel: kein WebAuthn
                raise CborError("cbor")
            v, pos = cbor_decode(data, pos, depth + 1)
            m[k] = v
        return m, pos
    if major == 7 and info in (20, 21, 22):
        return {20: False, 21: True, 22: None}[info], pos
    raise CborError("cbor")


# -- Schlüssel ----------------------------------------------------------------------------------------------------
def cose_to_der(cose: dict) -> tuple[bytes, int]:
    """COSE-Schlüssel (aus dem Authenticator) -> (öffentlicher Schlüssel als DER, Algorithmus)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
    alg, kty = cose.get(3), cose.get(1)
    if alg == -7 and kty == 2 and cose.get(-1) == 1:
        x, y = cose.get(-2), cose.get(-3)
        if not isinstance(x, bytes) or not isinstance(y, bytes) or len(x) != 32 or len(y) != 32:
            raise ValueError("key")
        key = ec.EllipticCurvePublicNumbers(int.from_bytes(x, "big"), int.from_bytes(y, "big"), ec.SECP256R1()).public_key()
    elif alg == -8 and kty == 1 and cose.get(-1) == 6 and isinstance(cose.get(-2), bytes):
        key = ed25519.Ed25519PublicKey.from_public_bytes(cose[-2])
    elif alg == -257 and kty == 3 and isinstance(cose.get(-1), bytes) and isinstance(cose.get(-2), bytes):
        key = rsa.RSAPublicNumbers(int.from_bytes(cose[-2], "big"), int.from_bytes(cose[-1], "big")).public_key()
    else:
        raise ValueError("alg")
    return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo), int(alg)


def verify_sig(der: bytes, alg: int, sig: bytes, data: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    key = serialization.load_der_public_key(der)
    try:
        if alg == -7:
            key.verify(sig, data, ec.ECDSA(hashes.SHA256()))            # type: ignore[union-attr,call-arg]
        elif alg == -8:
            key.verify(sig, data)                                       # type: ignore[union-attr,call-arg]
        elif alg == -257:
            key.verify(sig, data, padding.PKCS1v15(), hashes.SHA256())  # type: ignore[union-attr,call-arg]
        else:
            return False
    except (InvalidSignature, TypeError, ValueError):
        return False
    return True


# -- Hilfen -------------------------------------------------------------------------------------------------------
def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def unb64u(s: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except (ValueError, TypeError):
        raise HTTPException(422, i18n.t("err.passkey.bad")) from None


def rp_of(request: Request) -> tuple[str, str]:
    """(rpId, origin) dieser Anfrage. Unter einer IP-Adresse gehen Passkeys nicht (Browser): 409 mit Hinweis."""
    host = (request.url.hostname or "").lower()
    try:
        ipaddress.ip_address(host)
        raise HTTPException(409, i18n.t("err.passkey.ip"))
    except ValueError:
        pass
    allowed = {h.strip().lower() for h in os.environ.get("FESTPOS_PASSKEY_HOSTS", "festpos.local,localhost").split(",")}
    if host not in allowed:
        raise HTTPException(409, i18n.t("err.passkey.ip"))
    return host, f"{request.url.scheme}://{request.url.netloc}"


def _key() -> bytes:
    from .core import _session_key
    return hashlib.sha256(b"festpos-passkey\0" + _session_key()).digest()


def challenge_token(uid: int, purpose: str, challenge: bytes) -> str:
    msg = f"{int(time.time()) + CHALLENGE_S}.{int(uid)}.{purpose}.{b64u(challenge)}"
    return msg + "." + hmac.new(_key(), msg.encode(), hashlib.sha256).hexdigest()


def check_token(token: str, uid: int, purpose: str) -> bytes:
    """Challenge aus dem Token (eigene Signatur, gültig, für diesen Benutzer und Zweck) -> Bytes, sonst 409."""
    try:
        exp, tuid, tpurpose, ch, sig = token.split(".")
        ok = hmac.compare_digest(sig, hmac.new(_key(), f"{exp}.{tuid}.{tpurpose}.{ch}".encode(),
                                                 hashlib.sha256).hexdigest())
        if ok and int(exp) >= time.time() and int(tuid) == int(uid) and tpurpose == purpose:
            return unb64u(ch)
    except ValueError:
        pass
    raise HTTPException(409, i18n.t("err.passkey.expired"))


def _client_data(raw_b64: str, kind: str, challenge: bytes, origin: str) -> bytes:
    raw = unb64u(raw_b64)
    try:
        cd = json.loads(raw)
    except ValueError:
        raise HTTPException(422, i18n.t("err.passkey.bad")) from None
    if not isinstance(cd, dict) or cd.get("type") != kind or cd.get("origin") != origin or \
            not hmac.compare_digest(unb64u(str(cd.get("challenge") or "")), challenge):
        raise HTTPException(422, i18n.t("err.passkey.bad"))
    return raw


def _auth_data(ad: bytes, rp_id: str) -> tuple[int, int]:
    """Prüft Name (rpId) und «Benutzer anwesend» -> (Flags, Zähler)."""
    if len(ad) < 37 or not hmac.compare_digest(ad[:32], hashlib.sha256(rp_id.encode()).digest()):
        raise HTTPException(422, i18n.t("err.passkey.bad"))
    flags, count = ad[32], struct.unpack(">I", ad[33:37])[0]
    if not flags & 0x01:                                  # UP: Benutzer anwesend
        raise HTTPException(422, i18n.t("err.passkey.bad"))
    return flags, count


# -- Registrieren ---------------------------------------------------------------------------------------------------
def register(uid: int, name: str, rp_id: str, origin: str, challenge: bytes, client_data: str, attestation: str) -> dict:
    """Neuen Passkey prüfen und speichern -> {id, name}."""
    _client_data(client_data, "webauthn.create", challenge, origin)
    try:
        att, _ = cbor_decode(unb64u(attestation))
    except (CborError, UnicodeDecodeError):
        raise HTTPException(422, i18n.t("err.passkey.bad")) from None
    ad = att.get("authData") if isinstance(att, dict) else None
    if not isinstance(ad, bytes):
        raise HTTPException(422, i18n.t("err.passkey.bad"))
    flags, count = _auth_data(ad, rp_id)
    if not flags & 0x40 or len(ad) < 55:                  # AT: Schlüssel dabei
        raise HTTPException(422, i18n.t("err.passkey.bad"))
    n = struct.unpack(">H", ad[53:55])[0]
    cred = ad[55:55 + n]
    try:
        cose, _ = cbor_decode(ad, 55 + n)
        der, alg = cose_to_der(cose if isinstance(cose, dict) else {})
    except (CborError, ValueError, UnicodeDecodeError):
        raise HTTPException(422, i18n.t("err.passkey.alg")) from None
    if not 16 <= len(cred) <= 1023:
        raise HTTPException(422, i18n.t("err.passkey.bad"))
    if rt.store.scalar("SELECT COUNT(*) FROM passkeys WHERE user_id=?", (uid,)) >= MAX_PER_USER:
        raise HTTPException(409, i18n.t("err.passkey.too_many", count=MAX_PER_USER))
    label = " ".join(name.split())[:40] or i18n.t("admin.passkey.default_name")
    try:
        r = rt.store.execute("INSERT INTO passkeys(user_id, cred_id, public_key, alg, sign_count, name, created_at) "
                             "VALUES (?,?,?,?,?,?,?) RETURNING id",
                             (uid, b64u(cred), base64.b64encode(der).decode(), alg, count, label, now_iso()))
    except Exception as e:  # noqa: BLE001 – doppelt (gleicher Passkey)
        if getattr(e, "is_unique_violation", False) or "UNIQUE" in str(e):
            raise HTTPException(409, i18n.t("err.passkey.exists")) from None
        raise
    return {"id": r.rows[0]["id"], "name": label}


# -- Anmelden / Bestätigen ----------------------------------------------------------------------------------------
def options_for(uid: int) -> dict:
    rows = rt.store.query("SELECT cred_id FROM passkeys WHERE user_id=?", (uid,))
    return {"allow": [r["cred_id"] for r in rows]}


def verify_assertion(uid: int, rp_id: str, origin: str, challenge: bytes, cred_id: str, client_data: str,
                     auth_data: str, signature: str, token: str = "") -> dict:
    """Anmeldung mit einem Passkey dieses Benutzers prüfen; Zähler und «zuletzt benutzt» nachführen -> Passkey."""
    row = rt.store.query_one("SELECT * FROM passkeys WHERE user_id=? AND cred_id=?", (uid, cred_id))
    if not row:
        raise HTTPException(422, i18n.t("err.passkey.unknown"))
    cd = _client_data(client_data, "webauthn.get", challenge, origin)
    ad = unb64u(auth_data)
    _, count = _auth_data(ad, rp_id)
    if not verify_sig(base64.b64decode(row["public_key"]), int(row["alg"]), unb64u(signature),
                      ad + hashlib.sha256(cd).digest()):
        raise HTTPException(422, i18n.t("err.passkey.bad"))
    old = int(row["sign_count"] or 0)
    if (count or old) and count <= old:                   # Zähler darf nur steigen (0 = Passkey zählt nicht)
        raise HTTPException(422, i18n.t("err.passkey.cloned"))
    # Challenge verbrauchen (einmalig, auch bei Zähler 0) und Zähler nachführen – in einem Schreibbefehl
    now = time.time()
    used = hashlib.sha256(token.encode()).hexdigest()
    try:
        res = rt.store.batch([("DELETE FROM passkey_used WHERE expires < ?", (now,)),
                              ("INSERT INTO passkey_used(token, expires) VALUES (?,?)", (used, now + CHALLENGE_S + 60)),
                              ("UPDATE passkeys SET sign_count=?, last_used=? WHERE id=? AND sign_count=?",
                               (count, now_iso(), row["id"], old))], transaction=True)
    except StoreError as e:
        if e.is_unique_violation:                         # diese Challenge wurde schon benutzt
            raise HTTPException(422, i18n.t("err.passkey.cloned")) from None
        raise
    if not res[2].rows_affected:                          # gleichzeitig schon benutzt
        raise HTTPException(422, i18n.t("err.passkey.cloned"))
    return row


# -- Routen: eigene Passkeys ----------------------------------------------------------------------------------------
class RegisterIn(BaseModel):
    token: str = Field(max_length=300)
    name: str = Field(default="", max_length=60)
    password: str = Field(max_length=256)
    code: str = Field(default="", max_length=40)          # Code aus der App (oder Wiederherstellungs-Code)
    client_data: str = Field(max_length=4000)
    attestation: str = Field(max_length=20000)


def _me(request: Request) -> dict:
    u = current_user(request) or {}
    if u.get("emergency") or not u.get("id"):
        raise HTTPException(422, i18n.t("err.totp.emergency"))
    return u


@admin_router.get("/me/passkeys")
async def my_passkeys(request: Request):
    u = _me(request)
    rows = await db(rt.store.query, "SELECT id, name, created_at, last_used FROM passkeys WHERE user_id=? ORDER BY id",
                    (u["id"],))
    try:
        rp_of(request)
        here = True
    except HTTPException:
        here = False
    return {"passkeys": rows, "usable_here": here, "totp_on": bool(u.get("totp_on"))}


@admin_router.post("/me/passkeys/options")
async def register_options(request: Request):
    u = _me(request)
    if not u.get("totp_on"):
        raise HTTPException(409, i18n.t("err.passkey.totp_first"))
    rp_id, _ = rp_of(request)
    ch = secrets.token_bytes(32)
    existing = await db(options_for, u["id"])
    return {"token": challenge_token(u["id"], "create", ch),
            "publicKey": {"challenge": b64u(ch), "rp": {"id": rp_id, "name": NAME},
                          "user": {"id": b64u(f"festpos-{u['id']}".encode()), "name": u["name"], "displayName": u["name"]},
                          "pubKeyCredParams": [{"type": "public-key", "alg": a} for a in ALGS],
                          "timeout": CHALLENGE_S * 1000, "attestation": "none",
                          "authenticatorSelection": {"residentKey": "preferred", "userVerification": "preferred"},
                          "excludeCredentials": [{"type": "public-key", "id": c} for c in existing["allow"]]}}


@admin_router.post("/me/passkeys")
async def register_passkey(p: RegisterIn, request: Request):
    from .core import login_throttle, recheck_name
    from .twofa import _check_password, code_error, verify_code
    u = _me(request)
    rp_id, origin = rp_of(request)
    ch = check_token(p.token, u["id"], "create")
    ip = request.client.host if request.client else "?"
    login_throttle.check(ip)                              # wie beim Bestätigen: Fehlversuche bremsen
    if not await db(_check_password, u, p.password):
        login_throttle.fail(ip, recheck_name(u))
        raise HTTPException(422, i18n.t("err.totp.password"))
    state = await db(verify_code, u["id"], p.code, u["name"])   # Passkey nur mit Passwort UND Code
    if state != "ok":
        login_throttle.fail(ip, recheck_name(u))
        raise code_error(state)
    res = await db(register, u["id"], p.name, rp_id, origin, ch, p.client_data, p.attestation)
    await db(lb.audit, rt.store, u["name"], "passkey_add", name=res["name"])
    return res


@admin_router.delete("/me/passkeys/{pid}")
async def delete_passkey(pid: int, request: Request):
    u = _me(request)
    row = await db(rt.store.query_one, "SELECT name FROM passkeys WHERE id=? AND user_id=?", (pid, u["id"]))
    if not row:
        raise HTTPException(404, i18n.t("err.passkey.unknown"))
    await db(rt.store.batch, [("DELETE FROM passkeys WHERE id=? AND user_id=?", (pid, u["id"])),
                              lb.audit_stmt(u["name"], "passkey_delete", name=row["name"])])
    return {"ok": True}


class AssertIn(BaseModel):
    token: str = Field(max_length=300)
    cred_id: str = Field(max_length=1400)
    client_data: str = Field(max_length=4000)
    auth_data: str = Field(max_length=4000)
    signature: str = Field(max_length=2000)


def assertion_options(uid: int, request: Request, purpose: str) -> dict:
    rp_id, _ = rp_of(request)
    allow = options_for(uid)["allow"]
    if not allow:
        raise HTTPException(409, i18n.t("err.passkey.none"))
    ch = secrets.token_bytes(32)
    return {"token": challenge_token(uid, purpose, ch),
            "publicKey": {"challenge": b64u(ch), "rpId": rp_id, "timeout": CHALLENGE_S * 1000,
                          "userVerification": "preferred",
                          "allowCredentials": [{"type": "public-key", "id": c} for c in allow]}}


def check_assertion(uid: int, request: Request, purpose: str, a: AssertIn) -> dict:
    rp_id, origin = rp_of(request)
    ch = check_token(a.token, uid, purpose)
    return verify_assertion(uid, rp_id, origin, ch, a.cred_id, a.client_data, a.auth_data, a.signature, a.token)


@admin_router.post("/me/confirm/passkey/options")
async def confirm_options(request: Request):
    u = _me(request)
    return await db(assertion_options, u["id"], request, "confirm")
