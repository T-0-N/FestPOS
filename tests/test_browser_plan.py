"""Tischplan im Browser: Editor in der Verwaltung (Bereich, Grundriss, Tische setzen/ziehen, Reihe, Rückgängig) und
Tischwahl am Handy (Umschalter Plan | Nummer, Bereiche, Zoom, Auswahl bei engen Tischen, 360 px).
Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import io

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import AUTH, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402

PHONE = {"X-Test-Cert": "XCover 1", "X-Test-Client": "192.168.55.101"}


def _png(w: int, h: int) -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (w, h), "white")
    ImageDraw.Draw(im).rectangle((10, 10, w - 10, h - 10), outline="black", width=8)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    proc, base, c = _start(tmp_path_factory.mktemp("plan"), target="tests.asgi_testphone:app")
    yield base, c
    proc.terminate()
    proc.wait(10)


def _plan(c, tables: dict[str, tuple]) -> int:
    """Bereich «Saal» mit Grundriss und diesen Tischen {Label: (x, y, w, h, shape)}; liefert die Bereichs-ID."""
    p = c.get("/api/admin/plan", auth=AUTH).json()
    for a in p["areas"]:
        c.delete(f"/api/admin/plan/areas/{a['id']}", auth=AUTH)
    p = c.post("/api/admin/plan/areas", auth=AUTH, json={"name": "Saal"}).json()
    aid = p["areas"][0]["id"]
    c.post(f"/api/admin/plan/areas/{aid}/image", auth=AUTH, files={"file": ("g.png", _png(500, 700), "image/png")})
    ids = {x["label"]: x["id"] for x in p["tables"]}
    r = c.put(f"/api/admin/plan/areas/{aid}", auth=AUTH, json={"tables": [
        {"id": ids[k], "x": v[0], "y": v[1], "w": v[2], "h": v[3], "shape": v[4]} for k, v in tables.items()]})
    assert r.status_code == 200, r.text
    c.put("/api/admin/plan/settings", auth=AUTH, json={"start": "plan"})
    return aid


def _phone(browser, base, width=412):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 892}, extra_http_headers=PHONE, has_touch=True)
    ctx.add_init_script("localStorage.setItem('festpos.device', JSON.stringify('Plan'))")
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/index.html")
    return ctx, page, errs


def test_phone_picks_table_in_plan_and_remembers_view(server, browser):  # noqa: F811
    base, c = server
    _plan(c, {"1": (100, 300, 60, 240, "bench"), "2": (400, 300, 60, 240, "bench"), "3": (700, 900, 90, 90, "round")})
    ctx, page, errs = _phone(browser, base)
    page.wait_for_selector("#plwrap .pl-t")
    assert page.locator('[data-act="table-view"][data-v="plan"]').get_attribute("aria-pressed") == "true"
    assert page.locator("#pl img").count() == 1                         # Grundriss
    assert page.locator("#plwrap .pl-t").count() == 3
    # Tisch antippen öffnet ihn
    page.click('[data-act="plan-table"][data-t="2"]')
    page.wait_for_selector(".grid .tile")
    assert page.evaluate("S.table") == "2"
    page.go_back()
    page.wait_for_selector("#plwrap")
    # Zoom: + vergrössert, ⤢ zeigt wieder alles
    w0 = page.evaluate("document.getElementById('pl').offsetWidth")
    page.click('[data-act="plan-zoom"][data-d="in"]')
    assert page.evaluate("document.getElementById('pl').offsetWidth") > w0 * 1.5
    page.click('[data-act="plan-zoom"][data-d="fit"]')
    assert page.evaluate("document.getElementById('pl').offsetWidth") == w0
    # Nummer gewählt: bleibt nach dem Neuladen
    page.click('[data-act="table-view"][data-v="number"]')
    page.wait_for_selector('[data-act="digit"]')
    page.reload()
    page.wait_for_selector('[data-act="digit"]')
    assert page.locator('[data-act="table-view"][data-v="number"]').get_attribute("aria-pressed") == "true"
    page.click('[data-act="table-view"][data-v="plan"]')
    page.wait_for_selector("#plwrap .pl-t")
    assert errs == [], errs
    ctx.close()


def test_phone_asks_when_tables_overlap_and_fits_360(server, browser):  # noqa: F811
    base, c = server
    _plan(c, {"1": (450, 600, 60, 60, "round"), "2": (480, 620, 60, 60, "round"), "3": (100, 100, 120, 80, "rect")})
    ctx, page, errs = _phone(browser, base, width=360)
    page.wait_for_selector("#plwrap .pl-t")
    assert page.evaluate("document.scrollingElement.scrollWidth") <= 360
    # zwischen die Nummern 1 und 2 tippen: die App fragt, welcher Tisch
    b1 = page.locator('[data-t="1"] b').bounding_box()
    b2 = page.locator('[data-t="2"] b').bounding_box()
    page.mouse.click((b1["x"] + b1["width"] / 2 + b2["x"] + b2["width"] / 2) / 2, (b1["y"] + b1["height"] / 2 + b2["y"] + b2["height"] / 2) / 2)
    page.wait_for_selector(".sheet .pl-which")
    assert page.locator(".sheet .pl-which button").count() == 2
    page.click('.sheet .pl-which [data-t="2"]')
    page.wait_for_selector(".grid .tile")
    assert page.evaluate("S.table") == "2"
    assert errs == [], errs
    ctx.close()


def test_without_plan_table_choice_is_unchanged(server, browser):  # noqa: F811
    base, c = server
    _plan(c, {"1": (100, 100, 60, 60, "round")})
    c.put("/api/admin/plan/settings", auth=AUTH, json={"start": "off"})
    ctx, page, errs = _phone(browser, base)
    page.wait_for_selector('[data-act="digit"]')
    assert page.locator('[data-act="table-view"]').count() == 0
    c.put("/api/admin/plan/settings", auth=AUTH, json={"start": "plan"})
    ctx.close()


def _admin(browser, base):  # noqa: F811
    ctx = browser.new_context(viewport={"width": 1300, "height": 1000})
    page = ctx.new_page()
    errs = _watch(page)
    page.goto(base + "/admin.html")
    page.fill("#user", "admin")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    page.wait_for_selector(".side")
    page.click('.side button[data-page="tables"]')
    page.wait_for_selector("#plancard h3")
    return ctx, page, errs


def _saved(c, label: str) -> dict:
    return next(x for x in c.get("/api/admin/plan", auth=AUTH).json()["tables"] if x["label"] == label)


def test_admin_editor_place_drag_row_undo(server, browser):  # noqa: F811
    base, c = server
    for a in c.get("/api/admin/plan", auth=AUTH).json()["areas"]:
        c.delete(f"/api/admin/plan/areas/{a['id']}", auth=AUTH)
    ctx, page, errs = _admin(browser, base)
    page.once("dialog", lambda d: d.accept("Terrasse"))
    page.click('[data-act="area-add"]')
    page.wait_for_selector("#pe-cv")
    # Tisch 1 aus «Nicht im Plan» setzen
    page.click('[data-place]:has-text("1")')
    page.wait_for_selector('.pe-t[data-k]')
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    first = _saved(c, "1")
    assert first["placed"] and first["shape"] == "rect"
    # ziehen
    t = page.locator(".pe-t").first
    t.scroll_into_view_if_needed()
    box = t.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] - 60, box["y"] - 80, steps=6)
    page.mouse.up()
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    moved = _saved(c, "1")
    assert moved["x"] < first["x"] and moved["y"] < first["y"]
    # Form rund
    page.click('[data-shape="round"]')
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    assert _saved(c, "1")["shape"] == "round"
    # Rückgängig: wieder eckig
    page.click('[data-act="undo"]')
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    assert _saved(c, "1")["shape"] == "rect"
    # Reihe von 3 Festbänken ab T1 (die Tische gibt es noch nicht – werden angelegt)
    page.fill('#pe-rowform [name="n"]', "3")
    page.fill('#pe-rowform [name="from"]', "T1")
    page.select_option('#pe-rowform [name="shape"]', "bench")
    page.click("#pe-rowform button")
    _until(page, "document.querySelectorAll('.pe-t').length === 4")
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    rows = [_saved(c, f"T{i}") for i in (1, 2, 3)]
    assert all(r["placed"] and r["shape"] == "bench" for r in rows)
    assert rows[0]["y"] == rows[1]["y"] == rows[2]["y"] and rows[0]["x"] < rows[1]["x"] < rows[2]["x"]
    # Entf nimmt die gewählten (die Reihe) aus dem Plan
    page.locator("#pe-cv").focus()
    page.keyboard.press("Delete")
    _until(page, "document.querySelectorAll('.pe-t').length === 1")
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    assert not _saved(c, "T2")["placed"]
    # Grundriss hochladen
    page.set_input_files("#pe-file", files=[{"name": "g.png", "mimeType": "image/png", "buffer": _png(600, 300)}])
    page.wait_for_selector("#pe-cv img")
    area = c.get("/api/admin/plan", auth=AUTH).json()["areas"][0]
    assert area["image"] and area["ratio"] == 500
    assert errs == [], errs
    ctx.close()


def _touch(cdp, kind: str, pts: list[tuple[float, float]]) -> None:
    cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": [{"x": x, "y": y, "id": i} for i, (x, y) in enumerate(pts)]})


def test_pinch_zooms_and_moves_at_the_same_time(server, browser):  # noqa: F811
    """Rückmeldung 2.11.: mit zwei Fingern zugleich zoomen und verschieben; leicht gezoomt auch nach links/rechts."""
    base, c = server
    _plan(c, {"1": (100, 300, 60, 240, "bench"), "2": (800, 900, 90, 90, "round")})
    ctx, page, errs = _phone(browser, base)
    page.wait_for_selector("#plwrap .pl-t")
    cdp = ctx.new_cdp_session(page)
    r = page.locator("#plwrap").bounding_box()
    cx, cy = r["x"] + r["width"] / 2, r["y"] + r["height"] / 2
    w0 = page.evaluate("document.getElementById('pl').offsetWidth")
    # zwei Finger auseinander (Zoom ~2) und gleichzeitig 60 px nach rechts
    _touch(cdp, "touchStart", [(cx - 40, cy), (cx + 40, cy)])
    for k in range(1, 9):
        f = k / 8
        _touch(cdp, "touchMove", [(cx - 40 - 40 * f + 60 * f, cy), (cx + 40 + 40 * f + 60 * f, cy)])
    _touch(cdp, "touchEnd", [])
    w1 = page.evaluate("document.getElementById('pl').offsetWidth")
    assert 1.8 < w1 / w0 < 2.2
    # der Punkt unter der Fingermitte ist mitgewandert: ohne Verschieben stünde der Plan 60 px weiter links
    left = page.evaluate("document.getElementById('pl').offsetLeft")
    plain = (r["width"] - w0) / 2 * 2 - r["width"] / 2      # Zoom 2 um die Mitte: left = 2·left0 − W0/2
    assert abs(left - (plain + 60)) < 12, (left, plain)
    # nur wenig gezoomt (Plan schmaler als die Fläche): trotzdem nach links/rechts verschiebbar
    page.click('[data-act="plan-zoom"][data-d="fit"]')
    page.evaluate("zoomAt(1.2, 100, 100)")
    before = page.evaluate("document.getElementById('pl').offsetLeft")
    page.mouse.move(cx, cy)
    page.mouse.down()
    page.mouse.move(cx + 50, cy, steps=5)
    page.mouse.up()
    assert page.evaluate("document.getElementById('pl').offsetLeft") > before + 30
    assert errs == [], errs
    ctx.close()


def test_status_hint_never_hides_the_table_number(server, browser):  # noqa: F811
    """Rückmeldung 2.11.: «Küche – Papier fast leer» im Kopf verdrängte «Platz 102». Der Titel hat Vorrang (360 px)."""
    base, c = server
    c.put("/api/admin/plan/settings", auth=AUTH, json={"start": "number"})
    c.put("/api/admin/settings", auth=AUTH, json={"table_word": "Platz"})
    try:
        ctx, page, errs = _phone(browser, base, width=360)
        page.wait_for_selector('[data-act="digit"]')
        for d in "102":
            page.click(f'[data-act="digit"][data-d="{d}"]')
        page.click('[data-act="table-ok"]')
        page.wait_for_selector(".grid .tile")
        _until(page, "document.getElementById('stchip')?.dataset.s === 'bad'", 15000)   # Testdrucker: Ausfall
        h1 = page.evaluate("(() => { const h = document.querySelector('header.top h1'); return [h.textContent, h.scrollWidth, h.clientWidth]; })()")
        assert h1[0] == "Platz 102" and h1[1] <= h1[2], h1
        assert page.evaluate("document.scrollingElement.scrollWidth") <= 360
        ctx.close()
    finally:
        c.put("/api/admin/settings", auth=AUTH, json={"table_word": "Tisch"})
        c.put("/api/admin/plan/settings", auth=AUTH, json={"start": "plan"})


def test_editor_guides_last_size_and_label_rotation(server, browser):  # noqa: F811
    """Hilfslinien rasten an der Kante eines anderen Tisches ein (auch neben dem Raster), neue Tische bekommen Form und
    Grösse des zuletzt bearbeiteten, Beschriftungen lassen sich drehen (auch am Handy)."""
    base, c = server
    aid = _plan(c, {"1": (103, 100, 120, 80, "rect"), "2": (500, 600, 120, 80, "rect")})
    c.put(f"/api/admin/plan/areas/{aid}", auth=AUTH, json={"remove": [_saved(c, "3")["id"]]})
    ctx, page, errs = _admin(browser, base)
    page.wait_for_selector(".pe-t")
    page.click('.pe-areas [data-area]')
    page.wait_for_selector('.pe-t[data-k]')
    k2 = f"t{_saved(c, '2')['id']}"
    t2 = page.locator(f'.pe-t[data-k="{k2}"]')
    cv = page.locator("#pe-cv").bounding_box()
    unit = cv["width"] / 1000
    box = t2.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    dx = (106 - 500) * unit                                  # 3 Einheiten neben der linken Kante von Tisch 1
    page.mouse.move(box["x"] + box["width"] / 2 + dx, box["y"] + box["height"] / 2 - 100, steps=8)
    assert page.locator(".pe-guide.v").count() == 1          # Hilfslinie sichtbar, solange gezogen wird
    page.mouse.up()
    assert page.locator(".pe-guide").count() == 0
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    assert _saved(c, "2")["x"] == 103                        # eingerastet, nicht am Raster (100/110)
    # Grösse ändern -> der nächste neue Tisch bekommt sie
    page.fill("#pe-w", "200")
    page.locator("#pe-w").dispatch_event("change")
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    page.click('[data-place]:has-text("3")')
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    t3 = _saved(c, "3")
    assert t3["placed"] and t3["w"] == 200 and t3["h"] == 80 and t3["shape"] == "rect"
    # Beschriftung: neu, Text drehen 90°
    page.click('[data-act="label-add"]')
    page.wait_for_selector(".pe-l.sel")
    page.click('#pe-side [data-rot="90"]')
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    lab = c.get("/api/admin/plan", auth=AUTH).json()["areas"][0]["labels"]
    assert lab[-1]["r"] == 90
    assert "rotate(90deg)" in page.locator(".pe-l").last.get_attribute("style")
    # die nächste Beschriftung übernimmt Grösse und Drehung
    page.click('[data-act="label-add"]')
    _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
    lab = c.get("/api/admin/plan", auth=AUTH).json()["areas"][0]["labels"]
    assert lab[-1]["r"] == 90 and lab[-1]["w"] == lab[-2]["w"]
    assert errs == [], errs
    ctx.close()
    # am Handy gedreht
    ctx, page, errs = _phone(browser, base)
    page.wait_for_selector("#plwrap .pl-fx")
    assert "rotate(90deg)" in page.locator("#plwrap .pl-fx").first.get_attribute("style")
    ctx.close()


def test_editor_crowd_check_after_drag_without_guide(server, browser):  # noqa: F811
    """Tisch nahe an einen anderen ziehen und loslassen, ohne dass eine Hilfslinie einrastet: der Hinweis «nahe
    beieinander» erscheint sofort (die Prüfung ruht nur während des Ziehens)."""
    base, c = server
    aid = _plan(c, {"1": (100, 100, 120, 80, "rect"), "2": (500, 600, 120, 80, "rect")})
    c.put(f"/api/admin/plan/areas/{aid}", auth=AUTH, json={"remove": [_saved(c, "3")["id"]]})
    ctx, page, errs = _admin(browser, base)
    try:
        page.wait_for_selector(".pe-t")
        page.click('.pe-areas [data-area]')
        page.wait_for_selector('.pe-t[data-k]')
        assert "gut antippen" in page.inner_text("#pe-side")
        t2 = page.locator(f'.pe-t[data-k="t{_saved(c, "2")["id"]}"]')
        cv = page.locator("#pe-cv").bounding_box()
        unit = cv["width"] / 1000
        box = t2.bounding_box()
        page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        page.mouse.down()
        # Mitte auf (245, 195): keine Kante und keine Mitte von Tisch 1 in Reichweite einer Hilfslinie
        page.mouse.move(cv["x"] + 245 * unit, cv["y"] + 195 * unit, steps=8)
        assert page.locator(".pe-guide").count() == 0
        page.mouse.up()
        _until(page, "document.getElementById('pe-side').textContent.includes('nahe')")
        _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()


def test_editor_area_switch_keeps_edit_made_while_saving(server, browser):  # noqa: F811
    """Bereich wechseln, während ein Speichern unterwegs ist, und in dieser Zeit nochmals etwas ändern: auch diese
    Änderung wird im bisherigen Bereich gespeichert, bevor der andere Bereich erscheint."""
    base, c = server
    aid = _plan(c, {"1": (100, 100, 120, 80, "rect"), "2": (500, 600, 120, 80, "rect")})
    other = c.post("/api/admin/plan/areas", auth=AUTH, json={"name": "Garten"}).json()
    oid = next(a["id"] for a in other["areas"] if a["id"] != aid)
    ctx, page, errs = _admin(browser, base)
    held: list = []
    hold = {"on": True}

    def gate(route):
        if route.request.method == "PUT" and hold["on"]:
            held.append(route)
        else:
            route.continue_()
    page.route("**/api/admin/plan/areas/*", gate)
    try:
        page.click(f'.pe-areas [data-area="{aid}"]')
        tid = _saved(c, "2")["id"]
        page.click(f'.pe-t[data-k="t{tid}"]')
        page.keyboard.press("Shift+ArrowRight")                 # 1. Änderung: Speichern startet, Antwort bleibt aus
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held
        page.click(f'.pe-areas [data-area="{oid}"]')            # Wechsel wartet auf das laufende Speichern
        page.keyboard.press("Shift+ArrowDown")                  # 2. Änderung während des Wartens: Zeitgeber läuft
        hold["on"] = False                                      # 1. Speichern kommt zurück, bevor er abläuft
        for r in held:
            r.continue_()
        _until(page, f"document.querySelector('.pe-areas [data-area=\"{oid}\"]').classList.contains('on')")
        page.wait_for_timeout(700)                              # ein verspäteter Zeitgeber hätte jetzt gespeichert
        t2 = _saved(c, "2")
        assert (t2["x"], t2["y"], t2["area_id"]) == (510, 610, aid)
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()


def test_editor_resize_rotated_table_keeps_opposite_corner(server, browser):  # noqa: F811
    """T75: Gedrehter Tisch – der Anfasser sitzt an der gedrehten Ecke, und beim Vergrössern bleibt die
    gegenüberliegende Ecke stehen (vorher sprang der Tisch, weil nur die Form gedreht war)."""
    import math
    base, c = server
    aid = _plan(c, {"1": (300, 300, 200, 100, "rect"), "2": (600, 600, 120, 80, "rect")})
    c.put(f"/api/admin/plan/areas/{aid}", auth=AUTH, json={"remove": [_saved(c, "3")["id"]]})

    def corner(t: dict, sx: int, sy: int) -> tuple[float, float]:        # Ecke (sx, sy = ±1) nach der Drehung
        a = math.radians(t["rot"] or 0)
        u, v = sx * t["w"] / 2, sy * t["h"] / 2
        return (t["x"] + t["w"] / 2 + u * math.cos(a) - v * math.sin(a),
                t["y"] + t["h"] / 2 + u * math.sin(a) + v * math.cos(a))

    ctx, page, errs = _admin(browser, base)
    try:
        page.wait_for_selector(".pe-t")
        page.click('.pe-areas [data-area]')
        page.wait_for_selector('.pe-t[data-k]')
        t1 = page.locator(f'.pe-t[data-k="t{_saved(c, "1")["id"]}"]')
        t1.click()
        page.click('#pe-side [data-rot="90"]')
        _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
        before = _saved(c, "1")
        assert before["rot"] == 90
        cv = page.locator("#pe-cv").bounding_box()
        unit = cv["width"] / 1000
        hd = t1.locator(".hd").bounding_box()
        se = corner(before, 1, 1)
        assert abs(hd["x"] + hd["width"] / 2 - (cv["x"] + se[0] * unit)) < 3
        assert abs(hd["y"] + hd["height"] / 2 - (cv["y"] + se[1] * unit)) < 3
        # Anfasser ziehen: 40 nach links, 60 nach unten = in Tischrichtung 60 länger, 40 breiter
        x0, y0 = hd["x"] + hd["width"] / 2, hd["y"] + hd["height"] / 2
        page.mouse.move(x0, y0)
        page.mouse.down()
        page.mouse.move(x0 - 40 * unit, y0 + 60 * unit, steps=8)
        page.mouse.up()
        _until(page, "document.getElementById('pe-state').textContent === 'gespeichert'")
        after = _saved(c, "1")
        assert (after["w"], after["h"], after["rot"]) == (260, 140, 90)
        nw0, nw1 = corner(before, -1, -1), corner(after, -1, -1)
        assert abs(nw0[0] - nw1[0]) <= 1 and abs(nw0[1] - nw1[1]) <= 1, (before, after)
        assert "rotate(90deg)" in t1.get_attribute("style")
        assert [e for e in errs if "Failed to load resource" not in e] == []
    finally:
        ctx.close()
