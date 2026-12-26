"""R52 am Handheld: Fehlt dem Pi die Geräte-CA, zeigt der Status oben rechts «Gesperrt» statt «Offline», die Details
nennen den Grund, und die WLAN-Hilfe (netFix) schaltet das WLAN nicht aus und ein – der Pi antwortet ja.
Wird übersprungen ohne Chromium."""
from __future__ import annotations

import json

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402

_FULLY = ("window.__calls = [];"
          "window.fully = new Proxy({getBatteryLevel: () => 80, isPlugged: () => false, bind: () => {},"
          " isWifiEnabled: () => true},"
          " {get: (o, k) => k in o ? o[k] : (typeof k === 'string' && /^[a-z]/.test(k) && !['then', 'toJSON'].includes(k)"
          "   ? (...a) => window.__calls.push([k, ...a]) : undefined)});")

# Ein Eintrag im Ausgang, die WLAN-Hilfe seit einer Minute «offline» – dann netFix() einmal laufen lassen. Alles in
# einem Schritt, damit kein flush() den Platzhalter senden kann.
_KICK = """() => {
  outbox.push({client_uuid: 'r52-platzhalter'});
  S.net = 'off'; NETFIX.offSince = Date.now() - 60000; NETFIX.lastKick = 0; NETFIX.kicks = 0;
  const before = window.__calls.filter((c) => c[0] === 'disableWifi').length;
  netFix();
  outbox.pop();
  return window.__calls.filter((c) => c[0] === 'disableWifi').length - before;
}"""


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("r52"))
    yield base, c
    proc.terminate()
    proc.wait(10)


def _blocked(route):
    if "/api/health" in route.request.url:
        route.continue_()
        return
    route.fulfill(status=503, headers={"X-Festpos-Blocked": "phone_certs_missing", "Content-Type": "application/json"},
                  body=json.dumps({"detail": "Bestellen gesperrt", "error_code": "phone_certs_missing"}))


def test_handheld_shows_blocked_instead_of_offline(server, browser):  # noqa: F811
    base, _ = server
    ctx = browser.new_context(viewport={"width": 360, "height": 892}, service_workers="block")   # Route sieht sonst nichts
    ctx.add_init_script(f"localStorage.setItem('festpos.device', JSON.stringify('R52 Handy')); {_FULLY}")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    page.wait_for_selector('[data-act="digit"]')
    assert page.evaluate(_KICK) == 1                          # Gegenprobe: wirklich offline -> WLAN neu verbinden

    page.wait_for_load_state("networkidle")                   # keine Antwort von vorher hebt die Sperre wieder auf
    page.route("**/api/**", _blocked)
    page.evaluate("loadBoot()")
    _until(page, "S.blocked > 0")
    chip = page.locator("#stchip")
    _until(page, "document.querySelector('#stchip')?.dataset.s === 'bad'")
    assert "Gesperrt" in chip.inner_text() and "Offline" not in chip.inner_text()
    _until(page, "[...document.querySelectorAll('.toast.bad')].some((e) => e.textContent.includes('Geräte-CA'))")
    assert page.evaluate(_KICK) == 0                          # Pi antwortet: WLAN in Ruhe lassen
    S_blocked = page.evaluate("S.blocked")
    chip.click()
    page.wait_for_selector(".strow")
    assert "device-ca.crt" in page.locator(".strow").first.inner_text()
    assert page.evaluate("S.blocked") == S_blocked
    page.keyboard.press("Escape")

    page.unroute("**/api/**")                                 # Pi antwortet gar nicht mehr: wieder «Offline»
    page.route("**/api/**", lambda route: route.abort())
    page.evaluate("loadBoot()")
    _until(page, "S.blocked === 0")
    _until(page, "document.querySelector('#stchip')?.textContent.includes('Offline')")
    assert page.evaluate(_KICK) == 1                          # WLAN-Hilfe greift wieder
    page.evaluate("loadBoot()")
    page.unroute("**/api/**")
    page.route("**/api/**", _blocked)                         # gesperrt …
    page.evaluate("loadBoot()")
    _until(page, "S.blocked > 0")
    page.unroute("**/api/**")                                 # … und behoben
    page.evaluate("loadBoot()")
    _until(page, "S.blocked === 0")
    _until(page, "document.querySelector('#stchip')?.dataset.s !== 'bad'")
    assert not [e for e in errs if "status of 503" not in e and "ERR_FAILED" not in e], errs
    ctx.close()
