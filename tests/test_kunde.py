"""T70: Gästeanzeige – Kopplung pro Handheld, Stand der Bezahlseite, Abfrage der Anzeige (Zugang wie Statusanzeige)."""
from __future__ import annotations

from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture


def test_customer_display(client, shop, monkeypatch):  # noqa: F811
    from app import devices, kunde, main
    st = main.store
    st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
               "VALUES ('XCover 1', 'abc', '2026-01-01T10:00:00', '2036-01-01', 'dev-a')")
    st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
               "VALUES ('XCover 2', 'def', '2026-01-01T10:00:00', '2036-01-01', 'dev-b')")
    pay = {"state": "pay", "title": "Tisch 12", "total": 4000, "due": 4000,
           "items": [{"qty": 2, "name": "Bier 5dl", "amount": 1300}, {"qty": 1, "name": "Alpkäse", "opt": "350 g à 32.00/kg",
                                                                      "amount": 1120}]}
    assert client.post("/api/phone/kunde", json=pay).json() == {"ok": False}          # ohne Zertifikat: nichts
    monkeypatch.setattr(devices, "client_cert", lambda request: {"name": "XCover 1", "serial": "abc", "days_left": 900})
    assert client.get("/api/bootstrap").json()["customer_display"] is False
    assert client.post("/api/phone/kunde", json=pay).json() == {"ok": False}          # nicht gekoppelt
    s = client.get("/api/admin/kunde", auth=AUTH).json()
    assert {d["id"]: d["on"] for d in s["devices"]} == {"dev-a": False, "dev-b": False}
    s = client.put("/api/admin/kunde", auth=AUTH, json={"devices": ["dev-a"]}).json()
    assert [d["id"] for d in s["devices"] if d["on"]] == ["dev-a"]
    assert client.get("/api/bootstrap").json()["customer_display"] is True

    # Anzeige: zuerst Ruhe, mit Logo-Angaben; fremdes oder nicht gekoppeltes Gerät: 404
    v = client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()
    assert v["state"] == "idle" and "logo" in v and v["currency"] == "CHF"
    assert client.get("/api/kunde", params={"g": "dev-b"}, auth=AUTH).status_code == 404
    assert client.get("/api/kunde", params={"g": "dev-x"}, auth=AUTH).status_code == 404
    assert client.post("/api/phone/kunde", json=pay).json() == {"ok": True}
    v = client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()
    assert v["state"] == "pay" and v["due"] == 4000 and v["items"][1]["opt"] == "350 g à 32.00/kg" and v["change"] is None
    client.post("/api/phone/kunde", json={**pay, "given": 5000, "change": 1000})
    assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()["change"] == 1000
    assert client.post("/api/phone/kunde", json={**pay, "state": "other"}).status_code == 422
    assert client.post("/api/phone/kunde", json={**pay, "state": "cart"}).json() == {"ok": True}   # T90: Warenkorb
    assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()["state"] == "cart"
    # alter Stand (Handheld aus): Ruhe
    st.execute("UPDATE customer_display SET at='2026-01-01T10:00:00'")
    kunde._mem["dev-a"]["at"] = "2026-01-01T10:00:00"                     # auch der Stand im Speicher (R70)
    assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()["state"] == "idle"
    # ausschalten: Stand gelöscht, Anzeige 404; Protokoll
    client.put("/api/admin/kunde", auth=AUTH, json={"devices": []})
    assert st.scalar("SELECT COUNT(*) FROM customer_display") == 0
    assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).status_code == 404
    log = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "customer_display"]
    assert len(log) == 2
    assert kunde.device_of(st, "abc") is None


def test_customer_display_writes_are_throttled(client, shop, monkeypatch):  # noqa: F811
    """R70: Jede angetippte Position erscheint sofort auf der Anzeige (Speicher), in die Datenbank geht aber nur der
    Wechsel der Seite und höchstens alle WRITE_EVERY_S ein Stand; der letzte wird nachgetragen."""
    from app import devices, kunde, main
    st = main.store
    st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
               "VALUES ('XCover 1', 'abc', '2026-01-01T10:00:00', '2036-01-01', 'dev-a')")
    monkeypatch.setattr(devices, "client_cert", lambda request: {"name": "XCover 1", "serial": "abc", "days_left": 900})
    monkeypatch.setattr(kunde, "WRITE_EVERY_S", 3600)                    # Nachtragen ruft der Test selbst auf
    for t in list(kunde._timers.values()):                                # Timer eines früheren Tests: nicht mitzählen
        t.cancel()
    kunde._timers.clear(); kunde._mem.clear(); kunde._last_write.clear()   # noqa: E702
    client.put("/api/admin/kunde", auth=AUTH, json={"devices": ["dev-a"]})
    writes = []
    real = kunde._write
    monkeypatch.setattr(kunde, "_write", lambda did: (writes.append(did), real(did)))
    cart = {"state": "cart", "total": 0, "due": 0, "items": []}
    for n in range(1, 6):
        item = {"qty": n, "name": "Bier", "amount": 650 * n}
        assert client.post("/api/phone/kunde", json={**cart, "total": 650 * n, "items": [item]}).json()["ok"]
        assert client.get("/api/kunde", params={"g": "dev-a"}, auth=AUTH).json()["total"] == 650 * n
    assert len(writes) == 1                                               # nur der erste Stand (Seitenwechsel)
    import json as _json
    assert _json.loads(st.scalar("SELECT data FROM customer_display"))["total"] == 650
    kunde._flush("dev-a")                                                 # zu früh: nur neuer Zeitgeber, kein Schreiben
    assert len(writes) == 1 and "dev-a" in kunde._timers
    kunde._timers.pop("dev-a").cancel()
    kunde._last_write["dev-a"] -= 3600                                    # Abstand erreicht
    kunde._flush("dev-a")                                                 # Nachtragen (sonst per Timer)
    assert _json.loads(st.scalar("SELECT data FROM customer_display"))["total"] == 3250
    client.post("/api/phone/kunde", json={**cart, "state": "pay", "total": 3250, "due": 3250})
    assert _json.loads(st.scalar("SELECT data FROM customer_display"))["state"] == "pay"    # Seitenwechsel: sofort
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear()


def test_customer_display_write_is_ordered_and_retried(client, shop, monkeypatch):  # noqa: F811
    """R70 (Review): ein verspäteter älterer Stand überschreibt keinen neueren; scheitert das Schreiben, bleibt der Stand
    offen und wird nachgetragen; nach dem Ausschalten (auch an einem anderen Pi) kommt kein alter Stand zurück."""
    import json as _json

    from app import kunde, main
    st = main.store
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear(); kunde._mem.clear(); kunde._last_write.clear()   # noqa: E702
    st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
               "VALUES ('XCover 2', 'abd', '2026-01-01T10:00:00', '2036-01-01', 'dev-b')")
    client.put("/api/admin/kunde", auth=AUTH, json={"devices": ["dev-b"]})
    kunde._remember("dev-b", _json.dumps({"state": "pay", "total": 900}), "pay")
    assert _json.loads(st.scalar("SELECT data FROM customer_display WHERE device_id='dev-b'"))["state"] == "pay"
    old_at = "2000-01-01T00:00:00.000000+00:00"                          # ein älterer Stand kommt verspätet an
    kunde._mem["dev-b"] = {"data": '{"state": "cart"}', "at": old_at, "kind": "cart", "saved": False, "tries": 0}
    kunde._write("dev-b")
    assert _json.loads(st.scalar("SELECT data FROM customer_display WHERE device_id='dev-b'"))["state"] == "pay"
    real = st.execute
    monkeypatch.setattr(kunde.time, "monotonic", lambda: 10_000.0 + len(kunde._last_write))
    calls = []

    def failing(sql, params=()):
        if "customer_display" in sql and not calls:
            calls.append(sql)
            raise RuntimeError("rqlite weg")
        return real(sql, params)
    monkeypatch.setattr(st, "execute", failing)
    kunde._remember("dev-b", _json.dumps({"state": "idle"}), "idle")      # Seitenwechsel: sofort, scheitert
    e = kunde._mem["dev-b"]
    assert calls and not e["saved"] and e["tries"] == 1 and "dev-b" in kunde._timers
    kunde._timers.pop("dev-b").cancel()
    kunde._last_write["dev-b"] = -1e9
    kunde._flush("dev-b")                                                 # zweiter Versuch: klappt
    assert kunde._mem["dev-b"]["saved"]
    assert _json.loads(st.scalar("SELECT data FROM customer_display WHERE device_id='dev-b'"))["state"] == "idle"
    # an einem anderen Pi ausgeschaltet: nur die Zeile ist weg, der Speicher hier nicht
    st.execute("DELETE FROM customer_display WHERE device_id='dev-b'")
    st.execute("UPDATE settings SET value='[]' WHERE key=?", (kunde.SETTING,))
    kunde._mem["dev-b"]["saved"] = False                                  # ein noch offener Stand wird nachgetragen …
    kunde._last_write["dev-b"] = -1e9
    tried = []
    monkeypatch.setattr(st, "execute", lambda sql, params=(): (tried.append(sql), real(sql, params))[1])
    kunde._flush("dev-b")
    assert any("customer_display" in s for s in tried)                    # … wirklich versucht …
    assert st.scalar("SELECT COUNT(*) FROM customer_display WHERE device_id='dev-b'") == 0   # … aber nicht zurückgeschrieben
    st.execute("UPDATE settings SET value='[\"dev-b\"]' WHERE key=?", (kunde.SETTING,))   # wieder eingeschaltet
    kunde._mem["dev-b"]["saved"] = True
    assert client.get("/api/kunde", params={"g": "dev-b"}, auth=AUTH).json()["state"] == "idle"
    kunde._mem["dev-b"]["data"] = '{"state": "pay", "total": 1}'          # gespeicherter Stand ohne Zeile: nicht zeigen
    assert client.get("/api/kunde", params={"g": "dev-b"}, auth=AUTH).json()["state"] == "idle"
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear()


def test_customer_display_survives_a_clock_step_back(client, shop, monkeypatch):  # noqa: F811
    """R70 (Review): Wird die Uhr des Pi zurückgestellt (oder endet die Sommerzeit), ist der nächste Stand trotzdem
    «neuer» und wird gespeichert und gezeigt. Eine Zeile von vor dem Update (Ortszeit) blockiert nichts."""
    import datetime as _dt
    import json as _json

    from app import kunde, main
    st = main.store
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear(); kunde._mem.clear(); kunde._last_write.clear()   # noqa: E702
    st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
               "VALUES ('XCover 2', 'abd', '2026-01-01T10:00:00', '2036-01-01', 'dev-b')")
    client.put("/api/admin/kunde", auth=AUTH, json={"devices": ["dev-b"]})
    st.execute("INSERT INTO customer_display(device_id, data, at) VALUES ('dev-b', '{\"state\": \"cart\"}', "
               "'2999-01-01T00:00:00.000000')")                         # alte Zeile (Ortszeit, sogar «Zukunft»)
    kunde._remember("dev-b", _json.dumps({"state": "cart", "total": 1}), "cart")
    first = kunde._mem["dev-b"]["at"]
    assert first.endswith("+00:00") and kunde._mem["dev-b"]["saved"]

    class Back(_dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return _dt.datetime(2020, 1, 1, tzinfo=tz)                 # Uhr zurückgestellt
    monkeypatch.setattr(kunde.dt, "datetime", Back)
    kunde._remember("dev-b", _json.dumps({"state": "pay", "total": 1}), "pay")
    assert kunde._mem["dev-b"]["at"] > first and kunde._mem["dev-b"]["saved"]
    assert _json.loads(st.scalar("SELECT data FROM customer_display WHERE device_id='dev-b'"))["state"] == "pay"
    kunde._mem.clear(); kunde._last_write.clear()                         # noqa: E702 – Neustart / anderer Leader
    for state in ("cart", "pay"):                                         # mehrere Meldungen, Uhr weiterhin zurück
        kunde._remember("dev-b", _json.dumps({"state": state, "total": 2}), state)
        assert kunde._mem["dev-b"]["saved"]
        assert _json.loads(st.scalar("SELECT data FROM customer_display WHERE device_id='dev-b'"))["state"] == state
    # Neustart, und das erste Lesen scheitert (rqlite kurz weg): beim nächsten Stand nochmals lesen
    kunde._mem.clear(); kunde._last_write.clear()                         # noqa: E702
    real_scalar = st.scalar
    down = {"on": True}

    def flaky(sql, params=()):
        if down["on"] and "customer_display" in sql:
            raise RuntimeError("rqlite weg")
        return real_scalar(sql, params)
    monkeypatch.setattr(st, "scalar", flaky)
    real_exec = st.execute
    monkeypatch.setattr(st, "execute", lambda sql, params=(): (_ for _ in ()).throw(RuntimeError("weg"))
                        if down["on"] and "customer_display" in sql else real_exec(sql, params))
    kunde._remember("dev-b", _json.dumps({"state": "cart", "total": 3}), "cart")
    assert not kunde._mem["dev-b"]["saved"]
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear(); kunde._last_write.clear()                      # noqa: E702
    monkeypatch.setattr(st, "execute", real_exec)                         # Schreiben ginge wieder, Lesen noch nicht
    kunde._flush("dev-b")
    assert not kunde._mem["dev-b"]["saved"] and "dev-b" in kunde._timers  # bleibt offen, nächster Versuch geplant
    assert _json.loads(real_scalar("SELECT data FROM customer_display WHERE device_id='dev-b'"))["state"] == "pay"
    down["on"] = False
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear(); kunde._last_write.clear()                      # noqa: E702
    kunde._flush("dev-b")                                                 # Nachtragen ohne neue Meldung
    assert kunde._mem["dev-b"]["saved"] and kunde._mem["dev-b"]["seeded"]
    assert _json.loads(real_scalar("SELECT data FROM customer_display WHERE device_id='dev-b'")) == {
        "state": "cart", "total": 3}
    kunde._last_write.clear()
    kunde._remember("dev-b", _json.dumps({"state": "pay", "total": 3}), "pay")   # und der nächste Stand
    assert _json.loads(real_scalar("SELECT data FROM customer_display WHERE device_id='dev-b'"))["state"] == "pay"
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear()


def test_overlapping_first_reports_keep_their_order(client, shop, monkeypatch):  # noqa: F811
    """R70 (Review): Hängt das erste Lesen einer Meldung, darf eine spätere Meldung nicht von ihr überholt werden."""
    import json as _json
    import threading as _th

    from app import kunde, main
    st = main.store
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear(); kunde._mem.clear(); kunde._last_write.clear()   # noqa: E702
    st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
               "VALUES ('XCover 2', 'abd', '2026-01-01T10:00:00', '2036-01-01', 'dev-b')")
    client.put("/api/admin/kunde", auth=AUTH, json={"devices": ["dev-b"]})
    reading, go = _th.Event(), _th.Event()
    real = kunde._stored_at

    def slow(did):
        reading.set()
        go.wait(5)
        return real(did)
    monkeypatch.setattr(kunde, "_stored_at", slow)
    first = _th.Thread(target=kunde._remember, args=("dev-b", _json.dumps({"state": "cart"}), "cart"))
    first.start()
    assert reading.wait(5)
    monkeypatch.setattr(kunde, "_stored_at", real)
    second = _th.Thread(target=kunde._remember, args=("dev-b", _json.dumps({"state": "pay"}), "pay"))
    second.start()
    second.join(0.3)
    go.set()
    first.join(5); second.join(5)                                         # noqa: E702
    assert _json.loads(kunde._mem["dev-b"]["data"])["state"] == "pay"
    assert _json.loads(st.scalar("SELECT data FROM customer_display WHERE device_id='dev-b'"))["state"] == "pay"
    for t in list(kunde._timers.values()):
        t.cancel()
    kunde._timers.clear()
