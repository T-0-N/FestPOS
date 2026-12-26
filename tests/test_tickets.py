"""T69 Ticketing: Einstellungen pro Gerät, Vorstellungen und Ticketarten, Import (CSV und Excel), Reservationen,
Verkauf mit Anzahl pro ermässigter Art, Ticket-Bon mit QR, Einlass, Storno, eigene Pläne, Saisonabschluss."""
from __future__ import annotations

import io
import uuid
import zipfile
from datetime import date, timedelta

from tests.test_api import AUTH
from tests.test_ledger import _storno, shop  # noqa: F401 – Fixture

DAY = (date.today() + timedelta(days=3)).isoformat()


def festtag() -> str:
    """Heutiger Festtag wie im Server (beginnt um 06:00): «heute» für Vorstellungen in den Tests."""
    from app.tickets import festtag as f
    return f()


def _setup(client, **settings):
    s = {"enabled": True, "scope": "all", "devices": {}, "release_min": 15, "qr": True, "vat_code": "",
         "printer_id": 0, **settings}
    assert client.put("/api/admin/tickets/settings", auth=AUTH, json=s).status_code == 200
    st = client.post("/api/admin/tickets/shows", auth=AUTH, json={"day": DAY, "time": "14:00", "title": "Premiere"}).json()
    show = st["shows"][-1]
    types = [{"name": "Erwachsene", "price_cents": 2000}, {"name": "Kinder", "price_cents": 1000},
             {"name": "AHV/IV", "price_cents": 1000}, {"name": "Freikarte", "price_cents": 0}]
    r = client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"types": types})
    assert r.status_code == 200, r.text
    show = next(x for x in r.json()["shows"] if x["id"] == show["id"])
    return show


def _sell(client, show, seats, counts=None, **kw):
    body = {"client_uuid": kw.pop("client_uuid", str(uuid.uuid4())), "show_id": show["id"], "seats": seats,
            "counts": counts or {}, **kw}
    return client.post("/api/tickets/sell", json=body)


def test_device_modes(client, shop, monkeypatch):  # noqa: F811
    from app import device_ids, main, tickets
    st = main.store
    assert client.get("/api/bootstrap").json()["tickets"] is None                  # Standard: aus
    _setup(client)
    assert client.get("/api/bootstrap").json()["tickets"] == {"mode": "both", "check": True, "qr": True, "lock": "free", "pin": None}
    monkeypatch.setattr(device_ids, "device_id_of", lambda store, serial: {"s1": "dev-a", "s2": "dev-b"}.get(serial))
    base = {"enabled": True, "scope": "devices", "release_min": 15, "qr": False, "vat_code": "", "printer_id": 0}
    assert client.put("/api/admin/tickets/settings", auth=AUTH, json={**base, "devices": {"dev-a": "only"}}).status_code == 200
    assert tickets.device_mode(st, {"serial": "s1"}) == "only"
    assert tickets.device_mode(st, {"serial": "s2"}) == "off"                    # einzeln: alle anderen aus
    assert tickets.device_mode(st, None) == "off"
    client.put("/api/admin/tickets/settings", auth=AUTH, json={**base, "devices": {"dev-b": "both"}})
    assert tickets.device_mode(st, {"serial": "s1"}) == "only" and tickets.device_mode(st, {"serial": "s2"}) == "both"
    client.put("/api/admin/tickets/settings", auth=AUTH, json={**base, "devices": {"dev-a": "off"}})
    assert tickets.device_mode(st, {"serial": "s1"}) == "off"
    assert client.get("/api/tickets/shows").status_code == 403                    # dieses Gerät: aus
    assert client.put("/api/admin/tickets/settings", auth=AUTH,
                      json={**base, "devices": {"dev-a": "normal"}}).status_code == 422


def test_check_only_and_check_list(client, shop, monkeypatch):  # noqa: F811
    """T80: Ticketkontrolle getrennt von der Ticketkasse. Ohne Liste (vor T80) kontrolliert, wer Ticketing hat; mit
    Liste nur, wer drinsteht. «check»: nur Einlass – kein Verkauf, keine Vorstellungen."""
    from app import device_ids, main, tickets
    st = main.store
    _setup(client)
    monkeypatch.setattr(device_ids, "device_id_of", lambda store, serial: {"s1": "dev-a", "s2": "dev-b"}.get(serial))
    base = {"enabled": True, "scope": "devices", "release_min": 15, "qr": True, "vat_code": "", "printer_id": 0}
    client.put("/api/admin/tickets/settings", auth=AUTH, json={**base, "devices": {"dev-a": "both", "dev-b": "check"}})
    assert tickets.may_check(st, {"serial": "s1"}) and tickets.may_check(st, {"serial": "s2"})
    assert tickets.for_phone(st, {"serial": "s2"}) == {"mode": "check", "check": True, "qr": True, "lock": "free", "pin": None}
    st.execute("INSERT INTO settings(key, value) VALUES ('ticket_check_devices', '[\"dev-b\"]')")
    assert not tickets.may_check(st, {"serial": "s1"}) and tickets.may_check(st, {"serial": "s2"})
    assert tickets.for_phone(st, {"serial": "s1"}) == {"mode": "both", "check": False, "qr": True, "lock": "free", "pin": None}
    st.execute("UPDATE settings SET value='[]' WHERE key='ticket_check_devices'")
    assert tickets.for_phone(st, {"serial": "s2"}) is None                   # nur Einlass, aber keine Kontrolle: nichts
    st.execute("UPDATE settings SET value='[\"dev-b\"]' WHERE key='ticket_check_devices'")
    client.put("/api/admin/tickets/settings", auth=AUTH, json={**base, "devices": {"dev-b": "off"}})
    assert tickets.for_phone(st, {"serial": "s2"}) == {"mode": "order", "check": True, "qr": True, "lock": "free", "pin": None}   # bestellt, kontrolliert


def test_show_types_and_template(client, shop):  # noqa: F811
    show = _setup(client)
    assert [t["name"] for t in show["types"]] == ["Erwachsene", "Kinder", "AHV/IV", "Freikarte"]
    assert show["seats"] == 20 and show["free"] == 20                               # ohne Plan: alle Tische/Plätze
    r = client.post("/api/admin/tickets/shows", auth=AUTH, json={"day": DAY, "time": "20:00"}).json()
    second = r["shows"][-1]
    assert [t["name"] for t in second["types"]] == ["Erwachsene", "Kinder", "AHV/IV", "Freikarte"]   # Vorlage
    assert client.post("/api/admin/tickets/shows", auth=AUTH, json={"day": DAY, "time": "25:00"}).status_code == 422
    assert client.post("/api/admin/tickets/shows", auth=AUTH, json={"time": "20:00"}).status_code == 422   # Datum Pflicht
    dup = [{"name": "A", "price_cents": 1}, {"name": "a", "price_cents": 2}]
    assert client.put(f"/api/admin/tickets/shows/{second['id']}", auth=AUTH, json={"types": dup}).status_code == 422
    shows = client.get("/api/tickets/shows").json()
    assert [s["label"] for s in shows["shows"]][0].endswith("14:00") and shows["shows"][0]["types"] == ["Kinder", "AHV/IV", "Freikarte"]
    client.put(f"/api/admin/tickets/shows/{second['id']}", auth=AUTH, json={"closed": True})
    shows = client.get("/api/tickets/shows").json()
    assert len(shows["shows"]) == 1 and shows["hidden"] == 1
    assert client.delete(f"/api/admin/tickets/shows/{second['id']}", auth=AUTH).status_code == 200


def test_import_csv_and_xlsx(client, shop):  # noqa: F811
    show = _setup(client)
    csv = ("Reservationen;;;\n\nVorst. Datum;Nachname;Vorname;Adresse;Plz;Ort;E-Mail;Telefon;Bemerkung;Plätze\n"
           f"{date.fromisoformat(DAY):%d.%m.%Y} 14:00;Muster;Hans;Weg 1;9000;St. Gallen;h@x.ch;079 000 00 00;Rand;1, 2\n"
           f"{date.fromisoformat(DAY):%d.%m.%Y};Beispiel;Eva;;;;;;;3-5 / 99\n"
           "01.01.2020;Andere;Vorstellung;;;;;;;6\n").encode("utf-8")
    url = f"/api/admin/tickets/shows/{show['id']}/import"
    r = client.post(url, auth=AUTH, files={"file": ("r.csv", csv)}, data={"mode": "replace"}).json()
    assert r["reservations"] == 2 and r["seats"] == 5 and r["unknown"] == ["99"] and r["other_days"] == 1
    assert "done" not in r                                                            # nur Vorschau
    assert client.get("/api/tickets/show/" + show["id"]).json()["reservations"] == []
    r = client.post(url, auth=AUTH, files={"file": ("r.csv", csv)}, data={"mode": "replace", "commit": "true"}).json()
    assert r["done"]
    d = client.get("/api/tickets/show/" + show["id"]).json()
    hans = next(x for x in d["reservations"] if x["name"] == "Muster")
    assert hans["seats"] == ["1", "2"] and hans["email"] == "h@x.ch" and hans["address"] == "Weg 1, 9000 St. Gallen"
    assert hans["phone"] == "079 000 00 00" and hans["note"] == "Rand" and d["taken"]["1"]["s"] == "res"
    # Ergänzen: belegte Plätze werden gemeldet und nicht übernommen
    r = client.post(url, auth=AUTH, files={"file": ("r.csv", csv)}, data={"mode": "add", "commit": "true"}).json()
    assert sorted(r["conflicts"]) == ["1", "2", "3", "4", "5"]
    # Excel: Kopfzeile in Zeile 3, Texte als sharedStrings
    xlsx = _xlsx([["Adressdaten"], [], ["Nachname", "Vorname", "Plätze"], ["Neu", "Nina", "7, 8"]])
    r = client.post(url, auth=AUTH, files={"file": ("r.xlsx", xlsx)}, data={"mode": "replace", "commit": "true"}).json()
    assert r["reservations"] == 1 and r["seats"] == 2
    d = client.get("/api/tickets/show/" + show["id"]).json()
    assert [x["name"] for x in d["reservations"]] == ["Neu"] and set(d["taken"]) == {"7", "8"}   # überschrieben
    bad = client.post(url, auth=AUTH, files={"file": ("r.csv", b"a;b\n1;2\n")}, data={"mode": "replace"})
    assert bad.status_code == 422


def _xlsx(rows: list[list[str]]) -> bytes:
    strings: list[str] = []
    xml_rows = []
    for n, row in enumerate(rows, start=1):
        cells = []
        for i, v in enumerate(row):
            strings.append(v)
            cells.append(f'<c r="{chr(65 + i)}{n}" t="s"><v>{len(strings) - 1}</v></c>')
        xml_rows.append(f'<row r="{n}">{"".join(cells)}</row>')
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><t>{s}</t></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{''.join(xml_rows)}</sheetData></worksheet>")
    return buf.getvalue()


def test_reservation_edit_and_release(client, shop):  # noqa: F811
    show = _setup(client)
    r = client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "Muster", "phone": "079",
                                                       "seats": ["3", "4"]})
    assert r.status_code == 200
    rid = r.json()["id"]
    assert client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "X", "seats": ["4"]}).status_code == 409
    assert client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "X", "seats": ["77"]}).status_code == 422
    d = client.put(f"/api/tickets/reservations/{rid}", json={"seats": ["3", "5"], "email": "m@x.ch"}).json()
    res = d["reservations"][0]
    assert res["seats"] == ["3", "5"] and res["email"] == "m@x.ch" and res["phone"] == "079"
    assert d["show"]["release_at"].endswith("13:45")                                    # 15 Minuten vor Beginn
    d = client.delete(f"/api/tickets/reservations/{rid}?release=true").json()
    assert d["reservations"] == [] and d["taken"] == {}


def test_sell_counts_bon_check_storno(client, shop):  # noqa: F811
    from app import main, print_service as ps
    st = main.store
    show = _setup(client)
    types = {t["name"]: t["id"] for t in show["types"]}
    rid = client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "Muster",
                                                         "seats": ["3", "4", "5"]}).json()["id"]
    assert _sell(client, show, ["3", "4"], {types["Kinder"]: 3}).status_code == 422     # mehr ermässigt als Plätze
    cu = str(uuid.uuid4())
    r = _sell(client, show, ["3", "4", "5"], {types["Kinder"]: 1, types["Freikarte"]: 1}, client_uuid=cu, payment="cash")
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["total_cents"] == 3000 and j["table"] == "TK 3"
    assert [x["name"] for x in j["lines"]] == ["Erwachsene", "Kinder", "Freikarte"]
    assert "Platz 3" in j["lines"][0]["options"] and "Premiere" in j["lines"][0]["options"]
    again = _sell(client, show, ["3", "4", "5"], {types["Kinder"]: 1, types["Freikarte"]: 1}, client_uuid=cu)
    assert again.status_code == 200 and again.json()["duplicate"]                     # nochmals gesendet
    assert _sell(client, show, ["4"]).status_code == 409                               # schon verkauft
    d = client.get("/api/tickets/show/" + show["id"]).json()
    assert d["taken"]["3"]["s"] == "sold" and d["reservations"][0]["sold"] == ["3", "4", "5"]
    # Ticket-Bon mit QR-Code
    jobs = st.query("SELECT * FROM print_jobs WHERE order_id=? AND kind='ticket' ORDER BY id", (j["order_id"],))
    assert len(jobs) == 3
    bon = ps.render_job(st, jobs[1], ps.load_printers(st))
    text = bon.decode("cp858", "replace")
    assert "TICKET" in text and "Kinder" in text and "10.00" in text and b"festpos-ticket:" in bon
    assert not st.query("SELECT 1 FROM print_jobs WHERE order_id=? AND kind IN ('table','single')", (j["order_id"],))
    assert ps.job_label({**jobs[0], "item_name": "Erwachsene"}).startswith("Ticket Erwachsene")
    # Einlass: einmal gültig, dann schon benutzt
    code = st.scalar("SELECT code FROM ticket_seats WHERE show_id=? AND seat='4'", (show["id"],))
    # R10: Vorstellung in drei Tagen – nicht entwertet, bis die Kontrolle «Trotzdem einlassen» wählt
    first = client.post("/api/tickets/check", json={"code": f"festpos-ticket:{code}"}).json()
    assert first["state"] == "other_day" and first["today"] is False and first["day"] == DAY
    assert client.post("/api/tickets/check", json={"code": code}).json()["state"] == "other_day"   # noch offen
    assert client.post("/api/tickets/check", json={"code": f"festpos-ticket:{code}", "other_day": True}).json()["state"] == "valid"
    assert any(e["action"] == "ticket_check" and e["details"].get("other_day")
               for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"])
    used = client.post("/api/tickets/check", json={"code": code}).json()
    assert used["state"] == "used" and used["seat"] == "4" and used["used_at"]
    assert client.post("/api/tickets/check", json={"code": "nix"}).json()["state"] == "unknown"
    # Storno einer Position: Platz wieder reserviert (gehörte zur Reservation), Code ungültig
    assert _storno(client, j["order_id"], {2: 1}).status_code == 200
    assert client.post("/api/tickets/check", json={"code": code}).json()["state"] == "cancelled"   # bleibt erkennbar
    d = client.get("/api/tickets/show/" + show["id"]).json()
    assert d["taken"]["4"]["s"] == "res" and d["taken"]["4"]["r"] == rid
    # freier Platz ohne Reservation: nach Storno wieder frei
    j2 = _sell(client, show, ["9"]).json()
    assert _storno(client, j2["order_id"]).status_code == 200
    assert "9" not in client.get("/api/tickets/show/" + show["id"]).json()["taken"]
    # Übung: nichts gebucht
    client.put("/api/admin/settings", auth=AUTH, json={"test_enabled": True, "test_pin": "2468"})
    assert _sell(client, show, ["10"], test=True).status_code == 200
    assert "10" not in client.get("/api/tickets/show/" + show["id"]).json()["taken"]
    # verkaufte Vorstellung lässt sich nicht löschen
    assert client.delete(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH).status_code == 409


def test_vat_and_own_plan(client, shop):  # noqa: F811
    from app import main
    show = _setup(client, vat_code="reduced", qr=False)
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": "CHE-116.281.710 MWST"})
    j = _sell(client, show, ["1"]).json()
    item = main.store.query_one("SELECT vat_code, vat_bp, product_id, ticket_id FROM order_items WHERE order_id=?",
                                (j["order_id"],))
    assert item["vat_code"] == "reduced" and item["vat_bp"] and item["product_id"] is None and item["ticket_id"]
    # eigener Plan: Plätze mit Beschriftung, nicht in der Tischwahl
    plan = client.post("/api/admin/plan/areas", auth=AUTH, json={"name": "Tribüne", "kind": "ticket"}).json()
    area = next(a for a in plan["areas"] if a["name"] == "Tribüne")
    assert area["kind"] == "ticket"
    seats = [{"label": f"A{n}", "x": n * 60, "y": 100, "w": 50, "h": 50} for n in range(1, 6)]
    assert client.put(f"/api/admin/plan/areas/{area['id']}", auth=AUTH,
                      json={"seats": seats + [{"label": "a1", "x": 0, "y": 0, "w": 50, "h": 50}]}).status_code == 422
    r = client.put(f"/api/admin/plan/areas/{area['id']}", auth=AUTH, json={"seats": seats})
    assert r.status_code == 200 and len(r.json()["seats"]) == 5
    boot = client.get("/api/bootstrap").json()
    assert not boot["plan"] or all(a["name"] != "Tribüne" for a in boot["plan"]["areas"])
    client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"area_id": area["id"]})
    d = client.get("/api/tickets/show/" + show["id"]).json()
    assert d["seats"] == ["A1", "A2", "A3", "A4", "A5"] and d["plan"]["seats"][0]["l"] == "A1"
    assert _sell(client, show, ["a2"]).json()["lines"][0]["options"].endswith("Platz A2")
    assert _sell(client, show, ["Z9"]).status_code == 422


def test_season_close_drops_personal_data(client, shop):  # noqa: F811
    from app import main, tickets
    st = main.store
    show = _setup(client)
    client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "Muster", "phone": "079",
                                                   "seats": ["1", "2"]})
    _sell(client, show, ["1"])
    later = (date.fromisoformat(DAY) + timedelta(days=1)).isoformat()
    st.batch(tickets.season_stmts(later), transaction=True)
    assert st.scalar("SELECT COUNT(*) FROM ticket_reservations") == 0
    rows = st.query("SELECT seat, res_id, order_id FROM ticket_seats")
    assert [(r["seat"], r["res_id"]) for r in rows] == [("1", None)] and rows[0]["order_id"]


def test_review_guards(client, shop):  # noqa: F811
    """Doppelte Ticketart-ID, «überschreiben» ohne Reservation, freie Plätze nur im aktuellen Plan, Tische nicht in
    eigenen Plänen, Personendaten ohne Saisonabschluss löschen."""
    from app import main
    show = _setup(client)
    tid = show["types"][0]["id"]
    two = [{"id": tid, "name": "A", "price_cents": 1}, {"id": tid, "name": "B", "price_cents": 2}]
    assert client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"types": two}).status_code == 422
    url = f"/api/admin/tickets/shows/{show['id']}/import"
    empty = b"Nachname;Pl\xc3\xa4tze\n"
    r = client.post(url, auth=AUTH, files={"file": ("r.csv", empty)}, data={"mode": "replace", "commit": "true"})
    assert r.status_code == 422
    xlsx = _xlsx([["Nachname", "Vorst. Datum", "Plätze"], ["Muster", "kein Datum", "1"]])
    assert client.post(url, auth=AUTH, files={"file": ("r.xlsx", xlsx)}, data={"mode": "replace"}).json()["bad_days"] == 1
    # verkauft auf dem Tischplan, dann eigener Plan ohne diesen Platz: alle Plätze des neuen Plans sind frei
    assert _sell(client, show, ["1"]).status_code == 200
    plan = client.post("/api/admin/plan/areas", auth=AUTH, json={"name": "Saal", "kind": "ticket"}).json()
    area = next(a for a in plan["areas"] if a["name"] == "Saal")
    seats = [{"label": f"B{n}", "x": n * 60, "y": 100, "w": 50, "h": 50} for n in range(1, 4)]
    assert client.put(f"/api/admin/plan/areas/{area['id']}", auth=AUTH, json={"seats": seats}).status_code == 200
    tables = [{"label": "1", "x": 0, "y": 0, "w": 50, "h": 50}]
    assert client.put(f"/api/admin/plan/areas/{area['id']}", auth=AUTH, json={"tables": tables}).status_code == 422
    st = client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"area_id": area["id"]}).json()
    assert next(x for x in st["shows"] if x["id"] == show["id"])["free"] == 3
    # Personendaten vergangener Vorstellungen: auch ohne Saisonabschluss
    client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "Muster", "seats": ["B1"]})
    client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"closed": True})
    assert client.get("/api/admin/tickets", auth=AUTH).json()["past_res"] == 1
    r = client.post("/api/admin/tickets/cleanup", auth=AUTH).json()
    assert r["removed"] == 1 and r["past_res"] == 0
    assert main.store.scalar("SELECT COUNT(*) FROM ticket_reservations") == 0


def test_void_ticket_reprint(client, shop):  # noqa: F811
    """Nachdruck eines stornierten Tickets: STORNO und kein QR-Code."""
    from app import main
    from app import print_service as ps
    st = main.store
    show = _setup(client)
    j = _sell(client, show, ["1"]).json()
    line = j["lines"][0]
    assert _storno(client, j["order_id"], {line["line_no"]: 1}).status_code == 200
    job = st.query_one("SELECT * FROM print_jobs WHERE order_id=? AND kind='ticket'", (j["order_id"],))
    raw = ps.render_job(st, job, ps.load_printers(st)).decode("cp858", "replace")
    assert "STORNO" in raw and "\x1d(k" not in raw


def test_review_124_server(client, shop):  # noqa: F811
    """Review #124: Reservation nur bei offener Vorstellung; Platzwechsel nur vom gelesenen Stand; Verkauf auf eine
    inzwischen freigegebene Reservation ohne Bezug; Wiederholung nach Planänderung; Gross/Klein im Plan; stornierter
    Code bleibt erkennbar; Import: ganze Zelle als Platz, Datum, Trennzeichen, keine gültigen Plätze."""
    from app import main, tickets
    st = main.store
    show = _setup(client)
    # Platzwechsel: beim Schreiben anders als gelesen -> 409, nichts geändert
    rid = client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "M", "seats": ["3"]}).json()["id"]
    real = st.query

    def stale(sql, args=()):                         # liest den alten Stand, ein anderes Gerät hat inzwischen geändert
        rows = real(sql, args)
        if "FROM ticket_seats WHERE res_id=? AND order_id IS NULL" in sql and not stale.done:
            stale.done = True
            st.execute("UPDATE ticket_seats SET seat='4' WHERE res_id=?", (rid,))
        return rows
    stale.done = False
    st.query = stale
    try:
        r = client.put(f"/api/tickets/reservations/{rid}", json={"seats": ["5"]})
    finally:
        st.query = real
    assert r.status_code == 409 and r.json()["detail"] == "Die Plätze dieser Reservation wurden inzwischen geändert – bitte neu öffnen."
    assert [x["seat"] for x in st.query("SELECT seat FROM ticket_seats WHERE res_id=?", (rid,))] == ["4"]
    assert client.put(f"/api/tickets/reservations/{rid}", json={"seats": ["5", "6"]}).status_code == 200
    # Verkauf, während die Reservation freigegeben wird: Platz ohne Bezug, keine tote Reservation
    real_q = st.query
    def released(sql, args=()):
        rows = real_q(sql, args)
        if sql.startswith("SELECT id, seat, res_id, order_id FROM ticket_seats"):
            st.execute("DELETE FROM ticket_seats WHERE res_id=? AND order_id IS NULL", (rid,))
            st.execute("DELETE FROM ticket_reservations WHERE id=?", (rid,))
        return rows
    st.query = released
    try:
        j = _sell(client, show, ["5"]).json()
    finally:
        st.query = real_q
    assert st.scalar("SELECT res_id FROM ticket_seats WHERE seat='5' AND order_id=?", (j["order_id"],)) is None
    # Wiederholung desselben Verkaufs, nachdem der Platz aus dem Plan gefallen ist: dieselbe Bestellung
    cu = str(uuid.uuid4())
    first = _sell(client, show, ["7"], client_uuid=cu).json()
    plan = client.post("/api/admin/plan/areas", auth=AUTH, json={"name": "Neu", "kind": "ticket"}).json()
    area = next(a for a in plan["areas"] if a["name"] == "Neu")
    seats = [{"label": "A1", "x": 60, "y": 100, "w": 50, "h": 50}]
    client.put(f"/api/admin/plan/areas/{area['id']}", auth=AUTH, json={"seats": seats})
    client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"area_id": area["id"]})
    again = _sell(client, show, ["7"], client_uuid=cu)
    assert again.status_code == 200 and again.json()["order_id"] == first["order_id"]
    assert _sell(client, show, ["7"]).status_code == 422                                  # neuer Verkauf: unbekannt
    # verkauft als «A1», Plan schreibt «a1»: am Handheld belegt unter «a1»
    _sell(client, show, ["A1"])
    seats[0]["label"] = "a1"
    client.put(f"/api/admin/plan/areas/{area['id']}", auth=AUTH, json={"seats": seats})
    d = client.get("/api/tickets/show/" + show["id"]).json()
    assert d["seats"] == ["a1"] and d["taken"]["a1"]["s"] == "sold"
    # «Ä1» und «ä1»: wie SQLite NOCASE zwei Plätze – Anzeige, Verkauf, Reservation und UNIQUE sind sich einig
    seats = [{"label": "Ä1", "x": 60, "y": 100, "w": 50, "h": 50}, {"label": "ä1", "x": 120, "y": 100, "w": 50, "h": 50}]
    seats.append({"label": "a1", "x": 180, "y": 100, "w": 50, "h": 50})             # verkauft: bleibt im Plan (R68)
    assert client.put(f"/api/admin/plan/areas/{area['id']}", auth=AUTH, json={"seats": seats}).status_code == 200
    assert _sell(client, show, ["Ä1"]).status_code == 200
    rid = client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "U", "seats": ["ä1"]})
    assert rid.status_code == 200
    d = client.get("/api/tickets/show/" + show["id"]).json()
    assert d["taken"]["Ä1"]["s"] == "sold" and d["taken"]["ä1"]["s"] != "sold"
    assert _sell(client, show, ["Ä1"]).status_code == 409
    assert _sell(client, show, ["ä1"]).status_code == 200
    assert st.scalar("SELECT COUNT(*) FROM ticket_seats WHERE show_id=? AND seat IN ('Ä1','ä1') AND order_id IS NOT NULL",
                     (show["id"],)) == 2
    # storniert, Platz neu verkauft: der alte Code bleibt «storniert», der neue gilt
    j = _sell(client, _setup(client), ["1"]).json()
    code = st.scalar("SELECT code FROM ticket_seats WHERE order_id=?", (j["order_id"],))
    assert _storno(client, j["order_id"], {j["lines"][0]["line_no"]: 1}).status_code == 200
    assert client.post("/api/tickets/check", json={"code": code}).json()["state"] == "cancelled"
    # neue Reservation für eine abgeschlossene Vorstellung: 409, nichts gespeichert
    other = _setup(client)
    client.put(f"/api/admin/tickets/shows/{other['id']}", auth=AUTH, json={"closed": True})
    n = st.scalar("SELECT COUNT(*) FROM ticket_reservations")
    r = client.post("/api/tickets/reservations", json={"show_id": other["id"], "name": "Spät", "seats": ["1"]})
    assert r.status_code == 409 and st.scalar("SELECT COUNT(*) FROM ticket_reservations") == n
    # Import: «A+1» ist ein Platz; 2026-02-30 nicht lesbar; Komma-Datei mit Strichpunkten im Namen
    known = {"a+1": "A+1", "b1": "B1", "b2": "B2"}
    assert tickets.split_seats("A+1", known) == (["A+1"], [])
    assert tickets.split_seats("B1+B2", known) == (["B1", "B2"], [])
    assert tickets._day_of("2026-02-30") is None and tickets._day_of("2026-02-28 20:00") == "2026-02-28"
    rows = tickets._csv_rows('Nachname,Plätze\n"Muster; A; B; C",A1\n'.encode())
    assert rows[0] == ["Nachname", "Plätze"] and rows[1] == ["Muster; A; B; C", "A1"]
    assert tickets._csv_rows(b"Nachname;Pl\xc3\xa4tze\nM;1\n")[1] == ["M", "1"]
    assert not tickets.TIME_RE.match("1２:00") and tickets.TIME_RE.match("12:00")
    # Überschreiben mit nur unbekannten Plätzen: abgelehnt, die bisherige Reservation bleibt
    fresh = _setup(client)
    client.post("/api/tickets/reservations", json={"show_id": fresh["id"], "name": "Bleibt", "seats": ["1"]})
    url = f"/api/admin/tickets/shows/{fresh['id']}/import"
    r = client.post(url, auth=AUTH, files={"file": ("r.csv", "Nachname;Plätze\nNeu;Z9\n".encode())},
                    data={"mode": "replace", "commit": "true"})
    assert r.status_code == 422
    assert [x["name"] for x in client.get("/api/tickets/show/" + fresh["id"]).json()["reservations"]] == ["Bleibt"]
    # auch wenn der Plan inzwischen leer ist (jeder Platz unbekannt): nicht überschreiben
    from app.core import rt
    rt.store.execute("DELETE FROM tables")
    r = client.post(url, auth=AUTH, files={"file": ("r.csv", "Nachname;Plätze\nNeu;Z9\n".encode())},
                    data={"mode": "replace", "commit": "true"})
    assert r.status_code == 422
    assert [x["name"] for x in client.get("/api/tickets/show/" + fresh["id"]).json()["reservations"]] == ["Bleibt"]


def test_xlsx_sparse_sheet_is_bounded():
    """Dünn besetzte Excel-Tabelle (Zelle weit rechts in vielen Zeilen): nicht zu einem riesigen Raster ausbreiten."""
    import pytest
    from fastapi import HTTPException

    from app import tickets
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'

    def book(far: str) -> bytes:
        rows = "".join(f'<row r="{n}"><c r="A{n}" t="inlineStr"><is><t>x</t></is></c>{far.format(n=n)}</row>'
                       for n in range(1, 400))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{rows}</sheetData></worksheet>")
        return buf.getvalue()
    # Eintrag weit rechts (z.B. Datum der Vorstellung in Spalte 201): ablehnen statt still weglassen
    with pytest.raises(HTTPException) as e:
        tickets._xlsx_rows(book('<c r="GS{n}"><v>46000</v></c>'))
    assert e.value.status_code == 422 and "Spalte 200" in str(e.value.detail)
    # leere Zellen weit rechts (nur Formatierung) zählen nicht
    out, _ = tickets._xlsx_rows(book('<c r="XFD{n}"/>'))
    assert len(out[0]) == 1
    raw = book("")
    old = tickets.MAX_XLSX_CELLS
    tickets.MAX_XLSX_CELLS = 100
    try:
        with pytest.raises(HTTPException) as e:
            tickets._xlsx_rows(raw)
        assert e.value.status_code == 413
    finally:
        tickets.MAX_XLSX_CELLS = old


def test_show_still_today_after_midnight(client, shop, monkeypatch):  # noqa: F811
    """Vorstellung vom Samstagabend: um 00:30 am Sonntag gilt sie noch als heute (Festtag ab 06:00) – Abendkasse und
    Einlass gehen weiter; erst um 06:00 ist sie vorbei."""
    from datetime import datetime as real_dt

    from app import main, selfuse, tickets
    show = _setup(client)
    sat = date.fromisoformat(DAY)
    main.store.execute("UPDATE ticket_shows SET day=?, time='21:30' WHERE id=?", (sat.isoformat(), show["id"]))

    def at(hh: int, mm: int):
        class _Now(real_dt):
            @classmethod
            def now(cls, tz=None):
                return real_dt(sat.year, sat.month, sat.day, hh, mm) + timedelta(days=1)
        monkeypatch.setattr(selfuse, "datetime", _Now)

    at(0, 30)
    assert tickets.festtag() == sat.isoformat()
    r = _sell(client, show, ["1"])
    assert r.status_code == 200, r.text
    code = main.store.scalar("SELECT code FROM ticket_seats WHERE show_id=? AND seat='1'", (show["id"],))
    res = client.post("/api/tickets/check", json={"code": code}).json()
    assert res["state"] == "valid" and res["today"] is True
    at(6, 0)
    assert tickets.festtag() == (sat + timedelta(days=1)).isoformat()
    assert _sell(client, show, ["2"]).status_code == 409                          # jetzt vorbei


def test_plan_with_taken_seats_is_not_cut_or_deleted(client, shop):  # noqa: F811
    """R68: Ein eigener Plan verliert keine reservierten oder verkauften Plätze einer kommenden Vorstellung."""
    show = _setup(client)
    plan = client.post("/api/admin/plan/areas", auth=AUTH, json={"name": "Saal R68", "kind": "ticket"}).json()
    area = next(a for a in plan["areas"] if a["name"] == "Saal R68")
    url = f"/api/admin/plan/areas/{area['id']}"
    seats = [{"label": f"B{n}", "x": n * 60, "y": 100, "w": 50, "h": 50} for n in range(1, 4)]
    assert client.put(url, auth=AUTH, json={"seats": seats}).status_code == 200
    client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"area_id": area["id"]})
    assert client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "M", "seats": ["B2"]}).status_code == 200
    r = client.put(url, auth=AUTH, json={"seats": [seats[0], seats[2]]})               # B2 fiele weg
    assert r.status_code == 409 and "B2" not in r.json()["detail"] and show["day"] in r.json()["detail"]
    renamed = [{**s, "label": s["label"].lower()} for s in seats]                       # Gross/Klein wie im Plan egal
    assert client.put(url, auth=AUTH, json={"seats": renamed + [{"label": "B9", "x": 0, "y": 0, "w": 50, "h": 50}]}).status_code == 200
    assert client.delete(url, auth=AUTH).status_code == 409
    client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"closed": True})   # vorbei: Plan darf weg
    assert client.delete(url, auth=AUTH).status_code == 200


def test_table_with_taken_seat_stays_in_the_plan(client, shop):  # noqa: F811
    """R68 auch für Tische: «Aus dem Plan nehmen» oder in einen anderen Bereich verschieben geht nicht, solange eine
    kommende Vorstellung den Tisch als Platz belegt hat."""
    from app import main
    show = _setup(client)
    client.post("/api/admin/tables", auth=AUTH, json={"labels": ["T68a", "T68b"]})
    ids = {r["label"]: r["id"] for r in main.store.query("SELECT id, label FROM tables WHERE label LIKE 'T68%'")}
    plan = client.post("/api/admin/plan/areas", auth=AUTH, json={"name": "Garten R68"}).json()
    plan = client.post("/api/admin/plan/areas", auth=AUTH, json={"name": "Halle R68"}).json()
    garten = next(a for a in plan["areas"] if a["name"] == "Garten R68")["id"]
    halle = next(a for a in plan["areas"] if a["name"] == "Halle R68")["id"]
    pos = [{"id": ids[x], "x": 10, "y": 10, "w": 50, "h": 50} for x in ("T68a", "T68b")]
    assert client.put(f"/api/admin/plan/areas/{garten}", auth=AUTH, json={"tables": pos}).status_code == 200
    client.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"area_id": garten})
    assert client.post("/api/tickets/reservations", json={"show_id": show["id"], "name": "M", "seats": ["T68a"]}).status_code == 200
    r = client.put(f"/api/admin/plan/areas/{garten}", auth=AUTH, json={"remove": [ids["T68a"]]})
    assert r.status_code == 409
    r = client.put(f"/api/admin/plan/areas/{halle}", auth=AUTH, json={"tables": [pos[0]]})   # in die Halle verschieben
    assert r.status_code == 409 and main.store.scalar("SELECT area_id FROM tables WHERE id=?", (ids["T68a"],)) == garten
    assert client.put(f"/api/admin/plan/areas/{garten}", auth=AUTH, json={"remove": [ids["T68b"]]}).status_code == 200
