"""Review 2026-12, Gruppe Server-Prüfungen: R10, R11, R57, R64, R72, R74."""
from __future__ import annotations

import inspect
import re
import typing

from fastapi import UploadFile

from tests.test_ledger import shop  # noqa: F401 – Fixture
from tests.test_selfuse import phone  # noqa: F401 – Fixture


def _takes_upload(fn) -> bool:
    """Auch bei «from __future__ import annotations» (Annotation als Text)."""
    for p in inspect.signature(fn).parameters.values():
        ann = p.annotation
        if ann is UploadFile or UploadFile in typing.get_args(ann) or (isinstance(ann, str) and "UploadFile" in ann):
            return True
    return False


def _routes(routes, prefix=""):
    """Alle Endpunkte, auch aus eingebundenen Routern (FastAPI legt sie verschachtelt ab)."""
    for r in routes:
        sub = getattr(r, "original_router", None)
        if sub is not None:
            yield from _routes(sub.routes, prefix + (r.include_context.prefix or ""))
        elif getattr(r, "endpoint", None) is not None:
            yield prefix + r.path, r.endpoint


def test_every_upload_route_has_its_own_body_limit(client):
    """R57: Für jede Route mit Datei-Upload steht eine eigene Grenze in BODY_LIMITS (sonst gilt 1 MB)."""
    from app import core
    missing, found = [], []
    for route, fn in _routes(client.app.routes):
        if not _takes_upload(fn):
            continue
        found.append(route)
        if core.body_limit(re.sub(r"\{[^}]+\}", "1", route)) == core.DEFAULT_BODY_LIMIT:
            missing.append(route)
    assert len(found) >= 15 and not missing, (found, missing)


def test_body_limit_wildcard_matches_one_path_part():
    from app import core
    assert core.body_limit("/api/admin/tickets/shows/abc/import") == 3 * core.MB
    assert core.body_limit("/api/admin/tickets/shows/abc/seats") == core.DEFAULT_BODY_LIMIT
    assert core.body_limit("/api/admin/tickets/shows/a/b/import") == core.DEFAULT_BODY_LIMIT
    from app import saison
    assert core.body_limit("/api/admin/season/verify") > saison.MAX_UPLOAD


def test_kds_marking_runs_off_the_event_loop(monkeypatch):
    """R11: Die Prüfung (Anmeldung mit scrypt und DB) läuft nicht im Event-Loop."""
    import asyncio
    import threading
    from app import kds
    seen = []

    def fake(request):
        seen.append(threading.current_thread() is threading.main_thread())
        return "x"
    monkeypatch.setattr(kds, "_may_mark", fake)

    class D:
        order_id = 1
        station = 1

    async def go():
        try:
            await kds.kds_undo(D(), None)
        except Exception:
            pass
    asyncio.run(go())
    assert seen == [False]


def test_set_time_not_before_last_order_and_big_jump_needs_confirmation(client, monkeypatch):
    """R72: vor die letzte Bestellung und mehr als ein Tag Sprung nur mit Bestätigung (428). Bestätigt geht es, damit
    sich eine zu weit vorne stehende Uhr korrigieren lässt; das Protokoll vermerkt es."""
    import time
    from app import core, time_admin
    from tests.test_api import AUTH
    calls = []
    monkeypatch.setattr(time_admin.timesync, "set_local", lambda ms, wait_s=10.0, source="": calls.append(ms) or (True, "ok"))
    core.login_throttle.clear()
    tok = client.post("/api/admin/login", json={"password": "geheim"}).json()["token"]
    bearer = {"Authorization": f"Bearer {tok}"}
    now_ms = int(time.time() * 1000)
    assert client.post("/api/admin/time", headers=bearer, json={"epoch_ms": now_ms + 3_600_000}).status_code == 200
    r = client.post("/api/admin/time", headers=bearer, json={"epoch_ms": now_ms + 40 * 86_400_000})
    assert r.status_code == 428 and r.json()["detail"]["code"] == "confirm_needed"
    assert client.post("/api/admin/time", auth=AUTH, json={"epoch_ms": now_ms + 40 * 86_400_000}).status_code == 200
    # letztes Gerätezertifikat in einer Stunde (Uhr stand vorne): eine Minute zurück nur bestätigt, dann aber möglich
    core.rt.store.execute("INSERT INTO device_certs(serial, name, created_at, expires_at) VALUES (?,?,?,?)",
                          ("r72", "XCover", time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(time.time() + 3600)),
                           "2030-01-01T00:00:00"))
    r = client.post("/api/admin/time", headers=bearer, json={"epoch_ms": now_ms})
    assert r.status_code == 428 and r.json()["detail"]["code"] == "confirm_needed" and "Gerätezertifikat" in r.json()["detail"]["text"]
    assert len(calls) == 2
    assert client.post("/api/admin/time", auth=AUTH, json={"epoch_ms": now_ms}).status_code == 200
    assert len(calls) == 3
    row = core.rt.store.query_one("SELECT details FROM audit_log WHERE action='time_set' ORDER BY id DESC LIMIT 1")
    assert '"below_floor": true' in row["details"]


def test_phone_ip_not_vip_pi_printer_or_duplicate(client, monkeypatch):
    """R74: Die feste IP eines Handys darf nicht dem Server (VIP), einem Pi, einem Drucker gehören oder doppelt sein –
    bei «Gerät hinzufügen», beim Einrichtungs-QR und beim Speichern der ganzen Liste."""
    import json
    from app import core, i18n
    from tests.test_api import AUTH
    monkeypatch.setenv("FESTPOS_VIP", "192.168.50.10")
    monkeypatch.setattr(core.Config, "node_ip", "192.168.50.11")
    core.rt.store.execute("INSERT INTO printers(name, host) VALUES (?,?)", ("Küche", "192.168.50.20"))
    put = lambda name, ip: client.put("/api/admin/devices/phone", auth=AUTH, json={"name": name, "ip": ip, "active": True})  # noqa: E731
    for ip, word in (("192.168.50.10", "VIP"), ("192.168.50.11", "Pi A"), ("192.168.50.20", "Küche")):
        r = put("XCover", ip)
        assert r.status_code == 409 and word in r.json()["detail"], (ip, r.text)
    assert put("XCover", "192.168.50.101").status_code == 200
    r = client.put("/api/admin/settings", auth=AUTH, json={"fully_password": "geheim-fully"})
    assert r.status_code == 200
    r = client.post("/api/admin/fully/rollout", auth=AUTH, json={"name": "XCover 2", "ip": "192.168.50.10"})
    assert r.status_code == 409 and "VIP" in r.json()["detail"]
    devs = json.loads(client.get("/api/admin/settings", auth=AUTH).json()["monitor_devices"])
    dup = devs + [{"name": "XCover 3", "kind": "phone", "ip": "192.168.50.101", "active": True}]
    r = client.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": dup})
    assert r.status_code == 409 and "XCover" in r.json()["detail"]
    ok = devs + [{"name": "XCover 3", "kind": "phone", "ip": "192.168.50.102", "active": True}]
    assert client.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": ok}).status_code == 200
    # ausserhalb des FestPOS-Netzes bzw. dessen Broadcast-Adresse: abgelehnt, überall
    monkeypatch.setenv("FESTPOS_NET", "192.168.50.0/24")
    for ip in ("10.0.1.20", "192.168.50.255", "192.168.50.0", "192.168.50.999", "handy.local", "127.0.0.999"):
        r = put("XCover 5", ip)
        assert r.status_code == 409 and "192.168.50.0/24" in r.json()["detail"], (ip, r.text)
    r = client.post("/api/admin/fully/rollout", auth=AUTH, json={"name": "XCover 4", "ip": "10.0.1.20"})
    assert r.status_code == 409 and "192.168.50.0/24" in r.json()["detail"]
    bad = ok + [{"name": "XCover 4", "kind": "phone", "ip": "10.0.1.20", "active": True}]
    assert client.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": bad}).status_code == 409
    # Gateway, das DHCP vergibt (Internet am LAN, «automatisch»): auch abgewiesen
    from app import dhcp
    monkeypatch.setattr(dhcp, "wanted_gateway", lambda: "192.168.50.1")
    r = put("XCover 5", "192.168.50.1")
    assert r.status_code == 409 and r.json()["detail"] == i18n.t("err.device.ip_router", ip="192.168.50.1"), r.text
    # ein Handy, dessen IP inzwischen ein Drucker hat, lässt sich trotzdem ausschalten bzw. umbenennen
    core.rt.store.execute("INSERT INTO printers(name, host) VALUES (?,?)", ("Bar", "192.168.50.101"))
    r = client.put("/api/admin/devices/phone", auth=AUTH, json={"old": "XCover", "name": "XCover alt",
                                                                 "ip": "192.168.50.101", "active": False})
    assert r.status_code == 200, r.text


def test_menu_choice_with_long_product_name_and_option_limits(client, shop, phone):  # noqa: F811
    """R64: Auswahl mit einem Produktnamen über 30 Zeichen findet ihren Bestandteil (Bon für die Küche); zu viele bzw.
    zu lange Optionen werden abgelehnt statt still gekürzt; ein CSV-Import ohne «optionen» lässt die Menü-Auswahl."""
    import uuid
    from app import core
    from tests.test_api import AUTH
    long = "Mineralwasser mit Kohlensäure 5 dl"                        # 34 Zeichen
    cats = client.get("/api/admin/categories", auth=AUTH).json()
    drink = client.post("/api/admin/products", auth=AUTH, json={"name": long, "price_cents": 400,
                                                                 "category_id": cats[0]["id"]}).json()["id"]
    mid = client.post("/api/admin/products", auth=AUTH, json={"name": "Menü Wurst", "price_cents": 1100,
                                                               "category_id": cats[0]["id"]}).json()["id"]
    body = {"parts": [{"pid": shop["Bratwurst"], "qty": 1}],
            "choices": [{"name": "Getränk", "pids": [shop["Bier 5dl"], drink], "qty": 1}]}
    r = client.put(f"/api/admin/products/{mid}/menu", auth=AUTH, json=body)
    assert r.status_code == 200 and long in r.json()["options"]["groups"][0]["choices"], r.text
    client.put("/api/admin/settings", auth=AUTH, json={"menus_enabled": True})
    o = client.post("/api/orders", json={"client_uuid": str(uuid.uuid4()), "table": "5", "device": "XCover 1",
                                         "lines": [{"product_id": mid, "qty": 1, "options": [long]}]})
    assert o.status_code == 200, o.text
    names = [i["name"] for i in core.rt.store.query("SELECT name FROM order_items WHERE order_id=?", (o.json()["order_id"],))]
    assert long in names, names
    # zu viele Gruppen bzw. zu lang: 422 mit Meldung, nichts gekürzt
    many = {"groups": [{"name": f"G{i}", "choices": ["a"]} for i in range(9)]}
    r = client.put(f"/api/admin/products/{shop['Bratwurst']}/options", auth=AUTH, json=many)
    assert r.status_code == 422 and "8" in r.text
    r = client.put(f"/api/admin/products/{shop['Bratwurst']}/options", auth=AUTH,
                   json={"groups": [{"name": "Sauce", "choices": ["x" * 41]}]})
    assert r.status_code == 422 and "40" in r.text
    # CSV mit leerer Spalte «optionen»: die Auswahl «Getränk» des Menüs bleibt
    csv = "name;preis;optionen\nMenü Wurst;11.00;\n".encode()
    r = client.post("/api/admin/import/products?commit=true", auth=AUTH, files={"file": ("p.csv", csv)})
    assert r.status_code == 200, r.text
    opts = client.get("/api/admin/products", auth=AUTH).json()
    menu = next(p for p in opts if p["id"] == mid)
    assert [g["name"] for g in (menu["options"] or {}).get("groups", [])] == ["Getränk"], menu["options"]


def test_menu_csv_too_many_groups_with_menu_choice_is_row_error(client, shop, phone):  # noqa: F811
    """R64 (Nachtrag): Gibt die CSV 8 Gruppen und das Menü hat noch seine Auswahl, wären es 9 – Zeilenfehler statt
    Abbruch der ganzen Vorschau."""
    from tests.test_api import AUTH
    cats = client.get("/api/admin/categories", auth=AUTH).json()
    mid = client.post("/api/admin/products", auth=AUTH, json={"name": "Menü Wurst", "price_cents": 1100,
                                                               "category_id": cats[0]["id"]}).json()["id"]
    body = {"parts": [{"pid": shop["Bratwurst"], "qty": 1}],
            "choices": [{"name": "Getränk", "pids": [shop["Bier 5dl"]], "qty": 1}]}
    assert client.put(f"/api/admin/products/{mid}/menu", auth=AUTH, json=body).status_code == 200
    groups = "; ".join(f"G{i}: a" for i in range(8))                  # 8 Gruppen: allein gültig
    csv = f'name;preis;optionen\nMenü Wurst;11.00;"{groups}"\n'.encode()
    r = client.post("/api/admin/import/products", auth=AUTH, files={"file": ("p.csv", csv)})
    assert r.status_code == 200, r.text
    row = next(x for x in r.json()["rows"] if x["name"] == "Menü Wurst")
    assert row["action"] == "error" and row["errors"], row


def test_menu_legacy_short_choice_only_when_unique():
    """R64 (Nachtrag): Eine vor R64 auf 30 Zeichen gekürzte Auswahl gilt nur, wenn sie genau ein Produkt meint."""
    from app import menus
    base = "Mineralwasser mit Kohlensäure "                             # 30 Zeichen
    m = {"parts": [], "choices": [{"name": "Getränk", "pids": [1, 2, 3], "qty": 1}]}
    products = {1: {"name": base + "5 dl"}, 2: {"name": base + "1 l"}, 3: {"name": "Apfelschorle mit viel Kohlensäure"}}
    out, _used, _gone = menus._resolve(m, [base.strip()], products)
    assert out == [], out                                              # mehrdeutig: wie früher nicht gefunden
    out, _used, _gone = menus._resolve(m, ["Apfelschorle mit viel Kohlensä"], products)
    assert [x[0] for x in out] == [3], out
    # gekürzt wurde vor dem Kleinschreiben (İ wird kleingeschrieben zu zwei Zeichen)
    special = "İ" + "a" * 29 + "B"
    m2 = {"parts": [], "choices": [{"name": "Getränk", "pids": [4], "qty": 1}]}
    out, _used, _gone = menus._resolve(m2, [special[:30]], {4: {"name": special}})
    assert [x[0] for x in out] == [4], out
