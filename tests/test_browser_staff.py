"""Persönliche Anmeldung am Handheld (static/app/staff.js): Namen als Kacheln, PIN, Name im Kopf, Abmelden; «Neu hier?»
mit Freigabe durch die Festleitung am selben Gerät; erste Anmeldung ohne PIN; Festleitung erfasst eine Person;
passt auf 360 px."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_kasse import PHONE  # noqa: E402
from tests.test_browser_p4 import _start, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("staff"), target="tests.asgi_testphone:app")
    r = c.put("/api/admin/settings", auth=AUTH, json={"staff_login": True, "staff_pin_len": 4, "tutorial_auto": False})
    assert r.status_code == 200, r.text
    ids = {}
    for name, short, role, pin in (("Anna", "AM", "service", "2580"), ("Anna", "AB", "storno", "2580"),
                                   ("Lea", "LE", "lead", "9752"), ("Ohnepin", "OP", "service", None)):
        body = {"name": name, "short": short, "role": role, **({"pin": pin} if pin else {})}
        j = c.post("/api/admin/staff", auth=AUTH, json=body).json()
        ids[short] = j["id"]
        if not pin:
            ids["code:" + short] = j["start_code"]                     # Start-Code für die erste PIN (R56)
    yield base, c, ids
    proc.terminate()
    proc.wait(10)


def _page(browser, base, width=360):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 780}, extra_http_headers=PHONE)
    page = ctx.new_page()
    page.goto(base + "/index.html")
    page.wait_for_selector("#lock .sl-p")
    return ctx, page


def _pin(page, pin):
    for d in pin:
        page.click(f'#lock [data-act="sl-d"][data-d="{d}"]')


def test_login_logout(server, browser):  # noqa: F811
    base, c, ids = server
    ctx, page = _page(browser, base)
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    tiles = page.locator("#lock .sl-p").all_inner_texts()
    assert any("AM" in x for x in tiles) and any("LE" in x for x in tiles)
    _shot(page, "pick")
    page.click(f'#lock .sl-p[data-id="{ids["AM"]}"]')
    assert "Anna (AM)" in page.inner_text("#lock .table-display")
    _pin(page, "1111")
    _until(page, "document.getElementById('pinmsg').textContent.includes('Falsche PIN')")
    _pin(page, "2580")
    _until(page, "!document.getElementById('lock')")
    assert page.inner_text("header .who") == "Anna (AM)"
    assert page.evaluate("JSON.parse(localStorage.getItem('festpos.staff')).short") == "AM"
    # Einstellungen: angemeldete Person, Abmelden
    page.click("header .who")
    assert "Anna (AM)" in page.inner_text(".sheet .sl-me")
    page.click('.sheet [data-act="st-logout"]')
    page.wait_for_selector("#lock .sl-p")
    assert "Zuletzt an diesem Gerät" in page.inner_text("#lock")
    ctx.close()


def test_enrol_and_approve_here(server, browser):  # noqa: F811
    base, c, ids = server
    ctx, page = _page(browser, base)
    page.click('#lock [data-act="sl-new"]')
    page.fill("#slname", "Nora")
    page.fill("#slshort", "am")
    page.click('#lock [data-act="sl-enrol-next"]')
    assert "schon vergeben" in page.inner_text("#pinmsg")
    page.fill("#slshort", "no")
    page.click('#lock [data-act="sl-enrol-next"]')
    _pin(page, "1234")
    assert "einfach" in page.inner_text("#pinmsg")
    _pin(page, "4826")
    _pin(page, "4826")
    page.wait_for_selector('#lock [data-act="sl-approve"]')
    _shot(page, "wait")
    page.click('#lock [data-act="sl-approve"]')
    page.click(f'#lock .sl-p[data-id="{ids["LE"]}"]')
    _pin(page, "9752")
    _until(page, "!document.getElementById('lock')")
    assert page.inner_text("header .who") == "Nora"
    people = c.get("/api/admin/staff", auth=AUTH).json()["people"]
    assert next(p for p in people if p["short"] == "NO")["state"] == "active"
    ctx.close()


def test_first_login_sets_pin(server, browser):  # noqa: F811
    base, c, ids = server
    ctx, page = _page(browser, base)
    page.click(f'#lock .sl-p[data-id="{ids["OP"]}"]')
    assert "Start-Code" in page.inner_text("#lock .table-display")              # R56: zuerst der Start-Code
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    code = ids["code:OP"]
    _pin(page, f"{(int(code) + 1) % 1000000:06d}")
    _until(page, "document.getElementById('pinmsg').textContent.includes('stimmt nicht')")
    assert "Start-Code" in page.inner_text("#lock .table-display")
    _pin(page, code)
    _until(page, "document.querySelector('#lock .table-display').textContent.includes('Neue PIN')")
    assert "Start-Code stimmt" in page.inner_text("#lock .sl-hint")
    _shot(page, "code")
    _pin(page, "3691")
    _pin(page, "3692")
    assert "stimmen nicht" in page.inner_text("#pinmsg")
    _pin(page, "3691")
    _pin(page, "3691")
    _until(page, "!document.getElementById('lock')")
    assert page.inner_text("header .who") == "Ohnepin"
    ctx.close()


def test_lead_adds_person(server, browser):  # noqa: F811
    base, c, ids = server
    ctx, page = _page(browser, base)
    page.click(f'#lock .sl-p[data-id="{ids["LE"]}"]')
    _pin(page, "9752")
    _until(page, "!document.getElementById('lock')")
    page.click("header .who")
    page.click('.sheet [data-act="st-admin"]')
    page.wait_for_selector('.sheet [data-act="st-add"]')
    page.click('.sheet [data-act="st-add"]')
    page.fill("#stname", "Tim")
    page.fill("#stshort", "ti")
    roles = page.locator('.sheet [data-act="st-add-role"]')
    assert roles.count() == 3 and "Einlass" in roles.nth(2).inner_text()           # T88: Rolle «Einlass»
    assert page.evaluate("[...document.querySelectorAll('.sheet [data-act=\"st-add-role\"]')]"
                         ".every(b => b.scrollWidth <= b.clientWidth + 1)")          # nichts abgeschnitten
    page.click('.sheet [data-act="st-add-role"][data-v="storno"]')
    page.click('.sheet [data-act="st-add-next"]')
    for pin in ("7410", "7410"):
        for d in pin:
            page.click(f'.sheet [data-act="st-d"][data-d="{d}"]')
    _until(page, "!!document.querySelector('.sheet [data-act=\"st-person\"]') && document.querySelector('.sheet').textContent.includes('Tim')")
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    _shot(page, "lead")
    people = c.get("/api/admin/staff", auth=AUTH).json()["people"]
    tim = next(p for p in people if p["short"] == "TI")
    assert tim["role"] == "storno" and tim["has_pin"] and tim["created_at"]
    # PIN zurücksetzen: der Start-Code erscheint nur hier (R56)
    page.on("dialog", lambda d: d.accept())
    page.click(f'.sheet [data-act="st-person"][data-id="{tim["id"]}"]')
    page.click('.sheet [data-act="st-reset"]')
    _until(page, "!!document.querySelector('.sheet output.num')")
    shown = page.inner_text(".sheet output.num").replace(" ", "")
    assert len(shown) == 6 and shown.isdigit() and "Tim · TI" in page.inner_text(".sheet h2")
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    page.click('.sheet [data-act="st-admin"]')
    page.click(f'.sheet [data-act="st-person"][data-id="{tim["id"]}"]')
    page.click('.sheet [data-act="st-code"]')                          # verloren: neuer Code
    _until(page, "!!document.querySelector('.sheet output.num')")
    new = page.inner_text(".sheet output.num").replace(" ", "")
    assert c.post("/api/phone/staff/check-code", json={"id": tim["id"], "code": new},
                  headers={"X-Test-Cert": "XCover 1"}).status_code == 200
    ctx.close()


def _shot(page, name, **kw):
    """Bildschirmfoto zum Anschauen, nur mit FESTPOS_SHOTS=/ordner (sonst keine Dateien ausserhalb von tmp_path)."""
    import os
    if os.environ.get("FESTPOS_SHOTS"):
        page.screenshot(path=os.path.join(os.environ["FESTPOS_SHOTS"], f"staff-{name}.png"), **kw)


def test_admin_page(server, browser):  # noqa: F811
    base, c, ids = server
    c.post("/api/phone/staff/enrol", json={"name": "Wartend", "short": "WA", "pin": "4826"},
           headers={"X-Test-Cert": "XCover 1"})
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    page.goto(base + "/admin.html#staff")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#main tr[data-sid]")
    txt = page.inner_text("#main")
    assert "wartet auf Freigabe" in txt or "Anfrage wartet" in txt
    assert "auf dem Bon «Anna (AM)»" in txt
    _shot(page, "admin", full_page=True)
    page.click("#main .s-approve")
    _until(page, "!document.querySelector('#main .s-approve')")
    # Person ohne PIN erfassen: der Start-Code erscheint im Fenster (R56); «Neuer Start-Code» in der Liste
    page.click("#staff-add")
    page.fill('dialog input[name="name"]', "Neu")
    page.fill('dialog input[name="short"]', "nu")
    page.click('dialog [data-dlg="save"]')
    _until(page, "!!document.querySelector('dialog .kr-key')")
    assert "Neu · NU" in page.inner_text("dialog h3")
    assert len(page.inner_text("dialog .kr-key").replace(" ", "")) == 6
    page.click("dialog .dlg-foot .pri")
    _until(page, "!document.querySelector('dialog') && !!document.querySelector('#main .s-code')")
    assert "Code bis" in page.inner_text("#main")
    page.click("#main .s-code")
    _until(page, "!!document.querySelector('dialog .kr-key')")
    page.click("dialog .dlg-foot .pri")
    people = c.get("/api/admin/staff", auth=AUTH).json()["people"]
    assert next(p for p in people if p["short"] == "WA")["state"] == "active"
    # Seite «Personal» im Menü nur mit eingeschalteter persönlicher Anmeldung
    assert page.locator('.side button[data-page="staff"]').count() == 1
    c.put("/api/admin/settings", auth=AUTH, json={"staff_login": False})
    page.goto(base + "/admin.html#overview")
    page.reload()                                                     # nur der Anker ändert: neu laden (Menü neu)
    page.wait_for_selector(".side")
    assert page.locator('.side button[data-page="staff"]').count() == 0
    c.put("/api/admin/settings", auth=AUTH, json={"staff_login": True})
    ctx.close()


def test_person_switch_while_sending(server, browser):  # noqa: F811
    """Review: Wechselt die Person, während eine Bestellung noch beim Server ist, bleibt der Warenkorb der neuen Person
    unberührt, und der Verlauf trägt den gesendeten Tisch."""
    from tests.test_browser_p4 import _open_table
    base, c, ids = server
    ctx, page = _page(browser, base, width=412)
    page.click(f'#lock .sl-p[data-id="{ids["AM"]}"]')
    _pin(page, "2580")
    _until(page, "!document.getElementById('lock')")
    pid = c.get("/api/bootstrap").json()["products"][0]["id"]
    # Warenkorb der anderen Person (Anna AB) liegt schon im Gerät
    page.evaluate(f"localStorage.setItem('festpos.cart.s{ids['AB']}', "
                  f"JSON.stringify({{'p{pid}': {{pid: {pid}, q: 3, opts: [], note: ''}}}}))")
    held = []
    page.route("**/api/orders", lambda route: held.append(route))
    _open_table(page, "7")
    page.click(".grid .tile >> nth=0")
    page.click("#send")
    for _ in range(30):
        if held:
            break
        page.wait_for_timeout(50)
    assert held, "Bestellung nicht abgefangen"
    # während die Bestellung wartet: eine andere Person übernimmt das Gerät
    page.evaluate(f"staffUse({{id: {ids['AB']}, name: 'Anna', short: 'AB', label: 'Anna (AB)', role: 'storno', "
                  "token: 'x', exp: Date.now() + 3600000}, false)")
    held[0].continue_()
    _until(page, "JSON.parse(localStorage.getItem('festpos.history') || '[]').length > 0", 8000)
    assert page.evaluate("JSON.parse(localStorage.getItem('festpos.history'))[0].table") == "7"
    # auf dem Server gehört die Bestellung der Person, die sie aufgenommen hat (Anna AM), nicht der neuen
    _until(page, "JSON.parse(localStorage.getItem('festpos.outbox') || '[]').length === 0", 8000)
    orders = c.get("/api/admin/orders", auth=AUTH).json()
    rows = orders["orders"] if isinstance(orders, dict) else orders
    mine = [o for o in rows if o.get("table_label", o.get("table")) == "7"]
    assert mine and all(o["device"].endswith("(Anna (AM))") for o in mine), mine   # «XCover 1 (Anna (AM))»
    cart_ab = page.evaluate(f"JSON.parse(localStorage.getItem('festpos.cart.s{ids['AB']}') || '{{}}')")
    assert cart_ab.get(f"p{pid}", {}).get("q") == 3                    # Warenkorb der neuen Person unberührt
    assert page.evaluate(f"localStorage.getItem('festpos.cart.s{ids['AM']}')") in ("{}", None)   # gesendeter geleert
    ctx.close()


def test_old_pin_length_still_works(server, browser):  # noqa: F811
    """PIN-Länge in der Verwaltung von 4 auf 6 geändert: wer eine 4-stellige PIN hat, meldet sich weiter mit 4 an."""
    base, c, ids = server
    assert c.put("/api/admin/settings", auth=AUTH, json={"staff_pin_len": 6}).status_code == 200
    try:
        ctx, page = _page(browser, base)
        page.click(f'#lock .sl-p[data-id="{ids["AM"]}"]')
        assert page.inner_text("#pinout") == "○○○○"                     # 4 Stellen, nicht 6
        _pin(page, "2580")
        _until(page, "!document.getElementById('lock')")
        ctx.close()
    finally:
        c.put("/api/admin/settings", auth=AUTH, json={"staff_pin_len": 4})


def test_login_when_pi_answers_with_error(server, browser):  # noqa: F811
    """R82: antwortet der Pi mit 5xx (Neustart, Leaderwechsel), meldet sich an, wer an diesem Gerät schon angemeldet
    war – wie ohne Verbindung. 429 (Sperre nach falschen PINs) bleibt eine Sperre."""
    base, c, ids = server
    ctx, page = _page(browser, base)
    page.click(f'#lock .sl-p[data-id="{ids["AM"]}"]')
    _pin(page, "2580")
    _until(page, "!document.getElementById('lock')")
    page.click("header .who")
    page.click('.sheet [data-act="st-logout"]')
    page.wait_for_selector("#lock .sl-p")
    status = {"code": 503}
    page.route("**/api/phone/staff/login", lambda route: route.fulfill(
        status=status["code"], content_type="application/json", body='{"detail": "Pi antwortet nicht"}'))
    page.click(f'#lock .sl-p[data-id="{ids["AM"]}"]')
    _pin(page, "1111")
    _until(page, "document.getElementById('pinmsg').textContent.includes('Falsche PIN')")
    _pin(page, "2580")
    _until(page, "!document.getElementById('lock')")
    assert page.inner_text("header .who") == "Anna (AM)"
    page.click("header .who")
    page.click('.sheet [data-act="st-logout"]')
    page.wait_for_selector("#lock .sl-p")
    status["code"] = 429
    page.click(f'#lock .sl-p[data-id="{ids["AM"]}"]')
    _pin(page, "2580")
    _until(page, "document.getElementById('pinmsg').textContent.includes('Pi antwortet nicht')")
    assert page.locator("#lock").count() == 1
    ctx.close()


def test_pass_rejected_shows_login(server, browser):  # noqa: F811
    """R7: nimmt der Pi den Ausweis nicht mehr (hier: Person gesperrt), zeigt die App bei einer Aktion, die es nur
    mit Verbindung gibt, wieder die Anmeldung."""
    base, c, ids = server
    ctx, page = _page(browser, base)
    page.click(f'#lock .sl-p[data-id="{ids["AB"]}"]')
    _pin(page, "2580")
    _until(page, "!document.getElementById('lock')")
    # späte Ablehnung eines älteren Ausweises: die neue Anmeldung bleibt
    assert page.evaluate("staffRejected(new Response(JSON.stringify({ detail: { code: 'staff_login' } })), 'alt')"
                         ".then(() => !document.getElementById('lock'))")
    assert c.put(f"/api/admin/staff/{ids['AB']}", auth=AUTH, json={"action": "block"}).status_code == 200
    try:
        page.evaluate("api('/api/orders/receipt', { method: 'POST', body: '{}' })")
        _until(page, "!!document.querySelector('#lock .table-display')")
        assert "Anna (AB)" in page.inner_text("#lock .table-display")
    finally:
        c.put(f"/api/admin/staff/{ids['AB']}", auth=AUTH, json={"action": "unblock"})
    ctx.close()
