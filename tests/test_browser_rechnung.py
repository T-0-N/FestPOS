"""T58 im Browser: Konto eintragen (Admin), Rechnung im Bestell-Dialog erstellen (PDF), Karte «Rechnungen» im
Tagesabschluss, als bezahlt markieren; 360 px. Übersprungen ohne Playwright/Chromium."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_api import AUTH  # noqa: E402
from tests.test_browser_p4 import browser, _save, _start, _watch  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("rechnung"))
    yield base, c
    proc.terminate()
    proc.wait(10)


def _login(page, base, hash_):
    page.goto(base + "/admin.html#" + hash_)
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")


def _go(page, base, hash_):
    page.goto(base + "/admin.html#" + hash_)
    page.reload()                                          # nur der Anker geändert: sonst lädt die Seite nicht neu
    page.wait_for_selector("#main h2, #user")
    if page.locator("#user").is_visible():
        _login(page, base, hash_)


def test_invoice_in_admin(server, browser):  # noqa: F811
    base, c = server
    ctx = browser.new_context(viewport={"width": 360, "height": 860}, accept_downloads=True)
    page = ctx.new_page()
    errs = _watch(page)
    page.on("dialog", lambda d: d.accept())
    # Konto eintragen (nur Admin): Karte «Rechnungen» im Tagesabschluss
    _login(page, base, "closing")
    page.wait_for_selector("#invcard")
    # die Liste lädt nach der Karte (zuerst «lädt …») – auf den Inhalt warten
    _until(page, "document.getElementById('inv-list').textContent.includes('Für Rechnungen fehlen Konto')")
    page.click("#inv-cfg > summary")
    page.wait_for_selector("#inv-cfg-save")
    for k, v in {"iban": "CH44 3199 9123 0008 8901 2", "name": "Festverein Muster", "street": "Hauptstrasse",
                 "house_no": "1", "zip": "8000", "town": "Zürich"}.items():
        page.fill(f"#inv-cfg-f [name={k}]", v)
    _save(page, "#inv-cfg-f", "#inv-cfg-save")
    page.wait_for_selector("#inv-cfg-kind:has-text('QR-Referenz')")
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0

    # Rechnung zu einer Bestellung
    pids = {p["name"]: p["id"] for p in c.get("/api/bootstrap").json()["products"]}
    oid = c.post("/api/orders", json={"client_uuid": "rechnung-0001", "table": "7", "device": "XCover 1",
                                      "lines": [{"product_id": next(iter(pids.values())), "qty": 3}]}).json()["order_id"]
    _go(page, base, "orders")
    page.wait_for_selector(f'.ordtbl [data-order="{oid}"]')
    page.click(f'.ordtbl [data-order="{oid}"]')
    page.wait_for_selector("dialog[open] #ordinv-new")
    page.click("dialog[open] #ordinv-new")
    page.wait_for_selector("#invnew")
    page.fill("#invnew [name=name]", "Erika Beispiel")
    page.fill("#invnew [name=street]", "Seeweg")
    page.fill("#invnew [name=zip]", "3000")
    page.fill("#invnew [name=town]", "Bern")
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    with page.expect_download() as dl:
        page.click('#invnew >> xpath=ancestor::form//button[@data-dlg="save"]')
    assert dl.value.suggested_filename == "festpos-rechnung-1.pdf"
    assert open(dl.value.path(), "rb").read(4) == b"%PDF"
    page.wait_for_selector("dialog[open] #ordinv-pdf")
    assert "Rechnung 1 (Offen)" in page.inner_text("dialog[open] #ordinv")
    assert page.input_value("dialog[open] #ordpay") == "invoice"
    page.click("dialog[open] #ordclose")

    # Tagesabschluss: offen, dann bezahlt
    _go(page, base, "closing")
    page.wait_for_selector('#inv-list [data-inv="1"]')
    assert "Erika Beispiel" in page.inner_text("#inv-list")
    page.click("[data-inv-paid='1']")
    page.wait_for_selector("#invpaid")
    page.click('#invpaid >> xpath=ancestor::form//button[@data-dlg="save"]')
    _until(page, "!document.querySelector('#inv-list [data-inv=\"1\"]')")     # Filter «Offen»: verschwunden
    assert c.get("/api/admin/invoices?status=paid", auth=AUTH).json()["invoices"][0]["id"] == 1
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    assert [e for e in errs if "Failed to load resource" not in e] == []
    ctx.close()


def test_tab_invoice_and_reminder(server, browser):  # noqa: F811
    """T58: offener Tisch auf Rechnung (Verwaltung › Offene Tische), danach Zahlungserinnerung als PDF."""
    base, c = server
    c.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "any"})
    c.put("/api/admin/invoices/config", auth=AUTH, json={"iban": "CH44 3199 9123 0008 8901 2", "name": "Festverein Muster",
                                                          "zip": "8000", "town": "Zürich"})
    pid = c.get("/api/bootstrap").json()["products"][0]["id"]
    r = c.post("/api/orders", json={"client_uuid": "rechnung-tab-0001", "table": "12", "device": "XCover 1",
                                    "lines": [{"product_id": pid, "qty": 2}]})
    assert r.status_code == 200, r.text
    ctx = browser.new_context(viewport={"width": 360, "height": 860}, accept_downloads=True)
    page = ctx.new_page()
    errs = _watch(page)
    page.on("dialog", lambda d: d.accept())
    _login(page, base, "opentabs")
    page.wait_for_selector("[data-tab-settle]")
    page.click("[data-tab-settle]")
    page.wait_for_selector("dialog[open] [data-tab-invoice]")
    page.click("dialog[open] [data-tab-invoice]")
    page.wait_for_selector("#invnew")
    assert "Tisch 12" in page.inner_text("dialog[open]")
    for k, v in {"name": "Firma Muster AG", "zip": "3000", "town": "Bern"}.items():
        page.fill(f"#invnew [name={k}]", v)
    with page.expect_download() as dl:
        page.click('#invnew >> xpath=ancestor::form//button[@data-dlg="save"]')
    assert open(dl.value.path(), "rb").read(4) == b"%PDF"
    _until(page, "!document.querySelector('[data-tab-settle]')")                 # Tisch geschlossen
    inv = next(x for x in c.get("/api/admin/invoices", auth=AUTH).json()["invoices"] if x["tab_label"] == "12")
    _go(page, base, "closing")
    page.wait_for_selector(f'#inv-list [data-inv="{inv["id"]}"]')
    assert "Tisch 12" in page.inner_text(f'#inv-list [data-inv="{inv["id"]}"]')
    with page.expect_download() as dl:
        page.click(f"[data-inv-remind='{inv['id']}']")
    assert dl.value.suggested_filename == f"festpos-erinnerung-{inv['id']}.pdf"
    page.wait_for_selector(f'#inv-list [data-inv="{inv["id"]}"] [data-inv-reminded]')
    assert "1 Erinnerung" in page.inner_text(f'#inv-list [data-inv="{inv["id"]}"]')
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    assert [e for e in errs if "Failed to load resource" not in e] == []
    ctx.close()
