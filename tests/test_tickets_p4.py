"""Ticketing als eigener Bereich: Recht «Ticketing» (ab Festleitung), Vorlage der Ticketkategorien mit Übertragen auf
künftige Vorstellungen, Excel-Vorlage für den Import, «Vorstellung wechseln» mit Ticketing-PIN oder Personal-PIN und
Absicherung beim Ausschalten der persönlichen Anmeldung."""
from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta

from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture
from tests.test_users import PW, _hdr

DAY = (date.today() + timedelta(days=3)).isoformat()
BASE = {"enabled": True, "scope": "all", "devices": {}, "release_min": 15, "qr": True, "vat_code": "", "printer_id": 0}
TPL = [{"name": "Erwachsene", "price_cents": 2500}, {"name": "Kinder", "price_cents": 1000}]


def _on(client, **kw):
    r = client.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _show(client, time="19:30", day=DAY):
    before = {s["id"] for s in client.get("/api/admin/tickets", auth=AUTH).json()["shows"]}
    r = client.post("/api/admin/tickets/shows", auth=AUTH, json={"day": day, "time": time})
    assert r.status_code == 200, r.text
    return next(s for s in r.json()["shows"] if s["id"] not in before)


def _get(client, sid):
    return next(s for s in client.get("/api/admin/tickets", auth=AUTH).json()["shows"] if s["id"] == sid)


def _names(show):
    return [(x["name"], x["price_cents"]) for x in show["types"]]


def _audit(action):
    from app import core
    return [json.loads(r["details"] or "{}") for r in
            core.rt.store.query("SELECT details FROM audit_log WHERE action=? ORDER BY id", (action,))]


def test_permission_and_nav(client):
    from app import auth, core
    core.login_throttle.clear()
    for name, role in (("Vera", "view"), ("Lea", "lead")):
        assert client.post("/api/admin/users", auth=AUTH, json={"name": name, "role": role, "password": PW}).status_code == 200
    v, lead = _hdr(client, "Vera"), _hdr(client, "Lea")
    assert "tickets" in auth.PERMS
    assert client.get("/api/nav", auth=AUTH).json()["tickets"] is False
    _on(client)
    assert client.get("/api/nav", auth=AUTH).json()["tickets"] is True
    assert client.get("/api/admin/tickets", headers=v).status_code == 403                  # Anzeige: nein
    assert client.get("/api/admin/tickets", headers=lead).status_code == 200               # Festleitung: ja
    assert client.post("/api/admin/tickets/shows", headers=lead, json={"day": DAY}).status_code == 200
    assert client.get("/api/admin/tickets/template.xlsx", headers=lead).status_code == 200
    r = client.put("/api/admin/tickets/settings", headers=lead, json={**BASE, "enabled": False})
    assert r.status_code == 403                                     # ein/aus nur, wer Kasse & App darf
    r = client.put("/api/admin/tickets/settings", headers=lead, json={k: v for k, v in BASE.items() if k != "enabled"})
    assert r.status_code == 200 and r.json()["enabled"] is True
    # ein/aus über Kasse & App
    assert client.put("/api/admin/settings", auth=AUTH, json={"ticket_enabled": False}).status_code == 200
    assert client.get("/api/nav", auth=AUTH).json()["tickets"] is False


def test_template_starts_empty_and_applies(client, shop):  # noqa: F811
    st = _on(client)
    assert st["template"] == []                                    # leere Vorlage (auch nach dem Update)
    a = _show(client)
    assert a["tpl"] == 0                                           # ohne Vorlage: Standard bzw. die letzte
    client.put(f"/api/admin/tickets/shows/{a['id']}", auth=AUTH, json={"types": TPL})
    b = _show(client, "20:00")
    assert _names(b) == [("Erwachsene", 2500), ("Kinder", 1000)] and b["tpl"] == 0
    assert client.put(f"/api/admin/tickets/shows/{b['id']}", auth=AUTH, json={"tpl": True}).status_code == 409   # keine Vorlage
    r = client.put("/api/admin/tickets/template", auth=AUTH, json={"types": TPL})
    assert r.status_code == 200 and r.json()["applied"] == 0 and r.json()["template"] == TPL
    c = _show(client, "21:00")
    assert c["tpl"] == 1 and _names(c) == [("Erwachsene", 2500), ("Kinder", 1000)]
    d = _show(client, "22:00")
    own = [{"name": "Alle", "price_cents": 1500}]
    client.put(f"/api/admin/tickets/shows/{d['id']}", auth=AUTH, json={"types": own})            # eigene
    assert _get(client, d["id"])["tpl"] == 0
    past = _show(client, "18:00", (date.today() - timedelta(days=2)).isoformat())
    assert client.put(f"/api/admin/tickets/shows/{past['id']}", auth=AUTH, json={"tpl": True}).status_code == 200
    kids = next(x["id"] for x in _get(client, c["id"])["types"] if x["name"] == "Kinder")
    new = [{"name": "Kinder", "price_cents": 1200}, {"name": "Erwachsene", "price_cents": 2800}, {"name": "AHV", "price_cents": 2000}]
    r = client.put("/api/admin/tickets/template", auth=AUTH, json={"types": new, "apply": True})
    assert r.status_code == 200 and r.json()["applied"] == 1                       # nur c: d eigene, past vergangen
    c2 = _get(client, c["id"])
    assert _names(c2) == [("Kinder", 1200), ("Erwachsene", 2800), ("AHV", 2000)]
    assert next(x["id"] for x in c2["types"] if x["name"] == "Kinder") == kids      # gleiche Kategorie, gleiche ID
    assert _names(_get(client, d["id"])) == [("Alle", 1500)]
    assert _names(_get(client, past["id"])) == [("Erwachsene", 2500), ("Kinder", 1000)]
    # «Nur Vorlage»: Vorstellungen bleiben
    r = client.put("/api/admin/tickets/template", auth=AUTH, json={"types": TPL, "apply": False})
    assert r.json()["applied"] == 0 and _names(_get(client, c["id"]))[0] == ("Kinder", 1200)
    # zurück auf «wie Vorlage»
    client.put(f"/api/admin/tickets/shows/{d['id']}", auth=AUTH, json={"tpl": True})
    d2 = _get(client, d["id"])
    assert d2["tpl"] == 1 and _names(d2) == [("Erwachsene", 2500), ("Kinder", 1000)]
    assert _audit("ticket_template")[-1]["applied"] == 0
    assert client.put("/api/admin/tickets/template", auth=AUTH, json={"types": TPL * 7}).status_code == 422   # max. 12


def test_template_guard_keeps_own(client, shop):  # noqa: F811
    """Wird eine Vorstellung zwischen Lesen und Schreiben auf «eigene» umgestellt, bleibt sie unverändert."""
    from app import core, tickets
    _on(client)
    client.put("/api/admin/tickets/template", auth=AUTH, json={"types": TPL})
    c = _show(client)
    st = core.rt.store
    stmts = tickets.types_stmts(st, c["id"], [{"name": "X", "price_cents": 1}], guard="tpl=1")
    st.execute("UPDATE ticket_shows SET tpl=0 WHERE id=?", (c["id"],))
    st.batch(stmts, transaction=True)
    assert _names(_get(client, c["id"])) == [("Erwachsene", 2500), ("Kinder", 1000)]


def test_excel_template_round_trip(client, shop):  # noqa: F811
    from app import tickets
    _on(client)
    s = _show(client)
    r = client.get("/api/admin/tickets/template.xlsx", auth=AUTH)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert "attachment" in r.headers["content-disposition"] and ".xlsx" in r.headers["content-disposition"]
    rows, epoch = tickets._xlsx_rows(r.content)
    assert rows[0][:3] == ["Vorst. Datum", "Nachname", "Vorname"] and rows[0][8] == "Plätze"
    d = date.fromisoformat(DAY)
    assert rows[1][0] == f"{d.day:02d}.{d.month:02d}.{d.year}"                     # Datum der nächsten Vorstellung
    # der Import erkennt alle Spalten der Vorlage
    imp = client.post(f"/api/admin/tickets/shows/{s['id']}/import", auth=AUTH,
                      files={"file": ("v.xlsx", r.content)}, data={"mode": "replace"}).json()
    assert imp["reservations"] + imp["other_days"] == 2, imp        # zweites Beispiel: Tag der nächsten Vorstellung
    assert set(imp["columns"]) >= {"Vorst. Datum", "Nachname", "Vorname", "Adresse", "PLZ", "Ort", "E-Mail", "Telefon",
                                   "Plätze", "Bemerkung"}


def test_lock_settings(client, shop):  # noqa: F811
    from app import tickets
    st = _on(client)
    assert st["lock"] == "free" and st["pin_set"] is False and st["staff_on"] is False
    r = client.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "lock": "pin"})
    assert r.status_code == 422                                    # zuerst eine PIN
    r = client.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "lock": "lead"})
    assert r.status_code == 409                                    # ohne persönliche Anmeldung
    assert client.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "lock": "pin", "pin": "12"}).status_code == 422
    st = _on(client, lock="pin", pin="4711")
    assert st["lock"] == "pin" and st["pin_set"] is True
    phone = client.get("/api/bootstrap").json()["tickets"]
    assert phone["lock"] == "pin" and phone["pin"]["length"] == 4
    assert phone["pin"]["hash"] == hashlib.sha256((phone["pin"]["salt"] + "4711").encode()).hexdigest()
    assert "4711" not in json.dumps(client.get("/api/admin/tickets", auth=AUTH).json())
    assert _audit("tickets")[-1].get("pin") == "***"
    st = _on(client, lock="pin")                                   # ohne neue PIN: bleibt
    assert st["pin_set"] is True
    # Personal-PIN: erst mit persönlicher Anmeldung; ohne sie gilt am Handheld die Ticketing-PIN
    client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True})
    st = _on(client, lock="lead")
    assert st["lock"] == "lead" and tickets.lock_effective(__import__("app.core").core.rt.store) == "lead"


def test_staff_off_safeguard(client, shop):  # noqa: F811
    _on(client)
    client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True})
    _on(client, lock="lead")
    r = client.put("/api/admin/settings", auth=AUTH, json={"staff_login": False})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ticket_pin_needed"
    assert client.get("/api/admin/settings", auth=AUTH).json()["staff_login"] == "1"          # nichts geändert
    r = client.put("/api/admin/settings", auth=AUTH, json={"staff_login": False, "ticket_pin": "2468"})
    assert r.status_code == 200, r.text
    st = client.get("/api/admin/tickets", auth=AUTH).json()
    assert st["lock"] == "pin" and st["pin_set"] is True and st["lock_note"]["by"]
    assert client.get("/api/bootstrap").json()["tickets"]["lock"] == "pin"
    assert _audit("ticket_lock_auto")
    assert client.get("/api/admin/stats", auth=AUTH).json()["ticket_lock_note"]
    assert client.delete("/api/admin/tickets/lock-note", auth=AUTH).status_code == 200
    assert client.get("/api/admin/tickets", auth=AUTH).json()["lock_note"] is None
    # mit gesetzter PIN: ohne Rückfrage, Sperre wird ebenfalls umgestellt
    client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True})
    _on(client, lock="lead")
    assert client.put("/api/admin/settings", auth=AUTH, json={"staff_login": False}).status_code == 200
    assert client.get("/api/admin/tickets", auth=AUTH).json()["lock"] == "pin"


def test_unlock_and_switch(client, shop):  # noqa: F811
    from tests.test_staff import _add, _login
    _on(client)
    a, b = _show(client), _show(client, "21:00")
    assert client.post("/api/tickets/unlock", json={"lead_id": 1, "pin": "2580"}).status_code == 409   # ohne Anmeldung
    client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True, "staff_pin_len": 4})
    lead = _add(client, "Lena", "LE", role="lead", pin="2580")
    serv = _add(client, "Sami", "SA", role="service", pin="3691")
    # R7: an der Ticketkasse ist mit persönlicher Anmeldung immer jemand angemeldet (sonst 401)
    assert client.post("/api/tickets/unlock", json={"lead_id": serv, "pin": "3691"}).status_code == 401
    client.headers["X-Festpos-Staff"] = _login(client, serv, "3691")["token"]
    assert client.post("/api/tickets/unlock", json={"lead_id": serv, "pin": "3691"}).status_code == 403   # keine Festleitung
    assert client.post("/api/tickets/unlock", json={"lead_id": lead, "pin": "1111"}).status_code == 401
    r = client.post("/api/tickets/unlock", json={"lead_id": lead, "pin": "2580"})
    assert r.status_code == 200 and r.json()["label"].startswith("Lena")
    proof = r.json()["proof"]
    r = client.post("/api/tickets/switch", json={"from_id": a["id"], "to_id": b["id"], "how": "lead", "lead_id": lead,
                                                 "proof": proof})
    assert r.status_code == 200
    log = _audit("ticket_switch")[-1]
    assert log["how"] == "lead" and log["by"].startswith("Lena") and log["from"].endswith("19:30") and log["to"].endswith("21:00")
    # ohne (oder mit fremdem) Nachweis: keine Festleitung im Protokoll
    other = _add(client, "Lou", "LO", role="lead", pin="1470")
    for body in ({"lead_id": lead}, {"lead_id": other, "proof": proof}, {"lead_id": lead, "proof": proof[:-1] + ("1" if proof.endswith("0") else "0")}):
        assert client.post("/api/tickets/switch", json={"to_id": b["id"], "how": "lead", **body}).status_code == 200
        log = _audit("ticket_switch")[-1]
        assert "by" not in log and log["unverified"] is True, body
    from app import staff
    assert staff.read_token(proof) is None                          # kein Ausweis (eigener Zweck)
    assert client.post("/api/tickets/switch", json={"to_id": b["id"], "how": "x"}).status_code == 422


def test_template_apply_counts_writes_and_survives_stale_ids(client, shop, monkeypatch):  # noqa: F811
    """Gezählt wird, was geschrieben wurde; eine inzwischen gelöschte Kategorie entsteht wieder."""
    from app import core, tickets
    _on(client)
    client.put("/api/admin/tickets/template", auth=AUTH, json={"types": TPL})
    c, d, e = _show(client), _show(client, "21:00"), _show(client, "22:00")
    st = core.rt.store
    real = tickets.types_stmts

    def stale(store, sid, items, guard=""):                       # zwischen Lesen und Schreiben ändert jemand anders
        out = real(store, sid, items, guard)
        if sid == d["id"]:
            st.execute("UPDATE ticket_shows SET tpl=0 WHERE id=?", (sid,))
        if sid == e["id"]:                                         # inzwischen geschlossen: bleibt, wie sie ist
            st.execute("UPDATE ticket_shows SET closed=1 WHERE id=?", (sid,))
        if sid == c["id"]:
            st.execute("DELETE FROM ticket_types WHERE show_id=? AND name='Erwachsene'", (sid,))
        return out
    monkeypatch.setattr(tickets, "types_stmts", stale)
    new = [{"name": "Erwachsene", "price_cents": 3000}, {"name": "Kinder", "price_cents": 1000}]
    r = client.put("/api/admin/tickets/template", auth=AUTH, json={"types": new, "apply": True})
    assert r.status_code == 200 and r.json()["applied"] == 1, r.json()        # d inzwischen eigene: nicht gezählt
    assert _names(_get(client, c["id"])) == [("Erwachsene", 3000), ("Kinder", 1000)]
    assert _names(_get(client, d["id"])) == [("Erwachsene", 2500), ("Kinder", 1000)]
    assert _names(_get(client, e["id"])) == [("Erwachsene", 2500), ("Kinder", 1000)]
    assert _audit("ticket_template")[-1]["applied"] == 1


def test_lead_lock_needs_staff_login_at_write_time(client, shop, monkeypatch):  # noqa: F811
    from app import core, tickets
    _on(client)
    st = core.rt.store
    st.batch([tickets.lock_stmt("lead")], transaction=True)        # persönliche Anmeldung aus: wird nicht gesetzt
    assert tickets.lock_mode(st) == "free"
    client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True})
    st.batch([tickets.lock_stmt("lead")], transaction=True)
    assert tickets.lock_mode(st) == "lead"
    # ausschalten stellt im selben Schreibbefehl um, auch wenn «lead» erst nach dem Lesen gesetzt wurde
    _on(client, lock="pin", pin="1357")
    real = tickets.lock_mode
    calls = []

    def late(store):
        calls.append(1)
        out = real(store)
        store.execute("UPDATE settings SET value='lead' WHERE key='ticket_lock'")
        return out
    monkeypatch.setattr(tickets, "lock_mode", late)
    assert client.put("/api/admin/settings", auth=AUTH, json={"staff_login": False}).status_code == 200
    monkeypatch.undo()
    assert calls and tickets.lock_mode(st) == "pin"
    assert tickets.lock_note(st) and _audit("ticket_lock_auto")      # Vermerk und Protokoll auch beim späten «lead»


def test_late_lead_without_pin_blocks_staff_off(client, shop, monkeypatch):  # noqa: F811
    """«lead» erst nach dem Lesen gesetzt und keine Ticketing-PIN: nicht ausschalten (sonst wäre der Wechsel frei)."""
    from app import core, tickets
    _on(client)
    st = core.rt.store
    client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True})
    real = tickets.lock_mode

    def late(store):
        out = real(store)
        store.batch([tickets.lock_stmt("lead")], transaction=True)
        return out
    monkeypatch.setattr(tickets, "lock_mode", late)
    r = client.put("/api/admin/settings", auth=AUTH, json={"staff_login": False, "receipt_footer": "Danke"})
    monkeypatch.undo()
    assert r.status_code == 409 and r.json()["detail"]["code"] == "ticket_pin_needed"
    assert st.setting("staff_login") == "1" and tickets.lock_mode(st) == "lead"     # nichts geschrieben
    assert st.setting("receipt_footer", "") != "Danke" and not tickets.lock_note(st)
    assert not _audit("ticket_lock_auto") and not _audit("staff_login_off")
    # mit PIN im selben Schreibbefehl geht es
    monkeypatch.setattr(tickets, "lock_mode", lambda store: "free")
    r = client.put("/api/admin/settings", auth=AUTH, json={"staff_login": False, "ticket_pin": "2468"})
    monkeypatch.undo()
    assert r.status_code == 200, r.text
    assert tickets.lock_effective(st) == "pin" and _audit("ticket_lock_auto") == [{"lock": "pin", "pin": "***"}]
