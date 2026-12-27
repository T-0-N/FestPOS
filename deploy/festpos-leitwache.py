#!/usr/bin/env python3
"""FestPOS – Leitwache (Konzept «Bedienbarkeit», Stufe 2): Antwortet die App auf dem Pi mit der Leitung nicht mehr,
gibt dieser Pi die Leitung ab.

Warum hier und nicht in der App: Hängt oder fehlt die App, kann sie nichts mehr tun. rqlite bleibt aber Leader, und
der Druck-Spooler läuft nur auf dem Leader – die Bestellungen kämen über einen anderen Pi an, gedruckt würde nichts.
Ein anderer Pi kann rqlite hier nicht anweisen (rqlite hört nur auf 127.0.0.1, «POST /leader» wirkt nur am Leader).

Alle EVERY Sekunden: Ist rqlite hier Leader und antwortet https://127.0.0.1:8443/api/health seit GRACE Sekunden
nicht, geht die Leitung an einen anderen Pi: rqlite meldet ihn erreichbar und stimmberechtigt, und seine App antwortet
(https://<Pi>:8443/api/health; antwortet keine, bleibt die Leitung hier – woanders druckt auch niemand). Die Abgabe
wartet auf die Bestätigung von rqlite («?wait»); erst dann gilt sie (Sperrfrist SPERRFRIST, Notiz). Scheitert sie,
kommt beim nächsten Durchlauf der nächste Pi dran. GRACE ist lang genug für einen Neustart der App (Update, Absturz mit
Restart=always). Die Notiz in /run/festpos/leitwache.json schreibt die App beim nächsten Durchlauf ins Protokoll
(app/leitung.py). Läuft nur im Cluster (festpos-leitwache.service).
"""
from __future__ import annotations

import http.client
import json
import os
import ssl
import sys
import time

EVERY = 5.0
GRACE = 60.0
SPERRFRIST = 120.0
TRANSFER_TIMEOUT = 10
NOTE = os.environ.get("FESTPOS_LEITWACHE_NOTE", "/run/festpos/leitwache.json")


def _rq() -> tuple[str, int]:
    host, _, port = os.environ.get("FESTPOS_RQ_HTTP", "127.0.0.1:4001").rpartition(":")
    return host or "127.0.0.1", int(port or 4001)


def rq(method: str, path: str, body: dict | None = None, timeout: float = 5.0):
    """Anfrage an rqlite auf diesem Pi: (Status, Antwort als JSON oder None)."""
    host, port = _rq()
    conn = http.client.HTTPConnection(host, port, timeout=timeout)
    try:
        conn.request(method, path, body=json.dumps(body).encode() if body is not None else None,
                     headers={"Content-Type": "application/json"})
        resp = conn.getresponse()
        raw = resp.read()
        try:
            return resp.status, json.loads(raw) if raw else None
        except ValueError:
            return resp.status, None
    finally:
        conn.close()


def leader_here() -> tuple[bool, str | None]:
    """(rqlite hier Leader?, eigene Knoten-ID). Unbekannt (rqlite weg): (False, None)."""
    try:
        status, data = rq("GET", "/status")
        store = (data or {}).get("store") or {}
        return status == 200 and store.get("raft", {}).get("state") == "Leader", store.get("node_id")
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return False, None


def current_leader() -> str | None:
    """Knoten-ID des gewählten Leaders laut rqlite hier; None: keiner gewählt oder unbekannt."""
    try:
        status, data = rq("GET", "/status")
        lid = (((data or {}).get("store") or {}).get("leader") or {}).get("node_id")
        return str(lid) if status == 200 and lid else None
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        return None


def app_ok(url: str | None = None, timeout: float = 3.0) -> bool:
    """Antwortet die App (/api/health, offen für alle Pi)? Nur «antwortet sie», kein Vertrauen in die Antwort: darum
    das Zertifikat nicht prüfen."""
    url = url or os.environ.get("FESTPOS_LEITWACHE_HEALTH", "https://127.0.0.1:8443/api/health")
    scheme, _, rest = url.partition("://")
    hostport, _, path = rest.partition("/")
    host, _, port = hostport.rpartition(":")
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    conn = (http.client.HTTPSConnection(host, int(port), timeout=timeout, context=ctx) if scheme == "https"
            else http.client.HTTPConnection(host, int(port), timeout=timeout))
    try:
        conn.request("GET", "/" + path)
        resp = conn.getresponse()
        resp.read()
        return resp.status == 200
    except (OSError, http.client.HTTPException, ValueError):
        return False
    finally:
        conn.close()


def peer_health_url(raft_addr: str) -> str:
    """Adresse von /api/health eines anderen Pi aus seiner Raft-Adresse (IP:4002)."""
    host = raft_addr.rpartition(":")[0] or raft_addr
    tmpl = os.environ.get("FESTPOS_LEITWACHE_PEER_HEALTH", "https://{host}:8443/api/health")
    return tmpl.format(host=host)


def target(me: str | None, skip: set[str] | frozenset[str] = frozenset()) -> str | None:
    """Der erste andere Pi (nach Namen), den rqlite als erreichbar und stimmberechtigt meldet, an den die Abgabe nicht
    gerade gescheitert ist (skip) und dessen App antwortet."""
    try:
        status, nodes = rq("GET", "/nodes?timeout=2s", timeout=6)
    except (OSError, http.client.HTTPException, ValueError):
        return None
    if status != 200 or not isinstance(nodes, dict):
        return None
    for n in sorted(nodes):
        v = nodes[n]
        if n == me or n in skip or not isinstance(v, dict) or not v.get("reachable") or not v.get("voter", True):
            continue
        if app_ok(peer_health_url(str(v.get("addr") or ""))):
            return n
    return None


def handover(to: str) -> bool | None:
    """Leitung an to abgeben und auf die Bestätigung warten. True: erfolgt; False: gescheitert; None: keine Antwort
    (der Aufrufer prüft dann, ob dieser Pi noch Leader ist). «redirect»: ist dieser Pi nicht mehr Leader, leitet rqlite
    nicht an den (gesunden) Leader weiter."""
    try:
        status, _ = rq("POST", f"/leader?wait&redirect&timeout={TRANSFER_TIMEOUT}s", {"id": to},
                       timeout=TRANSFER_TIMEOUT + 5)
    except (OSError, http.client.HTTPException) as e:
        print(f"Leitung abgeben: keine Antwort von rqlite ({e})", flush=True)
        return None
    if status != 200:
        print(f"Leitung abgeben gescheitert: rqlite HTTP {status}", flush=True)
        return False
    return True


class Wache:
    def __init__(self) -> None:
        self.down_since: float | None = None
        self.last = float("-inf")
        self.failed: dict[str, float] = {}           # Pi -> Zeit der gescheiterten Abgabe

    def step(self, now: float) -> str | None:
        """Ein Durchlauf -> Ziel-Pi, an den die Leitung ging, sonst None."""
        leader, me = leader_here()
        if not leader:
            self.down_since = None
            return None
        if app_ok():
            self.down_since = None
            return None
        if self.down_since is None:
            self.down_since = now
            print(f"App antwortet nicht, rqlite ist hier Leader ({me}) – warte {int(GRACE)} s", flush=True)
        if now - self.down_since < GRACE or now - self.last < SPERRFRIST:
            return None
        skip = {n for n, at in self.failed.items() if now - at < SPERRFRIST}
        to = target(me, skip)
        if not to:
            print("Kein anderer Pi mit laufender App erreichbar – Leitung bleibt hier", flush=True)
            return None
        done = handover(to)
        if done is None:                             # keine Antwort: wer ist jetzt Leader?
            now_leader = current_leader()
            done = now_leader is not None and now_leader != me
            if done and now_leader != to:            # ein anderer Pi hat übernommen: auch gut, Notiz stimmt
                print(f"Leitung ging an Pi {now_leader} statt {to}", flush=True)
                to = now_leader
        if not done:
            self.failed[to] = now                    # beim nächsten Durchlauf der nächste Pi
            return None
        self.failed.pop(to, None)
        self.last, self.down_since = now, None
        print(f"Leitung an Pi {to} abgegeben: App antwortete seit {int(GRACE)} s nicht", flush=True)
        try:
            with open(NOTE, "w", encoding="utf-8") as f:
                json.dump({"at": int(time.time()), "node": me, "to": to}, f)
        except OSError as e:
            print(f"Notiz nicht geschrieben: {e}", flush=True)
        return to


def main() -> int:
    w = Wache()
    while True:
        try:
            w.step(time.monotonic())
        except Exception as e:  # noqa: BLE001 – die Wache darf nie stehen bleiben
            print(f"Fehler: {e}", flush=True)
        time.sleep(EVERY)


if __name__ == "__main__":
    sys.exit(main())
