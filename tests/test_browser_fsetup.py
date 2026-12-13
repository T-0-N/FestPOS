"""T81 im Browser: Geräte & Netz › Einstellungen – eine Kachel «Handhelds einrichten» mit 4 Schritten (WLAN, Fully-App,
Einstellungen & Passwort, QR-Code). Stand «n von 4 erledigt», ✓ pro Schritt, offen ist der erste, der fehlt; Weiter und
Zurück; alles erledigt: «bereit» und zu. 412 und 360 px. Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_apk import _login, _wide  # noqa: E402
from tests.test_browser_p4 import AUTH, _save, _start, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_fully_apk import apk_bytes, axml  # noqa: E402


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    """Fully-Passwort und APK schon da, WLAN fehlt noch."""
    tmp = tmp_path_factory.mktemp("fsetup")
    proc, base, c = _start(tmp, {"FESTPOS_FULLY_DIR": str(tmp / "fully")})
    assert c.put("/api/admin/settings", auth=AUTH, json={"fully_password": "Fully-Test-123"}).status_code == 200
    assert c.post("/api/admin/fully/apk", auth=AUTH, files={"apk": ("Fully-Kiosk-Browser-v1.61.2-emm.apk", apk_bytes(axml()))}).status_code == 200
    yield base, c
    proc.terminate()
    proc.wait(10)


def _state(page) -> list[str]:
    return page.evaluate("[...document.querySelectorAll('#fsetup .fs-steps li')].map(li => li.className.trim())")


def _shown(page) -> list[str]:
    return page.evaluate("[...document.querySelectorAll('#fsetup .fs-step')].filter(s => !s.hidden).map(s => s.dataset.step)")


@pytest.mark.parametrize("width", [412, 360])
def test_setup_card_in_four_steps(server, browser, width):  # noqa: F811
    base, c = server
    c.put("/api/admin/fully/provision", auth=AUTH, json={"ssid": "", "security": "WPA", "apk_local": "1"})
    ctx, page, errs = _login(browser, base, "devices/setup", w=width, h=892)
    try:
        page.wait_for_selector("#fsetup[open]")
        assert "2 von 4 erledigt" in page.inner_text("#fsetup > summary")
        assert _state(page) == ["on", "done", "done", ""] and _shown(page) == ["0"]           # offen: WLAN (fehlt)
        assert page.locator("#fsetup .fs-steps [aria-current=step]").inner_text().strip() == "1 WLAN"
        # Weiter zu Schritt 2: APK und App «FestPOS Tap» als Teile, immer offen
        page.click('#fsetup .fs-step:not([hidden]) .fs-nav [data-fs="1"]')
        assert _shown(page) == ["1"] and _state(page)[:2] == ["", "on"]
        assert page.evaluate("document.activeElement.getAttribute('aria-current')") == "step"     # Fokus folgt
        assert page.locator("#fapk.fs-part[open]").is_visible() and page.locator("#fapk-btn").is_visible()
        page.click("#fapk > summary")                                                       # klappt nicht zu
        assert page.locator("#fapk-btn").is_visible()
        # Schritte direkt antippen; Schritt 3: Passwort und Vorlage
        page.click('#fsetup .fs-steps [data-fs="2"]')
        assert page.locator("#fullyform").is_visible() and page.locator("#ftpl-pin").is_visible()
        page.click('#fsetup .fs-steps [data-fs="3"]')
        assert page.locator("#fprov-form").is_visible()
        assert "Schritt 1" in page.inner_text("#fprov summary")                              # Hinweis nennt den Schritt
        assert page.locator('#fsetup .fs-step:not([hidden]) .fs-nav a[href="#devices/list"]').count() == 1
        assert not _wide(page)
        # WLAN speichern: alles erledigt – «bereit», Kachel zu
        page.click('#fsetup .fs-steps [data-fs="0"]')
        page.fill('#fwlan-form input[name="ssid"]', "FestPOS")
        page.fill('#fwlan-form input[name="wifi_password"]', "wlan-geheim-1")
        _save(page, "#fwlan-form")
        page.wait_for_selector("#fsetup:not([open]) > summary .status.ok")
        assert "bereit" in page.inner_text("#fsetup > summary")
        assert not _wide(page)
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()
