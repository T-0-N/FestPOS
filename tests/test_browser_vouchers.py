"""F1 im Browser: Gutschein an der Kasse einlösen (412 und 360 px), Gutscheine in der Verwaltung anlegen."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402
from tests.test_browser_selfuse import _pay  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("vouchers"), target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"vouchers_enabled": True, "payment_mode": "optional"})
    yield base, c
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("width", [412, 360])
def test_redeem_at_till(server, browser, width):  # noqa: F811
    base, c = server
    code = c.post("/api/admin/vouchers", auth=AUTH, json={"kind": "value", "value_cents": 200}).json()["codes"][0]
    before = c.get("/api/admin/closings/open", auth=AUTH).json()["summary"]["by_payment"].get("voucher", 0)
    ctx, page, errs = _pay(browser, base, width)
    page.click('[data-act="pay-more"]')
    page.click('[data-act="voucher-open"]')
    page.fill("#vchcode", "GS-0000-0000")
    page.click('[data-act="voucher-check"]')
    _until(page, "document.body.textContent.includes('Diesen Gutschein gibt es nicht')")
    page.fill("#vchcode", code.lower())
    page.click('[data-act="voucher-check"]')
    page.wait_for_selector('[data-act="voucher-go"]')
    assert "2.00" in page.inner_text('[data-act="voucher-go"]')
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.click('[data-act="voucher-go"]')
    _until(page, "!document.querySelector('[data-act=\"voucher-go\"]')")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    v = next(x for x in c.get("/api/admin/vouchers", auth=AUTH).json()["vouchers"] if x["code"] == code)
    assert v["state"] == "used"
    # der Gutschein steht als bezahlter Teil und bleibt nach dem Abgleich der Teilzahlungen bestehen
    page.wait_for_timeout(1500)
    s = c.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"].get("voucher", 0) == before + 200, s["by_payment"]      # genau dieser Gutschein dazu
    assert not [e for e in errs if "404" not in e], errs                # 404 = der unbekannte Code oben
    ctx.close()



def test_lost_answer_then_again_books_once(server, browser):  # noqa: F811
    """Antwort auf das Einlösen geht verloren (der Server hat gebucht): nochmals tippen zeigt den Gutschein als bezahlt,
    statt «schon eingelöst» – und bucht ihn nicht ein zweites Mal."""
    base, c = server
    code = c.post("/api/admin/vouchers", auth=AUTH, json={"kind": "value", "value_cents": 200}).json()["codes"][0]
    before = c.get("/api/admin/closings/open", auth=AUTH).json()["summary"]["by_payment"].get("voucher", 0)
    ctx, page, errs = _pay(browser, base, 412)
    lost = []

    def drop_first(route):
        if lost:
            route.continue_()
            return
        route.fetch()                                       # beim Server angekommen und gebucht …
        lost.append(1)
        route.abort("connectionreset")                      # … aber die Antwort kommt nie an
    page.route("**/api/orders/voucher", drop_first)
    page.click('[data-act="pay-more"]')
    page.click('[data-act="voucher-open"]')
    page.fill("#vchcode", code)
    page.click('[data-act="voucher-check"]')
    page.wait_for_selector('[data-act="voucher-go"]')
    page.click('[data-act="voucher-go"]')
    _until(page, "document.body.textContent.includes('nur mit Verbindung zum Server')")
    assert lost and page.is_visible('[data-act="voucher-go"]')
    page.click('[data-act="voucher-go"]')                   # nochmals
    _until(page, "!document.querySelector('[data-act=\"voucher-go\"]')")
    assert not page.evaluate("document.body.textContent.includes('schon eingelöst')")
    page.wait_for_timeout(1500)
    s = c.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"].get("voucher", 0) == before + 200, s["by_payment"]
    assert not [e for e in errs if "Failed to fetch" not in e and "ERR_CONNECTION_RESET" not in e], errs
    ctx.close()

def test_admin_create_and_print(server, browser):  # noqa: F811
    base, c = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#extras")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#vform")
    n0 = len(c.get("/api/admin/vouchers", auth=AUTH).json()["vouchers"])    # andere Tests im selben Server legen auch an
    page.select_option("#vform [name=kind]", "product")
    assert page.is_visible("#vform [name=product]") and not page.is_visible("#vform [name=value]")
    page.fill("#vform [name=count]", "3")
    page.fill("#vform [name=note]", "Sponsor Test")
    page.click("#vform .btn.pri")
    _until(page, f"document.querySelectorAll('[data-vsel]').length >= {n0 + 3}")
    page.check("#vall")
    page.click("#vprint")
    _until(page, "document.body.textContent.includes('an den Drucker')")
    page.once("dialog", lambda d: d.accept())
    page.locator("[data-vvoid]").first.click()
    _until(page, "document.body.textContent.includes('ungültig')")
    assert not [e for e in errs if "428" not in e], errs
    ctx.close()
