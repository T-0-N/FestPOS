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
