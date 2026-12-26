"""T69 Ticketing im Browser: Knopf «Tickets» in der Tischwahl, Vorstellung wählen, Saalplan mit Suche (Name, E-Mail,
Adresse), Plätze wählen und mit Anzahl pro ermässigter Art kassieren, Reservation öffnen; Gerät «Nur Tickets» startet
im Ticketing; Verwaltungsseite «Tickets» mit Einstellung pro Gerät. 412 und 360 px, hell und dunkel.
Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import os
import sqlite3
from datetime import date, timedelta

import pytest

pytest.importorskip("playwright.sync_api")

from tests.asgi_testphone import serial_of  # noqa: E402
from tests.test_browser_p4 import AUTH, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402
from tests.test_browser_tabs import _headers  # noqa: E402
from tests.test_tickets import festtag  # noqa: E402

DAY = (date.today() + timedelta(days=2)).isoformat()
BASE = {"enabled": True, "scope": "all", "devices": {}, "release_min": 15, "qr": True, "vat_code": "", "printer_id": 0}


_DB: dict = {}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("tickets")
    _DB["path"] = tmp / "b.db"
    proc, base, c = _start(tmp, target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"payment_mode": "optional"})
    with sqlite3.connect(tmp / "b.db") as con:
        con.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
                    "VALUES ('XCover 1', ?, '2026-01-01T10:00:00', '2036-01-01', 'dev-t')", (format(serial_of("XCover 1"), "x"),))
    assert c.put("/api/admin/tickets/settings", auth=AUTH, json=BASE).status_code == 200
    show = c.post("/api/admin/tickets/shows", auth=AUTH, json={"day": DAY, "time": "19:30", "title": "Premiere"}).json()["shows"][-1]
    types = [{"name": "Erwachsene", "price_cents": 2500}, {"name": "Kinder", "price_cents": 1000},
             {"name": "AHV/IV", "price_cents": 2000}, {"name": "Freikarte", "price_cents": 0}]
    assert c.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"types": types}).status_code == 200
    yield base, c, show
    proc.terminate()
    proc.wait(10)


def _shot(page, name):
    """Bildschirmfoto zum Anschauen, nur mit FESTPOS_SHOTS=/ordner (Review 2026-12, R132)."""
    if os.environ.get("FESTPOS_SHOTS"):
        page.screenshot(path=os.path.join(os.environ["FESTPOS_SHOTS"], name))


def _phone(browser, base, width=412, scheme="light"):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 892}, extra_http_headers=_headers("XCover 1"),
                              has_touch=True, color_scheme=scheme)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Kasse 1'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    return ctx, page, errs


def _overflow(page) -> int:
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


def _visible_go(page) -> int:
    """Grüne Hauptknöpfe im obersten Bildschirm (offenes Blatt, sonst die Ansicht)."""
    return page.evaluate("[...document.querySelectorAll(document.querySelector('.sheet') ? '.sheet .go' : '.view .go')]"
                         ".filter(b => b.offsetParent).length")


@pytest.mark.parametrize("width,scheme", [(412, "light"), (360, "dark")])
def test_handheld_choose_search_sell(server, browser, width, scheme):  # noqa: F811
    base, c, show = server
    c.put("/api/admin/tickets/settings", auth=AUTH, json=BASE)
    seats = ["3", "4"] if width == 412 else ["13", "14"]
    free = ["7", "8"] if width == 412 else ["17", "18"]
    name = f"Muster{width}"
    r = c.post("/api/tickets/reservations", headers=_headers("XCover 1"),
               json={"show_id": show["id"], "name": name, "first_name": "Eva", "email": f"eva{width}@beispiel.ch",
                     "address": f"Lindenweg {width}, 8000 Zürich", "seats": seats})
    assert r.status_code == 200, r.text
    ctx, page, errs = _phone(browser, base, width, scheme)
    try:
        page.wait_for_selector(".tkbtn")                                    # Produkte und Tickets: Knopf in der Tischwahl
        assert page.locator(".table-view .go").count() == 1
        page.click(".tkbtn")
        page.wait_for_selector(".tk-show")
        assert "19:30" in page.inner_text(".tk-show") and "Premiere" in page.inner_text(".tk-show")
        assert "Kinder" in page.inner_text(".tk-show em")
        assert _overflow(page) <= 0 and _visible_go(page) == 1
        page.click('.view .go[data-act="tk-choose"]')
        page.wait_for_selector(".tk-grid .tk-s")                            # ohne Plan: alle Tische/Plätze
        assert page.locator(f'.tk-s[data-t="{seats[0]}"].res').count() == 1
        assert page.locator('[data-act="tk-check"]').count() == 1           # QR eingeschaltet: «Prüfen»
        # Suche nach E-Mail und nach Adresse
        page.fill("#tkq", f"eva{width}@bei")
        _until(page, "document.querySelectorAll('#tkhits .tk-hit').length === 1")
        assert name in page.inner_text("#tkhits")
        assert page.locator(f'.tk-s[data-t="{seats[1]}"].hit').count() == 1
        page.fill("#tkq", f"lindenweg {width}")
        _until(page, "document.querySelectorAll('#tkhits .tk-hit').length === 1")
        page.fill("#tkq", "")
        _until(page, "document.querySelectorAll('#tkhits .tk-hit').length === 0")
        if scheme == "dark":
            _shot(page, f"tk-plan-{width}.png")
        # Reservation öffnen
        page.click(f'.tk-s[data-t="{seats[0]}"]')
        page.wait_for_selector(".sheet .tk-rs")
        assert page.locator(".sheet .tk-rs").count() == 2 and _visible_go(page) == 1
        assert f"eva{width}@beispiel.ch" in page.inner_text(".sheet")
        page.keyboard.press("Escape")
        page.evaluate("closeSheet()")
        # zwei freie Plätze wählen, eines davon Kinder
        for s in free:
            page.click(f'.tk-s[data-t="{s}"]')
        _until(page, "document.querySelectorAll('.tk-s.sel').length === 2")
        assert "2 Tickets verkaufen" in page.inner_text('.view .go[data-act="tk-sell-sel"]')
        assert _overflow(page) <= 0
        page.click('.view .go[data-act="tk-sell-sel"]')
        page.wait_for_selector(".sheet .tk-cnt")
        assert page.inner_text(".sheet .tk-fix") == "2"
        page.locator('.sheet [data-act="tk-cnt"][data-d="1"]').first.click()   # 1 × Kinder
        _until(page, "document.querySelector('.sheet .tk-fix')?.textContent === '1'")
        assert "35.00" in page.inner_text(".sheet .tk-tot")
        assert _overflow(page) <= 0 and _visible_go(page) == 1
        if scheme == "dark":
            _shot(page, f"tk-sell-{width}.png")
        assert not errs, errs
        # Antwort geht verloren: das Blatt bleibt mit fester Anzahl, ein zweiter Tipp holt denselben Verkauf

        def lost(route):
            route.fetch()
            route.abort()
        page.route("**/api/tickets/sell", lost)
        page.click('.sheet .go[data-act="tk-sell-go"]')
        _until(page, "!document.querySelector('.sheet [data-act=tk-cnt]:not([disabled])') && !document.querySelector('.sheet .go').disabled")
        assert page.inner_text(".sheet .tk-fix") == "1" and "35.00" in page.inner_text(".sheet .tk-tot")
        page.unroute("**/api/tickets/sell")
        errs.clear()                                                         # abgebrochene Anfragen melden Fehler
        page.click('.sheet .go[data-act="tk-sell-go"]')
        page.wait_for_selector("#payfoot")
        page.wait_for_timeout(700)                                          # Doppeltipp-Schutz der Kasse (REV-047)
        page.click('#payfoot [data-act="done"]')
        page.wait_for_selector(".tk-grid .tk-s")                            # zurück im Ticketing
        _until(page, f"!!document.querySelector('.tk-s[data-t=\"{free[0]}\"].sold')")
        d = c.get(f"/api/tickets/show/{show['id']}", headers=_headers("XCover 1")).json()
        assert d["taken"][free[0]]["s"] == "sold" and d["taken"][free[1]]["s"] == "sold"
        assert not errs, errs
    finally:
        ctx.close()


@pytest.mark.parametrize("width", [412, 360])
def test_handheld_change_show_needs_pin(server, browser, width):  # noqa: F811
    """«Vorstellung wechseln» mit Ticketing-PIN: das Handheld prüft selbst, falsche PIN wird gemeldet."""
    base, c, show = server
    assert c.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "lock": "pin", "pin": "4711"}).status_code == 200
    ctx, page, errs = _phone(browser, base, width)
    try:
        page.wait_for_selector(".tkbtn")
        page.click(".tkbtn")
        page.wait_for_selector(".tk-show")
        page.click('.view .go[data-act="tk-choose"]')
        page.wait_for_selector('[data-act="tk-change"]')
        page.click('[data-act="tk-change"]')
        page.wait_for_selector(".sheet #tkuout")
        assert "19:30" in page.inner_text(".sheet") and page.locator(".sheet .go").count() == 0
        assert _overflow(page) <= 0
        for d in "1234":
            page.click(f'.sheet [data-act="tk-upin"][data-d="{d}"]')
        _until(page, "document.getElementById('tkumsg').textContent.length > 0")
        assert page.locator(".sheet #tkuout").count() == 1                  # falsch: bleibt gesperrt
        if width == 360:
            _shot(page, "tk-lock-360.png")
        for d in "4711":
            page.click(f'.sheet [data-act="tk-upin"][data-d="{d}"]')
        page.wait_for_selector(".sheet #tkuout", state="detached")
        page.wait_for_selector(".tk-show")                                  # Auswahl der Vorstellungen
        assert not errs, errs
    finally:
        ctx.close()
        c.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "lock": "free"})


def test_reload_after_load_error_keeps_lock(server, browser):  # noqa: F811
    """Konnte der Saalplan nicht laden, öffnet sich die Auswahl wieder: dieselbe Vorstellung frei, eine andere nur mit
    PIN."""
    base, c, show = server
    assert c.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "lock": "pin", "pin": "4711"}).status_code == 200
    other = c.post("/api/admin/tickets/shows", auth=AUTH, json={"day": DAY, "time": "22:00"}).json()
    oid = next(s["id"] for s in other["shows"] if s["time"] == "22:00")
    ctx, page, errs = _phone(browser, base, 412)
    try:
        page.wait_for_selector(".tkbtn")
        page.click(".tkbtn")
        page.wait_for_selector(".tk-show")
        page.route("**/api/tickets/show/**", lambda r: r.fulfill(status=503, body="{}"))
        page.click(f'.tk-show[data-s="{show["id"]}"]')
        page.click('.view .go[data-act="tk-choose"]')                     # Saalplan lädt nicht: Auswahl wieder offen
        _until(page, f"TK.held === '{show['id']}' && TK.pick && !!document.querySelector('.tk-show')")
        page.unroute("**/api/tickets/show/**")
        page.click(f'.tk-show[data-s="{oid}"]')
        page.click('.view .go[data-act="tk-choose"]')
        page.wait_for_selector(".sheet #tkuout")                          # andere Vorstellung: PIN nötig
        page.evaluate("closeSheet()")
        page.click(f'.tk-show[data-s="{show["id"]}"]')
        page.click('.view .go[data-act="tk-choose"]')                     # dieselbe: ohne PIN
        page.wait_for_selector('[data-act="tk-change"]')
        assert page.locator(".sheet #tkuout").count() == 0
        assert not [e for e in errs if "503" not in e], errs
    finally:
        ctx.close()
        c.delete(f"/api/admin/tickets/shows/{oid}", auth=AUTH)
        c.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "lock": "free"})


def test_template_rows_added_while_saving_stay(server, browser):  # noqa: F811
    """Vorlage speichern und, bevor die Antwort da ist, eine Zeile dazu: sie bleibt nach dem Neuzeichnen."""
    base, c, show = server
    c.put("/api/admin/tickets/template", auth=AUTH, json={"types": []})
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#tickets/cats")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector("#tk-tpl", state="visible")
        page.click("#tk-tpl-add")
        page.fill('#tk-tpl tbody tr:nth-child(1) [name="tn"]', "Erwachsene")
        page.fill('#tk-tpl tbody tr:nth-child(1) [name="tp"]', "25")
        held = []
        page.route("**/api/admin/tickets/template", lambda r: held.append(r))
        page.click("#tk-cats [data-savebar-go]")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        page.click("#tk-tpl-add")
        page.fill('#tk-tpl tbody tr:nth-child(2) [name="tn"]', "Kinder")
        page.fill('#tk-tpl tbody tr:nth-child(2) [name="tp"]', "10")
        held[0].continue_()
        _until(page, "document.querySelectorAll('.toast:not(.bad)').length > 0")
        page.wait_for_timeout(300)
        page.unroute("**/api/admin/tickets/template")
        assert page.eval_on_selector_all('#tk-tpl [name="tn"]', "xs => xs.map(x => x.value)") == ["Erwachsene", "Kinder"]
        assert not page.locator("#tk-cats [data-savebar]").is_hidden()             # «Kinder» noch nicht gespeichert
        assert [x["name"] for x in c.get("/api/admin/tickets", auth=AUTH).json()["template"]] == ["Erwachsene"]
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()
        c.put("/api/admin/tickets/template", auth=AUTH, json={"types": []})


REPORT = {"reservations": 1, "seats": 2, "columns": ["Name", "Plätze"], "other_days": 0, "bad_days": 0,
          "unknown": [], "conflicts": [], "existing": {"reservations": 0, "seats": 0}}


def test_import_stale_preview_after_commit(server, browser):  # noqa: F811
    """Während des Übernehmens neue Art gewählt: die alte Vorschau gibt den Knopf nicht frei, die Meldung nennt die
    Vorstellung, und nach dem Neuzeichnen kommt Datei und Art wieder mit frischer Vorschau."""
    import json
    import re
    base, c, show = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    held: dict[str, list] = {"preview": [], "commit": [], "reload": []}
    hold = {"preview": False, "reload": False}

    def imp(route):
        commit = b'name="commit"\r\n\r\ntrue' in (route.request.post_data_buffer or b"")
        if commit:
            held["commit"].append(route)
        elif hold["preview"]:
            held["preview"].append(route)
        else:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(REPORT))

    def reload(route):
        (held["reload"].append(route) if hold["reload"] else route.continue_())

    def wait(key):
        for _ in range(200):
            if held[key]:
                return held[key].pop(0)
            page.wait_for_timeout(25)
        raise AssertionError(key)
    try:
        page.route(re.compile(r"/api/admin/tickets/shows/[^/]+/import$"), imp)
        page.route(re.compile(r"/api/admin/tickets$"), reload)
        page.goto(base + "/admin.html#tickets/import")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector("#tk-impform", state="visible")
        page.set_input_files("#tk-impform input[name=file]",
                             {"name": "res.xlsx", "mimeType": "application/octet-stream", "buffer": b"x"})
        _until(page, "!document.querySelector('#tk-imp-go').disabled")
        hold["preview"] = hold["reload"] = True
        page.click("#tk-imp-go")
        commit = wait("commit")
        page.check('#tk-impform [name="mode"][value="add"]')          # neue Vorschau, bleibt hängen
        stale = wait("preview")
        commit.fulfill(status=200, content_type="application/json", body=json.dumps({"reservations": 1, "seats": 2}))
        _until(page, "document.querySelectorAll('.toast:not(.bad)').length > 0")
        assert "Premiere" in page.inner_text(".toast:not(.bad)")
        reloading = wait("reload")                                     # Neuzeichnen hängt noch
        stale.fulfill(status=200, content_type="application/json", body=json.dumps(REPORT))
        page.wait_for_timeout(300)
        assert page.locator("#tk-imp-go").is_disabled() and page.inner_text("#tk-rep") == ""
        hold["preview"] = False
        page.set_input_files("#tk-impform input[name=file]",                # noch während des Neuladens: andere Datei
                             {"name": "res2.xlsx", "mimeType": "application/octet-stream", "buffer": b"y"})
        page.evaluate("window.oldForm = document.querySelector('#tk-impform')")
        reloading.continue_()
        _until(page, "document.querySelector('#tk-impform') !== window.oldForm"      # neues Formular …
                     " && !document.querySelector('#tk-imp-go').disabled")           # … mit frischer Vorschau
        assert page.eval_on_selector('#tk-impform [name="mode"]:checked', "x => x.value") == "add"
        assert page.eval_on_selector("#tk-impform input[name=file]", "x => x.files[0]?.name") == "res2.xlsx"
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()


def test_only_tickets_device_starts_in_ticketing(server, browser):  # noqa: F811
    base, c, show = server
    c.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "scope": "devices", "devices": {"dev-t": "only"}})
    ctx, page, errs = _phone(browser, base, 360)
    try:
        page.wait_for_selector(".tk-show, .tk-grid")
        assert page.locator('[data-act="digit"]').count() == 0 and page.locator(".tkbtn").count() == 0
        assert _overflow(page) <= 0
        assert not errs, errs
    finally:
        ctx.close()
    c.put("/api/admin/tickets/settings", auth=AUTH, json={**BASE, "scope": "devices", "devices": {"dev-t": "off"}})
    ctx, page, errs = _phone(browser, base, 412)
    try:
        page.wait_for_selector('[data-act="digit"]')                        # einzeln eingestellt: alle anderen aus
        page.wait_for_timeout(300)
        assert page.locator(".tkbtn").count() == 0
    finally:
        ctx.close()
    c.put("/api/admin/tickets/settings", auth=AUTH, json=BASE)


@pytest.mark.parametrize("width", [1300, 360])
def test_admin_tickets_page(server, browser, width):  # noqa: F811
    base, c, show = server
    ctx = browser.new_context(viewport={"width": width, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#tickets/settings")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector("#tk-set")
        # T83: eigener Menüpunkt in «Vorbereiten», Reiter Einstellungen/Vorstellungen/Kategorien/Freibillette/Import
        assert page.locator('.side [data-page="tickets"]').count() == 1
        assert page.eval_on_selector_all("#main .tabs [data-tab]", "b => b.map(x => x.dataset.tab)") == \
            ["settings", "shows", "cats", "free", "import"]
        assert page.locator("#tk-on").count() == 0 and page.locator('[name="tk-lock"]').count() == 3
        who = page.inner_text("#tk-set .fn-who >> nth=0")                  # T80: wer Ticketkasse hat (alle, wie vorher)
        assert "XCover 1" in who and page.locator('#tk-set a[href="#devices/list"]').count() == 1
        assert page.locator('[name="tk-scope"]').count() == 0
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        page.click('#main .tabs [data-tab="shows"]')
        page.wait_for_selector("#tk-shows", state="visible")
        assert page.locator("#tk-shows tr").count() >= 2 and "Premiere" in page.inner_text("#tk-shows")
        assert page.locator("#tk-set").is_hidden()
        page.click('#main .tabs [data-tab="cats"]')
        page.wait_for_selector("#tk-tpl", state="visible")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        # T85: Import als eigener Reiter mit Excel-Vorlage
        page.click('#main .tabs [data-tab="import"]')
        page.wait_for_selector("#tk-tplx", state="visible")
        with page.expect_download() as dl:
            page.click("#tk-tplx")
        assert dl.value.suggested_filename.endswith(".xlsx")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        # T77: ein Fehler beim Import erscheint als Meldung
        page.set_input_files("#tk-impform input[name=file]",
                             {"name": "kaputt.xlsx", "mimeType": "application/octet-stream", "buffer": b"kein Excel"})
        page.wait_for_selector(".toast.bad")
        box = page.locator(".toast.bad").first.bounding_box()
        assert box and box["width"] > 0 and box["y"] + box["height"] <= 900
        assert page.locator("#tk-imp-go").is_disabled()
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()


def test_own_plan_in_editor_and_on_handheld(server, browser):  # noqa: F811
    """Eigener Plan: im Tischplan-Editor einen Saal anlegen, eine Reihe Plätze setzen; am Handheld erscheint er."""
    base, c, show = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 1000})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector(".side")
        page.click('.side button[data-page="tables"]')
        page.wait_for_selector('[data-act="area-add-ticket"]')
        page.once("dialog", lambda d: d.accept("Saal"))
        page.click('[data-act="area-add-ticket"]')
        page.wait_for_selector("#pe-cv")
        page.fill('#pe-rowform [name="n"]', "4")
        page.fill('#pe-rowform [name="from"]', "A1")
        page.click("#pe-rowform button")
        _until(page, "document.querySelectorAll('.pe-t').length === 4")
        _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
        plan = c.get("/api/admin/plan", auth=AUTH).json()
        area = next(a for a in plan["areas"] if a["name"] == "Saal")
        assert area["kind"] == "ticket"
        assert sorted(s["label"] for s in plan["seats"] if s["area_id"] == area["id"]) == ["A1", "A2", "A3", "A4"]
        assert not errs, errs
    finally:
        ctx.close()
    assert c.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"area_id": area["id"]}).status_code == 200
    ctx, page, errs = _phone(browser, base, 360)
    try:
        page.wait_for_selector(".tkbtn")
        page.click(".tkbtn")
        page.wait_for_selector(".tk-show")
        page.click('.view .go[data-act="tk-choose"]')
        page.wait_for_selector(".tk-pl .tk-s")
        assert page.locator(".tk-pl .tk-s").count() == 4 and page.locator(".pl-t").count() == 0
        assert _overflow(page) <= 0
        assert not errs, errs
    finally:
        ctx.close()
    c.put(f"/api/admin/tickets/shows/{show['id']}", auth=AUTH, json={"area_id": None})


def test_shows_load_failure_offers_retry(server, browser):  # noqa: F811
    """Vorstellungen nicht geladen (keine Verbindung): statt ewig «Wird geladen» die Meldung und «Nochmals laden»."""
    base, c, show = server
    c.put("/api/admin/tickets/settings", auth=AUTH, json=BASE)
    ctx, page, errs = _phone(browser, base, 360)
    fail = [True]

    def shows(route):
        if fail[0]:
            route.abort()
        else:
            route.continue_()
    try:
        page.route("**/api/tickets/shows", shows)
        page.wait_for_selector(".tkbtn")
        page.click(".tkbtn")
        page.wait_for_selector('[data-act="tk-retry"]')
        assert page.locator(".tk-show").count() == 0 and "Wird geladen" not in page.inner_text(".tk-shows")
        assert _overflow(page) <= 0 and _visible_go(page) == 1
        fail[0] = False
        page.click('[data-act="tk-retry"]')
        page.wait_for_selector(".tk-show")
        assert page.locator('[data-act="tk-retry"]').count() == 0
        assert [e for e in errs if "Failed to load resource" not in e and "ERR_FAILED" not in e] == []
    finally:
        ctx.close()


def _fn(c, **kw):
    r = c.put("/api/admin/devices/functions/dev-t", auth=AUTH, json={"order": "table", **kw})
    assert r.status_code == 200, r.text


def _fn_reset(c):
    _fn(c, ticket_sell=True, ticket_check=True)
    c.put("/api/admin/tickets/settings", auth=AUTH, json=BASE)


def test_check_only_and_order_check_on_handheld(server, browser):  # noqa: F811
    """T80: «Nicht bestellen» + Ticketkontrolle startet in der Einlass-Ansicht (ein grüner Knopf); Bestellen +
    Kontrolle ohne Ticketkasse: in der Tischwahl nur «Prüfen», kein Ticketkauf."""
    base, c, show = server
    _fn(c, order="none", ticket_check=True)
    ctx, page, errs = _phone(browser, base, 360)
    try:
        page.wait_for_selector(".tk-gate")
        assert page.locator('[data-act="digit"]').count() == 0 and page.locator(".tk-show").count() == 0
        assert page.locator('.tk-gate .go[data-act="tk-check"]:not([disabled])').count() == 1
        assert _visible_go(page) == 1 and _overflow(page) <= 0
        assert not errs, errs
    finally:
        ctx.close()
    _fn(c, ticket_check=True)
    ctx, page, errs = _phone(browser, base, 412)
    try:
        page.wait_for_selector('.tkbtn[data-act="tk-check"]')
        assert page.locator('[data-act="digit"]').count() > 0 and page.locator(".tkbtn").count() == 1
        assert not errs, errs
    finally:
        ctx.close()
        _fn_reset(c)


@pytest.mark.parametrize("width", [412, 360])
def test_admin_device_functions_dialog(server, browser, width):  # noqa: F811
    """T80: Funktionen in der Geräteliste als Marken; «ändern» öffnet das Fenster; «Nicht bestellen» geht nur mit
    einer Ticketfunktion, die Gästeanzeige nur mit Bestellen."""
    base, c, show = server
    ctx = browser.new_context(viewport={"width": width, "height": 892})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#devices/list")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector('.fn-edit[data-fn="dev-t"]')
        cell = page.locator('td.d-fn:has([data-fn="dev-t"])')
        assert "Am Tisch" in cell.inner_text() and "Ticketkasse" in cell.inner_text()
        page.click('.fn-edit[data-fn="dev-t"]')
        page.wait_for_selector("dialog.fn-dlg[open]")
        dlg = page.locator("dialog.fn-dlg[open]")
        assert dlg.locator('[value="none"]').is_enabled()
        dlg.locator('.fn-row:has([name="ticket_sell"]) .sw').click()                  # nur noch Kontrolle
        dlg.locator('.fn-row:has([name="ticket_check"]) .sw').click()                 # keine Ticketfunktion mehr
        assert dlg.locator('[value="none"]').is_disabled()
        dlg.locator('.fn-row:has([name="ticket_check"]) .sw').click()
        dlg.locator('[value="none"]').check()
        assert dlg.locator('[name="guest"]').is_disabled()
        box = dlg.bounding_box()
        assert box and box["x"] >= 0 and box["x"] + box["width"] <= width
        dlg.locator('[data-dlg="save"]').click()
        page.wait_for_selector("dialog.fn-dlg", state="detached")
        _until(page, "!document.querySelector('td.d-fn [data-fn=\"dev-t\"]')?.closest('td').innerText.includes('Am Tisch')")
        txt = cell.inner_text()
        assert "Ticketkontrolle" in txt and "Ticketkasse" not in txt
        d = c.get("/api/admin/devices/functions", auth=AUTH).json()["devices"]["dev-t"]
        assert (d["order"], d["ticket_sell"], d["ticket_check"], d["guest"]) == ("none", False, True, False)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()
        _fn_reset(c)



@pytest.mark.parametrize("width", [412, 360])
def test_gate_view_free_pass(server, browser, width):  # noqa: F811
    """T88: Einlass zeigt die laufende Vorstellung mit Zählern; ein Freibillett-Scan zeigt die Eintritte gross und
    landet unter «Zuletzt». Der Scanner wird im Test direkt aufgerufen (keine Kamera)."""
    base, c, show = server
    shows = c.post("/api/admin/tickets/shows", auth=AUTH, json={"day": festtag(), "time": "23:59",
                                                                "title": "Heute"}).json()["shows"]
    sid = next(s["id"] for s in shows if s["title"] == "Heute")
    c.post("/api/admin/tickets/free", auth=AUTH, json={"count": 1, "entries": 3})
    fid = c.get("/api/admin/tickets/free", auth=AUTH).json()["passes"][-1]["id"]
    with sqlite3.connect(_DB["path"]) as con:                               # die Verwaltung zeigt den Code nie
        code = "festpos-free:" + con.execute("SELECT code FROM ticket_free WHERE id=?", (fid,)).fetchone()[0]
    _fn(c, order="none", ticket_check=True)
    ctx, page, errs = _phone(browser, base, width)
    try:
        page.wait_for_selector(".tk-gate .tk-gstat")
        assert "Heute" in page.inner_text(".tk-gstat")
        page.evaluate("""(code) => { const el = document.createElement('div'); el.className = 'scan';
          el.innerHTML = '<div class="ean-res" id="ean-res" hidden></div><button class="go" id="ean-done"></button>';
          document.body.appendChild(el); const me = { el, n: 0, last: '', lastAt: 0 }; scan = me; return tkCheckHit(me, code); }""", code)
        _until(page, "document.querySelector('#ean-res b.tk-big')")
        assert "3 Eintritte" in page.inner_text("#ean-res")
        assert _overflow(page) <= 0
        page.evaluate("scan = null; document.querySelector('.scan').remove(); tkCheckView()")
        page.wait_for_selector(".tk-glist li")
        assert "3 Eintritte" in page.inner_text(".tk-glist li")
        _until(page, "document.querySelector('#tk-free')?.textContent === '3'")
        assert _visible_go(page) == 1 and _overflow(page) <= 0
        assert not errs, errs
    finally:
        ctx.close()
        c.delete(f"/api/admin/tickets/shows/{sid}", auth=AUTH)
        _fn_reset(c)


def test_tablet_landscape_side_column(server, browser):  # noqa: F811
    """T86: Tablet quer – Plan links, rechts eine feste Spalte statt der Blätter: Auswahl mit ✕, Anzahl pro Kategorie,
    Total und ein grüner Knopf «Bezahlen»; eine Reservation erscheint rechts, der Plan bleibt sichtbar. Gedreht: Blatt."""
    base, c, show = server
    c.put("/api/admin/tickets/settings", auth=AUTH, json=BASE)
    d = c.get(f"/api/tickets/show/{show['id']}", headers=_headers("XCover 1")).json()
    free = [x for x in d["seats"] if x not in d["taken"]][-5:]               # andere Tests nehmen die vorderen
    res, a, b, x = free[:2], free[2], free[3], free[4]
    r = c.post("/api/tickets/reservations", headers=_headers("XCover 1"),
               json={"show_id": show["id"], "name": "Quer", "seats": res})
    assert r.status_code == 200, r.text
    rid = next(x["id"] for x in r.json()["reservations"] if x["name"] == "Quer")
    ctx = browser.new_context(viewport={"width": 1280, "height": 800}, extra_http_headers=_headers("XCover 1"), has_touch=True)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Kasse 1'))")
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/index.html")
        page.click(".tkbtn")
        page.wait_for_selector(".tk-show")
        page.click('.view .go[data-act="tk-choose"]')
        page.wait_for_selector(".tk-wide .tk-side #tkq")
        assert page.locator(".tk-side .tk-hint").count() == 1 and _visible_go(page) == 1
        for s in (a, b, x):
            page.click(f'.tk-s[data-t="{s}"]')
        _until(page, "document.querySelectorAll('#tkpanel .tk-chip').length === 3")
        assert page.locator(".sheet").count() == 0                          # kein Blatt: der Plan bleibt bedienbar
        page.locator('#tkpanel [data-act="tk-cnt"][data-d="1"]').first.click()   # 1 × Kinder
        _until(page, "document.querySelector('#tkpanel .tk-fix')?.textContent === '2'")
        assert "60.00" in page.inner_text("#tkpanel .tk-tot") and "60.00" in page.inner_text('#tkpanel .go')
        page.click(f'#tkpanel [data-act="tk-unsel"][data-t="{x}"]')            # ✕: Platz weg, Kinder bleibt
        _until(page, "document.querySelectorAll('#tkpanel .tk-chip').length === 2")
        assert page.locator(f'.tk-s[data-t="{x}"].sel').count() == 0
        assert "35.00" in page.inner_text("#tkpanel .tk-tot")
        assert _visible_go(page) == 1
        page.set_viewport_size({"width": 800, "height": 1280})               # gedreht: wie am Handy, als Blatt
        page.wait_for_selector(".sheet .tk-cnt")
        assert "35.00" in page.inner_text(".sheet .tk-tot") and page.locator(".tk-side").count() == 0
        page.set_viewport_size({"width": 1280, "height": 800})
        page.wait_for_selector("#tkpanel .tk-chip")
        assert page.locator(".sheet").count() == 0
        page.click(f'.tk-s[data-t="{res[0]}"]')                                    # Reservation: rechts, Auswahl weg
        page.wait_for_selector("#tkpanel .tk-rs")
        assert "Quer" in page.inner_text("#tkpanel") and page.locator(".tk-s.sel").count() == 0
        page.click('#tkpanel [data-act="tk-sell-res"]')
        page.wait_for_selector('#tkpanel [data-act="tk-side-back"]')
        assert "50.00" in page.inner_text("#tkpanel .go")
        page.click('#tkpanel [data-act="tk-side-back"]')
        page.wait_for_selector("#tkpanel .tk-rs")
        assert _visible_go(page) == 1 and _overflow(page) <= 0
        assert not errs, errs
        # Verkauf gebucht, aber die Antwort kommt nicht an: rechts bleibt derselbe Verkauf zum Wiederholen
        page.click(f'.tk-s[data-t="{x}"]')
        page.wait_for_selector('#tkpanel [data-act="tk-sell-go"]')

        def lost(route):
            route.fetch()                                                    # der Pi bucht …
            route.abort()                                                    # … die Antwort geht verloren
        page.route("**/api/tickets/sell", lost)
        page.click('#tkpanel [data-act="tk-sell-go"]')
        page.wait_for_selector(f'.tk-s[data-t="{x}"].sold')                   # neu geladen: Platz ist verkauft
        assert x in page.inner_text("#tkpanel") and page.locator('#tkpanel [data-act="tk-sell-go"]').count() == 1
        assert page.locator('#tkpanel [data-act="tk-cnt"]:not([disabled])').count() == 0   # Anzahl fest bis geklärt
        page.click(f'.tk-s[data-t="{res[0]}"]')                                    # Reservation antippen: Verkauf bleibt
        assert x in page.inner_text("#tkpanel") and page.locator('#tkpanel [data-act="tk-sell-go"]').count() == 1
        asked = []
        page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))   # «Zurück»: nur auf Nachfrage verwerfen
        page.click('#tkpanel [data-act="tk-side-back"]')
        assert asked and x in page.inner_text("#tkpanel") and page.locator('#tkpanel [data-act="tk-sell-go"]').count() == 1
        page.unroute("**/api/tickets/sell")
        errs.clear()                                                         # abgebrochene Anfragen melden Fehler
        page.click('#tkpanel [data-act="tk-sell-go"]')                       # gleiche Nummer: kein zweiter Verkauf
        _until(page, "S.view === 'pay'")
        assert c.get(f"/api/tickets/show/{show['id']}", headers=_headers("XCover 1")).json()["taken"][x]["s"] == "sold"
        assert not errs, errs
    finally:
        ctx.close()
        c.delete(f"/api/tickets/reservations/{rid}", headers=_headers("XCover 1"))


@pytest.mark.parametrize("width", [1300, 360])
def test_admin_free_passes(server, browser, width):  # noqa: F811
    """T88: Ticketing › Freibillette – erstellen (ohne Namen), Gestaltung mit Vorschau (QR-Code, Eintritte), Drucken."""
    base, c, show = server
    ctx = browser.new_context(viewport={"width": width, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#tickets/free")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector("#fb-create")
        before = len(c.get("/api/admin/tickets/free", auth=AUTH).json()["passes"])
        page.fill("#fb-count", "2")
        page.fill("#fb-entries", "4")
        page.click("#fb-create")
        _until(page, f"document.querySelectorAll('.fb-tbl tbody tr').length === {before + 2}")
        passes = c.get("/api/admin/tickets/free", auth=AUTH).json()["passes"]
        assert [p["entries"] for p in passes[-2:]] == [4, 4] and passes[-1]["name"] is None
        assert page.evaluate("document.querySelector('#fb-all').indeterminate") == (before > 0)   # nur die neuen gewählt
        page.fill("#fb-count", "7")
        page.select_option("#fb-filter", "blocked")                         # Filter: nur die Liste neu, Formular bleibt
        assert page.input_value("#fb-count") == "7"
        page.select_option("#fb-filter", "all")
        _until(page, f"document.querySelectorAll('#fb-rows tr').length === {before + 2}")
        page.click('[data-part="design"]')
        page.wait_for_selector("#fb-prev svg path")                         # QR-Code in der Vorschau
        assert "EINTRITTE" in page.inner_text("#fb-prev")
        page.select_option("#fb-format", "label")
        page.wait_for_selector("#fb-bar-save:not([hidden])")
        page.on("dialog", lambda d: d.dismiss())                             # «Ungespeicherte Änderungen verlassen?» – nein
        page.click('.tabs [data-tab="cats"]')
        assert page.locator("#fb-bar-save:not([hidden])").count() == 1
        page.click('[data-act="fb-discard"]')
        # Speichern dauert; inzwischen eine Vorlage gewählt: die Vorlage bleibt als Entwurf, nichts geht verloren
        page.click("#fb-bar")
        held: list = []
        page.route("**/tickets/free/design", lambda route: held.append(route))
        page.click('[data-act="fb-save"]')
        for _ in range(100):                                                 # bis die Anfrage zurückgehalten ist
            if held:
                break
            page.wait_for_timeout(20)
        assert len(held) == 1
        tpl = page.eval_on_selector("#fb-tpl", "s => s.options[s.options.length - 1].value")
        page.select_option("#fb-tpl", tpl)
        draft = page.evaluate("JSON.stringify([...document.querySelectorAll('#fb-blocks .bk-item b')].map(b => b.textContent))")
        page.evaluate("document.querySelectorAll('.toast').forEach(e => e.remove())")   # nur die Meldung vom Speichern
        held[0].continue_()
        page.wait_for_selector(".toast")
        page.unroute("**/tickets/free/design")
        assert page.locator("#fb-bar-save:not([hidden])").count() == 1
        assert page.evaluate("JSON.stringify([...document.querySelectorAll('#fb-blocks .bk-item b')].map(b => b.textContent))") == draft
        page.click('[data-act="fb-discard"]')
        page.click('[data-part="print"]')
        page.wait_for_selector('[data-act="fb-pdf"]')
        with page.expect_download() as dl:
            page.click('[data-act="fb-test"]')
        assert dl.value.suggested_filename.endswith(".pdf")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()


def test_gate_ticket_for_other_day_needs_confirmation(server, browser):  # noqa: F811
    """R10: Ein Ticket für einen anderen Tag wird beim Einlass nicht entwertet; erst «Trotzdem einlassen» lässt ein."""
    base, c, show = server
    _fn(c, order="none", ticket_check=True, ticket_sell=True)
    ctx, page, errs = _phone(browser, base)
    try:
        _until(page, "typeof tkCheckHit === 'function' && !!document.querySelector('#app *')")
        sold = page.evaluate("""(sid) => fetch('/api/tickets/sell', {method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({client_uuid: 'r10-' + Date.now(), show_id: sid, seats: ['9']})}).then((r) => r.status)""", show["id"])
        assert sold == 200, sold
        with sqlite3.connect(_DB["path"]) as con:
            code = con.execute("SELECT code FROM ticket_seats WHERE show_id=? AND seat='9'", (show["id"],)).fetchone()[0]
        page.evaluate("""(code) => { const el = document.createElement('div'); el.className = 'scan';
          el.innerHTML = '<div class="ean-res" id="ean-res" hidden></div><button class="go" id="ean-done"></button>';
          document.body.appendChild(el); const me = { el, n: 0, last: '', lastAt: 0 }; scan = me; return tkCheckHit(me, 'festpos-ticket:' + code); }""", code)
        page.wait_for_selector("#ean-res.bad [data-tk-other]")
        assert "anderen Tag" in page.inner_text("#ean-res")
        with sqlite3.connect(_DB["path"]) as con:
            assert con.execute("SELECT used_at FROM ticket_seats WHERE code=?", (code,)).fetchone()[0] is None
        page.click("#ean-res [data-tk-other]")
        page.wait_for_selector("#ean-res.ok")
        assert "Gültig" in page.inner_text("#ean-res") and _overflow(page) <= 0
        with sqlite3.connect(_DB["path"]) as con:
            assert con.execute("SELECT used_at FROM ticket_seats WHERE code=?", (code,)).fetchone()[0]
        assert not errs, errs
    finally:
        page.evaluate("scan = null; document.querySelector('.scan')?.remove()")
        ctx.close()
        _fn_reset(c)
