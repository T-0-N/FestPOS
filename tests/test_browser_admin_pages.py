"""Verwaltung: jede Seite und jeder Reiter öffnet ohne JavaScript-Fehler (seit admin.js in ES-Module aufgeteilt ist,
static/admin/). Ein vergessener Import fiele sonst erst beim Klick auf: als ReferenceError oder – weil guard() jeden
Fehler abfängt – als rote Meldung. Im Browser; wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402,F401

# rote Meldungen mitschreiben (sie verschwinden nach 7 s wieder)
BAD_TOASTS = """new MutationObserver((ms) => ms.forEach((m) => m.addedNodes.forEach((n) => {
  if (n.classList && n.classList.contains("toast") && n.classList.contains("bad")) (window.__bad ||= []).push(n.textContent);
}))).observe(document, { childList: true, subtree: true });"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("adminpages"))
    yield base, c
    proc.terminate()
    proc.wait(10)


def test_every_page_and_tab_opens_without_errors(server, browser):  # noqa: F811
    base, _ = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    ctx.add_init_script(BAD_TOASTS)
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector(".side")
    pages = [b.get_attribute("data-page") for b in page.locator(".side button[data-page]").all()]
    assert len(pages) == 12, pages                       # Admin sieht alle Seiten (T34: Kasse & App, Geräte & Netz; F3 Auswertung)
    seen = []
    for pg in pages:
        page.click(f'.side button[data-page="{pg}"]')
        page.wait_for_selector(f'.side button[data-page="{pg}"][aria-current="page"]')
        page.wait_for_selector("#main h2")
        page.wait_for_timeout(300)                       # nachgeladene Karten (Promise.all) abwarten
        tabs = [b.get_attribute("data-tab") for b in page.locator("#main .tabs [data-tab]").all()]
        for tab in tabs:
            page.click(f'#main .tabs [data-tab="{tab}"]')
            page.wait_for_selector(f'#main .tabs [data-tab="{tab}"][aria-selected="true"]')
            page.wait_for_timeout(150)
        seen.append((pg, tabs))
    assert sum(len(tabs) for _, tabs in seen) == 17, seen    # T34: Produkte 5 (F7 Zeitpreise), Kasse & App 4, Geräte & Netz 5, Wartung 2 (Ticketing aus: T83)
    # neu laden mit angemeldeter Sitzung (Start ohne Login-Formular) – ebenfalls ohne Fehler
    page.goto(base + "/admin.html#overview")
    page.wait_for_selector("#main h2")
    page.wait_for_timeout(300)
    net = [e for e in errs if "Failed to load resource" not in e]   # erwartete 4xx (z.B. noch kein Router) zählen nicht
    assert net == [], net
    assert page.evaluate("window.__bad || []") == []
    ctx.close()


def test_stock_fields_greyed_without_stock(server, browser):  # noqa: F811
    """Produkte › Bestand: bei «Ohne Bestand» sind «Noch da» und «Warnen ab» ausgegraut, bei «Mit Restmenge» offen."""
    base, _ = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#products")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.click("#ptable [data-edit] >> nth=0")                            # T28 Stufe 2: über das Fenster
    page.click('dialog[open] [data-more="stock"]')
    page.wait_for_selector("#stockform")
    vals = page.locator("#stockvals")
    assert vals.is_visible() and vals.evaluate("e => e.disabled")    # Normalfall: ohne Bestand
    assert page.locator('#stockform input[name="stock"]').is_disabled()
    assert page.evaluate("getComputedStyle(document.querySelector('#stockvals')).opacity") == "0.45"
    page.check('#stockform input[name="mode"][value="on"]')
    assert not page.locator('#stockform input[name="warn"]').is_disabled()
    page.fill('#stockform input[name="stock"]', "20")
    page.check('#stockform input[name="mode"][value="off"]')
    assert page.locator('#stockform input[name="stock"]').is_disabled()
    page.click('#stockform button[type="submit"]')       # ohne Bestand gespeichert: Spalte «–»
    page.wait_for_selector("#stockform", state="detached")
    page.click("#ptable [data-edit] >> nth=0")
    assert page.inner_text('dialog[open] [data-more="stock"]').endswith("–")
    page.click('dialog[open] [data-dlg="cancel"]')
    assert [e for e in errs if "Failed to load resource" not in e] == []
    ctx.close()


def test_products_sort_az_button(server, browser):  # noqa: F811
    """T26: Knopf «A–Z sortieren» über der Preisliste – nach der Rückfrage stehen Kategorien und Produkte A–Z."""
    base, _ = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#products")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#ptable")
    groups = lambda: page.evaluate("[...document.querySelectorAll('#ptable tr.grp td')].map((td) => td.firstChild.textContent.trim())")  # noqa: E731
    assert groups() == ["Getränke", "Essen"]                              # Demodaten: Getränke zuerst
    page.once("dialog", lambda d: d.accept())
    page.click("#sortaz")
    page.wait_for_selector(".toast")
    page.wait_for_timeout(300)
    assert groups() == ["Essen", "Getränke"]
    names = [page.locator(f"#ptable tr[data-id] >> nth={i} >> .p-name").inner_text() for i in range(3)]
    assert names == ["Bratwurst", "Bier 5dl", "Mineral"]
    assert not [e for e in errs if "Failed to load resource" not in e], errs
    ctx.close()


def test_products_compact_rows_and_edit_dialog(server, browser):  # noqa: F811
    """T28 Stufe 2: Preisliste als kompakte Zeilen; «+ Produkt» und «Bearbeiten» im Fenster; «Aktiv» sofort."""
    base, c = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#products")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#ptable")
    assert page.locator('#ptable input[data-f="name"], #ptable input[data-f="price"]').count() == 0
    page.click("#prod-add")
    page.wait_for_selector("dialog[open] #prodform")
    page.fill('dialog[open] [name="name"]', "Kaffee")
    page.fill('dialog[open] [name="price"]', "3.50")
    page.click('dialog[open] [data-dlg="save"]')
    page.wait_for_selector('#ptable .p-name:text-is("Kaffee")')
    pid = next(p["id"] for p in c.get("/api/admin/products", auth=AUTH).json() if p["name"] == "Kaffee")
    page.click(f'#ptable [data-edit="{pid}"]')
    page.wait_for_selector("dialog[open] #prodform")
    page.fill('dialog[open] [name="price"]', "4")
    page.click('dialog[open] [data-dlg="save"]')
    page.wait_for_selector("dialog[open]", state="detached")
    assert next(p for p in c.get("/api/admin/products", auth=AUTH).json() if p["id"] == pid)["price_cents"] == 400
    # erst schalten, wenn die Liste nach dem Speichern neu gezeichnet ist – sonst ersetzt sie die eben geschaltete Zeile
    _until(page, f"document.querySelector('#ptable tr[data-id=\"{pid}\"] .p-price')?.textContent.includes('4.00')")
    page.uncheck(f'#ptable tr[data-id="{pid}"] [data-f="active"]')          # Betriebsschalter: sofort
    page.wait_for_selector(f'#ptable tr.inactive[data-id="{pid}"]')
    assert not next(p for p in c.get("/api/admin/products", auth=AUTH).json() if p["id"] == pid)["active"]
    c.delete(f"/api/admin/products/{pid}", auth=AUTH)
    assert not [e for e in errs if "Failed to load resource" not in e], errs
    ctx.close()


def test_table_cards_ask_to_switch_on_qr_scan(server, browser):  # noqa: F811
    """Rückmeldung Punkt 4: Tischkarten drucken, während «Tisch per QR-Code scannen» aus ist -> Fenster «Jetzt
    einschalten?». Abbrechen druckt nicht, «Einschalten und weiter» schaltet ein und druckt, danach ohne Frage."""
    base, c = server
    c.put("/api/admin/settings", auth=AUTH, json={"staff_qr": False})
    c.post("/api/admin/tables", auth=AUTH, json={"range_from": 1, "range_to": 3})
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#tables")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#qr")
    jobs = len(c.get("/api/admin/jobs", auth=AUTH).json())
    page.click("#qr button.pri")                                       # als Bon drucken
    page.wait_for_selector("dialog.dlg[open]")
    assert "QR-Scan am Handheld ist ausgeschaltet" in page.inner_text("dialog.dlg")
    page.click('dialog.dlg [data-dlg="cancel"]')                        # abbrechen: nichts gedruckt, bleibt aus
    page.wait_for_selector("dialog.dlg", state="detached")
    assert len(c.get("/api/admin/jobs", auth=AUTH).json()) == jobs
    assert c.get("/api/admin/settings", auth=AUTH).json().get("staff_qr") != "1"
    page.click("#qr button.pri")
    page.click('dialog.dlg [data-dlg="save"]')                          # einschalten und weiter
    for _ in range(50):                                                # gedruckt: Aufträge kommen dazu
        if len(c.get("/api/admin/jobs", auth=AUTH).json()) > jobs:
            break
        page.wait_for_timeout(100)
    after = len(c.get("/api/admin/jobs", auth=AUTH).json())
    assert after > jobs and c.get("/api/admin/settings", auth=AUTH).json().get("staff_qr") == "1"
    page.click("#qr button.pri")                                       # jetzt ohne Frage, druckt wieder
    for _ in range(50):
        if len(c.get("/api/admin/jobs", auth=AUTH).json()) > after:
            break
        page.wait_for_timeout(100)
    assert len(c.get("/api/admin/jobs", auth=AUTH).json()) > after and page.locator("dialog.dlg").count() == 0
    assert not errs, errs
    ctx.close()


def test_allergens_and_age_dialog(server, browser):  # noqa: F811
    """T56/T57: Produkte › Bearbeiten › «Allergene & Alter» – Liste nur bei «enthält», Altersgrenze; 360 px."""
    base, _ = server
    ctx = browser.new_context(viewport={"width": 360, "height": 800})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#products")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.click("#ptable [data-edit] >> nth=0")
    assert "keine Angabe" in page.inner_text('dialog[open] [data-more="info"]')
    page.click('dialog[open] [data-more="info"]')
    page.wait_for_selector("#infoform")
    assert page.locator("#allergens").evaluate("e => e.disabled")
    page.check('#infoform input[name="mode"][value="list"]')
    page.check('#infoform input[name="al"][value="gluten"]')
    page.check('#infoform input[name="al"][value="milk"]')
    page.select_option('#infoform select[name="age"]', "16")
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    page.evaluate("document.querySelector('#ptable').dataset.old = '1'")
    page.click('dialog[open] [data-dlg="save"]')
    page.wait_for_selector("#infoform", state="detached")
    # die Liste lädt nach dem Speichern neu – erst die neue Liste öffnen (unter Last kam sonst die alte zum Zug)
    _until(page, "document.querySelector('#ptable') && !document.querySelector('#ptable').dataset.old")
    page.click("#ptable [data-edit] >> nth=0")
    assert page.inner_text('dialog[open] [data-more="info"]').endswith("Gluten, Milch · ab 16")
    page.click('dialog[open] [data-dlg="cancel"]')
    assert [e for e in errs if "Failed to load resource" not in e] == []
    ctx.close()


def test_takeaway_vat_columns(server, browser):  # noqa: F811
    """T52: MWST und «Mitnehmen» eingeschaltet – Kategorie-Spalte und Auswahl im Produkt-Dialog; 360 px."""
    base, c = server
    c.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": ""})
    c.put("/api/admin/pickup", auth=AUTH, json={"enabled": True, "bon": False})
    try:
        ctx = browser.new_context(viewport={"width": 360, "height": 800})
        page = ctx.new_page()
        errs = _watch(page)
        page.goto(base + "/admin.html#products")
        page.fill("#user", "admin")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.click('#main .tabs [data-tab="categories"]')
        page.wait_for_selector('#ctable [data-f="vat_take"]')
        assert "MWST beim Mitnehmen" in page.inner_text("#ctable thead")
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        cid = int(page.get_attribute("#ctable tbody tr >> nth=0", "data-id"))
        page.select_option('#ctable [data-f="vat_take"] >> nth=0', "reduced")
        for _ in range(50):
            cat = next(x for x in c.get("/api/admin/categories", auth=AUTH).json() if x["id"] == cid)
            if cat["vat_code_takeaway"] == "reduced":
                break
            page.wait_for_timeout(100)
        assert cat["vat_code_takeaway"] == "reduced"
        page.click('#main .tabs [data-tab="products"]')
        page.click("#ptable [data-edit] >> nth=0")
        page.wait_for_selector('dialog[open] select[name="vat_take"]')
        pid = int(page.get_attribute("#ptable tbody tr[data-id] >> nth=0", "data-id"))
        page.select_option('dialog[open] select[name="vat_take"]', "lodging")
        assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
        page.click('dialog[open] [data-dlg="save"]')
        page.wait_for_selector("dialog[open]", state="detached")
        prod = next(x for x in c.get("/api/admin/products", auth=AUTH).json() if x["id"] == pid)
        assert prod["vat_code_takeaway"] == "lodging"
        page.wait_for_selector("#ptable")
        page.wait_for_selector("#ptable >> text=Mitnehmen: Beherbergung", timeout=5000)        # Liste neu gezeichnet
        assert [e for e in errs if "Failed to load resource" not in e] == []
        ctx.close()
    finally:
        c.put("/api/admin/vat", auth=AUTH, json={"enabled": False, "number": ""})
        c.put("/api/admin/pickup", auth=AUTH, json={"enabled": False, "bon": False})


def test_stock_save_updates_row_and_keeps_drafts(server, browser):  # noqa: F811
    """R97: Nach dem Speichern des Bestands zeigt die Zeile sofort den neuen Stand; eine angefangene neue Kategorie
    bleibt stehen (nur die Zeile wird nachgeführt, nicht die ganze Seite)."""
    base, c = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#products")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    pid = page.get_attribute("#ptable tr[data-id] >> nth=0", "data-id")
    try:
        page.click('#main .tabs [data-tab="categories"]')
        page.fill("#newcat input[name=name]", "Neue Kat")
        page.click('#main .tabs [data-tab="products"]')
        page.click(f'#ptable [data-edit="{pid}"]')
        page.click('dialog[open] [data-more="stock"]')
        page.wait_for_selector("#stockform")
        page.check('#stockform input[name="soldout"]')
        page.click('#stockform button[type="submit"]')
        page.wait_for_selector("#stockform", state="detached")
        assert "Ausverkauft" in page.inner_text(f'#ptable tr[data-id="{pid}"] .p-cell')
        assert page.input_value("#newcat input[name=name]") == "Neue Kat"
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        c.put(f"/api/admin/products/{pid}/stock", auth=AUTH, json={"soldout": False})
        ctx.close()


def test_stock_save_during_pending_redraw(server, browser):  # noqa: F811
    """R97: Lädt gerade noch ein älteres Zeichnen der Produktseite, während der Bestand gespeichert wird, zeichnet es
    nicht mit dem alten Stand über die gespeicherte Zeile (sondern die Seite lädt frisch)."""
    base, c = server
    ctx = browser.new_context(viewport={"width": 1300, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html#products")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    pid = page.get_attribute("#ptable tr[data-id] >> nth=0", "data-id")
    held: list = []
    try:
        page.route("**/api/admin/menus", lambda r: held.append(r))       # Menüs zurückhalten: Zeichnen wartet
        page.click('.side [data-page="products"]')                      # älteres Zeichnen startet und wartet
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held
        page.click(f'#ptable [data-edit="{pid}"]')
        page.click('dialog[open] [data-more="stock"]')
        page.wait_for_selector("#stockform")
        page.check('#stockform input[name="soldout"]')
        page.click('#stockform button[type="submit"]')
        page.wait_for_selector("#stockform", state="detached")
        for r in held:
            r.continue_()
        page.unroute("**/api/admin/menus")
        page.wait_for_timeout(500)
        _until(page, f"document.querySelector('#ptable tr[data-id=\"{pid}\"] .p-cell')?.textContent.includes('Ausverkauft')")
        page.wait_for_timeout(500)                                      # auch danach nicht mit dem alten Stand übermalt
        assert "Ausverkauft" in page.inner_text(f'#ptable tr[data-id="{pid}"] .p-cell')
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        c.put(f"/api/admin/products/{pid}/stock", auth=AUTH, json={"soldout": False})
        ctx.close()
