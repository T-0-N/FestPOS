"""T67 im Browser: Knopf «EAN» in der Bestellung, Scannen legt Produkte in die Bestellung, die Kamera bleibt offen,
unbekannter Code rot, Produkt mit Pflicht-Optionen öffnet sein Blatt. Kamera und Strichcode-Erkennung von Chrome
werden nachgebildet (Chromium unter Linux kennt BarcodeDetector nicht). 412 und 360 px."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import AUTH, _open_table, _start, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402
from tests.test_browser_tabs import _headers  # noqa: E402

FAKE = """
window.__codes = [];
window.BarcodeDetector = class {
  static async getSupportedFormats() { return ["qr_code", "ean_13", "ean_8", "upc_a"]; }
  constructor(o) { this.o = o; }
  async detect() { return window.__codes.length ? [{ rawValue: window.__codes.shift() }] : []; }
};
const cam = async () => { const c = document.createElement("canvas"); c.width = 64; c.height = 48;
  c.getContext("2d").fillRect(0, 0, 64, 48); return c.captureStream(5); };
if (navigator.mediaDevices) navigator.mediaDevices.getUserMedia = cam;
"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("ean"), target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"payment_mode": "optional"})
    cat = c.post("/api/admin/categories", auth=AUTH, json={"name": "Laden", "color": "#8a5a00", "sort": 1}).json()["id"]
    c.post("/api/admin/products", auth=AUTH, json={"name": "Honig", "price_cents": 1200, "category_id": cat,
                                                   "ean": "7610000123451"})
    pid = c.post("/api/admin/products", auth=AUTH, json={"name": "Kaffee", "price_cents": 350, "category_id": cat,
                                                         "ean": "96385074"}).json()["id"]
    c.put(f"/api/admin/products/{pid}/options", auth=AUTH, json={"groups": [{"name": "Zucker", "choices": ["ohne", "mit"],
                                                                             "required": True}]})
    yield base, c
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("width", [412, 360])
def test_ean_scan(server, browser, width):  # noqa: F811
    base, c = server
    ctx = browser.new_context(viewport={"width": width, "height": 892}, extra_http_headers=_headers("XCover 1"),
                              has_touch=True)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Testgerät'))")
    ctx.add_init_script(FAKE)
    page = ctx.new_page()
    try:
        page.goto(base + "/index.html")
        page.wait_for_selector('[data-act="digit"]')
        _open_table(page, "5")
        btn = page.locator(".eanbtn")
        assert btn.is_visible()
        box = btn.bounding_box()
        assert box["x"] + box["width"] <= width and box["y"] + box["height"] < page.locator(".bar").bounding_box()["y"]
        btn.click()
        page.wait_for_selector(".scan.ean")
        page.evaluate("window.__codes.push('7610000123451')")
        _until(page, "document.querySelector('#ean-res.ok') !== null")
        assert "Honig" in page.inner_text("#ean-res") and "1×" in page.inner_text("#ean-res")
        page.wait_for_timeout(1600)                                   # derselbe Code zählt erst nach 1,5 s wieder
        page.evaluate("window.__codes.push('7610000123451')")
        _until(page, "document.querySelector('#ean-res').textContent.includes('2×')")
        assert page.inner_text("#ean-done") == "Fertig · 2"
        page.evaluate("window.__codes.push('4006381333931')")
        _until(page, "document.querySelector('#ean-res.bad') !== null")
        assert "4006381333931" in page.inner_text("#ean-res")
        page.evaluate("window.__codes.push('96385074')")              # Pflicht-Optionen: Blatt öffnet sich
        page.wait_for_selector(".sheet")
        assert page.locator(".scan").count() == 0
        assert "Kaffee" in page.inner_text(".sheet")
        assert page.inner_text("#tot").endswith("24.00")
    finally:
        ctx.close()


def test_no_button_without_detector(server, browser):  # noqa: F811
    base, c = server
    ctx = browser.new_context(viewport={"width": 412, "height": 892}, extra_http_headers=_headers("XCover 1"))
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Testgerät'))")
    page = ctx.new_page()
    try:
        page.goto(base + "/index.html")
        page.wait_for_selector('[data-act="digit"]')
        _open_table(page, "6")
        assert page.locator(".eanbtn").count() == 0
    finally:
        ctx.close()
