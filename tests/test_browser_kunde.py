"""T70 im Browser: Handheld kassiert, die gekoppelte Gästeanzeige (kunde.html) zeigt schon beim Antippen den Warenkorb
(T90, «noch nicht bestellt»), dann «Zu bezahlen» mit Positionen, nach
«Gegeben» das Rückgeld, danach wieder Ruhe. Karte in der Verwaltung. 412 und 360 px, hell und dunkel.
Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import sqlite3

import pytest

pytest.importorskip("playwright.sync_api")

from tests.asgi_testphone import serial_of  # noqa: E402
from tests.test_browser_p4 import AUTH, _open_table, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_tabs import _phone  # noqa: E402
from tests.test_browser_receipt import _until  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("kunde")
    proc, base, c = _start(tmp, target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"payment_mode": "optional"})
    with sqlite3.connect(tmp / "b.db") as con:
        con.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, device_id) "
                    "VALUES ('XCover 1', ?, '2026-01-01T10:00:00', '2036-01-01', 'dev-k')", (format(serial_of("XCover 1"), "x"),))
    yield base, c
    proc.terminate()
    proc.wait(10)


def _overflow(page) -> int:
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


@pytest.mark.parametrize("width,scheme", [(412, "light"), (360, "dark")])
def test_display_follows_handheld(server, browser, width, scheme):  # noqa: F811
    base, c = server
    c.put("/api/admin/kunde", auth=AUTH, json={"devices": ["dev-k"]})
    ctx, page, errs = _phone(browser, base, width=width)
    dctx = browser.new_context(viewport={"width": width, "height": 892}, color_scheme=scheme)
    disp = dctx.new_page()
    derrs = _watch(disp)
    try:
        disp.goto(base + "/kunde.html?g=dev-k")
        disp.wait_for_selector(".kd-idle b")
        assert disp.inner_text(".kd-idle b") == "Willkommen!"
        page.reload()
        _open_table(page, "12")
        page.locator(".grid .tile").nth(0).click()
        page.locator(".grid .tile").nth(0).click()
        page.locator(".grid .tile").nth(1).click()
        disp.wait_for_selector(".kd-cart .kd-note", timeout=10000)          # T90: schon beim Antippen, noch nicht gesendet
        assert "noch nicht bestellt" in disp.inner_text(".kd-note") and disp.inner_text(".kd-top") == "Tisch 12"
        # die Anzeige holt den Stand jede Sekunde: warten, bis alle drei Tipps angekommen sind
        total = page.evaluate("chf(cartTotal())").replace("CHF", "").strip()
        _until(disp, "document.querySelectorAll('.kd-list > div').length === 2 && "
                     "document.querySelector('.kd-list').innerText.includes('2×') && "
                     f"document.querySelector('.kd-row.total b')?.textContent === {total!r}")
        assert _overflow(disp) <= 0
        page.click("#send")
        page.wait_for_selector("#payfoot")
        disp.wait_for_selector(".kd-pay b", timeout=10000)
        assert disp.inner_text(".kd-top") == "Tisch 12"
        assert disp.locator(".kd-list > div").count() == 2 and "2×" in disp.inner_text(".kd-list")
        due = disp.inner_text(".kd-pay b")
        assert due.startswith("CHF ")
        assert _overflow(disp) <= 0
        page.click('[data-act="given"] >> nth=1')                       # erster Schnellbetrag über dem Total
        disp.wait_for_selector(".kd-row.change b", timeout=10000)
        assert _overflow(disp) <= 0
        bg = disp.evaluate("getComputedStyle(document.body).backgroundColor")
        assert (bg == "rgb(0, 0, 0)") == (scheme == "dark")
        page.wait_for_timeout(700)
        page.click("#payfoot .go")                                       # «Bezahlt · weiter»
        disp.wait_for_selector(".kd-idle b", timeout=10000)
        assert [e for e in errs + derrs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
        dctx.close()


def test_display_not_paired_and_admin_card(server, browser):  # noqa: F811
    """Ohne Gästeanzeige: Hinweis auf der Anzeige. Eingeschaltet wird sie in der Geräteliste (Funktionen, T80); die Karte
    unter Kasse & App zeigt danach den Link zur Anzeige."""
    base, c = server
    c.put("/api/admin/kunde", auth=AUTH, json={"devices": []})
    ctx = browser.new_context(viewport={"width": 360, "height": 800})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/kunde.html?g=dev-k")
        page.wait_for_selector("#off:not([hidden])")
        assert "keine Gästeanzeige" in page.inner_text("#off")
        page.goto(base + "/admin.html#devices/list")
        page.fill("#user", "admin")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.click('[data-fn="dev-k"]')
        page.check("dialog[open] input[name=guest]")
        page.click('dialog[open] [data-dlg="save"]')
        page.wait_for_selector("dialog", state="detached")
        assert [d["id"] for d in c.get("/api/admin/kunde", auth=AUTH).json()["devices"] if d["on"]] == ["dev-k"]
        page.goto(base + "/admin.html#pos/kasse")
        page.reload()                                                       # nur der Hash wechselt: neu laden
        page.wait_for_selector('[data-card="kunde"]')
        page.click('[data-card="kunde"] summary')
        page.wait_for_selector('[data-card="kunde"] a[href*="kunde.html?g=dev-k"]')
        assert _overflow(page) <= 0
        assert "1 Handheld" in page.inner_text("#kst-kunde")
        assert [e for e in errs if "Failed to load resource" not in e and "404" not in e] == []
    finally:
        ctx.close()
