"""F5: Küchen- und Bar-Monitor – offene Bestellungen pro Station, Storno, «Fertig» und zurück, Abholnummern, Zugang."""
from __future__ import annotations

from tests.test_api import AUTH
from tests.test_ledger import _order, _storno, shop  # noqa: F401 – Fixture


def _printers(client):
    return {p["name"]: p["id"] for p in client.get("/api/admin/printers", auth=AUTH).json()}


def test_board_done_undo_and_storno(client, shop):  # noqa: F811
    pr = _printers(client)
    bar, kitchen = pr["Getränkeausgabe"], pr["Küche"]
    o1, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}, {"product_id": shop["Bratwurst"], "qty": 1}], table="7")
    o2, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 3}], table="9")
    k = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()
    assert k["station"]["name"] == "Küche" and [t["order_id"] for t in k["tickets"]] == [o1, o2]
    assert [{x: i[x] for x in ("qty", "name", "options", "note", "delivery", "ok")} for i in k["tickets"][0]["items"]] == \
        [{"qty": 1, "name": "Bratwurst", "options": None, "note": None, "delivery": None, "ok": False}]
    b = client.get(f"/api/kds?station={bar}", auth=AUTH).json()
    assert [t["order_id"] for t in b["tickets"]] == [o1] and b["tickets"][0]["items"][0]["qty"] == 2
    # Storno: weg vom Monitor (ganz storniert), teilweise: Menge kleiner
    assert _storno(client, o1, {2: 1}).status_code == 200
    k = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()
    assert [t["order_id"] for t in k["tickets"]] == [o2]
    # Fertig -> Abholanzeige; zweimal schadet nicht; zurück -> wieder offen
    for _ in range(2):
        assert client.post("/api/kds/done", auth=AUTH, json={"order_id": o2, "station": kitchen}).status_code == 200
    k = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()
    assert k["tickets"] == [] and [r["order_id"] for r in k["ready"]] == [o2] and k["ready"][0]["table_label"] == "9"
    assert client.get(f"/api/kds?station={bar}", auth=AUTH).json()["tickets"][0]["order_id"] == o1   # pro Station
    assert client.post("/api/kds/undo", auth=AUTH, json={"order_id": o2, "station": kitchen}).status_code == 200
    assert client.post("/api/kds/undo", auth=AUTH, json={"order_id": o2, "station": kitchen}).status_code == 404
    assert [t["order_id"] for t in client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()["tickets"]] == [o2]
    assert client.get("/api/kds?station=999", auth=AUTH).status_code == 404
    assert client.post("/api/kds/done", auth=AUTH, json={"order_id": 999, "station": kitchen}).status_code == 404
    assert {s["name"] for s in client.get("/api/kds/stations", auth=AUTH).json()["stations"]} >= {"Küche", "Getränkeausgabe"}


def test_access_and_test_orders(client, shop):  # noqa: F811
    pr = _printers(client)
    assert client.get(f"/api/kds?station={pr['Küche']}").status_code == 401           # ohne Anmeldung
    assert client.post("/api/kds/done", json={"order_id": 1, "station": 1}).status_code == 401
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Vera", "role": "view", "password": UPW})
    h = _hdr(client, "Vera")                                                            # Anzeige: hat «Druckaufträge»
    o, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    assert client.post("/api/kds/done", headers=h, json={"order_id": o, "station": pr["Küche"]}).status_code == 200
    # Übungsbestellungen nur, wenn sie gedruckt werden
    client.put("/api/admin/settings", auth=AUTH, json={"test_enabled": True, "test_pin": "1357", "test_print": False})
    t1, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}], test=True)
    assert client.get(f"/api/kds?station={pr['Küche']}", auth=AUTH).json()["tickets"] == []
    client.put("/api/admin/settings", auth=AUTH, json={"test_print": True})
    tk = client.get(f"/api/kds?station={pr['Küche']}", auth=AUTH).json()["tickets"]
    assert [t["order_id"] for t in tk] == [t1] and tk[0]["test"] is True


def test_t65_items_summary_config_and_reroute(client, shop):  # noqa: F811
    """T65: Positionen abhaken (E6), offene Mengen (E8), Einstellungen pro Station (E3, E9), Hinweis «umgeleitet» (E1)."""
    pr = _printers(client)
    kitchen, bar = pr["Küche"], pr["Getränkeausgabe"]
    o1, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 2}], table="4")
    o2, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 3}], table="5")
    k = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()
    assert k["summary"] == [{"name": "Bratwurst", "qty": 5}] and k["config"] == {"warn": 10, "late": 20, "pickup_table": True, "notify": False}
    assert k["rerouted"] == [] and k["times"] and k["screen"] == ""                  # TestClient ist nicht der Pi
    item = k["tickets"][0]["items"][0]
    assert item["ok"] is False
    # E6: abhaken zählt nicht mehr in der Übersicht; nur Positionen dieser Station
    assert client.post("/api/kds/item", auth=AUTH, json={"item_id": item["id"], "station": bar}).status_code == 404
    assert client.post("/api/kds/item", auth=AUTH, json={"item_id": item["id"], "station": kitchen}).status_code == 200
    k = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()
    assert k["tickets"][0]["items"][0]["ok"] is True and k["summary"] == [{"name": "Bratwurst", "qty": 3}]
    assert client.post("/api/kds/item", auth=AUTH, json={"item_id": item["id"], "station": kitchen, "ok": False}).status_code == 200
    assert client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()["summary"][0]["qty"] == 5
    assert client.post("/api/kds/item", json={"item_id": item["id"], "station": kitchen}).status_code == 401
    # E3/E9: Einstellungen pro Station, Rot nach Orange, im Protokoll
    assert client.put(f"/api/admin/kds/{kitchen}", auth=AUTH, json={"warn": 15, "late": 15}).status_code == 422
    assert client.put("/api/admin/kds/999", auth=AUTH, json={"warn": 5, "late": 9}).status_code == 404
    r = client.put(f"/api/admin/kds/{kitchen}", auth=AUTH, json={"warn": 5, "late": 9, "pickup_table": False})
    assert r.status_code == 200 and r.json() == {"warn": 5, "late": 9, "pickup_table": False, "notify": False}
    assert client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()["config"]["pickup_table"] is False
    assert client.get(f"/api/kds?station={bar}", auth=AUTH).json()["config"]["warn"] == 10           # andere Station
    assert client.put(f"/api/admin/kds/{bar}", auth=AUTH, json={"warn": 7, "late": 12}).status_code == 200
    both = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()["config"], \
        client.get(f"/api/kds?station={bar}", auth=AUTH).json()["config"]
    assert (both[0]["warn"], both[1]["warn"]) == (5, 7)                         # jede Station für sich gespeichert
    assert any(a["action"] == "kds_config" for a in client.get("/api/admin/audit", auth=AUTH).json()["entries"])
    # E1: Bons der Küche auf die Getränkeausgabe umgeleitet -> Hinweis an der Küche, Karten bleiben dort
    from app import main
    main.rt.store.execute("UPDATE print_jobs SET printer_id=? WHERE station_id=?", (bar, kitchen))
    k = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()
    assert k["rerouted"] == ["Getränkeausgabe"] and [t["order_id"] for t in k["tickets"]] == [o1, o2]
    assert client.get(f"/api/kds?station={bar}", auth=AUTH).json()["rerouted"] == []


def test_t65_time_to_done_in_closing_and_analysis(client, shop):  # noqa: F811
    """T65 E10: Zeit bis «Fertig» pro Station im Tagesabschluss und in der Auswertung der Saison."""
    pr = _printers(client)
    kitchen = pr["Küche"]
    o1, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    o2, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    from app import main
    for o, mins in ((o1, 4), (o2, 10)):
        main.rt.store.execute("UPDATE orders SET created_at=datetime(created_at, ?) WHERE id=?", (f"-{mins} minutes", o))
        assert client.post("/api/kds/done", auth=AUTH, json={"order_id": o, "station": kitchen}).status_code == 200
    item = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()     # nichts mehr offen
    assert item["tickets"] == []
    assert client.post("/api/admin/closings", auth=AUTH, json={}).status_code == 200
    c = main.rt.store.query_one("SELECT summary FROM closings ORDER BY id DESC LIMIT 1")
    import json
    st = json.loads(c["summary"])["kds"]["Küche"]
    assert st["n"] == 2 and 13 * 60 <= st["sum_s"] <= 15 * 60 and 9 * 60 <= st["max_s"] <= 11 * 60 and st["by_hour"]
    ana = client.get("/api/admin/analysis", auth=AUTH).json()["kds"]
    assert ana[0]["station"] == "Küche" and ana[0]["n"] == 2 and 6.5 <= ana[0]["avg_min"] <= 7.5
    assert len(ana[0]["days"]) == 1 and ana[0]["hours"]
    # Nach «Bestellungen löschen» ist auch abgehakt weg, die Auswertung bleibt (aus dem Abschluss)
    assert client.post("/api/admin/reset-orders?confirm=JA", auth=AUTH).status_code == 200
    assert main.rt.store.scalar("SELECT COUNT(*) FROM kds_item_done") == 0
    assert client.get("/api/admin/analysis", auth=AUTH).json()["kds"][0]["n"] == 2


def test_t65_pi_screen_view(client, shop, tmp_path, monkeypatch):  # noqa: F811
    """T65 E2: Bildschirm am Pi zeigt wahlweise Küchen-Monitor oder Abholanzeige – nur der Pi selbst erfährt es."""
    from fastapi.testclient import TestClient
    from app import display
    monkeypatch.setattr(display, "DISPLAY_FILE", str(tmp_path / "display.json"))
    monkeypatch.setattr(display, "DISPLAY_STATUS_FILE", str(tmp_path / "status.json"))
    kitchen = _printers(client)["Küche"]
    d = client.get("/api/admin/display", auth=AUTH).json()
    node = d["nodes"][0]["node"]
    assert {s["name"] for s in d["stations"]} >= {"Küche"} and d["nodes"][0]["cfg"].get("view") is None
    assert client.put(f"/api/admin/display/{node}", auth=AUTH, json={"type": "hdmi", "view": "kaputt"}).status_code == 422
    assert client.put(f"/api/admin/display/{node}", auth=AUTH, json={"type": "hdmi", "view": f"pickup:{kitchen}"}).status_code == 200
    assert client.put(f"/api/admin/display/{node}", auth=AUTH, json={"type": "hdmi", "rotate": 90}).json()["view"] == f"pickup:{kitchen}"
    pi = TestClient(client.app, client=("127.0.0.1", 50000))
    assert pi.get("/api/status").json()["screen"] == f"pickup:{kitchen}"
    assert pi.get(f"/api/kds?station={kitchen}").json()["screen"] == f"pickup:{kitchen}"
    assert "screen" not in client.get("/api/status", auth=AUTH).json()                  # nicht der Pi
    client.put(f"/api/admin/display/{node}", auth=AUTH, json={"type": "hdmi", "view": "status"})
    assert pi.get("/api/status").json()["screen"] == "status"


def test_t65_monitor_only_station_and_seen(client, shop):  # noqa: F811
    """E4: Station «nur Monitor» ohne Adresse anlegen (mit Adresse prüft der Server weiter), Statusabfrage gibt es keine,
    nicht auf der Statusanzeige; der Monitor meldet sich (nicht die Abholanzeige)."""
    from fastapi.testclient import TestClient
    from app import kds, main
    assert client.post("/api/admin/printers", auth=AUTH, json={"name": "Grill", "host": ""}).status_code == 422
    r = client.post("/api/admin/printers", auth=AUTH, json={"name": "Grill", "host": "", "monitor_only": True})
    assert r.status_code == 200, r.text
    gid = r.json()["id"]
    p = next(x for x in client.get("/api/admin/printers", auth=AUTH).json() if x["id"] == gid)
    assert p["monitor_only"] == 1 and p["host"] == ""
    assert client.get(f"/api/admin/printers/{gid}/status", auth=AUTH).status_code == 409
    assert "Grill" not in [x["name"] for x in client.get("/api/status", auth=AUTH).json().get("printers", [])]
    kds._seen_written.clear()
    client.get(f"/api/kds?station={gid}&ansicht=abholen", auth=AUTH)
    assert not kds.monitor_alive(main.rt.store, gid)
    client.get(f"/api/kds?station={gid}", auth=AUTH)                 # R29: Verwaltung sieht kurz hin – kein Monitor
    assert not kds.monitor_alive(main.rt.store, gid)
    pi = TestClient(client.app, client=("127.0.0.1", 50000))
    pi.get(f"/api/kds?station={gid}", auth=AUTH)                       # am Pi, aber angemeldet: Verwaltung
    assert not kds.monitor_alive(main.rt.store, gid)
    pi.get(f"/api/kds?station={gid}")                                  # Bildschirm am Pi: Monitor offen
    assert kds.monitor_alive(main.rt.store, gid)
    pr = _printers(client)
    assert client.put(f"/api/admin/printers/{gid}", auth=AUTH, json={"name": "Grill", "host": "", "monitor_only": False,
                                                                       "fail_target": pr["Küche"]}).status_code == 422


def test_t65_ready_for_handheld(client, shop):  # noqa: F811
    """E11: «Fertig» an einer Station mit «Meldung ans Handheld» -> das bestellende Handheld bekommt «Tisch 7 fertig»."""
    from app import kds, main
    pr = _printers(client)
    kitchen, bar = pr["Küche"], pr["Getränkeausgabe"]
    o1, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}, {"product_id": shop["Bier 5dl"], "qty": 1}], table="7")
    main.rt.store.execute("UPDATE orders SET device_cert='XCover 7' WHERE id=?", (o1,))
    for st in (kitchen, bar):
        assert client.post("/api/kds/done", auth=AUTH, json={"order_id": o1, "station": st}).status_code == 200
    assert kds.ready_for(main.rt.store, "XCover 7") == []                              # Standard: aus
    assert client.put(f"/api/admin/kds/{kitchen}", auth=AUTH, json={"warn": 10, "late": 20, "notify": True}).json()["notify"]
    got = kds.ready_for(main.rt.store, "XCover 7")
    assert got == [{"id": f"{o1}:{kitchen}", "table": "7", "pickup": None, "counter": False, "station": "Küche"}]   # nur Küche
    assert kds.ready_for(main.rt.store, "XCover 8") == [] and kds.ready_for(main.rt.store, None) == []
    assert client.get("/api/phone/status").json()["ready"] == []                       # ohne Zertifikat: nichts
