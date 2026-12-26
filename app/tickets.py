"""Ticketing (T69): Vorstellungen mit Saalplan, Ticketarten, Reservationen (Import oder Kasse), Verkauf, Einlass.

Einschalten in der Verwaltung (Kasse & App › Kasse › Zusatzfunktionen); eingerichtet wird es unter «Ticketing»
(Recht «tickets», ab Festleitung, T83). Welche Handhelds Tickets verkaufen oder kontrollieren, steht in den
Gerätefunktionen (T80).

Ticketkategorien (T84): eine Vorlage (Einstellung ticket_types_tpl: Name, Preis, Reihenfolge). Eine neue Vorstellung
bekommt eine Kopie und gilt als «wie Vorlage» (ticket_shows.tpl = 1); wer ihre Kategorien ändert, macht sie zu «eigene».
Ändert sich die Vorlage, lassen sich die künftigen «wie Vorlage»-Vorstellungen nachziehen. Ohne Vorlage (nach dem Update)
übernimmt eine neue Vorstellung wie bisher die Arten der zuletzt bearbeiteten.

Vorstellung wechseln (T87, Einstellung ticket_lock): frei, mit Ticketing-PIN (gesalzener Hash, prüft das Handheld auch
ohne Verbindung) oder mit der PIN einer Person der Festleitung (persönliche Anmeldung; prüft der Pi). Wird die persönliche
Anmeldung ausgeschaltet, gilt die Ticketing-PIN (app/settings_admin.py) – vermerkt in ticket_lock_note für die Übersicht.

Datenmodell (vorbereitet für eine spätere Online-Reservation, FestTICKET): feste IDs für Vorstellung, Ticketart,
Reservation und Platz, Änderungszeit (updated_at) und Herkunft (origin: kasse | import | online).
- ticket_shows: Datum (Pflicht), Zeit, Titel, Saalplan (plan_areas.id: Bereich des Tischplans oder eigener Plan).
- ticket_types: Ticketarten mit Preis pro Vorstellung; die erste ist der Standard (Erwachsene).
- ticket_reservations: Name, Vorname, Telefon, E-Mail, Adresse, Bemerkung – nur, was die Kasse zum Suchen braucht;
  gelöscht mit dem Saisonabschluss.
- ticket_seats: ein Platz einer Vorstellung, reserviert (res_id) und/oder verkauft (order_id). Frei = keine Zeile.
  UNIQUE(show_id, seat): derselbe Platz kann nicht zweimal verkauft werden, auch nicht von zwei Pi zugleich.

Verkauf: eine Bestellung (app/orders.py) mit einer Position pro Platz (Ticketart, Preis, Platz), Kassieren wie gewohnt.
Beim Kassieren wählt die Kasse nur, wie viele der Plätze eine ermässigte Art sind; der Rest ist die erste Art.
Nicht abgeholte Reservationen gibt die Kasse von Hand frei; ab wann das Handheld sie als «nicht abgeholt» zeigt,
steht in der Verwaltung (Minuten vor Beginn). Ticket-Bon pro Platz, auf Wunsch mit QR-Code für den Einlass
(«festpos-ticket:<Code>», einmal entwertbar).
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import re
import secrets
import time
import zipfile
from datetime import date, datetime, timedelta
from xml.etree import ElementTree

from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field, field_validator

from . import device_ids, devices, freibillette, ledger_base as lb
from .core import admin, current_user, db, rt
from .i18n import t
from .store import Stmt, Store, StoreError, nocase, now_iso

admin_router = APIRouter(prefix="/api/admin/tickets", dependencies=[Depends(admin)])
router = APIRouter(prefix="/api/tickets", dependencies=[Depends(devices.phone_only)])

# pro Gerät: Produkte und Tickets | Nur Tickets | nur Einlass, ohne Bestellen (T80; fehlt = Aus)
MODES = ("both", "only", "check")
SELL = ("both", "only")                  # Modi mit Ticketkasse
ORIGINS = ("kasse", "import", "online")
MAX_SEATS = 200                          # Plätze pro Verkauf bzw. Reservation
MAX_IMPORT = 2 * 1024 * 1024
QR_PREFIX = "festpos-ticket:"
LOCKS = ("free", "pin", "lead")          # T87: Vorstellung wechseln frei | mit Ticketing-PIN | mit Personal-PIN
MAX_TYPES = 12
WEEKDAYS = ("common.wd.1", "common.wd.2", "common.wd.3", "common.wd.4", "common.wd.5", "common.wd.6", "common.wd.7")
DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TIME_RE = re.compile(r"^([01][0-9]|2[0-3]):[0-5][0-9]$")       # nur ASCII-Ziffern (start_of liest sie)


def new_id() -> str:
    return secrets.token_hex(8)


def new_code() -> str:
    """Code im QR des Tickets: zufällig, nicht erratbar (wie die Gutscheine)."""
    return secrets.token_urlsafe(12)


# -- Einstellungen ---------------------------------------------------------------------------------------
def enabled(store: Store) -> bool:
    return store.setting("ticket_enabled", "0") == "1"


def per_device(store: Store) -> dict[str, str]:
    try:
        raw = json.loads(store.setting("ticket_devices", "{}") or "{}")
    except ValueError:
        return {}
    return {str(k): v for k, v in raw.items() if v in MODES} if isinstance(raw, dict) else {}


def scope(store: Store) -> str:
    return "devices" if store.setting("ticket_scope", "all") == "devices" else "all"


def check_devices(store: Store) -> set[str] | None:
    """Handhelds mit Ticketkontrolle (T80). None: nie festgelegt – dann kontrolliert jedes Handheld mit Ticketing (wie
    vor T80)."""
    raw = store.setting("ticket_check_devices", "")
    if not raw:
        return None
    try:
        v = json.loads(raw)
    except ValueError:
        return None
    return {str(x) for x in v} if isinstance(v, list) else None


def _device_id(store: Store, cert: dict | None) -> str | None:
    return device_ids.device_id_of(store, cert["serial"]) if cert else None


def device_mode(store: Store, cert: dict | None) -> str:
    """off | both (Produkte und Tickets) | only (Nur Tickets) | check (nur Einlass) für das Handheld mit diesem
    Gerätezertifikat."""
    if not enabled(store):
        return "off"
    if scope(store) == "all":
        return "both"
    return per_device(store).get(_device_id(store, cert) or "", "off")


def may_check(store: Store, cert: dict | None) -> bool:
    """Darf dieses Handheld Tickets am Eingang prüfen (Ticketkontrolle)?"""
    mode = device_mode(store, cert)
    if not enabled(store):
        return False
    from . import staff
    if staff.is_gate():                               # Rolle «Einlass» (T88): prüft an jedem Handheld
        return True
    chk = check_devices(store)
    if chk is None:
        return mode != "off"
    return (_device_id(store, cert) or "") in chk


def release_minutes(store: Store) -> int:
    try:
        return max(0, min(24 * 60, int(store.setting("ticket_release_min", "15") or 15)))
    except ValueError:
        return 15


def qr_on(store: Store) -> bool:
    return store.setting("ticket_qr", "0") == "1"


def vat_code(store: Store) -> str | None:
    """MWST der Tickets: leer = ohne MWST (Eintritte sind oft ausgenommen – der Betreiber entscheidet)."""
    v = store.setting("ticket_vat_code", "")
    return v if v in lb.VAT_CODES else None


def printer_for(store: Store) -> int | None:
    from .orders import default_printer
    try:
        pid = int(store.setting("ticket_printer_id", "0") or 0)
    except ValueError:
        pid = 0
    if pid and store.scalar("SELECT 1 FROM printers WHERE id=?", (pid,)):
        return pid
    return default_printer(store)


def lock_mode(store: Store) -> str:
    """Wie eingestellt: free | pin | lead."""
    v = store.setting("ticket_lock", "free")
    return v if v in LOCKS else "free"


def pin_set(store: Store) -> bool:
    return bool(store.setting("ticket_pin_hash", ""))


def lock_effective(store: Store) -> str:
    """Was am Handheld gilt: «lead» nur mit persönlicher Anmeldung, sonst die Ticketing-PIN (falls gesetzt)."""
    from . import staff
    mode = lock_mode(store)
    if mode == "lead" and not staff.mode_on(store):
        mode = "pin"
    if mode == "pin" and not pin_set(store):
        return "free"
    return mode


def lock_note(store: Store) -> dict | None:
    """Hinweis für die Übersicht: persönliche Anmeldung ausgeschaltet, Sperre auf Ticketing-PIN umgestellt."""
    try:
        v = json.loads(store.setting("ticket_lock_note", "") or "null")
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def template(store: Store) -> list[dict]:
    """Ticketkategorien der Vorlage (T84), in der Reihenfolge am Handheld. Leer = keine Vorlage."""
    try:
        raw = json.loads(store.setting("ticket_types_tpl", "[]") or "[]")
    except ValueError:
        return []
    out = []
    for x in raw if isinstance(raw, list) else []:
        if isinstance(x, dict) and isinstance(x.get("name"), str) and isinstance(x.get("price_cents"), int):
            out.append({"name": x["name"], "price_cents": x["price_cents"]})
    return out[:MAX_TYPES]


def for_phone(store: Store, cert: dict | None) -> dict | None:
    """Für /api/bootstrap: None = kein Ticketing auf diesem Gerät. mode: both | only | check (nur Einlass, startet
    dort) | order (bestellt, verkauft keine Tickets, nur Einlass); check: Ticketkontrolle. lock: Vorstellung wechseln
    (T87) – mit Ticketing-PIN als Salz und Hash, damit das Handheld auch ohne Verbindung prüfen kann."""
    from . import staff
    mode, chk = device_mode(store, cert), may_check(store, cert)
    if staff.is_gate() and chk:                      # Rolle «Einlass» (T88): nur die Einlass-Ansicht
        mode = "check"
    if (mode == "off" or mode == "check") and not chk:
        return None
    lock = lock_effective(store)
    pin = None
    if lock == "pin":                            # Salz, Hash und Länge in einer Abfrage: nie aus zwei PIN-Ständen
        v = {r["key"]: r["value"] for r in store.query(
            "SELECT key, value FROM settings WHERE key IN ('ticket_pin_salt', 'ticket_pin_hash', 'ticket_pin_len')")}
        pin = {"salt": v.get("ticket_pin_salt") or "", "hash": v.get("ticket_pin_hash") or "",
               "length": int(v.get("ticket_pin_len") or 4)}
    return {"mode": "order" if mode == "off" else mode, "check": chk, "qr": qr_on(store), "lock": lock, "pin": pin}


# -- Vorstellungen ---------------------------------------------------------------------------------------
def show_label(show: dict, year: bool = False, lang: str | None = None) -> str:
    """«Sa 13.12. · 14:00» (year: «Sa 13.12.2026 · 14:00»)."""
    try:
        d = date.fromisoformat(show["day"])
    except (TypeError, ValueError):
        return str(show.get("day") or "")
    text = f"{t(WEEKDAYS[d.isoweekday() - 1], lang)} {d.day:02d}.{d.month:02d}.{d.year if year else ''}"
    return f"{text} · {show['time']}" if show.get("time") else text


def start_of(show: dict) -> datetime | None:
    if not show.get("time"):
        return None
    try:
        return datetime.fromisoformat(f"{show['day']}T{show['time']}:00")
    except ValueError:
        return None


def festtag() -> str:
    """Heutiger Festtag (YYYY-MM-DD): beginnt wie überall in FestPOS um DAY_START Uhr, nicht um Mitternacht – eine
    Vorstellung vom Samstagabend gilt um 00:30 noch als heute (Abendkasse, Einlass, «vorbei»)."""
    from .selfuse import day_start
    return day_start()[:10]


def is_past(show: dict, today: str | None = None) -> bool:
    return bool(show.get("closed")) or show["day"] < (today or festtag())


def types_of(store: Store, show_id: str) -> list[dict]:
    return store.query("SELECT id, name, price_cents FROM ticket_types WHERE show_id=? ORDER BY sort, rowid",
                       (show_id,))


def plan_of(store: Store, area_id: int | None) -> dict | None:
    """Saalplan einer Vorstellung: Tische eines Bereichs im Tischplan oder Plätze eines eigenen Plans."""
    if not area_id:
        return None
    a = store.query_one("SELECT * FROM plan_areas WHERE id=?", (area_id,))
    if not a:
        return None
    if a.get("kind") == "ticket":
        rows = store.query("SELECT label, px, py, pw, ph, rot, shape FROM ticket_plan_seats WHERE area_id=? "
                           "ORDER BY py, px, label", (area_id,))
    else:
        rows = store.query("SELECT label, px, py, pw, ph, rot, shape FROM tables WHERE area_id=? AND px IS NOT NULL "
                           "ORDER BY sort, label", (area_id,))
    from .plan import _labels
    return {"id": a["id"], "name": a["name"], "ratio": a["ratio"], "opacity": a["opacity"],
            "image": f"/media/{a['image_id']}" if a.get("image_id") else None, "labels": _labels(a.get("labels")),
            "seats": [{"l": r["label"], "x": r["px"], "y": r["py"], "w": r["pw"], "h": r["ph"], "r": r["rot"] or 0,
                       "s": r["shape"] or "rect"} for r in rows]}


def seat_labels(store: Store, show: dict) -> list[str]:
    """Alle Plätze einer Vorstellung: aus dem Saalplan, ohne Plan alle erfassten Tische/Plätze."""
    plan = plan_of(store, show.get("area_id"))
    if plan is not None:
        return [s["l"] for s in plan["seats"]]
    return [r["label"] for r in store.query("SELECT label FROM tables ORDER BY sort, label")]


def _show(store: Store, show_id: str) -> dict:
    s = store.query_one("SELECT * FROM ticket_shows WHERE id=?", (show_id,))
    if not s:
        raise HTTPException(404, t("err.ticket.show_unknown"))
    return s


def counts(store: Store) -> dict[str, dict]:
    """Pro Vorstellung: reservierte (nicht verkaufte) und verkaufte Plätze."""
    out: dict[str, dict] = {}
    for r in store.query("SELECT show_id, SUM(order_id IS NULL) AS res, SUM(order_id IS NOT NULL) AS sold "
                         "FROM ticket_seats GROUP BY show_id"):
        out[r["show_id"]] = {"reserved": int(r["res"] or 0), "sold": int(r["sold"] or 0)}
    return out


def free_seats(store: Store, show: dict, labels: list[str] | None = None) -> tuple[int, int]:
    """(freie, alle) Plätze im aktuellen Saalplan; belegte Plätze ausserhalb des Plans zählen nicht."""
    labels = seat_labels(store, show) if labels is None else labels
    busy = {nocase(r["seat"]) for r in store.query("SELECT seat FROM ticket_seats WHERE show_id=?", (show["id"],))}
    return sum(1 for x in labels if nocase(x) not in busy), len(labels)


def state(store: Store) -> dict:
    """Verwaltung: Einstellungen, Geräte mit Modus, Vorstellungen mit Ticketarten und Zahlen."""
    per = per_device(store)
    lins = device_ids.lineages(store)
    devs = sorted(({"id": k, "name": x["name"], "mode": per.get(k, "off")} for k, x in lins.items() if not x["removed"]),
                  key=lambda d: (d["name"] or "").lower())
    areas = store.query("SELECT id, name, kind FROM plan_areas ORDER BY kind, sort, name")
    n = counts(store)
    shows = []
    today = festtag()
    for s in store.query("SELECT * FROM ticket_shows ORDER BY day, COALESCE(time, ''), title"):
        free, total = free_seats(store, s)
        c = n.get(s["id"], {"reserved": 0, "sold": 0})
        shows.append({**s, "label": show_label(s, year=True), "types": types_of(store, s["id"]), "seats": total,
                      "reserved": c["reserved"], "sold": c["sold"], "free": free, "past": is_past(s, today),
                      "reservations": store.scalar("SELECT COUNT(*) FROM ticket_reservations WHERE show_id=?",
                                                   (s["id"],)) or 0})
    past_res = store.scalar("SELECT COUNT(*) FROM ticket_reservations WHERE show_id IN "
                            "(SELECT id FROM ticket_shows WHERE day < ? OR closed=1)", (today,)) or 0
    from . import staff
    return {"enabled": enabled(store), "scope": scope(store), "release_min": release_minutes(store), "past_res": past_res,
            "qr": qr_on(store), "vat_code": vat_code(store) or "", "vat_enabled": lb.vat_enabled(store),
            "template": template(store), "lock": lock_mode(store), "pin_set": pin_set(store),
            "staff_on": staff.mode_on(store), "lock_note": lock_note(store),
            "printer_id": int(store.setting("ticket_printer_id", "0") or 0),
            "printers": store.query("SELECT id, name FROM printers ORDER BY id"),
            "devices": devs, "areas": areas, "shows": shows}


# -- Verwaltung: Einstellungen und Vorstellungen ---------------------------------------------------------
class SettingsIn(BaseModel):
    enabled: bool | None = None                                              # None: gleich (ein/aus: Kasse & App, T83)
    scope: str | None = Field(default=None, pattern="^(all|devices)$")       # None: gleich (Geräte: T80)
    devices: dict[str, str] = Field(default_factory=dict, max_length=500)    # Geräte-ID -> off | both | only | check
    release_min: int = Field(default=15, ge=0, le=24 * 60)
    qr: bool = False
    vat_code: str = Field(default="", pattern="^(|normal|reduced|lodging)$")
    printer_id: int = Field(default=0, ge=0)
    lock: str | None = Field(default=None, pattern="^(free|pin|lead)$")      # T87: Vorstellung wechseln
    pin: str | None = Field(default=None, pattern=r"^\d{4,8}$")             # neue Ticketing-PIN


def pin_hash(pin: str) -> tuple[str, str]:
    """Wie die PIN-Sperre der Bestell-App: gesalzener SHA-256 (das Handheld prüft ohne Verbindung)."""
    salt = secrets.token_hex(8)
    return salt, hashlib.sha256((salt + pin).encode()).hexdigest()


def pin_stmts(pin: str) -> list[Stmt]:
    salt, h = pin_hash(pin)
    up = "INSERT INTO settings(key,value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    return [(up, ("ticket_pin_salt", salt)), (up, ("ticket_pin_hash", h)), (up, ("ticket_pin_len", str(len(pin))))]


def lock_stmt(lock: str) -> Stmt:
    """Sperre setzen – «lead» nur, solange die persönliche Anmeldung im selben Schreibbefehl noch an ist."""
    return ("INSERT INTO settings(key,value) SELECT 'ticket_lock', ? WHERE ? <> 'lead' OR EXISTS "
            "(SELECT 1 FROM settings WHERE key='staff_login' AND value='1') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (lock, lock))


def lock_fallback_stmts(actor: str, new_pin: bool) -> list[Stmt]:
    """Persönliche Anmeldung aus (app/settings_admin.py): «lead» wird zur Ticketing-PIN – alles beim Schreiben geprüft,
    auch wenn «lead» erst nach dem Lesen gesetzt wurde. Vermerk und Protokoll nur, wenn wirklich umgestellt wird.
    Fehlt dann die PIN (auch nach den PIN-Befehlen davor im Batch), ist «at» im Protokoll leer und der ganze Batch
    scheitert (staff.CHANGED) – nie ohne Schutz. Der erste Befehl ist dieser Wächter."""
    from . import staff
    lead = "EXISTS (SELECT 1 FROM settings WHERE key='ticket_lock' AND value='lead')"
    has_pin = "EXISTS (SELECT 1 FROM settings WHERE key='ticket_pin_hash' AND value<>'')"
    sql, params = lb.audit_stmt(actor, "ticket_lock_auto", lock="pin", **({"pin": "***"} if new_pin else {}))
    note = json.dumps({"at": now_iso(), "by": actor})
    return [(staff._as_guard(sql, f"SELECT CASE WHEN {has_pin} THEN ? END, ?, ?, ? WHERE {lead}"), params),
            (f"INSERT INTO settings(key,value) SELECT 'ticket_lock_note', ? WHERE {lead} "
             "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (note,)),
            ("UPDATE settings SET value='pin' WHERE key='ticket_lock' AND value='lead'", ())]


def _actor(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "?"


@admin_router.get("")
async def admin_get():
    return await db(state, rt.store)


@admin_router.put("/settings")
async def admin_settings(v: SettingsIn, request: Request):
    from . import auth, staff
    if v.enabled is not None and not auth.has(current_user(request), auth.ADMIN_PERM):
        raise HTTPException(403, t("err.login.forbidden"))       # ein/aus: Kasse & App (nur Admin)

    def run():
        store = rt.store
        if v.lock == "lead" and not staff.mode_on(store):
            raise HTTPException(409, t("err.ticket.lock_staff_off"))
        if v.lock == "pin" and not v.pin and not pin_set(store):
            raise HTTPException(422, t("err.ticket.pin_first"))
        if v.printer_id and not store.scalar("SELECT 1 FROM printers WHERE id=?", (v.printer_id,)):
            raise HTTPException(400, t("err.ticket.printer"))
        if any(m not in (*MODES, "off") for m in v.devices.values()):
            raise HTTPException(422, t("err.ticket.mode"))
        up = "INSERT INTO settings(key,value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        sc = v.scope or scope(store)
        # Geräte nur, wenn mitgeschickt (seit T80 in den Gerätefunktionen) – sonst bleibt die Zuordnung unberührt.
        # Zusammengeführt wird im Schreibbefehl (json_patch; «off» = null entfernt das Gerät): kein gelesener Stand,
        # der eine gleichzeitige Änderung der Gerätefunktionen überschreiben könnte.
        patch = json.dumps({k[:64]: (m if m in MODES else None) for k, m in v.devices.items()}, sort_keys=True)
        merge = ("INSERT INTO settings(key,value) VALUES ('ticket_devices', json_patch('{}', ?)) "
                 "ON CONFLICT(key) DO UPDATE SET value=json_patch(CASE WHEN json_valid(settings.value) "
                 "AND json_type(settings.value)='object' THEN settings.value ELSE '{}' END, ?)", (patch, patch))
        per = {k[:64]: m for k, m in v.devices.items()}
        assign: list[Stmt] = ([(up, ("ticket_scope", sc))] if v.scope else []) + ([merge] if v.devices else [])
        extra: dict = {}
        if v.enabled is not None:
            extra["enabled"] = v.enabled
        if v.lock:
            extra["lock"] = v.lock
        if v.pin:
            extra["pin"] = "***"
        store.batch([*([(up, ("ticket_enabled", "1" if v.enabled else "0"))] if v.enabled is not None else []), *assign,
                     *([device_ids.fn_rev_bump()] if assign else []),
                     (up, ("ticket_release_min", str(v.release_min))), (up, ("ticket_qr", "1" if v.qr else "0")),
                     (up, ("ticket_vat_code", v.vat_code)), (up, ("ticket_printer_id", str(v.printer_id))),
                     *([lock_stmt(v.lock)] if v.lock else []), *(pin_stmts(v.pin) if v.pin else []),
                     lb.audit_stmt(_actor(request), "tickets", scope=sc, devices=per, release_min=v.release_min, qr=v.qr,
                                   vat=v.vat_code, printer=v.printer_id, **extra)],
                    transaction=True)
        return state(store)
    return await db(run)


class TypeIn(BaseModel):
    id: str | None = Field(default=None, max_length=32)
    name: str = Field(min_length=1, max_length=40)
    price_cents: int = Field(ge=0, le=1_000_000)


class ShowIn(BaseModel):
    day: str = Field(pattern=DAY_RE.pattern)
    time: str | None = Field(default=None, max_length=5)
    title: str | None = Field(default=None, max_length=80)
    area_id: int | None = None


class ShowPut(BaseModel):
    day: str | None = Field(default=None, pattern=DAY_RE.pattern)
    time: str | None = Field(default=None, max_length=5)
    title: str | None = Field(default=None, max_length=80)
    area_id: int | None = None
    closed: bool | None = None
    types: list[TypeIn] | None = Field(default=None, min_length=1, max_length=MAX_TYPES)   # eigene Kategorien
    tpl: bool | None = None                    # T84: True = Kategorien wie die Vorlage (types wird dann nicht gelesen)


class TemplateIn(BaseModel):
    types: list[TypeIn] = Field(max_length=MAX_TYPES)              # leer = keine Vorlage
    apply: bool = False                        # auf künftige Vorstellungen «wie Vorlage» übertragen


def _clean_types(items: list[TypeIn]) -> list[str]:
    """Namen bereinigt; leer oder doppelt (gross/klein gleich) -> 422."""
    names = [" ".join(x.name.split()) for x in items]
    if any(not n for n in names) or len({n.casefold() for n in names}) != len(names):
        raise HTTPException(422, t("err.ticket.type_name"))
    return names


def types_stmts(store: Store, sid: str, items: list[dict], guard: str = "") -> list[Stmt]:
    """Kategorien einer Vorstellung setzen. items: {id?, name, price_cents} in der Reihenfolge. Ohne id behält eine Art
    mit gleichem Namen ihre ID (verkaufte Tickets zeigen auf sie). guard: zusätzliche Bedingung (SQL, Parameter sid)
    für jeden Befehl – z.B. «nur solange die Vorstellung noch wie die Vorlage ist»."""
    old = types_of(store, sid)
    by_name = {nocase(x["name"]): x["id"] for x in old}
    known = {x["id"] for x in old}
    cond = f" AND EXISTS (SELECT 1 FROM ticket_shows WHERE id=? AND {guard})" if guard else ""
    g = (sid,) if guard else ()
    keep: list[str] = []
    out: list[Stmt] = []
    for n, x in enumerate(items):
        tid = x.get("id") if x.get("id") in known else by_name.get(nocase(x["name"]))
        if tid and tid not in keep:
            keep.append(tid)
            # als «einfügen oder ändern»: hat eine gleichzeitige Änderung die Kategorie inzwischen gelöscht, entsteht sie
            # wieder (sonst bliebe die Vorstellung ohne Kategorien)
            out.append(("INSERT INTO ticket_types(id, show_id, name, price_cents, sort) "
                        f"SELECT ?,?,?,?,? WHERE 1{cond} ON CONFLICT(id) DO UPDATE SET name=excluded.name, "
                        "price_cents=excluded.price_cents, sort=excluded.sort WHERE ticket_types.show_id=excluded.show_id",
                        (tid, sid, x["name"], x["price_cents"], n, *g)))
        else:
            out.append(("INSERT INTO ticket_types(id, show_id, name, price_cents, sort) "
                        f"SELECT ?,?,?,?,? WHERE 1{cond}", (new_id(), sid, x["name"], x["price_cents"], n, *g)))
    marks = ",".join("?" * len(keep)) or "''"
    # zuerst die übrigen löschen (auch solche, die inzwischen dazugekommen sind), dann ändern und einfügen
    return [(f"DELETE FROM ticket_types WHERE show_id=? AND id NOT IN ({marks}){cond}", (sid, *keep, *g)), *out]


def _clean_time(v: str | None) -> str | None:
    v = (v or "").strip()
    if not v:
        return None
    if not TIME_RE.match(v):
        raise HTTPException(422, t("err.ticket.time"))
    return v


def _check_day(v: str) -> str:
    try:
        date.fromisoformat(v)
    except ValueError:
        raise HTTPException(422, t("err.ticket.day")) from None
    return v


def _check_area(store: Store, area_id: int | None) -> int | None:
    if area_id and not store.scalar("SELECT 1 FROM plan_areas WHERE id=?", (area_id,)):
        raise HTTPException(422, t("err.plan.not_found"))
    return area_id or None


@admin_router.post("/shows")
async def add_show(s: ShowIn, request: Request):
    def run():
        store = rt.store
        sid, ts = new_id(), now_iso()
        tpl = template(store)                                           # T84: Kopie der Vorlage
        types = [(x["name"], x["price_cents"]) for x in tpl]
        if not types:                                                   # ohne Vorlage: die der letzten Vorstellung
            last = store.query_one("SELECT id FROM ticket_shows ORDER BY updated_at DESC, rowid DESC LIMIT 1")
            types = [(x["name"], x["price_cents"]) for x in types_of(store, last["id"])] if last else []
        types = types or [(t("srv.ticket.type_default"), 0)]
        stmts = [("INSERT INTO ticket_shows(id, day, time, title, area_id, origin, updated_at, tpl) VALUES (?,?,?,?,?,?,?,?)",
                  (sid, _check_day(s.day), _clean_time(s.time), " ".join((s.title or "").split()) or None,
                   _check_area(store, s.area_id), "kasse", ts, 1 if tpl else 0))]
        stmts += [("INSERT INTO ticket_types(id, show_id, name, price_cents, sort) VALUES (?,?,?,?,?)",
                   (new_id(), sid, name, price, n)) for n, (name, price) in enumerate(types)]
        stmts.append(lb.audit_stmt(_actor(request), "ticket_show_add", show=sid, day=s.day, time=s.time, title=s.title))
        store.batch(stmts, transaction=True)
        return state(store)
    return await db(run)


@admin_router.put("/shows/{sid}")
async def put_show(sid: str, p: ShowPut, request: Request):
    def run():
        store = rt.store
        _show(store, sid)
        sets, args = ["updated_at=?"], [now_iso()]
        fields = p.model_fields_set
        if p.day is not None:
            sets.append("day=?"), args.append(_check_day(p.day))
        if "time" in fields:
            sets.append("time=?"), args.append(_clean_time(p.time))
        if "title" in fields:
            sets.append("title=?"), args.append(" ".join((p.title or "").split()) or None)
        if "area_id" in fields:
            sets.append("area_id=?"), args.append(_check_area(store, p.area_id))
        if p.closed is not None:
            sets.append("closed=?"), args.append(int(p.closed))
        items: list[dict] | None = None
        if p.tpl:                                         # T84: wie die Vorlage (Kopie, gleiche Namen behalten ihre ID)
            items = template(store)
            if not items:
                raise HTTPException(409, t("err.ticket.tpl_empty"))
            sets.append("tpl=1")
        elif p.types is not None:                         # eigene Kategorien
            names = _clean_types(p.types)
            ids = [x.id for x in p.types if x.id]
            if len(set(ids)) != len(ids):                 # dieselbe Art zweimal: sonst gilt still nur die letzte
                raise HTTPException(422, t("err.ticket.type_name"))
            items = [{"id": x.id, "name": n, "price_cents": x.price_cents} for x, n in zip(p.types, names)]
            sets.append("tpl=0")
        elif p.tpl is False:
            sets.append("tpl=0")
        stmts = [(f"UPDATE ticket_shows SET {', '.join(sets)} WHERE id=?", (*args, sid))]
        if items is not None:
            stmts += types_stmts(store, sid, items)
        stmts.append(lb.audit_stmt(_actor(request), "ticket_show", show=sid,
                                   **p.model_dump(exclude_unset=True, exclude={"types"}),
                                   **({"types": [[x["name"], x["price_cents"]] for x in items]} if items else {})))
        store.batch(stmts, transaction=True)
        return state(store)
    return await db(run)


@admin_router.put("/template")
async def put_template(v: TemplateIn, request: Request):
    """T84: Vorlage der Ticketkategorien speichern; mit apply auch die künftigen Vorstellungen, die noch wie die Vorlage
    sind (vergangene und solche mit eigenen Kategorien nie)."""
    def run():
        store = rt.store
        names = _clean_types(v.types)
        items = [{"name": n, "price_cents": x.price_cents} for x, n in zip(v.types, names)]
        up = "INSERT INTO settings(key,value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        stmts: list[Stmt] = [(up, ("ticket_types_tpl", json.dumps(items, ensure_ascii=False)))]
        marks: list[int] = []                    # Index der «updated_at»-Befehle: gezählt wird, was wirklich geändert wurde
        ids: list[str] = []
        today = festtag()
        # beim Schreiben nochmals geprüft: noch wie die Vorlage, nicht geschlossen, nicht vorbei (today: Datum vom Server)
        guard = f"tpl=1 AND closed=0 AND day >= '{today}'"
        if v.apply and items:
            for s in store.query("SELECT * FROM ticket_shows WHERE tpl=1 AND closed=0 AND day >= ?", (today,)):
                if is_past(s, today):
                    continue
                ids.append(s["id"])
                stmts += types_stmts(store, s["id"], items, guard=guard)
                marks.append(len(stmts))
                stmts.append((f"UPDATE ticket_shows SET updated_at=? WHERE id=? AND {guard}", (now_iso(), s["id"])))
        # Protokoll im selben Schreibbefehl; «applied» zählt dort dieselben Vorstellungen wie die Bedingung oben
        sql, (at, actor, action, details) = lb.audit_stmt(_actor(request), "ticket_template",
                                                          types=[[x["name"], x["price_cents"]] for x in items])
        cnt = (f"(SELECT COUNT(*) FROM ticket_shows WHERE id IN ({','.join('?' * len(ids))}) AND {guard})" if ids else "0")
        stmts.append(("INSERT INTO audit_log(at, actor, action, details) "
                      f"SELECT ?,?,?, json_set(?, '$.applied', {cnt})", (at, actor, action, details, *ids)))
        res = store.batch(stmts, transaction=True)
        applied = sum(1 for i in marks if res[i].rows_affected)
        return {**state(store), "applied": applied}
    return await db(run)


@admin_router.post("/cleanup")
async def cleanup(request: Request):
    """Personendaten der Reservationen vergangener oder geschlossener Vorstellungen löschen – ohne Saisonabschluss
    (wenn es keinen neuen Tagesabschluss zu archivieren gibt). Verkaufte Plätze und Buchungen bleiben."""
    def run():
        store = rt.store
        n = store.scalar("SELECT COUNT(*) FROM ticket_reservations WHERE show_id IN "
                         "(SELECT id FROM ticket_shows WHERE day < ? OR closed=1)", (festtag(),)) or 0
        store.batch([*season_stmts(), lb.audit_stmt(_actor(request), "ticket_cleanup", reservations=n)], transaction=True)
        return {**state(store), "removed": n}
    return await db(run)


@admin_router.delete("/shows/{sid}")
async def delete_show(sid: str, request: Request):
    """Nur ohne verkaufte Tickets – sonst als «vergangen» markieren."""
    def run():
        store = rt.store
        _show(store, sid)
        # Prüfen und Löschen in einem Schritt: ein Verkauf dazwischen verhindert das Löschen (Platz und Bestellung bleiben)
        unsold = "NOT EXISTS (SELECT 1 FROM ticket_seats WHERE show_id=? AND order_id IS NOT NULL)"
        res = store.batch([(f"DELETE FROM ticket_shows WHERE id=? AND {unsold}", (sid, sid)),
                           lb.audit_if_changed_stmt(_actor(request), "ticket_show_delete", show=sid),
                           ("DELETE FROM ticket_seats WHERE show_id=? AND NOT EXISTS (SELECT 1 FROM ticket_shows WHERE id=?)",
                            (sid, sid)),
                           ("DELETE FROM ticket_reservations WHERE show_id=? AND NOT EXISTS "
                            "(SELECT 1 FROM ticket_shows WHERE id=?)", (sid, sid)),
                           ("DELETE FROM ticket_types WHERE show_id=? AND NOT EXISTS (SELECT 1 FROM ticket_shows WHERE id=?)",
                            (sid, sid)),
                           # Freibillette nur für diese Vorstellung (T88): mit ihr weg – sonst gälten sie an jedem Tag
                           ("DELETE FROM ticket_free WHERE show_id=? AND NOT EXISTS (SELECT 1 FROM ticket_shows WHERE id=?)",
                            (sid, sid))], transaction=True)
        if not res[0].rows_affected:
            raise HTTPException(409, t("err.ticket.show_sold"))
        return state(store)
    return await db(run)


# -- Import der Reservationen (CSV oder Excel, eine Datei pro Vorstellung) -------------------------------
COLS = {   # erkannte Spalten (klein, ohne Leer- und Satzzeichen) -> Feld
    "nachname": "name", "name": "name", "familienname": "name", "vorname": "first_name",
    "adresse": "street", "strasse": "street", "plz": "zip", "postleitzahl": "zip", "ort": "city", "wohnort": "city",
    "email": "email", "mail": "email", "telefon": "phone", "tel": "phone", "natel": "phone", "mobile": "phone",
    "handy": "phone", "bemerkung": "note", "bemerkungen": "note", "notiz": "note",
    "plaetze": "seats", "platz": "seats", "sitzplaetze": "seats", "plaetzenr": "seats",
    "vorstdatum": "show_day", "vorstellungsdatum": "show_day", "vorstellung": "show_day", "datum": "show_day",
}


def _key(head: str) -> str:
    h = head.strip().lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
    return re.sub(r"[^a-z0-9]", "", h)


MAX_XLSX_PART = 20 * 1024 * 1024                 # entpackt pro Blatt
MAX_XLSX_TOTAL = 40 * 1024 * 1024                # entpackt insgesamt
MAX_XLSX_COLS = 200                              # Spalten dahinter braucht der Import nicht
MAX_XLSX_CELLS = 1_000_000                       # Zellen aller Zeilen zusammen (auch leere dazwischen)


SHEET_BREAK = ["\x00"]                           # neues Blatt: die Kopfzeile gilt nicht weiter
EXCEL_1900 = date(1899, 12, 30)                  # Tag 0 der Excel-Zahlen (Mac-Dateien mit 1904-System: 1904-01-01)


def _xlsx_rows(raw: bytes) -> tuple[list[list[str]], date]:
    """Alle Blätter einer Excel-Datei (xlsx = ZIP mit XML) als Zeilen mit Text – ohne zusätzliches Paket. Dazu der
    Tag 0 der Datumszahlen (Datumssystem der Datei)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        names = z.namelist()
        used = [0]

        def read(name: str) -> bytes:                # entpackt begrenzt: eine kleine Datei darf nicht riesig werden
            size = z.getinfo(name).file_size
            used[0] += size
            if size > MAX_XLSX_PART or used[0] > MAX_XLSX_TOTAL:
                raise HTTPException(413, t("err.file.too_large"))
            data = z.open(name).read(size + 1)
            if len(data) > size:                     # Angabe im ZIP stimmt nicht
                raise HTTPException(422, t("err.ticket.import_file"))
            return data
        epoch = EXCEL_1900
        if "xl/workbook.xml" in names:
            pr = ElementTree.fromstring(read("xl/workbook.xml")).find("m:workbookPr", ns)
            if pr is not None and (pr.get("date1904") or "").lower() in ("1", "true"):
                epoch = date(1904, 1, 1)
        shared: list[str] = []
        if "xl/sharedStrings.xml" in names:
            root = ElementTree.fromstring(read("xl/sharedStrings.xml"))
            shared = ["".join(x.text or "" for x in si.iter(f"{{{ns['m']}}}t")) for si in root.findall("m:si", ns)]
        out: list[list[str]] = []
        budget = MAX_XLSX_CELLS
        for name in sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n)):
            root = ElementTree.fromstring(read(name))
            for row in root.iter(f"{{{ns['m']}}}row"):
                cells: dict[int, str] = {}
                for c in row.findall("m:c", ns):
                    ref = re.match(r"([A-Z]+)", c.get("r") or "")
                    col = 0
                    for ch in ref.group(1) if ref else "":
                        col = col * 26 + ord(ch) - 64
                    v = c.find("m:v", ns)
                    typ = c.get("t")
                    if typ == "s" and v is not None:
                        text = shared[int(v.text or 0)]
                    elif typ == "inlineStr":
                        text = "".join(x.text or "" for x in c.iter(f"{{{ns['m']}}}t"))
                    else:
                        text = v.text if v is not None and v.text else ""
                    col = (col or len(cells) + 1) - 1
                    if col < MAX_XLSX_COLS:
                        cells[col] = text
                    elif text.strip():                   # nicht still weglassen (z.B. Datum der Vorstellung)
                        raise HTTPException(422, t("err.ticket.import_cols", max=MAX_XLSX_COLS))
                width = max(cells) + 1 if cells else 0
                budget -= width + 1
                if budget < 0:                       # dünn besetzte Riesentabelle: nicht ausbreiten
                    raise HTTPException(413, t("err.file.too_large"))
                out.append([cells.get(i, "") for i in range(width)])
            out.append(SHEET_BREAK)                         # neues Blatt: Kopfzeile neu suchen
        return out, epoch
    except (zipfile.BadZipFile, ElementTree.ParseError, KeyError, ValueError, IndexError):
        raise HTTPException(422, t("err.ticket.import_file")) from None


def _csv_rows(raw: bytes) -> list[list[str]]:
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise HTTPException(422, t("err.ticket.import_file"))
    sample = "\n".join(text.split("\n", 3)[:3])

    def width(d: str) -> int:                        # Felder pro Zeile, Anführungszeichen beachtet
        try:
            return min((len(r) for r in csv.reader(io.StringIO(sample), delimiter=d) if r), default=0)
        except csv.Error:
            return 0
    delim = max(";,\t", key=lambda d: (width(d), sample.count(d)))
    return [list(r) for r in csv.reader(io.StringIO(text), delimiter=delim)]


def _day_of(v: str, epoch: date = EXCEL_1900) -> str | None:
    """Datum aus der Spalte «Vorst. Datum»: 13.12.2026 (auch mit Zeit), 2026-12-13 oder Excel-Zahl (ab epoch)."""
    v = (v or "").strip()
    m = re.search(r"(\d{1,2})\.(\d{1,2})\.(\d{2,4})", v)
    if m:
        y = int(m.group(3))
        try:
            return date(y + 2000 if y < 100 else y, int(m.group(2)), int(m.group(1))).isoformat()
        except ValueError:
            return None
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", v)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:                           # 2026-02-30: wie «30.02.2026» nicht lesbar
            return None
    try:
        n = float(v)
    except ValueError:
        return None
    return (epoch + timedelta(days=int(n))).isoformat() if 20000 < n < 80000 else None


def split_seats(raw: str, known: dict[str, str]) -> tuple[list[str], list[str]]:
    """«C3, C4-C6 / D1» -> (bekannte Plätze in Schreibweise des Plans, unbekannte). known: nocase() -> Beschriftung."""
    found: list[str] = []
    unknown: list[str] = []
    packed = {k.replace(" ", ""): v for k, v in known.items()}     # «Reihe 1 Platz 4» auch als «Reihe1Platz4»

    def take(tok: str) -> bool:
        k = known.get(nocase(" ".join(tok.split()))) or packed.get(nocase(tok.replace(" ", "")))
        if k:
            found.append(k)
        return bool(k)

    if take((raw or "").strip()):                   # ganze Zelle ist ein Platz (auch «A+1» oder «A/1»)
        return found, unknown
    for part in re.split(r"[,;/+\n]|\bund\b", raw or ""):
        part = part.strip()
        if not part or take(part):
            continue
        m = re.match(r"^([A-Za-z]*)\s*(\d+)\s*[-–]\s*([A-Za-z]*)\s*(\d+)$", part)
        if m and (not m.group(3) or nocase(m.group(3)) == nocase(m.group(1))) and int(m.group(4)) >= int(m.group(2)) \
                and int(m.group(4)) - int(m.group(2)) < 100:
            missing = [f"{m.group(1)}{n}" for n in range(int(m.group(2)), int(m.group(4)) + 1)
                       if not take(f"{m.group(1)}{n}")]
            unknown += missing
            continue
        words = part.split()
        if len(words) > 1:                             # «C3 C4»: einzeln
            unknown += [w for w in words if not take(w)]
        else:
            unknown.append(part)
    return list(dict.fromkeys(found)), unknown


def parse_import(rows: list[list[str]], known: dict[str, str], show_day: str, epoch: date = EXCEL_1900) -> dict:
    """Reservationen aus den Zeilen: Kopfzeile suchen (Spalte «Nachname»/«Name» und «Plätze»), nur Zeilen dieser
    Vorstellung (falls es eine Spalte «Vorst. Datum» gibt). Nur übernehmen, was die Kasse braucht."""
    head: dict[str, int] | None = None
    out: list[dict] = []
    unknown: list[str] = []
    columns: list[str] = []
    other_days = bad_days = 0
    for row in rows:
        if row is SHEET_BREAK:
            head = None
            continue
        if not any(c.strip() for c in row):
            continue
        keys = [_key(c) for c in row]
        fields = {COLS[k]: i for i, k in reversed(list(enumerate(keys))) if k in COLS}
        if "name" in fields and "seats" in fields:
            head = fields
            columns = sorted({c.strip() for c, k in zip(row, keys) if k in COLS})
            continue
        if head is None:
            continue

        def cell(f: str, row: list[str] = row, head: dict[str, int] = head) -> str:
            i = head.get(f)
            return " ".join(str(row[i]).split()) if i is not None and i < len(row) else ""

        if "show_day" in head and cell("show_day"):
            d = _day_of(cell("show_day"), epoch)
            if d is None:                            # unlesbar: nicht einfach dieser Vorstellung zuordnen
                bad_days += 1
                continue
            if d != show_day:
                other_days += 1
                continue
        name = cell("name")
        seats, bad = split_seats(cell("seats"), known)
        if not name and not seats and not bad:
            continue
        unknown += bad
        street, place = cell("street"), " ".join(x for x in (cell("zip"), cell("city")) if x)
        out.append({"name": (name or cell("first_name") or "?")[:80], "first_name": cell("first_name")[:60] or None,
                    "phone": cell("phone")[:40] or None, "email": cell("email")[:120] or None,
                    "address": ", ".join(x for x in (street, place) if x)[:160] or None,
                    "note": cell("note")[:300] or None, "seats": seats})
    return {"rows": out, "unknown": unknown, "columns": columns, "other_days": other_days, "bad_days": bad_days}


def import_reservations(store: Store, sid: str, raw: bytes, filename: str, mode: str, commit: bool, actor: str) -> dict:
    show = _show(store, sid)
    rows, epoch = _xlsx_rows(raw) if raw[:2] == b"PK" or filename.lower().endswith(".xlsx") else (_csv_rows(raw), EXCEL_1900)
    labels = seat_labels(store, show)
    known = {nocase(s): s for s in labels}
    p = parse_import(rows, known, show["day"], epoch)
    if not p["columns"]:
        raise HTTPException(422, t("err.ticket.import_head"))
    taken = {nocase(r["seat"]): r for r in store.query(
        "SELECT seat, res_id, order_id FROM ticket_seats WHERE show_id=?", (sid,))}
    blocked = {k for k, r in taken.items() if r["order_id"] or mode == "add"}    # verkauft; ergänzen: auch reserviert
    conflicts: list[str] = []
    used: set[str] = set()
    plan_rows = []
    for r in p["rows"]:
        mine = []
        for s in r["seats"]:
            k = nocase(s)
            if k in blocked or k in used:
                conflicts.append(s)
            else:
                used.add(k)
                mine.append(s)
        plan_rows.append({**r, "seats": mine})
    existing = {"reservations": store.scalar("SELECT COUNT(*) FROM ticket_reservations WHERE show_id=?", (sid,)) or 0,
                "seats": sum(1 for r in taken.values() if not r["order_id"])}
    report = {"reservations": len(plan_rows), "seats": sum(len(r["seats"]) for r in plan_rows),
              "unknown": sorted(set(p["unknown"]))[:50], "conflicts": sorted(set(conflicts))[:50],
              "columns": p["columns"], "other_days": p["other_days"], "bad_days": p["bad_days"], "existing": existing, "mode": mode,
              "plan_seats": len(labels)}
    if not commit:
        return report
    # nichts (kein bekannter Platz) für diese Vorstellung: nicht löschen – auch bei leerem Plan (dann ist jeder Platz
    # unbekannt, und ohne Plätze gäbe es nur Reservationen ohne Platz)
    if mode == "replace" and (not plan_rows or not report["seats"]):
        raise HTTPException(422, t("err.ticket.import_empty"))
    ts = now_iso()
    stmts: list[Stmt] = []
    if mode == "replace":        # bezahlte Plätze (und ihre Reservation) bleiben
        stmts += [("DELETE FROM ticket_seats WHERE show_id=? AND order_id IS NULL", (sid,)),
                  ("DELETE FROM ticket_reservations WHERE show_id=? AND id NOT IN "
                   "(SELECT res_id FROM ticket_seats WHERE show_id=? AND res_id IS NOT NULL)", (sid, sid))]
    for r in plan_rows:
        rid = new_id()
        stmts.append(("INSERT INTO ticket_reservations(id, show_id, name, first_name, phone, email, address, note, "
                      "origin, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,'import',?,?)",
                      (rid, sid, r["name"], r["first_name"], r["phone"], r["email"], r["address"], r["note"], ts, ts)))
        stmts += [("INSERT INTO ticket_seats(id, show_id, seat, res_id, origin, updated_at) VALUES (?,?,?,?,'import',?)",
                   (new_id(), sid, s, rid, ts)) for s in r["seats"]]
    stmts.append(lb.audit_stmt(actor, "ticket_import", show=sid, mode=mode, reservations=report["reservations"],
                               seats=report["seats"], unknown=len(report["unknown"]),
                               conflicts=len(report["conflicts"])))
    store.batch(stmts, transaction=True)
    return {**report, "done": True}


# -- Vorlage für den Import (T85): Excel-Datei ohne zusätzliches Paket ----------------------------------------
# Die Spaltennamen sind das Format des Imports (COLS) und bleiben deshalb in allen Sprachen gleich.
TEMPLATE_HEAD = ("Vorst. Datum", "Nachname", "Vorname", "Adresse", "PLZ", "Ort", "E-Mail", "Telefon", "Plätze", "Bemerkung")
TEMPLATE_WIDTH = (14, 18, 16, 24, 8, 16, 26, 16, 14, 30)


def _xml(v: str) -> str:
    return (v.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;"))


def _col(i: int) -> str:
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def template_xlsx(store: Store) -> bytes:
    """Tabelle mit den Spalten, die der Import erkennt, und zwei Beispielzeilen (Datum der nächsten Vorstellungen).
    Erste Zeile fett und fixiert."""
    today = festtag()
    days = [s["day"] for s in store.query("SELECT * FROM ticket_shows ORDER BY day, COALESCE(time, '')")
            if not is_past(s, today)][:2]
    days = (days + [today, today])[:2]
    ex = [t("srv.ticket.tpl_row1").split("|"), t("srv.ticket.tpl_row2").split("|")]
    rows = [list(TEMPLATE_HEAD)]
    for d, (name, first, street, zip_, city, mail, phone, seats, note) in zip(days, ((x + [""] * 9)[:9] for x in ex)):
        dd = date.fromisoformat(d)
        rows.append([f"{dd.day:02d}.{dd.month:02d}.{dd.year}", name, first, street, zip_, city, mail, phone, seats, note])

    return xlsx_bytes(rows, list(TEMPLATE_WIDTH), t("srv.ticket.tpl_sheet"))


def xlsx_bytes(rows: list[list[str]], widths: list[float], sheet_title: str) -> bytes:
    """Kleine Excel-Datei (eine Tabelle, nur Text): erste Zeile fett und fixiert."""
    def cell(r: int, c: int, v: str) -> str:
        style = ' s="1"' if r == 0 else ""
        return f'<c r="{_col(c)}{r + 1}" t="inlineStr"{style}><is><t xml:space="preserve">{_xml(v)}</t></is></c>'
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
             'state="frozen"/></sheetView></sheetViews><cols>'
             + "".join(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"/>' for i, w in enumerate(widths))
             + "</cols><sheetData>"
             + "".join(f'<row r="{r + 1}">' + "".join(cell(r, c, v) for c, v in enumerate(row) if v) + "</row>"
                       for r, row in enumerate(rows))
             + "</sheetData></worksheet>")
    sheet_name = _xml(sheet_title[:31])
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
            '</Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>'
            '</Relationships>',
        "xl/workbook.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
            'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            f'<sheets><sheet name="{sheet_name}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
            '</Relationships>',
        "xl/styles.xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
            '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
            '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
            '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
            '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
            '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs>'
            '</styleSheet>',
        "xl/worksheets/sheet1.xml": sheet,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


@admin_router.get("/template.xlsx")
async def get_template():
    data = await db(template_xlsx, rt.store)
    name = t("srv.ticket.tpl_file")
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


@admin_router.delete("/lock-note")
async def clear_lock_note(request: Request):
    """Hinweis in der Übersicht (Sperre auf Ticketing-PIN umgestellt) gesehen."""
    def run():
        rt.store.batch([("DELETE FROM settings WHERE key='ticket_lock_note'", ()),
                        lb.audit_stmt(_actor(request), "ticket_lock_note_ack")], transaction=True)
        return {"ok": True}
    return await db(run)


@admin_router.post("/shows/{sid}/import")
async def import_file(sid: str, request: Request, file: UploadFile = File(...),
                      mode: str = Form("replace", pattern="^(replace|add)$"), commit: bool = Form(False)):
    raw = await file.read(MAX_IMPORT + 1)
    if len(raw) > MAX_IMPORT:
        raise HTTPException(413, t("err.file.too_large"))
    return await db(import_reservations, rt.store, sid, raw, file.filename or "", mode, commit, _actor(request))


# -- Handheld ---------------------------------------------------------------------------------------------
def require_mode(store: Store, request: Request) -> dict | None:
    """Ticketkasse: Vorstellungen, Saalplan, Reservationen und Verkauf."""
    from . import staff
    cert = devices.client_cert(request)
    if device_mode(store, cert) not in SELL or staff.is_gate():
        raise HTTPException(403, t("err.ticket.off"))
    return cert


def require_check(store: Store, request: Request) -> None:
    """Ticketkontrolle: Einlass."""
    if not may_check(store, devices.client_cert(request)):
        raise HTTPException(403, t("err.ticket.off"))


def phone_shows(store: Store) -> dict:
    today = festtag()
    out, hidden = [], 0
    for s in store.query("SELECT * FROM ticket_shows ORDER BY day, COALESCE(time, ''), title"):
        if is_past(s, today):
            hidden += 1
            continue
        free, total = free_seats(store, s)
        out.append({"id": s["id"], "label": show_label(s), "title": s["title"], "day": s["day"], "time": s["time"],
                    "free": free, "seats": total,
                    "types": [x["name"] for x in types_of(store, s["id"])[1:]]})
    return {"shows": out, "hidden": hidden}


def phone_show(store: Store, sid: str) -> dict:
    s = _show(store, sid)
    plan = plan_of(store, s.get("area_id"))
    seats = [x["l"] for x in plan["seats"]] if plan else seat_labels(store, s)
    spell = {nocase(x): x for x in seats}         # belegt wie im Plan geschrieben (auch nach «A1» -> «a1»)
    taken: dict[str, dict] = {}
    by_res: dict[str, dict] = {}
    for r in store.query("SELECT seat, res_id, order_id, used_at FROM ticket_seats WHERE show_id=? ORDER BY seat", (sid,)):
        seat = spell.get(nocase(r["seat"]), r["seat"])
        taken[seat] = {"s": "sold" if r["order_id"] else "res", "r": r["res_id"], "u": 1 if r["used_at"] else 0}
        if r["res_id"]:
            b = by_res.setdefault(r["res_id"], {"seats": [], "sold": []})
            b["sold" if r["order_id"] else "seats"].append(seat)
    res = [{**r, **by_res.get(r["id"], {"seats": [], "sold": []})} for r in store.query(
        "SELECT id, name, first_name, phone, email, address, note, origin FROM ticket_reservations WHERE show_id=? "
        "ORDER BY name, first_name", (sid,))]
    start = start_of(s)
    release_at = start - timedelta(minutes=release_minutes(store)) if start else None
    return {"show": {"id": s["id"], "label": show_label(s), "title": s["title"], "day": s["day"], "time": s["time"],
                     "release_at": release_at.isoformat(timespec="minutes") if release_at else None,
                     "release_due": bool(release_at and datetime.now() >= release_at)},
            "types": types_of(store, sid), "plan": plan, "seats": seats, "taken": taken, "reservations": res}


@router.get("/shows")
async def get_shows(request: Request):
    await db(require_mode, rt.store, request)
    return await db(phone_shows, rt.store)


@router.get("/show/{sid}")
async def get_show(sid: str, request: Request):
    await db(require_mode, rt.store, request)
    return await db(phone_show, rt.store, sid)


class UnlockIn(BaseModel):
    lead_id: int = Field(ge=1)
    pin: str = Field(pattern=r"^\d{4,6}$")


@router.post("/unlock")
async def unlock(b: UnlockIn, request: Request):
    """T87: Vorstellung wechseln mit der PIN einer Person der Festleitung (persönliche Anmeldung). Der Pi prüft."""
    from . import staff
    cert = await db(require_mode, rt.store, request)

    def run():
        store = rt.store
        if not staff.mode_on(store):
            raise HTTPException(409, t("err.staff.off"))
        dev = _device_id(store, cert) or "?"
        r = staff._verify(store, b.lead_id, b.pin, dev)
        if r["role"] != "lead":
            raise HTTPException(403, t("err.staff.lead_only"))
        return {"ok": True, "id": r["id"], "label": staff.label_of(store, r["id"]), "proof": unlock_proof(r["id"], dev)}
    return await db(run)


UNLOCK_SECONDS = 600


def _unlock_sig(lead_id: int, dev: str, exp: int) -> str:
    from . import staff
    return hmac.new(staff._key(), f"tkunlock\0{lead_id}\0{dev}\0{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def unlock_proof(lead_id: int, dev: str) -> str:
    """Nachweis der Freigabe (eigener Zweck, kein Ausweis): nur damit nennt das Protokoll die Festleitung."""
    exp = int(time.time()) + UNLOCK_SECONDS
    return f"{lead_id}:{exp}:{_unlock_sig(lead_id, dev, exp)}"


def unlock_ok(proof: str | None, lead_id: int | None, dev: str) -> bool:
    try:
        lid, exp, sig = (proof or "").split(":")
        lid_i, exp_i = int(lid), int(exp)
    except ValueError:
        return False
    return (lid_i == lead_id and exp_i >= time.time() and sig.isascii()
            and hmac.compare_digest(sig, _unlock_sig(lid_i, dev, exp_i)))


class SwitchIn(BaseModel):
    from_id: str | None = Field(default=None, max_length=32)
    to_id: str = Field(max_length=32)
    how: str = Field(pattern="^(pin|lead|self)$")
    lead_id: int | None = Field(default=None, ge=1)
    proof: str | None = Field(default=None, max_length=120)          # aus /unlock


@router.post("/switch")
async def switched(b: SwitchIn, request: Request):
    """T87: Protokoll – Vorstellung am Handheld mit PIN gewechselt (Gerät, Person, von -> nach)."""
    from . import staff
    cert = await db(require_mode, rt.store, request)

    def run():
        store = rt.store

        def label(sid: str | None) -> str | None:
            row = store.query_one("SELECT * FROM ticket_shows WHERE id=?", (sid,)) if sid else None
            return show_label(row) if row else None
        me = staff.current()                         # angemeldete Person (Festleitung wechselt ohne PIN)
        extra: dict = {}
        if b.how == "lead":                          # die Festleitung nur mit Nachweis der Freigabe nennen
            if b.lead_id and unlock_ok(b.proof, b.lead_id, _device_id(store, cert) or "?"):
                extra["by"] = staff.label_of(store, b.lead_id)
            else:
                extra["unverified"] = True
        elif b.how == "self" and me:
            extra["by"] = me["label"]
        lb.audit(store, _who(request), "ticket_switch", device=(cert or {}).get("name"), how=b.how, **extra,
                 **({"from": label(b.from_id)} if b.from_id else {}), to=label(b.to_id))
        return {"ok": True}
    return await db(run)


class ResIn(BaseModel):
    show_id: str = Field(max_length=32)
    name: str = Field(min_length=1, max_length=80)
    first_name: str | None = Field(default=None, max_length=60)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=160)
    note: str | None = Field(default=None, max_length=300)
    seats: list[str] = Field(default_factory=list, max_length=MAX_SEATS)


class ResPut(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    first_name: str | None = Field(default=None, max_length=60)
    phone: str | None = Field(default=None, max_length=40)
    email: str | None = Field(default=None, max_length=120)
    address: str | None = Field(default=None, max_length=160)
    note: str | None = Field(default=None, max_length=300)
    seats: list[str] | None = Field(default=None, max_length=MAX_SEATS)   # alle nicht verkauften Plätze (ersetzt)


def _who(request: Request) -> str:
    cert = devices.client_cert(request)
    return f"device:{cert['name'] if cert else '?'}"


def clean_seats(store: Store, show: dict, seats: list[str], strict: bool = True) -> list[str]:
    """Plätze in der Schreibweise des Plans, jeder nur einmal; unbekannte: 422 (strict=False: wie gesendet – für einen
    schon gebuchten Verkauf, dessen Platz inzwischen nicht mehr im Plan steht)."""
    known = {nocase(s): s for s in seat_labels(store, show)}
    out: list[str] = []
    for raw in seats:
        k = known.get(nocase(" ".join(raw.split()))) or (None if strict else " ".join(raw.split()))
        if not k:
            raise HTTPException(422, t("err.ticket.seat_unknown", seat=raw[:20]))
        if k not in out:
            out.append(k)
    return out


def _opt(v: str | None) -> str | None:
    return " ".join((v or "").split()) or None


def _batch(store: Store, stmts: list) -> None:
    """Schreiben; ein inzwischen belegter Platz (UNIQUE show_id, seat): 409."""
    try:
        store.batch(stmts, transaction=True)
    except StoreError as e:
        if e.is_unique_violation:
            raise HTTPException(409, t("err.ticket.seat_taken")) from None
        if "NOT NULL" in str(e) and "show_id" in str(e):  # Reservation inzwischen gelöscht
            raise HTTPException(404, t("err.ticket.res_unknown")) from None
        if "NOT NULL" in str(e) and "updated_at" in str(e):   # Plätze inzwischen anders (put_reservation)
            raise HTTPException(409, t("err.ticket.res_changed")) from None
        raise


def add_reservation(store: Store, r: ResIn, who: str) -> dict:
    show = _show(store, r.show_id)
    if is_past(show):
        raise HTTPException(409, t("err.ticket.show_past"))
    seats = clean_seats(store, show, r.seats)
    rid, ts = new_id(), now_iso()
    # inzwischen vorbei oder abgeschlossen (Personendaten schon gelöscht): show_id NULL -> NOT NULL, nichts gespeichert
    stmts: list[Stmt] = [("INSERT INTO ticket_reservations(id, show_id, name, first_name, phone, email, address, note, origin, "
              "created_at, updated_at) VALUES (?,(SELECT id FROM ticket_shows WHERE id=? AND closed=0 AND day>=?),"
              "?,?,?,?,?,?,'kasse',?,?)",
              (rid, r.show_id, festtag(), _opt(r.name) or "?", _opt(r.first_name), _opt(r.phone), _opt(r.email), _opt(r.address),
               _opt(r.note), ts, ts))]
    stmts += [("INSERT INTO ticket_seats(id, show_id, seat, res_id, origin, updated_at) VALUES (?,?,?,?,'kasse',?)",
               (new_id(), r.show_id, s, rid, ts)) for s in seats]
    stmts.append(lb.audit_stmt(who, "ticket_res_add", show=r.show_id, res=rid, seats=seats))
    try:
        _batch(store, stmts)
    except HTTPException as e:
        if e.status_code == 404:                     # die Vorstellung, nicht die Reservation
            raise HTTPException(409, t("err.ticket.show_past")) from None
        raise
    return {"id": rid, **phone_show(store, r.show_id)}


def put_reservation(store: Store, rid: str, p: ResPut, who: str) -> dict:
    r = store.query_one("SELECT * FROM ticket_reservations WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404, t("err.ticket.res_unknown"))
    ts = now_iso()
    sets: list[str] = ["updated_at=?"]
    args: list[str | None] = [ts]
    for f in ("name", "first_name", "phone", "email", "address", "note"):
        if f in p.model_fields_set:
            v = _opt(getattr(p, f))
            if f == "name" and not v:
                raise HTTPException(422, t("err.ticket.res_name"))
            sets.append(f"{f}=?")
            args.append(v)
    stmts: list[Stmt] = [(f"UPDATE ticket_reservations SET {', '.join(sets)} WHERE id=?", (*args, rid))]
    change = {}
    if p.seats is not None:
        show = _show(store, r["show_id"])
        want = clean_seats(store, show, p.seats)
        have = [x["seat"] for x in store.query("SELECT seat FROM ticket_seats WHERE res_id=? AND order_id IS NULL "
                                               "ORDER BY id", (rid,))]
        # nur, wenn die Plätze beim Schreiben noch so sind wie gelesen (sonst updated_at NULL -> 409, nichts geändert)
        state = ("(SELECT COALESCE(group_concat(seat, char(31)), '') FROM (SELECT seat FROM ticket_seats "
                 "WHERE res_id=? AND order_id IS NULL ORDER BY id))")
        stmts[0] = (f"UPDATE ticket_reservations SET {', '.join([*sets[1:], f'updated_at=(SELECT ? WHERE {state}=?)'])} "
                    "WHERE id=?", (*args[1:], ts, rid, "\x1f".join(have), rid))
        want_k = {nocase(x) for x in want}
        have_k = {nocase(x) for x in have}
        gone = [s for s in have if nocase(s) not in want_k]
        new = [s for s in want if nocase(s) not in have_k]
        stmts += [("DELETE FROM ticket_seats WHERE res_id=? AND seat=? AND order_id IS NULL", (rid, s)) for s in gone]
        # Reservation inzwischen gelöscht: show_id NULL -> NOT NULL schlägt fehl, keine Plätze ohne Reservation
        stmts += [("INSERT INTO ticket_seats(id, show_id, seat, res_id, origin, updated_at) VALUES "
                   "(?,(SELECT show_id FROM ticket_reservations WHERE id=?),?,?,'kasse',?)",
                   (new_id(), rid, s, rid, ts)) for s in new]
        change = {"removed": gone, "added": new}
    stmts.append(lb.audit_stmt(who, "ticket_res", res=rid, show=r["show_id"], fields=sorted(p.model_fields_set), **change))
    _batch(store, stmts)
    return phone_show(store, r["show_id"])


def delete_reservation(store: Store, rid: str, release: bool, who: str) -> dict:
    """Reservation löschen bzw. nicht abgeholt freigeben: die nicht bezahlten Plätze sind wieder frei. Schon bezahlte
    Plätze bleiben verkauft (die Reservation bleibt dann mit ihnen bestehen)."""
    r = store.query_one("SELECT * FROM ticket_reservations WHERE id=?", (rid,))
    if not r:
        raise HTTPException(404, t("err.ticket.res_unknown"))
    store.batch([("DELETE FROM ticket_seats WHERE res_id=? AND order_id IS NULL", (rid,)),
                 ("DELETE FROM ticket_reservations WHERE id=? AND NOT EXISTS "
                  "(SELECT 1 FROM ticket_seats WHERE res_id=?)", (rid, rid)),
                 # ohne Namen: das Protokoll bleibt nach dem Saisonabschluss, die Personendaten nicht
                 lb.audit_stmt(who, "ticket_release" if release else "ticket_res_delete", res=rid,
                               show=r["show_id"])], transaction=True)
    return phone_show(store, r["show_id"])


@router.post("/reservations")
async def post_reservation(r: ResIn, request: Request):
    await db(require_mode, rt.store, request)
    return await db(add_reservation, rt.store, r, _who(request))


@router.put("/reservations/{rid}")
async def update_reservation(rid: str, p: ResPut, request: Request):
    await db(require_mode, rt.store, request)
    return await db(put_reservation, rt.store, rid, p, _who(request))


@router.delete("/reservations/{rid}")
async def remove_reservation(rid: str, request: Request, release: bool = False):
    await db(require_mode, rt.store, request)
    return await db(delete_reservation, rt.store, rid, release, _who(request))


# -- Verkauf (aufgerufen von main.py: /api/tickets/sell) --------------------------------------------------
class SellIn(BaseModel):
    client_uuid: str = Field(min_length=8, max_length=64)
    show_id: str = Field(max_length=32)
    seats: list[str] = Field(min_length=1, max_length=MAX_SEATS)
    counts: dict[str, int] = Field(default_factory=dict, max_length=12)    # Ticketart -> Anzahl (ohne die erste)
    device: str | None = Field(default=None, max_length=40)
    test: bool = False
    payment: str | None = Field(default=None, pattern=r"^(cash|card|twint|other)$")
    client_total: int | None = Field(default=None, ge=0, le=100_000_000)
    client_at: int | None = None
    staff: str | None = Field(default=None, max_length=1200)   # Ausweis der Person (app/staff.py)

    @field_validator("client_uuid")
    @classmethod
    def _uuid(cls, v: str) -> str:                   # wie create_order: ohne Leerzeichen, sonst fehlt der Bezug
        v = v.strip()
        if len(v) < 8:
            raise ValueError("client_uuid")
        return v


def plan_sale(store: Store, s: SellIn) -> tuple[list[dict], list, list[list]]:
    """(Positionen für create_order, Schreibbefehle für die Plätze, Prüfwert-Teile). Ermässigte Arten nach Anzahl,
    der Rest ist die erste Art. Ein schon verkaufter Platz: 409 (auch wenn ein anderer Pi schneller war: UNIQUE)."""
    show = _show(store, s.show_id)
    mine = store.scalar("SELECT id FROM orders WHERE client_uuid=?", (s.client_uuid,))   # nochmals gesendet
    if is_past(show) and not s.test and not mine:    # schon verkauft: die Antwort ging verloren – gleich zurückgeben
        raise HTTPException(409, t("err.ticket.show_past"))
    seats = clean_seats(store, show, s.seats, strict=not mine)   # Wiederholung: create_order vergleicht den Prüfwert
    types = types_of(store, s.show_id)
    if not types:
        raise HTTPException(409, t("err.ticket.no_types"))
    by_id = {x["id"]: x for x in types}
    if any(k not in by_id or v < 0 for k, v in s.counts.items()):
        raise HTTPException(422, t("err.ticket.counts"))
    reduced = [(by_id[x["id"]], s.counts.get(x["id"], 0)) for x in types[1:]]
    first_n = len(seats) - sum(n for _, n in reduced)
    if first_n < 0:
        raise HTTPException(422, t("err.ticket.counts"))
    kinds = [types[0]] * first_n + [x for x, n in reduced for _ in range(n)]
    sold = {nocase(r["seat"]): r for r in store.query(
        f"SELECT id, seat, res_id, order_id FROM ticket_seats WHERE show_id=? AND seat IN ({','.join('?' * len(seats))})",
        (s.show_id, *seats))}
    if any(sold.get(nocase(x), {}).get("order_id") not in (None, mine) for x in seats):
        raise HTTPException(409, t("err.ticket.seat_taken"))
    label = show_label(show, year=True)
    if show.get("title"):
        label = f"{label} · {show['title']}"
    word = t("common.word.seat")
    vat = vat_code(store) if lb.vat_enabled(store) else None
    rate = lb.vat_rates_on(store).get(vat) if vat else None
    ts = now_iso()
    items: list[dict] = []
    stmts: list[Stmt] = []
    key: list[list] = []
    for seat, kind in zip(seats, kinds):
        tid = new_id()
        prev = sold.get(nocase(seat))
        items.append({"ticket_id": None if s.test else tid, "name": kind["name"], "price_cents": kind["price_cents"],
                      "options": f"{label} · {word} {seat}", "vat_code": vat if rate is not None else None,
                      "vat_bp": rate, "seat": seat})
        key.append([s.show_id, nocase(seat), kind["id"]])
        if s.test:                                   # Übung: nichts buchen
            continue
        if prev:
            stmts.append(("DELETE FROM ticket_seats WHERE id=? AND order_id IS NULL", (prev["id"],)))
        # Vorstellung inzwischen gelöscht oder abgeschlossen: show_id NULL -> NOT NULL schlägt fehl, nichts gebucht
        stmts.append(("INSERT INTO ticket_seats(id, show_id, seat, res_id, order_id, type_id, code, origin, updated_at) "
                      "VALUES (?,(SELECT id FROM ticket_shows WHERE id=? AND closed=0),?,"
                      "(SELECT id FROM ticket_reservations WHERE id=?),"     # inzwischen freigegeben: ohne Bezug
                      "(SELECT id FROM orders WHERE client_uuid=?),?,?,'kasse',?)",
                      (tid, s.show_id, seat, prev["res_id"] if prev else None, s.client_uuid, kind["id"], new_code(), ts)))
    return items, stmts, key


# -- Einlass ----------------------------------------------------------------------------------------------
class CheckIn(BaseModel):
    code: str = Field(min_length=1, max_length=200)
    other_day: bool = False                          # R10: Ticket eines anderen Tages trotzdem einlassen (bestätigt)


def check_code(store: Store, raw: str, who: str, other_day: bool = False) -> dict:
    """Ticket am Eingang prüfen und entwerten: valid | used (mit Zeit) | unknown | cancelled (storniert) |
    other_day (R10: für einen anderen Tag – nicht entwertet, bis die Kontrolle es bestätigt). Ein Freibillett
    («festpos-free:…», T88) prüft app/freibillette.check."""
    code = raw.strip()
    if code.startswith(freibillette.PREFIX):
        return freibillette.check(store, code[len(freibillette.PREFIX):], who)
    if code.startswith(QR_PREFIX):
        code = code[len(QR_PREFIX):]
    r = store.query_one("SELECT ts.*, sh.day, sh.time, sh.title, ty.name AS type_name FROM ticket_seats ts "
                        "JOIN ticket_shows sh ON sh.id=ts.show_id LEFT JOIN ticket_types ty ON ty.id=ts.type_id "
                        "WHERE ts.code=?", (code,))
    if not r:                                        # storniert und der Platz wieder frei bzw. neu verkauft
        v = store.query_one("SELECT v.seat, sh.day, sh.time, sh.title FROM ticket_void_codes v "
                            "JOIN ticket_shows sh ON sh.id=v.show_id WHERE v.code=?", (code,))
        if v:
            return {"state": "cancelled", "seat": v["seat"], "show": show_label(v), "title": v["title"], "type": None,
                    "today": v["day"] == festtag()}
        return {"state": "unknown"}
    info = {"seat": r["seat"], "show": show_label(r), "title": r["title"], "type": r["type_name"],
            "today": r["day"] == festtag()}
    if not r["order_id"]:
        return {"state": "cancelled", **info}
    if r["used_at"]:
        return {"state": "used", "used_at": r["used_at"], **info}
    if not info["today"] and not other_day:
        return {"state": "other_day", "day": r["day"], **info}
    ts = now_iso()
    # nur entwerten, solange der Platz noch so verkauft ist wie gelesen (ein Storno dazwischen setzt den Code zurück)
    res = store.batch([("UPDATE ticket_seats SET used_at=?, updated_at=? WHERE id=? AND used_at IS NULL AND code=? "
                        "AND order_id=?", (ts, ts, r["id"], code, r["order_id"])),
                       lb.audit_if_changed_stmt(who, "ticket_check", seat=r["seat"], show=r["show_id"],
                                                **({"other_day": True} if not info["today"] else {}))],
                      transaction=True)
    if not res[0].rows_affected:
        now = store.query_one("SELECT used_at, code, order_id FROM ticket_seats WHERE id=?", (r["id"],))
        if not now or now["code"] != code or not now["order_id"]:
            return {"state": "cancelled", **info}
        return {"state": "used", "used_at": now["used_at"], **info}
    return {"state": "valid", **info}


@router.post("/check")
async def post_check(c: CheckIn, request: Request):
    await db(require_check, rt.store, request)
    return await db(check_code, rt.store, c.code, _who(request), c.other_day)


@router.get("/gate")
async def get_gate(request: Request):
    """Einlass: jetzige Vorstellung, eingelassen / verkauft, Eintritte mit Freibillett (T88)."""
    await db(require_check, rt.store, request)
    return await db(freibillette.gate_stats, rt.store)


# -- Storno und Saisonabschluss -----------------------------------------------------------------------------
def storno_stmts(store: Store, item_ids: list[int]) -> list:
    """Storno von Ticket-Positionen: der Platz ist wieder frei – oder wieder reserviert, wenn er zu einer Reservation
    gehörte. Noch nicht gedruckte Ticket-Bons werden zurückgehalten."""
    if not item_ids:
        return []
    marks = ",".join("?" * len(item_ids))
    tids = [r["ticket_id"] for r in store.query(
        f"SELECT ticket_id FROM order_items WHERE id IN ({marks}) AND ticket_id IS NOT NULL", tuple(item_ids))]
    if not tids:
        return []
    ts = now_iso()
    tm = ",".join("?" * len(tids))
    return [(f"INSERT OR IGNORE INTO ticket_void_codes(code, show_id, seat, voided_at) SELECT code, show_id, seat, ? "
             f"FROM ticket_seats WHERE id IN ({tm}) AND code IS NOT NULL", (ts, *tids)),  # bleibt erkennbar
            (f"UPDATE ticket_seats SET order_id=NULL, type_id=NULL, code=NULL, used_at=NULL, updated_at=? "
             f"WHERE id IN ({tm}) AND res_id IS NOT NULL", (ts, *tids)),
            (f"DELETE FROM ticket_seats WHERE id IN ({tm}) AND res_id IS NULL", tuple(tids)),
            (f"UPDATE print_jobs SET status='cancelled', error_code='storno' WHERE kind='ticket' "
             f"AND status IN ('pending','failed') AND item_id IN ({marks})", tuple(item_ids))]


def season_stmts(today: str | None = None) -> list:
    """Saisonabschluss: Personendaten der Reservationen vergangener Vorstellungen löschen (die verkauften Plätze und
    Bestellungen bleiben, nur ohne Bezug zur Person)."""
    day = today or festtag()
    past = "SELECT id FROM ticket_shows WHERE day < ? OR closed=1"
    return [(f"DELETE FROM ticket_seats WHERE order_id IS NULL AND show_id IN ({past})", (day,)),
            (f"UPDATE ticket_seats SET res_id=NULL WHERE show_id IN ({past})", (day,)),
            (f"DELETE FROM ticket_reservations WHERE show_id IN ({past})", (day,)),
            (f"DELETE FROM ticket_void_codes WHERE show_id IN ({past})", (day,)),
            *freibillette.season_stmts(day)]                 # T88: Freibillette vergangener Vorstellungen
