"""T61 im Browser: im Kassensturz eine CSV-Abrechnung einlesen, Vergleich ansehen, Betrag übernehmen; 360 px.
Übersprungen ohne Playwright/Chromium."""
from __future__ import annotations

from datetime import datetime, timedelta

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("abrechnung"))
    yield base, c
    proc.terminate()
    proc.wait(10)


def test_settlement_in_cash_count(server, browser, tmp_path):  # noqa: F811
    base, c = server
    pid = next(iter(p["id"] for p in c.get("/api/bootstrap").json()["products"]))
    o = c.post("/api/orders", json={"client_uuid": "abrechnung-0001", "table": "3", "device": "XCover 1", "payment": "card",
                                    "lines": [{"product_id": pid, "qty": 2}]}).json()
    assert o.get("order_id"), o
    kasse = c.get("/api/admin/closings/open", auth=("admin", "geheim")).json()["summary"]["by_payment"]["card"]
    at = (datetime.now() + timedelta(minutes=1)).strftime("%d.%m.%Y %H:%M")
    f = tmp_path / "sumup.csv"
    f.write_text(f"Datum;Zahlungsart;Status;Betrag\n{at};Visa;Erfolgreich;{kasse / 100:.2f}\n"
                 f"{at};Visa;Erfolgreich;1.50\n{at};Visa;Fehlgeschlagen;5.00\n", encoding="utf-8")
    ctx = browser.new_context(viewport={"width": 360, "height": 860})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#closing")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#stl-file", state="attached")
    page.set_input_files("#stl-file", str(f))
    page.wait_for_selector('[data-stl-kind="card"]')
    box = page.inner_text('[data-stl-kind="card"]')
    assert "2 Zahlungen" in box and "+1.50" in box
    assert "1 nicht erfolgreich" in page.inner_text("#stl-out")
    assert "1 Zahlung passt" in page.inner_text("[data-stl-match]")                  # Abgleich pro Zahlung
    page.click('[data-stl-only="file"] summary')
    assert "1.50" in page.inner_text('[data-stl-only="file"]')
    assert page.locator('[data-stl-only="kasse"]').count() == 0
    page.click('[data-stl-use="card"]')
    _until(page, "document.querySelector('#cashform [name=card]').value !== ''")
    assert page.input_value("#cashform [name=card]") == f"{(kasse + 150) / 100:.2f}"
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    assert [e for e in errs if "Failed to load resource" not in e] == []
    ctx.close()
