"""T80: Gerätefunktionen pro Handheld – eine Stelle für Bestellen, Ticketkasse, Ticketkontrolle, Gästeanzeige und
Mitteilungen; gespeichert in den bisherigen Einstellungen, alte Zuordnungen gelten weiter."""
from __future__ import annotations

import json

from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture

URL = "/api/admin/devices/functions"


def _devices(st):
    for name, serial, dev in (("XCover 1", "abc", "dev-a"), ("XCover 2", "def", "dev-b"), ("XCover 3", "ghi", "dev-c")):
        st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
                   "VALUES (?, ?, '2026-01-01T10:00:00', '2036-01-01', ?)", (name, serial, dev))


def _put(client, dev, **kw):
    return client.put(f"{URL}/{dev}", auth=AUTH, json={"order": "table", **kw})


def test_functions_rules_and_storage(client, shop):  # noqa: F811
    from app import main
    st = main.store
    _devices(st)
    s = client.get(URL, auth=AUTH).json()
    assert s["tickets"] is False and s["staff_login"] is False
    assert s["devices"]["dev-a"] == {"name": "XCover 1", "order": "table", "ticket_sell": True, "ticket_check": True,
                                     "guest": False, "messages": False}           # Standard wie vor T80: Ticketing überall
    assert client.get(URL).status_code == 401                                   # nur Verwaltung

    # Regeln: unbekanntes Gerät, «nicht bestellen» ohne Ticketfunktion, Gästeanzeige ohne Bestellen
    assert _put(client, "dev-x").status_code == 404
    assert _put(client, "dev-a", order="none").status_code == 422
    assert _put(client, "dev-a", order="none", ticket_check=True, guest=True).status_code == 422
    assert _put(client, "dev-a", order="other").status_code == 422

    # Theke mit Gästeanzeige und Mitteilungen; Ticketkasse beim Bestellen
    d = _put(client, "dev-a", order="counter", ticket_sell=True, ticket_check=True, guest=True, messages=True).json()
    assert d["devices"]["dev-a"] == {"name": "XCover 1", "order": "counter", "ticket_sell": True, "ticket_check": True,
                                     "guest": True, "messages": True}
    # nur Einlass; nur Ticketkasse
    _put(client, "dev-b", order="none", ticket_check=True)
    d = _put(client, "dev-c", order="none", ticket_sell=True).json()["devices"]
    assert (d["dev-b"]["order"], d["dev-b"]["ticket_sell"], d["dev-b"]["ticket_check"]) == ("none", False, True)
    assert (d["dev-c"]["order"], d["dev-c"]["ticket_sell"], d["dev-c"]["ticket_check"]) == ("none", True, False)
    assert json.loads(st.setting("ticket_devices")) == {"dev-a": "both", "dev-b": "check", "dev-c": "only"}
    assert json.loads(st.setting("ticket_check_devices")) == ["dev-a", "dev-b"]
    assert json.loads(st.setting("counter_devices")) == ["dev-a"]
    assert json.loads(st.setting("customer_display_devices")) == ["dev-a"]
    assert json.loads(st.setting("msg_devices")) == ["dev-a"]
    assert st.setting("ticket_scope") == "devices"

    # zurück auf «am Tisch, nichts weiter»: Gerät aus allen Listen, Stand der Gästeanzeige gelöscht
    st.execute("INSERT INTO customer_display(device_id, data, at) VALUES ('dev-a', '{}', '2026-01-01T10:00:00')")
    _put(client, "dev-a")
    assert json.loads(st.setting("ticket_devices")) == {"dev-b": "check", "dev-c": "only"}
    assert json.loads(st.setting("counter_devices")) == json.loads(st.setting("msg_devices")) == []
    assert st.scalar("SELECT COUNT(*) FROM customer_display") == 0
    log = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "device_functions"]
    assert len(log) == 4


def test_functions_legacy_settings(client, shop):  # noqa: F811
    """Vor T80: «Ticketing auf allen Handhelds» und keine eigene Kontrollliste – gilt so weiter, bis geändert wird."""
    from app import main
    st = main.store
    _devices(st)
    s = {"enabled": True, "scope": "all", "devices": {}, "release_min": 15, "qr": True, "vat_code": "", "printer_id": 0}
    assert client.put("/api/admin/tickets/settings", auth=AUTH, json=s).status_code == 200
    d = client.get(URL, auth=AUTH).json()
    assert d["tickets"] is True and d["qr"] is True
    assert all(x["ticket_sell"] and x["ticket_check"] and x["order"] == "table" for x in d["devices"].values())
    d = _put(client, "dev-c").json()["devices"]                                  # ein Gerät ohne Tickets
    assert [k for k, x in d.items() if x["ticket_sell"] and x["ticket_check"]] == ["dev-a", "dev-b"]
    assert not d["dev-c"]["ticket_sell"] and not d["dev-c"]["ticket_check"]
    assert json.loads(st.setting("ticket_devices")) == {"dev-a": "both", "dev-b": "both"}
    # Ticket-Einstellungen speichern (ohne Geräte): Zuordnung bleibt
    s2 = {k: v for k, v in s.items() if k not in ("scope", "devices")}
    assert client.put("/api/admin/tickets/settings", auth=AUTH, json=s2).status_code == 200
    assert st.setting("ticket_scope") == "devices"
    assert json.loads(st.setting("ticket_devices")) == {"dev-a": "both", "dev-b": "both"}


def test_functions_concurrent_save(client, shop, monkeypatch):  # noqa: F811
    """Zwei Speichervorgänge gleichzeitig (auch auf zwei Pi): keiner überschreibt den anderen – wer zu spät schreibt,
    liest neu und wendet seine Änderung auf den neuen Stand an; klappt es nie, 409 und nichts geändert."""
    from app import kunde, main
    st = main.store
    _devices(st)
    up = "INSERT INTO settings(key,value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value"
    real, calls = kunde.devices_on, []

    def other_save(store):                   # während des Lesens speichert jemand anders dev-b an der Theke
        calls.append(1)
        if len(calls) == 1:
            store.batch([(up, ("counter_devices", '["dev-b"]')), (up, ("fn_rev", "7"))])
        return real(store)
    monkeypatch.setattr(kunde, "devices_on", other_save)
    assert _put(client, "dev-a", order="counter").status_code == 200
    assert json.loads(st.setting("counter_devices")) == ["dev-a", "dev-b"]
    assert st.setting("fn_rev") == "8"

    def always(store):                       # immer jemand schneller
        st.execute(up, ("fn_rev", str(int(st.setting("fn_rev")) + 10)))
        return real(store)
    monkeypatch.setattr(kunde, "devices_on", always)
    r = _put(client, "dev-c", order="counter")
    assert r.status_code == 409
    assert json.loads(st.setting("counter_devices")) == ["dev-a", "dev-b"]


def test_other_settings_keep_assignments(client, shop):  # noqa: F811
    """Ticket-Einstellungen, Mitnehmen und Gästeanzeige: schreiben sie Zuordnungen, erhöhen sie den Zähler (ein
    gleichzeitiges Speichern der Funktionen liest dann neu); ohne mitgeschickte Geräte bleibt die Zuordnung, wie sie
    ist – ein später geschriebener alter Stand kann so keine neuere Funktion überschreiben."""
    from app import main
    st = main.store
    _devices(st)
    _put(client, "dev-a", order="counter", ticket_sell=True)
    rev = st.setting("fn_rev")
    s = {"enabled": True, "release_min": 15, "qr": True, "vat_code": "", "printer_id": 0}
    assert client.put("/api/admin/tickets/settings", auth=AUTH, json=s).status_code == 200
    r = client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": False})
    assert r.status_code == 200, r.text
    assert st.setting("fn_rev") == rev                                         # nichts an den Zuordnungen geändert
    assert json.loads(st.setting("counter_devices")) == ["dev-a"]
    assert json.loads(st.setting("ticket_devices")) == {"dev-a": "both", "dev-b": "both", "dev-c": "both"}   # vor T80: alle
    # mit Geräten (alte Aufrufe): Zähler weiter
    r = client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": False, "counter": ["dev-a", "dev-b"]})
    assert r.status_code == 200, r.text
    assert int(st.setting("fn_rev")) == int(rev) + 1
    assert client.put("/api/admin/tickets/settings", auth=AUTH, json={**s, "devices": {"dev-c": "only"}}).status_code == 200
    assert client.put("/api/admin/kunde", auth=AUTH, json={"devices": ["dev-b"]}).status_code == 200
    assert int(st.setting("fn_rev")) == int(rev) + 3
    d = _put(client, "dev-c", order="none", ticket_check=True).json()["devices"]   # liest den neuen Stand
    assert d["dev-b"]["order"] == "counter" and d["dev-b"]["guest"] and d["dev-c"]["ticket_check"]
    assert json.loads(st.setting("ticket_devices")) == {"dev-a": "both", "dev-b": "both", "dev-c": "check"}


def test_ticket_settings_merge_without_stale_read(client, shop, monkeypatch):  # noqa: F811
    """Alte Aufrufe von PUT /tickets/settings mit Geräten: zusammengeführt im Schreibbefehl, nicht aus einem vorher
    gelesenen Stand – eine unmittelbar vor dem Schreiben gespeicherte Gerätefunktion bleibt erhalten; «off» entfernt
    das Gerät."""
    from app import main
    st = main.store
    _devices(st)
    _put(client, "dev-b")                                                      # vor T80 «alle» -> je Gerät gespeichert
    real = st.batch

    def other_save_first(stmts, *a, **kw):   # nach jedem Lesen, direkt vor dem Schreiben: dev-a wird «nur Einlass»
        if any("ticket_devices" in sql or "ticket_devices" in map(str, p) for sql, p in stmts):
            real([("UPDATE settings SET value=json_set(value, '$.\"dev-a\"', 'check') WHERE key='ticket_devices'", ())])
        return real(stmts, *a, **kw)
    monkeypatch.setattr(st, "batch", other_save_first)
    s = {"enabled": True, "release_min": 15, "qr": True, "vat_code": "", "printer_id": 0}
    r = client.put("/api/admin/tickets/settings", auth=AUTH, json={**s, "devices": {"dev-c": "only", "dev-b": "off"}})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(st, "batch", real)
    assert json.loads(st.setting("ticket_devices")) == {"dev-a": "check", "dev-c": "only"}
