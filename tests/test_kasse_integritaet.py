"""Kassierpreis und -zeit laut Handy, gleiche Bestellnummer mit anderem Inhalt.

Wartet eine Bestellung offline, während ein Preis geändert wird, bucht der Server den neuen Preis – kassiert wurde der
alte. Die Abweichung steht im Protokoll, in der Bestellung und im Tagesabschluss (damit die Kasse erklärbar bleibt).
"""
from __future__ import annotations

import time
import uuid

from tests.test_api import AUTH, setup_shop
from tests.test_ledger import _pids


def _post(c, body):
    return c.post("/api/orders", json=body)


def test_price_changed_while_waiting_shows_in_closing(client):
    setup_shop(client)
    shop = _pids(client)
    cu = str(uuid.uuid4())
    at = int(time.time() * 1000) - 10 * 60000                                  # vor 10 Minuten am Handy kassiert
    body = {"client_uuid": cu, "table": "5", "lines": [{"product_id": shop["Bier 5dl"], "qty": 2}],
            "client_total": 1200, "client_at": at}                             # Handy kannte noch 6.00
    r = _post(client, body)
    assert r.status_code == 200, r.text
    assert r.json()["total_cents"] == 1300                                     # gebucht: Preis des Servers
    oid = r.json()["order_id"]
    # gleiche Preise: keine Abweichung
    ok = {"client_uuid": str(uuid.uuid4()), "table": "6", "lines": [{"product_id": shop["Mineral"], "qty": 1}],
          "client_total": 400, "client_at": int(time.time() * 1000)}
    assert _post(client, ok).status_code == 200
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["price_diff"] == {"count": 1, "cents": 100, "list": [{"order": oid, "booked": 1300, "at_phone": 1200}]}
    log = client.get("/api/admin/audit?q=price_diff", auth=AUTH).json()["entries"]
    assert len(log) == 1 and log[0]["details"]["at_phone"] == 1200
    d = client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()
    assert d["client_total"] == 1200 and d["client_at"] and d["client_at"] < d["created_at"]
    # steht auch im gespeicherten Abschluss (und im PDF)
    r = client.post("/api/admin/closings", auth=AUTH, json={"float_cents": 0, "counted_cents": 1600})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    assert client.get(f"/api/admin/closings/{cid}/pdf", auth=AUTH).status_code == 200


def test_older_app_without_client_total_is_fine(client):
    setup_shop(client)
    shop = _pids(client)
    r = _post(client, {"client_uuid": str(uuid.uuid4()), "table": "5",
                       "lines": [{"product_id": shop["Mineral"], "qty": 1}]})
    assert r.status_code == 200
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["price_diff"]["count"] == 0


def test_same_uuid_other_content_is_rejected(client):
    setup_shop(client)
    shop = _pids(client)
    cu = str(uuid.uuid4())
    body = {"client_uuid": cu, "table": "5", "lines": [{"product_id": shop["Mineral"], "qty": 1}], "payment": "cash"}
    first = _post(client, body)
    assert first.status_code == 200
    again = _post(client, {**body, "payment": "card"})                         # Zahlart unterwegs geändert: dieselbe
    assert again.status_code == 200 and again.json()["duplicate"] and again.json()["order_id"] == first.json()["order_id"]
    other = _post(client, {**body, "lines": [{"product_id": shop["Mineral"], "qty": 2}]})
    assert other.status_code == 422
    assert client.get("/api/admin/audit?q=order_rejected", auth=AUTH).json()["entries"]


def test_options_checked_but_not_rejected(client):
    """Optionen prüft der Server gegen das Produkt: fehlt eine Pflichtauswahl oder gibt es eine Auswahl nicht (mehr),
    geht die Bestellung trotzdem durch (Offline-Puffer), das Handy bekommt einen Hinweis, das Protokoll einen Eintrag."""
    setup_shop(client)
    prods = {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    kaffee = client.post("/api/admin/products", auth=AUTH, json={
        "name": "Kaffee", "price_cents": 350, "category_id": prods["Bier 5dl"]["category_id"],
        "printer_id": prods["Bier 5dl"]["printer_id"]}).json()["id"]
    client.put(f"/api/admin/products/{kaffee}/options", auth=AUTH, json={"groups": [
        {"name": "Zucker", "choices": ["ohne", "1 Zucker"], "required": True},
        {"name": "Milch", "choices": ["ohne", "Hafer"]}]})
    good = {"client_uuid": str(uuid.uuid4()), "table": "5",
            "lines": [{"product_id": kaffee, "qty": 1, "options": ["Zucker: ohne", "Milch: Hafer"]}]}
    r = _post(client, good)
    assert r.status_code == 200 and r.json()["warnings"] == []
    bad = {"client_uuid": str(uuid.uuid4()), "table": "5",
           "lines": [{"product_id": kaffee, "qty": 1, "options": ["Milch: Hafer", "3 Zucker"]}]}
    r = _post(client, bad)
    assert r.status_code == 200, r.text
    w = " ".join(r.json()["warnings"])
    assert "Zucker" in w and "3 Zucker" in w
    log = client.get("/api/admin/audit?q=order_options", auth=AUTH).json()["entries"]
    assert len(log) == 1 and len(log[0]["details"]["problems"]) == 2


def test_security_warnings_for_open_phone_port_and_plain_raft(monkeypatch):
    from app import core
    monkeypatch.setattr(core.Config, "phone_certs", True)
    monkeypatch.setattr(core.Config, "phone_certs_problem", "")
    monkeypatch.setattr(core.Config, "peers", [])
    monkeypatch.setattr(core.Config, "raft_tls", False)
    w = core.security_warnings()
    assert "phone_certs_off" not in w and "raft_tls_off" not in w             # Einzelbetrieb, Zertifikate an
    monkeypatch.setattr(core.Config, "phone_certs", False)
    monkeypatch.setattr(core.Config, "peers", ["https://192.168.55.11", "https://192.168.55.12"])
    w = core.security_warnings()
    assert "phone_certs_off" in w and "raft_tls_off" in w
    monkeypatch.setattr(core.Config, "raft_tls", True)
    assert "raft_tls_off" not in core.security_warnings()


def test_stats_follow_new_orders_and_stornos(client):
    """Die Saison-Kennzahlen werden nur bei einer neuen Bestellung oder einem Storno neu gerechnet – aber dann sofort."""
    from tests.test_ledger import _order, _storno
    setup_shop(client)
    shop = _pids(client)
    s0 = client.get("/api/admin/stats", auth=AUTH).json()
    oid, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 2}])
    s1 = client.get("/api/admin/stats", auth=AUTH).json()
    assert s1["orders"] == s0["orders"] + 1 and s1["total_cents"] == s0["total_cents"] + 800
    assert _storno(client, oid, {1: 1}).status_code == 200
    s2 = client.get("/api/admin/stats", auth=AUTH).json()
    assert s2["total_cents"] == s1["total_cents"] - 400 and s2["open_orders"] == s1["open_orders"]
    assert client.post("/api/admin/closings", auth=AUTH, json={"float_cents": 0}).status_code == 200
    assert client.post("/api/admin/reset-orders?confirm=JA", auth=AUTH).status_code == 200
    s3 = client.get("/api/admin/stats", auth=AUTH).json()                      # alles gelöscht: sofort 0
    assert s3["orders"] == 0 and s3["total_cents"] == 0


def test_ambiguous_option_counts_for_no_group(client):
    """«ohne» bei Zucker UND Milch, ohne Gruppennamen geschickt: zählt für keine Pflichtgruppe, Hinweis «mehrdeutig»."""
    setup_shop(client)
    prods = {p["name"]: p for p in client.get("/api/admin/products", auth=AUTH).json()}
    tee = client.post("/api/admin/products", auth=AUTH, json={
        "name": "Tee", "price_cents": 300, "category_id": prods["Bier 5dl"]["category_id"],
        "printer_id": prods["Bier 5dl"]["printer_id"]}).json()["id"]
    client.put(f"/api/admin/products/{tee}/options", auth=AUTH, json={"groups": [
        {"name": "Zucker", "choices": ["ohne", "1 Zucker"], "required": True},
        {"name": "Milch", "choices": ["ohne", "Hafer"], "required": True}]})
    r = _post(client, {"client_uuid": str(uuid.uuid4()), "table": "5",
                       "lines": [{"product_id": tee, "qty": 1, "options": ["ohne"]}]})
    assert r.status_code == 200, r.text
    w = r.json()["warnings"]
    assert any("mehreren" in x for x in w) and sum("fehlt" in x for x in w) == 2
    r = _post(client, {"client_uuid": str(uuid.uuid4()), "table": "5",
                       "lines": [{"product_id": tee, "qty": 1, "options": ["Zucker: ohne", "Milch: Hafer"]}]})
    assert r.json()["warnings"] == []


def test_request_hash_folds_tables_like_the_lookup():
    """Tisch im Prüfwert wie COLLATE NOCASE: Gross/klein bei A–Z gleich, «Straße» und «Strasse» verschieden."""
    from app.orders import request_hash
    lines = {(1, (), "", ""): 2}
    h = lambda tbl: request_hash(tbl, lines, test=False, no_print=False)  # noqa: E731
    assert h("Bar A") == h("bar a")
    assert h("Straße") != h("Strasse")


def test_legacy_options_with_unnamed_group():
    """Ältere App: «ohne» zweimal, eine der Gruppen ohne Namen – label_choices macht daraus «ohne» und «Milch: ohne»;
    das ist eine Auswahl pro Gruppe, nicht mehrdeutig. Ein einzelnes «ohne» bei zwei offenen Gruppen bleibt es."""
    from app.options import check_choices
    unnamed = {"groups": [{"name": "", "choices": ["ohne", "viel"], "required": True},
                          {"name": "Milch", "choices": ["ohne", "Hafer"], "required": True}]}
    assert check_choices(unnamed, ["ohne", "Milch: ohne"]) == ([], [], [])
    assert check_choices(unnamed, ["ohne", "Hafer"]) == check_choices(unnamed, ["Hafer", "ohne"]) == ([], [], [])
    two = {"groups": [{"name": "Zucker", "choices": ["ohne"], "required": True},
                      {"name": "Milch", "choices": ["ohne"], "required": True}]}
    assert check_choices(two, ["ohne"]) == ([], ["Zucker", "Milch"], ["ohne"])
    assert check_choices(two, ["Zucker: ohne", "ohne"]) == ([], [], [])


def test_wrong_phone_clock_does_not_block_the_order(client):
    """Zeit am Handy ist nur Information: eine falsche Uhr (2000-01-01) lehnt die Bestellung nicht ab."""
    setup_shop(client)
    shop = _pids(client)
    r = _post(client, {"client_uuid": str(uuid.uuid4()), "table": "5", "client_at": 946684800000,
                       "lines": [{"product_id": shop["Mineral"], "qty": 1}]})
    assert r.status_code == 200, r.text
    d = client.get(f"/api/admin/orders/{r.json()['order_id']}", auth=AUTH).json()
    assert d["client_at"] is None


def test_legacy_options_two_unnamed_groups():
    """Zwei Gruppen ohne Namen, ältere App schickt «ohne» zweimal: eine Auswahl pro Gruppe; einmal «ohne»: mehrdeutig."""
    from app.options import check_choices
    two = {"groups": [{"name": "", "choices": ["ohne", "a"], "required": True},
                      {"name": "", "choices": ["ohne", "b"], "required": True}]}
    assert check_choices(two, ["ohne", "ohne"]) == ([], [], [])
    assert check_choices(two, ["ohne"])[2] == ["ohne"]


def test_phone_certs_only_on_with_1(tmp_path):
    """Wie app/serve.py: Gerätezertifikate nur bei PHONE_CERTS=1 – «no», «true», «off» heissen aus (Warnung)."""
    import os
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for val, on in (("1", True), ("0", False), ("no", False), ("true", False)):
        env = {**os.environ, "FESTPOS_PHONE_CERTS": val, "FESTPOS_DB": f"sqlite://{tmp_path}/x.db"}
        out = subprocess.run([sys.executable, "-c", "from app import core; print(core.Config.phone_certs)"],
                             cwd=root, env=env, capture_output=True, text=True, timeout=60)
        assert out.stdout.strip() == str(on), (val, out.stdout, out.stderr[-300:])
