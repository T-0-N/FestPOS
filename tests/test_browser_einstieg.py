"""T62 im Browser: Karte «Erster Anlass» in der Übersicht, Vorlage der Preisliste mit Vorschau einlesen; 360 px.
Übersprungen ohne Playwright/Chromium."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("einstieg"))
    yield base, c
    proc.terminate()
    proc.wait(10)


def test_first_steps_and_template(server, browser):  # noqa: F811
    base, c = server
    ctx = browser.new_context(viewport={"width": 360, "height": 860})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#overview")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#first-steps")
    assert page.locator('#first-steps [data-step="closing"] a').count() == 1
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    page.goto(base + "/admin.html#products/import")
    page.reload()                                          # nur der Anker geändert: sonst lädt die Seite nicht neu
    page.wait_for_selector("#vorlage")
    page.select_option("#vorlage [name=key]", "kuchenstand")
    page.click("#vorlage button")
    page.wait_for_selector("#commit")
    assert "Torte (Stück)" in page.inner_text("#preview")
    page.click("#commit")
    page.wait_for_selector("#preview .okmsg")
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    page.goto(base + "/admin.html#overview")
    page.reload()
    page.wait_for_selector("#first-hide")
    page.click("#first-hide")
    _until(page, "!document.querySelector('#first-steps')")
    assert [e for e in errs if "Failed to load resource" not in e] == []
    ctx.close()
