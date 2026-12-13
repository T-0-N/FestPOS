"""T59 im Browser: Bestell-App auf Tablets (hoch und quer) und kleinen Handys – Tischwahl, Produkt, Senden, nichts ragt
über den Rand, der Hauptknopf ist sichtbar. Übersprungen ohne Playwright/Chromium."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import _open_table, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("geraete"))
    yield base, c
    proc.terminate()
    proc.wait(10)


OVER = "document.documentElement.scrollWidth - document.documentElement.clientWidth"


@pytest.mark.parametrize("size", [(800, 1280), (1280, 800), (360, 640)], ids=["tablet-hoch", "tablet-quer", "klein"])
def test_order_on_other_sizes(server, browser, size):  # noqa: F811
    base, _ = server
    ctx = browser.new_context(viewport={"width": size[0], "height": size[1]}, has_touch=True)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Tablet 1'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    assert page.evaluate(OVER) <= 0
    _open_table(page, "12")
    assert page.evaluate(OVER) <= 0
    page.click(".grid .tile >> nth=0")
    send = page.locator("#send")
    assert send.is_visible()
    box = send.bounding_box()
    assert box["y"] + box["height"] <= size[1] + 0.5 and box["x"] + box["width"] <= size[0] + 0.5
    send.click()
    page.wait_for_selector('#paystate[data-s="sent"]', timeout=10000)
    assert page.evaluate(OVER) <= 0
    assert not errs, errs
    ctx.close()
