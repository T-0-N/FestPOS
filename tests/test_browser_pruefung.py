"""T48/T49 im Browser: Verwaltung › Tagesabschluss – Karte «Paket für die Steuerprüfung» lädt ZIP und PDF; 1300 und 360 px.
Übersprungen ohne Playwright/Chromium."""
from __future__ import annotations

import io
import json
import zipfile

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import browser, _save, _start, _watch  # noqa: E402,F401  (browser = Fixture)


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("pruefung")
    proc, base, c = _start(tmp)
    yield base
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("width", [1300, 360])
def test_download_package(server, browser, width):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 900}, accept_downloads=True)
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(server + "/admin.html#closing")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#pruefcard")
    assert "Steuerprüfung" in page.inner_text("#pruefcard")
    page.fill("#pruefcard [name=von]", "2026-01-01")
    page.fill("#pruefcard [name=bis]", "2026-12-31")
    with page.expect_download() as dl:
        page.click("#pruef-dl")
    assert dl.value.suggested_filename == "festpos-pruefung-2026-01-01_2026-12-31.zip"
    z = zipfile.ZipFile(io.BytesIO(open(dl.value.path(), "rb").read()))
    assert json.loads(z.read("inhalt.json"))["kind"] == "pruefung"
    page.click("#sigkey > summary")                         # T50: öffentlicher Prüfschlüssel
    page.wait_for_selector("#sigkey-dl")
    assert "Fingerabdruck" in page.inner_text("#sigkey")
    with page.expect_download() as dl:                       # T49: Verfahrensdokumentation
        page.click("#verfahren-dl")
    assert dl.value.suggested_filename.startswith("festpos-verfahren-")
    assert open(dl.value.path(), "rb").read(4) == b"%PDF"
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    assert [e for e in errs if "Failed to load resource" not in e] == []
    ctx.close()


def test_mwst_help_card(server, browser):  # noqa: F811
    """T53: Periode wählen (Quartal setzt die Daten), Berechnen, Saldosteuersätze aufklappen; 360 px."""
    ctx = browser.new_context(viewport={"width": 360, "height": 900})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(server + "/admin.html#closing")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector("#mwstcard")
    page.select_option("#mwstcard [name=preset]", "h2")
    assert page.input_value("#mwstcard [name=von]").endswith("-07-01")
    assert page.input_value("#mwstcard [name=bis]").endswith("-12-31")
    page.click("#mwst-go")
    page.wait_for_selector("#mwst-out .hint")
    assert "Keine Tagesabschlüsse" in page.inner_text("#mwst-out")
    page.click("#mwst-extra > summary")                                        # Ergänzungen (nicht gespeichert)
    page.fill("#mwst-extra [name=x_normal]", "abc")
    page.click("#mwst-go")
    page.wait_for_selector(".toast.bad", state="attached")
    page.fill("#mwst-extra [name=x_normal]", "1250.50")
    page.fill("#mwst-extra [name=vorsteuer]", "20")
    with page.expect_response(lambda r: "/vat/report" in r.url) as resp:
        page.click("#mwst-go")
    assert "extra=normal:125050" in resp.value.url and "vorsteuer=2000" in resp.value.url and resp.value.ok
    page.evaluate("document.querySelectorAll('.toast').forEach((e) => e.remove())")
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    page.click("#mwst-cfg > summary")
    page.wait_for_selector("#mwst-save")
    page.fill("#mwst-cfg-f [name=s_normal]", "5,1")
    _save(page, "#mwst-cfg-f", "#mwst-save")
    page.wait_for_selector(".toast", state="attached")
    assert page.locator(".toast.bad").count() == 0 and "Gespeichert" in page.inner_text(".toast")
    assert page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth") <= 0
    assert [e for e in errs if "Failed to load resource" not in e] == []
    ctx.close()
