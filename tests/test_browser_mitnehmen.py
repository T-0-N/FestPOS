"""Mitnehmen mit Abholnummer (T52) im Browser: Knopf bei der Tischeingabe (nur eingeschaltet), Bestellung ohne Tisch,
Abholnummer gross in der Kasse, nie offener Tisch; Karte «Mitnehmen» in der Verwaltung. 412 und 360 px.
Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import AUTH, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402
from tests.test_browser_tabs import _phone  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("mitn"), target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "own", "payment_mode": "optional"})
    yield base, c
    proc.terminate()
    proc.wait(10)


def _overflow(page) -> int:
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


@pytest.mark.parametrize("width", [412, 360])
def test_takeaway_button_and_pickup_number(server, browser, width):  # noqa: F811
    base, c = server
    prn = [p["id"] for p in c.get("/api/admin/printers", auth=AUTH).json()]
    c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False})
    ctx, page, errs = _phone(browser, base, width=width)
    try:
        page.wait_for_timeout(300)
        assert page.locator(".takebtn").count() == 0                       # ausgeschaltet: kein Knopf
        c.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0]})
        page.reload()
        page.wait_for_selector(".takebtn")
        assert page.inner_text(".takebtn") == "Mitnehmen"
        assert page.locator(".table-view .go").count() == 1                # der grüne Hauptknopf bleibt «Tisch …»
        assert _overflow(page) <= 0
        page.click(".takebtn")
        page.wait_for_selector(".grid .tile")
        assert page.inner_text("header.top h1") == "Mitnehmen"
        page.locator(".grid .tile").nth(0).click()
        page.locator(".grid .tile").nth(0).click()
        page.click("#send")
        page.wait_for_selector("#pickno b")
        no = page.inner_text("#pickno b")
        assert no.isdigit() and page.inner_text("header.top h1") == f"Mitnehmen {no}"
        assert page.locator("#tabopen").count() == 0                       # nie offener Tisch, normal kassieren
        assert page.locator('#payfoot [data-act="done"]').count() == 1
        assert _overflow(page) <= 0
        tabs = c.get("/api/admin/tabs", auth=AUTH).json()["tabs"]
        assert not [x for x in tabs if x["table"].startswith("M")]
        page.wait_for_timeout(700)                                         # Doppeltipp-Schutz der Kasse (REV-047)
        page.click('#payfoot [data-act="done"]')
        page.wait_for_selector(".takebtn")
        # Verlauf zeigt «Mitnehmen 17»
        page.click('[data-act="history"]')
        page.wait_for_selector(".hist button")
        assert f"Mitnehmen {no}" in page.inner_text(".hist button >> nth=0")
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()


def test_admin_card(server, browser):  # noqa: F811
    base, c = server
    prn = c.get("/api/admin/printers", auth=AUTH).json()
    c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False})
    ctx = browser.new_context(viewport={"width": 360, "height": 800})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#pos/kasse")
        page.fill("#user", "admin")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector('[data-card="pickup"]')
        page.click('[data-card="pickup"] summary')
        card = '[data-card="pickup"]'
        assert page.locator(f'{card} [data-pick-bon]').first.is_hidden()  # Drucker erst mit «Abholbon»
        page.click(f'{card} label.sw:has([data-k="enabled"])')
        page.click(f'{card} label.sw:has([data-k="bon"])')
        assert page.locator(f'{card} [data-pick-bon]').first.is_visible()
        page.select_option(f'{card} [data-k="printer_id"]', str(prn[-1]["id"]))
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        page.click("#save-go")
        _until(page, "!document.querySelector('#savebar') || document.querySelector('#savebar').hidden")
        s = c.get("/api/admin/pickup", auth=AUTH).json()
        assert s["enabled"] and s["bon"] and s["printer_id"] == prn[-1]["id"]
        assert "ein, mit Abholbon" in page.inner_text("#kst-pickup")
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
        c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False})


def _long_press(page, tile):
    box = None
    for _ in range(50):                  # nach dem Neuladen kann die Kachel kurz neu gezeichnet werden (unter Last)
        tile.wait_for(state="visible")
        box = tile.bounding_box()
        if box:
            break
        page.wait_for_timeout(100)
    assert box, "Kachel nicht sichtbar"
    page.mouse.move(box["x"] + 30, box["y"] + 25)
    page.mouse.down()
    page.wait_for_timeout(700)
    page.mouse.up()


def _beer_tile(page, pid, table):
    page.wait_for_selector('[data-act="digit"]')
    for d in table:
        page.click(f'[data-act="digit"][data-d="{d}"]')
    page.click('[data-act="table-ok"]')
    page.wait_for_selector(".grid .tile")
    tile = page.locator(f'.grid .tile[data-id="{pid}"]')
    if not tile.count():                                                   # Bier in einer anderen Kategorie
        for i in range(page.locator(".cat").count()):
            page.locator(".cat").nth(i).click()
            page.wait_for_timeout(200)
            if tile.count():
                break
    return tile


@pytest.mark.parametrize("width", [412, 360])
def test_product_info_and_age_check(server, browser, width):  # noqa: F811
    """T56/T57: «i» auf der Kachel, lange drücken = Blatt mit Allergenen unter den Optionen (auch ohne Optionen),
    mit Altersprüfung «Ab 16 Jahren» zuoberst und Rückfrage beim Senden."""
    base, c = server
    prods = {p["name"]: p for p in c.get("/api/admin/products", auth=AUTH).json()}
    beer, sausage = prods["Bier 5dl"], prods["Bratwurst"]
    c.put(f"/api/admin/products/{beer['id']}/info", auth=AUTH, json={"allergens": ["gluten"], "min_age": 16})
    c.put(f"/api/admin/products/{sausage['id']}/info", auth=AUTH, json={"allergens": ["mustard", "celery"]})
    c.put("/api/admin/settings", auth=AUTH, json={"age_check": False})
    c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False})
    ctx, page, errs = _phone(browser, base, width=width)
    try:
        tile = _beer_tile(page, beer["id"], str(width))
        assert tile.locator(".infotag").count() == 1
        _long_press(page, tile)
        page.wait_for_selector(".sheet .pinfo")
        assert "Gluten" in page.inner_text(".sheet .allg")
        assert "Ab 16 Jahren" in page.inner_text(".sheet .pinfo") and page.locator(".sheet .agechk").count() == 0
        page.click('.sheet [data-act="close-sheet"]')
        # Altersprüfung ein: oben, und Rückfrage beim Senden
        c.put("/api/admin/settings", auth=AUTH, json={"age_check": True})
        page.reload()
        tile = _beer_tile(page, beer["id"], str(width))
        _long_press(page, tile)
        page.wait_for_selector(".sheet .agechk")
        html = page.inner_html(".sheet")
        assert html.index("agechk") < html.index("optq") < html.index("pinfo")
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        page.click('.sheet [data-act="opt-ok"]')
        page.wait_for_selector(".sheet", state="detached")
        page.click("#send")
        page.wait_for_selector('.sheet [data-act="age-ok"]')
        assert "Ab 16: 1× Bier 5dl" in page.inner_text(".sheet")
        page.click('.sheet [data-act="close-sheet"]')                       # zurück: nichts gesendet
        page.wait_for_timeout(300)
        assert page.locator("#paystate").count() == 0
        page.click("#send")
        page.click('.sheet [data-act="age-ok"]')
        page.wait_for_selector('#paystate[data-s="sent"]')
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
        c.put("/api/admin/settings", auth=AUTH, json={"age_check": False})


@pytest.mark.parametrize("width", [412, 360])
def test_invoice_at_handheld(server, browser, width):  # noqa: F811
    """T58: Zahlart «Rechnung» in der Kasse (nur mit Konto): Name eintragen, «Auf Rechnung · Nächste»."""
    from tests.test_rechnung import CFG
    base, c = server
    c.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    c.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": False})      # Mitnehmen: nie offener Tisch
    ctx, page, errs = _phone(browser, base, width=width)
    try:
        page.wait_for_selector(".takebtn")
        page.click(".takebtn")
        page.wait_for_selector(".grid .tile")
        page.locator(".grid .tile").nth(0).click()
        page.click("#send")
        page.wait_for_selector('#paystate[data-s="sent"]')
        page.wait_for_timeout(700)                                         # Doppeltipp-Schutz der Kasse (REV-047)
        page.click('#payrow [data-act="pay-invoice"]')
        page.wait_for_selector("#invname")
        go = page.locator('#payfoot [data-act="invoice-go"]')
        assert go.is_disabled() and page.locator(".pay-view .go").count() == 1
        page.fill("#invname", "Musikgesellschaft Beispiel")
        assert go.is_enabled() and go.inner_text() == "Auf Rechnung · Nächste"
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        go.click()
        page.wait_for_selector(".takebtn")
        oid = c.get("/api/admin/orders", auth=AUTH).json()["orders"][0]["id"]
        o = c.get(f"/api/admin/orders/{oid}", auth=AUTH).json()
        assert o["payment"] == "invoice" and o["invoice_to"] == "Musikgesellschaft Beispiel"
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
        c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False})


@pytest.mark.parametrize("width", [412, 360])
def test_counter_handheld(server, browser, width, tmp_path_factory):  # noqa: F811
    """T66 Theke: ohne Tischeingabe gleich zu den Produkten, «Hier essen / Mitnehmen» in der Bestellung,
    Abholnummer «Theke 17», danach wieder eine neue Bestellung mit dem Standard des Handhelds."""
    import sqlite3

    from tests.asgi_testphone import serial_of as _serial_of
    base, c = server
    prn = [p["id"] for p in c.get("/api/admin/printers", auth=AUTH).json()]
    c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False})
    ctx, page, errs = _phone(browser, base, width=width)
    try:
        # das Test-Zertifikat als eingerichtetes Gerät eintragen
        db = next(tmp_path_factory.getbasetemp().glob("mitn*/b.db"))
        with sqlite3.connect(db) as con:
            con.execute("INSERT OR IGNORE INTO device_certs(name, serial, created_at, expires_at, device_id) "
                        "VALUES ('XCover 1', ?, '2026-01-01T10:00:00', '2036-01-01', 'dev-theke')",
                        (format(_serial_of("XCover 1"), "x"),))
        c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False, "counter": ["dev-theke"]})
        page.reload()
        page.wait_for_selector(".grid .tile")
        assert page.inner_text("header.top h1") == "Theke"
        assert page.locator('header.top [data-act="back"]').count() == 0
        assert page.locator(".thk").count() == 0                           # ohne «Mitnehmen»: kein Umschalter
        page.locator(".grid .tile").nth(0).click()
        page.click("#send")
        page.wait_for_selector("#pickno b")
        no = page.inner_text("#pickno b")
        assert page.inner_text("header.top h1") == f"Theke {no}"
        page.wait_for_timeout(700)
        page.click('#payfoot [data-act="done"]')
        page.wait_for_selector(".grid .tile")
        assert page.inner_text("header.top h1") == "Theke"

        # mit «Mitnehmen»: Umschalter, Standard am Handheld
        c.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": True, "printer_id": prn[0]})
        page.reload()
        page.wait_for_selector(".thk")
        assert page.get_attribute('.thk [data-v="@T"]', "aria-pressed") == "true"
        assert _overflow(page) <= 0
        page.click('.thk [data-v="@M"]')
        assert page.inner_text("header.top h1") == "Mitnehmen"
        page.locator(".grid .tile").nth(0).click()
        page.click("#send")
        page.wait_for_selector("#pickno b")
        assert page.inner_text("header.top h1").startswith("Mitnehmen ")
        page.wait_for_timeout(700)
        page.click('#payfoot [data-act="done"]')
        page.wait_for_selector(".thk")
        assert page.get_attribute('.thk [data-v="@T"]', "aria-pressed") == "true"   # neue Bestellung: Standard
        page.click('header.top [data-act="settings"]')
        page.click('[data-act="settings-more"]')
        page.click('[data-act="counter-default"][data-v="take"]')
        _until(page, "document.querySelector('.thk [data-v=\"@M\"]')?.getAttribute('aria-pressed') === 'true'")
        assert _overflow(page) <= 0
        page.click('[data-act="counter-default"][data-v="here"]')
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
        c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False, "counter": []})


def test_admin_counter_column(server, browser, tmp_path_factory):  # noqa: F811
    """T66/T80: die Karte «Mitnehmen und Theke» zeigt die Handhelds an der Theke (festgelegt in der Geräteliste) und
    behält sie beim Speichern der Karte (360 px)."""
    import sqlite3
    base, c = server
    db = next(tmp_path_factory.getbasetemp().glob("mitn*/b.db"))
    with sqlite3.connect(db) as con:
        con.execute("INSERT OR IGNORE INTO device_certs(name, serial, created_at, expires_at, device_id) "
                    "VALUES ('Kuchen', 'abc123', '2026-01-01T10:00:00', '2036-01-01', 'dev-kuchen')")
    c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False, "counter": []})
    ctx = browser.new_context(viewport={"width": 360, "height": 800})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#pos/kasse")
        page.fill("#user", "admin")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector('[data-card="pickup"]')
        page.click('[data-card="pickup"] summary')
        assert "Kuchen" not in page.inner_text('[data-card="pickup"] .fn-who')
        c.put("/api/admin/devices/functions/dev-kuchen", auth=AUTH, json={"order": "counter"})
        page.reload()
        page.wait_for_selector('[data-card="pickup"]')
        page.click('[data-card="pickup"] summary')
        assert "Kuchen" in page.inner_text('[data-card="pickup"] .fn-who')
        page.check('[data-card="pickup"] [data-k="enabled"]')                # Karte speichern: Theke bleibt
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        page.click("#save-go")
        _until(page, "!document.querySelector('#savebar') || document.querySelector('#savebar').hidden")
        s = c.get("/api/admin/pickup", auth=AUTH).json()
        assert [d["id"] for d in s["devices"] if d["counter"]] == ["dev-kuchen"]
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
        c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False, "counter": []})
