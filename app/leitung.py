"""Leitung abgeben, wenn der Pi mit der Leitung die Handhelds nicht bedienen kann (Konzept «Bedienbarkeit», Stufe 1).

keepalived gibt die VIP dem Pi, der Raft-Leader ist und druckt. Ob er die Handhelds überhaupt annehmen kann, prüft
keepalived nicht: Fehlt diesem Pi die Geräte-CA (device-ca.crt) oder hat er andere Zertifikate als die übrigen Pi,
bleiben alle Handhelds gesperrt bzw. «offline» – und können selbst nichts tun. Darum meldet jeder Pi den anderen
seinen Zustand (in /api/internal/node, alle 10 s, nur im Arbeitsspeicher – nie in die Datenbank, T9), und der Leader
gibt die Leitung selbst ab, sobald er nicht bedienbar ist und ein anderer Pi es ist.

Regeln:
- Nur der Leader handelt, und nur bei sich selbst (rqlite nimmt «POST /leader» nur am Leader an).
- Erst nach zwei Durchläufen hintereinander (etwa 20 s), höchstens einmal in SPERRFRIST, nur an einen Pi, der sich
  selbst als bedienbar gemeldet hat (frische Antwort). Sind alle Pi nicht bedienbar, bleibt alles, wie es ist.
- Ein Pi ohne Zustandsbericht (ältere Version, nicht erreichbar) wird weder beschuldigt noch als Ziel gewählt.
- Ziel ist nur ein Pi, den rqlite selbst als erreichbar und stimmberechtigt meldet (der Bericht kommt von der App;
  dass dort auch rqlite läuft, zeigt er nicht). Ein Pi, an den die Abgabe gerade gescheitert ist, kommt während der
  SPERRFRIST nicht mehr in Frage – der nächste wird versucht.
- Die Abgabe wartet, bis rqlite sie bestätigt («?wait»); erst dann gilt sie als erfolgt (Protokoll, Sperrfrist).
  Eine gescheiterte Abgabe steht als solche im Protokoll.
- Abweichende Zertifikate: nicht bedienbar ist nur, wer von den beiden anderen abweicht, die übereinstimmen. Sind nur
  zwei Pi erreichbar und unterschiedlich, kann niemand sagen, welcher richtig ist: nur Warnung.

Stufe 2 (App des Leaders hängt) erledigt deploy/festpos-leitwache auf dem Leader selbst; Stufe 3 (Drucker) ist nur
eine Warnung (status.py).
"""
from __future__ import annotations

import base64
import hashlib
import http.client
import json
import logging
import os
import threading
import time

from . import ledger_base as lb
from .core import Config, rt

log = logging.getLogger("festpos.leitung")

SPERRFRIST = 120.0          # Sekunden: höchstens ein Wechsel pro Pi in dieser Zeit (auch nach dem Knopf)
ROUNDS = 2                  # so viele Durchläufe hintereinander «nicht bedienbar», bevor die Leitung wechselt
REPORT_MAX_AGE = 30.0       # Zustandsbericht eines anderen Pi so lange verwenden

_lock = threading.Lock()
_state: dict = {"bad_rounds": 0, "last": 0.0, "failed": {}}
_cert_cache: dict = {}


def _fp(path: str) -> str | None:
    """SHA-256 des (ersten) Zertifikats in einer PEM-Datei, gekürzt; None: Datei fehlt oder unlesbar."""
    try:
        text = open(path, encoding="ascii", errors="replace").read()
    except OSError:
        return None
    start, end = text.find("-----BEGIN CERTIFICATE-----"), text.find("-----END CERTIFICATE-----")
    if start < 0 or end < 0:
        return None
    try:
        der = base64.b64decode("".join(text[start + 27:end].split()))
    except ValueError:
        return None
    return hashlib.sha256(der).hexdigest()[:16]


def serve_report() -> dict:
    """Zustand dieses Pi für die anderen: Gerätezertifikate an, Geräte-CA vorhanden, Abdrücke von Geräte-CA und
    Server-Zertifikat. Die Abdrücke einmal beim ersten Aufruf: so, wie der Server sie beim Start geladen hat."""
    if not _cert_cache:
        _cert_cache.update(
            ca_fp=_fp(os.environ.get("FESTPOS_DEVICE_CA", "/etc/festpos/tls/device-ca.crt")),
            srv_fp=_fp(os.environ.get("FESTPOS_TLS_CERT", "/etc/festpos/tls/server.crt")))
    return {"certs": Config.phone_certs, "ca": not Config.phone_certs_missing, **_cert_cache}


def _fresh_reports() -> dict[str, dict]:
    """Zustandsbericht pro Pi: dieser selbst und alle anderen mit frischer Antwort, die einen haben."""
    out = {Config.node: serve_report()}
    for n in list(rt.monitor.peers):                 # Config.peers sind Adressen; die Antworten kennen den Namen
        if n == Config.node:
            continue
        p = rt.monitor.peer(n, REPORT_MAX_AGE)
        rep = ((p or {}).get("data") or {}).get("serve")
        if isinstance(rep, dict):
            out[n] = rep
    return out


def _odd(reports: dict[str, dict], key: str) -> set[str]:
    """Pi, deren Abdruck (key) von dem abweicht, den mindestens zwei andere gemeinsam haben."""
    vals = {n: r.get(key) for n, r in reports.items() if r.get(key)}
    out = set()
    for n, v in vals.items():
        others = [w for m, w in vals.items() if m != n]
        if len(others) >= 2 and len(set(others)) == 1 and others[0] != v:
            out.add(n)
    return out


def assess(reports: dict[str, dict]) -> dict:
    """{bad: {Pi: Grund}, differ: [Schlüssel, die sich unterscheiden, ohne dass klar ist, wer abweicht]}.
    Grund: ca_missing | ca_differs | srv_differs."""
    bad: dict[str, str] = {}
    with_certs = {n: r for n, r in reports.items() if r.get("certs", True)}
    for n, r in with_certs.items():
        if not r.get("ca", True):
            bad[n] = "ca_missing"
    # Geräte-CA nur unter den Pi mit Gerätezertifikaten; das Server-Zertifikat unter allen (auch wenn die CA fehlt)
    for n in _odd(with_certs, "ca_fp"):
        bad.setdefault(n, "ca_differs")
    for n in _odd(reports, "srv_fp"):
        bad.setdefault(n, "srv_differs")
    differ = []
    for key, group in (("ca_fp", with_certs), ("srv_fp", reports)):
        vals = {r.get(key) for n, r in group.items() if r.get(key) and n not in bad}
        if len(vals) > 1:
            differ.append(key)
    return {"bad": bad, "differ": differ}


def candidates(me: str, reports: dict[str, dict], reachable: set[str] | None = None,
               skip: set[str] | frozenset[str] = frozenset()) -> list[str]:
    """Mögliche Ziele, nach Namen: andere Pi, die sich als bedienbar gemeldet haben, die rqlite als erreichbar meldet
    (reachable; None: unbekannt, nicht einschränken) und an die die Abgabe nicht gerade gescheitert ist (skip)."""
    bad = assess(reports)["bad"]
    return sorted(n for n in reports if n != me and n not in bad and n not in skip
                  and (reachable is None or n in reachable))


def decide(me: str, leader: bool, reports: dict[str, dict], bad_rounds: int, last: float, now: float,
           reachable: set[str] | None = None, skip: set[str] | frozenset[str] = frozenset()) -> tuple[str | None, int]:
    """Reine Entscheidung (für die Tests): -> (Ziel-Pi oder None, neue Zahl der Durchläufe «nicht bedienbar»)."""
    if not leader:
        return None, 0
    res = assess(reports)
    if me not in res["bad"]:
        return None, 0
    good = candidates(me, reports, reachable, skip)
    if not good:                                    # alle nicht bedienbar (oder nicht erreichbar): so lassen
        return None, 0
    bad_rounds += 1
    if bad_rounds < ROUNDS or now - last < SPERRFRIST:
        return None, bad_rounds
    return good[0], 0


def _reachable() -> set[str] | None:
    """Pi, die rqlite als erreichbar und stimmberechtigt meldet (ohne diesen); None: kein Cluster (nicht
    einschränken). Antwortet rqlite nicht: leere Menge – ohne Bestätigung von rqlite kein Ziel."""
    from .store import RqliteStore
    if not isinstance(rt.store, RqliteStore):
        return None
    try:
        info = rt.store.cluster_info()
    except Exception:                                # noqa: BLE001
        return set()
    nodes = info.get("nodes") or {}
    return {n for n, v in nodes.items() if isinstance(v, dict) and v.get("reachable") and v.get("voter", True)}


def _current_leader() -> str | None:
    """Knoten-ID des gewählten Leaders laut rqlite; None: keiner gewählt oder unbekannt."""
    try:
        lid = ((rt.store.status().get("store") or {}).get("leader") or {}).get("node_id")
    except Exception:                                # noqa: BLE001
        return None
    return str(lid) if lid else None


TRANSFER_TIMEOUT = 10       # Sekunden: so lange wartet rqlite auf die Bestätigung der Abgabe


def _rqlite_transfer(target: str) -> None:
    """Leitung an target abgeben: rqlite «POST /leader» mit Ziel. «wait»: rqlite antwortet erst, wenn Raft die Abgabe
    bestätigt hat (ohne wait kommt 200 sofort, auch wenn sie scheitert). «redirect»: ist dieser Pi inzwischen nicht
    mehr Leader, leitet rqlite nicht an den Leader weiter (der ist gesund), sondern antwortet mit einer Umleitung."""
    from .store import RqliteStore, StoreError, StoreUnavailable, StoreUnclear
    store = rt.store
    if not isinstance(store, RqliteStore):
        raise StoreError("kein Cluster")
    conn = http.client.HTTPConnection(store.host, store.port, timeout=TRANSFER_TIMEOUT + 5)
    sent = False
    try:
        conn.connect()
        sent = True
        conn.request("POST", f"/leader?wait&redirect&timeout={TRANSFER_TIMEOUT}s",
                     body=json.dumps({"id": target}).encode(), headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        data = resp.read()
        if resp.status != 200:
            raise StoreError(f"rqlite HTTP {resp.status}: {data[:200]!r}")
    except (OSError, http.client.HTTPException) as e:
        raise (StoreUnclear if sent else StoreUnavailable)(f"rqlite: Abgabe ohne Antwort ({e})") from e
    finally:
        conn.close()


AUDIT_WAIT = 10.0           # Sekunden: so lange nach einer Abgabe versuchen, das Protokoll zu schreiben


def _audit_written(sql_params: tuple) -> bool | None:
    """Steht genau dieser Eintrag schon im Protokoll (Schreibbefehl ohne sichere Antwort)? None: unbekannt."""
    _, (at, actor, action, details) = sql_params
    try:
        return bool(rt.store.query("SELECT id FROM audit_log WHERE at=? AND actor=? AND action=? AND details=?",
                                   (at, actor, action, details)))
    except Exception:                                # noqa: BLE001
        return None


def _audit(actor: str, action: str, **details) -> None:
    """Protokoll. Direkt nach einer Abgabe ist kurz kein Leader bekannt bzw. der Schreibbefehl ohne sichere Antwort:
    darum bis AUDIT_WAIT wiederholen – nach einer unsicheren Antwort nur, wenn der Eintrag noch nicht dasteht.
    Das Protokoll darf den Wechsel nie verhindern."""
    from .store import StoreUnavailable, StoreUnclear
    stmt = lb.audit_stmt(actor, action, **details)
    deadline = time.monotonic() + AUDIT_WAIT
    unclear = False                                  # letzter Schreibbefehl ohne sichere Antwort, noch nicht geklärt
    while True:
        if unclear:                                  # erst klären, ob er durchging – sonst nicht nochmals schreiben
            written = _audit_written(stmt)
            if written:
                return
            unclear = written is None
        if not unclear:
            try:
                rt.store.execute(*stmt)
                return
            except StoreUnclear:
                unclear = True
            except StoreUnavailable:
                pass
            except Exception:                        # noqa: BLE001
                break
        if time.monotonic() > deadline:
            break
        time.sleep(0.5)
    log.error("Leitung abgeben: Protokoll nicht geschrieben (%s, %s)", action, details)


def transfer(target: str, actor: str, reason: str) -> str:
    """Leitung abgeben. Erst nach der Bestätigung von rqlite: Protokoll «abgegeben» und Sperrfrist. Scheitert sie,
    Protokoll «gescheitert», target für die SPERRFRIST ausschliessen und den Fehler weitergeben. Kam keine Antwort,
    entscheidet der Stand danach: ist dieser Pi nicht mehr Leader, ist die Abgabe erfolgt."""
    from .store import StoreError, StoreUnclear
    try:
        _rqlite_transfer(target)
    except StoreError as e:
        now_leader = _current_leader() if isinstance(e, StoreUnclear) else None
        if now_leader and now_leader != Config.node:
            log.warning("Leitung abgeben: keine Antwort, Leader ist jetzt Pi %s – gilt als abgegeben", now_leader)
            target = now_leader
        else:
            _state["failed"][target] = time.time()
            log.warning("Leitung an Pi %s abgeben gescheitert (%s, %s): %s", target, reason, actor, e)
            _audit(actor, "leader_handover_failed", node=Config.node, to=target, reason=reason)
            raise
    _state["last"] = time.time()
    _state["failed"].pop(target, None)
    log.warning("Leitung an Pi %s abgegeben (%s, %s)", target, reason, actor)
    _audit(actor, "leader_handover", node=Config.node, to=target, reason=reason)
    return target


def _skip(now: float) -> set[str]:
    """Pi, an die die Abgabe in der SPERRFRIST gescheitert ist."""
    return {n for n, at in _state["failed"].items() if now - at < SPERRFRIST}


def _note_from_watch() -> None:
    """Hat festpos-leitwache die Leitung abgegeben (App antwortete nicht), steht das in einer Notiz: ins Protokoll."""
    path = os.environ.get("FESTPOS_LEITWACHE_NOTE", "/run/festpos/leitwache.json")
    try:
        with open(path, encoding="utf-8") as f:
            note = json.load(f)
    except FileNotFoundError:
        return
    except (OSError, ValueError):
        note = {}
    note = note if isinstance(note, dict) else {}
    rt.store.execute(*lb.audit_stmt("system", "leader_handover", node=str(note.get("node") or Config.node),
                                    to=str(note.get("to") or "?"), reason="app_down"))
    try:
        os.remove(path)                              # erst nach dem Protokoll: misslingt es, beim nächsten Mal nochmals
    except OSError:
        log.warning("Notiz der Leitwache nicht gelöscht: %s", path)


def tick() -> None:
    """Alle 10 s (Monitor): bin ich Leader und nicht bedienbar, und ist ein anderer Pi bedienbar? Dann abgeben."""
    if len(Config.peers) <= 1:
        return
    _note_from_watch()
    with _lock:
        leader = rt.store.leader_state() is True
        reports = _fresh_reports()
        now = time.time()
        if leader and Config.node in assess(reports)["bad"]:
            reach = _reachable()                     # nur wenn nötig: rqlite fragt dafür jeden Pi an
        else:
            reach = None
        target, _state["bad_rounds"] = decide(Config.node, leader, reports, _state["bad_rounds"], _state["last"],
                                              now, reach, _skip(now))
        if target:
            transfer(target, "system", assess(reports)["bad"].get(Config.node, "?"))


def manual_target() -> str | None:
    """Für den Knopf «Leitung abgeben»: der erste andere Pi, der sich frisch als bedienbar gemeldet hat."""
    good = candidates(Config.node, _fresh_reports(), _reachable(), _skip(time.time()))
    return good[0] if good else None


def warnings() -> list[str]:
    """Hinweise für Übersicht und Statusanzeige: einem Pi fehlt die Geräte-CA, die Zertifikate der Pi unterscheiden
    sich. Fehlt die CA auf diesem Pi selbst, meldet das schon «phone_certs_missing»."""
    if len(Config.peers) <= 1:
        return []
    res = assess(_fresh_reports())
    out = []
    if any(why == "ca_missing" for n, why in res["bad"].items() if n != Config.node):
        out.append("pi_ca_missing")
    if res["differ"] or any(why in ("ca_differs", "srv_differs") for why in res["bad"].values()):
        out.append("pi_certs_differ")
    return out


def node_state(node: str) -> str | None:
    """Für die Verwaltung (Seite eines Pi): ok | ca_missing | ca_differs | srv_differs | None (unbekannt)."""
    reports = _fresh_reports()
    if node not in reports:
        return None
    return assess(reports)["bad"].get(node, "ok")
