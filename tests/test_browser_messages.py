"""F6 im Browser: Mitteilung aus der Verwaltung erscheint am Handheld als Fenster mit «OK» (XCover-Grösse, auch 360 px),
«OK» meldet «gelesen», daneben tippen nennt «OK» (T74); Übersicht der Verwaltung mit Formular und Liste, das
Auffrischen löscht keinen angefangenen Text (T73). Wird übersprungen ohne Playwright/Chromium."""
from __future__ import annotations

import sqlite3

import pytest

pytest.importorskip("playwright.sync_api")

from tests.asgi_testphone import serial_of  # noqa: E402
from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402

PHONE = {"X-Test-Cert": "XCover 1", "X-Test-Client": "192.168.55.101"}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("msg")
    proc, base, c = _start(tmp, target="tests.asgi_testphone:app")
    with sqlite3.connect(tmp / "b.db") as con:            # ein Handheld mit Zertifikat: Ziel in der Auswahl
        con.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
                    "VALUES ('XCover 9', ?, '2026-01-01T10:00:00', '2036-01-01', 'dev-m9')", (format(serial_of("XCover 9"), "x"),))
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
    # T74: daneben getippt – das Fenster bleibt, der Hinweis nennt den Knopf, den es gibt (kein «Abbrechen»)
    page.mouse.click(5, 5)
    page.wait_for_selector(".sheet .sheet-warn")
    assert "OK, gelesen" in page.inner_text(".sheet .sheet-warn") and "Abbrechen" not in page.inner_text(".sheet")
    assert "hint" in page.get_attribute('[data-act="msg-ok"]', "class")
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
    # T73: die Übersicht frischt alle 5 s auf – der getippte Text bleibt, auch wenn das Feld den Fokus verliert
    page.wait_for_timeout(5600)
    assert page.input_value("#msgform [name=text]") == "Pause bis 20 Uhr"
    page.click("#main h2")
    page.wait_for_timeout(5600)
    assert page.input_value("#msgform [name=text]") == "Pause bis 20 Uhr"
    page.click("#msgform .btn.pri")
    _until(page, "document.querySelector('.msg-list')?.textContent.includes('Pause bis 20 Uhr')")
    # T73 (Review): zu tippen beginnen, während das Auffrischen noch lädt – auch dann bleibt der Text
    held, hold = [], {"on": True}
    busy: set = set()                                    # offene Anfragen der Verwaltung (Ende des Auffrischens)
    page.on("request", lambda r: busy.add(r) if "/api/admin/" in r.url else None)
    page.on("requestfinished", lambda r: busy.discard(r))
    page.on("requestfailed", lambda r: busy.discard(r))
    page.route("**/api/admin/stats", lambda r: held.append(r) if hold["on"] else r.continue_())
    for _ in range(80):                                  # nächster Durchlauf hängt beim Laden der Zahlen
        if held:
            break
        page.wait_for_timeout(100)
    assert held
    page.fill("#msgform [name=text]", "Während des Ladens")
    page.locator("#main h2").click()
    hold["on"] = False
    held.pop().continue_()
    for _ in range(100):                                 # alle Anfragen dieses Auffrischens beantwortet …
        if not busy:
            break
        page.wait_for_timeout(50)
    assert not busy, [r.url for r in busy]
    page.evaluate("new Promise((r) => setTimeout(r, 0))")   # … und ihre Auswertung (danach entscheidet busyInput)
    assert page.input_value("#msgform [name=text]") == "Während des Ladens"
    page.unroute("**/api/admin/stats")
    page.fill("#msgform [name=text]", "")
    # nur Ziel und Dauer geändert, kein Text: die Übersicht frischt weiter auf (steht nicht still) und behält beides
    tgt = page.evaluate("[...document.querySelectorAll('#msgform [name=target] option')].map((o) => o.value).find(Boolean) || ''")
    assert tgt, "kein Handheld als Ziel in der Auswahl"
    page.select_option("#msgform [name=target]", tgt)
    page.select_option("#msgform [name=minutes]", "30")
    page.evaluate("document.getElementById('msgform').dataset.old = '1'")
    page.locator("#main h2").click()
    _until(page, "document.getElementById('msgform') && !document.getElementById('msgform').dataset.old", 12000)
    assert page.input_value("#msgform [name=minutes]") == "30"
    assert page.input_value("#msgform [name=target]") == tgt
    page.locator(".msg-list li", has_text="Pause bis 20 Uhr").locator("[data-msg-end]").click()
    _until(page, "!document.querySelector('.msg-list li:not(.muted) [data-msg-end]') || "
                 "![...document.querySelectorAll('.msg-list li:not(.muted)')].some((l) => l.textContent.includes('Pause bis 20 Uhr'))")
    ctx.close()
