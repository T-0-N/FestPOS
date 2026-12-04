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
    assert k["tickets"][0]["items"] == [{"qty": 1, "name": "Bratwurst", "options": None, "note": None, "delivery": None}]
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
