"""Start-Code für die erste PIN (app/staff.py, Review 2026-12, R56): Eine Person ohne PIN (neu ohne PIN erfasst oder
nach «PIN zurücksetzen») setzt ihre PIN nur mit dem Start-Code aus der Verwaltung bzw. vom Handheld der Festleitung.
Sonst übernähme, wer zuerst am Handheld tippt, die Person – auch eine Festleitung."""
from __future__ import annotations

import time

from tests.test_api import AUTH
from tests.test_staff import H, _add, _login, on  # noqa: F401

SET = "/api/phone/staff/set-pin"


def _new(client, name="Ohne", short="OP", role="service"):
    r = client.post("/api/admin/staff", auth=AUTH, json={"name": name, "short": short, "role": role})
    assert r.status_code == 200, r.text
    j = r.json()
    assert len(j["start_code"]) == 6 and j["start_code"].isdigit()
    return j["id"], j["start_code"]


def _wrong(code):
    return f"{(int(code) + 1) % 1000000:06d}"


def test_first_pin_needs_start_code(on):  # noqa: F811
    from app import core
    sid, code = _new(on)
    # ohne bzw. mit falschem Code: keine PIN, kein Ausweis
    for body in ({"id": sid, "pin": "7410"}, {"id": sid, "pin": "7410", "code": _wrong(code)}):
        r = on.post(SET, json=body)
        assert r.status_code == 422 and r.json()["detail"]["code"] == "start_code", r.text
    assert not core.rt.store.scalar("SELECT pin_hash FROM staff WHERE id=?", (sid,))
    # der Code steht nie lesbar in der Datenbank oder in einer Liste
    row = core.rt.store.query_one("SELECT start_hash, start_until FROM staff WHERE id=?", (sid,))
    assert row["start_hash"] and code not in row["start_hash"] and row["start_until"] > time.time() + 23 * 3600
    people = on.get("/api/admin/staff", auth=AUTH).json()["people"]
    p = next(x for x in people if x["id"] == sid)
    assert p["start_until"] and not any("hash" in k for k in p) and code not in str(people)
    assert "start_until" not in str(on.get("/api/bootstrap").json()["staff"])
    # Prüfen vor der PIN, dann setzen: angemeldet, Code verbraucht
    assert on.post("/api/phone/staff/check-code", json={"id": sid, "code": code}).json() == {"ok": True}
    j = on.post(SET, json={"id": sid, "pin": "7410", "code": code}).json()
    assert j["token"] and j["staff"]["short"] == "OP"
    row = core.rt.store.query_one("SELECT start_hash, start_until, fails FROM staff WHERE id=?", (sid,))
    assert row["start_hash"] is None and row["start_until"] is None and row["fails"] == 0
    assert on.post(SET, json={"id": sid, "pin": "7531", "code": code}).status_code == 409
    # mit PIN erfasst: kein Code
    r = on.post("/api/admin/staff", auth=AUTH, json={"name": "Mit", "short": "MP", "pin": "2580"})
    assert "start_code" not in r.json()


def test_wrong_codes_wait_and_block(on):  # noqa: F811
    from app import core, staff
    sid, code = _new(on)
    for i in range(staff.FAILS_WAIT):
        r = on.post("/api/phone/staff/check-code", json={"id": sid, "code": _wrong(code)})
        assert r.status_code == 422, (i, r.text)
    staff.THROTTLE._fails.clear()                                  # Gerätesperre hier nicht prüfen
    # nach 5 falschen: warten – auch der richtige Code geht nicht
    assert on.post(SET, json={"id": sid, "pin": "7410", "code": code}).status_code == 423
    core.rt.store.execute("UPDATE staff SET wait_until=0, fails=? WHERE id=?", (staff.FAILS_BLOCK - 1, sid))
    r = on.post(SET, json={"id": sid, "pin": "7410", "code": _wrong(code)})
    assert r.status_code == 423
    assert core.rt.store.scalar("SELECT state FROM staff WHERE id=?", (sid,)) == "blocked"
    audit = [r["action"] for r in core.rt.store.query("SELECT action FROM audit_log")]
    assert "staff_blocked" in audit


def test_expired_and_replaced_code(on):  # noqa: F811
    from app import core
    sid, code = _new(on)
    core.rt.store.execute("UPDATE staff SET start_until=? WHERE id=?", (time.time() - 1, sid))
    r = on.post(SET, json={"id": sid, "pin": "7410", "code": code})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "start_code"
    assert not next(p for p in on.get("/api/admin/staff", auth=AUTH).json()["people"] if p["id"] == sid)["start_until"]
    # neuer Code in der Verwaltung: der alte gilt nicht mehr
    new = on.post(f"/api/admin/staff/{sid}/start-code", auth=AUTH).json()["start_code"]
    if new != code:                                                 # (gleich nur mit Wahrscheinlichkeit 1:10^6)
        assert on.post(SET, json={"id": sid, "pin": "7410", "code": code}).status_code == 422
    assert on.post(SET, json={"id": sid, "pin": "7410", "code": new}).status_code == 200
    # mit PIN: kein neuer Code
    assert on.post(f"/api/admin/staff/{sid}/start-code", auth=AUTH).status_code == 409
    audit = [r["action"] for r in core.rt.store.query("SELECT action FROM audit_log")]
    assert "staff_code" in audit


def test_reset_gives_code_and_lead_rules(on):  # noqa: F811
    lead = _add(on, "Lea", "LE", role="lead", pin="9752")
    other = _add(on, "Lia", "LI", role="lead", pin="9753")
    svc = _add(on, "Sam", "SA")
    # Verwaltung: Zurücksetzen gibt den Code
    r = on.put(f"/api/admin/staff/{svc}", auth=AUTH, json={"action": "reset"})
    assert r.status_code == 200 and len(r.json()["start_code"]) == 6
    # Festleitung einer anderen Festleitung: nur mit Admin-Recht (auch der neue Code)
    on.post("/api/admin/users", auth=AUTH, json={"name": "Fl", "role": "lead", "password": "Fl-Passwort-12"})
    fl = ("Fl", "Fl-Passwort-12")
    assert on.put(f"/api/admin/staff/{other}", auth=AUTH, json={"action": "reset"}).status_code == 200
    assert on.post(f"/api/admin/staff/{other}/start-code", auth=fl).status_code == 403
    assert on.post(f"/api/admin/staff/{svc}/start-code", auth=fl).status_code == 200
    # Handheld der Festleitung: Zurücksetzen und neuer Code; andere Festleitung geschützt
    tok = _login(on, lead, "9752")["token"]
    r = on.post(f"/api/phone/staff/{svc}/manage", headers={H: tok}, json={"action": "code"})
    assert r.status_code == 200 and len(code := r.json()["start_code"]) == 6
    assert on.post(f"/api/phone/staff/{other}/manage", headers={H: tok}, json={"action": "code"}).status_code == 403
    assert on.post(SET, json={"id": svc, "pin": "7410", "code": code}).status_code == 200
    r = on.post(f"/api/phone/staff/{svc}/manage", headers={H: tok}, json={"action": "reset"})
    assert r.status_code == 200 and len(r.json()["start_code"]) == 6
    # ohne Anmeldung als Festleitung: kein Code
    assert on.post(f"/api/phone/staff/{svc}/manage", json={"action": "code"}).status_code == 403
