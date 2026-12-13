"""T52: Mitnehmen oder vor Ort – MWST-Satz pro Bestellung (Produkt vor Kategorie, sonst wie vor Ort), nur eingeschaltet."""
from __future__ import annotations

import uuid

from app import ledger_base as lb
from tests.test_api import AUTH
from tests.test_ledger import shop  # noqa: F401 – Fixture


def _post(client, lines, takeaway=False, cu=None):
    body = {"client_uuid": cu or str(uuid.uuid4()), "table": "5", "device": "XCover 1", "lines": lines,
            "payment": "cash", "takeaway": takeaway}
    return client.post("/api/orders", json=body), body["client_uuid"]


def _rates(client, oid):
    o = client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()
    return o, {i["name"]: i["vat_bp"] for i in o["items"]}


def test_takeaway_rates(client, shop):  # noqa: F811
    vat = {"enabled": True, "number": "CHE-116.281.710 MWST"}
    client.put("/api/admin/vat", auth=AUTH, json=vat)
    cats = {c["name"]: c for c in client.get("/api/admin/categories", auth=AUTH).json()}
    essen = cats["Essen"]
    r = client.put(f"/api/admin/categories/{essen['id']}", auth=AUTH,
                   json={"name": "Essen", "color": essen["color"], "sort": essen["sort"], "vat_code_takeaway": "reduced"})
    assert r.status_code == 200
    lines = [{"product_id": shop["Bratwurst"], "qty": 1}, {"product_id": shop["Bier 5dl"], "qty": 1}]

    # ausgeschaltet (Standard): «Mitnehmen» vom Handy zählt nicht
    assert client.get("/api/bootstrap").json()["takeaway"] is False
    r, _ = _post(client, lines, takeaway=True)
    o, rates = _rates(client, r.json()["order_id"])
    assert rates == {"Bratwurst": 810, "Bier 5dl": 810} and not o.get("takeaway")

    # einschalten; PUT ohne das Feld lässt es, wie es ist
    assert client.put("/api/admin/vat", auth=AUTH, json={**vat, "takeaway": True}).json()["takeaway"] is True
    assert client.put("/api/admin/vat", auth=AUTH, json=vat).json()["takeaway"] is True
    assert client.get("/api/bootstrap").json()["takeaway"] is True
    # Produkt mit eigenem Satz beim Mitnehmen (Bier bleibt normal), Bratwurst über die Kategorie reduziert
    r = client.put(f"/api/admin/products/{shop['Bier 5dl']}/vat", auth=AUTH, json={"vat_code": None, "vat_code_takeaway": "normal"})
    assert r.json() == {"ok": True, "vat_code": None, "vat_code_takeaway": "normal"}
    client.put(f"/api/admin/categories/{cats['Getränke']['id']}", auth=AUTH,
               json={"name": "Getränke", "color": cats["Getränke"]["color"], "sort": cats["Getränke"]["sort"],
                     "vat_code_takeaway": "reduced"})
    r, cu = _post(client, lines, takeaway=True)
    oid = r.json()["order_id"]
    o, rates = _rates(client, oid)
    assert rates == {"Bratwurst": 260, "Bier 5dl": 810} and o["takeaway"] == 1
    r, _ = _post(client, lines)                                            # vor Ort: wie bisher
    assert _rates(client, r.json()["order_id"])[1] == {"Bratwurst": 810, "Bier 5dl": 810}
    # gleiche Bestellung nochmals: dieselbe; mit anderem Inhalt (vor Ort statt mitnehmen): abgelehnt
    assert _post(client, lines, takeaway=True, cu=cu)[0].json()["order_id"] == oid
    assert _post(client, lines, takeaway=False, cu=cu)[0].status_code != 200
    # Kategorie ohne Satz beim Mitnehmen, Produkt-Satz nicht mitgeschickt = unverändert
    client.put(f"/api/admin/products/{shop['Bier 5dl']}/vat", auth=AUTH, json={"vat_code": "normal"})
    prods = {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    assert prods["Bier 5dl"]["vat_code_takeaway"] == "normal"

    # Abschluss: Prüfsummen gültig, Spalte «mitnehmen» in der CSV, Umsatz nach Sätzen
    cid = client.post("/api/admin/closings", auth=AUTH, json={}).json()["id"]
    v = client.get(f"/api/admin/closings/{cid}/verify", auth=AUTH).json()
    assert v["ok"] is True, v
    csv = client.get(f"/api/admin/closings/{cid}/csv", auth=AUTH).content.decode("utf-8-sig").splitlines()
    head = csv[0].split(";")
    assert head[-1] == "mitnehmen"
    rows = [x.split(";") for x in csv[1:]]
    assert all(len(x) == len(head) for x in rows)
    take = [x for x in rows if x[0] == "bestellung" and x[1] == str(oid)]
    assert len(take) == 2 and all(x[-1] == "1" for x in take)
    assert all(x[-1] == "" for x in rows if x[1] != str(oid))
    log = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "vat"]
    assert log[0]["details"].get("takeaway") is None and log[1]["details"]["takeaway"] is True


def test_digest_unchanged_without_takeaway():
    order = {"client_uuid": "u", "created_at": "2026-01-01T10:00:00", "table_label": "5", "total_cents": 100}
    assert "takeaway" not in lb.order_body(order, [])
    assert lb.order_body({**order, "takeaway": 1}, [])["takeaway"] == 1
    assert lb.order_body({**order, "takeaway": 0}, []) == lb.order_body(order, [])


def test_request_hash_unchanged_without_takeaway():
    from app.orders import request_hash, vat_code_of
    q = {(1, (), "", ""): 2}
    assert request_hash("5", q, test=False, no_print=False) == request_hash("5", q, test=False, no_print=False, takeaway=False)
    assert request_hash("5", q, test=False, no_print=False) != request_hash("5", q, test=False, no_print=False, takeaway=True)
    p = {"vat_code": None, "cat_vat_code": "normal", "vat_code_takeaway": None, "cat_vat_code_takeaway": None}
    assert vat_code_of(p, True) == "normal" and vat_code_of({**p, "cat_vat_code_takeaway": "reduced"}, True) == "reduced"
    assert vat_code_of({**p, "vat_code_takeaway": "lodging", "cat_vat_code_takeaway": "reduced"}, True) == "lodging"
    assert vat_code_of({**p, "vat_code_takeaway": "reduced"}, False) == "normal" and vat_code_of({}, False) == "normal"


def _pickup_printers(client):
    return [p["id"] for p in client.get("/api/admin/printers", auth=AUTH).json()]


def test_pickup_number_and_bon(client, shop):  # noqa: F811
    """Mitnehmen: Abholnummer statt Tisch (pro Festtag ab 1, Übungen eigene Nummern), nie offener Tisch, Abholbon nur
    eingeschaltet – mit dem Drucker des Geräts, sonst dem allgemeinen."""
    from app import main, print_service as ps
    st = main.store
    prn = _pickup_printers(client)
    lines = [{"product_id": shop["Bratwurst"], "qty": 2}]
    s = client.get("/api/admin/pickup", auth=AUTH).json()
    assert s["enabled"] is False and s["bon"] is False and s["printer_id"] == 0
    assert client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": 0}).status_code == 400
    assert client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": 999}).status_code == 400
    s = client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0]}).json()
    assert s["enabled"] and s["bon"] and s["printer_id"] == prn[0]
    assert client.get("/api/bootstrap").json()["takeaway"] is True

    r1, cu1 = _post(client, lines, takeaway=True)
    r2, _ = _post(client, lines, takeaway=True)
    j1, j2 = r1.json(), r2.json()
    assert (j1["pickup"], j2["pickup"]) == (1, 2) and j1["table"] == "M1" and j2["table"] == "M2"
    assert _post(client, lines, takeaway=True, cu=cu1)[0].json()["pickup"] == 1          # Wiederholung: dieselbe Nummer
    assert _post(client, lines)[0].json()["pickup"] is None                              # Tisch: keine Nummer
    o = st.query_one("SELECT * FROM orders WHERE id=?", (j1["order_id"],))
    assert o["tab_id"] is None and o["pickup_no"] == 1 and o["takeaway"] == 1
    jobs = st.query("SELECT * FROM print_jobs WHERE order_id=? ORDER BY id", (j1["order_id"],))
    pick = [j for j in jobs if j["kind"] == "pickup"]
    assert len(pick) == 1 and pick[0]["printer_id"] == prn[0]
    bon = ps.render_job(st, pick[0], ps.load_printers(st)).decode("cp858", "replace")
    assert "ZUM MITNEHMEN" in bon and "Ihre Abholnummer" in bon and "2 x Bratwurst" in bon
    kitchen = next(j for j in jobs if j["kind"] in ("table", "single"))
    text = ps.render_job(st, kitchen, ps.load_printers(st)).decode("cp858", "replace")
    assert "MITNEHMEN 1" in text and "TISCH" not in text
    labels = {j["kind"]: j["label"] for j in ps.list_jobs(st) if j["order_id"] == j1["order_id"]}
    assert labels["pickup"].startswith("Abholbon") and "Mitnehmen 1" in labels[kitchen["kind"]]

    # Übung: eigene Nummern, kein Abholbon ohne Testdruck
    st.execute("INSERT OR REPLACE INTO settings(key,value) VALUES ('test_enabled','1'),('test_pin_required','0')")
    r = client.post("/api/orders", json={"client_uuid": str(uuid.uuid4()), "table": "M", "lines": lines, "test": True,
                                         "takeaway": True}).json()
    assert r["pickup"] == 1
    assert not st.query("SELECT 1 FROM print_jobs WHERE order_id=?", (r["order_id"],))

    # Abholbon aus: keine Nummer weniger, aber kein Bon
    client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": False, "printer_id": prn[0]})
    r, _ = _post(client, lines, takeaway=True)
    assert r.json()["pickup"] == 3
    assert not st.query("SELECT 1 FROM print_jobs WHERE order_id=? AND kind='pickup'", (r.json()["order_id"],))
    # ausgeschaltet, aber noch Mitnehmen im Puffer des Handys: trotzdem Nummer statt Tisch, MWST wie vor Ort
    client.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False, "printer_id": 0})
    r, _ = _post(client, lines, takeaway=True)
    o = st.query_one("SELECT * FROM orders WHERE id=?", (r.json()["order_id"],))
    assert o["pickup_no"] == 4 and not o["takeaway"]
    log = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "pickup"]
    assert len(log) == 3 and log[-1]["details"]["bon"] is True


def test_pickup_printer_per_device_and_retry(client, shop, monkeypatch):  # noqa: F811
    from app import device_ids, main, orders
    st = main.store
    prn = _pickup_printers(client)
    assert len(prn) >= 2
    monkeypatch.setattr(device_ids, "device_id_of", lambda store, serial: {"s1": "dev-a", "s2": "dev-b"}.get(serial))
    r = client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0],
                                                         "devices": {"dev-a": prn[1], "dev-b": 0}})
    assert r.status_code == 200
    assert orders.pickup_printer_for(st, "s1") == prn[1]
    assert orders.pickup_printer_for(st, "s2") == prn[0] and orders.pickup_printer_for(st, None) == prn[0]
    assert client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0],
                                                            "devices": {"dev-a": 999}}).status_code == 400
    # andere Einstellung bleibt: nur Mitgeschicktes ändert sich, 0 = wie oben
    client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0], "devices": {}})
    assert orders.pickup_printer_for(st, "s1") == prn[1]
    client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0],
                                                     "devices": {"dev-a": 0}})
    assert orders.pickup_printer_for(st, "s1") == prn[0]

    # Nummer inzwischen vergeben (anderer Pi): die nächste freie
    real = orders._next_pickup
    monkeypatch.setattr(orders, "_next_pickup", lambda store, day: 1)
    lines = [{"product_id": shop["Mineral"], "qty": 1}]
    assert [_post(client, lines, takeaway=True)[0].json()["pickup"] for _ in range(3)] == [1, 2, 3]
    monkeypatch.setattr(orders, "_next_pickup", real)
    assert _post(client, lines, takeaway=True)[0].json()["pickup"] == 4


def test_counter_orders(client, shop, monkeypatch):  # noqa: F811
    """T66 Theke: Abholnummer ohne Tisch, MWST vor Ort, eigene Bezeichnung «Theke 17»; nur Handhelds an der Theke."""
    from app import device_ids, kds, main, mitnehmen, orders, print_service as ps
    st = main.store
    prn = _pickup_printers(client)
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": "CHE-116.281.710 MWST", "takeaway": True})
    cats = {c["name"]: c for c in client.get("/api/admin/categories", auth=AUTH).json()}
    essen = cats["Essen"]
    client.put(f"/api/admin/categories/{essen['id']}", auth=AUTH,
               json={"name": "Essen", "color": essen["color"], "sort": essen["sort"], "vat_code_takeaway": "reduced"})
    monkeypatch.setattr(device_ids, "device_id_of", lambda store, serial: {"s1": "dev-a", "s2": "dev-b"}.get(serial))
    # Theke gilt auch mit ausgeschaltetem «Mitnehmen»; Einstellung pro Gerät, ohne Feld unverändert
    s = client.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": True, "printer_id": prn[0],
                                                         "counter": ["dev-a"]}).json()
    assert all(d["id"] == "dev-a" for d in s["devices"] if d["counter"])
    assert mitnehmen.is_counter(st, "s1") and not mitnehmen.is_counter(st, "s2") and not mitnehmen.is_counter(st, None)
    client.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": True, "printer_id": prn[0]})
    assert mitnehmen.counter_devices(st) == {"dev-a"}

    lines = [{"product_id": shop["Bratwurst"], "qty": 1}]
    cu = str(uuid.uuid4())
    body = {"client_uuid": cu, "table": "@T", "device": "Theke", "lines": lines, "payment": "cash", "counter": True}
    j = client.post("/api/orders", json=body).json()
    assert j["pickup"] == 1 and j["table"] == "T1"
    o = st.query_one("SELECT * FROM orders WHERE id=?", (j["order_id"],))
    assert o["counter"] == 1 and not o["takeaway"] and o["tab_id"] is None
    assert _rates(client, j["order_id"])[1] == {"Bratwurst": 810}                       # vor Ort
    assert client.post("/api/orders", json=body).json()["order_id"] == j["order_id"]      # Wiederholung: dieselbe
    assert client.post("/api/orders", json={**body, "counter": False, "takeaway": True}).status_code != 200
    # Theke, zum Mitnehmen: wie Mitnehmen (eigene Nummernfolge geteilt), Satz beim Mitnehmen
    client.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0]})
    r, _ = _post(client, lines, takeaway=True)
    jt = r.json()
    assert jt["pickup"] == 2 and jt["table"] == "M2" and _rates(client, jt["order_id"])[1] == {"Bratwurst": 260}

    # Bons, Druckaufträge und Küchen-Monitor sagen «Theke»
    jobs = st.query("SELECT * FROM print_jobs WHERE order_id=? ORDER BY id", (j["order_id"],))
    pick = next(x for x in jobs if x["kind"] == "pickup")
    bon = ps.render_job(st, pick, ps.load_printers(st)).decode("cp858", "replace")
    assert "THEKE" in bon and "MITNEHMEN" not in bon and "Ihre Abholnummer" in bon
    kitchen = next(x for x in jobs if x["kind"] in ("table", "single"))
    text = ps.render_job(st, kitchen, ps.load_printers(st)).decode("cp858", "replace")
    assert "THEKE 1" in text and "TISCH" not in text
    labels = {x["kind"]: x["label"] for x in ps.list_jobs(st) if x["order_id"] == j["order_id"]}
    assert "Theke 1" in labels[kitchen["kind"]]
    tickets = {k["order_id"]: k for k in kds.board(st, kitchen["printer_id"])["tickets"]}
    assert tickets[j["order_id"]]["counter"] is True and tickets[j["order_id"]]["pickup"] == 1
    assert orders.request_hash("5", {}, test=False, no_print=False) != \
        orders.request_hash("5", {}, test=False, no_print=False, counter=True)


def test_old_table_named_at_m_is_renamed(store):
    """Aus einer älteren Version: Tisch «@m» mit offenem Tisch -> beim Start der erste freie Name («M», «M-2» …),
    frei bei Tischen und offenen Tischen; der offene Tisch geht mit; neue Bestellungen finden ihn; wiederholbar."""
    from app import tabs
    store.execute("INSERT INTO tables(label) VALUES ('@m')")
    store.execute("INSERT INTO tabs(table_label, opened_at, open_key) VALUES ('@m', '2026-12-01T18:00:00', '0:@m')")
    store.init_schema()
    assert store.scalar("SELECT label FROM tables WHERE label='M'") == "M"
    assert store.query_one("SELECT table_label, open_key FROM tabs") == {"table_label": "M", "open_key": "0:m"}
    assert store.scalar("SELECT id FROM tabs WHERE open_key=?", (tabs.open_key("M", False),)) is not None
    # «M» ist ein Tisch, «M-2» nur ein offener Tisch ohne Eintrag in tables -> «M-3»
    store.execute("INSERT INTO tables(label) VALUES ('@M')")
    store.execute("INSERT INTO tabs(table_label, opened_at, open_key) VALUES ('M-2', '2026-12-01T18:05:00', '1:m-2')")
    store.execute("INSERT INTO tabs(table_label, opened_at, open_key) VALUES ('@M', '2026-12-01T18:10:00', '0:@m')")
    store.init_schema()
    store.init_schema()
    assert sorted(r["label"] for r in store.query("SELECT label FROM tables")) == ["M", "M-3"]
    tab = store.query_one("SELECT id, table_label FROM tabs WHERE open_key=?", (tabs.open_key("M-3", False),))
    assert tab and tab["table_label"] == "M-3"
    # nur noch ein offener Übungstisch «@M» mit einer Bestellung, der Tisch selbst gelöscht, «nur erfasste Tische»
    # -> «M-4», in die Tischliste eingetragen; neue Bestellung landet dort; abrechnen und abschliessen geht
    store.execute("INSERT INTO tabs(table_label, opened_at, open_key, test) VALUES ('@M', '2026-12-01T18:20:00', '1:@m', 1)")
    old_id = store.scalar("SELECT id FROM tabs WHERE opened_at='2026-12-01T18:20:00'")
    store.execute("INSERT INTO orders(client_uuid, table_label, total_cents, created_at, tab_id, test) VALUES "
                  "('alt-1', '@M', 500, '2026-12-01T18:20:00', ?, 1)", (old_id,))
    store.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('tables_mode', 'strict')")
    store.init_schema()
    store.init_schema()
    assert store.query_one("SELECT table_label, open_key FROM tabs WHERE id=?", (old_id,)) == {
        "table_label": "M-4", "open_key": "1:m-4"}
    assert sorted(r["label"] for r in store.query("SELECT label FROM tables")) == ["M", "M-3", "M-4"]
    from app.orders import create_order
    store.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('tab_mode', 'open')")
    store.execute("INSERT INTO products(name, price_cents) VALUES ('Wasser', 300)")
    pid = store.scalar("SELECT id FROM products WHERE name='Wasser'")
    r = create_order(store, client_uuid=str(uuid.uuid4()), table_label="m-4", lines=[{"product_id": pid, "qty": 1}],
                     test=True)
    assert store.scalar("SELECT tab_id FROM orders WHERE id=?", (r.order_id,)) == old_id
    open_ = tabs.detail(store, old_id)["open"]
    assert open_ == 800
    tabs.pay(store, tab_id=old_id, key="pay-m4-000001", amount=open_, payment="cash")
    assert tabs.close(store, tab_id=old_id, by="test")["closed_at"]
