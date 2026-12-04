"""F1 im Browser: Eigenverbrauch an der Kasse über «Mehr …» (ohne und mit Kontingent), Seite «Helfer & Gutscheine»."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _open_table, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402

PHONE = {"X-Test-Cert": "XCover 1", "X-Test-Client": "192.168.55.101"}


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("selfuse"), target="tests.asgi_testphone:app")
    yield base, c
    proc.terminate()
    proc.wait(10)


def _pay(browser, base, width):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 892}, has_touch=True, extra_http_headers=PHONE)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Anna'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    _open_table(page, "7")
    page.locator(".grid .tile").nth(0).click()
    page.click("#send")
    page.wait_for_selector('#paystate[data-s="sent"]', timeout=10000)
    return ctx, page, errs


@pytest.mark.parametrize("width", [412, 360])
def test_selfuse_without_and_with_quota(server, browser, width):  # noqa: F811
    base, c = server
    c.put("/api/admin/settings", auth=AUTH, json={"selfuse_enabled": True, "selfuse_quota": False, "payment_mode": "off"})
    ctx, page, errs = _pay(browser, base, width)
    page.click('[data-act="pay-more"]')                    # Zahlart aus: nur «Mehr …»
    page.click('[data-act="selfuse-open"]')
    page.fill("#selfusename", "Bühnenbau")
    page.click('[data-act="selfuse-go"]')
    _until(page, "document.querySelector('[data-act=\"pay-more\"]')?.textContent.includes('Eigenverbrauch')")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    oid = c.get("/api/admin/orders?scope=all", auth=AUTH).json()["orders"][0]["id"]
    assert c.get(f"/api/admin/orders/{oid}", auth=AUTH).json()["payment"] == "selfuse"
    ctx.close()
    # mit Kontingent: Helfer wählen
    c.put("/api/admin/settings", auth=AUTH, json={"selfuse_quota": True, "payment_mode": "optional"})
    if not c.get("/api/admin/helpers", auth=AUTH).json()["helpers"]:
        c.post("/api/admin/helpers", auth=AUTH, json={"name": "Anna Muster", "group": "Service"})
    ctx, page, errs2 = _pay(browser, base, width)
    page.click('[data-act="pay-more"]')
    page.click('[data-act="selfuse-open"]')
    page.wait_for_selector('[data-act="selfuse-pick"]')
    assert page.is_disabled('[data-act="selfuse-go"]')
    page.click('[data-act="selfuse-pick"]')
    assert "Anna Muster" in page.inner_text('[data-act="selfuse-go"]')
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.click('[data-act="selfuse-go"]')
    _until(page, "document.querySelector('[data-act=\"pay-more\"]')?.getAttribute('aria-pressed') === 'true'")
    assert not errs and not errs2, (errs, errs2)
    ctx.close()


def test_admin_extras_page(server, browser):  # noqa: F811
    base, c = server
    c.put("/api/admin/settings", auth=AUTH, json={"selfuse_enabled": True, "selfuse_quota": True})
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#extras")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#helper-add")
    page.click("#helper-add")
    page.fill("#helperform [name=name]", "Bea Beispiel")
    page.fill("dialog [name^=q]", "2")
    page.click('dialog [data-dlg="save"]')
    _until(page, "document.querySelector('#main').textContent.includes('Bea Beispiel')")
    assert not [e for e in errs if "428" not in e], errs
    ctx.close()
