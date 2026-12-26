"""F2 im Browser: Depot auf der Kachel und im Warenkorb, «Depot zurück» auszahlen und verrechnen (412 und 360 px),
Depot-Arten in der Verwaltung."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _open_table, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402
from tests.test_browser_selfuse import PHONE  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("depot"), target="tests.asgi_testphone:app")
    c.put("/api/admin/settings", auth=AUTH, json={"depot_enabled": True})
    kid = c.post("/api/admin/depot", auth=AUTH, json={"name": "Becher", "cents": 200}).json()["id"]
    first = c.get("/api/bootstrap").json()["products"][0]
    c.put(f"/api/admin/products/{first['id']}/depot", auth=AUTH, json={"depot_id": kid})
    yield base, c, first
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("width", [412, 360])
def test_depot_at_till(server, browser, width):  # noqa: F811
    base, c, first = server
    ctx = browser.new_context(viewport={"width": width, "height": 892}, has_touch=True, extra_http_headers=PHONE)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Anna'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    _open_table(page, "7")
    tile = page.locator(".grid .tile").nth(0)
    assert "+ 2.00 Depot" in tile.inner_text()
    # zurück und auszahlen (ohne Bestellung)
    page.click('[data-act="depot-open"]')
    page.click('[data-act="depot-add"]')
    page.click('[data-act="depot-add"]')
    assert "4.00 auszahlen" in page.inner_text('[data-act="depot-pay"]')
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.click('[data-act="depot-pay"]')
    _until(page, "document.body.textContent.includes('ausbezahlt')")
    # zurück und verrechnen: 1 Becher an einer Bestellung mit 2 Stück
    page.click('[data-act="depot-open"]')
    page.click('[data-act="depot-add"]')
    page.click('[data-act="depot-offset"]')
    _until(page, "document.querySelector('.depotrow')?.textContent.includes('−2.00')")
    tile.click()
    tile.click()
    total = 2 * first["price_cents"] + 400 - 200
    _until(page, f"document.getElementById('tot').textContent.includes('{total / 100:.2f}')")
    page.click('[data-act="cart"]')
    _until(page, "document.querySelectorAll('.sheet .row.depot').length === 2")
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.click('.sheet [data-act="send"]')
    page.wait_for_selector('#paystate[data-s="sent"]', timeout=10000)
    oid = c.get("/api/admin/orders?scope=all", auth=AUTH).json()["orders"][0]["id"]
    assert c.get(f"/api/admin/orders/{oid}", auth=AUTH).json()["total_cents"] == total
    assert page.evaluate("S.depotBack") is None                                   # nichts mehr zu verrechnen
    assert not errs, errs
    ctx.close()


def test_admin_depot(server, browser):  # noqa: F811
    base, c, first = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#extras")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#depot-add")
    page.click("#depot-add")
    page.fill("#depotform [name=name]", "Teller")
    page.fill("#depotform [name=cents]", "5")
    page.click('dialog [data-dlg="save"]')
    # auf die Zeile der neuen Art warten – «Teller» steht auch im Hinweis der Karte (admin.depot.hint)
    _until(page, "[...document.querySelectorAll('#dcard td b')].some((b) => b.textContent === 'Teller')")
    sel = f'[data-pdepot="{first["id"]}"]'
    teller = [k["id"] for k in c.get("/api/admin/depot", auth=AUTH).json()["kinds"] if k["name"] == "Teller"][0]
    page.select_option(sel, str(teller))
    import time
    for _ in range(50):                                  # warten, bis die Zuordnung gespeichert ist (nicht auf einen Toast)
        if c.get("/api/bootstrap").json()["depot"]["products"].get(str(first["id"])) == teller:
            break
        time.sleep(0.2)
    assert c.get("/api/bootstrap").json()["depot"]["products"][str(first["id"])] == teller
    assert not [e for e in errs if "428" not in e], errs
    ctx.close()


def test_rejected_order_restores_weight_and_depot(server, browser):  # noqa: F811
    """R80: Eine abgelehnte Bestellung kommt mit Gewicht und verrechneter Depot-Rückgabe zurück in den Warenkorb;
    eine Position nach Gewicht ohne Gewicht und Depot einer gelöschten Art zählen als fehlend (vorher still weg)."""
    base, c, first = server
    cat = c.get("/api/bootstrap").json()["categories"][0]["id"]
    pid = c.post("/api/admin/products", auth=AUTH, json={"name": "Bergkäse", "price_cents": 3000, "category_id": cat,
                                                         "by_weight": True}).json()["id"]
    ctx = browser.new_context(viewport={"width": 360, "height": 892}, has_touch=True, extra_http_headers=PHONE)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Anna'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    _until(page, "!!S.boot?.depot?.kinds?.length && !!productById(%d)" % pid)
    kid = page.evaluate("S.boot.depot.kinds[0].id")
    page.evaluate(f"""() => {{ rejected = [{{ id: 'r80', table: '7', ts: Date.now(), test: false, error: 'x',
      depot_back: {{ '{kid}': 2, '99999': 3 }},
      lines: [{{ product_id: {first['id']}, qty: 1, options: [] }}, {{ product_id: {pid}, qty: 1, grams: 250 }},
              {{ product_id: {pid}, qty: 1 }}] }}]; restoreRejected('r80'); }}""")
    cart = page.evaluate("Object.values(S.cart).map((l) => [l.pid, l.q, l.g || 0])")
    assert sorted(cart) == sorted([[first["id"], 1, 0], [pid, 1, 250]])
    assert page.evaluate("S.depotBack") == {str(kid): 2}
    assert page.evaluate("rejected.length") == 0
    # fehlend: 1 Position ohne Gewicht + 3 Depot einer Art, die es nicht mehr gibt
    _until(page, "[...document.querySelectorAll('.toast')].some((e) => e.textContent.includes('4 Artikel'))")
    # gesendet wird mit Gewicht und Depot-Rückgabe
    assert page.evaluate("orderBody('x', cartLines()).lines.find((l) => l.grams)?.grams") == 250
    assert page.evaluate("orderBody('x', cartLines()).depot_back") == {str(kid): 2}
    assert not errs, errs
    ctx.close()
