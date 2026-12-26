"""T82: Verwaltung › Auswertung – Abschnitte zuklappen (bleibt gemerkt), «Als PDF» mit den aufgeklappten Abschnitten.
Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_kasse_page import _admin  # noqa: E402
from tests.test_browser_p4 import _start, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("analysis"))
    try:
        pids = {p["name"]: p["id"] for p in c.get("/api/bootstrap").json()["products"]}
        r = c.post("/api/orders", json={"client_uuid": "ana-test-0001", "table": "4", "device": "XCover 2",
                                        "lines": [{"product_id": pids["Mineral"], "qty": 3}]})
        assert r.status_code == 200, r.text
        assert c.post("/api/admin/closings", auth=AUTH, json={}).status_code == 200
        yield base, c
    finally:                                         # auch wenn die Vorbereitung scheitert
        proc.terminate()
        proc.wait(10)
        c.close()


@pytest.mark.parametrize("width", [1300, 360])
def test_sections_collapse_and_pdf(server, browser, width):  # noqa: F811
    base, _c = server
    ctx, page, errs = _admin(browser, base, "analysis", width)
    try:
        page.wait_for_selector('.ana-sec[data-sec="products"][open]')
        assert page.locator(".ana-sec").count() >= 5 and page.locator(".ana-sec:not([open])").count() == 0
        page.click('.ana-sec[data-sec="products"] > summary')
        page.click('.ana-sec[data-sec="day"] > summary')
        # «toggle» kommt als eigene Aufgabe: erst neu laden, wenn beide Abschnitte gemerkt sind
        _until(page, "['products', 'day'].every((s) => JSON.parse(localStorage.getItem('festpos-ana-closed') || '[]')"
                     ".includes(s))")
        assert page.locator('.ana-sec[data-sec="products"] table').is_hidden()
        page.reload()                                                       # bleibt gemerkt
        page.wait_for_selector('.ana-sec[data-sec="top"][open]')
        assert page.locator('.ana-sec[data-sec="products"][open], .ana-sec[data-sec="day"][open]').count() == 0
        with page.expect_download() as dl, page.expect_request("**/analysis/report.pdf*") as rq:
            page.click("#ana-pdf")
        assert dl.value.suggested_filename == "festpos-auswertung-2026.pdf".replace("2026", rq.value.url.split("year=")[1][:4])
        sec = rq.value.url.split("sec=")[1].split("&")[0].replace("%2C", ",").split(",")
        assert "top" in sec and "products" not in sec and "day" not in sec
        assert page.evaluate("document.documentElement.scrollWidth") <= width
        page.click('.ana-sec[data-sec="products"] > summary')               # wieder auf
        page.click('.ana-sec[data-sec="day"] > summary')
        _until(page, "document.querySelectorAll('.ana-sec:not([open])').length === 0")
        assert not errs, errs
    finally:
        ctx.close()
