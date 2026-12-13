"""T68 im Browser: Kachel «pro kg», Gewicht eintippen oder Schnellwahl, Position mit Gewicht im Warenkorb, Preis wie
der Server (auf 5 Rappen). 412 und 360 px. Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import AUTH, _open_table, _start, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_tabs import _phone  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("gew"), target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"payment_mode": "optional"})
    cat = c.post("/api/admin/categories", auth=AUTH, json={"name": "Hofladen", "color": "#8a5a00", "sort": 1}).json()["id"]
    c.post("/api/admin/products", auth=AUTH, json={"name": "Alpkäse", "price_cents": 3200, "category_id": cat,
                                                   "by_weight": True})
    c.put("/api/admin/settings", auth=AUTH, json={"delivery_times": "Sofort, Pause"})
    pid = c.post("/api/admin/products", auth=AUTH, json={"name": "Trockenfleisch", "price_cents": 6000, "category_id": cat,
                                                         "by_weight": True}).json()["id"]
    c.put(f"/api/admin/products/{pid}/delivery", auth=AUTH, json={"enabled": True, "required": True})
    yield base, c
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("width", [412, 360])
def test_weight_entry(server, browser, width):  # noqa: F811
    base, c = server
    ctx, page, errs = _phone(browser, base, width=width)
    try:
        _open_table(page, "5")
        page.locator(".cat", has_text="Hofladen").click()
        tile = page.locator(".tile", has_text="Alpkäse")
        assert "32.00/kg" in tile.inner_text()
        tile.click()
        page.wait_for_selector(".kgv")
        assert page.is_disabled("#wok")
        for d in "350":
            page.click(f'[data-act="w-digit"][data-d="{d}"]')
        assert page.inner_text("#wg") == "350 g" and page.inner_text("#wok") == "Hinzufügen · 11.20"
        assert page.evaluate("document.querySelector('.sheet').scrollWidth <= document.querySelector('.sheet').clientWidth + 1")
        assert page.locator(".sheet .go").count() == 1
        page.click("#wok")
        tile.click()
        page.click('[data-act="w-quick"][data-g="1000"]')
        assert page.inner_text("#wg") == "1 kg"
        page.click("#wok")
        assert tile.locator(".q").inner_text() == "2"
        assert page.inner_text("#tot").endswith("43.20")
        page.click('[data-act="cart"]')
        text = page.inner_text(".sheet")
        assert "350 g à 32.00/kg" in text and "1 kg à 32.00/kg" in text
        page.click('.sheet [data-act="send"]')
        page.wait_for_selector("#payfoot")
        orders = c.get("/api/admin/orders", auth=AUTH).json()
        last = orders["orders"][0] if isinstance(orders, dict) else orders[0]
        assert last["total_cents"] == 4320
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()


def test_weight_with_required_delivery(server, browser):  # noqa: F811
    """Gewicht und Lieferzeit «Pflicht»: erst nach der Wahl hinzufügen; verschiedene Lieferzeiten = eigene Positionen."""
    base, c = server
    ctx, page, errs = _phone(browser, base, width=360)
    try:
        _open_table(page, "6")
        page.locator(".cat", has_text="Hofladen").click()
        tile = page.locator(".tile", has_text="Trockenfleisch")
        for when in ("Sofort", "Pause"):
            tile.click()
            page.wait_for_selector("#wwhen .chip")
            page.click('[data-act="w-quick"][data-g="100"]')
            assert page.is_disabled("#wok") and "Lieferung" in page.inner_text("#wok")
            page.click(f'[data-act="w-when"][data-v="{when}"]')
            assert not page.is_disabled("#wok") and page.inner_text("#wok") == "Hinzufügen · 6.00"
            assert page.evaluate("document.querySelector('.sheet').scrollWidth <= document.querySelector('.sheet').clientWidth + 1")
            page.click("#wok")
        assert tile.locator(".q").inner_text() == "2"
        keys = page.evaluate("Object.values(S.cart).map((l) => [l.g, l.when])")
        assert sorted(keys, key=str) == sorted([[100, None], [100, "Pause"]], key=str)
        page.click('[data-act="cart"]')
        page.click('.sheet [data-act="send"]')
        page.wait_for_selector("#payfoot")
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
