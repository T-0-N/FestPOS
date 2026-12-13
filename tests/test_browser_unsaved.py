"""T78 im Browser: Karten mit eigenem «Speichern» (Ticketing, Gültigkeit und MAC unter Geräte › Einstellungen, Zugang,
Gerät) zeigen bei einer Änderung denselben Balken «Geändert – Verwerfen · Speichern» wie die übrigen Einstellungen;
Rückfrage beim Verlassen (auch «Zurück» aus einem Gerät); Verwerfen stellt zurück; speichert eine andere Karte und
zeichnet die Seite neu, bleiben die Eingaben stehen – auch nach einem misslungenen Speichern; was während des Speicherns
geändert wird, bleibt geändert; Eingaben eines Geräts landen nie bei einem anderen. 412 und 360 px.
Wird übersprungen, wenn Playwright oder Chromium fehlt."""
from __future__ import annotations

import json

import pytest

pytest.importorskip("playwright.sync_api")

from tests.test_browser_p4 import AUTH, _confirm, _preconfirm, _start, _watch, browser  # noqa: E402,F401  (browser = Fixture)
from tests.test_browser_receipt import _until  # noqa: E402

BAR = "{sel} [data-savebar]:not([hidden]), {sel} + [data-savebar]:not([hidden])"


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("unsaved")
    proc, base, c = _start(tmp)
    yield base, c
    proc.terminate()
    proc.wait(10)


def _admin(browser, base, hash_, width, leave: list[bool] | None = None):  # noqa: F811
    ctx = browser.new_context(viewport={"width": width, "height": 892})
    page = ctx.new_page()
    errs = _watch(page)
    asked: list[str] = []

    def on_dialog(d):                     # Rückfrage beim Verlassen: merken und bleiben (leave=[True]: verlassen)
        asked.append(d.message)
        d.accept() if leave and leave[0] else d.dismiss()
    page.on("dialog", on_dialog)
    page.goto(f"{base}/admin.html#{hash_}")
    page.fill("#pw", "geheim")
    page.press("#pw", "Enter")
    return ctx, page, errs, asked


def _bar(page, sel: str) -> bool:
    return page.locator(BAR.format(sel=sel)).count() == 1


def _go(page, target: str) -> None:
    page.evaluate(f"document.querySelector('.side [data-page=\"{target}\"]').click()")


@pytest.mark.parametrize("width", [412, 360])
def test_tickets_settings_show_unsaved_bar(server, browser, width):  # noqa: F811
    base, c = server
    c.put("/api/admin/tickets/settings", auth=AUTH, json={"enabled": True, "scope": "all", "devices": {}, "release_min": 15,
                                                         "qr": True, "vat_code": "", "printer_id": 0, "lock": "free"})
    ctx, page, errs, asked = _admin(browser, base, "tickets/settings", width)
    try:
        page.wait_for_selector("#tk-rel")
        assert not _bar(page, "#tk-set") and page.locator("#tk-save").is_visible()
        page.fill("#tk-rel", "40")
        _until(page, "!document.querySelector('#tk-set [data-savebar]').hidden")
        assert not page.locator("#tk-save").is_visible()                       # ein Speichern: im Balken
        assert page.inner_text("#tk-set [data-savebar-what]").strip()             # welche Einstellung
        assert page.locator("#tk-set .k-changed").count() == 1
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
        # Verlassen: Rückfrage, abgelehnt → bleibt auf der Seite
        _go(page, "overview")
        assert asked and page.locator("#tk-rel").count() == 1
        # Verwerfen: alter Wert, Balken weg
        page.click("#tk-set [data-savebar-discard]")
        assert page.input_value("#tk-rel") == "15" and not _bar(page, "#tk-set")
        assert page.locator("#tk-save").is_visible()
        # T87: Sperre «Mit Ticketing-PIN» samt PIN über den Balken speichern
        assert page.locator(".tk-lock-pin").is_hidden()
        page.check('[name="tk-lock"][value="pin"]', force=True)
        assert page.locator(".tk-lock-pin").is_visible()
        page.fill("#tk-pin", "4321")
        page.click("#tk-set [data-savebar-go]")
        _until(page, "!!document.querySelector('.toast:not(.bad)') && document.querySelector('#tk-set [data-savebar]').hidden")
        st = c.get("/api/admin/tickets", auth=AUTH).json()
        assert st["lock"] == "pin" and st["pin_set"] is True
        asked.clear()
        _go(page, "overview")
        page.wait_for_selector("#tk-rel", state="detached")
        assert not asked
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()


def test_other_card_save_keeps_edits(server, browser):  # noqa: F811
    """Geräte › Einstellungen: Gültigkeit geändert, dann MAC-Karte gespeichert (Seite neu) – die Gültigkeit bleibt
    geändert und meldet sich weiter; Verwerfen stellt sie zurück."""
    base, c = server
    ctx, page, errs, asked = _admin(browser, base, "devices/setup", 412)
    try:
        page.wait_for_selector("#certcfg", state="attached")
        page.evaluate("document.querySelectorAll('details.set-card').forEach(d => d.open = true)")
        before = page.input_value("#certcfg [name=days]")
        page.select_option("#certcfg [name=days]", "1825")
        assert _bar(page, "#certcfg")
        page.select_option("#maccfg [name=minutes]", "30")
        page.click("#maccfg [data-savebar-go]")
        _until(page, "!document.querySelector('#maccfg [data-savebar]') || document.querySelector('#maccfg [data-savebar]').hidden")
        _until(page, "document.querySelector('#maccfg [name=minutes]').value === '30' && "
                     "document.querySelector('#maccfg [data-savebar]').hidden")
        assert c.get("/api/admin/settings", auth=AUTH).json()["mac_change_minutes"] in ("30", 30)
        assert page.input_value("#certcfg [name=days]") == "1825"                  # Eingabe der anderen Karte steht noch
        assert _bar(page, "#certcfg")
        _go(page, "overview")
        assert len(asked) == 1
        page.click("#certcfg [data-savebar-discard]")
        assert page.input_value("#certcfg [name=days]") == before and not _bar(page, "#certcfg")
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()


def test_card_without_redraw_resets_after_save(server, browser):  # noqa: F811
    """Benutzer › Zugang: «Abmelden nach» speichert ohne neu zu zeichnen – danach gilt nichts mehr als geändert."""
    base, c = server
    ctx, page, errs, asked = _admin(browser, base, "users", 360)
    try:
        page.wait_for_selector("#idle-min")
        page.fill("#idle-min", "45")
        assert _bar(page, "#idle-form") and not page.locator("#idle-form [type=submit]").is_visible()
        page.click("#idle-form + [data-savebar] [data-savebar-go]")
        _confirm(page)                                                            # kritisch: «Bitte bestätigen»
        _until(page, "document.querySelector('#idle-form + [data-savebar]').hidden")
        assert c.get("/api/admin/settings", auth=AUTH).json()["admin_idle_minutes"] in ("45", 45)
        assert page.locator("#idle-form [type=submit]").is_visible()
        _go(page, "overview")
        page.wait_for_selector("#idle-min", state="detached")
        assert not asked
        assert not [e for e in errs if "Failed to load resource" not in e and "428" not in e], errs
    finally:
        ctx.close()


def test_failed_save_keeps_edits_when_other_card_saves(server, browser):  # noqa: F811
    """Gültigkeit: Speichern scheitert (Warnung länger als Gültigkeit) – speichert danach die MAC-Karte und zeichnet die
    Seite neu, steht die Eingabe noch da und meldet sich weiter."""
    base, c = server
    ctx, page, errs, asked = _admin(browser, base, "devices/setup", 412)
    try:
        page.wait_for_selector("#certcfg", state="attached")
        page.evaluate("document.querySelectorAll('details.set-card').forEach(d => d.open = true)")
        page.select_option("#certcfg [name=days]", "365")
        page.select_option("#certcfg [name=warn]", "730")
        page.click("#certcfg [data-savebar-go]")
        page.wait_for_selector(".toast.bad")                                     # abgelehnt, nichts gespeichert
        page.select_option("#maccfg [name=minutes]", "60")
        page.click("#maccfg [data-savebar-go]")
        _until(page, "document.querySelector('#maccfg [name=minutes]').value === '60' && "
                     "document.querySelector('#maccfg [data-savebar]').hidden")
        assert page.input_value("#certcfg [name=days]") == "365" and page.input_value("#certcfg [name=warn]") == "730"
        assert _bar(page, "#certcfg")
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()


def test_edit_during_save_stays_unsaved(server, browser):  # noqa: F811
    """Zugang: «Abmelden nach» 40 speichern, während die Anfrage läuft 50 eintippen – gespeichert ist 40, die 50 gilt
    weiter als geändert (Balken, Rückfrage)."""
    base, c = server
    ctx, page, errs, asked = _admin(browser, base, "users", 412)
    try:
        page.wait_for_selector(".side")
        _preconfirm(page)                                                        # ohne Fenster «Bitte bestätigen»
        page.wait_for_selector("#idle-min")
        held = []
        page.route("**/api/admin/settings", lambda r: held.append(r) if r.request.method == "PUT" else r.continue_())
        page.fill("#idle-min", "40")
        page.click("#idle-form + [data-savebar] [data-savebar-go]")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held, "keine Anfrage"
        page.fill("#idle-min", "50")
        held.pop().continue_()
        page.wait_for_selector(".toast:not(.bad)")
        page.unroute("**/api/admin/settings")
        assert c.get("/api/admin/settings", auth=AUTH).json()["admin_idle_minutes"] in ("40", 40)
        assert page.input_value("#idle-min") == "50" and _bar(page, "#idle-form")
        _go(page, "overview")
        assert len(asked) == 1
    finally:
        ctx.close()


def test_device_edits_stay_with_their_device(server, browser):  # noqa: F811
    """Gerät: Name geändert, «Zurück» fragt nach; verlassen und ein anderes Gerät öffnen – dort steht dessen Name."""
    base, c = server
    for name, ip in (("Handy A", "192.168.55.111"), ("Handy B", "192.168.55.112")):
        assert c.put("/api/admin/devices/phone", auth=AUTH, json={"name": name, "ip": ip, "active": True}).status_code == 200
    leave = [False]
    ctx, page, errs, asked = _admin(browser, base, "devices/list", 412, leave)
    try:
        page.locator(".devtbl tr", has_text="Handy A").locator("[data-open]").first.click()
        page.wait_for_selector("#dev-data")
        page.fill('#dev-data input[name="name"]', "Handy Neu")
        assert _bar(page, "#dev-data")
        page.click("[data-close]")
        assert len(asked) == 1 and page.locator("#dev-data").count() == 1        # geblieben
        leave[0] = True
        page.click("[data-close]")
        page.wait_for_selector(".devtbl")
        page.locator(".devtbl tr", has_text="Handy B").locator("[data-open]").first.click()
        page.wait_for_selector("#dev-data")
        assert page.input_value('#dev-data input[name="name"]') == "Handy B" and not _bar(page, "#dev-data")
        assert not [e for e in errs if "Failed to load resource" not in e], errs
    finally:
        ctx.close()


def test_second_save_before_first_ends_stays_unsaved(server, browser):  # noqa: F811
    """Ticketing: 20 speichern, vor der Antwort 30 speichern. Die erste Antwort zeichnet die Karte neu – die 30 gilt
    weiter als geändert; misslingt das zweite Speichern, bleibt sie stehen (gespeichert ist nur die 20)."""
    base, c = server
    c.put("/api/admin/tickets/settings", auth=AUTH, json={"enabled": True, "scope": "all", "devices": {}, "release_min": 15,
                                                         "qr": True, "vat_code": "", "printer_id": 0})
    ctx, page, errs, asked = _admin(browser, base, "tickets/settings", 412)
    try:
        page.wait_for_selector("#tk-rel")
        held = []
        page.route("**/api/admin/tickets/settings", lambda r: held.append(r) if r.request.method == "PUT" else r.continue_())

        def wait_held(n):
            for _ in range(100):
                if len(held) >= n:
                    return
                page.wait_for_timeout(50)
            raise AssertionError("keine Anfrage")
        page.fill("#tk-rel", "20")
        page.click("#tk-set [data-savebar-go]")
        wait_held(1)
        page.fill("#tk-rel", "30")
        page.click("#tk-set [data-savebar-go]")
        wait_held(2)
        held[0].continue_()                                                     # erstes Speichern: 20
        _until(page, "document.querySelectorAll('.toast:not(.bad)').length > 0")
        page.wait_for_timeout(300)
        assert c.get("/api/admin/tickets", auth=AUTH).json()["release_min"] == 20
        assert page.input_value("#tk-rel") == "30" and _bar(page, "#tk-set")
        held[1].fulfill(status=500, body='{"detail": "Test"}', content_type="application/json")   # zweites misslingt
        _until(page, "!!document.querySelector('.toast.bad')")
        page.unroute("**/api/admin/tickets/settings")
        assert page.input_value("#tk-rel") == "30" and _bar(page, "#tk-set")
        assert c.get("/api/admin/tickets", auth=AUTH).json()["release_min"] == 20
    finally:
        ctx.close()



def test_save_lands_on_redrawn_card(server, browser):  # noqa: F811
    """Zugang: «Abmelden nach» 45 speichern; während die Anfrage läuft, zeichnet «Aktiv» eines anderen Benutzers die Seite
    neu (die 45 wird übernommen). Ist sie gespeichert, gilt sie auch auf der neuen Karte als gespeichert (kein Balken)."""
    base, c = server
    assert c.post("/api/admin/users", auth=AUTH, json={"name": "Ruth", "role": "view", "password": "Ruth-passwort"}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "users", 412)
    try:
        page.wait_for_selector(".side")
        _preconfirm(page)
        page.wait_for_selector("#idle-min")
        held = []
        page.route("**/api/admin/settings", lambda r: held.append(r)
                   if r.request.method == "PUT" and "admin_idle_minutes" in (r.request.post_data or "") else r.continue_())
        page.fill("#idle-min", "45")
        page.click("#idle-form + [data-savebar] [data-savebar-go]")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held, "keine Anfrage"
        page.evaluate("window.__old = document.getElementById('idle-form')")
        page.locator("tr[data-uid]", has_text="Ruth").locator(".sw").click()          # zeichnet die Seite neu
        _until(page, "document.getElementById('idle-form') && document.getElementById('idle-form') !== window.__old")
        assert page.input_value("#idle-min") == "45" and _bar(page, "#idle-form")      # übernommen, noch offen
        held.pop().continue_()
        _until(page, "document.querySelector('#idle-form + [data-savebar]').hidden")
        page.unroute("**/api/admin/settings")
        assert str(c.get("/api/admin/settings", auth=AUTH).json()["admin_idle_minutes"]) == "45"
        assert page.input_value("#idle-min") == "45"
    finally:
        ctx.close()


def test_removed_row_survives_redraw(server, browser):  # noqa: F811
    """Netzwerk-Geräte: eine gespeicherte Zeile entfernen und eine andere ändern, dann zeichnet eine andere Karte die Seite
    neu. Beides bleibt: die Zeile bleibt weg, die Änderung steht, der Balken zeigt «geändert»; Speichern übernimmt beides."""
    base, c = server
    devs = [{"name": n, "kind": "net", "ip": ip, "port": None, "active": True}
            for n, ip in [("Switch A", "10.0.0.11"), ("Switch B", "10.0.0.12")]]
    assert c.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": devs}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "devices/net", 1300)
    try:
        page.wait_for_selector("#net-rows tr")
        assert page.locator("#net-rows tr").count() == 2 and not _bar(page, "#netform")
        page.locator("#net-rows tr").first.locator(".m-del").click()
        assert _bar(page, "#netform")                                      # Entfernen allein ist schon eine Änderung
        page.locator("#net-rows tr .m-name").first.fill("Switch B2")
        page.route("**/api/admin/firewall", lambda r: r.fulfill(status=200, json={})
                   if r.request.method == "PUT" else r.continue_())   # nur das Neuzeichnen, ohne Firewall
        page.evaluate("window.__old = document.getElementById('netform')")
        page.locator('#fw-modes input:not(:checked)').first.check()        # zeichnet die Seite neu
        _until(page, "document.getElementById('netform') && document.getElementById('netform') !== window.__old")
        assert page.locator("#net-rows tr").count() == 1
        assert page.input_value("#net-rows tr .m-name") == "Switch B2" and _bar(page, "#netform")
        page.click("#netform + [data-savebar] [data-savebar-go], #netform [data-savebar] [data-savebar-go]")
        _until(page, "!document.querySelector('#netform [data-savebar]:not([hidden]), #netform + [data-savebar]:not([hidden])')")
        mon = c.get("/api/admin/settings", auth=AUTH).json()["monitor_devices"]
        got = [d["name"] for d in (json.loads(mon) if isinstance(mon, str) else mon) if d["kind"] == "net"]
        assert got == ["Switch B2"]
        assert not errs, errs
    finally:
        ctx.close()


@pytest.mark.parametrize("twice", [False, True])
def test_save_lands_on_redrawn_card_after_revert(server, browser, twice):  # noqa: F811
    """Wie oben, aber auf der neu gezeichneten Karte wird vor der Antwort wieder der alte Wert eingetippt (twice: danach
    zeichnet «Aktiv» die Seite nochmals neu): der Server hat den gesendeten Wert, die Karte zeigt den alten – sie muss als
    geändert gelten (Balken)."""
    base, c = server
    if not any(u["name"] == "Ruth" for u in c.get("/api/admin/users", auth=AUTH).json()["users"]):
        assert c.post("/api/admin/users", auth=AUTH, json={"name": "Ruth", "role": "view", "password": "Ruth-passwort"}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "users", 412)
    try:
        page.wait_for_selector(".side")
        _preconfirm(page)
        page.wait_for_selector("#idle-min")
        old = page.input_value("#idle-min")
        new = "55" if old != "55" else "50"
        held = []
        page.route("**/api/admin/settings", lambda r: held.append(r)
                   if r.request.method == "PUT" and "admin_idle_minutes" in (r.request.post_data or "") else r.continue_())
        page.fill("#idle-min", new)
        page.click("#idle-form + [data-savebar] [data-savebar-go]")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held, "keine Anfrage"
        page.evaluate("window.__old = document.getElementById('idle-form')")
        page.locator("tr[data-uid]", has_text="Ruth").locator(".sw").click()          # zeichnet die Seite neu
        _until(page, "document.getElementById('idle-form') && document.getElementById('idle-form') !== window.__old")
        assert page.input_value("#idle-min") == new
        page.fill("#idle-min", old)                                                   # zurück auf den alten Wert
        assert not _bar(page, "#idle-form")
        if twice:
            page.evaluate("window.__old = document.getElementById('idle-form')")
            page.locator("tr[data-uid]", has_text="Ruth").locator(".sw").click()      # nochmals neu zeichnen
            _until(page, "document.getElementById('idle-form') && document.getElementById('idle-form') !== window.__old")
            assert page.input_value("#idle-min") == old and not _bar(page, "#idle-form")
        with page.expect_response(lambda r: r.url.endswith("/api/admin/settings") and r.request.method == "PUT"):
            held.pop().continue_()
        page.unroute("**/api/admin/settings")
        assert str(c.get("/api/admin/settings", auth=AUTH).json()["admin_idle_minutes"]) == new
        _until(page, "!document.querySelector('#idle-form + [data-savebar]').hidden")   # Karte ≠ Server: geändert
        assert page.input_value("#idle-min") == old
    finally:
        ctx.close()


def _net_devices(c) -> list[str]:
    mon = c.get("/api/admin/settings", auth=AUTH).json()["monitor_devices"]
    return [d["name"] for d in (json.loads(mon) if isinstance(mon, str) else mon) if d["kind"] == "net"]


def _redraw_net(page) -> None:
    """Seite Netz neu zeichnen lassen (Firewall-Modus wechseln; die Anfrage selbst wird nur beantwortet)."""
    page.route("**/api/admin/firewall", lambda r: r.fulfill(status=200, json={})
               if r.request.method == "PUT" else r.continue_())
    page.evaluate("window.__old = document.getElementById('netform')")
    page.locator('#fw-modes input:not(:checked)').first.check()
    _until(page, "document.getElementById('netform') && document.getElementById('netform') !== window.__old")
    page.unroute("**/api/admin/firewall")


def test_new_row_survives_redraw(server, browser):  # noqa: F811
    """Netzwerk-Geräte: eine neue Zeile hinzufügen und ausfüllen, dann zeichnet eine andere Karte die Seite neu – die neue
    Zeile bleibt mit ihren Angaben stehen, die Karte gilt als geändert; Speichern übernimmt sie."""
    base, c = server
    dev = {"name": "Switch A", "kind": "net", "ip": "10.0.0.11", "port": None, "active": True}
    assert c.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": [dev]}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "devices/net", 1300)
    try:
        page.wait_for_selector("#net-rows tr")
        page.click("#net-add")
        page.locator("#net-rows tr .m-name").nth(1).fill("Neu C")
        page.locator("#net-rows tr .m-ip").nth(1).fill("10.0.0.13")
        assert _bar(page, "#netform")
        _redraw_net(page)
        assert page.locator("#net-rows tr").count() == 2
        assert page.input_value("#net-rows tr:nth-child(2) .m-name") == "Neu C" and _bar(page, "#netform")
        assert page.input_value("#net-rows tr:nth-child(2) .m-ip") == "10.0.0.13"
        page.click("#netform + [data-savebar] [data-savebar-go], #netform [data-savebar] [data-savebar-go]")
        _until(page, "!document.querySelector('#netform [data-savebar]:not([hidden]), #netform + [data-savebar]:not([hidden])')")
        assert _net_devices(c) == ["Switch A", "Neu C"]
        assert not errs, errs
    finally:
        ctx.close()


def test_rename_row_typed_on_during_save_stays_unsaved(server, browser):  # noqa: F811
    """Netzwerk-Gerät umbenennen und speichern; während die Anfrage läuft, weitertippen. Das Speichern zeichnet die Karte
    neu: der zuletzt getippte Name bleibt stehen und gilt als geändert, gespeichert ist der gesendete. «Im Einsatz» findet
    das Gerät danach unter dem gespeicherten Namen."""
    base, c = server
    dev = {"name": "Switch B", "kind": "net", "ip": "10.0.0.12", "port": None, "active": True}
    assert c.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": [dev]}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "devices/net", 1300)
    try:
        page.wait_for_selector("#net-rows tr")
        held = []
        page.route("**/api/admin/settings", lambda r: held.append(r)
                   if r.request.method == "PUT" and "monitor_devices" in (r.request.post_data or "") else r.continue_())
        page.fill("#net-rows tr .m-name", "Switch B2")
        page.click("#netform + [data-savebar] [data-savebar-go], #netform [data-savebar] [data-savebar-go]")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held, "keine Anfrage"
        page.fill("#net-rows tr .m-name", "Switch B3")
        page.evaluate("window.__old = document.getElementById('netform')")
        held.pop().continue_()
        _until(page, "document.getElementById('netform') && document.getElementById('netform') !== window.__old")
        page.unroute("**/api/admin/settings")
        assert _net_devices(c) == ["Switch B2"]
        assert page.input_value("#net-rows tr .m-name") == "Switch B3" and _bar(page, "#netform")
        with page.expect_response(lambda r: r.url.endswith("/api/admin/settings") and r.request.method == "PUT"):
            page.locator("#net-rows tr .sw").first.click()                           # «Im Einsatz» gilt sofort
        assert not page.locator(".toast.bad").count(), page.inner_text(".toast.bad")
        mon = c.get("/api/admin/settings", auth=AUTH).json()["monitor_devices"]
        hit = [d for d in (json.loads(mon) if isinstance(mon, str) else mon) if d["kind"] == "net"]
        assert [(d["name"], d["active"]) for d in hit] == [("Switch B2", False)]
        assert page.input_value("#net-rows tr .m-name") == "Switch B3" and _bar(page, "#netform")
        assert not errs, errs
    finally:
        ctx.close()


@pytest.mark.parametrize("again", [False, True])
def test_new_row_switch_toggled_during_save_is_applied(server, browser, again):  # noqa: F811
    """Neue Zeile mit «Im Einsatz» aus speichern; während die Anfrage läuft, den Schalter wieder einschalten. Nach dem
    Speichern ist die Zeile gespeichert und der Schalter gilt sofort – auf dem Server steht «ein». again: während dieser
    zweiten Anfrage nochmals ausschalten – am Schluss steht «aus» (Server und Karte)."""
    base, c = server
    assert c.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": []}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "devices/net", 1300)
    try:
        page.wait_for_selector("#net-add")
        page.click("#net-add")
        row = page.locator("#net-rows tr").first
        row.locator(".m-name").fill("Neu D")
        row.locator(".m-ip").fill("10.0.0.14")
        row.locator(".sw").click()                                                    # aus
        held, seen = [], []

        def hold_first(r):                                    # das erste Speichern anhalten (again: auch das zweite)
            if r.request.method == "PUT" and len(seen) < (2 if again else 1):
                seen.append(1)
                held.append(r)
            else:
                r.continue_()
        page.route("**/api/admin/settings", hold_first)
        page.evaluate("window.__first = document.getElementById('netform')")
        page.click("#netform + [data-savebar] [data-savebar-go], #netform [data-savebar] [data-savebar-go]")
        for _ in range(100):
            if held:
                break
            page.wait_for_timeout(50)
        assert held, "keine Anfrage"
        page.locator("#net-rows tr .sw").first.click()                               # wieder ein, Anfrage läuft
        if again:
            held.pop().continue_()
            for _ in range(100):                                                      # die zweite Anfrage (ein)
                if held:
                    break
                page.wait_for_timeout(50)
            assert held, "keine zweite Anfrage"
            page.locator("#net-rows tr .sw").first.click()                           # und wieder aus
        want = not again
        with page.expect_response(lambda r: r.url.endswith("/api/admin/settings") and r.request.method == "PUT"
                                  and f'"active":{str(want).lower()}' in (r.request.post_data or "").replace(" ", "")):
            held.pop().continue_()
        _until(page, "!!document.getElementById('netform') && document.getElementById('netform') !== window.__first")
        page.unroute("**/api/admin/settings")
        mon = c.get("/api/admin/settings", auth=AUTH).json()["monitor_devices"]
        hit = [d for d in (json.loads(mon) if isinstance(mon, str) else mon) if d["kind"] == "net"]
        assert [(d["name"], d["active"]) for d in hit] == [("Neu D", want)]
        assert page.is_checked("#net-rows tr .m-active") == want
        assert not errs, errs
    finally:
        ctx.close()


@pytest.mark.parametrize("fail", ["put", "get", "gone"])
def test_switch_failed_restores_row_style(server, browser, fail):  # noqa: F811
    """Gespeichertes Gerät «Im Einsatz» aus; einschalten scheitert – Schalter und Zeile zeigen wieder «aus». fail: das
    Schreiben scheitert, das Lesen scheitert, oder das Gerät steht nicht mehr auf dem Server."""
    base, c = server
    dev = {"name": "Switch F", "kind": "net", "ip": "10.0.0.21", "port": None, "active": False}
    assert c.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": [dev]}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "devices/net", 1300)
    try:
        page.wait_for_selector("#net-rows tr.off")
        meth = "GET" if fail == "get" else "PUT"
        if fail == "gone":
            page.route("**/api/admin/settings", lambda r: r.fulfill(status=200, json={"monitor_devices": "[]"})
                       if r.request.method == "GET" else r.continue_())
        else:
            page.route("**/api/admin/settings", lambda r: r.fulfill(status=500, json={"detail": "x"})
                       if r.request.method == meth else r.continue_())
        with page.expect_response(lambda r: r.url.endswith("/api/admin/settings") and r.request.method == "GET"):
            page.locator("#net-rows tr .sw").first.click()
        _until(page, "!document.querySelector('#net-rows tr .m-active').checked")
        assert page.evaluate("document.querySelector('#net-rows tr').classList.contains('off')")
        page.unroute("**/api/admin/settings")
        mon = c.get("/api/admin/settings", auth=AUTH).json()["monitor_devices"]
        assert [d["active"] for d in (json.loads(mon) if isinstance(mon, str) else mon)] == [False]
    finally:
        ctx.close()


def test_two_new_row_switches_during_save_both_stay(server, browser):  # noqa: F811
    """Zwei neue Zeilen mit «Im Einsatz» aus speichern; während die Anfrage läuft, beide einschalten. Die beiden
    Umstellungen schreiben die Liste nacheinander: die zweite liest erst, wenn die erste geschrieben hat – auf dem Server
    stehen am Schluss beide auf «ein»."""
    base, c = server
    assert c.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": []}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "devices/net", 1300)
    try:
        page.wait_for_selector("#net-add")
        for i, ip in enumerate(("10.0.0.31", "10.0.0.32")):
            page.click("#net-add")
            row = page.locator("#net-rows tr").nth(i)
            row.locator(".m-name").fill(f"Neu {i}")
            row.locator(".m-ip").fill(ip)
            row.locator(".sw").click()                                                # aus
        held, seen, log = [], [], []

        def hold(r):                         # das Speichern und die erste Umstellung anhalten; jedes Lesen festhalten
            if r.request.method == "GET":
                log.append("lesen")
                r.continue_()
            elif len(seen) < 2:
                seen.append(1)
                held.append(r)
            else:
                r.continue_()
        page.route("**/api/admin/settings", hold)
        page.on("requestfinished", lambda r: log.append("geschrieben")
                if r.method == "PUT" and r.url.endswith("/api/admin/settings") else None)

        def wait(cond, ms=5000):
            for _ in range(ms // 50):
                if cond():
                    return True
                page.wait_for_timeout(50)
            return False
        page.evaluate("window.__first = document.getElementById('netform')")
        page.click("#netform + [data-savebar] [data-savebar-go], #netform [data-savebar] [data-savebar-go]")
        assert wait(lambda: held), "keine Anfrage"
        page.locator("#net-rows tr .sw").nth(0).click()                               # beide wieder ein
        page.locator("#net-rows tr .sw").nth(1).click()
        held.pop().continue_()
        assert wait(lambda: held), "keine Umstellung"                                 # die erste Umstellung schreibt
        # liefe die zweite Umstellung daneben, läse sie jetzt den alten Stand (nacheinander: sie wartet aufs Schreiben)
        assert not wait(lambda: log.count("lesen") > 2, 1000), log
        held.pop().continue_()
        _until(page, "!!document.getElementById('netform') && document.getElementById('netform') !== window.__first")
        page.unroute("**/api/admin/settings")
        first = log.index("lesen", log.index("lesen") + 1)                            # Lesen der ersten Umstellung
        assert log[first:first + 4] == ["lesen", "geschrieben", "lesen", "geschrieben"], log
        mon = c.get("/api/admin/settings", auth=AUTH).json()["monitor_devices"]
        hit = [d for d in (json.loads(mon) if isinstance(mon, str) else mon) if d["kind"] == "net"]
        assert sorted((d["name"], d["active"]) for d in hit) == [("Neu 0", True), ("Neu 1", True)]
        assert page.evaluate("[...document.querySelectorAll('#net-rows .m-active')].every((x) => x.checked)")
        assert not errs, errs
    finally:
        ctx.close()


def _bar_shown(page) -> bool:
    return page.evaluate("!![...document.querySelectorAll('#netform [data-savebar], #netform + [data-savebar]')]"
                         ".find((b) => !b.hidden)")


@pytest.mark.parametrize("busy", [False, True])
def test_row_saved_with_ip_only_is_clean(server, browser, busy):  # noqa: F811
    """Neue Zeile nur mit IP speichern: das Gerät heisst wie seine IP, die Karte gilt danach als gespeichert (keine
    Speicherleiste). busy: während des Speicherns wird in einer anderen Zeile weitergetippt – die Karte bleibt deswegen
    geändert, und stellt man das zurück, ist sie wieder gespeichert (der leere Name zählt nicht als Änderung)."""
    base, c = server
    dev = {"name": "Switch A", "kind": "net", "ip": "10.0.0.11", "port": None, "active": True}
    assert c.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": [dev]}).status_code == 200
    ctx, page, errs, asked = _admin(browser, base, "devices/net", 1300)
    try:
        page.wait_for_selector("#net-rows tr")
        page.click("#net-add")
        page.locator("#net-rows tr .m-ip").nth(1).fill("10.0.0.41")
        held = []
        if busy:
            page.route("**/api/admin/settings", lambda r: held.append(r) if r.request.method == "PUT" and not held
                       else r.continue_())
        page.evaluate("window.__first = document.getElementById('netform')")
        page.click("#netform + [data-savebar] [data-savebar-go], #netform [data-savebar] [data-savebar-go]")
        if busy:
            for _ in range(100):
                if held:
                    break
                page.wait_for_timeout(50)
            assert held, "keine Anfrage"
            page.locator("#net-rows tr .m-port").first.fill("80")                     # weitertippen
            held.pop().continue_()
        _until(page, "!!document.getElementById('netform') && document.getElementById('netform') !== window.__first")
        if busy:
            page.unroute("**/api/admin/settings")
            assert _bar_shown(page)
            page.locator("#net-rows tr .m-port").first.fill("")                       # zurück
            page.wait_for_timeout(100)
        assert page.input_value("#net-rows tr:nth-child(2) .m-name") == "10.0.0.41"
        assert not _bar_shown(page)
        assert _net_devices(c) == ["Switch A", "10.0.0.41"]
        assert not errs, errs
    finally:
        ctx.close()
