"""F5 im Browser: Küchen-Monitor (Tablet quer und Handy 360 px), «Fertig», Abholanzeige. Ohne Playwright/Chromium übersprungen."""
from __future__ import annotations

import uuid

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402

PHONE = {"X-Test-Cert": "Tablet Kueche", "X-Test-Client": "192.168.55.120"}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("kds"), target="tests.asgi_testphone:app", phone_port=True)
    yield base, c
    proc.terminate()
    proc.wait(10)


def _order(c, pid, qty, table):
    r = c.post("/api/orders", headers=PHONE, json={"client_uuid": str(uuid.uuid4()), "table": table, "device": "Anna",
                                                   "lines": [{"product_id": pid, "qty": qty}]})
    assert r.status_code == 200, r.text
    return r.json()["order_id"]


@pytest.mark.parametrize("width,height,theme", [(1280, 800, "dunkel"), (360, 780, "hell")])
def test_kitchen_board_and_pickup(server, browser, width, height, theme):  # noqa: F811
    base, c = server
    ids = {p["name"]: p["id"] for p in c.get("/api/admin/products", auth=AUTH).json()}
    kitchen = {p["name"]: p["id"] for p in c.get("/api/admin/printers", auth=AUTH).json()}["Küche"]
    o1 = _order(c, ids["Bratwurst"], 2, f"T{width}")
    ctx = browser.new_context(viewport={"width": width, "height": height}, has_touch=True, extra_http_headers=PHONE)
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(f"{base}/kds.html?station={kitchen}&farbe={theme}")
    page.wait_for_selector(f'.ticket[data-order="{o1}"]')
    card = page.locator(f'.ticket[data-order="{o1}"]')
    assert "2×Bratwurst" in card.inner_text().replace(" ", "") and f"T{width}" in card.inner_text()
    assert page.evaluate("document.documentElement.scrollWidth") <= width                # nichts ragt heraus
    card.locator("[data-done]").click()
    _until(page, f"!document.querySelector('.ticket[data-order=\"{o1}\"]')")
    _until(page, f"document.querySelector('[data-undo=\"{o1}\"]') !== null")
    page.click('#view')                                                                   # Abholanzeige
    page.wait_for_selector(".pickup .num")
    assert f"#{o1:04d}" in page.inner_text(".pickup")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    assert not errs, errs
    ctx.close()


def test_late_answer_for_old_station_is_ignored(server, browser):  # noqa: F811
    """Station gewechselt, während die Abfrage der alten noch läuft: deren (verspätete) 404 ändert die Wahl nicht."""
    base, c = server
    printers = {p["name"]: p["id"] for p in c.get("/api/admin/printers", auth=AUTH).json()}
    old, new = printers["Getränkeausgabe"], printers["Küche"]   # alt = erste Station (Rückfall nach 404)
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, extra_http_headers=PHONE)
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(f"{base}/kds.html?station={old}")
    page.wait_for_selector(f'#station option[value="{new}"]', state="attached")
    held = []                                        # die nächste Abfrage der alten Station festhalten und später mit 404 beantworten
    page.route(f"**/api/kds?station={old}", lambda route: held.append(route))
    _until(page, "true")
    page.wait_for_timeout(3500)                      # nächste Abfrage (alle 3 s) läuft jetzt und hängt
    assert held, "keine Abfrage der alten Station abgefangen"
    page.select_option("#station", str(new))
    held[0].fulfill(status=404, body='{"detail":"x"}', headers={"Content-Type": "application/json"})
    _until(page, f"new URLSearchParams(location.search).get('station') === '{new}'")
    page.wait_for_timeout(500)
    assert page.input_value("#station") == str(new)
    assert page.evaluate("new URLSearchParams(location.search).get('station')") == str(new)
    page.unroute(f"**/api/kds?station={old}")
    assert not [e for e in errs if "404" not in e], errs
    ctx.close()


@pytest.mark.parametrize("width,height", [(1280, 800), (360, 780)])
def test_t65_monitor_view(server, browser, width, height):  # noqa: F811
    """T65 am Monitor: Leiste «Offen» (E8), Filter nach Lieferzeit mit Zwischenzeile (E7), Position antippen = abhaken
    (E6), grüner Rand und Ton-Knopf bei neuer Bestellung (E5), Hinweis «umgeleitet» (E1), Abholanzeige ohne Tisch (E3)."""
    base, c = server
    ids = {p["name"]: p["id"] for p in c.get("/api/admin/products", auth=AUTH).json()}
    pr = {p["name"]: p["id"] for p in c.get("/api/admin/printers", auth=AUTH).json()}
    kitchen = pr["Küche"]
    c.put(f"/api/admin/products/{ids['Bratwurst']}/delivery", auth=AUTH, json={"enabled": True})
    r = c.post("/api/orders", headers=PHONE, json={"client_uuid": str(uuid.uuid4()), "table": f"L{width}", "device": "Anna",
                                                    "lines": [{"product_id": ids["Bratwurst"], "qty": 1},
                                                              {"product_id": ids["Bratwurst"], "qty": 2, "when": "Pause"}]})
    assert r.status_code == 200, r.text
    o1 = r.json()["order_id"]
    ctx = browser.new_context(viewport={"width": width, "height": height}, has_touch=True, extra_http_headers=PHONE)
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(f"{base}/kds.html?station={kitchen}")
        card = page.locator(f'.ticket[data-order="{o1}"]')
        card.wait_for()
        assert "Offen:" in page.inner_text("#sum") and "Bratwurst" in page.inner_text("#sum")
        assert card.locator("li.later").text_content().strip() == "Pause"                      # E7: Zwischenzeile
        assert page.locator("#info").is_hidden()
        page.click("[data-sumtoggle]")                                                     # E8: Leiste aus/ein
        _until(page, "document.querySelector('#sum').hidden")
        page.click("[data-sumtoggle]")
        _until(page, "!document.querySelector('#sum').hidden")
        assert "ok" not in (card.locator("[data-item]").first.get_attribute("class") or "")
        # E7: Filter «Pause» zeigt nur die spätere Position
        page.click('[data-filter="Pause"]')
        _until(page, f"document.querySelectorAll('.ticket[data-order=\"{o1}\"] [data-item]').length === 1")
        assert "2×" in card.locator("[data-item]").inner_text()
        page.click('[data-filter=""]')
        _until(page, f"document.querySelectorAll('.ticket[data-order=\"{o1}\"] [data-item]').length === 2")
        # E6: antippen = abhaken (bleibt nach der nächsten Abfrage)
        card.locator("[data-item]").first.click()
        _until(page, f"document.querySelector('.ticket[data-order=\"{o1}\"] [data-item]').classList.contains('ok')")
        page.wait_for_timeout(3500)
        assert "ok" in card.locator("[data-item]").first.get_attribute("class")
        k = c.get(f"/api/kds?station={kitchen}", auth=AUTH).json()
        assert next(t for t in k["tickets"] if t["order_id"] == o1)["items"][0]["ok"] is True
        # E5: Ton ein (gemerkt), neue Bestellung mit grünem Rand
        page.click("[data-sound]")
        _until(page, "document.querySelector('[data-sound]').getAttribute('aria-pressed') === 'true'")
        o2 = _order(c, ids["Bratwurst"], 1, f"N{width}")
        _until(page, f"document.querySelector('.ticket.new[data-order=\"{o2}\"]') !== null")
        assert page.locator(f'.ticket[data-order="{o1}"].new').count() == 0
        # E1: umgeleitet (Antwort des Servers ergänzt; die Umleitung selbst prüft test_kds.py)
        def rerouted(route):
            j = route.fetch().json()
            j["rerouted"] = ["Getränkeausgabe"]
            route.fulfill(json=j)
        page.route("**/api/kds?station=*", rerouted)
        page.wait_for_selector("#info:not([hidden])")
        assert "«Getränkeausgabe» (umgeleitet)" in page.inner_text("#info")
        page.unroute("**/api/kds?station=*")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        # E3: Abholanzeige ohne Tisch – grosse Nummer
        c.put(f"/api/admin/kds/{kitchen}", auth=AUTH, json={"warn": 10, "late": 20, "pickup_table": False})
        card.locator("[data-done]").click()
        page.click("#view")
        page.wait_for_selector(".pickup.big .num")
        # «Fertig» nimmt die Karte sofort weg, gespeichert wird im Hintergrund: die Abholanzeige kann die Nummer erst
        # mit der nächsten Abfrage (alle 3 s) zeigen – unter Last in der CI kam der Wechsel vor dem Speichern
        _until(page, f"document.querySelector('.pickup')?.innerText.includes('#{o1:04d}')", 10000)
        assert f"L{width}" not in page.inner_text(".pickup")
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        assert not errs, errs
    finally:
        ctx.close()
        c.put(f"/api/admin/kds/{kitchen}", auth=AUTH, json={"warn": 10, "late": 20, "pickup_table": True})
        c.put(f"/api/admin/products/{ids['Bratwurst']}/delivery", auth=AUTH, json={"enabled": False})


def test_t65_monitor_only_and_notify_in_admin(server, browser):  # noqa: F811
    """E4/E11 in der Verwaltung: «Nur Monitor» macht die Adresse freiwillig und zeigt den Ersatzdrucker; «Meldung ans
    Handheld» pro Station. 360 px."""
    base, c = server
    pr = {p["name"]: p["id"] for p in c.get("/api/admin/printers", auth=AUTH).json()}
    kitchen = pr["Küche"]
    orig = next(x for x in c.get("/api/admin/printers", auth=AUTH).json() if x["id"] == kitchen)
    ctx = browser.new_context(viewport={"width": 360, "height": 800})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#devices/printers")
        page.fill("#user", "admin")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector(f'tr[data-id="{kitchen}"]')
        page.click(f'tr[data-id="{kitchen}"] [data-a="edit"]')
        page.wait_for_selector("dialog[open] [name=monitor_only]")
        dlg = "dialog[open]"
        assert page.locator(f"{dlg} [data-mo]").is_hidden() and page.locator(f"{dlg} [name=fail_target]").is_hidden()
        page.check(f"{dlg} [name=monitor_only]")
        assert page.locator(f"{dlg} [data-mo]").is_visible() and page.locator(f"{dlg} [name=fail_target]").is_visible()
        page.fill(f"{dlg} [name=host]", "")
        page.select_option(f"{dlg} [name=fail_target]", str(pr["Getränkeausgabe"]))
        _until(page, "document.querySelector('dialog[open] [name=kds_warn]').value === '10'")
        page.check(f"{dlg} [name=kds_notify]")
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        page.click(f"{dlg} button[type=submit]")
        page.wait_for_selector(f'tr[data-id="{kitchen}"] .pr-addr:has-text("Nur Monitor")')
        p = next(x for x in c.get("/api/admin/printers", auth=AUTH).json() if x["id"] == kitchen)
        assert p["monitor_only"] == 1 and p["host"] == "" and p["fail_target"] == pr["Getränkeausgabe"]
        assert c.get(f"/api/admin/kds/{kitchen}", auth=AUTH).json()["notify"] is True
        assert page.locator(f'tr[data-id="{kitchen}"] [data-a="status"]').count() == 0
        assert not errs, errs
    finally:
        ctx.close()
        c.put(f"/api/admin/printers/{kitchen}", auth=AUTH, json={**orig, "monitor_only": False, "language": orig["language"] or ""})
        c.put(f"/api/admin/kds/{kitchen}", auth=AUTH, json={"warn": 10, "late": 20, "notify": False})


@pytest.mark.parametrize("width", [412, 360])
def test_t65_ready_message_on_handheld(server, browser, width):  # noqa: F811
    """E11: «Fertig» an der Küche (mit «Meldung ans Handheld») -> das Handheld, das bestellt hat, vibriert und zeigt
    «Tisch R412 – Küche»; nach «OK» nicht nochmals."""
    from tests.test_browser_tabs import _headers, _phone
    base, c = server
    ids = {p["name"]: p["id"] for p in c.get("/api/admin/products", auth=AUTH).json()}
    kitchen = {p["name"]: p["id"] for p in c.get("/api/admin/printers", auth=AUTH).json()}["Küche"]
    c.put(f"/api/admin/kds/{kitchen}", auth=AUTH, json={"warn": 10, "late": 20, "notify": True})
    ctx, page, errs = _phone(browser, base, cert=f"XCover {width}", width=width)
    try:
        r = c.post("/api/orders", headers=_headers(f"XCover {width}"), json={
            "client_uuid": str(uuid.uuid4()), "table": f"R{width}", "device": "Anna",
            "lines": [{"product_id": ids["Bratwurst"], "qty": 1}]})
        oid = r.json()["order_id"]
        assert c.post("/api/kds/done", auth=AUTH, json={"order_id": oid, "station": kitchen}).status_code == 200
        page.wait_for_selector(".sheet .readylist", timeout=25000)                     # Statuszeile alle 10 s
        assert f"R{width}" in page.inner_text(".sheet .readylist") and "Küche" in page.inner_text(".sheet .readylist")
        assert page.locator(".sheet .go").count() == 1
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        page.click('.sheet [data-act="ready-ok"]')
        page.wait_for_selector(".sheet", state="detached")
        page.reload()
        page.wait_for_selector('[data-act="digit"]')
        page.wait_for_timeout(1500)
        assert page.locator(".sheet .readylist").count() == 0                         # schon gesehen
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
        c.put(f"/api/admin/kds/{kitchen}", auth=AUTH, json={"warn": 10, "late": 20, "notify": False})


def test_monitor_without_station_retries_after_outage(server, browser):  # noqa: F811
    """R91: Ohne Station in der Adresse und Pi beim Laden kurz weg – der Monitor fragt weiter, statt für immer
    «offline» zu zeigen."""
    base, c = server
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, extra_http_headers=PHONE)
    page = ctx.new_page()
    page.route("**/api/kds/stations", lambda route: route.abort())
    page.goto(f"{base}/kds.html")
    _until(page, "!document.getElementById('msg').hidden")                  # «offline»
    page.unroute("**/api/kds/stations")
    _until(page, "new URLSearchParams(location.search).has('station') && document.getElementById('msg').hidden", timeout_ms=10000)
    ctx.close()
