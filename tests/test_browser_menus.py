"""Menüs im Browser: in der Verwaltung einrichten (Reiter «Menüs», nur eingeschaltet), an der Kasse mit Auswahl
bestellen (412 und 360 px)."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _open_table, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402
from tests.test_browser_selfuse import PHONE  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("menus"), target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"menus_enabled": True})
    prods = {p["name"]: p for p in c.get("/api/admin/products", auth=AUTH).json()}
    first = next(iter(prods.values()))
    mid = c.post("/api/admin/products", auth=AUTH, json={"name": "Menü Test", "price_cents": 1100,
                                                         "category_id": first["category_id"]}).json()["id"]
    yield base, c, mid, prods
    proc.terminate()
    proc.wait(10)


def test_admin_menu(server, browser):  # noqa: F811
    base, c, mid, prods = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#products")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector('[data-tab="menus"]')
    page.click('[data-tab="menus"]')
    page.click("#menu-add")
    page.select_option("dialog [name=menu_pid]", str(mid))
    page.click("dialog #menu-part-add")
    names = list(prods)
    page.select_option("dialog .menu-part [name=pp]", str(prods[names[0]]["id"]))
    page.click("dialog #menu-choice-add")
    page.fill("dialog .menu-choice [name=cn]", "Getränk")
    page.select_option("dialog .menu-choice [name=cp]", [str(prods[n]["id"]) for n in names[1:3]])
    page.click('dialog [data-dlg="save"]')
    _until(page, "document.querySelector('[data-menu]') !== null")
    m = c.get("/api/admin/menus", auth=AUTH).json()["menus"][0]
    assert m["id"] == mid and m["menu"]["parts"][0]["pid"] == prods[names[0]]["id"]
    assert len(m["menu"]["choices"][0]["pids"]) == 2
    assert not [e for e in errs if "428" not in e], errs
    ctx.close()


@pytest.mark.parametrize("width", [412, 360])
def test_order_menu_at_till(server, browser, width):  # noqa: F811
    base, c, mid, prods = server
    if not c.get("/api/admin/menus", auth=AUTH).json()["menus"]:
        names = list(prods)
        c.put(f"/api/admin/products/{mid}/menu", auth=AUTH, json={"parts": [{"pid": prods[names[0]]["id"]}], "choices": [
            {"name": "Getränk", "pids": [prods[n]["id"] for n in names[1:3]]}]})
    ctx = browser.new_context(viewport={"width": width, "height": 892}, has_touch=True, extra_http_headers=PHONE)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Anna'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    _open_table(page, "7")
    tile = page.locator(f'.tile[data-id="{mid}"]')
    assert "Menü" in tile.locator(".menutag").inner_text()
    tile.click()
    page.wait_for_selector('[data-act="opt-pick"]')
    page.locator('[data-act="opt-pick"]').first.click()
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.click('[data-act="opt-ok"]')
    page.click("#send")
    page.wait_for_selector('#paystate[data-s="sent"]', timeout=10000)
    oid = c.get("/api/admin/orders?scope=all", auth=AUTH).json()["orders"][0]["id"]
    d = c.get(f"/api/admin/orders/{oid}", auth=AUTH).json()
    assert d["total_cents"] == 1100 and len(d["items"]) == 3
    assert not errs, errs
    ctx.close()
