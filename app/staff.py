"""Persönliche Anmeldung am Handheld: jede Person meldet sich mit Name (bzw. Kürzel) und eigener PIN an – statt einer
PIN fürs Gerät (Verwaltung › Kasse & App › Bestell-App › PIN-Sperre › «Persönliche Anmeldung», Einstellung staff_login).

Personal (Tabelle staff): Vorname, Kürzel (2–6 Zeichen, eindeutig), Rolle (service = Bedienung, storno = Bedienung +
Storno, lead = Festleitung, gate = Einlass: nur Tickets und Freibillette prüfen), PIN (scrypt über HMAC mit dem Kassenbuch-Schlüssel – eine Sicherung allein genügt nicht
zum Raten), Zustand (active | pending = «Neu hier?», wartet auf Freigabe | blocked).

Erfassen direkt am Handheld:
  * «Neu hier?»: die Person trägt Vorname, Kürzel und zweimal die PIN ein (pending, Rolle Bedienung). Freigeben kann die
    Festleitung sofort am selben Gerät (mit ihrer PIN), an ihrem Handheld (angemeldet) oder in der Verwaltung.
  * Festleitung (angemeldet): «Person hinzufügen» – die neue Person tippt am Gerät ihre PIN zweimal; Rolle bis
    «Bedienung + Storno». Festleitung vergibt nur die Verwaltung (Recht admin).
  * PIN zurücksetzen (Festleitung, Verwaltung): bei der nächsten Anmeldung setzt die Person eine neue PIN.

Anmelden: Der Pi prüft die PIN (nie das Handy allein: kennt jedes Handy alle Hashes, wären 4-stellige PINs eines
gestohlenen Geräts in Sekunden geraten). Fehlversuche: nach 5 eine halbe Minute warten, nach 10 gesperrt (Festleitung
gibt frei). Das Handy bekommt einen Ausweis (Token, HMAC), gebunden an sein Gerätezertifikat und gültig staff_hours
Stunden ab der Anmeldung (über Mitternacht hinaus); auf Wunsch endet er beim Tagesabschluss (staff_epoch). Dazu für
das Wiederanmelden ohne Verbindung einen langsamen PBKDF2-Prüfwert nur dieser Person – nur, wer innerhalb der Dauer
schon an diesem Gerät angemeldet war, kommt ohne Pi wieder hinein.

Jede Anfrage der App trägt den Ausweis (Kopfzeile X-Festpos-Staff). main.staff_gate prüft ihn einmal pro Anfrage und
legt die Person in einer ContextVar ab (current()). Davon hängen ab: Rechte (ledger_base.device_role: Rolle der Person
statt des Geräts, nur «Nur Statusanzeige» bleibt am Gerät), offene Tische (tabs.owner_of: «staff:<id>»), wer kassiert
hat (tab_payments.staff_id) und wer bestellt hat (orders.staff_id; der Ausweis reist mit der Bestellung im Ausgang mit,
damit eine später gesendete Bestellung der Person bleibt, die sie aufgenommen hat).

Auf dem Bon steht der Vorname; tragen zwei Personen denselben Vornamen, Vorname und Kürzel («Anna (AM)»).
"""
from __future__ import annotations

import base64
import contextvars
import hashlib
import hmac
import json
import re
import secrets
import threading
import time
from datetime import datetime
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth, devices
from . import ledger_base as lb
from .core import admin, current_user, db, rt
from .i18n import t
from .store import Store, StoreError, now_iso

router = APIRouter()                                     # Handy (Gerätezertifikat)
admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

ROLES = ("service", "storno", "lead", "gate")            # gate = Einlass: darf nur Tickets und Freibillette prüfen
LEAD_GRANTS = ("service", "storno", "gate")              # was die Festleitung am Handheld vergeben darf
# Rolle «Einlass» (T88): gesperrt sind Bestellen, Kassieren, offene Tische und die Ticketkasse – nur Prüfen bleibt
GATE_BLOCKED = ("/api/orders", "/api/tickets/", "/api/tabs", "/api/stock", "/api/depot", "/api/kds", "/api/kunde",
                "/api/phone/payrexx", "/api/phone/products", "/api/phone/kunde")
GATE_ALLOWED = ("/api/tickets/check", "/api/tickets/gate")
# Review 2026-12, R7 (Entscheid: teilweise): Mit persönlicher Anmeldung verlangen Aktionen, die es nur mit Verbindung
# gibt, einen gültigen Ausweis (401) – ohne ihn galt das Gerät als «Bedienung» ohne Namen. Was im Ausgang warten kann
# (Bestellung, Zahlung, Trinkgeld und deren Abfragen), bleibt ohne: sonst blieb es nach dem Abmelden hängen.
LOGIN_NEEDED = ("/api/tabs", "/api/orders/", "/api/tickets/", "/api/depot", "/api/phone/payrexx",
                "/api/phone/products", "/api/phone/kunde")
LOGIN_QUEUED = ("/api/orders/payment", "/api/orders/tip", "/api/orders/status", "/api/orders/payments")
NAME_RE = r"^[^\x00-\x1f\x7f<>]{1,30}$"
SHORT_RE = r"^[0-9A-Za-zÄÖÜäöü]{2,6}$"
HEADER = "X-Festpos-Staff"
PBKDF2_ITER = 60_000                                     # Prüfwert fürs Wiederanmelden ohne Verbindung (WebCrypto)
FAILS_WAIT, FAILS_BLOCK, WAIT_S = 5, 10, 30
START_LEN, START_S = 6, 24 * 3600                        # Start-Code für die erste PIN: 6 Ziffern, 24 Stunden (R56)
PENDING_MAX = 30                                         # «Neu hier?» – höchstens so viele offene Anfragen
PENDING_HOURS = 24                                       # unbeantwortete Anfragen verfallen


# -- Einstellungen -------------------------------------------------------------------------------------------------
def mode_on(store: Store) -> bool:
    return store.setting("staff_login", "0") == "1"


def hours(store: Store) -> int:
    try:
        return max(1, min(24, int(store.setting("staff_hours", "12") or 12)))
    except ValueError:
        return 12


def pin_len(store: Store) -> int:
    return 6 if store.setting("staff_pin_len", "4") == "6" else 4


def epoch(store: Store) -> int:
    try:
        return int(store.setting("staff_epoch", "0") or 0)
    except ValueError:
        return 0


def logout_at_closing(store: Store) -> bool:
    return store.setting("staff_logout_closing", "1") != "0"


# -- Schlüssel, PIN, Ausweis -----------------------------------------------------------------------------------------
def _key() -> bytes:
    return hashlib.sha256(b"festpos-staff\0" + lb._key()).digest()


def _pepper(pin: str) -> str:
    return hmac.new(_key(), b"pin\0" + pin.encode(), hashlib.sha256).hexdigest()


def hash_pin(pin: str) -> str:
    return auth.hash_password(_pepper(pin))


def check_pin(pin: str, stored: str | None) -> bool:
    return auth.verify_password(_pepper(pin), stored)


def weak_pin(pin: str) -> bool:
    """Gleiche Ziffern (0000) oder eine Folge auf- bzw. absteigend (1234, 9876, 0123) – zu leicht zu erraten."""
    if len(set(pin)) == 1:
        return True
    steps = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:])}
    return steps in ({1}, {9})


def pin_problem(store: Store, pin: str) -> str | None:
    n = pin_len(store)
    if not pin.isdigit() or len(pin) != n:
        return t("err.staff.pin_length", count=n)
    if weak_pin(pin):
        return t("err.staff.pin_weak")
    return None


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(payload: dict) -> str:
    body = _b64(lb.canon(payload))
    return body + "." + _b64(hmac.new(_key(), b"token\0" + body.encode(), hashlib.sha256).digest()[:24])


def read_token(token: str | None) -> dict | None:
    """Inhalt des Ausweises, wenn die Signatur stimmt (Ablauf, Gerät und Person prüft der Aufrufer)."""
    if not token or len(token) > 1200 or token.count(".") != 1 or not token.isascii():   # compare_digest: nur ASCII
        return None
    body, sig = token.split(".")
    want = _b64(hmac.new(_key(), b"token\0" + body.encode(), hashlib.sha256).digest()[:24])
    if not hmac.compare_digest(want, sig):
        return None
    try:
        p = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        return None
    return p if isinstance(p, dict) and isinstance(p.get("s"), int) else None


def offline_check(pin: str) -> dict:
    salt = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(salt), PBKDF2_ITER).hex()
    return {"salt": salt, "iter": PBKDF2_ITER, "hash": h}


# -- Personen --------------------------------------------------------------------------------------------------------
def norm_short(s: str) -> str:
    return s.strip().upper()


def labels(store: Store) -> dict[int, str]:
    """Name auf dem Bon: Vorname; gibt es den Vornamen mehrmals, «Vorname (Kürzel)»."""
    rows = store.query("SELECT id, name, short FROM staff")
    count: dict[str, int] = defaultdict(int)
    for r in rows:
        count[r["name"].casefold()] += 1
    return {r["id"]: r["name"] if count[r["name"].casefold()] == 1 else f"{r['name']} ({r['short']})" for r in rows}


def label_of(store: Store, sid: int) -> str:
    return labels(store).get(sid, "?")


def _public(r: dict, lab: dict[int, str]) -> dict:
    return {"id": r["id"], "name": r["name"], "short": r["short"], "label": lab.get(r["id"], r["name"]),
            "role": r["role"] if r["role"] in ROLES else "service", "state": r["state"], "has_pin": bool(r["pin_hash"]),
            "pin_len": r.get("pin_len") or None,     # Länge der eigenen PIN (Tastatur am Handheld)
            "start_until": datetime.fromtimestamp(r["start_until"]).strftime("%Y-%m-%dT%H:%M:%S")
            if not r["pin_hash"] and (r.get("start_until") or 0) > time.time() else None,  # Start-Code gilt bis (R56)
            "created_at": r["created_at"], "created_by": r.get("created_by"), "last_login": r.get("last_login"),
            "last_device": r.get("last_device")}


def people(store: Store, *, states: tuple[str, ...] = ("active",)) -> list[dict]:
    lab = labels(store)
    marks = ",".join("?" * len(states))
    rows = store.query(f"SELECT * FROM staff WHERE state IN ({marks}) ORDER BY name COLLATE NOCASE, short", states)
    return [_public(r, lab) for r in rows]


def boot_info(store: Store) -> dict:
    """Für /api/bootstrap: an? PIN-Länge, Dauer, die Namen für die Kacheln (ohne Rolle, ohne PIN)."""
    if not mode_on(store):
        return {"on": False}
    return {"on": True, "pin_len": pin_len(store), "hours": hours(store),
            "people": [{**{k: p[k] for k in ("id", "name", "short", "label", "has_pin")},
                        "pin_len": p["pin_len"] or pin_len(store)} for p in people(store)]}


def _row(store: Store, sid: int) -> dict:
    r = store.query_one("SELECT * FROM staff WHERE id=?", (sid,))
    if not r:
        raise HTTPException(404, t("err.staff.unknown"))
    return r


def _check_new(store: Store, name: str, short: str, skip: int | None = None) -> tuple[str, str]:
    name = " ".join(name.split())
    short = norm_short(short)
    if not name or not re.match(NAME_RE, name):
        raise HTTPException(422, t("err.staff.name"))
    if not re.match(SHORT_RE, short):
        raise HTTPException(422, t("err.staff.short"))
    hit = store.scalar("SELECT id FROM staff WHERE short=? COLLATE NOCASE", (short,))
    if hit and hit != skip:
        raise HTTPException(409, t("err.staff.short_taken", short=short))
    return name, short


def new_start_code() -> str:
    return "".join(secrets.choice("0123456789") for _ in range(START_LEN))


def start_code_stmt(sid: int) -> tuple[str, tuple[str, tuple]]:
    """Neuer Start-Code für eine Person ohne PIN (Review 2026-12, R56): nur wer ihn kennt, setzt die erste PIN – sonst
    übernähme, wer zuerst am Handheld tippt, die Person (auch Festleitung). Gilt START_S und einmal; gespeichert nur
    gesalzen. -> (Code, Schreibbefehl; schreibt nichts, wenn die Person inzwischen eine PIN hat)."""
    code = new_start_code()
    return code, ("UPDATE staff SET start_hash=?, start_until=? WHERE id=? AND pin_hash IS NULL",
                  (hash_pin(code), time.time() + START_S, sid))


def _insert(store: Store, *, name: str, short: str, role: str, pin: str | None, state: str, by: str,
            start: str | None = None) -> int:
    """start: Start-Code für die erste PIN (nur ohne PIN, R56)."""
    try:
        res = store.batch([
            ("INSERT INTO staff(name, short, role, pin_hash, pin_len, state, created_at, created_by, start_hash, "
             "start_until) VALUES (?,?,?,?,?,?,?,?,?,?)",
             (name, short, role, hash_pin(pin) if pin else None, len(pin) if pin else None, state, now_iso(), by,
              hash_pin(start) if start and not pin else None, time.time() + START_S if start and not pin else None)),
            lb.audit_stmt(by, "staff_add" if state == "active" else "staff_enrol", name=name, short=short, role=role)],
            transaction=True)
    except StoreError as e:
        if e.is_unique_violation:
            raise HTTPException(409, t("err.staff.short_taken", short=short)) from None
        raise
    return int(res[0].last_id or store.scalar("SELECT id FROM staff WHERE short=? COLLATE NOCASE", (short,)))


def open_staff_tabs(store: Store) -> int:
    """Offene Tische, die Personen gehören (dann lässt sich die persönliche Anmeldung nicht ausschalten)."""
    return int(store.scalar("SELECT COUNT(*) FROM tabs WHERE closed_at IS NULL AND owner LIKE 'staff:%'") or 0)


def off_guard_stmt(actor: str) -> tuple[str, tuple]:
    """Wächter fürs Ausschalten (settings_admin): Protokolleintrag nur, wenn beim Schreiben kein Tisch einer Person
    offen ist – sonst ist «at» leer und der ganze Batch scheitert (CHANGED)."""
    sql, params = lb.audit_stmt(actor, "staff_login_off")
    return (_as_guard(sql, "SELECT CASE WHEN NOT EXISTS (SELECT 1 FROM tabs WHERE closed_at IS NULL "
                           "AND owner LIKE 'staff:%') THEN ? END, ?, ?, ?"), tuple(params))


def _as_guard(sql: str, select: str) -> str:
    """Protokolleintrag zum Wächter umbauen. Ändert sich audit_stmt, nie still ungeschützt schreiben."""
    marker = "VALUES (?,?,?,?)"
    if marker not in sql:
        raise RuntimeError("audit_stmt hat ein anderes Format – Wächter (staff._as_guard) anpassen")
    return sql.replace(marker, select)


def owned_tabs(store: Store, sid: int) -> int:
    return int(store.scalar("SELECT COUNT(*) FROM tabs WHERE closed_at IS NULL AND owner=?", (owner_key(sid),)) or 0)


def owner_key(sid: int) -> str:
    return f"staff:{sid}"


def purge_pending(store: Store) -> None:
    """«Neu hier?»-Anfragen, die niemand freigegeben hat, verfallen nach PENDING_HOURS."""
    cut = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() - PENDING_HOURS * 3600))
    store.execute("DELETE FROM staff WHERE state='pending' AND created_at < ?", (cut,))


# -- Ausweis dieser Anfrage ----------------------------------------------------------------------------------------
# {"staff": gültige Person (aktiv, nicht abgelaufen, dieses Gerät) | None, "signed": Inhalt eines echten Ausweises
#  dieses Geräts (auch abgelaufen) | None}
_CUR: contextvars.ContextVar[dict | None] = contextvars.ContextVar("festpos_staff", default=None)


def _device_id(store: Store, cert: dict | None) -> str:
    if not cert:
        return ""
    from . import device_ids
    return device_ids.device_id_of(store, cert.get("serial") or "") or f"name:{cert.get('name') or ''}"


def resolve(store: Store, token: str | None, cert: dict | None) -> dict:
    """Ausweis prüfen: Signatur, Gerät; für «staff» zudem gültig (Ablauf, Tagesabschluss, Person aktiv, gleicher Stand)."""
    out: dict = {"staff": None, "signed": None}
    p = read_token(token)
    if not p or p.get("d", "") != _device_id(store, cert):
        return out
    out["signed"] = p
    if not mode_on(store) or p.get("e", 0) < time.time() or p.get("p") != epoch(store):
        return out
    r = store.query_one("SELECT * FROM staff WHERE id=?", (p["s"],))
    if not r or r["state"] != "active" or r["gen"] != p.get("g") or not r["pin_hash"]:
        return out
    out["staff"] = {"id": r["id"], "name": r["name"], "short": r["short"], "label": label_of(store, r["id"]),
                    "role": r["role"] if r["role"] in ROLES else "service", "exp": p["e"]}
    return out


def set_current(value: dict | None) -> None:
    _CUR.set(value)


def current() -> dict | None:
    """Die angemeldete Person dieser Anfrage (nur mit gültigem Ausweis)."""
    v = _CUR.get()
    return v.get("staff") if v else None


def is_gate() -> bool:
    """Ist die angemeldete Person dieser Anfrage in der Rolle «Einlass»?"""
    s = current()
    return bool(s) and s.get("role") == "gate"


def gate_forbidden(path: str) -> bool:
    """Rolle «Einlass»: diese Adresse ist gesperrt (Bestellen, Kassieren, Ticketkasse …)."""
    return path not in GATE_ALLOWED and path.startswith(GATE_BLOCKED)


def login_needed(method: str, path: str) -> bool:
    """Braucht diese Anfrage (mit persönlicher Anmeldung) einen gültigen Ausweis? (R7)"""
    return method != "GET" and path.startswith(LOGIN_NEEDED) and path not in LOGIN_QUEUED


def gate_token(store: Store, token: str | None) -> bool:
    """Ausweis in einer Bestellung (auch aus dem Ausgang) gehört einer Person mit der Rolle «Einlass» – die darf weder
    bestellen noch verkaufen, auch nicht über den Ausweis im Inhalt statt in der Kopfzeile."""
    p = read_token(token) if mode_on(store) else None
    return bool(p) and store.scalar("SELECT role FROM staff WHERE id=?", (p["s"],)) == "gate"


def gate_id(store: Store, staff_id: int | None) -> bool:
    """Hat die Person (Bestellung: wer sie aufgenommen hat) die Rolle «Einlass»?"""
    return bool(staff_id) and store.scalar("SELECT role FROM staff WHERE id=?", (staff_id,)) == "gate"


def role_override(store: Store) -> str | None:
    """Für ledger_base.device_role: mit persönlicher Anmeldung zählt die Rolle der Person (ohne Anmeldung: Bedienung)."""
    if not mode_on(store):
        return None
    s = current()
    return s["role"] if s else "service"


def owner_override(store: Store) -> str | None:
    """Für tabs.owner_of: mit persönlicher Anmeldung gehört ein offener Tisch der Person."""
    if not mode_on(store):
        return None
    s = current()
    return owner_key(s["id"]) if s else None


def for_order(store: Store, token: str | None, cert: dict | None) -> dict | None:
    """Wer eine Bestellung aufgenommen hat: der Ausweis reist mit der Bestellung (auch offline im Ausgang). Ein echter
    Ausweis dieses Geräts genügt – abgelaufen oder inzwischen abgemeldet ist egal (aufgenommen wurde sie vorher)."""
    if not mode_on(store):
        return None
    p = read_token(token)
    if p and p.get("d", "") == _device_id(store, cert):
        return {"id": p["s"], "label": str(p.get("n") or "?")[:40]}
    s = current()
    return {"id": s["id"], "label": s["label"]} if s else None


# -- Fehlversuche pro Gerät (zusätzlich zu denen pro Person in der Datenbank) -----------------------------------------
class _DeviceThrottle:
    def __init__(self, max_fails: int = 20, window_s: float = 600):
        self.max_fails, self.window_s = max_fails, window_s
        self._fails: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def blocked(self, dev: str) -> bool:
        now = time.time()
        with self._lock:
            lst = [x for x in self._fails.get(dev, []) if now - x < self.window_s]
            self._fails[dev] = lst
            return len(lst) >= self.max_fails

    def fail(self, dev: str) -> None:
        with self._lock:
            self._fails.setdefault(dev, []).append(time.time())
            if len(self._fails) > 500:                    # begrenzt
                self._fails.pop(next(iter(self._fails)))


THROTTLE = _DeviceThrottle()


def _verify(store: Store, sid: int, pin: str, dev: str) -> dict:
    """PIN einer Person prüfen (zählt Fehlversuche). -> Zeile der Person; sonst HTTPException."""
    if THROTTLE.blocked(dev):
        raise HTTPException(429, t("err.staff.device_wait"))
    r = store.query_one("SELECT * FROM staff WHERE id=?", (sid,))
    if not r or r["state"] == "pending":
        auth.verify_password("x", None)
        raise HTTPException(404, t("err.staff.unknown"))
    if r["state"] == "blocked":
        raise HTTPException(423, t("err.staff.blocked"))
    if r["wait_until"] and r["wait_until"] > time.time():
        raise HTTPException(423, t("err.staff.wait"))
    if not r["pin_hash"]:
        raise HTTPException(409, {"code": "need_pin", "text": t("err.staff.need_pin")})
    if check_pin(pin, r["pin_hash"]):
        if r["fails"]:
            store.execute("UPDATE staff SET fails=0, wait_until=0 WHERE id=?", (sid,))
        return r
    THROTTLE.fail(dev)
    # Zählen in EINEM Schreibbefehl (fails+1 aus dem gespeicherten Wert): parallele Versuche gehen nicht verloren
    res = store.execute(
        "UPDATE staff SET fails=fails+1, "
        f"wait_until=CASE WHEN fails+1>={FAILS_WAIT} THEN ? ELSE wait_until END, "
        f"state=CASE WHEN fails+1>={FAILS_BLOCK} THEN 'blocked' ELSE state END, "
        f"gen=CASE WHEN fails+1>={FAILS_BLOCK} AND state<>'blocked' THEN gen+1 ELSE gen END "
        "WHERE id=? RETURNING fails, state", (time.time() + WAIT_S, sid))
    fails = int(res.rows[0]["fails"]) if res.rows else r["fails"] + 1
    if fails >= FAILS_BLOCK:
        if fails == FAILS_BLOCK:
            lb.audit(store, f"device:{dev}", "staff_blocked", name=r["name"], short=r["short"], fails=fails)
        raise HTTPException(423, t("err.staff.blocked"))
    raise HTTPException(401, t("err.staff.wrong_wait") if fails >= FAILS_WAIT else t("err.staff.wrong"))


def _login_answer(store: Store, r: dict, pin: str, cert: dict | None) -> dict:
    exp = int(time.time() + hours(store) * 3600)
    lab = label_of(store, r["id"])
    dev = _device_id(store, cert)
    role = r["role"] if r["role"] in ROLES else "service"
    tok = make_token({"s": r["id"], "g": r["gen"], "d": dev, "e": exp, "p": epoch(store), "n": lab, "k": r["short"]})
    store.batch([("UPDATE staff SET last_login=?, last_device=?, fails=0, wait_until=0, pin_len=COALESCE(pin_len, ?) "
                  "WHERE id=?", (now_iso(), (cert or {}).get("name"), len(pin), r["id"])),   # Länge nachtragen
                 lb.audit_stmt(f"staff:{r['short']}", "staff_login", name=lab, device=(cert or {}).get("name"))])
    return {"token": tok, "exp": exp,
            "staff": {"id": r["id"], "name": r["name"], "short": r["short"], "label": lab, "role": role},
            "offline": offline_check(pin)}


# -- Handy ---------------------------------------------------------------------------------------------------------
def _cert(request: Request) -> dict | None:
    return devices.client_cert(request)


async def _need_on() -> None:
    if not await db(mode_on, rt.store):
        raise HTTPException(409, t("err.staff.off"))


async def _lead(request: Request) -> dict:
    await _need_on()
    s = current()
    if not s or s["role"] != "lead":
        raise HTTPException(403, t("err.staff.lead_only"))
    return s


class LoginIn(BaseModel):
    id: int = Field(ge=1)
    pin: str = Field(pattern=r"^\d{4,6}$")


@router.post("/api/phone/staff/login", dependencies=[Depends(devices.phone_only)])
async def phone_login(b: LoginIn, request: Request):
    await _need_on()
    cert = _cert(request)

    def run():
        dev = _device_id(rt.store, cert) or "?"
        r = _verify(rt.store, b.id, b.pin, dev)
        return _login_answer(rt.store, r, b.pin, cert)
    return await db(run)


class SetPinIn(BaseModel):
    id: int = Field(ge=1)
    pin: str = Field(pattern=r"^\d{4,6}$")
    code: str = Field(default="", max_length=12)        # Start-Code (R56)


def _check_start(store: Store, r: dict, code: str, dev: str) -> None:
    """Start-Code prüfen (R56). Falsch: zählt wie eine falsche PIN (5 -> kurz warten, 10 -> gesperrt). Abgelaufen
    oder keiner: 422 – die Verwaltung bzw. Festleitung gibt einen neuen."""
    if not r.get("start_hash") or (r.get("start_until") or 0) < time.time():
        raise HTTPException(422, {"code": "start_code", "text": t("err.staff.start_none")})
    if code.isdigit() and len(code) == START_LEN and check_pin(code, r["start_hash"]):
        return
    THROTTLE.fail(dev)
    res = store.execute(
        "UPDATE staff SET fails=fails+1, "
        f"wait_until=CASE WHEN fails+1>={FAILS_WAIT} THEN ? ELSE wait_until END, "
        f"state=CASE WHEN fails+1>={FAILS_BLOCK} THEN 'blocked' ELSE state END "
        "WHERE id=? RETURNING fails", (time.time() + WAIT_S, r["id"]))
    fails = int(res.rows[0]["fails"]) if res.rows else r["fails"] + 1
    if fails >= FAILS_BLOCK:
        if fails == FAILS_BLOCK:
            lb.audit(store, f"device:{dev}", "staff_blocked", name=r["name"], short=r["short"], fails=fails)
        raise HTTPException(423, t("err.staff.blocked"))
    raise HTTPException(422, {"code": "start_code",
                              "text": t("err.staff.start_wrong_wait" if fails >= FAILS_WAIT else "err.staff.start_wrong")})


class CheckCodeIn(BaseModel):
    id: int = Field(ge=1)
    code: str = Field(max_length=12)


@router.post("/api/phone/staff/check-code", dependencies=[Depends(devices.phone_only)])
async def phone_check_code(b: CheckCodeIn, request: Request):
    """Start-Code vor der neuen PIN prüfen (R56), damit die Person nicht erst nach zweimal PIN vom falschen Code
    erfährt. Zählt Fehlversuche wie set-pin; set-pin prüft den Code nochmals."""
    await _need_on()
    cert = _cert(request)

    def run():
        dev = _device_id(rt.store, cert) or "?"
        if THROTTLE.blocked(dev):
            raise HTTPException(429, t("err.staff.device_wait"))
        r = _row(rt.store, b.id)
        if r["state"] != "active" or r["pin_hash"]:
            raise HTTPException(409, t("err.staff.pin_exists"))
        if r["wait_until"] and r["wait_until"] > time.time():
            raise HTTPException(423, t("err.staff.wait"))
        _check_start(rt.store, r, b.code, dev)
        return {"ok": True}
    return await db(run)


@router.post("/api/phone/staff/set-pin", dependencies=[Depends(devices.phone_only)])
async def phone_set_pin(b: SetPinIn, request: Request):
    """Erste Anmeldung bzw. nach «PIN zurücksetzen»: neue PIN setzen (nur, solange keine gesetzt ist), dann angemeldet."""
    await _need_on()
    cert = _cert(request)

    def run():
        dev = _device_id(rt.store, cert) or "?"
        if THROTTLE.blocked(dev):
            raise HTTPException(429, t("err.staff.device_wait"))
        r = _row(rt.store, b.id)
        if r["state"] != "active" or r["pin_hash"]:
            raise HTTPException(409, t("err.staff.pin_exists"))
        if r["wait_until"] and r["wait_until"] > time.time():
            raise HTTPException(423, t("err.staff.wait"))
        _check_start(rt.store, r, b.code, dev)
        bad = pin_problem(rt.store, b.pin)
        if bad:
            raise HTTPException(422, bad)
        # nur mit genau diesem Start-Code (zwei Handhelds zugleich: der zweite schreibt nichts -> 409)
        res = rt.store.batch([("UPDATE staff SET pin_hash=?, pin_len=?, fails=0, wait_until=0, start_hash=NULL, "
                               "start_until=NULL WHERE id=? AND pin_hash IS NULL AND state='active' AND start_hash=?",
                               (hash_pin(b.pin), len(b.pin), b.id, r["start_hash"])),
                              lb.audit_stmt(f"staff:{r['short']}", "staff_pin", name=r["name"], how="set")])
        if not res[0].rows_affected:
            raise HTTPException(409, t("err.staff.pin_exists"))
        return _login_answer(rt.store, _row(rt.store, b.id), b.pin, cert)
    return await db(run)


@router.post("/api/phone/staff/logout", dependencies=[Depends(devices.phone_only)])
async def phone_logout(request: Request):
    s = current()
    if s:
        await db(lb.audit, rt.store, f"staff:{s['short']}", "staff_logout", name=s["label"],
                 device=(_cert(request) or {}).get("name"))
    return {"ok": True}


class EnrolIn(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    short: str = Field(min_length=2, max_length=6)
    pin: str = Field(pattern=r"^\d{4,6}$")


@router.post("/api/phone/staff/enrol", dependencies=[Depends(devices.phone_only)])
async def phone_enrol(b: EnrolIn, request: Request):
    """«Neu hier?»: Person trägt sich selbst ein (Rolle Bedienung) und wartet auf die Freigabe der Festleitung."""
    await _need_on()
    cert = _cert(request)

    def run():
        purge_pending(rt.store)
        if (rt.store.scalar("SELECT COUNT(*) FROM staff WHERE state='pending'") or 0) >= PENDING_MAX:
            raise HTTPException(429, t("err.staff.too_many_pending"))
        name, short = _check_new(rt.store, b.name, b.short)
        bad = pin_problem(rt.store, b.pin)
        if bad:
            raise HTTPException(422, bad)
        sid = _insert(rt.store, name=name, short=short, role="service", pin=b.pin, state="pending",
                      by=f"device:{(cert or {}).get('name') or '?'}")
        return {"id": sid, "name": name, "short": short, "state": "pending"}
    return await db(run)


class ApproveIn(BaseModel):
    lead_id: int | None = Field(default=None, ge=1)     # Freigabe sofort am selben Gerät: Festleitung mit ihrer PIN
    lead_pin: str | None = Field(default=None, pattern=r"^\d{4,6}$")


@router.post("/api/phone/staff/{sid}/approve", dependencies=[Depends(devices.phone_only)])
async def phone_approve(sid: int, b: ApproveIn, request: Request):
    await _need_on()
    cert = _cert(request)

    def run():
        lead = current()
        if b.lead_id and b.lead_pin:
            r = _verify(rt.store, b.lead_id, b.lead_pin, _device_id(rt.store, cert) or "?")
            lead = {"short": r["short"], "role": r["role"]}
        if not lead or lead["role"] != "lead":
            raise HTTPException(403, t("err.staff.lead_only"))
        p = _row(rt.store, sid)
        _apply(rt.store, p, "approve", None, f"staff:{lead['short']}")
        return {"ok": True}
    return await db(run)


@router.get("/api/phone/staff", dependencies=[Depends(devices.phone_only)])
async def phone_staff(request: Request):
    """Personal für die Festleitung am Handheld: alle (auch wartende und gesperrte) mit Rolle."""
    await _lead(request)

    def run():
        purge_pending(rt.store)
        out = people(rt.store, states=("pending", "active", "blocked"))
        for p in out:
            p["tabs"] = owned_tabs(rt.store, p["id"])
        return {"people": out, "pin_len": pin_len(rt.store)}
    return await db(run)


class PhoneAddIn(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    short: str = Field(min_length=2, max_length=6)
    role: str = Field(default="service", pattern="^(" + "|".join(LEAD_GRANTS) + ")$")
    pin: str = Field(pattern=r"^\d{4,6}$")


@router.post("/api/phone/staff/add", dependencies=[Depends(devices.phone_only)])
async def phone_add(b: PhoneAddIn, request: Request):
    """Festleitung erfasst eine Person am Handheld; die neue Person tippt dabei ihre PIN zweimal."""
    lead = await _lead(request)

    def run():
        name, short = _check_new(rt.store, b.name, b.short)
        bad = pin_problem(rt.store, b.pin)
        if bad:
            raise HTTPException(422, bad)
        sid = _insert(rt.store, name=name, short=short, role=b.role, pin=b.pin, state="active",
                      by=f"staff:{lead['short']}")
        return {"id": sid}
    return await db(run)


class ManageIn(BaseModel):
    action: str = Field(pattern="^(reset|block|unblock|reject|role|code)$")
    role: str | None = Field(default=None, pattern="^(" + "|".join(LEAD_GRANTS) + ")$")


@router.post("/api/phone/staff/{sid}/manage", dependencies=[Depends(devices.phone_only)])
async def phone_manage(sid: int, b: ManageIn, request: Request):
    """Festleitung am Handheld: PIN zurücksetzen, sperren/freigeben, Anfrage ablehnen, Rolle (bis Storno).
    Eine andere Festleitung ändert nur die Verwaltung."""
    lead = await _lead(request)

    def run():
        p = _row(rt.store, sid)
        if p["role"] == "lead" and p["id"] != lead["id"]:
            raise HTTPException(403, t("err.staff.lead_protected"))
        if p["id"] == lead["id"] and b.action in ("block", "role"):
            raise HTTPException(409, t("err.staff.not_self"))
        actor = f"staff:{lead['short']}"
        return _apply(rt.store, p, b.action, b.role, actor)
    return await db(run)


CHANGED = "NOT NULL constraint failed: audit_log.at"     # Wächter: die Person wurde inzwischen anderswo geändert


def _guard(p: dict, actor: str, action: str, **details) -> tuple[str, tuple]:
    """Protokolleintrag als Wächter am Anfang eines Batches: nur, wenn die Person beim Schreiben noch so ist wie
    gelesen (Rolle, Zustand). Sonst ist «at» leer, der Batch scheitert als Ganzes (nichts geändert) -> 409."""
    sql, params = lb.audit_stmt(actor, action, **details)
    return (_as_guard(sql, "SELECT CASE WHEN EXISTS (SELECT 1 FROM staff WHERE id=? AND role=? AND state=?) "
                           "THEN ? END, ?, ?, ?"),
            (p["id"], p["role"], p["state"], *params))


def _action_stmt(p: dict, action: str, role: str | None = None, blocked: bool | None = None) -> tuple[str, tuple]:
    """Änderung einer Person (ohne Protokoll; das schreibt _guard). blocked: beim Zurücksetzen gesperrt lassen."""
    sid = p["id"]
    if action == "reject":
        if p["state"] != "pending":
            raise HTTPException(409, t("err.staff.not_pending"))
        return "DELETE FROM staff WHERE id=? AND state='pending'", (sid,)
    if action == "approve":
        if p["state"] != "pending":
            raise HTTPException(409, t("err.staff.not_pending"))
        return "UPDATE staff SET state='active' WHERE id=? AND state='pending'", (sid,)
    if p["state"] == "pending":
        raise HTTPException(409, t("err.staff.pending_first"))
    if action == "reset":
        state = "blocked" if blocked else "active"
        return ("UPDATE staff SET pin_hash=NULL, pin_len=NULL, fails=0, wait_until=0, state=?, gen=gen+1 WHERE id=?",
                (state, sid))
    if action == "block":
        return "UPDATE staff SET state='blocked', gen=gen+1 WHERE id=?", (sid,)
    if action == "unblock":
        return "UPDATE staff SET state='active', fails=0, wait_until=0 WHERE id=?", (sid,)
    if role not in ROLES:
        raise HTTPException(422, t("err.staff.role"))
    return "UPDATE staff SET role=?, gen=gen+1 WHERE id=?", (role, sid)


AUDIT = {"reject": "staff_reject", "approve": "staff_approve", "reset": "staff_pin", "block": "staff_block",
         "unblock": "staff_block", "role": "staff_role", "code": "staff_code"}


def _run_guarded(store: Store, stmts: list) -> None:
    try:
        store.batch(stmts, transaction=True)
    except StoreError as e:
        if CHANGED in str(e):
            raise HTTPException(409, t("err.staff.changed")) from None
        if e.is_unique_violation:
            raise HTTPException(409, t("err.staff.short_taken", short="")) from None
        raise


def new_code(store: Store, p: dict, actor: str) -> dict:
    """Neuer Start-Code für eine Person ohne PIN (verloren oder abgelaufen, R56); der alte gilt nicht mehr."""
    if p["state"] == "pending":
        raise HTTPException(409, t("err.staff.pending_first"))
    if p["pin_hash"]:
        raise HTTPException(409, t("err.staff.pin_exists"))
    code, stmt = start_code_stmt(p["id"])
    try:
        res = store.batch([_guard(p, actor, AUDIT["code"], name=p["name"], short=p["short"]), stmt], transaction=True)
    except StoreError as e:
        if CHANGED in str(e):
            raise HTTPException(409, t("err.staff.changed")) from None
        raise
    if not res[1].rows_affected:                   # inzwischen eine PIN gesetzt (Protokoll steht, ist harmlos)
        raise HTTPException(409, t("err.staff.pin_exists"))
    return {"ok": True, "start_code": code}


def _apply(store: Store, p: dict, action: str, role: str | None, actor: str) -> dict:
    """Eine Änderung (Handheld der Festleitung): Wächter + Änderung in einem Batch. Zurücksetzen gibt den Start-Code
    für die neue PIN zurück (R56)."""
    if action == "code":
        return new_code(store, p, actor)
    stmts = [_guard(p, actor, AUDIT[action], name=p["name"], short=p["short"],
                    **({"role": role} if action == "role" else {"how": action})), _action_stmt(p, action, role)]
    code = None
    if action == "reset":
        code, stmt = start_code_stmt(p["id"])
        stmts.append(stmt)
    _run_guarded(store, stmts)
    return {"ok": True, **({"start_code": code} if code else {})}


class TransferIn(BaseModel):
    tabs: list[int] = Field(min_length=1, max_length=200)
    to: int = Field(ge=1)


@router.post("/api/phone/staff/transfer", dependencies=[Depends(devices.phone_only)])
async def phone_transfer(b: TransferIn, request: Request):
    """Offene Tische an eine andere Person übergeben (beim Abmelden, Schichtwechsel). Eigene Tische; die Festleitung
    jeden."""
    await _need_on()
    me = current()
    if not me:
        raise HTTPException(401, t("err.staff.login_first"))
    from . import tabs as tabs_mod

    def run():
        to = _row(rt.store, b.to)
        if to["state"] != "active":
            raise HTTPException(409, t("err.staff.not_active"))
        lab = label_of(rt.store, to["id"])
        moved = 0
        for tid in dict.fromkeys(b.tabs):
            tab = rt.store.query_one("SELECT * FROM tabs WHERE id=? AND closed_at IS NULL", (tid,))
            if not tab:
                continue
            if tab["owner"] != owner_key(me["id"]) and me["role"] != "lead" and \
                    not tabs_mod.device_tab_here(rt.store, tab, _cert(request)):          # Tisch dieses Geräts
                raise HTTPException(403, t("err.tab.no_right", owner=tab.get("owner_name") or "?"))
            try:                                           # nur, wenn der Tisch noch dem gleichen gehört (409 sonst)
                tabs_mod.transfer(rt.store, tab_id=tid, owner=owner_key(to["id"]), owner_name=lab,
                                  by=f"staff:{me['short']}", expect_owner=tab["owner"] or "", staff_id=to["id"])
            except tabs_mod.TabError as e:
                raise tabs_mod._http(e) from None
            moved += 1
        return {"moved": moved, "to": lab}
    return await db(run)


# -- Verwaltung ----------------------------------------------------------------------------------------------------
def _actor(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "?"


def _may_grant(request: Request, role: str) -> None:
    if role == "lead" and not auth.has(current_user(request), auth.ADMIN_PERM):
        raise HTTPException(403, t("err.staff.lead_admin_only"))


@admin_router.get("/staff")
async def admin_list():
    def run():
        purge_pending(rt.store)
        out = people(rt.store, states=("pending", "active", "blocked"))
        for p in out:
            p["tabs"] = owned_tabs(rt.store, p["id"])
        return {"people": out, "on": mode_on(rt.store), "pin_len": pin_len(rt.store), "hours": hours(rt.store),
                "logout_closing": logout_at_closing(rt.store)}
    return await db(run)


class AdminAddIn(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    short: str = Field(min_length=2, max_length=6)
    role: str = Field(default="service", pattern="^(" + "|".join(ROLES) + ")$")
    pin: str | None = Field(default=None, pattern=r"^\d{4,6}$")     # leer: setzt die Person bei der ersten Anmeldung


@admin_router.post("/staff")
async def admin_add(b: AdminAddIn, request: Request):
    _may_grant(request, b.role)

    def run():
        name, short = _check_new(rt.store, b.name, b.short)
        if b.pin:
            bad = pin_problem(rt.store, b.pin)
            if bad:
                raise HTTPException(422, bad)
        code = None if b.pin else new_start_code()          # ohne PIN: Start-Code für die erste Anmeldung (R56)
        sid = _insert(rt.store, name=name, short=short, role=b.role, pin=b.pin, state="active", by=_actor(request),
                      start=code)
        return {"id": sid, **({"start_code": code} if code else {})}
    return await db(run)


class AdminEditIn(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=30)
    short: str | None = Field(default=None, min_length=2, max_length=6)
    role: str | None = Field(default=None, pattern="^(" + "|".join(ROLES) + ")$")
    action: str | None = Field(default=None, pattern="^(reset|block|unblock|approve|reject)$")
    blocked: bool | None = None                  # mit «reset»: danach gesperrt (sonst frei)


@admin_router.put("/staff/{sid}")
async def admin_edit(sid: int, b: AdminEditIn, request: Request):
    """Alles prüfen, dann in EINEM Batch schreiben: hat sich die Person inzwischen geändert (z.B. eben zur Festleitung
    gemacht), scheitert er als Ganzes (409) – nichts halb gespeichert."""
    actor = _actor(request)

    def run():
        p = _row(rt.store, sid)
        lead_change = bool(b.role) and b.role != p["role"] and "lead" in (b.role, p["role"])
        if lead_change or (p["role"] == "lead" and b.action in ("reset", "unblock")):
            _may_grant(request, "lead")              # sonst liesse sich über eine neue PIN ein Festleitung-Ausweis holen
        changes: list = []                           # Änderungen; davor EIN Wächter mit allen Angaben fürs Protokoll
        info: dict = {"name": p["name"], "short": p["short"]}
        code = None
        if b.action:
            changes.append(_action_stmt(p, b.action, blocked=b.blocked))
            if b.action == "reset":                  # Start-Code für die neue PIN (R56)
                code, stmt = start_code_stmt(sid)
                changes.append(stmt)
            info["how"] = b.action
            if b.action == "reset" and b.blocked:
                info["blocked"] = True
        if b.action != "reject" and (b.name is not None or b.short is not None):
            name, short = _check_new(rt.store, b.name if b.name is not None else p["name"],
                                     b.short if b.short is not None else p["short"], skip=sid)
            if (name, short) != (p["name"], p["short"]):
                changes.append(("UPDATE staff SET name=?, short=?, gen=gen+1 WHERE id=?", (name, short, sid)))   # abmelden
                info.update(name=name, short=short, before=f"{p['name']} ({p['short']})")
        if b.action != "reject" and b.role and b.role != p["role"]:
            changes.append(_action_stmt(p, "role", b.role))
            info["role"] = b.role
        action = AUDIT[b.action] if b.action else "staff_role" if "role" in info else "staff_edit"
        stmts = [_guard(p, actor, action, **info), *changes] if changes else []
        if stmts:
            try:
                _run_guarded(rt.store, stmts)
            except HTTPException as e:
                if e.status_code == 409 and b.short is not None and \
                        rt.store.scalar("SELECT id FROM staff WHERE short=? COLLATE NOCASE AND id<>?",
                                        (norm_short(b.short), sid)):
                    raise HTTPException(409, t("err.staff.short_taken", short=norm_short(b.short))) from None
                raise
        return {"ok": True, **({"start_code": code} if code else {})}
    return await db(run)


@admin_router.post("/staff/{sid}/start-code")
async def admin_start_code(sid: int, request: Request):
    """Neuer Start-Code (R56). Für eine Festleitung nur mit Admin-Recht (wie «PIN zurücksetzen»)."""
    actor = _actor(request)

    def run():
        p = _row(rt.store, sid)
        if p["role"] == "lead":
            _may_grant(request, "lead")
        return new_code(rt.store, p, actor)
    return await db(run)


@admin_router.delete("/staff/{sid}")
async def admin_delete(sid: int, request: Request):
    """Person löschen: sie kann sich nicht mehr anmelden. Bestellungen, Abschlüsse und Quittungen behalten den Namen
    (sie sind mit Prüfsumme gesichert). Mit offenen Tischen erst übergeben – geprüft im Löschbefehl selbst."""
    actor = _actor(request)

    def run():
        p = _row(rt.store, sid)
        res = rt.store.batch([("DELETE FROM staff WHERE id=? AND NOT EXISTS (SELECT 1 FROM tabs WHERE closed_at IS NULL "
                               "AND owner=?)", (sid, owner_key(sid))),
                              lb.audit_if_changed_stmt(actor, "staff_delete", name=p["name"], short=p["short"])],
                             transaction=True)
        if not res[0].rows_affected:
            if owned_tabs(rt.store, sid):
                raise HTTPException(409, t("err.staff.has_tabs", name=p["name"]))
            raise HTTPException(404, t("err.staff.unknown"))
        return {"ok": True}
    return await db(run)


@admin_router.delete("/staff")
async def admin_delete_all(request: Request):
    """Alles Personal löschen (z.B. am Ende der Saison). Nicht, solange jemandem ein offener Tisch gehört."""
    actor = _actor(request)

    def run():
        n = rt.store.scalar("SELECT COUNT(*) FROM staff") or 0
        res = rt.store.batch([("DELETE FROM staff WHERE NOT EXISTS (SELECT 1 FROM tabs WHERE closed_at IS NULL AND "
                               "owner LIKE 'staff:%')", ()),       # offene Tische: im Löschbefehl selbst geprüft
                              lb.audit_if_changed_stmt(actor, "staff_delete_all", count=n)], transaction=True)
        if n and not res[0].rows_affected:
            n_tabs = rt.store.scalar("SELECT COUNT(*) FROM tabs WHERE closed_at IS NULL AND owner LIKE 'staff:%'") or 0
            raise HTTPException(409, t("err.staff.all_has_tabs", count=n_tabs))
        return {"deleted": res[0].rows_affected}
    return await db(run)


def closing_stmts(store: Store) -> list:
    """Beim Tagesabschluss: alle abmelden, falls so eingestellt (der Ausweis trägt den Stand staff_epoch)."""
    if not mode_on(store) or not logout_at_closing(store):
        return []
    return [("INSERT INTO settings(key, value) VALUES ('staff_epoch', '1') ON CONFLICT(key) DO UPDATE SET "
             "value=CAST(CAST(value AS INTEGER) + 1 AS TEXT)", ())]


# -- Abrechnung pro Person (Tagesabschluss) --------------------------------------------------------------------------
def settlement(store: Store, rows: dict) -> list[dict]:
    """Wer wie viel kassiert hat (Bargeld abgeben): sofort kassierte Bestellungen zählen bei der Person, die sie
    aufgenommen hat (nach Zahlart, auch Teilzahlungen); an offenen Tischen zählt jede Zahlung bei der Person, die sie
    kassiert hat. Dazu das Trinkgeld getrennt. Nur Bestellungen mit Anmeldung (staff_id)."""
    orders = rows["orders"]
    if not any(o.get("staff_id") for o in orders) and not any(p.get("staff_id") for p in rows.get("tab_pay") or []):
        return []
    storno_of: dict[int, int] = defaultdict(int)
    for c in rows["cancels"]:
        storno_of[c["order_id"]] += c["amount_cents"]
    out: dict[int, dict] = {}

    def entry(sid: int, label: str | None) -> dict:
        e = out.setdefault(sid, {"id": sid, "staff": label or "?", "orders": 0, "net": 0,
                                 "by_payment": defaultdict(int), "tips": 0, "tips_by_payment": defaultdict(int)})
        if label:
            e["staff"] = label
        return e
    parts: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for p in rows.get("order_pay") or []:
        parts[p["order_id"]].append((p.get("payment"), p["amount_cents"]))
    for o in orders:
        if not o.get("staff_id"):
            continue
        e = entry(o["staff_id"], o.get("device"))
        e["orders"] += 1
        if o.get("tab_id"):
            continue                                       # Tisch: zählt bei den Zahlungen
        net = o["total_cents"] - storno_of[o["id"]]
        e["net"] += net
        own = o["payment"] if o.get("payment") in lb.PAYMENTS else "none"
        paid = 0
        for kind, amount in parts.get(o["id"], []):
            k = kind if kind in lb.PAYMENTS else own
            e["by_payment"][k] += amount
            paid += amount
        if net - paid:
            e["by_payment"][own] += net - paid
    for p in rows.get("tab_pay") or []:
        if not p.get("staff_id"):
            continue
        e = entry(p["staff_id"], p.get("staff"))
        k = p["payment"] if p.get("payment") in lb.PAYMENTS else "none"
        e["net"] += p["amount_cents"]
        e["by_payment"][k] += p["amount_cents"]
        if p.get("tip_cents"):
            e["tips"] += p["tip_cents"]
            e["tips_by_payment"][k] += p["tip_cents"]
    by_id = {o["id"]: o for o in orders if o.get("staff_id") and not o.get("tab_id")}
    if by_id:
        marks = ",".join("?" * len(by_id))
        for r in store.query(f"SELECT order_id, amount_cents FROM tips WHERE amount_cents>0 AND order_id IN ({marks})",
                             tuple(by_id)):
            o = by_id[r["order_id"]]
            e = entry(o["staff_id"], None)
            k = o["payment"] if o.get("payment") in lb.PAYMENTS else "none"
            e["tips"] += r["amount_cents"]
            e["tips_by_payment"][k] += r["amount_cents"]
    return sorted(({**e, "by_payment": dict(e["by_payment"]), "tips_by_payment": dict(e["tips_by_payment"])}
                   for e in out.values()), key=lambda e: e["staff"].casefold())
