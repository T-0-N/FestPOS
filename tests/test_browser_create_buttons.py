"""T79 im Browser: Knöpfe zum Erstellen («+ Gerät», «+ Drucker», «+ Produkt», «+ Person», «+ Benutzer», «+ Rolle»)
stehen überall oben rechts in der Kachel ihrer Liste, nicht im Seitenkopf. Handy (360 px) und PC ohne Überbreite.
Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import AUTH, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)

PAGES = [("devices/list", "#dev-add"), ("devices/printers", "#prn-add"), ("products/products", "#prod-add"),
         ("staff", "#staff-add"), ("users", "#user-add"), ("users", "#role-add")]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("create")
    proc, base, c = _start(tmp)
    c.put("/api/admin/settings", auth=AUTH, json={"staff_login": True})          # Seite «Personal» im Menü
    yield base, c
    proc.terminate()
    proc.wait(10)


@pytest.mark.parametrize("width", [360, 1300])
def test_create_buttons_sit_in_their_card(server, browser, width):  # noqa: F811
    base, _ = server
    ctx = browser.new_context(viewport={"width": width, "height": 892})
    page = ctx.new_page()
    errs = _watch(page)
    try:
        page.goto(base + "/admin.html#overview")
        page.fill("#pw", "geheim")
        page.press("#pw", "Enter")
        page.wait_for_selector(".side")
        for target, btn in PAGES:
            page.goto(f"{base}/admin.html#{target}")
            page.reload()                                                  # Seite aus der Adresse (Anmeldung bleibt)
            page.wait_for_selector(f"#main {btn}")
            pos = page.evaluate("""(sel) => {
              const b = document.querySelector('#main ' + sel), card = b.closest('.card'), head = b.closest('.card-head');
              if (!card || !head) return null;
              const r = b.getBoundingClientRect(), c = card.getBoundingClientRect(), h = head.querySelector('h3').getBoundingClientRect();
              return {inCard: r.left >= c.left && r.right <= c.right + 0.5 && r.top >= c.top, right: c.right - r.right,
                      top: r.top - c.top, h3top: h.top - c.top, pageHead: !!document.querySelector('#main > .head-row ' + sel)};
            }""", btn)
            assert pos, f"{target}: {btn} nicht in einer Kachel mit Kopf"
            assert pos["inCard"] and not pos["pageHead"], (target, pos)
            assert pos["right"] < 40, (target, btn, pos)                     # rechts in der Kachel
            assert pos["top"] < pos["h3top"] + 60, (target, btn, pos)         # oben, auf Höhe des Titels (Handy: darunter)
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"), target
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()
