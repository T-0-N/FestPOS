"""Leitung abgeben, wenn der Pi mit der Leitung die Handhelds nicht bedienen kann (Konzept «Bedienbarkeit»):
Stufe 1 app/leitung.py, Stufe 2 deploy/festpos-leitwache.py, Stufe 3 Warnung zu den Druckern (status.py)."""
from __future__ import annotations

import asyncio
import importlib.util
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.conftest import RQLITED, free_port, start_cluster, wait_for
from tests.test_api import AUTH

ROOT = Path(__file__).resolve().parent.parent
OK = {"certs": True, "ca": True, "ca_fp": "ca1", "srv_fp": "srv1"}


def _leitung():
    from app import leitung
    return leitung


# -- Entscheidung (rein) ----------------------------------------------------------------------------------------------
def test_assess_missing_ca_and_odd_certificates():
    le = _leitung()
    assert le.assess({"a": OK, "b": OK, "c": OK}) == {"bad": {}, "differ": []}
    assert le.assess({"a": {**OK, "ca": False, "ca_fp": None}, "b": OK, "c": OK})["bad"] == {"a": "ca_missing"}
    assert le.assess({"a": {**OK, "ca_fp": "fremd"}, "b": OK, "c": OK})["bad"] == {"a": "ca_differs"}
    assert le.assess({"a": {**OK, "srv_fp": "fremd"}, "b": OK, "c": OK})["bad"] == {"a": "srv_differs"}
    # nur zwei Pi und unterschiedlich: niemand ist schuld, nur Warnung
    two = le.assess({"a": {**OK, "ca_fp": "x"}, "b": OK})
    assert two["bad"] == {} and two["differ"] == ["ca_fp"]
    # Gerätezertifikate bewusst aus (PHONE_CERTS=0): fehlende CA ist kein Problem
    assert le.assess({"a": {**OK, "certs": False, "ca": False, "ca_fp": None}, "b": OK, "c": OK})["bad"] == {}


def test_decide_needs_two_rounds_a_ready_target_and_the_lock_time():
    le = _leitung()
    bad_me = {"a": {**OK, "ca": False, "ca_fp": None}, "b": OK, "c": OK}
    assert le.decide("a", False, bad_me, 0, 0.0, 1000.0) == (None, 0)          # nicht Leader: nichts
    assert le.decide("a", True, bad_me, 0, 0.0, 1000.0) == (None, 1)           # erster Durchlauf: warten
    assert le.decide("a", True, bad_me, 1, 0.0, 1000.0) == ("b", 0)            # zweiter: an den ersten bereiten Pi
    assert le.decide("a", True, bad_me, 1, 950.0, 1000.0) == (None, 2)         # Sperrfrist (120 s) läuft noch
    assert le.decide("a", True, {"a": OK, "b": OK, "c": OK}, 5, 0.0, 1000.0) == (None, 0)   # bedienbar: nichts
    all_bad = {n: {**OK, "ca": False, "ca_fp": None} for n in "abc"}
    assert le.decide("a", True, all_bad, 5, 0.0, 1000.0) == (None, 0)          # alle nicht bedienbar: so lassen
    # Pi ohne Zustandsbericht (alte Version) wird nicht als Ziel gewählt
    assert le.decide("a", True, {"a": bad_me["a"]}, 1, 0.0, 1000.0) == (None, 0)
    # rqlite meldet b nicht erreichbar (nur die App antwortet) bzw. Abgabe an b eben gescheitert: c ist dran
    assert le.decide("a", True, bad_me, 1, 0.0, 1000.0, reachable={"c"}) == ("c", 0)
    assert le.decide("a", True, bad_me, 1, 0.0, 1000.0, skip={"b"}) == ("c", 0)
    assert le.decide("a", True, bad_me, 1, 0.0, 1000.0, reachable={"b"}, skip={"b"}) == (None, 0)


def test_no_target_when_rqlite_cannot_confirm_reachability(monkeypatch):
    """Antwortet rqlite auf /nodes nicht, gibt es kein Ziel (der Bericht der App allein zeigt nicht, dass rqlite dort
    läuft); ohne Cluster wird nicht eingeschränkt."""
    from app import core, leitung
    from app.store import RqliteStore, StoreUnavailable

    class Down(RqliteStore):
        def __init__(self):
            pass

        def cluster_info(self):
            raise StoreUnavailable("rqlite nicht erreichbar")
    monkeypatch.setattr(core.rt, "store", Down(), raising=False)
    assert leitung._reachable() == set()
    bad_me = {"a": {**OK, "ca": False, "ca_fp": None}, "b": OK, "c": OK}
    assert leitung.decide("a", True, bad_me, 1, 0.0, 1000.0, reachable=leitung._reachable()) == (None, 0)
    monkeypatch.setattr(core.rt, "store", object(), raising=False)
    assert leitung._reachable() is None


def test_uncertain_audit_write_is_not_repeated_while_unverified(monkeypatch):
    """Schreibbefehl ohne sichere Antwort: erst nachsehen; ist das unbekannt, nur weiter nachsehen – nicht nochmals
    schreiben. Fehlt der Eintrag sicher, nochmals schreiben."""
    from app import core, leitung
    from app.store import StoreUnavailable, StoreUnclear
    calls: list[str] = []
    answers = iter([None, None, False, True])           # nachsehen: unbekannt, unbekannt, fehlt; dann steht er da

    class Store:
        def execute(self, sql, params=()):
            calls.append("write")
            if calls.count("write") == 1:
                raise StoreUnclear("Antwort verloren")

        def query(self, sql, params=()):
            calls.append("check")
            a = next(answers)
            if a is None:
                raise StoreUnavailable("kein Leader")
            return [{"id": 1}] if a else []
    monkeypatch.setattr(core.rt, "store", Store(), raising=False)
    monkeypatch.setattr(leitung.time, "sleep", lambda s: None)
    leitung._audit("system", "leader_handover", node="a", to="b", reason="ca_missing")
    assert calls == ["write", "check", "check", "check", "write"]


def test_failed_transfer_is_logged_as_such_and_the_next_pi_is_tried(client, monkeypatch):
    """Scheitert die Abgabe, steht «gescheitert» im Protokoll (nicht «abgegeben»), keine Sperrfrist, und der Pi kommt
    während der Sperrfrist nicht mehr in Frage. Bestätigt rqlite, erst dann «abgegeben»."""
    from app import core, leitung
    from app.store import StoreError, StoreUnclear
    monkeypatch.setattr(leitung, "_state", {"bad_rounds": 0, "last": 0.0, "failed": {}})
    monkeypatch.setattr(core.Config, "node", "a")

    def fail(target):
        raise StoreError("rqlite HTTP 500: stepdown: timed out")
    monkeypatch.setattr(leitung, "_rqlite_transfer", fail)
    with pytest.raises(StoreError):
        leitung.transfer("b", "system", "ca_missing")
    assert leitung._state["last"] == 0.0 and leitung._skip(time.time()) == {"b"}
    acts = [r["action"] for r in core.rt.store.query("SELECT action FROM audit_log WHERE action LIKE 'leader_%'")]
    assert acts == ["leader_handover_failed"]

    # keine Antwort und noch kein neuer Leader gewählt: gescheitert
    def unclear(target):
        raise StoreUnclear("rqlite: Abgabe ohne Antwort")
    monkeypatch.setattr(leitung, "_rqlite_transfer", unclear)
    monkeypatch.setattr(core.rt.store, "status", lambda: {"store": {"leader": {"node_id": ""}}}, raising=False)
    with pytest.raises(StoreUnclear):
        leitung.transfer("c", "system", "ca_missing")
    assert leitung._state["last"] == 0.0 and leitung._skip(time.time()) == {"b", "c"}
    # keine Antwort, rqlite meldet aber c als Leader (statt b): gilt als abgegeben, an c
    monkeypatch.setattr(core.rt.store, "status", lambda: {"store": {"leader": {"node_id": "c"}}}, raising=False)
    assert leitung.transfer("b", "system", "ca_missing") == "c"
    assert leitung._state["last"] > 0 and leitung._skip(time.time()) == {"b"}     # c geklappt, b bleibt gesperrt
    rows = core.rt.store.query("SELECT action, details FROM audit_log WHERE action LIKE 'leader_%' ORDER BY id")
    assert json.loads(rows[-1]["details"])["to"] == "c"
    acts = [r["action"] for r in rows]
    assert acts == ["leader_handover_failed", "leader_handover_failed", "leader_handover"]


def test_serve_report_fingerprints(tmp_path, monkeypatch):
    from tests.tls_util import make_certs
    ca, cert, _ = make_certs(tmp_path)
    le = _leitung()
    monkeypatch.setenv("FESTPOS_DEVICE_CA", str(ca))
    monkeypatch.setenv("FESTPOS_TLS_CERT", str(cert))
    monkeypatch.setattr(le, "_cert_cache", {})
    r = le.serve_report()
    assert len(r["ca_fp"]) == 16 and len(r["srv_fp"]) == 16 and r["ca_fp"] != r["srv_fp"]
    monkeypatch.setenv("FESTPOS_DEVICE_CA", str(tmp_path / "fehlt.crt"))
    monkeypatch.setattr(le, "_cert_cache", {})
    assert le.serve_report()["ca_fp"] is None


# -- App: Bericht, Warnungen, Knopf -----------------------------------------------------------------------------------
def _peer(core, node, serve=None, **data):
    core.rt.monitor.peers[node] = {"at": time.time(), "data": {"node": node, "info": {}, **({"serve": serve} if serve else {}),
                                                               **data}}


def test_node_report_carries_serve_and_printer_ping(client, monkeypatch):
    from app import core
    from tests.test_sd_writes import SECRET
    monkeypatch.setattr(core.Config, "cluster_secret", SECRET)
    monkeypatch.setattr(core.rt, "spooler", SimpleNamespace(is_leader=False))
    async def keep(printers):                              # der Monitor im Hintergrund soll den Stand nicht ersetzen
        pass
    monkeypatch.setattr(core.rt.monitor, "_ping_printers", keep)
    core.rt.monitor.printer_ping = {"3": True}
    d = client.get("/api/internal/node", headers={"X-Festpos-Secret": SECRET.encode()}).json()
    assert d["serve"]["certs"] is True and "ca_fp" in d["serve"] and d["printer_ping"] == {"3": True}


def test_warnings_and_pi_page_for_other_pis(client, monkeypatch):
    from app import core, leitung, system
    monkeypatch.setattr(core.Config, "node", "a")
    monkeypatch.setattr(core.Config, "peers", ["https://a", "https://b", "https://c"])
    monkeypatch.setattr(leitung, "serve_report", lambda: OK)
    _peer(core, "b", {**OK, "ca": False, "ca_fp": None})
    _peer(core, "c", {**OK, "srv_fp": "fremd"})
    w = client.get("/api/admin/stats", auth=AUTH).json()["warnings"]
    assert "pi_ca_missing" in w and "pi_certs_differ" in w
    info = {"mode": "rqlite", "nodes": {n: {"leader": n == "a", "reachable": True} for n in "abc"}}
    assert {n["id"]: n["serve"] for n in system.nodes(info)} == {"a": "ok", "b": "ca_missing", "c": "srv_differs"}


def test_leader_button_refuses_when_not_possible(client, monkeypatch):
    from app import core, leitung
    r = client.post("/api/admin/system/leader", auth=AUTH)
    assert r.status_code == 409 and "Nur ein Pi" in r.json()["detail"]
    monkeypatch.setattr(core.Config, "peers", ["https://a", "https://b"])
    monkeypatch.setattr(core.rt.store, "is_leader", lambda: True)
    monkeypatch.setattr(leitung, "serve_report", lambda: OK)
    core.rt.monitor.peers.clear()
    r = client.post("/api/admin/system/leader", auth=AUTH)
    assert r.status_code == 409 and "Kein anderer Pi" in r.json()["detail"]
    monkeypatch.setattr(core.rt.store, "is_leader", lambda: False)
    assert "nicht" in client.post("/api/admin/system/leader", auth=AUTH).json()["detail"]


def test_leader_button_is_critical():
    from app import auth
    assert auth.critical("POST", "/api/admin/system/leader")


def test_printer_reached_only_by_another_pi(client, monkeypatch):
    """Stufe 3: Der druckende Pi erreicht den Drucker nicht, ein anderer per Ping schon – nur Hinweis, kein Wechsel."""
    from app import core
    pid = client.post("/api/admin/printers", auth=AUTH, json={"name": "Küche", "host": "127.0.0.1", "port": 1}).json()["id"]
    monkeypatch.setattr(core.Config, "node", "a")
    monkeypatch.setattr(core.Config, "peers", ["https://a", "https://b", "https://c"])
    monkeypatch.setattr(core.rt, "spooler", SimpleNamespace(is_leader=True, is_down=lambda i: False,
                                                            down_reason=lambda i: None, down_code=lambda i: None))
    async def idle():                                      # der Monitor im Hintergrund soll den Stand nicht ersetzen
        pass
    monkeypatch.setattr(core.rt.monitor, "check", idle)
    core.rt.monitor.printers = {pid: {"online": False}}
    _peer(core, "b", printer_ping={str(pid): True})
    _peer(core, "c", printer_ping={str(pid): False})
    _peer(core, "d", leader=True)                         # älterer Bericht von vor einem Wechsel: druckt ist a
    p = next(x for x in client.get("/api/status", auth=AUTH).json()["printers"] if x["name"] == "Küche")
    assert p["reach"] == ["b"] and p["printing_pi"] == "a"
    assert "printer_other_pi" in client.get("/api/admin/stats", auth=AUTH).json()["warnings"]
    html = client.get("/status-einfach?teil=1", auth=AUTH).text
    assert "Pi A erreicht ihn nicht, Pi B schon" in html


def test_follower_pings_only_printers_the_leader_cannot_reach(monkeypatch):
    from app import monitor as mon
    m = mon.Monitor()
    m.printers = {1: {"online": False}, 2: {"online": True}, 3: {"online": False}}
    asked = []

    async def ping(ip):
        asked.append(ip)
        return ip == "10.0.0.1"
    monkeypatch.setattr(m, "_ping", ping)
    printers = [{"id": 1, "host": "10.0.0.1", "enabled": True}, {"id": 2, "host": "10.0.0.2", "enabled": True},
                {"id": 3, "host": "10.0.0.3", "enabled": False}]
    asyncio.run(m._ping_printers(printers))
    assert asked == ["10.0.0.1"] and m.printer_ping == {"1": True}


def test_note_of_the_watch_goes_to_the_audit(client, monkeypatch, tmp_path):
    from app import core, leitung
    note = tmp_path / "leitwache.json"
    note.write_text(json.dumps({"at": 1, "node": "n1", "to": "n2"}))
    monkeypatch.setenv("FESTPOS_LEITWACHE_NOTE", str(note))
    leitung._note_from_watch()
    rows = core.rt.store.query("SELECT actor, details FROM audit_log WHERE action='leader_handover'")
    assert rows and json.loads(rows[0]["details"]) == {"node": "n1", "to": "n2", "reason": "app_down"}
    assert not note.exists()


# -- Mit echtem rqlite-Cluster ----------------------------------------------------------------------------------------
def _leader(nodes) -> str:
    for nd in nodes:
        s = nd.store().status()["store"]
        if s["raft"]["state"] == "Leader":
            return nd.node_id
    return ""


@pytest.fixture
def cluster3(tmp_path):
    if not Path(RQLITED).exists():
        pytest.skip("rqlited nicht gefunden")
    nodes = start_cluster(tmp_path, 3)
    yield nodes
    for nd in nodes:
        nd.stop()


def test_leader_without_ca_hands_over_in_the_cluster(cluster3, monkeypatch):
    """Stufe 1 gegen echtes rqlite: Dem Leader fehlt die CA, die anderen sind bereit -> nach zwei Durchläufen geht die
    Leitung an den ersten bereiten Pi, mit Protokolleintrag. Unter Last kann Raft zwischendurch von selbst neu wählen
    (Wahl-Zeit in den Tests 500 ms): dann den Ablauf mit dem neuen Leader wiederholen (höchstens dreimal)."""
    from app import core, leitung
    from app.monitor import Monitor
    cluster3[0].store().init_schema()
    monkeypatch.setattr(core.Config, "peers", ["https://1", "https://2", "https://3"])
    monkeypatch.setattr(core.Config, "phone_certs_missing", True)
    monkeypatch.setattr(leitung, "_cert_cache", {"ca_fp": None, "srv_fp": "srv1"})

    def attempt() -> tuple[str, str] | None:
        wait_for(lambda: _leader(cluster3), 15, "ein Leader")
        lead = next(nd for nd in cluster3 if nd.node_id == _leader(cluster3))
        monkeypatch.setattr(core.rt, "store", lead.store(), raising=False)
        monkeypatch.setattr(core.rt, "monitor", Monitor(), raising=False)
        monkeypatch.setattr(core.Config, "node", lead.node_id)
        monkeypatch.setattr(leitung, "_state", {"bad_rounds": 0, "last": 0.0, "failed": {}})
        for nd in cluster3:
            if nd is not lead:
                _peer(core, nd.node_id, OK)
        leitung.tick()
        if _leader(cluster3) != lead.node_id:                    # von selbst neu gewählt: nochmals
            return None
        assert leitung._state["bad_rounds"] == 1                 # erster Durchlauf: noch nicht abgeben
        leitung.tick()
        return lead.node_id, sorted(nd.node_id for nd in cluster3 if nd is not lead)[0]

    for _ in range(3):
        res = attempt()
        if res:
            break
    assert res, "Raft hat dreimal von selbst neu gewählt"
    old, want = res
    wait_for(lambda: _leader(cluster3) == want, 15, "Leitung beim bereiten Pi")
    # der alte Leader ist jetzt Follower: rqlite leitet die Abgabe nicht an den (gesunden) Leader weiter
    from app.store import StoreError
    third = next(nd.node_id for nd in cluster3 if nd.node_id not in (old, want))
    with pytest.raises(StoreError):
        leitung._rqlite_transfer(third)
    assert _leader(cluster3) == want

    def rows():                                          # der neue Leader liest erst, wenn er alles übernommen hat
        return cluster3[0].store().query("SELECT actor, details FROM audit_log WHERE action='leader_handover'")
    wait_for(rows, 15, "Protokolleintrag lesbar")
    d = json.loads(rows()[0]["details"])
    assert rows()[0]["actor"] == "system" and d == {"node": old, "to": want, "reason": "ca_missing"}


def _watch():
    spec = importlib.util.spec_from_file_location("leitwache", ROOT / "deploy" / "festpos-leitwache.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _Health(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


def test_watch_hands_over_when_the_app_does_not_answer(cluster3, monkeypatch, tmp_path):
    """Stufe 2: App auf dem Leader antwortet nicht -> nach GRACE gibt festpos-leitwache die Leitung ab und hinterlässt
    eine Notiz. Antwortet die App, oder ist der Pi nicht Leader, passiert nichts."""
    w = _watch()
    lead = next(nd for nd in cluster3 if nd.node_id == _leader(cluster3))
    follower = next(nd for nd in cluster3 if nd is not lead)
    note = tmp_path / "leitwache.json"
    monkeypatch.setattr(w, "NOTE", str(note))
    srv = HTTPServer(("127.0.0.1", free_port()), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("FESTPOS_RQ_HTTP", f"127.0.0.1:{lead.http_port}")
        monkeypatch.setenv("FESTPOS_LEITWACHE_HEALTH", f"http://127.0.0.1:{srv.server_port}/api/health")
        monkeypatch.setenv("FESTPOS_LEITWACHE_PEER_HEALTH", f"http://{{host}}:{srv.server_port}/api/health")
        wache = w.Wache()
        assert wache.step(0.0) is None and wache.step(100.0) is None          # App antwortet: nichts
        monkeypatch.setenv("FESTPOS_LEITWACHE_HEALTH", f"http://127.0.0.1:{free_port()}/api/health")
        monkeypatch.setenv("FESTPOS_RQ_HTTP", f"127.0.0.1:{follower.http_port}")
        assert wache.step(200.0) is None and wache.down_since is None         # nicht Leader: nichts
        to = None
        for _ in range(3):                  # unter Last kann Raft zwischendurch von selbst neu wählen: dann nochmals
            lead = next(nd for nd in cluster3 if nd.node_id == _leader(cluster3))
            monkeypatch.setenv("FESTPOS_RQ_HTTP", f"127.0.0.1:{lead.http_port}")
            wache = w.Wache()
            assert wache.step(300.0) is None                                   # erst warten (GRACE)
            if wache.down_since != 300.0:
                continue
            to = wache.step(300.0 + w.GRACE)
            if to:
                break
        assert to and to != lead.node_id
        wait_for(lambda: _leader(cluster3) == to, 15, "Leitung beim anderen Pi")
        note_data = json.loads(note.read_text())
        assert note_data["node"] == lead.node_id and note_data["to"] == to
    finally:
        srv.shutdown()
        srv.server_close()


def test_watch_picks_a_pi_whose_app_answers_and_retries_the_next(monkeypatch):
    """Die Leitwache wählt nur einen Pi, dessen App antwortet (sonst druckt dort auch niemand), und nimmt nach einer
    gescheiterten Abgabe den nächsten. Keine Antwort von rqlite: entscheidend ist, ob dieser Pi noch Leader ist."""
    w = _watch()
    nodes = {"a": {"reachable": True, "voter": True, "addr": "10.0.0.1:4002"},
             "b": {"reachable": True, "voter": True, "addr": "10.0.0.2:4002"},
             "c": {"reachable": True, "voter": True, "addr": "10.0.0.3:4002"},
             "d": {"reachable": False, "voter": True, "addr": "10.0.0.4:4002"}}
    monkeypatch.setattr(w, "rq", lambda m, p, body=None, timeout=5.0: (200, nodes))
    up = {"https://10.0.0.3:8443/api/health"}
    monkeypatch.setattr(w, "app_ok", lambda url=None, timeout=3.0: url in up)
    assert w.target("a") == "c"                           # b: App antwortet nicht
    assert w.target("a", {"c"}) is None                   # c eben gescheitert, b ohne App: Leitung bleibt
    up.add("https://10.0.0.2:8443/api/health")
    assert w.target("a") == "b"

    monkeypatch.setattr(w, "leader_here", lambda: (True, "a"))
    monkeypatch.setattr(w, "app_ok", lambda url=None, timeout=3.0: False)       # eigene App antwortet nicht
    monkeypatch.setattr(w, "target", lambda me, skip=frozenset(): next((n for n in "bc" if n not in skip), None))
    results = iter([False, None, True])                   # b scheitert, c ohne Antwort (kein Leader), dann klappt es
    monkeypatch.setattr(w, "handover", lambda to: next(results))
    monkeypatch.setattr(w, "current_leader", lambda: None)
    monkeypatch.setattr(w, "NOTE", "/nonexistent/dir/leitwache.json")
    wache = w.Wache()
    assert wache.step(0.0) is None
    assert wache.step(w.GRACE) is None and wache.failed == {"b": w.GRACE} and wache.last == float("-inf")
    assert wache.step(w.GRACE + 5) is None and set(wache.failed) == {"b", "c"}
    assert wache.step(w.GRACE + 10) is None               # beide in der Sperrfrist: nichts
    assert wache.step(w.GRACE + 5 + w.SPERRFRIST) == "b" and wache.last == w.GRACE + 5 + w.SPERRFRIST   # wieder ab b
    # keine Antwort, aber ein anderer Pi ist Leader geworden: gilt, Notiz nennt ihn
    monkeypatch.setattr(w, "handover", lambda to: None)
    monkeypatch.setattr(w, "current_leader", lambda: "c")
    wache2 = w.Wache()
    assert wache2.step(0.0) is None and wache2.step(w.GRACE) == "c" and wache2.failed == {}


def test_app_never_gives_up_restarting_and_watch_is_installed():
    unit = (ROOT / "deploy" / "systemd" / "festpos.service").read_text(encoding="utf-8")
    assert "StartLimitIntervalSec=0" in unit
    lib = (ROOT / "deploy" / "install-lib.sh").read_text(encoding="utf-8")
    assert '"festpos-leitwache.py festpos-leitwache 0755"' in lib and "enable --now festpos-leitwache.service" in lib
    watch = (ROOT / "deploy" / "systemd" / "festpos-leitwache.service").read_text(encoding="utf-8")
    assert "ConditionPathExists=/run/festpos/cluster" in watch and "User=festpos" in watch
