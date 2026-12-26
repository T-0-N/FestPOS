"""Im echten Browser: Fehlt ein Text in der Sprachdatei, die der Browser gespeichert hat (z.B. war der Pi nach einem
Update beim Öffnen zu langsam, und es galt die ältere Datei aus dem Gerät), holt i18n.js die Sprachdatei neu –
sonst stünde bis zum Neuladen der Schlüssel statt des Texts da (z.B. «admin.os.e_kept»)."""
from __future__ import annotations

import pytest

from tests.test_browser_p4 import _start, browser  # noqa: F401
from tests.test_browser_receipt import _until

KEY = "admin.os.e_kept"


def test_missing_text_reloads_the_language_file(tmp_path, browser):  # noqa: F811
    proc, base, _ = _start(tmp_path)
    try:
        page = browser.new_page()
        page.goto(base + "/status.html")
        _until(page, "Object.keys(localStorage).some((k) => k.startsWith('festpos.i18n.'))")
        page.evaluate("""(key) => {                              // gespeicherte Datei «älter»: ohne den Text
            for (const k of Object.keys(localStorage).filter((k) => k.startsWith('festpos.i18n.'))) {
                const cat = JSON.parse(localStorage.getItem(k)); delete cat[key];
                localStorage.setItem(k, JSON.stringify(cat));
            }}""", KEY)
        page.route("**/i18n/*.json", lambda route: route.abort())  # Server beim Öffnen nicht erreichbar
        page.reload()
        _until(page, f"typeof I18n !== 'undefined' && !I18n.has('{KEY}') && I18n.has('admin.os.e_broken')")
        page.unroute("**/i18n/*.json")
        assert page.evaluate(f"I18n.t('{KEY}', {{ names: 'x' }})") == KEY    # fehlt: holt die Datei neu
        _until(page, f"I18n.has('{KEY}')", 10000)
        assert page.evaluate(f"I18n.t('{KEY}', {{ names: 'chromium' }})").endswith("chromium")
    finally:
        proc.terminate()
        proc.wait(timeout=10)


def test_late_reload_does_not_replace_a_newer_language_choice(tmp_path, browser):  # noqa: F811
    """Kommt das Nachladen erst an, nachdem eine andere Sprache gewählt wurde, gilt die gewählte."""
    proc, base, _ = _start(tmp_path)
    try:
        page = browser.new_page()
        page.goto(base + "/status.html")
        _until(page, "typeof I18n !== 'undefined' && I18n.has('admin.os.e_broken')")
        page.evaluate("""() => {                                  // alles ausser Englisch kommt 1 s später
            const real = window.fetch;
            window.fetch = (u, o) => String(u).includes('/en.json') ? real(u, o)
                : new Promise((r) => setTimeout(r, 1000)).then(() => real(u, o));
        }""")
        page.evaluate("I18n.t('test.fehlt.nachladen')")                 # fehlt: Nachladen startet (verzögert)
        assert page.evaluate("I18n.load('en').then(() => I18n.lang)") == "en"
        page.wait_for_timeout(1500)
        assert page.evaluate("I18n.lang") == "en"
    finally:
        proc.terminate()
        proc.wait(timeout=10)


if __name__ == "__main__":
    pytest.main([__file__])


def test_invoice_toast_uses_the_seat_word(tmp_path, browser):  # noqa: F811
    """Rechnung storniert, Tisch wieder offen: mit «Platz» im Anlass sagt die Meldung «Platz» (WORD_KEYS in i18n.js)."""
    proc, base, _ = _start(tmp_path)
    try:
        page = browser.new_page()
        page.goto(base + "/status.html")
        _until(page, "typeof I18n !== 'undefined' && I18n.has('admin.invoice.cancelled_tab')")
        assert "Tisch" in page.evaluate("I18n.t('admin.invoice.cancelled_tab')")
        page.evaluate("I18n.setTableWord('Platz')")
        text = page.evaluate("I18n.t('admin.invoice.cancelled_tab')")
        assert "Platz" in text and "Tisch" not in text
    finally:
        proc.terminate()
        proc.wait(timeout=10)
