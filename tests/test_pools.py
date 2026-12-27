"""Gemeinsamer Vorrat, Vorschau «reicht bis» und «Ware noch da» beim Storno (app/pools.py)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest

from tests.test_api import AUTH, setup_shop


@pytest.fixture
def shop(client, monkeypatch):
    from app import pools
    setup_shop(client)
    client.post("/api/admin/products", auth=AUTH, json={"name": "Bier 3dl", "price_cents": 450})
    monkeypatch.setattr(pools, "RATES_TTL", 0)            # Verkauf jedes Mal frisch lesen
    return {p["name"]: p["id"] for p in client.get("/api/bootstrap").json()["products"]}


def _order(c, lines, **kw):
    cu = str(uuid.uuid4())
    r = c.post("/api/orders", json={"client_uuid": cu, "table": "5", "device": "XCover 1", "lines": lines, **kw})
    assert r.status_code == 200, r.text
    return r.json()["order_id"], cu


def _fass(c, shop, left=50.0, warn=20.0, refill=50.0):
    r = c.post("/api/admin/pools", auth=AUTH, json={"name": "Bier offen", "unit": "l", "left": left, "warn": warn, "refill": refill})
    assert r.status_code == 200, r.text
    pid = r.json()["id"]
    for name, use in (("Bier 5dl", 0.5), ("Bier 3dl", 0.3)):
        r = c.put(f"/api/admin/products/{shop[name]}/stock", auth=AUTH, json={"pool_id": pid, "pool_use": use, "stock": 7})
        assert r.status_code == 200 and r.json()["stock"] is None and r.json()["pool_use"] == int(use * 1000), r.text
    return pid


def _pool(c):
    return c.get("/api/admin/pools", auth=AUTH).json()["pools"][0]


def _lead(c, monkeypatch):
    from app import devices
    monkeypatch.setattr(devices, "client_cert", lambda request: {"name": "XCover 1", "serial": "abc", "days_left": 900})
    assert c.put("/api/admin/devices/role", auth=AUTH, json={"name": "XCover 1", "role": "lead"}).status_code == 200


def test_two_products_count_from_one_pool_and_never_block(client, shop):
    pid = _fass(client, shop, left=2)
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}, {"product_id": shop["Bier 3dl"], "qty": 2}])
    assert _pool(client)["left"] == 0.9                     # 2 − 0.5 − 2×0.3, ohne Rundungsfehler
    # mehr als drin ist: geht trotzdem durch, der Stand bleibt bei 0 und wird gemeldet
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 4}])
    p = _pool(client)
    assert p["left"] == 0 and p["low"] is True
    low = [x for x in client.get("/api/status", auth=AUTH).json()["stock"]]
    assert low == [{"name": "Bier offen", "soldout": False, "stock": 0, "unit": "l"}]
    from app import status_simple
    assert status_simple._stock_line(low[0]) == "Bier offen: Vorrat laut Zähler leer"
    # von Hand «Ausverkauft» sperrt weiterhin
    client.put(f"/api/admin/products/{shop['Bier 5dl']}/stock", auth=AUTH, json={"soldout": True, "pool_id": pid, "pool_use": 0.5})
    r = client.post("/api/orders", json={"client_uuid": str(uuid.uuid4()), "table": "5", "device": "X",
                                         "lines": [{"product_id": shop["Bier 5dl"], "qty": 1}]})
    assert r.status_code == 422


def test_training_orders_do_not_count(client, shop):
    _fass(client, shop)
    client.put("/api/admin/settings", auth=AUTH, json={"test_enabled": True, "test_pin": "1357"})
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 6}], test=True)
    p = _pool(client)
    assert p["left"] == 50 and "until" not in p and "far" not in p


def test_menu_parts_count_from_pool(client, shop):
    pid = _fass(client, shop)
    client.put("/api/admin/settings", auth=AUTH, json={"menus_enabled": True})
    r = client.put(f"/api/admin/products/{shop['Bratwurst']}/menu", auth=AUTH,
                   json={"parts": [{"pid": shop["Bier 5dl"], "qty": 1}], "choices": []})
    assert r.status_code == 200, r.text
    oid, _ = _order(client, [{"product_id": shop["Bratwurst"], "qty": 2}])
    assert _pool(client)["left"] == 49 and pid
    d = client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()
    menu = next(i for i in d["items"] if i["name"] == "Bratwurst")
    assert menu["counted"] is True                          # das Menü enthält Bier aus dem Vorrat
    # «Ware noch da» am Menü: der Bestandteil zählt mit zurück
    r = client.post(f"/api/admin/orders/{oid}/storno", auth=AUTH, json={
        "client_uuid": str(uuid.uuid4()), "reason": "wrong", "lines": [{"line_no": menu["line_no"], "qty": 1, "back": True}]})
    assert r.status_code == 200, r.text
    assert _pool(client)["left"] == 49.5


def test_fill_counts_once_and_correct_by_hand(client, shop, monkeypatch):
    pid = _fass(client, shop, left=4.2)
    body = {"key": str(uuid.uuid4()), "add": 50}
    assert client.post(f"/api/phone/pools/{pid}/fill", json=body).status_code == 403          # ohne Rolle
    _lead(client, monkeypatch)
    for _ in range(2):                                     # Antwort ging verloren, nochmals gesendet
        r = client.post(f"/api/phone/pools/{pid}/fill", json=body)
        assert r.status_code == 200 and r.json()["more"]["pools"][0]["left"] == 54.2
    r = client.post(f"/api/phone/pools/{pid}/left", json={"left": 47.5})
    assert r.json()["more"]["pools"][0]["left"] == 47.5
    assert client.post(f"/api/admin/pools/{pid}/fill", auth=AUTH, json={"key": str(uuid.uuid4()), "add": 1.5}).status_code == 200
    assert _pool(client)["left"] == 49
    acts = [e["action"] for e in client.get("/api/admin/audit?q=Bier offen", auth=AUTH).json()["entries"]]
    assert acts.count("pool_fill") == 2 and "pool_set" in acts
    # am Produkt selbst gibt es keine eigene Zahl mehr
    r = client.post(f"/api/phone/products/{shop['Bier 5dl']}/stock", json={"stock": 5})
    assert r.status_code == 409 and "Vorrat" in r.json()["detail"]


def test_edit_keeps_running_count_and_delete_frees_products(client, shop):
    pid = _fass(client, shop)
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    body = {"name": "Fass 1", "unit": "l", "warn": 5, "refill": 30}
    assert client.put(f"/api/admin/pools/{pid}", auth=AUTH, json=body).status_code == 200      # ohne «left»: läuft weiter
    p = _pool(client)
    assert (p["name"], p["left"], p["warn"], p["refill"]) == ("Fass 1", 49, 5, 30)
    assert client.post("/api/admin/pools", auth=AUTH, json={"name": "fass 1", "left": 1}).status_code == 409
    assert client.put("/api/admin/pools/99", auth=AUTH, json=body).status_code == 404
    bad = client.put(f"/api/admin/products/{shop['Mineral']}/stock", auth=AUTH, json={"pool_id": pid})
    assert bad.status_code == 422
    assert client.delete(f"/api/admin/pools/{pid}", auth=AUTH).status_code == 200
    prods = {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    assert prods["Bier 5dl"]["pool_id"] is None and prods["Bier 5dl"]["stock"] is None
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])


def test_storno_returns_goods_only_when_marked(client, shop, monkeypatch):
    _fass(client, shop)
    client.put(f"/api/admin/products/{shop['Bratwurst']}/stock", auth=AUTH, json={"stock": 10, "stock_warn": 2})
    _lead(client, monkeypatch)
    _, cu = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 3}, {"product_id": shop["Bratwurst"], "qty": 3},
                            {"product_id": shop["Mineral"], "qty": 1}])
    items = {i["name"]: i for i in client.get(f"/api/orders/lines?uuid={cu}").json()["items"]}
    assert {n: i["counted"] for n, i in items.items()} == {"Bier 5dl": True, "Bratwurst": True, "Mineral": False}

    def left():
        boot = {p["name"]: p for p in client.get("/api/bootstrap").json()["products"]}
        return _pool(client)["left"], boot["Bratwurst"]["stock"]
    assert left() == (48.5, 7)
    body = {"client_uuid": str(uuid.uuid4()), "order_uuid": cu, "reason": "wrong", "lines": [
        {"line_no": items["Bier 5dl"]["line_no"], "qty": 2, "back": True}, {"line_no": items["Bratwurst"]["line_no"], "qty": 1}]}
    for _ in range(2):                                     # doppelt gesendet: nur einmal
        assert client.post("/api/orders/storno", json=body).status_code == 200
    assert left() == (49.5, 7)
    body = {"client_uuid": str(uuid.uuid4()), "order_uuid": cu, "reason": "wrong",
            "lines": [{"line_no": items["Bratwurst"]["line_no"], "qty": 2, "back": True}]}
    assert client.post("/api/orders/storno", json=body).status_code == 200
    assert left() == (49.5, 9)
    # die zurückgebuchten Stück zählen nicht als Verbrauch
    from app import core, pools
    sold = pools.rates(core.rt.store)
    assert sold[shop["Bier 5dl"]]["qty"] == 1 and sold[shop["Bratwurst"]]["qty"] == 1


def test_storno_at_open_table_returns_goods(client, shop, monkeypatch):
    _fass(client, shop)
    client.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open"})
    _lead(client, monkeypatch)
    for _ in range(2):                                     # zwei Bestellungen am gleichen Tisch
        _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    tab = client.get("/api/tabs").json()["tabs"][0]["id"]
    d = client.get(f"/api/tabs/{tab}").json()
    assert d["items"][0]["counted"] is True and _pool(client)["left"] == 48
    r = client.post(f"/api/tabs/{tab}/storno", json={"client_uuid": str(uuid.uuid4()), "reason": "wrong",
                                                    "lines": [{"id": d["items"][0]["id"], "qty": 3, "back": True}]})
    assert r.status_code == 200, r.text
    assert _pool(client)["left"] == 49.5                    # über beide Bestellungen


def test_forecast_rules():
    from app.pools import forecast, is_low
    now = datetime(2027, 1, 9, 19, 42)
    def sold(q, ago): return {1: {"qty": q, "first": (now - timedelta(minutes=ago)).isoformat()}}  # noqa: E704
    assert forecast(10_000, {1: 500}, sold(4, 60), now) == {}                       # unter 5 Stück
    assert forecast(0, {1: 500}, sold(40, 60), now) == {}                           # leer
    f = forecast(10_000, {1: 500}, sold(20, 60), now)                               # 10 l pro Stunde, noch 10 l
    assert f == {"mins": 60, "until": "20:40"}                                      # 20:42, auf 5 Minuten abgerundet
    assert forecast(10_000, {1: 500}, sold(20, 30), now)["mins"] == 30              # erst seit 30 Minuten: doppeltes Tempo
    assert forecast(10_000, {1: 500}, sold(20, 1), now)["mins"] == 15               # nie mit weniger als 15 Minuten
    assert forecast(1_000, {1: 500}, sold(60, 60), now)["until"] == "19:44"         # nie eine Zeit, die schon vorbei ist
    assert forecast(100_000, {1: 500}, sold(20, 60), now) == {"far": True}          # länger als 6 Stunden
    assert is_low(40_000, 20_000, {"mins": 30}) and not is_low(40_000, 20_000, {"mins": 31})
    assert is_low(20_000, 20_000, {}) and not is_low(5_000, None, {"mins": 5})      # «Warnen ab» leer: nie


def test_warns_thirty_minutes_ahead(client, shop):
    """Noch über «Warnen ab», aber bei diesem Tempo bald leer: Statusanzeige und Übersicht melden mit Uhrzeit."""
    _fass(client, shop, left=12, warn=2)
    client.put(f"/api/admin/products/{shop['Bratwurst']}/stock", auth=AUTH, json={"stock": 26, "stock_warn": 2})
    client.put(f"/api/admin/products/{shop['Mineral']}/stock", auth=AUTH, json={"stock": 26})      # «Warnen ab» leer: nie
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 10}, {"product_id": shop["Bratwurst"], "qty": 10},
                    {"product_id": shop["Mineral"], "qty": 10}])                                   # gilt als 15 Minuten
    low = client.get("/api/status", auth=AUTH).json()["stock"]
    assert [(x["name"], x["stock"]) for x in low] == [("Bratwurst", 16), ("Bier offen", 7)]
    assert all(len(x["until"]) == 5 for x in low)
    assert client.get("/api/admin/stats", auth=AUTH).json()["stock_low"] == low
    more = client.get("/api/phone/status").json()["stock"]["more"]
    assert more["soon"] == [shop["Bratwurst"]] and set(more["until"]) == {str(shop["Bratwurst"]), str(shop["Mineral"])}
    assert more["pools"][0]["low"] is True and more["pools"][0]["until"] == low[1]["until"]
    assert client.get("/api/bootstrap").json()["stock_more"]["pools"][0]["name"] == "Bier offen"
    from app import status_simple
    assert status_simple._stock_line(low[1]) == f"Bier offen: noch 7 l, reicht bis ca. {low[1]['until']}"


def test_later_booked_orders_do_not_speed_up_the_forecast(client, shop):
    """Nachgebucht ohne Bon: zählt vom Vorrat, sagt aber nichts über das Tempo von jetzt."""
    from app import core, pools
    _fass(client, shop)
    client.put("/api/admin/settings", auth=AUTH, json={"nachbuchen": "all"})
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 8}], no_print=True)
    assert _pool(client)["left"] == 46 and pools.rates(core.rt.store) == {}


def test_csv_stock_replaces_pool(client, shop):
    _fass(client, shop)

    def imp(text):
        r = client.post("/api/admin/import/products?commit=true", auth=AUTH, files={"file": ("p.csv", text.encode())})
        assert r.status_code == 200 and r.json()["committed"], r.text
        return {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    assert imp("name;preis;bestand\r\nBier 5dl;6.50;\r\n")["Bier 5dl"]["pool_id"] is not None      # leer: Vorrat bleibt
    p = imp("name;preis;bestand\r\nBier 5dl;6.50;12\r\n")["Bier 5dl"]
    assert p["stock"] == 12 and p["pool_id"] is None


def test_old_database_gets_pool_columns(tmp_path):
    """Update einer bestehenden Datenbank: Spalten kommen dazu, alte Stornos gelten als nicht zurückgebucht."""
    import sqlite3

    from app.store import open_store
    f = tmp_path / "alt.db"
    open_store(f"sqlite://{f}").init_schema()
    c = sqlite3.connect(f)
    c.executescript("ALTER TABLE products DROP COLUMN pool_id; ALTER TABLE products DROP COLUMN pool_use; "
                    "ALTER TABLE cancellation_items DROP COLUMN stock_back; DROP TABLE stock_pools; "
                    "DROP TABLE stock_fills; ALTER TABLE order_items DROP COLUMN stock_from; ALTER TABLE order_items DROP COLUMN stock_use; "
                    "DELETE FROM settings WHERE key='schema_version';")
    c.close()
    s = open_store(f"sqlite://{f}")
    s.init_schema()
    assert s.query("SELECT pool_id, pool_use FROM products") == [] and s.query("SELECT * FROM stock_pools") == []
    assert s.query("SELECT stock_back FROM cancellation_items") == []
    assert s.query("SELECT stock_from, stock_use FROM order_items") == [] and s.query("SELECT * FROM stock_fills") == []


def test_pool_statements_on_store_backends(store, monkeypatch):
    """Bestellen, auffüllen, stornieren und Vorschau mit beiden Datenbanken (auch mit echtem rqlite)."""
    from app import ledger, pools
    from app.orders import create_order
    from tests.test_printing import seed
    monkeypatch.setattr(pools, "RATES_TTL", 0)
    seed(store, 9, 9)
    store.batch([("INSERT INTO stock_pools(id, name, unit, left_milli, warn_milli, created_at) VALUES (1,'Fass','l',3000,1000,'x')", ()),
                 ("UPDATE products SET pool_id=1, pool_use=500 WHERE id=1", ()),
                 ("UPDATE products SET stock=9 WHERE id=3", ())])
    oid = create_order(store, client_uuid=str(uuid.uuid4()), table_label="5", lines=[(1, 5), (3, 2)]).order_id
    p = pools.load(store)[0]
    assert p["left"] == 0.5 and p["low"] and p["mins"] == 3
    fill = pools.FillIn(key="gleiche-nummer", add=50)
    for _ in range(2):
        pools.fill(store, 1, fill, "test")
    assert pools.load(store)[0]["left"] == 50.5
    nos = {r["product_id"]: r["line_no"] for r in store.query("SELECT product_id, line_no FROM order_items WHERE order_id=?", (oid,))}
    ledger.cancel(store, order_id=oid, lines={nos[1]: 2, nos[3]: 1}, reason="wrong", back={nos[1], nos[3]},
                  client_uuid=str(uuid.uuid4()))
    assert pools.load(store)[0]["left"] == 51.5 and store.scalar("SELECT stock FROM products WHERE id=3") == 8
    assert pools.rates(store)[1]["qty"] == 3
    create_order(store, client_uuid=str(uuid.uuid4()), table_label="5", lines=[(1, 200)])
    assert pools.load(store)[0]["left"] == 0


def test_late_retry_of_an_older_refill_counts_once(client, shop):
    """Antwort auf A ging verloren, inzwischen füllt jemand mit B auf, dann kommt A nochmals: nur A + B."""
    pid = _fass(client, shop, left=4.2)
    a, b = ({"key": str(uuid.uuid4()), "add": 50} for _ in range(2))
    for body in (a, b, a, b):
        assert client.post(f"/api/admin/pools/{pid}/fill", auth=AUTH, json=body).status_code == 200
    assert _pool(client)["left"] == 104.2
    acts = [e["action"] for e in client.get("/api/admin/audit?q=Bier offen", auth=AUTH).json()["entries"]]
    assert acts.count("pool_fill") == 2


def _storno(c, oid, name, back=True):
    item = next(i for i in c.get(f"/api/admin/orders/{oid}", auth=AUTH).json()["items"] if i["name"] == name)
    r = c.post(f"/api/admin/orders/{oid}/storno", auth=AUTH, json={
        "client_uuid": str(uuid.uuid4()), "reason": "wrong", "lines": [{"line_no": item["line_no"], "qty": 1, "back": back}]})
    assert r.status_code == 200, r.text
    return item


def test_storno_returns_to_where_the_sale_counted(client, shop):
    """Das Produkt zählt inzwischen anders: zurück geht es dorthin, woraus beim Verkauf gezählt wurde."""
    pid = _fass(client, shop)
    bier, wurst = shop["Bier 5dl"], shop["Bratwurst"]
    client.put(f"/api/admin/products/{wurst}/stock", auth=AUTH, json={"stock": 10})
    oid, _ = _order(client, [{"product_id": bier, "qty": 2}, {"product_id": wurst, "qty": 2}, {"product_id": shop["Mineral"], "qty": 1}])
    client.put(f"/api/admin/products/{bier}/stock", auth=AUTH, json={"stock": 12})                   # Vorrat -> eigene Restmenge
    client.put(f"/api/admin/products/{wurst}/stock", auth=AUTH, json={"pool_id": pid, "pool_use": 1})   # und umgekehrt
    client.put(f"/api/admin/products/{shop['Mineral']}/stock", auth=AUTH, json={"stock": 5})          # beim Verkauf ungezählt
    assert _storno(client, oid, "Bier 5dl")["counted"] is True
    assert _storno(client, oid, "Bratwurst")["counted"] is False                                    # Restmenge gibt es nicht mehr
    assert _storno(client, oid, "Mineral")["counted"] is False
    prods = {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    assert _pool(client)["left"] == 49.5 and prods["Bier 5dl"]["stock"] == 12 and prods["Mineral"]["stock"] == 5
    # Vorrat gelöscht und ein neuer angelegt: der neue bekommt nichts davon
    client.delete(f"/api/admin/pools/{pid}", auth=AUTH)
    client.post("/api/admin/pools", auth=AUTH, json={"name": "Neu", "left": 7})
    assert _storno(client, oid, "Bier 5dl")["counted"] is False
    assert _pool(client)["left"] == 7 and _pool(client)["id"] != pid


def test_phone_stock_loses_against_new_pool_assignment(client, shop, monkeypatch):
    """Zwischen Prüfen und Schreiben teilt die Verwaltung das Produkt einem Vorrat zu: 409, nichts geändert, kein Protokoll."""
    from app import core
    _lead(client, monkeypatch)
    pid = client.post("/api/admin/pools", auth=AUTH, json={"name": "Fass", "left": 50}).json()["id"]
    bier, store = shop["Bier 5dl"], core.rt.store
    real = store.batch

    def admin_first(stmts, transaction=True):
        real([("UPDATE products SET pool_id=?, pool_use=500, stock=NULL WHERE id=?", (pid, bier))])
        return real(stmts, transaction)
    monkeypatch.setattr(store, "batch", admin_first)
    r = client.post(f"/api/phone/products/{bier}/stock", json={"stock": 0})
    monkeypatch.setattr(store, "batch", real)
    assert r.status_code == 409 and "Vorrat" in r.json()["detail"]
    assert store.query_one("SELECT soldout, stock, pool_id FROM products WHERE id=?", (bier,)) == {"soldout": 0, "stock": None, "pool_id": pid}
    assert not store.scalar("SELECT COUNT(*) FROM audit_log WHERE action='product_stock'")
