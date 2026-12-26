"""T88 Freibillette: ausgeben (ohne / mit Namen), fortlaufende Nummer, sperren, Prüfen am Eingang (ein Scan für alle
Eintritte, Kopie erkannt), Gestaltung wie der Bon-Baukasten, PDF in drei Formaten, Zähler am Einlass, Rolle «Einlass»
(darf nur prüfen) und Saisonabschluss."""
from __future__ import annotations

from datetime import date, timedelta

import pytest

from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture
from tests.test_tickets import DAY, _sell, _setup, festtag

FREE = "/api/admin/tickets/free"


def _create(client, **kw):
    r = client.post(FREE, auth=AUTH, json={"count": 1, "entries": 2, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def _code(nr: int) -> str:
    from app import main
    return "festpos-free:" + main.store.scalar("SELECT code FROM ticket_free WHERE nr=?", (nr,))


def _check(client, code, **kw):
    r = client.post("/api/tickets/check", json={"code": code}, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def test_create_numbering_names_block(client, shop):  # noqa: F811
    show = _setup(client)
    data = _create(client, count=3, entries=2)
    assert [p["nr"] for p in data["passes"]] == [1, 2, 3]
    assert all(p["state"] == "open" and p["name"] is None and p["show"] is None for p in data["passes"])
    assert data["sum"] == {"passes": 3, "entries": 6, "used": 0, "blocked": 0}
    assert [s["id"] for s in data["shows"]] == [show["id"]]
    data = _create(client, count=2, entries=1, show_id=show["id"], names=["Muster <b>", "Beispiel"])
    assert [(p["nr"], p["name"]) for p in data["passes"][3:]] == [(4, "Muster b"), (5, "Beispiel")]
    assert data["passes"][3]["show"]
    assert client.post(FREE, auth=AUTH, json={"count": 2, "entries": 1, "names": ["x"]}).status_code == 422
    assert client.post(FREE, auth=AUTH, json={"count": 1, "entries": 21}).status_code == 422
    assert client.post(FREE, auth=AUTH, json={"count": 1, "entries": 1, "show_id": "nix"}).status_code == 422
    fid = data["passes"][0]["id"]
    data = client.post(f"{FREE}/{fid}/block", auth=AUTH, json={"blocked": True}).json()
    assert data["passes"][0]["state"] == "blocked" and data["sum"]["blocked"] == 1
    assert client.post(f"{FREE}/nix/block", auth=AUTH, json={"blocked": True}).status_code == 404
    from app import main
    codes = [r["code"] for r in main.store.query("SELECT code FROM ticket_free")]
    assert len(set(codes)) == 5 and all(len(c) == 16 for c in codes)          # 96 Bit, zufällig
    assert main.store.scalar("SELECT COUNT(*) FROM audit_log WHERE action='free_create'") == 2
    x = client.get(f"{FREE}/list.xlsx", auth=AUTH)
    assert x.status_code == 200 and x.content[:2] == b"PK"


def test_check_once_for_all_entries(client, shop, monkeypatch):  # noqa: F811
    from app import tickets
    show = _setup(client)
    _create(client, count=2, entries=3)
    _create(client, count=1, entries=1, show_id=show["id"])                 # gilt nur für die Vorstellung in 3 Tagen
    nothing = _check(client, _code(1))                                       # heute keine Vorstellung: nicht entwerten
    assert nothing["state"] == "no_show" and nothing["entries"] == 3
    other = client.post("/api/admin/tickets/shows", auth=AUTH, json={"day": festtag(), "time": "23:59"})
    assert other.status_code == 200, other.text
    first = _check(client, _code(1))
    assert first["state"] == "valid" and first["kind"] == "free" and first["entries"] == 3
    again = _check(client, _code(1))                                         # Kopie: schon eingelöst
    assert again["state"] == "used" and again["used_at"]
    assert _check(client, _code(3))["state"] == "wrong_show"                 # heute nicht
    assert _check(client, "festpos-free:gibtesnicht")["state"] == "unknown"
    fid = client.get(FREE, auth=AUTH).json()["passes"][1]["id"]
    client.post(f"{FREE}/{fid}/block", auth=AUTH, json={"blocked": True})
    assert _check(client, _code(2))["state"] == "blocked"
    listed = client.get(FREE, auth=AUTH).json()
    assert [p["state"] for p in listed["passes"]] == ["used", "blocked", "open"]
    monkeypatch.setattr(tickets, "festtag", lambda: DAY)                     # am Tag der Vorstellung: gültig
    assert _check(client, _code(3))["state"] == "valid"


def test_concurrent_scans_redeem_once(client, shop):  # noqa: F811
    """Zwei Handhelds scannen dasselbe Freibillett gleichzeitig: einmal gültig, einmal «bereits eingelöst»."""
    import threading

    from app import freibillette, main
    show = _setup(client)
    main.store.execute("UPDATE ticket_shows SET day=?, time='23:59' WHERE id=?", (festtag(), show["id"]))
    _create(client, count=1, entries=3)
    code = _code(1).removeprefix("festpos-free:")
    real, start = main.store.query_one, threading.Barrier(2)

    def query_one(sql, params=()):                    # beide lesen «offen», bevor einer entwertet
        row = real(sql, params)
        if sql.startswith("SELECT * FROM ticket_free WHERE code="):
            start.wait(timeout=5)
        return row

    main.store.query_one = query_one
    out: list = []
    try:
        ts = [threading.Thread(target=lambda n=n: out.append(freibillette.check(main.store, code, f"device:h{n}")))
              for n in range(2)]
        for x in ts:
            x.start()
        for x in ts:
            x.join(10)
    finally:
        del main.store.query_one
    assert sorted(x["state"] for x in out) == ["used", "valid"]
    assert client.get("/api/tickets/gate").json()["free"] == 3                # nur einmal gezählt


def test_deleted_show_drops_its_passes(client, shop):  # noqa: F811
    from app import main, tickets
    show = _setup(client)
    _create(client, count=2, entries=1, show_id=show["id"])
    _create(client, count=1, entries=2)
    r = client.post("/api/admin/tickets/shows", auth=AUTH, json={"day": DAY, "time": "20:00"})   # kommt noch
    assert r.status_code == 200, r.text
    code = _code(1)
    main.store.execute("DELETE FROM ticket_free WHERE nr=2")
    main.store.execute("INSERT INTO ticket_free (id, nr, code, entries, show_id, created_at, updated_at) "
                       "VALUES ('x', 9, 'weg', 1, 'gibtesnicht', '2026-01-01', '2026-01-01')")
    assert _check(client, "festpos-free:weg")["state"] == "unknown"         # Vorstellung weg: gilt nicht für alle
    assert client.delete(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH).status_code == 200
    assert _check(client, code)["state"] == "unknown"
    left = [r["nr"] for r in main.store.query("SELECT nr FROM ticket_free ORDER BY nr")]
    assert left == [3, 9]                                                     # die der gelöschten Vorstellung sind weg
    main.store.batch(tickets.season_stmts(DAY), transaction=True)            # Saisonabschluss räumt verwaiste auf
    assert [r["nr"] for r in main.store.query("SELECT nr FROM ticket_free")] == [3]



def test_gate_stats_counts_free_entries(client, shop):  # noqa: F811
    from app import main
    assert client.get("/api/tickets/gate").status_code == 403              # Ticketing aus
    show = _setup(client)
    assert client.get("/api/tickets/gate").json() == {"show": None}         # heute keine Vorstellung
    today = festtag()
    main.store.execute("UPDATE ticket_shows SET day=?, time='23:59' WHERE id=?", (today, show["id"]))
    assert _sell(client, show, ["1", "2"]).status_code == 200
    _create(client, count=1, entries=4)
    assert _check(client, _code(1))["state"] == "valid"
    g = client.get("/api/tickets/gate").json()
    assert g["show"]["id"] == show["id"] and g["sold"] == 2 and g["admitted"] == 0 and g["free"] == 4


def test_design_layout_and_pdf(client, shop):  # noqa: F811
    v = client.get(FREE, auth=AUTH).json()
    d = v["design"]
    assert d["format"] == "a6q" and [b["type"] for b in d["blocks"]][0] == "qr"
    assert set(v["sheets"]["a6q"]) == {"single", "a4x4"} and "labels" in v["sheets"]["label"]
    bad = {**d, "blocks": [b for b in d["blocks"] if b["type"] != "entries"]}
    r = client.put(f"{FREE}/design", auth=AUTH, json={"design": bad})
    assert r.status_code == 200                                              # Pflichtbaustein kommt zurück
    assert "entries" in [b["type"] for b in r.json()["design"]["blocks"]]
    assert client.put(f"{FREE}/design", auth=AUTH, json={"design": {**d, "format": "a3"}}).status_code == 422
    lay = client.post(f"{FREE}/layout", auth=AUTH, json={"design": d}).json()
    assert not lay["overflow"] and any(o["t"] == "qr" for o in lay["ops"])
    label = client.post(f"{FREE}/layout", auth=AUTH, json={"design": {**d, "format": "label"}}).json()
    assert not label["overflow"] and label["scale"] < 1                     # auf der Etikette verkleinert
    _create(client, count=5, entries=2)
    ids = [p["id"] for p in client.get(FREE, auth=AUTH).json()["passes"]]
    for fmt, sheet in [("a6q", "single"), ("a6q", "a4x4"), ("a6h", "a4x4"), ("label", "labels")]:
        body = {"ids": ids, "sheet": sheet, "design": {**d, "format": fmt}, "dx": 1.5, "dy": -2}
        r = client.post(f"{FREE}/pdf", auth=AUTH, json=body)
        assert r.status_code == 200 and r.content.startswith(b"%PDF"), (fmt, sheet, r.text[:200])
    assert client.post(f"{FREE}/pdf", auth=AUTH, json={"sheet": "labels"}).status_code == 422   # A6: keine Etiketten
    t = client.post(f"{FREE}/pdf", auth=AUTH, json={"sheet": "labels", "test": True,
                                                    "design": {**d, "format": "label"}})
    assert t.status_code == 200 and t.content.startswith(b"%PDF")
    assert client.post(f"{FREE}/pdf", auth=AUTH, json={"ids": ["nix"]}).status_code == 404


def test_layout_shrinks_long_words():
    from app import freibillette as fb
    d = fb.template(None, "standard")
    card = {**fb.sample(), "name": "Ausserordentlich-langer-Gönnername-ohne-Leerschlag"}
    blocks = [{**b, "on": True} if b["type"] == "name" else b for b in d["blocks"]]
    d = fb.clean({**d, "format": "label", "blocks": blocks})
    lay = fb.layout(d, card)
    assert not lay["overflow"]
    for op in lay["ops"]:
        if op["t"] == "text":
            assert op["x"] >= -0.01 and op["x"] + fb._width(op["v"], op["s"], op.get("b", False)) <= lay["w"] + 0.5


@pytest.fixture()
def gate(client):
    from tests.test_staff import _add, _login
    r = client.put("/api/admin/settings", auth=AUTH, json={"staff_login": True, "staff_hours": 12, "staff_pin_len": 4})
    assert r.status_code == 200, r.text
    sid = _add(client, "Eva", "ev", role="gate")
    return {"X-Festpos-Staff": _login(client, sid)["token"]}


def test_gate_role_only_checks(client, shop, gate):  # noqa: F811
    from tests.test_staff import _order
    from app import main
    show = _setup(client)
    main.store.execute("UPDATE ticket_shows SET day=?, time='23:59' WHERE id=?", (festtag(), show["id"]))
    _create(client, count=1, entries=2)
    boot = client.get("/api/bootstrap", headers=gate).json()
    assert boot["tickets"]["mode"] == "check" and boot["tickets"]["check"]
    assert _check(client, _code(1), headers=gate)["state"] == "valid"
    assert client.get("/api/tickets/gate", headers=gate).status_code == 200
    assert _order(client, header=gate["X-Festpos-Staff"]).status_code == 422     # R3: abgelehnt, nicht festgehalten
    assert _order(client, token=gate["X-Festpos-Staff"]).status_code == 422    # Token nur in der Bestellung
    # R3: wartende Bestellung aus dem Ausgang, aufgenommen von einer anderen Person, gesendet, während «Einlass»
    # angemeldet ist: zählt die Person der Bestellung (vorher 403 → der Ausgang hing)
    from tests.test_staff import _add, _login
    other = _login(client, _add(client, "Udo", "ud"))["token"]
    r = _order(client, token=other, header=gate["X-Festpos-Staff"])
    assert r.status_code == 200, r.text
    assert client.get("/api/admin/audit?q=order_rejected", auth=AUTH).json()["entries"]   # abgelehnte im Protokoll
    # schon angenommen, Antwort verloren: nochmals gesendet unter «Einlass» (ohne Ausweis) meldet dieselbe Bestellung
    first = _order(client, uuid="u-replay")
    assert first.status_code == 200, first.text
    r = _order(client, uuid="u-replay", header=gate["X-Festpos-Staff"])
    assert r.status_code == 200 and r.json()["duplicate"] is True, r.text
    # unbrauchbarer Ausweis in der Bestellung: gebucht würde unter «Einlass» → abgelehnt
    assert _order(client, token="kaputt", header=gate["X-Festpos-Staff"]).status_code == 422
    assert client.get("/api/stock", headers=gate).status_code == 403
    assert client.get("/api/tickets/shows", headers=gate).status_code == 403
    r = client.post("/api/tickets/sell", headers=gate, json={"client_uuid": "u-gate", "show_id": show["id"],
                                                               "seats": ["5"], "counts": {}})
    assert r.status_code == 403
    r = client.post("/api/tickets/sell", json={"client_uuid": "u-gate-two", "show_id": show["id"], "seats": ["5"],
                                               "counts": {}, "staff": gate["X-Festpos-Staff"]})
    assert r.status_code == 401                          # R7: ohne Ausweis in der Kopfzeile keine Ticketkasse
    assert client.get("/api/tickets/shows").status_code == 200              # ohne Anmeldung: Gerät darf verkaufen


def test_lead_grants_gate(client):
    from app import staff
    assert "gate" in staff.ROLES and "gate" in staff.LEAD_GRANTS
    assert staff.gate_forbidden("/api/orders/payment") and staff.gate_forbidden("/api/tickets/sell")
    assert not staff.gate_forbidden("/api/tickets/check") and not staff.gate_forbidden("/api/phone/staff/logout")


def test_season_drops_free_passes(client, shop):  # noqa: F811
    from app import main, tickets
    show = _setup(client)
    _create(client, count=2, entries=1, show_id=show["id"], names=["A", "B"])
    _create(client, count=1, entries=2)
    st = main.store
    st.batch(tickets.season_stmts(DAY), transaction=True)                   # Vorstellung kommt noch: alles bleibt
    assert st.scalar("SELECT COUNT(*) FROM ticket_free") == 3
    later = (date.fromisoformat(DAY) + timedelta(days=1)).isoformat()
    st.batch(tickets.season_stmts(later), transaction=True)
    assert st.scalar("SELECT COUNT(*) FROM ticket_free") == 0
