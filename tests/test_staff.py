"""Persönliche Anmeldung am Handheld (app/staff.py): Personal mit Name, Kürzel und eigener PIN, «Neu hier?» mit
Freigabe, Festleitung am Handheld, Ausweis mit Ablauf, Rechte und offene Tische der Person, Abrechnung pro Person,
Name auf dem Bon."""
from __future__ import annotations

import hashlib
import time

import pytest

from tests.test_api import AUTH, setup_shop

H = "X-Festpos-Staff"


@pytest.fixture()
def on(client):
    r = client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True, "staff_hours": 12, "staff_pin_len": 4})
    assert r.status_code == 200, r.text
    return client


def _add(client, name, short, role="service", pin="2580"):
    r = client.post("/api/admin/staff", auth=AUTH, json={"name": name, "short": short, "role": role, "pin": pin})
    assert r.status_code == 200, r.text
    return r.json()["id"]


def _login(client, sid, pin="2580"):
    r = client.post("/api/phone/staff/login", json={"id": sid, "pin": pin})
    assert r.status_code == 200, r.text
    return r.json()


def _pid(client):
    prods = client.get("/api/admin/products", auth=AUTH).json()
    if not prods:
        setup_shop(client)
        prods = client.get("/api/admin/products", auth=AUTH).json()
    return prods[0]["id"]


def _order(client, token=None, table="5", header=None, uuid=None):
    pid = _pid(client)
    body = {"client_uuid": uuid or f"u-{time.time_ns()}", "table": table, "device": "frei erfunden",
            "lines": [{"product_id": pid, "qty": 2}]}
    if token:
        body["staff"] = token
    return client.post("/api/orders", json=body, headers={H: header} if header else {})


def test_add_login_and_boot(on):
    a = _add(on, "Anna", "am")
    b = _add(on, "Anna", "ab", role="storno")
    _add(on, "Beat", "BE")
    boot = on.get("/api/bootstrap").json()["staff"]
    assert boot["on"] and boot["pin_len"] == 4
    labels = {p["short"]: p["label"] for p in boot["people"]}
    assert labels == {"AM": "Anna (AM)", "AB": "Anna (AB)", "BE": "Beat"}       # gleiche Vornamen: mit Kürzel
    assert not any("pin" in k and k not in ("has_pin", "pin_len") for p in boot["people"] for k in p)   # nie Hash
    assert not any("role" in p for p in boot["people"])
    j = _login(on, b)
    assert j["staff"]["label"] == "Anna (AB)" and j["staff"]["role"] == "storno"
    off = j["offline"]
    assert hashlib.pbkdf2_hmac("sha256", b"2580", bytes.fromhex(off["salt"]), off["iter"]).hex() == off["hash"]
    assert j["exp"] - time.time() > 11 * 3600
    # Kürzel eindeutig, ohne Rücksicht auf Gross/Klein
    assert on.post("/api/admin/staff", auth=AUTH, json={"name": "Andrea", "short": "AM"}).status_code == 409
    # zu einfache PIN, falsche Länge
    assert on.post("/api/admin/staff", auth=AUTH, json={"name": "C", "short": "CC", "pin": "1234"}).status_code == 422
    assert on.post("/api/admin/staff", auth=AUTH, json={"name": "C", "short": "CC", "pin": "13579"}).status_code == 422
    assert a


def test_wrong_pin_wait_and_block(on):
    sid = _add(on, "Dora", "DO")
    for _ in range(4):
        assert on.post("/api/phone/staff/login", json={"id": sid, "pin": "1111"}).status_code == 401
    assert on.post("/api/phone/staff/login", json={"id": sid, "pin": "1111"}).status_code == 401   # 5.: warten
    assert on.post("/api/phone/staff/login", json={"id": sid, "pin": "2580"}).status_code == 423
    from app import core
    core.rt.store.execute("UPDATE staff SET wait_until=0 WHERE id=?", (sid,))
    for _ in range(5):
        on.post("/api/phone/staff/login", json={"id": sid, "pin": "1111"})
        core.rt.store.execute("UPDATE staff SET wait_until=0 WHERE id=?", (sid,))
    r = on.get("/api/admin/staff", auth=AUTH).json()
    assert next(p for p in r["people"] if p["id"] == sid)["state"] == "blocked"
    assert on.post("/api/phone/staff/login", json={"id": sid, "pin": "2580"}).status_code == 423
    assert on.put(f"/api/admin/staff/{sid}", auth=AUTH, json={"action": "unblock"}).status_code == 200
    _login(on, sid)
    audit = str(on.get("/api/admin/audit", auth=AUTH).json())
    assert "2580" not in audit and "staff_blocked" in audit


def test_enrol_and_approve_with_lead_pin(on):
    lead = _add(on, "Lea", "LE", role="lead", pin="9752")
    r = on.post("/api/phone/staff/enrol", json={"name": "Neu", "short": "nn", "pin": "4826"})
    assert r.status_code == 200, r.text
    sid = r.json()["id"]
    assert sid not in [p["id"] for p in on.get("/api/bootstrap").json()["staff"]["people"]]
    assert on.post("/api/phone/staff/login", json={"id": sid, "pin": "4826"}).status_code == 404   # wartet
    # Freigabe ohne Festleitung: nein; mit falscher PIN: nein; mit PIN der Festleitung: ja
    assert on.post(f"/api/phone/staff/{sid}/approve", json={}).status_code == 403
    assert on.post(f"/api/phone/staff/{sid}/approve", json={"lead_id": lead, "lead_pin": "1357"}).status_code == 401
    service = _add(on, "Sam", "SA")
    assert on.post(f"/api/phone/staff/{sid}/approve", json={"lead_id": service, "lead_pin": "2580"}).status_code == 403
    assert on.post(f"/api/phone/staff/{sid}/approve", json={"lead_id": lead, "lead_pin": "9752"}).status_code == 200
    assert _login(on, sid, "4826")["staff"]["role"] == "service"


def test_lead_on_handheld(on):
    lead = _add(on, "Lea", "LE", role="lead", pin="9752")
    other_lead = _add(on, "Lio", "LI", role="lead", pin="9752")
    svc = _add(on, "Sam", "SA")
    tok = _login(on, lead, "9752")["token"]
    assert on.get("/api/phone/staff").status_code == 403                          # nur angemeldete Festleitung
    lst = on.get("/api/phone/staff", headers={H: tok}).json()["people"]
    assert {p["short"] for p in lst} == {"LE", "LI", "SA"}
    # Person hinzufügen (Rolle höchstens Storno), PIN zurücksetzen, sperren
    r = on.post("/api/phone/staff/add", headers={H: tok}, json={"name": "Tim", "short": "TI", "role": "storno", "pin": "3691"})
    assert r.status_code == 200, r.text
    assert on.post("/api/phone/staff/add", headers={H: tok},
                   json={"name": "X", "short": "XX", "role": "lead", "pin": "3691"}).status_code == 422
    assert on.post(f"/api/phone/staff/{other_lead}/manage", headers={H: tok}, json={"action": "block"}).status_code == 403
    r = on.post(f"/api/phone/staff/{svc}/manage", headers={H: tok}, json={"action": "reset"})
    assert r.status_code == 200 and len(code := r.json()["start_code"]) == 6          # Start-Code (R56)
    r = on.post("/api/phone/staff/login", json={"id": svc, "pin": "2580"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "need_pin"
    assert on.post("/api/phone/staff/set-pin", json={"id": svc, "pin": "1111", "code": code}).status_code == 422
    j = on.post("/api/phone/staff/set-pin", json={"id": svc, "pin": "7410", "code": code}).json()
    assert j["staff"]["short"] == "SA" and j["token"]
    assert on.post("/api/phone/staff/set-pin", json={"id": svc, "pin": "7531", "code": code}).status_code == 409  # einmal
    stok = j["token"]
    assert on.post(f"/api/phone/staff/{svc}/manage", headers={H: tok}, json={"action": "block"}).status_code == 200
    # gesperrt: der Ausweis gilt nicht mehr (keine Rechte), anmelden geht nicht
    assert on.get("/api/bootstrap", headers={H: stok}).json()["can_storno"] is False


def test_token_rights_and_expiry(on, monkeypatch):
    from app import devices, staff
    cert = {"serial": "abc", "name": "XCover 9", "days_left": 999}
    monkeypatch.setattr(devices, "client_cert", lambda request: cert)
    svc, sto = _add(on, "Sam", "SA"), _add(on, "Sina", "SI", role="storno")
    t_svc, t_sto = _login(on, svc)["token"], _login(on, sto)["token"]
    # die Rolle der Person zählt (das Gerät hat keine Rolle), ohne Anmeldung: Bedienung
    assert on.get("/api/bootstrap", headers={H: t_sto}).json()["can_storno"] is True
    assert on.get("/api/bootstrap", headers={H: t_svc}).json()["can_storno"] is False
    assert on.get("/api/bootstrap").json()["can_storno"] is False
    # Ausweis an ein anderes Gerät gebunden: ungültig
    monkeypatch.setattr(devices, "client_cert", lambda request: {**cert, "serial": "def", "name": "XCover 8"})
    assert on.get("/api/bootstrap", headers={H: t_sto}).json()["can_storno"] is False
    monkeypatch.setattr(devices, "client_cert", lambda request: cert)
    # gefälscht / abgelaufen
    assert on.get("/api/bootstrap", headers={H: t_sto[:-2] + "xx"}).json()["can_storno"] is False
    p = staff.read_token(t_sto)
    old = staff.make_token({**p, "e": int(time.time()) - 5})
    assert on.get("/api/bootstrap", headers={H: old}).json()["can_storno"] is False
    # Tagesabschluss meldet alle ab (Einstellung staff_logout_closing, Standard an)
    from app import core
    core.rt.store.batch(staff.closing_stmts(core.rt.store))
    assert on.get("/api/bootstrap", headers={H: t_sto}).json()["can_storno"] is False


def test_order_tab_and_settlement(on):
    from app import core
    on.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "own"})
    a, b = _add(on, "Anna", "AM"), _add(on, "Beat", "BE")
    ta, tb = _login(on, a)["token"], _login(on, b)["token"]
    # Bestellung mit dem Ausweis von Anna, gesendet, während Beat angemeldet ist (Ausgang): gehört Anna
    r = _order(on, token=ta, header=tb, table="7")
    assert r.status_code == 200, r.text
    row = core.rt.store.query_one("SELECT device, staff_id, tab_id FROM orders WHERE id=?", (r.json()["order_id"],))
    assert row["device"] == "Anna" and row["staff_id"] == a                      # Name aus dem Ausweis, nicht vom Handy
    tab = core.rt.store.query_one("SELECT * FROM tabs WHERE id=?", (row["tab_id"],))
    assert tab["owner"] == f"staff:{a}" and tab["owner_name"] == "Anna"
    tabs_b = on.get("/api/tabs", headers={H: tb}).json()["tabs"]
    assert tabs_b[0]["can_pay"] is False and tabs_b[0]["mine"] is False
    assert on.get("/api/tabs", headers={H: ta}).json()["tabs"][0]["mine"] is True
    # Anna übergibt an Beat, Beat kassiert
    r = on.post("/api/phone/staff/transfer", headers={H: ta}, json={"tabs": [tab["id"]], "to": b})
    assert r.status_code == 200 and r.json()["moved"] == 1
    assert on.post("/api/phone/staff/transfer", headers={H: ta}, json={"tabs": [tab["id"]], "to": a}).status_code == 403
    total = on.get(f"/api/tabs/{tab['id']}", headers={H: tb}).json()["open"]
    r = on.post(f"/api/tabs/{tab['id']}/pay", headers={H: tb, "X-Festpos-Device": "Beat"},
                json={"key": "k" * 12, "amount_cents": total, "payment": "cash", "tip_cents": 100})
    assert r.status_code == 200, r.text
    # Person mit offenem Tisch: nicht löschen
    assert on.delete(f"/api/admin/staff/{b}", auth=AUTH).status_code in (200, 409)
    on.post(f"/api/tabs/{tab['id']}/close", headers={H: tb})
    # sofort kassierte Bestellung von Anna (anderer Tisch, ohne «Tisch offen»)
    on.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "now"})
    r = _order(on, token=ta, table="8", uuid="sofort-anna")
    assert r.status_code == 200, r.text
    on.post("/api/orders/payment", json={"client_uuid": "sofort-anna", "payment": "twint"})
    s = on.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    per = {x["staff"]: x for x in s["by_staff"]}
    assert per["Beat"]["by_payment"] == {"cash": total} and per["Beat"]["tips"] == 100
    assert per["Anna"]["orders"] == 2 and sum(per["Anna"]["by_payment"].values()) > 0


def test_bon_shows_first_name(on):
    from app import core, print_service
    a = _add(on, "Anna", "AM")
    ta = _login(on, a)["token"]
    r = _order(on, token=ta)
    assert r.status_code == 200, r.text
    row = core.rt.store.query_one("SELECT * FROM orders WHERE id=?", (r.json()["order_id"],))
    assert row["device"] == "Anna" and print_service is not None


def test_delete_and_delete_all(on):
    a, b = _add(on, "Anna", "AM"), _add(on, "Beat", "BE")
    tok = _login(on, a)["token"]
    assert on.delete(f"/api/admin/staff/{a}", auth=AUTH).status_code == 200
    assert on.post("/api/phone/staff/login", json={"id": a, "pin": "2580"}).status_code == 404
    assert on.get("/api/bootstrap", headers={H: tok}).json()["staff"]["people"][0]["id"] == b
    r = on.delete("/api/admin/staff", auth=AUTH)
    assert r.status_code == 200 and r.json()["deleted"] == 1
    assert on.get("/api/bootstrap").json()["staff"]["people"] == []


def test_lead_role_only_admin(on):
    on.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": "Lea-Passwort-1"})
    lea = ("Lea", "Lea-Passwort-1")
    assert on.post("/api/admin/staff", auth=lea, json={"name": "X", "short": "XY", "role": "lead"}).status_code == 403
    r = on.post("/api/admin/staff", auth=lea, json={"name": "X", "short": "XY", "role": "storno"})
    assert r.status_code == 200
    assert on.put(f"/api/admin/staff/{r.json()['id']}", auth=lea, json={"role": "lead"}).status_code == 403


def test_off_by_default(client):
    assert client.get("/api/bootstrap").json()["staff"] == {"on": False}
    assert client.post("/api/phone/staff/login", json={"id": 1, "pin": "2580"}).status_code == 409


def test_rename_logs_out(on, monkeypatch):
    from app import devices
    monkeypatch.setattr(devices, "client_cert", lambda request: {"serial": "abc", "name": "XCover 9", "days_left": 999})
    sid = _add(on, "Sina", "SI", role="storno")
    tok = _login(on, sid)["token"]
    assert on.get("/api/bootstrap", headers={H: tok}).json()["can_storno"] is True
    assert on.put(f"/api/admin/staff/{sid}", auth=AUTH, json={"short": "sn"}).status_code == 200
    assert on.get("/api/bootstrap", headers={H: tok}).json()["can_storno"] is False
    assert on.get("/api/admin/staff", auth=AUTH).json()["people"][0]["short"] == "SN"


def test_menu_shows_staff_page_only_when_on(client):
    assert client.get("/api/nav").json()["staff"] is False
    client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True})
    assert client.get("/api/nav").json()["staff"] is True


def test_review_fixes(on, monkeypatch):
    """Review: Ausweis mit Nicht-ASCII, gelöschte Person als Tisch-Eigentümer, Zähler der Fehlversuche, Übergabe nur
    vom bisherigen Eigentümer, PIN-Reset einer Festleitung nur mit Recht admin."""
    from app import core, staff
    assert staff.read_token("a.é") is None and staff.read_token("ä" * 10 + "." + "b") is None
    assert _order(on, token="a.é").status_code == 200                     # kein Serverfehler, Name vom Handy
    # gelöschte Person: Bestellung bleibt ihr, der offene Tisch nicht
    on.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open"})
    a = _add(on, "Gone", "GO")
    tok = _login(on, a)["token"]
    assert on.delete(f"/api/admin/staff/{a}", auth=AUTH).status_code == 200
    r = _order(on, token=tok, table="11")
    assert r.status_code == 200, r.text
    row = core.rt.store.query_one("SELECT o.staff_id, o.device, t.owner FROM orders o JOIN tabs t ON t.id=o.tab_id "
                                  "WHERE o.id=?", (r.json()["order_id"],))
    assert row["staff_id"] == a and row["device"] == "Gone" and row["owner"] != f"staff:{a}"
    # Fehlversuche werden im Schreibbefehl gezählt
    d = _add(on, "Dora", "DO")
    for _ in range(3):
        on.post("/api/phone/staff/login", json={"id": d, "pin": "1111"})
    assert core.rt.store.scalar("SELECT fails FROM staff WHERE id=?", (d,)) == 3
    # Übergabe: nur, wenn der Tisch noch dem bisherigen Eigentümer gehört
    from app import tabs
    tid = core.rt.store.scalar("SELECT id FROM tabs WHERE closed_at IS NULL LIMIT 1")
    with pytest.raises(tabs.TabError):
        tabs.transfer(core.rt.store, tab_id=tid, owner="staff:99", owner_name="X", by="t", expect_owner="staff:12345")
    tabs.transfer(core.rt.store, tab_id=tid, owner="staff:99", owner_name="X", by="t")
    assert core.rt.store.scalar("SELECT owner FROM tabs WHERE id=?", (tid,)) == "staff:99"
    # PIN einer Festleitung zurücksetzen: nur mit Recht admin
    lead = _add(on, "Lea", "LE", role="lead", pin="9752")
    on.post("/api/admin/users", auth=AUTH, json={"name": "Fl", "role": "lead", "password": "Fl-Passwort-12"})
    fl = ("Fl", "Fl-Passwort-12")
    assert on.put(f"/api/admin/staff/{lead}", auth=fl, json={"action": "reset"}).status_code == 403
    assert on.put(f"/api/admin/staff/{lead}", auth=AUTH, json={"action": "reset"}).status_code == 200


def test_review2_atomic_edit_delete_transfer(on):
    """Review 2: Bearbeiten in einem Batch (nichts halb gespeichert), Zurücksetzen + gesperrt in einer Anfrage,
    Wächter gegen inzwischen geänderte Person, Löschen nur ohne offenen Tisch, Übergabe an Person nur mit Anmeldung."""
    from app import core, staff
    a, b = _add(on, "Anna", "AM"), _add(on, "Beat", "BE")
    # Zurücksetzen und Kürzel schon vergeben: 409, die PIN bleibt
    r = on.put(f"/api/admin/staff/{a}", auth=AUTH, json={"action": "reset", "short": "be"})
    assert r.status_code == 409
    assert core.rt.store.scalar("SELECT pin_hash FROM staff WHERE id=?", (a,))
    # Zurücksetzen und gesperrt in einer Anfrage
    assert on.put(f"/api/admin/staff/{a}", auth=AUTH, json={"action": "reset", "blocked": True}).status_code == 200
    row = core.rt.store.query_one("SELECT pin_hash, state FROM staff WHERE id=?", (a,))
    assert row["pin_hash"] is None and row["state"] == "blocked"
    # mehrere Änderungen in einer Anfrage: alle zusammen
    r = on.put(f"/api/admin/staff/{a}", auth=AUTH, json={"action": "unblock", "short": "an", "role": "storno"})
    assert r.status_code == 200, r.text
    row = core.rt.store.query_one("SELECT short, state, role FROM staff WHERE id=?", (a,))
    assert (row["short"], row["state"], row["role"]) == ("AN", "active", "storno")
    # Wächter: Person inzwischen anders (z.B. eben Festleitung geworden) -> nichts geändert
    p = dict(core.rt.store.query_one("SELECT * FROM staff WHERE id=?", (b,)))
    core.rt.store.execute("UPDATE staff SET role='lead' WHERE id=?", (b,))
    with pytest.raises(Exception) as e:
        staff._run_guarded(core.rt.store, [staff._guard(p, "t", "staff_pin"), staff._action_stmt(p, "reset")])
    assert getattr(e.value, "status_code", None) == 409
    assert core.rt.store.scalar("SELECT pin_hash FROM staff WHERE id=?", (b,))
    # Löschen nur ohne offenen Tisch (im Löschbefehl geprüft)
    core.rt.store.execute("INSERT INTO tabs(table_label, owner, owner_name, opened_at, open_key) VALUES "
                          "('9', ?, 'Beat', '2026-01-01T00:00:00', '0:9')", (f"staff:{b}",))
    assert on.delete(f"/api/admin/staff/{b}", auth=AUTH).status_code == 409
    assert on.delete("/api/admin/staff", auth=AUTH).status_code == 409
    assert core.rt.store.scalar("SELECT COUNT(*) FROM staff") == 2
    # Übergabe an eine Person, während die persönliche Anmeldung aus ist: abgelehnt
    assert on.put("/api/admin/settings", auth=AUTH, json={"staff_login": False}).status_code == 409   # Tisch offen
    core.rt.store.execute("UPDATE tabs SET owner='dev-1' WHERE open_key='0:9'")
    assert on.put("/api/admin/settings", auth=AUTH, json={"staff_login": False}).status_code == 200
    tid = core.rt.store.scalar("SELECT id FROM tabs WHERE open_key='0:9'")
    assert on.post(f"/api/admin/tabs/{tid}/transfer", auth=AUTH, json={"staff_id": a}).status_code == 409


def test_review3_tab_owner_in_write(on):
    """Review 3/4: Eigentümer des neuen Tisches im Schreibbefehl gewählt – Person der Bestellung, sonst die angemeldete
    Person, sonst das Gerät; gelöschte oder gesperrte Personen (auch als Ersatz) bekommen keinen Tisch. Die Bestellung
    bleibt der Person, die sie aufgenommen hat. Übergabe an ein Gerät mit persönlicher Anmeldung abgelehnt."""
    from app import core
    from app.orders import create_order
    on.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open"})
    pid = _pid(on)
    a, b, c = _add(on, "Anna", "AM"), _add(on, "Beat", "BE"), _add(on, "Cleo", "CL")

    def order(uuid, table, chain):
        res = create_order(core.rt.store, client_uuid=uuid, table_label=table, lines=[{"product_id": pid, "qty": 1}],
                           device="Anna", tab_owner="dev-1", tab_owner_name="XCover 1", staff_id=a, tab_chain=chain)
        return core.rt.store.query_one("SELECT o.staff_id, t.owner, t.owner_name FROM orders o JOIN tabs t ON "
                                       "t.id=o.tab_id WHERE o.id=?", (res.order_id,))
    chain = [(a, f"staff:{a}", "Anna"), (b, f"staff:{b}", "Beat")]
    row = order("r3-alle-da", "11", chain)
    assert row["owner"] == f"staff:{a}"
    core.rt.store.execute("DELETE FROM staff WHERE id=?", (a,))        # zwischen Prüfen und Schreiben gelöscht
    row = order("r3-erste-weg", "12", chain)
    assert row["staff_id"] == a and row["owner"] == f"staff:{b}" and row["owner_name"] == "Beat"
    core.rt.store.execute("UPDATE staff SET state='blocked' WHERE id=?", (b,))   # Ersatz inzwischen gesperrt
    row = order("r3-beide-weg", "13", chain)
    assert row["staff_id"] == a and row["owner"] == "dev-1" and row["owner_name"] == "XCover 1"
    row = order("r3-dritte", "14", [(c, f"staff:{c}", "Cleo")])
    assert row["owner"] == f"staff:{c}"
    tid = core.rt.store.scalar("SELECT id FROM tabs WHERE owner='dev-1' LIMIT 1")
    assert on.post(f"/api/admin/tabs/{tid}/transfer", auth=AUTH, json={"device_id": "dev-1"}).status_code == 409


def test_review4_switch_off_and_transfer_null_owner(on):
    """Variante 1: Persönliche Anmeldung ausschalten nur, wenn kein Tisch einer Person offen ist. Übergabe eines Tisches
    ohne Eigentümer: hat er inzwischen einen, 409, Eigentümer unverändert, kein Protokolleintrag."""
    from app import core, tabs
    core.rt.store.execute("INSERT INTO tabs(table_label, owner, owner_name, opened_at, open_key) VALUES "
                          "('21', 'staff:7', 'Anna', '2026-01-01T00:00:00', '0:21')")
    r = on.put("/api/admin/settings", auth=AUTH, json={"staff_login": False})
    assert r.status_code == 409 and "offener Tisch" in r.json()["detail"]
    assert core.rt.store.setting("staff_login") == "1"
    core.rt.store.execute("UPDATE tabs SET closed_at='2026-01-01T01:00:00', open_key=NULL WHERE open_key='0:21'")
    assert on.put("/api/admin/settings", auth=AUTH, json={"staff_login": False}).status_code == 200
    audit = [e["action"] for e in on.get("/api/admin/audit", auth=AUTH).json()["entries"]]
    assert "staff_login_off" in audit
    # Tisch ohne Eigentümer gelesen, inzwischen übergeben: die zweite Übergabe scheitert
    core.rt.store.execute("INSERT INTO tabs(table_label, owner, owner_name, opened_at, open_key) VALUES "
                          "('22', NULL, NULL, '2026-01-01T00:00:00', '0:22')")
    tid = core.rt.store.scalar("SELECT id FROM tabs WHERE open_key='0:22'")
    core.rt.store.execute("UPDATE tabs SET owner='staff:8', owner_name='Beat' WHERE id=?", (tid,))
    n_audit = core.rt.store.scalar("SELECT COUNT(*) FROM audit_log WHERE action='tab_transfer'")
    with pytest.raises(tabs.TabError) as e:
        tabs.transfer(core.rt.store, tab_id=tid, owner="staff:9", owner_name="Cleo", by="t", expect_owner="")
    assert e.value.status == 409
    assert core.rt.store.scalar("SELECT owner FROM tabs WHERE id=?", (tid,)) == "staff:8"
    assert core.rt.store.scalar("SELECT COUNT(*) FROM audit_log WHERE action='tab_transfer'") == n_audit


def test_review5_pin_length_guard_and_transfer(on):
    """Review 5: PIN-Länge pro Person (Einstellung ändern sperrt niemanden aus), Wächter schreibt nie still
    ungeschützt, Übergabe an eine Person prüft beim Schreiben, ob die Anmeldung noch an ist."""
    from app import core, staff, tabs
    from app.store import StoreError
    a = _add(on, "Anna", "AM", pin="2580")
    assert on.put("/api/admin/settings", auth=AUTH, json={"staff_pin_len": 6}).status_code == 200
    people = on.get("/api/bootstrap").json()["staff"]["people"]
    assert next(p for p in people if p["id"] == a)["pin_len"] == 4                 # alte PIN bleibt 4-stellig
    assert _login(on, a, "2580")["staff"]["short"] == "AM"
    assert on.post("/api/admin/staff", auth=AUTH, json={"name": "B", "short": "BB", "pin": "2580"}).status_code == 422
    b = _add(on, "Beat", "BE", pin="258036")
    assert next(p for p in on.get("/api/bootstrap").json()["staff"]["people"] if p["id"] == b)["pin_len"] == 6
    # Wächter fürs Ausschalten: mit offenem Tisch einer Person scheitert der ganze Batch, die Einstellung bleibt
    core.rt.store.execute("INSERT INTO tabs(table_label, owner, owner_name, opened_at, open_key) VALUES "
                          "('31', ?, 'Anna', '2026-01-01T00:00:00', '0:31')", (f"staff:{a}",))
    with pytest.raises(StoreError) as e:
        core.rt.store.batch([staff.off_guard_stmt("t"), ("UPDATE settings SET value='0' WHERE key='staff_login'", ())])
    assert staff.CHANGED in str(e.value) and core.rt.store.setting("staff_login") == "1"
    with pytest.raises(RuntimeError):
        staff._as_guard("INSERT INTO x(a) VALUES (?)", "SELECT ?")
    # Übergabe an eine Person, während die Anmeldung beim Schreiben schon aus ist: 409, nichts geändert
    tid = core.rt.store.scalar("SELECT id FROM tabs WHERE open_key='0:31'")
    core.rt.store.execute("UPDATE settings SET value='0' WHERE key='staff_login'")
    with pytest.raises(tabs.TabError) as te:
        tabs.transfer(core.rt.store, tab_id=tid, owner=f"staff:{b}", owner_name="Beat", by="t", staff_id=b)
    assert te.value.status == 409 and core.rt.store.scalar("SELECT owner FROM tabs WHERE id=?", (tid,)) == f"staff:{a}"


def test_review6_device_tab_and_phone_transfer_race(on, monkeypatch):
    """Möglichkeit 2: Ein Tisch, der dem Gerät gehört, darf abrechnen und übergeben, wer an genau diesem Gerät angemeldet
    ist (auch bei «Besitzer + Festleitung»). Übergabe über /api/phone/staff/transfer: Tisch ohne Eigentümer gelesen,
    inzwischen übergeben -> 409, Eigentümer unverändert, kein Protokolleintrag. PIN-Länge wird nachgetragen."""
    from app import core, devices, tabs
    on.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "own_lead"})
    cert = {"serial": "abc", "name": "XCover 9", "days_left": 999}
    monkeypatch.setattr(devices, "client_cert", lambda request: cert)
    a, b = _add(on, "Anna", "AM"), _add(on, "Beat", "BE")
    ta = _login(on, a)["token"]
    dev = "name:XCover 9"                                                  # Zertifikat ist dem System unbekannt
    core.rt.store.execute("INSERT INTO tabs(table_label, owner, owner_name, opened_at, open_key) VALUES "
                          "('41', ?, 'XCover 9', '2026-01-01T00:00:00', '0:41')", (dev,))
    tid = core.rt.store.scalar("SELECT id FROM tabs WHERE open_key='0:41'")
    assert on.get(f"/api/tabs/{tid}", headers={H: ta}).json()["can_pay"] is True
    # an einem anderen Gerät: nein
    monkeypatch.setattr(devices, "client_cert", lambda request: {**cert, "serial": "def", "name": "XCover 8"})
    tb = _login(on, b)["token"]
    assert on.get(f"/api/tabs/{tid}", headers={H: tb}).json()["can_pay"] is False
    monkeypatch.setattr(devices, "client_cert", lambda request: cert)
    # Übergabe vom Gerät aus geht (Tisch dieses Geräts)
    r = on.post("/api/phone/staff/transfer", headers={H: ta}, json={"tabs": [tid], "to": a})
    assert r.status_code == 200 and core.rt.store.scalar("SELECT owner FROM tabs WHERE id=?", (tid,)) == f"staff:{a}"
    # Wettlauf: Tisch ohne Eigentümer gelesen, zwischen Lesen und Schreiben anderswo übergeben
    core.rt.store.execute("INSERT INTO tabs(table_label, owner, owner_name, opened_at, open_key) VALUES "
                          "('42', NULL, NULL, '2026-01-01T00:00:00', '0:42')")
    t2 = core.rt.store.scalar("SELECT id FROM tabs WHERE open_key='0:42'")
    lead = _add(on, "Lea", "LE", role="lead", pin="9752")
    tl = _login(on, lead, "9752")["token"]
    real = tabs.transfer

    def racing(store, **kw):
        store.execute("UPDATE tabs SET owner=?, owner_name='Beat' WHERE id=?", (f"staff:{b}", kw["tab_id"]))
        return real(store, **kw)
    monkeypatch.setattr(tabs, "transfer", racing)
    n_audit = core.rt.store.scalar("SELECT COUNT(*) FROM audit_log WHERE action='tab_transfer'")
    r = on.post("/api/phone/staff/transfer", headers={H: tl}, json={"tabs": [t2], "to": a})
    assert r.status_code == 409
    assert core.rt.store.scalar("SELECT owner FROM tabs WHERE id=?", (t2,)) == f"staff:{b}"
    assert core.rt.store.scalar("SELECT COUNT(*) FROM audit_log WHERE action='tab_transfer'") == n_audit
    # PIN-Länge fehlt (früherer Stand): wird bei der nächsten Anmeldung nachgetragen
    core.rt.store.execute("UPDATE staff SET pin_len=NULL WHERE id=?", (a,))
    _login(on, a)
    assert core.rt.store.scalar("SELECT pin_len FROM staff WHERE id=?", (a,)) == 4


def test_review7_order_api_people_blocked_meanwhile(on, monkeypatch):
    """Ende zu Ende über /api/orders: Anna (bestellt) und Beat (am Gerät angemeldet) werden zwischen staff_gate und dem
    Schreiben gesperrt. Die Bestellung bleibt bei Anna, der neue Tisch gehört dem Gerät, und Cleo, die sich danach an
    demselben Gerät anmeldet, rechnet ihn ab – auch bei «Besitzer + Festleitung»."""
    from app import core, devices, main
    on.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "own_lead"})
    pid = _pid(on)
    cert = {"serial": "abc", "name": "XCover 9", "days_left": 999}
    monkeypatch.setattr(devices, "client_cert", lambda request: cert)
    a, b, c = _add(on, "Anna", "AM"), _add(on, "Beat", "BE"), _add(on, "Cleo", "CL")
    ta, tb = _login(on, a)["token"], _login(on, b)["token"]
    real = main.create_order

    def blocked_meanwhile(store, **kw):                  # nach staff_gate, vor dem Schreibbefehl
        store.execute("UPDATE staff SET state='blocked' WHERE id IN (?, ?)", (a, b))
        return real(store, **kw)
    monkeypatch.setattr(main, "create_order", blocked_meanwhile)
    r = on.post("/api/orders", headers={H: tb}, json={
        "client_uuid": "r7-gesperrt", "table": "15", "device": "egal", "staff": ta,
        "lines": [{"product_id": pid, "qty": 2}]})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(main, "create_order", real)
    row = core.rt.store.query_one("SELECT o.staff_id, o.device, o.tab_id, t.owner FROM orders o JOIN tabs t "
                                  "ON t.id=o.tab_id WHERE o.client_uuid='r7-gesperrt'")
    assert row["staff_id"] == a and row["device"] == "Anna"           # Bestellung bleibt bei Anna
    assert row["owner"] == "name:XCover 9"                            # Tisch gehört dem Gerät (Ersatz)
    tc = _login(on, c)["token"]                                       # Cleo, Bedienung, am selben Gerät
    tab = on.get(f"/api/tabs/{row['tab_id']}", headers={H: tc}).json()
    assert tab["can_pay"] is True
    r = on.post(f"/api/tabs/{row['tab_id']}/pay", headers={H: tc},
                json={"key": "r7-zahlung-1", "amount_cents": tab["open"], "payment": "cash"})
    assert r.status_code == 200, r.text
    assert on.post(f"/api/tabs/{row['tab_id']}/close", headers={H: tc}).status_code == 200
    assert core.rt.store.scalar("SELECT closed_at FROM tabs WHERE id=?", (row["tab_id"],))
    assert core.rt.store.scalar("SELECT staff_id FROM tab_payments WHERE key='r7-zahlung-1'") == c   # kassiert: Cleo
