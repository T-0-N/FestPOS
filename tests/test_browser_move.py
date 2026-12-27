"""Bestell-App: «Letzte Runde nochmals» (static/app/order.js) und Tisch wechseln/zusammenlegen (static/app/tabs.js).
Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import os

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import AUTH, _open_table, _start, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402
from tests.test_browser_tabs import _open_tabs, _phone, _send, _type_table  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("moveui"), target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "own", "payment_mode": "optional"})
    yield base, c
    proc.terminate()
    proc.wait(10)


def _shot(page, name: str):
    if os.environ.get("FESTPOS_SHOTS"):
        page.screenshot(path=f"{os.environ['FESTPOS_SHOTS']}/{name}.png")


def _fits(page) -> bool:
    return page.evaluate("document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('button.go')]"
                         ".every((b) => b.scrollWidth <= b.clientWidth + 1)")


def _next(page):
    page.click('[data-act="done"]')
    page.wait_for_selector('[data-act="digit"]')


def _ask(page, table: str):
    _type_table(page, table, offen=True)
    page.wait_for_selector('.sheet [data-act="tab-move"]')


@pytest.mark.parametrize("width", [412, 360])
def test_move_then_merge(server, browser, width):  # noqa: F811
    base, c = server
    a, b, free = ("2", "5", "8") if width == 412 else ("3", "6", "9")
    ctx, page, errs = _phone(browser, base, width=width)
    for tbl in (a, b):
        _open_table(page, tbl)
        _send(page, (0, 1))
        _next(page)
    _ask(page, a)
    assert _fits(page) and page.locator(".sheet .go").count() == 1
    _shot(page, f"move-ask-{width}")
    page.click('[data-act="tab-move"]')
    page.wait_for_selector("#mvin")
    assert page.locator('[data-act="mv-go"]').is_disabled()
    page.click(f'[data-act="mv-digit"][data-d="{free}"]')
    assert page.inner_text('[data-act="mv-go"]') == f"Tisch {a} → {free}"
    assert _fits(page)
    _shot(page, f"move-{width}")
    page.click('[data-act="mv-go"]')
    page.wait_for_selector('[data-act="digit"]')
    assert a not in _open_tabs(c) and _open_tabs(c)[free]["orders"] == 1
    # «Letzte Runde» zieht mit an den neuen Tisch
    _until(page, f"JSON.parse(localStorage.getItem('festpos.history')).some((h) => h.table === '{free}')")
    # zusammenlegen: zuerst fragen, dann eine Rechnung
    _ask(page, free)
    page.click('[data-act="tab-move"]')
    page.click(f'#mvopen [data-t="{b}"]')
    page.click('[data-act="mv-go"]')
    page.wait_for_selector(".sheet .mv")
    assert _fits(page) and page.locator(".sheet .go").count() == 1
    _shot(page, f"merge-{width}")
    total = _open_tabs(c)[free]["open"] + _open_tabs(c)[b]["open"]
    page.click('.sheet [data-act="mv-go"]')
    page.wait_for_selector('[data-act="digit"]')
    t = _open_tabs(c)
    assert free not in t and t[b]["orders"] == 2 and t[b]["open"] == total
    page.go_back()                                   # Zurück führt nicht wieder in den Wechsel
    assert page.locator('#mvin').count() == 0
    assert errs == [], errs
    ctx.close()


def test_last_round_again_and_switch(server, browser):  # noqa: F811
    base, c = server
    ctx, page, errs = _phone(browser, base, cert="XCover 2")
    _open_table(page, "11")
    assert page.locator("#again").count() == 0                         # hier noch nichts bestellt
    _send(page, (0, 0, 1))
    _next(page)
    _type_table(page, "11", offen=True)
    page.click('.sheet [data-act="tab-order"]')
    page.wait_for_selector("#again")
    assert "2×" in page.inner_text("#again b") and _fits(page)
    _shot(page, "again")
    # von Hand gewählt: gesperrt (nichts verrutscht), wieder leer: frei
    y = page.locator(".grid .tile").first.bounding_box()["y"]
    page.locator(".grid .tile").first.click()
    assert page.locator("#again button").is_disabled()
    assert page.locator(".grid .tile").first.bounding_box()["y"] == y
    page.locator(".grid .tile .minus").first.click()
    n = _open_tabs(c)["11"]["orders"]
    page.click('[data-act="again"]')
    _until(page, "document.querySelector('#send').disabled === false && !document.querySelector('#again')")
    assert "3" in page.inner_text("#cnt") and _open_tabs(c)["11"]["orders"] == n      # nur Warenkorb, nichts gesendet
    page.click("#send")
    page.wait_for_selector("#tabopen")
    page.wait_for_timeout(700)
    assert _open_tabs(c)["11"]["orders"] == n + 1
    _next(page)
    # abgerechnet, danach eröffnet ein anderes Handheld den Tisch neu: die Runde der alten Gäste erscheint nicht
    tab = _open_tabs(c)["11"]["id"]
    assert c.post(f"/api/admin/tabs/{tab}/settle", auth=AUTH, json={"payment": "cash"}).status_code == 200
    ctx2, page2, _ = _phone(browser, base, cert="XCover 5")
    _open_table(page2, "11")
    _send(page2, (1,))
    ctx2.close()
    page.reload()
    _type_table(page, "11", offen=True)
    page.click('.sheet [data-act="tab-order"]')
    page.wait_for_selector(".grid .tile")
    assert page.locator("#again").count() == 0
    _send(page, (0, 0, 1))
    _next(page)
    # ausverkauft: bleibt weg und wird gemeldet
    pid = page.evaluate("JSON.parse(localStorage.getItem('festpos.history'))[0].round[0].pid")
    assert c.put(f"/api/admin/products/{pid}/stock", auth=AUTH, json={"soldout": True}).status_code == 200
    page.reload()
    _type_table(page, "11", offen=True)
    page.click('.sheet [data-act="tab-order"]')
    page.click('[data-act="again"]')
    page.wait_for_selector(".toast")
    assert "1" in page.inner_text("#cnt")
    assert c.put(f"/api/admin/products/{pid}/stock", auth=AUTH, json={"soldout": False}).status_code == 200
    # ausgeschaltet in der Verwaltung
    c.put("/api/admin/settings", auth=AUTH, json={"last_round": False})
    page.evaluate("localStorage.removeItem('festpos.cart')")
    page.reload()
    _type_table(page, "11", offen=True)
    page.click('.sheet [data-act="tab-order"]')
    page.wait_for_selector(".grid .tile")
    assert page.locator("#again").count() == 0
    c.put("/api/admin/settings", auth=AUTH, json={"last_round": True})
    assert errs == [], errs
    ctx.close()


def test_last_round_when_paid_at_once(server, browser):  # noqa: F811
    """«Sofort» abrechnen: die Runde kommt auch ohne offenen Tisch, mit Optionen und Bemerkung, aber nicht nach 4 h."""
    base, c = server
    c.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "now"})
    try:
        ctx, page, errs = _phone(browser, base, cert="XCover 3")
        _open_table(page, "17")
        page.locator(".grid .tile").first.click()
        page.click("#send")
        page.wait_for_selector("#paystate")
        page.wait_for_timeout(700)
        _next(page)
        _open_table(page, "17")
        page.wait_for_selector("#again")
        page.evaluate("""() => { const h = JSON.parse(localStorage.getItem('festpos.history'));
            h[0].ts -= 5 * 3600 * 1000; localStorage.setItem('festpos.history', JSON.stringify(h)); }""")
        page.reload()
        _open_table(page, "17")
        assert page.locator("#again").count() == 0
        assert errs == [], errs
        ctx.close()
    finally:
        c.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open"})
