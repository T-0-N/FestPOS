"""T91 im Browser: Mitteilung vom Handheld – Menü «Mitteilung senden» nur für Handhelds, die dürfen; Formular (Text mit
Zähler, An Alle / Ein Gerät, Gilt), ein grüner Knopf, 412 und 360 px; das Ziel zeigt die Mitteilung mit Absender.
Verwaltung: Rollen, die senden dürfen (Kasse & App › Bestell-App). Wird übersprungen ohne Playwright/Chromium."""
from __future__ import annotations

import sqlite3

import pytest

pytest.importorskip("playwright.sync_api")

from tests.asgi_testphone import serial_of  # noqa: E402
from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("mitteilung")
    proc, base, c = _start(tmp, target="tests.asgi_testphone:app")
    with sqlite3.connect(tmp / "b.db") as con:
        for name, dev in (("XCover 1", "dev-m1"), ("XCover 9", "dev-m9")):
            con.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
                        "VALUES (?, ?, '2026-01-01T10:00:00', '2036-01-01', ?)", (name, format(serial_of(name), "x"), dev))
    yield base, c
    proc.terminate()
    proc.wait(10)


def _phone(browser, base, cert, width):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 892}, has_touch=True,
                              extra_http_headers={"X-Test-Cert": cert, "X-Test-Client": "192.168.55.101"})
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Anna'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    return ctx, page, errs


@pytest.mark.parametrize("width", [412, 360])
def test_send_from_handheld_and_receive(server, browser, width):  # noqa: F811
    base, c = server
    assert c.put("/api/admin/devices/functions/dev-m1", auth=AUTH, json={"order": "table", "messages": True}).status_code == 200
    ctx, page, errs = _phone(browser, base, "XCover 1", width)
    try:
        _until(page, "S.msgSend === true")
        page.click('[data-act="settings"]')
        page.wait_for_selector(".sheet .msg-new")
        assert page.locator(".sheet .actions button").first.get_attribute("data-act") == "msg-new"   # zuoberst
        page.click(".sheet .msg-new")
        page.wait_for_selector("#msgtext")
        text = f"Raclette ist aus ({width})"
        page.fill("#msgtext", text)
        assert page.inner_text("#msgcount") == f"{len(text)} / 200"
        _until(page, "!document.querySelector('[data-act=\"msg-to\"][data-v=\"one\"]').disabled")
        page.click('[data-act="msg-to"][data-v="one"]')
        assert page.locator("#msgdev option").all_inner_texts() == ["XCover 9"]
        assert page.input_value("#msgtext") == text                                  # Text bleibt beim Umschalten
        page.click('[data-act="msg-min"][data-v="15"]')
        assert page.get_attribute('[data-act="msg-min"][data-v="15"]', "aria-pressed") == "true"
        assert page.locator(".sheet .go").count() == 1
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.click('[data-act="msg-send"]')
        page.wait_for_selector(".sheet-bg", state="detached")
        assert not errs, errs
    finally:
        ctx.close()
    m = next(x for x in c.get("/api/admin/messages", auth=AUTH).json()["messages"] if x["text"] == text)
    assert (m["target"], m["from_device"]) == ("dev-m9", "XCover 1")
    ctx, page, errs = _phone(browser, base, "XCover 9", width)
    try:
        page.wait_for_selector(".sheet .msgtext", timeout=20000)
        _until(page, f"document.querySelector('.sheet .msgtext').textContent.includes({text!r})"
                     " || !!document.querySelector('[data-act=\"msg-ok\"]')")
        while page.inner_text(".sheet .msgtext") != text:                            # vorherige zuerst bestätigen
            page.click('[data-act="msg-ok"]')
            page.wait_for_selector(".sheet .msgtext", timeout=20000)
        assert "Handheld «XCover 1»" in page.inner_text(".sheet")
        assert not errs, errs
    finally:
        ctx.close()
    c.post(f"/api/admin/messages/{m['id']}/end", auth=AUTH)


def test_no_entry_without_right_and_roles_in_admin(server, browser):  # noqa: F811
    base, c = server
    c.put("/api/admin/devices/functions/dev-m1", auth=AUTH, json={"order": "table", "messages": False})
    ctx, page, errs = _phone(browser, base, "XCover 1", 360)
    try:
        _until(page, "S.msgSend === false")
        page.click('[data-act="settings"]')
        page.wait_for_selector(".sheet h2")
        assert page.locator(".sheet .msg-new").count() == 0
    finally:
        ctx.close()
    ctx = browser.new_context(viewport={"width": 360, "height": 892})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#pos/app")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector("fieldset.msg-roles")
        boxes = page.locator("fieldset.msg-roles input")
        assert [boxes.nth(i).is_checked() for i in range(4)] == [False, False, True, False]   # Standard: Festleitung
        page.locator("fieldset.msg-roles label").nth(1).click()                      # Bedienung + Storno dazu
        page.wait_for_selector("#appsettings [data-savebar]:not([hidden])")
        assert "Mitteilungen vom Handheld" in page.inner_text("#appsettings [data-savebar-what]")
        page.click("#appsettings [data-savebar-go]")
        _until(page, "!!document.querySelector('.toast:not(.bad)')")
        assert c.get("/api/admin/settings", auth=AUTH).json()["msg_roles"] == '["lead", "storno"]'
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()
