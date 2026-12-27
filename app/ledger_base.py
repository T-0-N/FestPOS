"""Grundlagen des Kassenbuchs, ohne Web-Teil (auch von orders.py benutzt): Prüfsummen, MWST, Protokoll.

Prüfsumme: Jede Bestellung und jede Stornierung bekommt beim Anlegen eine Prüfsumme über ihren Inhalt
(HMAC-SHA256 mit einem Schlüssel aus CLUSTER_SECRET – liegt auf den Pi, nicht in der Datenbank). Wer nachträglich
in der Datenbank Beträge oder Mengen ändert, fällt beim Tagesabschluss auf. Der Abschluss selbst wird mit dem
vorherigen verkettet (HMAC) und sichert so den ganzen Zeitraum.
Grenze (Review 2026-11, D1): Seit T8 steht CLUSTER_SECRET verschlüsselt in jeder Sicherung und unverschlüsselt im Kartenpaket –
ein Admin kann es also erhalten. Die Prüfsummen schützen vor Änderungen an der Datenbank durch alle anderen (auch
Festleitung, eingespielte fremde Daten), nicht vor dem Admin selbst; FestPOS ist keine zertifizierte Kasse.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from datetime import date

from .store import Store, Stmt, now_iso

PAYMENTS = ("cash", "card", "twint", "other", "payrexx", "selfuse", "voucher", "invoice")   # payrexx: über Payrexx (T13);
# selfuse: Eigenverbrauch der Helfer (app/selfuse.py), voucher: Gutschein (app/vouchers.py) – beide kein Geld in der Kasse;
# invoice: auf Rechnung (app/rechnung.py, T58) – offener Posten, kein Geld in der Kasse
PAYMENT_MODES = ("off", "optional", "required")
VAT_CODES = ("normal", "reduced", "lodging")
DEVICE_ROLES = ("service", "storno", "lead", "status")   # lead = Festleitung: Storno + Ausverkauft
# status = «Nur Statusanzeige»: das Handheld zeigt nur die Statusanzeige und darf nicht bestellen
STORNO_ROLES = ("storno", "lead")
REASONS = ("wrong", "unpaid", "complaint", "other")


# -- Prüfsummen -----------------------------------------------------------------------------------------
def _key() -> bytes:
    from .core import Config                      # spät: core lädt die Konfiguration
    return hashlib.sha256(b"festpos-ledger\0" + (Config.cluster_secret or "festpos-dev").encode()).digest()


def key_id() -> str:
    """Kennung des Schlüssels (nicht geheim): zeigt, ob eine Prüfsumme mit dem heutigen Schlüssel prüfbar ist."""
    return hashlib.sha256(b"id\0" + _key()).hexdigest()[:8]


# -- T50: Signatur der Abschlüsse (Ed25519) ------------------------------------------------------------------
# Der Schlüssel folgt aus demselben Geheimnis wie die Prüfsummen: auf allen Pi gleich, nirgends gespeichert. Den
# öffentlichen Schlüssel bekommt die Revisionsstelle; damit prüft sie jeden Abschluss ohne Pi (tools/archiv.py).
SIG_KIND = "festpos-closing-v1"
SIG_KIND_V2 = "festpos-closing-v2"     # zusätzlich Wechselgeld und Kartenbeträge (die Kasse rechnet damit)
SIG_V2 = "v2:"                         # Vorsatz der Signatur: so weiss die Prüfung, welches Format galt
SIGN_FROM = "sign_from"                # Einstellung: erster signierter Abschluss – danach fehlt keine Signatur


def sign_epoch() -> int:
    """T60: Schlüssel-Epoche – jede Übergabe an einen anderen Betreiber zählt sie hoch, damit jeder Betreiber einen
    eigenen öffentlichen Schlüssel hat (die Prüfsummen der Kette bleiben, siehe app/uebergabe.py)."""
    try:
        from .core import rt
    except ImportError:                                  # Werkzeuge ohne App: Epoche 0
        return 0
    if rt.store is None:                                 # ohne Datenbank (Werkzeuge, Tests ohne Store): Epoche 0
        return 0
    # Lesefehler nicht verschlucken: sonst würde ein Abschluss mit dem Schlüssel der Epoche 0 signiert
    return max(0, int(rt.store.setting("sign_epoch", "0") or 0))


def _sign_key(epoch: int | None = None):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    n = sign_epoch() if epoch is None else epoch
    extra = f"\0epoch{n}".encode() if n else b""        # Epoche 0: derselbe Schlüssel wie vor T60
    return Ed25519PrivateKey.from_private_bytes(hashlib.sha256(b"festpos-sign\0" + _key() + extra).digest())


def public_key(epoch: int | None = None) -> bytes:
    """Öffentlicher Prüfschlüssel der aktuellen (oder der genannten) Epoche."""
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    return _sign_key(epoch).public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)


def fingerprint(pub: bytes | None = None) -> str:
    """Fingerabdruck des öffentlichen Schlüssels zum Vergleichen auf Papier: 4 Gruppen à 4 Zeichen."""
    h = hashlib.sha256(pub if pub is not None else public_key()).hexdigest()[:16].upper()
    return " ".join(h[i:i + 4] for i in range(0, 16, 4))


HEAD_V1 = ("id", "created_at", "period_from", "period_to", "first_order", "last_order", "orders", "gross_cents",
           "storno_cents", "net_cents", "counted_cents", "expected_cents", "difference_cents")
HEAD_V2 = HEAD_V1 + ("float_cents", "card_cents", "twint_cents", "other_cents")


def closing_message(rec: dict, summary_json: str, csv_bytes: bytes, prev_sig: str | None, version: int = 2) -> bytes:
    """Was signiert wird: Kopf des Abschlusses, SHA-256 von Auswertung und Bestell-CSV, Signatur des vorherigen
    (Kette). Ohne Geheimnis nachrechenbar – tools/archiv.py macht dasselbe. Version 2 (Signatur «v2:…») nimmt
    Wechselgeld und Kartenbeträge in den Kopf; ältere Abschlüsse bleiben mit Version 1 prüfbar."""
    head = {k: rec.get(k) for k in (HEAD_V2 if version >= 2 else HEAD_V1)}
    return canon({"kind": SIG_KIND_V2 if version >= 2 else SIG_KIND, "head": head,
                  "summary": hashlib.sha256(summary_json.encode()).hexdigest(),
                  "csv": hashlib.sha256(csv_bytes).hexdigest(), "prev": prev_sig})


def sig_version(sig: str | None) -> int:
    return 2 if (sig or "").startswith(SIG_V2) else 1


def sign_closing(rec: dict, summary_json: str, csv_bytes: bytes, prev_sig: str | None) -> str:
    import base64
    return SIG_V2 + base64.b64encode(_sign_key().sign(closing_message(rec, summary_json, csv_bytes, prev_sig))).decode()


def check_sig(pub: bytes, msg: bytes, sig: str | None) -> str:
    """ok | bad | none (Abschluss vor T50). msg im Format, das sig_version(sig) nennt."""
    if not sig:
        return "none"
    import base64
    import binascii

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    try:
        raw = sig.removeprefix(SIG_V2)
        Ed25519PublicKey.from_public_bytes(pub).verify(base64.b64decode(raw, validate=True), msg)
        return "ok"
    except (InvalidSignature, ValueError, binascii.Error):
        return "bad"


def check_closing_sig(pub: bytes, rec: dict, summary_json: str, csv_bytes: bytes, prev_sig: str | None,
                      signed_from: int | None = None, signed_before: bool = False) -> str:
    """Signatur eines Abschlusses -> ok | bad | none. Ohne Signatur nur «none», wenn er vor dem ersten signierten
    liegt (signed_from) und keiner davor signiert ist – sonst wurde sie entfernt: «bad»."""
    sig = rec.get("sig")
    if not sig:
        late = signed_before or (signed_from is not None and int(rec["id"]) >= signed_from)
        return "bad" if late else "none"
    return check_sig(pub, closing_message(rec, summary_json, csv_bytes, prev_sig, sig_version(sig)), sig)


def check_sigs(pub: bytes, closings: list[dict], csv_of, prev_sig: str | None = None,
               signed_from: int | None = None) -> dict[int, str]:
    """Signaturen einer lückenlosen Folge von Abschlüssen prüfen -> {Nummer: ok | bad | none}. csv_of(abschluss)
    liefert die Bestell-CSV (Bytes); prev_sig = Signatur des Abschlusses vor dem ersten; signed_from = Nummer des
    ersten signierten Abschlusses (falls bekannt)."""
    import zlib
    out: dict[int, str] = {}
    signed = bool(prev_sig)
    for c in sorted(closings, key=lambda x: int(x["id"])):
        try:
            out[int(c["id"])] = check_closing_sig(pub, c, c["summary"], csv_of(c), prev_sig, signed_from, signed)
        except (KeyError, TypeError, ValueError, OSError, EOFError, zlib.error):   # CSV beschädigt
            out[int(c["id"])] = "bad"
        prev_sig = c.get("sig")
        signed = signed or bool(prev_sig)
    return out


def unpack_csv(text: str) -> bytes:
    """Bestell-CSV eines Abschlusses aus der Datenbank (base64(gzip))."""
    import base64
    import gzip
    return gzip.decompress(base64.b64decode(text))


def canon(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()


def _mac(body: dict) -> str:
    return f"{key_id()}:{hmac.new(_key(), canon(body), hashlib.sha256).hexdigest()}"


def keyed_hash(data: bytes) -> str:
    """«Schlüssel-Kennung:HMAC» über beliebige Bytes (Kette der Tagesabschlüsse)."""
    return f"{key_id()}:{hmac.new(_key(), data, hashlib.sha256).hexdigest()}"


# Tisch zum Anzeigen (Monitor, Bons, Listen): Bestellungen eines offenen Tisches folgen ihm beim Wechseln und Zusammenlegen
# (app/tabs.py move). orders.table_label bleibt, wie bestellt wurde – es steht in der Prüfsumme der Bestellung.
TABLE_SQL = "COALESCE((SELECT mt.table_label FROM tabs mt WHERE mt.id=o.tab_id), o.table_label)"


def order_body(order: dict, items: list[dict]) -> dict:
    body = {"uuid": order["client_uuid"], "at": order["created_at"], "table": order["table_label"],
            "device": order.get("device"), "test": int(bool(order.get("test"))), "total": order["total_cents"],
            "items": [[i.get("line_no"), i["name"], i["price_cents"], i["qty"], i.get("options"), i.get("note"),
                       i.get("delivery"), i.get("vat_bp")]
                      for i in sorted(items, key=lambda x: (x.get("line_no") or 0, x["name"]))]}
    if order.get("device_cert"):            # erst ab 2026.10.10-21 – ältere Prüfsummen bleiben gültig
        body["cert"] = order["device_cert"]
    if order.get("takeaway"):               # T52: nur bei Mitnehmen – ältere Prüfsummen bleiben gültig
        body["takeaway"] = 1
    return body


def order_digest(order: dict, items: list[dict]) -> str:
    return _mac(order_body(order, items))


def cancel_body(c: dict, lines: list[dict]) -> dict:
    """lines: [{"line_no", "qty", "amount_cents"}] – Positionen der Bestellung, nicht die Datenbank-Nummern."""
    return {"uuid": c["client_uuid"], "order": c["order_uuid"], "at": c["created_at"], "reason": c["reason"],
            "by": c.get("by_user") or c.get("by_device"), "amount": c["amount_cents"],
            "lines": sorted([[x["line_no"], x["qty"], x["amount_cents"]] for x in lines])}


def cancel_digest(c: dict, lines: list[dict]) -> str:
    return _mac(cancel_body(c, lines))


RECEIPT_DIGEST_V = 2                       # T41: Version der Prüfsumme neuer Quittungen


def receipt_body(r: dict) -> dict:
    """Quittung: Nummer, Anfrage, Bestellung, Zeit, Person (Einzeln), Betrag, Positionen [line_no, Name, Preis, Menge,
    MWST-Satz]. lines und data dürfen schon gelesen (Liste/dict) oder noch JSON-Text sein.
    Version 2 (T41, digest_v=2): zusätzlich alles, was gedruckt wird – der ganze Inhalt von data (Empfänger, Zahlart,
    MWST-Nummer, Veranstaltung, Kopf- und Fusszeilen, Gestaltung …) und pro Position Optionen, MWST-Code und Betrag.
    Alte Quittungen (digest_v leer) prüfen weiter mit Version 1. Eine Fälschung der Version nützt nichts: die
    gespeicherte Prüfsumme passt dann nicht mehr."""
    lines = r["lines"] if isinstance(r["lines"], list) else json.loads(r["lines"] or "[]")
    body = {"no": r.get("no"), "req": r["request_id"], "order": r["order_uuid"], "at": r["created_at"],
            "part": r.get("part"), "total": r["total_cents"], "test": int(bool(r.get("test"))),
            # offener Tisch: Positionen aus mehreren Bestellungen – die Bestellung gehört dann mit in die Prüfsumme
            "lines": sorted([[x["line_no"], x["name"], x["price"], x["qty"], x.get("vat_bp")]
                             + ([x["order_uuid"]] if x.get("order_uuid") else []) for x in lines])}
    if int(r.get("digest_v") or 1) < 2:
        return body
    data = r.get("data")
    data = json.loads(data or "{}") if isinstance(data, str) else (data or {})
    body["v"] = 2
    body["data"] = data
    body["lines"] = sorted(([x["line_no"], x["name"], x["price"], x["qty"], x.get("vat_bp"), x.get("vat_code"),
                             x.get("options") or "", x.get("amount")]
                            + ([x["order_uuid"], x.get("order_no")] if x.get("order_uuid") else []) for x in lines),
                           key=lambda v: json.dumps(v, ensure_ascii=False))
    return body


def receipt_digest(r: dict) -> str:
    return _mac(receipt_body(r))


def correction_body(c: dict) -> dict:
    """T45: Korrektur früherer Tage (Rückerstattung einer schon abgeschlossenen Bestellung)."""
    vat = c.get("vat")
    vat = json.loads(vat or "[]") if isinstance(vat, str) else (vat or [])
    return {"key": c["key"], "kind": c["kind"], "order": c["order_id"], "amount": c["amount_cents"],
            "goods": c["goods_cents"], "tip": c["tip_cents"], "vat": vat, "at": c["created_at"], "why": c.get("why")}


def correction_digest(c: dict) -> str:
    return _mac(correction_body(c))


def short_check(digest: str | None) -> str:
    """Kurze Prüfnummer für den Druck («1a2b-3c4d») – die ersten Zeichen der Prüfsumme."""
    h = (digest or "").partition(":")[2]
    return f"{h[:4]}-{h[4:8]}" if len(h) >= 8 else "–"


def check_digest(stored: str | None, body: dict) -> str:
    """ok | bad | other_key (mit einem früheren Schlüssel erstellt) | missing (ältere Version ohne Prüfsumme)."""
    if not stored:
        return "missing"
    kid, _, _ = stored.partition(":")
    if kid != key_id():
        return "other_key"
    return "ok" if hmac.compare_digest(stored, _mac(body)) else "bad"


# -- MWST -----------------------------------------------------------------------------------------------
UID_RE = re.compile(r"^CHE-?(\d{3})\.?(\d{3})\.?(\d{3})(?:\s*(MWST|TVA|IVA|VAT))?$")
UID_WEIGHTS = (5, 4, 3, 2, 7, 6, 5, 4)


def uid_problem(number: str) -> str | None:
    """T54: MWST-Nummer prüfen – nur als Warnung. None = in Ordnung (oder leer), sonst format | checksum | suffix.
    Form CHE-123.456.789 MWST; Prüfziffer der UID: Gewichte 5,4,3,2,7,6,5,4, Modulo 11."""
    n = " ".join((number or "").upper().split())
    if not n:
        return None
    m = UID_RE.match(n)
    if not m:
        return "format"
    digits = [int(x) for x in "".join(m.group(1, 2, 3))]
    check = 11 - sum(d * w for d, w in zip(digits[:8], UID_WEIGHTS)) % 11
    if check == 10 or (0 if check == 11 else check) != digits[8]:
        return "checksum"
    return None if m.group(4) else "suffix"


def vat_enabled(store: Store) -> bool:
    return store.setting("vat_enabled", "0") == "1"


def vat_rates_on(store: Store, day: str | None = None) -> dict[str, int]:
    """Gültige Sätze an einem Tag (YYYY-MM-DD): {"normal": 810, …} in Hundertstel-Prozent."""
    day = day or date.today().isoformat()
    out: dict[str, int] = {}
    for r in store.query("SELECT code, rate_bp FROM vat_rates WHERE valid_from <= ? ORDER BY valid_from", (day,)):
        out[r["code"]] = r["rate_bp"]                 # spätere Zeilen überschreiben frühere
    return out


def vat_split(gross: int, bp: int) -> tuple[int, int]:
    """Bruttobetrag (inkl. MWST) -> (MWST, netto), auf den Rappen gerundet."""
    vat = (gross * bp * 2 + (10000 + bp)) // (2 * (10000 + bp)) if gross >= 0 else -vat_split(-gross, bp)[0]
    return vat, gross - vat


# -- Protokoll ------------------------------------------------------------------------------------------
def audit_stmt(actor: str | None, action: str, **details) -> Stmt:
    return ("INSERT INTO audit_log(at, actor, action, details) VALUES (?,?,?,?)",
            (now_iso(), actor or "?", action, json.dumps(details, ensure_ascii=False, default=str)))


def audit_if_changed_stmt(actor: str | None, action: str, **details) -> Stmt:
    """Protokolleintrag nur, wenn die Anweisung direkt davor etwas geändert hat (SQLite changes(); im selben Batch –
    Änderung und Eintrag gehen zusammen durch oder gar nicht)."""
    sql, params = audit_stmt(actor, action, **details)
    return (sql.replace("VALUES (?,?,?,?)", "SELECT ?,?,?,? WHERE changes() > 0"), params)


def audit(store: Store, actor: str | None, action: str, **details) -> None:
    store.execute(*audit_stmt(actor, action, **details))


def device_label(cert: str | None, name: str | None) -> str:
    """«XCover101 (Bedienung)»: das ausgerollte Gerät (Name im Gerätezertifikat), in Klammern der Name, den die Bedienung
    in der App eingetragen hat. Ohne Zertifikat nur der Name aus der App; derselbe Name nur einmal."""
    cert, name = (cert or "").strip(), (name or "").strip()
    if cert and name and cert.casefold() != name.casefold():
        return f"{cert} ({name})"
    return cert or name


def device_role(store: Store, cert: dict | None) -> str:
    """Rolle des Handys mit diesem Gerätezertifikat (devices.client_cert) – über die Geräte-ID, nie über den Namen (T1):
    sonst erbte ein neues Gerät die Rolle eines gesperrten gleichen Namens. Nur ein Zertifikat, das dieses System nicht
    kennt (nicht in device_certs), wird noch nach dem Namen gesucht (wie vor T1)."""
    from . import device_ids
    if not cert:
        return "service"
    did = device_ids.device_id_of(store, cert.get("serial") or "")
    if did:
        role = store.scalar("SELECT role FROM device_role_ids WHERE device_id=?", (did,))
    else:
        role = store.scalar("SELECT role FROM device_roles WHERE name=? COLLATE NOCASE", (cert.get("name") or "",))
    role = role if role in DEVICE_ROLES else "service"
    if role != "status":                    # persönliche Anmeldung (app/staff.py): die Rolle der Person zählt
        from . import staff
        role = staff.role_override(store) or role
    return role
