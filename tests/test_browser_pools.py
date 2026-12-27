"""Gemeinsamer Vorrat in der Oberfläche: Verwaltung (Reiter «Vorräte», Bestand am Produkt), Kachel, Festleitung am
Handheld (auffüllen, richtigstellen, «bis ca.») und Storno mit «Ware noch da»."""
from __future__ import annotations

import os
import time
import uuid

import pytest

from tests.test_api import AUTH
from tests.test_browser_p4 import _open_table, _start, _watch, browser  # noqa: F401
from tests.test_browser_receipt import _until

PHONE = {"X-Test-Cert": "XCover 1", "X-Test-Client": "192.168.55.101"}
SHOTS = os.environ.get("FESTPOS_SHOTS", "")


def _shot(page, name):
    if SHOTS:
        page.screenshot(path=f"{SHOTS}/{name}.png")


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("pools"), target="tests.asgi_testphone:app")
    c.put("/api/admin/devices/role", auth=AUTH, json={"name": "XCover 1", "role": "lead"})
    ids = {p["name"]: p["id"] for p in c.get("/api/admin/products", auth=AUTH).json()}
    if "Bier 3dl" not in ids:
        bier = next(p for p in c.get("/api/admin/products", auth=AUTH).json() if p["name"] == "Bier 5dl")
        r = c.post("/api/admin/products", auth=AUTH, json={"name": "Bier 3dl", "price_cents": 450,
                                                           "category_id": bier["category_id"], "station_id": bier.get("station_id")})
        assert r.status_code == 200, r.text
    yield base, c
    proc.kill()


def _ids(c):
    return {p["name"]: p["id"] for p in c.get("/api/admin/products", auth=AUTH).json()}


def _setup(c, left, warn=20.0):
    ids = _ids(c)
    for p in c.get("/api/admin/pools", auth=AUTH).json()["pools"]:
        assert c.delete(f"/api/admin/pools/{p['id']}", auth=AUTH).status_code == 200
    pid = c.post("/api/admin/pools", auth=AUTH, json={"name": "Bier offen", "unit": "l", "left": left, "warn": warn,
                                                     "refill": 50}).json()["id"]
    for n, use in (("Bier 5dl", 0.5), ("Bier 3dl", 0.3)):
        c.put(f"/api/admin/products/{ids[n]}/stock", auth=AUTH, json={"pool_id": pid, "pool_use": use})
    return pid, ids


def _order(c, lines):
    cu = str(uuid.uuid4())
    r = c.post("/api/orders", headers=PHONE, json={"client_uuid": cu, "table": "7", "device": "XCover 1", "lines": lines})
    assert r.status_code == 200, r.text
    return cu


def _left(c):
    return c.get("/api/admin/pools", auth=AUTH).json()["pools"][0]["left"]


def _wait_forecast(c):
    """Der Verkauf wird bis zu 20 Sekunden zwischengespeichert (pools.RATES_TTL)."""
    for _ in range(120):
        p = c.get("/api/admin/pools", auth=AUTH).json()["pools"][0]
        if "until" in p:
            return p
        time.sleep(0.25)
    raise AssertionError(p)


def _login(page, base, where):
    page.goto(f"{base}/admin.html#{where}")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")


def _phone(browser, base, width, **kw):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 892}, has_touch=True, extra_http_headers=PHONE, **kw)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('XCover 1'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    return ctx, page, errs


def _tile(page, name):
    return page.locator(".tile", has_text=name).first


def test_admin_creates_pool_and_assigns_product(server, browser):  # noqa: F811
    base, c = server
    for p in c.get("/api/admin/pools", auth=AUTH).json()["pools"]:
        c.delete(f"/api/admin/pools/{p['id']}", auth=AUTH)
    ctx = browser.new_context(viewport={"width": 1200, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    asked = []
    page.on("dialog", lambda d: (asked.append(d.message), d.accept()))
    _login(page, base, "products/pools")
    page.wait_for_selector("#pool-add")
    page.click("#pool-add")
    page.fill("#poolform [name=name]", "Bier offen")
    for name, v in (("left", "4.2"), ("warn", "20"), ("refill", "50")):
        page.fill(f"dialog [name={name}]", v)
    _shot(page, "admin-neu")
    page.click("dialog .btn.pri")
    page.wait_for_selector("[data-pool-edit]")
    assert "noch kein Produkt zugeordnet" in page.inner_text("#pooltable")
    # am Produkt: Bestand › aus gemeinsamem Vorrat
    page.click('#main .tabs [data-tab="products"]')
    page.click(f'#ptable [data-edit="{_ids(c)["Bier 3dl"]}"]')
    page.click('dialog [data-more="stock"]')
    page.wait_for_selector('dialog input[value="pool"]')
    page.check('dialog input[value="pool"]')
    assert page.locator("#stockvals").is_hidden() and page.locator("#poolvals").is_visible()
    page.fill("dialog [name=use]", "0.3")
    assert "noch 4.2 l, das reicht für 14× Bier 3dl" in page.inner_text("#stockhint")
    _shot(page, "admin-produkt")
    page.locator("dialog[open] .btn.pri").last.click()
    _until(page, "![...document.querySelectorAll('dialog[open]')].some((d) => d.querySelector('#poolvals'))")
    page.evaluate("document.querySelectorAll('dialog[open]').forEach((d) => d.close())")
    page.click('#main .tabs [data-tab="pools"]')
    page.wait_for_selector("[data-pool-fill]")
    _until(page, "document.querySelector('#pooltable')?.textContent.includes('Bier 3dl 0.3 l')")
    _shot(page, "admin-liste")
    page.click("[data-pool-fill]")
    _until(page, "document.querySelector('#pooltable')?.textContent.includes('54.2 l')")
    assert asked == ["Bier offen: 50 l dazuzählen?"] and _left(c) == 54.2
    page.click('#main .tabs [data-tab="products"]')
    page.click(f'#ptable [data-edit="{_ids(c)["Bier 3dl"]}"]')
    assert "Bier offen (noch 180)" in page.inner_text('dialog [data-more="stock"]')
    assert not errs, errs
    ctx.close()


@pytest.mark.parametrize("width,scheme", [(412, "light"), (360, "dark")])
def test_tiles_and_lead_refill(server, browser, width, scheme):  # noqa: F811
    base, c = server
    pid, ids = _setup(c, 9.2)
    _order(c, [{"product_id": ids["Bier 5dl"], "qty": 10}])                    # 5 l in der «Viertelstunde»: Vorschau
    _wait_forecast(c)
    ctx, page, errs = _phone(browser, base, width, color_scheme=scheme)
    _open_table(page, "12")
    assert "noch 14" in _tile(page, "Bier 3dl").inner_text() and "noch 8" in _tile(page, "Bier 5dl").inner_text()
    _shot(page, f"kachel-{width}")
    page.evaluate("openSheet('<div id=\"soldoutsheet\"></div>'); refreshSoldout()")
    row = page.locator(f'.soldrow[data-act="pool-edit"][data-id="{pid}"]')
    assert "noch 4.2 l · bis ca." in row.inner_text()
    prod = page.locator(f'.soldrow[data-act="soldout-toggle"][data-id="{ids["Bier 3dl"]}"]')
    assert "aus Vorrat · noch 14" in prod.inner_text()
    assert page.locator(f'[data-act="stock-edit"][data-id="{ids["Bier 3dl"]}"]').count() == 0
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.wait_for_timeout(300)
    _shot(page, f"liste-{width}")
    # neues Fass: Rückfrage, dann einmal dazu
    page.click(f'[data-act="pool-fill"][data-id="{pid}"]')
    page.wait_for_selector('[data-act="pool-fill-ok"]')
    assert "50 l dazuzählen? Jetzt noch 4.2 l, danach 54.2 l." in page.inner_text("#soldoutsheet")
    assert page.locator("#soldoutsheet .go").count() == 1
    _shot(page, f"fass-{width}")
    page.click('[data-act="pool-fill-ok"]')
    _until(page, "document.querySelector('.soldlist')?.textContent.includes('noch 54.2 l')")
    assert _left(c) == 54.2
    # richtigstellen, auch mit Komma-Menge; eine Bestellung dazwischen löscht die Eingabe nicht
    page.click(f'.soldrow[data-act="pool-edit"][data-id="{pid}"]')
    page.fill("#stockin", "7.5")
    _order(c, [{"product_id": ids["Bier 3dl"], "qty": 1}])
    page.evaluate("applyStock({ soldout: [], stock: {}, warn: {}, more: { pools: [{ ...pools()[0], left: 53.9 }], until: {}, soon: [] } })")
    assert page.input_value("#stockin") == "7.5"
    assert page.inner_text('[data-act="stock-save"]') == "Noch 7.5 l speichern"
    _shot(page, f"menge-{width}")
    page.click('[data-act="stock-save"]')
    _until(page, "document.querySelector('.soldlist')?.textContent.includes('noch 7.5 l')")
    assert _left(c) == 7.5
    # laut Zähler leer: nur ein Hinweis, die Kachel bleibt bedienbar
    c.post(f"/api/phone/pools/{pid}/left", headers=PHONE, json={"left": 0})
    page.evaluate("closeSheet(); loadBoot()")
    _until(page, "[...document.querySelectorAll('.tile')].some((x) => x.textContent.includes('evtl. leer'))")
    _tile(page, "Bier 5dl").click()
    assert page.evaluate("cartCount()") == 1
    _shot(page, f"leer-{width}")
    assert not errs, errs
    ctx.close()


@pytest.mark.parametrize("width", [412, 360])
def test_storno_goods_still_here(server, browser, width):  # noqa: F811
    base, c = server
    _, ids = _setup(c, 50)
    assert ids
    ctx, page, errs = _phone(browser, base, width)
    _open_table(page, "14")
    for name in ("Bier 5dl", "Bier 5dl", "Mineral"):
        _tile(page, name).click()
    page.click("#send")
    page.wait_for_selector('#paystate[data-s="sent"]', timeout=10000)
    assert _left(c) == 49
    page.wait_for_timeout(700)                                                 # Doppeltipp-Schutz der Kasse
    page.click('[data-act="storno"]')
    page.wait_for_selector('[data-act="storno-all"]')
    assert page.locator('[data-act="storno-back"]').count() == 0               # erst, wenn etwas gewählt ist
    page.click('[data-act="storno-all"]')
    chip = page.locator('[data-act="storno-back"]')
    assert chip.count() == 1 and chip.get_attribute("aria-pressed") == "false"  # Mineral hat keinen Bestand
    assert "zählt wieder in den Bestand" in page.inner_text("#storno-stock")
    chip.click()
    assert page.locator('[data-act="storno-back"]').get_attribute("aria-pressed") == "true"
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    _shot(page, f"storno-{width}")
    page.locator('.sheet [data-act="storno-reason"]').first.click()
    page.click('.sheet [data-act="storno-ok"]')
    for _ in range(50):
        if _left(c) == 50:
            break
        page.wait_for_timeout(100)
    assert _left(c) == 50
    assert not errs, errs
    ctx.close()


def test_new_pool_from_product_dialog_and_admin_storno(server, browser):  # noqa: F811
    base, c = server
    ids = _ids(c)
    for p in c.get("/api/admin/pools", auth=AUTH).json()["pools"]:
        c.delete(f"/api/admin/pools/{p['id']}", auth=AUTH)
    ctx = browser.new_context(viewport={"width": 1200, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.on("dialog", lambda d: d.accept())                                     # Rückfrage beim Storno
    _login(page, base, "products/products")
    page.click(f'#ptable [data-edit="{ids["Bratwurst"]}"]')
    page.click('dialog [data-more="stock"]')
    page.check('dialog input[value="pool"]')                                   # noch kein Vorrat: gleich anlegen
    page.fill("#poolform [name=name]", "Würste")
    page.select_option("#poolform [name=unit]", "pcs")
    form = page.locator("dialog", has=page.locator("#poolform"))
    form.locator("[name=left]").fill("80")
    form.locator(".btn.pri").click()
    _until(page, "document.querySelector('#poolvals [name=pool]')?.selectedOptions[0]?.textContent === 'Würste'")
    page.fill("#poolvals [name=use]", "1")
    assert "Verbrauch pro Stück (Stück)" in page.inner_text("#poolvals")
    page.locator("dialog", has=page.locator("#poolvals")).locator(".btn.pri").click()
    _until(page, "!document.querySelector('#poolvals')")
    # Storno in der Verwaltung: «Ware noch da» bei der Position mit Vorrat, nicht beim Mineral
    cu = _order(c, [{"product_id": ids["Bratwurst"], "qty": 3}, {"product_id": ids["Mineral"], "qty": 1}])
    assert cu and _left(c) == 77
    page.evaluate("document.querySelectorAll('dialog[open]').forEach((d) => d.close())")
    page.click('nav button[data-page="orders"]')
    page.click("#ordlist [data-order] >> nth=0")
    page.wait_for_selector("#sgo")
    assert page.locator("[data-back]").count() == 1
    page.click("#sqall")
    page.check("[data-back]")
    page.select_option("#sreason", index=1)
    _shot(page, "admin-storno")
    page.click("#sgo")
    for _ in range(50):
        if _left(c) == 80:
            break
        page.wait_for_timeout(100)
    assert _left(c) == 80
    # Statusanzeige: gleiche Sätze wie die einfache Anzeige (status_simple._stock_line)
    page.goto(base + "/status.html")
    _until(page, "t('status.stock.out', { name: 'x' }) !== 'status.stock.out'")   # Texte geladen
    lines = page.evaluate("""[{ name: 'Bier offen', stock: 4.2, unit: 'l', until: '20:40' }, { name: 'Bier offen', stock: 0, unit: 'l' },
      { name: 'Bratwurst', stock: 8 }, { name: 'Bratwurst', soldout: true, stock: 0 }].map(stockLine)""")
    assert lines == ["Bier offen: noch 4.2 l, reicht bis ca. 20:40", "Bier offen: Vorrat laut Zähler leer",
                     "Bratwurst: noch 8", "Bratwurst ausverkauft"]
    assert not errs, errs
    ctx.close()


def test_alert_again_after_refill_and_editor_keeps_focus(server, browser):  # noqa: F811
    base, c = server
    pid, _ = _setup(c, 50)
    ctx, page, errs = _phone(browser, base, 412)
    _until(page, "S.boot?.can_soldout === true")
    # «Nachschub» wegen der Vorschau bei 100, bis 5 verkauft, Tempo weg, auf 20 aufgefüllt: bei 5 wieder melden
    seen = page.evaluate("""() => {
      const p = S.boot.products[0], out = [];
      STOCK_SEEN.clear(); S.boot.stock_more = null; p.stock_warn = 5; p.soldout = 0; p.pool_id = null;
      for (const [stock, soon] of [[100, 1], [100, 0], [40, 1], [5, 0], [20, 0], [5, 0]]) {
        document.querySelectorAll(".toast").forEach((e) => e.remove());
        p.stock = stock; S.boot.stock_more = { pools: [], until: {}, soon: soon ? [p.id] : [] };
        noteStockLow(); out.push(!!document.querySelector(".toast"));
      }
      return out; }""")
    assert seen == [True, False, False, False, False, True]
    # während des Speicherns weitergetippt: das Feld bleibt dasselbe (Fokus)
    page.evaluate("loadBoot()")
    _until(page, "pools().length === 1")
    page.evaluate(f"openPoolEdit({pid})")
    page.fill("#stockin", "10")
    kept = page.evaluate("""async () => { const el = document.querySelector("#stockin"); el.focus();
      const saving = savePool("left"); el.value = "12"; el.dispatchEvent(new Event("input", { bubbles: true })); await saving;
      return document.activeElement === el && el.isConnected && el.value === "12"; }""")
    assert kept is True and _left(c) == 10
    assert not errs, errs
    ctx.close()


def test_storno_choice_is_fixed_after_lost_answer(server, browser):  # noqa: F811
    """Der Server hat gebucht, die Antwort ging verloren: wiederholt wird genau das Gleiche, ändern geht erst neu geöffnet."""
    base, c = server
    _setup(c, 50)
    ctx, page, errs = _phone(browser, base, 360)
    _open_table(page, "15")
    _tile(page, "Bier 5dl").click()
    page.click("#send")
    page.wait_for_selector('#paystate[data-s="sent"]', timeout=10000)
    page.wait_for_timeout(700)
    page.click('[data-act="storno"]')
    page.click('[data-act="storno-all"]')
    page.locator('.sheet [data-act="storno-reason"]').first.click()

    def lost(route):
        route.fetch()
        route.abort()
    page.route("**/api/orders/storno", lost)
    page.click('.sheet [data-act="storno-ok"]')
    page.wait_for_selector("#storno-sent")
    assert page.locator('[data-act="storno-back"]').is_disabled()
    assert page.locator('.sheet .qty button:not([disabled])').count() == 0
    assert page.evaluate("document.documentElement.scrollWidth") <= 360
    _shot(page, "storno-unklar-360")
    page.unroute("**/api/orders/storno")
    page.click('.sheet [data-act="storno-ok"]')
    page.wait_for_selector(".sheet", state="detached")
    assert _left(c) == 49.5                                                      # wie zuerst gewählt: ohne «Ware noch da»
    assert not [e for e in errs if "ERR_FAILED" not in e], errs
    ctx.close()


def test_admin_stock_dialog_keeps_pool_when_list_is_missing(server, browser):  # noqa: F811
    base, c = server
    pid, ids = _setup(c, 50)
    ctx = browser.new_context(viewport={"width": 1200, "height": 900})
    page = ctx.new_page()
    page.route("**/api/admin/pools", lambda r: r.abort())
    _login(page, base, "products/products")
    page.click(f'#ptable [data-edit="{ids["Bier 5dl"]}"]')
    page.click('dialog [data-more="stock"]')
    _until(page, "document.querySelector('.toast.bad')")
    assert page.locator("#poolvals").count() == 0                               # kein Fenster, das den Vorrat löscht
    page.unroute("**/api/admin/pools")
    page.click(f'#ptable [data-edit="{ids["Bier 5dl"]}"]')
    page.click('dialog [data-more="stock"]')
    page.wait_for_selector("#poolvals")
    assert page.is_checked('dialog input[value="pool"]')
    # ungültiger Verbrauch, dann doch eigene Restmenge: das ausgeblendete Feld hält das Speichern nicht auf
    page.fill("#poolvals [name=use]", "1001")
    page.check('dialog input[name="mode"][value="on"]')
    page.fill("#stockvals [name=stock]", "9")
    page.locator("dialog", has=page.locator("#stockvals")).locator(".btn.pri").click()
    _until(page, "!document.querySelector('#stockvals')")
    p = next(x for x in c.get("/api/admin/products", auth=AUTH).json() if x["id"] == ids["Bier 5dl"])
    assert p["stock"] == 9 and p["pool_id"] is None and pid
    ctx.close()


def test_admin_storno_choice_is_fixed_after_lost_answer(server, browser):  # noqa: F811
    base, c = server
    _, ids = _setup(c, 50)
    _order(c, [{"product_id": ids["Bier 5dl"], "qty": 1}])
    ctx = browser.new_context(viewport={"width": 1200, "height": 900})
    page = ctx.new_page()
    page.on("dialog", lambda d: d.accept())
    _login(page, base, "orders")
    page.click("#ordlist [data-order] >> nth=0")
    page.wait_for_selector("#sgo")
    page.click("#sqall")
    page.select_option("#sreason", index=1)

    def lost(route):
        route.fetch()
        route.abort()
    page.route("**/api/admin/orders/*/storno", lost)
    page.click("#sgo")
    _until(page, "document.querySelector('[data-back]').disabled")
    assert page.locator(".sq:not([disabled])").count() == 0 and page.locator("#sgo").is_enabled()
    page.unroute("**/api/admin/orders/*/storno")
    page.click("#sgo")
    _until(page, "!document.querySelector('#sgo')")                            # neu geöffnet: alles storniert
    assert _left(c) == 49.5
    ctx.close()
