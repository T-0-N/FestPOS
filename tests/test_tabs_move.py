"""Offenen Tisch wechseln und zusammenlegen (app/tabs.py move): Zahlungen, Quittungen und Prüfsummen bleiben gültig,
Rechte an beiden Tischen, Wettläufe im Schreibbefehl, Bon für die Stationen, Anzeige folgt dem Tisch."""
from __future__ import annotations

import json
import uuid

import pytest

from tests.test_api import AUTH, setup_shop
from tests.test_tabs import H, _order, _pay, _reset, _tabs, srv  # noqa: F401 – srv = Fixture
from tests.test_tabs_t40 import _between


@pytest.fixture
def shop(client):
    setup_shop(client)
    client.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "any"})
    yield client


def _new(table: str, *lines: tuple[str, int], test: bool = False):
    from app import core
    from app.orders import create_order
    st = core.rt.store
    return create_order(st, client_uuid=str(uuid.uuid4()), table_label=table, test=test, lines=[
        {"product_id": st.scalar("SELECT id FROM products WHERE name=?", (n,)), "qty": q} for n, q in lines or (("Bier 5dl", 2),)])


def _tab(table: str) -> int:
    from app import core
    return core.rt.store.scalar("SELECT id FROM tabs WHERE table_label=? AND closed_at IS NULL", (table,))


def _digests_ok(st) -> bool:
    from app import ledger_base as lb
    for o in st.query("SELECT * FROM orders"):
        if lb.order_digest(o, st.query("SELECT * FROM order_items WHERE order_id=?", (o["id"],))) != o["digest"]:
            return False
    return True


def test_move_to_free_table_keeps_everything(shop):
    from app import core, kds, tabs
    from app.print_service import job_label, list_jobs, load_printers, render_job
    st = core.rt.store
    o = _new("12", ("Bier 5dl", 2), ("Bratwurst", 1))
    tid = _tab("12")
    tabs.pay(st, tab_id=tid, key="mv-pay-00001", amount=650, payment="cash", part=1, items={"1": 1})
    res = tabs.move(st, tab_id=tid, table="18", by="device:X")
    assert res["tab"] == tid and len(res["printers"]) == 2                      # Bar und Küche
    d = tabs.detail(st, tid)
    assert (d["table"], d["paid"], d["net"], d["orders"]) == ("18", 650, 2100, 1)
    assert st.scalar("SELECT table_label FROM orders") == "12" and _digests_ok(st)   # Bestellung unverändert
    # Monitor, Druckaufträge, Bestellliste, Verlauf am Handheld: neuer Tisch
    kitchen = st.scalar("SELECT id FROM printers WHERE name='Küche'")
    assert kds.board(st, kitchen)["tickets"][0]["table"] == "18"
    assert {j["table_label"] for j in list_jobs(st)} == {"18"}
    assert [x["table_label"] for x in shop.get("/api/admin/orders?q=18", auth=AUTH).json()["orders"]] == ["18"]
    assert shop.get("/api/admin/orders?q=12", auth=AUTH).json()["orders"] == []
    assert shop.get(f"/api/admin/orders/{o.order_id}", auth=AUTH).json()["table_label"] == "18"
    uid = st.scalar("SELECT client_uuid FROM orders")
    assert shop.post("/api/orders/status", json={"uuids": [uid]}).json()["tables"] == {uid: "18"}
    # Bon: von wo nach wo, welche Bestellung
    job = st.query_one("SELECT * FROM print_jobs WHERE kind='move' AND station_id=?", (kitchen,))
    assert json.loads(job["note"]) == {"from": "12", "to": "18", "orders": [o.order_id]}
    raw = render_job(st, job, load_printers(st))
    assert b"TISCH 18" in raw and b"Bisher: Tisch 12" in raw and f"#{o.order_id:04d}".encode() in raw
    assert "12 → 18" in job_label(next(j for j in list_jobs(st) if j["kind"] == "move"))
    # nochmals (Antwort verloren): nichts Neues; am alten Tisch beginnt ein neuer
    assert tabs.move(st, tab_id=tid, table="18", by="device:X")["printers"] == []
    assert st.scalar("SELECT COUNT(*) FROM audit_log WHERE action='tab_move'") == 1
    _new("12")
    assert _tab("12") != tid


def test_move_bon_only_where_needed(shop):
    from app import core, tabs
    st = core.rt.store
    o = _new("3", ("Bier 5dl", 1), ("Bratwurst", 1))
    kitchen = st.scalar("SELECT id FROM printers WHERE name='Küche'")
    bar = st.scalar("SELECT id FROM printers WHERE name='Getränkeausgabe'")
    assert shop.post("/api/kds/done", auth=AUTH, json={"order_id": o.order_id, "station": kitchen}).status_code == 200
    assert tabs.move(st, tab_id=_tab("3"), table="4", by="x")["printers"] == [bar]       # Küche ist fertig
    st.execute("UPDATE orders SET created_at='2020-01-01T10:00:00'")
    assert tabs.move(st, tab_id=_tab("4"), table="5", by="x")["printers"] == []          # längst serviert
    _new("5")
    shop.put("/api/admin/settings", auth=AUTH, json={"tab_move_bon": False})
    assert tabs.move(st, tab_id=_tab("5"), table="6", by="x")["printers"] == []          # ausgeschaltet
    assert st.scalar("SELECT COUNT(*) FROM print_jobs WHERE kind='move'") == 1


def test_merge_moves_orders_and_payments_and_keeps_item_numbers(shop):
    from app import core, tabs
    st = core.rt.store
    _new("12", ("Bratwurst", 2), ("Bier 5dl", 1))                               # A zuerst: ältere Bestellnummer
    _new("15", ("Mineral", 2), ("Bier 5dl", 2))
    a, b = _tab("12"), _tab("15")
    num = {t: {i["name"]: str(i["id"]) for i in tabs.detail(st, t)["items"]} for t in (a, b)}
    tabs.pay(st, tab_id=a, key="mg-pay-00001", amount=800, payment="card", part=1, items={num[a]["Bratwurst"]: 1})
    tabs.pay(st, tab_id=b, key="mg-pay-00002", amount=400, payment="cash", part=1, items={num[b]["Mineral"]: 1})
    with pytest.raises(tabs.TabError) as e:
        tabs.move(st, tab_id=a, table="15", by="x")                             # nie ohne Bestätigung
    assert e.value.status == 409
    assert tabs.move(st, tab_id=a, table="15", by="x", merge=b)["tab"] == b
    d = tabs.detail(st, b)
    after = {i["name"]: i for i in d["items"]}
    assert {n: str(after[n]["id"]) for n in num[b]} == num[b]                    # Nummern von 15 bleiben
    assert after["Bier 5dl"]["qty"] == 3 and after["Bratwurst"]["qty"] == 2
    paid = {p["key"]: p["items"] for p in d["payments"]}
    assert paid == {"mg-pay-00001": {str(after["Bratwurst"]["id"]): 1}, "mg-pay-00002": {num[b]["Mineral"]: 1}}
    assert (d["net"], d["paid"]) == (2250 + 2100, 1200)
    x = st.query_one("SELECT close_reason, open_key FROM tabs WHERE id=?", (a,))
    assert x == {"close_reason": "merged", "open_key": None} and _digests_ok(st)
    assert tabs.move(st, tab_id=a, table="15", by="x", merge=b) == {"tab": b, "printers": []}      # Wiederholung
    # spätere Bestellung und nochmals zusammenlegen: Nummern bleiben auch dann
    _new("15", ("Bratwurst", 1))
    _new("9", ("Mineral", 1))
    before = {(i["name"], i["price"]): i["id"] for i in tabs.detail(st, b)["items"]}
    tabs.move(st, tab_id=_tab("9"), table="15", by="x", merge=b)
    assert {(i["name"], i["price"]): i["id"] for i in tabs.detail(st, b)["items"]} == before
    # abrechnen und Tagesabschluss: Zahlarten stimmen
    rest = tabs.detail(st, b)["open"]
    tabs.pay(st, tab_id=b, key="mg-pay-00003", amount=rest, payment="cash")
    tabs.close(st, tab_id=b, by="x")
    s = shop.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"]["card"] == 800 and s["by_payment"]["cash"] == rest + 400
    assert shop.post("/api/admin/closings", auth=AUTH, json={}).status_code == 200


def test_merge_twice_keeps_individually_paid_items(shop):
    """Reihenfolge am Tisch weicht von den Bestellnummern ab (ältere Bestellung dazugelegt), danach nochmals zusammenlegen."""
    from app import core, tabs
    st = core.rt.store
    for table, name in (("1", "Mineral"), ("2", "Bier 5dl"), ("3", "Bratwurst")):
        _new(table, (name, 1))
    a, b, c = _tab("1"), _tab("2"), _tab("3")
    tabs.move(st, tab_id=a, table="2", by="x", merge=b)
    assert [i["name"] for i in tabs.detail(st, b)["items"]] == ["Bier 5dl", "Mineral"]
    tabs.pay(st, tab_id=b, key="tw-pay-00001", amount=650, payment="cash", part=1, items={"1": 1})      # Bier
    with pytest.raises(tabs.TabError):
        tabs.move(st, tab_id=a, table="3", by="x", merge=c)                     # a liegt bei b, nicht bei c
    tabs.move(st, tab_id=b, table="3", by="x", merge=c)
    d = tabs.detail(st, c)
    assert [i["name"] for i in d["items"]] == ["Bratwurst", "Bier 5dl", "Mineral"]
    assert d["payments"][0]["items"] == {"2": 1}                                # immer noch das Bier


def test_merge_refused_when_something_changed(shop, monkeypatch):
    from app import core, tabs
    st = core.rt.store
    _new("1")
    _new("2")
    a, b = _tab("1"), _tab("2")
    _between(monkeypatch, st, lambda: tabs.pay(st, tab_id=a, key="rc-pay-00001", amount=650, payment="cash"))
    with pytest.raises(tabs.TabError) as e:
        tabs.move(st, tab_id=a, table="2", by="x", merge=b)
    assert e.value.status == 409
    assert tabs.detail(st, a)["paid"] == 650 and tabs.detail(st, a)["orders"] == 1 and tabs.detail(st, b)["orders"] == 1
    assert st.scalar("SELECT COUNT(*) FROM audit_log WHERE action='tab_merge'") == 0
    assert st.scalar("SELECT COUNT(*) FROM print_jobs WHERE kind='move'") == 0


def test_move_refused_when_target_opened_meanwhile(shop, monkeypatch):
    from app import core, tabs
    st = core.rt.store
    _new("1")
    a = _tab("1")
    _between(monkeypatch, st, lambda: _new("2"))
    with pytest.raises(tabs.TabError) as e:
        tabs.move(st, tab_id=a, table="2", by="x")
    assert e.value.status == 409 and tabs.detail(st, a)["table"] == "1"
    assert st.scalar("SELECT COUNT(*) FROM print_jobs WHERE kind='move'") == 0


def test_merge_refused_with_receipt_or_card_payment(shop):
    from app import core, tabs
    from app.receipts import tab_key
    st = core.rt.store
    _new("1")
    _new("2")
    a, b = _tab("1"), _tab("2")
    st.execute("INSERT INTO receipts(no, request_id, order_id, order_uuid, lines, total_cents, data, created_at) VALUES "
               "(1,'rq-mv-1',1,?,'[]',0,'{}','2026-01-01T10:00:00')", (tab_key(st.query_one("SELECT * FROM tabs WHERE id=?", (a,))),))
    with pytest.raises(tabs.TabError) as e:
        tabs.move(st, tab_id=a, table="2", by="x", merge=b)
    assert e.value.status == 409 and "Quittung" in str(e.value)
    assert tabs.move(st, tab_id=a, table="7", by="x")["tab"] == a                # an einen freien Tisch geht es
    assert tabs.move(st, tab_id=b, table="7", by="x", merge=a)["tab"] == a       # und umgekehrt auch


@pytest.mark.parametrize("share", [None, {"person": 1, "persons": 2, "amount": 650}])
def test_receipt_refused_when_table_was_merged_in_between(shop, monkeypatch, share):
    """Quittung und Zusammenlegen im selben Moment: keine Quittung am leeren Tisch, am neuen Tisch geht es normal weiter."""
    from app import core, receipts, tabs
    st = core.rt.store
    shop.put("/api/admin/settings", auth=AUTH, json={"receipt_printer_id": st.scalar("SELECT id FROM printers ORDER BY id")})
    _new("1")
    _new("2")
    a, b = _tab("1"), _tab("2")

    def issue(tab, rid):
        return receipts.issue(st, tab_id=tab, request_id=rid, by_device="X", share=share)
    with monkeypatch.context() as m:
        _between(m, st, lambda: tabs.move(st, tab_id=a, table="2", by="x", merge=b))
        with pytest.raises(receipts.ReceiptError) as e:
            issue(a, "rq-race-0001")
    assert e.value.status == 409
    assert st.scalar("SELECT merged_into FROM tabs WHERE id=?", (a,)) == b
    for sql in ("SELECT COUNT(*) FROM receipts", "SELECT COUNT(*) FROM print_jobs WHERE kind='receipt'",
                "SELECT COUNT(*) FROM audit_log WHERE action='receipt'"):
        assert st.scalar(sql) == 0, sql                                         # nichts gespeichert, nichts gedruckt
    issue(b, "rq-race-0002")
    assert st.scalar("SELECT total_cents FROM receipts") == (650 if share else 2600)
    assert st.scalar("SELECT COUNT(*) FROM print_jobs WHERE kind='receipt'") == 1
    assert st.scalar("SELECT COUNT(*) FROM audit_log WHERE action='receipt'") == 1


def test_rights_strict_tables_and_practice(srv):  # noqa: F811
    c = srv
    _reset(c, "open", "own")
    c.put("/api/admin/settings", auth=AUTH, json={"test_enabled": True, "test_pin_required": False})
    _order(c, "12", "XCover 1", [("Bier 5dl", 1)])
    _order(c, "13", "XCover 2", [("Mineral", 1)])
    _order(c, "14", "XCover 1", [("Mineral", 1)], test=True)                     # Übung: zählt für echte Tische nicht
    t = {x["table"]: x["id"] for x in _tabs(c)}

    def mv(tab, who, **body):
        return c.post(f"/api/tabs/{tab}/move", headers=H(who), json=body)
    assert mv(t["12"], "XCover 2", table="16").status_code == 403                # nicht mein Tisch
    assert mv(t["12"], "XCover 1", table="13", merge=t["13"]).status_code == 403   # Ziel gehört jemand anderem
    assert mv(t["12"], "XCover 1", table="13").status_code == 409
    assert mv(99999, "XCover 1", table="16").status_code == 404
    c.put("/api/admin/settings", auth=AUTH, json={"tables_mode": "strict"})
    try:
        assert mv(t["12"], "XCover 1", table="77").status_code in (400, 422)
    finally:
        c.put("/api/admin/settings", auth=AUTH, json={"tables_mode": "free"})
    r = mv(t["12"], "XCover 1", table="14")
    assert r.status_code == 200 and r.json()["table"] == "14"
    assert _pay(c, t["12"], "XCover 1", 650).status_code == 200


@pytest.mark.parametrize("share", [None, {"person": 1, "persons": 2, "amount": 500}])
def test_move_and_merge_sql_on_sqlite_and_rqlite(store, monkeypatch, share):
    """Alle Befehle auf beiden Datenbanken (changes() nach UPDATE, RETURNING, Rang der Bestellungen)."""
    from app import receipts, tabs
    from app.store import now_iso
    ts = now_iso()
    store.execute("INSERT INTO printers(id, name, host) VALUES (1, 'Bar', '127.0.0.1')")
    for n, table in enumerate(("1", "2"), 1):
        store.batch([("INSERT INTO tabs(id, table_label, open_key, uuid, owner, owner_name, opened_at, test) VALUES (?,?,?,?,'d','D',?,0)",
                      (n, table, tabs.open_key(table, False), f"u{n}", ts)),
                     ("INSERT INTO orders(id, client_uuid, table_label, total_cents, created_at, tab_id) VALUES (?,?,?,500,?,?)",
                      (n, f"mv-{n}", table, ts, n)),
                     ("INSERT INTO order_items(order_id, line_no, name, price_cents, qty, printer_id) VALUES (?,1,?,500,1,1)", (n, f"P{n}")),
                     ("INSERT INTO print_jobs(order_id, station_id, printer_id, kind, created_at) VALUES (?,1,1,'table',?)", (n, ts))],
                    transaction=True)
    tabs.pay(store, tab_id=1, key="sql-pay-0001", amount=500, payment="cash", part=1, items={"1": 1})
    assert tabs.move(store, tab_id=1, table="3", by="x") == {"tab": 1, "printers": [1]}
    store.execute("INSERT OR REPLACE INTO settings(key, value) VALUES ('receipt_printer_id', '1')")
    with monkeypatch.context() as m:
        _between(m, store, lambda: tabs.move(store, tab_id=1, table="2", by="x", merge=2))
        with pytest.raises(receipts.ReceiptError):
            receipts.issue(store, tab_id=1, request_id="rq-sql-0001", by_device="X", share=share)
    assert store.scalar("SELECT COUNT(*) FROM receipts") + store.scalar(
        "SELECT COUNT(*) FROM print_jobs WHERE kind='receipt'") + store.scalar(
        "SELECT COUNT(*) FROM audit_log WHERE action='receipt'") == 0
    receipts.issue(store, tab_id=2, request_id="rq-sql-0002", by_device="X", share=share)
    assert store.scalar("SELECT total_cents FROM receipts") == (500 if share else 1000)
    assert store.scalar("SELECT COUNT(*) FROM print_jobs WHERE kind='receipt'") == 1
    d = tabs.detail(store, 2)
    assert [i["name"] for i in d["items"]] == ["P2", "P1"] and d["payments"][0]["items"] == {"2": 1} and d["orders"] == 2
    assert store.scalar("SELECT COUNT(*) FROM audit_log WHERE action IN ('tab_move','tab_merge')") == 2
