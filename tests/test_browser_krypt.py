"""Verwaltung › Geräte & Netz › Pi: Karte «Daten verschlüsselt» und Dialog «Umstellen …» (T-0-N/FestPOS#3)."""
from __future__ import annotations

import json

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    d = tmp_path_factory.mktemp("krypt")
    (d / "stand.json").write_text(json.dumps({"state": "aus", "chip": "empty", "tool": True, "offen": False}))
    proc, base, c = _start(d, {"FESTPOS_KRYPT_STAND": str(d / "stand.json")})
    yield base
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("width", [1300, 412, 360])
def test_card_and_switch_dialog(server, browser, width):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(server + "/admin.html#devices/pi")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#kryptcard table")
    card = page.inner_text("#kryptcard")
    assert "Daten verschlüsselt (Schlüssel im Chip)" in card and "noch nicht" in card
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.click("[data-kr-on]")
    page.wait_for_selector("dialog .kr-key")
    key = page.inner_text("dialog .kr-key").replace("\n", "-")
    assert len(key) == 39 and key.count("-") == 7, key
    go = page.locator('dialog [data-dlg="save"]')
    assert go.is_disabled() and "Jetzt umstellen" in go.inner_text()
    page.check('dialog [name="printed"]')
    assert go.is_enabled()
    box = page.locator("dialog").bounding_box()
    assert box["x"] >= 0 and box["x"] + box["width"] <= width
    page.click('dialog [data-dlg="cancel"]')
    page.goto(server + "/admin.html#overview")
    page.reload()
    page.wait_for_selector(".todo .krypt-off")
    assert "Daten von Pi" in page.inner_text(".todo") and "noch nicht verschlüsselt" in page.inner_text(".todo")
    assert not errs, errs
    ctx.close()


@pytest.mark.parametrize("width", [1300, 360])
@pytest.mark.parametrize("own", [True, False])
def test_storage_rows(server, browser, width, own):  # noqa: F811
    """Verschlüsselt: FestPOS-Daten und SD-Karte getrennt; sonst eine Zeile «Speicher frei» – Verwaltung und Status."""
    gb = 10 ** 9
    disk = {"disk_free": 1.9 * gb, "disk_total": 2.4 * gb, **({"card_free": 48 * gb, "card_total": 62.5 * gb} if own else {})}

    def fake(key):
        def handler(route):
            r = route.fetch()
            data = r.json()
            for n in data.get(key) or []:
                for k in ("card_free", "card_total"):
                    n["info"].pop(k, None)
                n["info"].update(disk)
            route.fulfill(response=r, json=data)
        return handler
    ctx = browser.new_context(viewport={"width": width, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.route("**/api/admin/system", fake("nodes"))
    page.route("**/api/status", fake("pis"))
    page.goto(server + "/admin.html#devices/pi")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.click("[data-pi]")
    page.wait_for_selector(".pi-kv")
    text = " ".join(" ".join(page.locator(".pi-kv").all_inner_texts()).split())
    if own:
        assert "FestPOS-Daten 1.9 GB frei von 2.4 GB SD-Karte 48 GB frei von 62.5 GB" in text and "Speicher frei" not in text, text
    else:
        assert "Speicher frei 1.9 GB frei von 2.4 GB" in text and "FestPOS-Daten" not in text, text
    assert page.evaluate("document.documentElement.scrollWidth") <= width
    page.goto(server + "/status.html")
    page.click("#cluster .item")
    page.wait_for_selector("#detail-sheet .panel")
    text = " ".join(page.inner_text("#detail-sheet").split())
    if own:
        assert "FestPOS-Daten frei 1.9 GB von 2.4 GB SD-Karte frei 48 GB von 62.5 GB" in text, text
    else:
        assert "Speicher frei 1.9 GB von 2.4 GB" in text and "SD-Karte frei" not in text, text
    assert not errs, errs
    ctx.close()
