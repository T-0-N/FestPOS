"""F6 im Browser: Mitteilung aus der Verwaltung erscheint am Handheld als Fenster mit «OK» (XCover-Grösse, auch 360 px),
«OK» meldet «gelesen»; Übersicht der Verwaltung mit Formular und Liste. Wird übersprungen ohne Playwright/Chromium."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402

PHONE = {"X-Test-Cert": "XCover 1", "X-Test-Client": "192.168.55.101"}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("msg"), target="tests.asgi_testphone:app")
    yield base, c
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("width", [412, 360])
def test_message_on_phone_and_seen(server, browser, width):  # noqa: F811
    base, c = server
    ctx = browser.new_context(viewport={"width": width, "height": 892}, has_touch=True, extra_http_headers=PHONE)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Anna'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    text = f"Raclette ist aus ({width})"
    mid = c.post("/api/admin/messages", auth=AUTH, json={"text": text}).json()["id"]
    page.wait_for_selector(".sheet .msgtext", timeout=20000)
    assert page.inner_text(".sheet .msgtext") == text
    assert page.locator(".sheet .go").count() == 1                                   # ein grüner Hauptknopf
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.click('[data-act="msg-ok"]')
    page.wait_for_selector(".sheet-bg", state="detached")
    _until(page, f"(JSON.parse(localStorage.getItem('festpos.msgSeen') || '[]')).includes({mid})")
    import time
    for _ in range(50):                                  # Lesebestätigung kommt an (nachgeholt, falls offline)
        seen = {m["id"]: m for m in c.get("/api/admin/messages", auth=AUTH).json()["messages"]}[mid]["seen"]
        if seen:
            break
        time.sleep(0.2)
    assert len(seen) == 1 and "Anna" in seen[0]
    # nach dem nächsten Abfragen kommt sie nicht wieder (warten auf eine neue Antwort, nicht eine feste Zeit)
    with page.expect_response(lambda r: "/api/phone/status" in r.url and r.ok, timeout=20000):
        pass
    page.wait_for_timeout(300)                           # Antwort verarbeitet
    assert page.locator(".sheet .msgtext").count() == 0, (page.inner_text(".sheet"), page.evaluate("localStorage.getItem('festpos.msgSeen')"))
    assert not errs, errs
    assert c.post(f"/api/admin/messages/{mid}/end", auth=AUTH).status_code == 200    # für den nächsten Durchlauf
    ctx.close()


def test_admin_overview_card(server, browser):  # noqa: F811
    base, c = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900}, http_credentials={"username": "admin", "password": "geheim"})
    page = ctx.new_page()
    page.goto(base + "/admin.html")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#msgform")
    page.fill("#msgform [name=text]", "Pause bis 20 Uhr")
    page.click("#msgform .btn.pri")
    _until(page, "document.querySelector('.msg-list')?.textContent.includes('Pause bis 20 Uhr')")
    page.locator(".msg-list li", has_text="Pause bis 20 Uhr").locator("[data-msg-end]").click()
    _until(page, "!document.querySelector('.msg-list li:not(.muted) [data-msg-end]') || "
                 "![...document.querySelectorAll('.msg-list li:not(.muted)')].some((l) => l.textContent.includes('Pause bis 20 Uhr'))")
    ctx.close()
