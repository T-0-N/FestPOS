"""Review 2026-12, übrige Befunde Teil 2 (R25, R30, R60, R67, R70, R75)."""
from __future__ import annotations

from pathlib import Path

from app import store as store_mod


def test_second_start_writes_no_schema(tmp_path):
    """R60: Steht der Stand dieser Version schon in der Datenbank, schreibt init_schema nichts mehr; eine ältere
    Datenbank (anderer Stand) bekommt wieder alle Schritte."""
    s = store_mod.SQLiteStore(str(tmp_path / "db.sqlite"))
    s.init_schema()
    assert s.setting("schema_version") == store_mod.schema_version()
    calls: list = []
    real = s.batch

    def counting(stmts, transaction=True):
        calls.extend(stmts)
        return real(stmts, transaction)
    s.batch = counting                                              # type: ignore[method-assign]
    s.init_schema()
    assert calls == []
    s.execute("UPDATE settings SET value='alt' WHERE key='schema_version'")
    s.init_schema()
    assert len(calls) > 100 and s.setting("schema_version") == store_mod.schema_version()
    calls.clear()                                                   # ein Pi meldet eine ältere Version: alles, jedes Mal
    s.init_schema(lambda: False)
    assert len(calls) > 100 and s.setting("schema_version") == store_mod.schema_version()


def test_schema_version_not_set_while_a_pi_is_old(tmp_path):
    """R60: Solange ein Pi die alte Version hat, setzt init_schema den Stand nicht – sonst übersprängen spätere Starts
    die wiederholbaren Migrationen (z.B. Rückerstattungen, die der alte Pi noch bucht)."""
    s = store_mod.SQLiteStore(str(tmp_path / "db.sqlite"))
    s.init_schema(lambda: False)
    assert s.setting("schema_version") == ""
    s.init_schema(lambda: 1 / 0)                                    # Fehler bei der Abfrage: im Zweifel alles
    assert s.setting("schema_version") == ""
    s.init_schema(lambda: True)
    assert s.setting("schema_version") == store_mod.schema_version()


def test_setting_cas_refuses_stale_write(tmp_path):
    """R75: eine gemeinsame Einstellung wird nur geschrieben, wenn sie noch so ist wie gelesen."""
    import pytest
    s = store_mod.SQLiteStore(str(tmp_path / "db.sqlite"))
    s.init_schema()
    s.execute(*store_mod.setting_cas("r75", "a", ""))                 # fehlt noch: Stand ""
    with pytest.raises(store_mod.StoreError) as e:
        s.execute(*store_mod.setting_cas("r75", "b", "x"))
    assert e.value.is_setting_changed and s.setting("r75") == "a"
    s.execute(*store_mod.setting_cas("r75", "b", "a"))
    s.execute(*store_mod.setting_cas("r75", "c", None))               # ohne Vergleich
    assert s.setting("r75") == "c"
    from app.main import store_error_text
    assert "neu laden" in store_error_text(e.value)


def test_phone_list_keeps_a_concurrent_change(tmp_path):
    """R75: Zwei Stellen ändern die Geräteliste gleichzeitig (z. B. MAC gelernt, Handy umbenannt) – keine Änderung geht
    verloren: der zweite Schreibversuch scheitert und update_phones liest neu."""
    import json

    import pytest

    from app import device_ids
    s = store_mod.SQLiteStore(str(tmp_path / "db.sqlite"))
    s.init_schema()
    s.execute(*device_ids.save_phones([{"id": "p000000000001", "kind": "phone", "name": "A", "ip": "10.0.0.5"}], None))
    mine = device_ids.phones_raw(s)
    other = device_ids.phones_raw(s)
    other[0]["mac"] = "aa:bb:cc:dd:ee:ff"
    s.execute(*device_ids.save_phones(other))
    mine[0]["name"] = "B"
    with pytest.raises(store_mod.StoreError) as e:
        s.execute(*device_ids.save_phones(mine))
    assert e.value.is_setting_changed

    calls = []

    def rename(items):
        calls.append(1)
        if len(calls) == 1:                                           # dazwischen: anderswo geändert
            x = device_ids.phones_raw(s)
            x[0]["fully_pin"] = "1234"
            s.execute(*device_ids.save_phones(x))
        items[0]["name"] = "C"
        return True
    assert device_ids.update_phones(s, rename) and len(calls) == 2
    d = json.loads(s.setting("monitor_devices"))[0]
    assert (d["name"], d["mac"], d["fully_pin"]) == ("C", "aa:bb:cc:dd:ee:ff", "1234")


def test_mac_state_and_apk_push_do_not_overwrite_each_other(tmp_path, monkeypatch):
    """R75: Zustand des MAC-Wechsels («Alte MAC behalten») und Stand der APK-Verteilung: ein veralteter Stand
    überschreibt keine neuere Entscheidung; die Verteilung liest bei einem Konflikt neu."""
    import json

    import pytest

    from app import core, fully_apk, mac_change
    s = store_mod.SQLiteStore(str(tmp_path / "db.sqlite"))
    s.init_schema()
    monkeypatch.setattr(core.rt, "store", s)
    stale = mac_change.load_state()
    fresh = mac_change.load_state()
    fresh["dev1"] = {"old": "a", "new": "b", "state": "ignore", "since": 1}
    s.execute(*mac_change._state_stmt(fresh))
    stale["dev2"] = {"old": "c", "new": "d", "state": "wait", "first": 1}
    with pytest.raises(store_mod.StoreError):
        s.execute(*mac_change._state_stmt(stale))
    assert set(mac_change.load_state()) == {"dev1"}

    s.execute(*store_mod.setting_cas("fully_apk_push", json.dumps({"checksum": "x", "phones": {}}), None))
    calls = []

    def mark(st):
        calls.append(1)
        if len(calls) == 1:
            s.execute(*store_mod.setting_cas("fully_apk_push", json.dumps(
                {"checksum": "x", "phones": {"p1": {"state": "ok"}}}), None))
        st["phones"]["p2"] = {"state": "sent"}
        return st
    fully_apk._update("fully_apk_push", mark)
    assert len(calls) == 2 and set(fully_apk.push_state()["phones"]) == {"p1", "p2"}


def test_paper_out_marks_the_bon_just_before_as_unclear(store):
    """R30: «Gedruckt» heisst nur «übergeben». Meldet der Drucker gleich danach «Papier leer», kann der letzte Bon
    halb gedruckt sein: er wird «unklar» (die Verwaltung entscheidet). Ältere Bons und Quittungen bleiben."""
    import asyncio
    from datetime import datetime, timedelta

    from app import print_service as ps
    from tests.fake_printer import FakePrinter
    from tests.test_printing import drain, order, run, seed, wait_leader

    async def t():
        bar, kitchen = await FakePrinter().start(), await FakePrinter().start()
        seed(store, bar.port, kitchen.port)
        sp = ps.PrintSpooler(store, backoff=(0.05, 0.1), leader_poll=0.05)
        await sp.start(); await wait_leader(sp)
        order(store, sp, "1", [(1, 1)])                    # Bier -> Getränkeausgabe: gedruckt
        await drain(store)
        bar.paper_out = True                               # Rolle leer
        order(store, sp, "2", [(2, 1)])                    # der nächste Bon merkt es
        for _ in range(100):
            if store.scalar("SELECT COUNT(*) FROM print_jobs WHERE status='uncertain'"):
                break
            await asyncio.sleep(0.05)
        await sp.stop(); await bar.stop(); await kitchen.stop()
    run(t())
    rows = store.query("SELECT status, last_error FROM print_jobs ORDER BY id")
    assert rows[0]["status"] == "uncertain" and "Papier leer" in rows[0]["last_error"]
    assert rows[1]["status"] == "pending"                  # wartet aufs Papier
    assert ps.paper_out_check(store, 1) == 0               # nur einmal
    store.execute("UPDATE print_jobs SET status='done', error_code=NULL, printed_at=? WHERE id=?",
                  ((datetime.now() - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%S"),
                   store.scalar("SELECT MIN(id) FROM print_jobs")))
    assert ps.paper_out_check(store, 1) == 0               # zu lange her: gilt als gedruckt
    # zweiter Versuch später: nur Bons bis zur Meldung, nicht die nach dem Papierwechsel
    at = datetime.now() - timedelta(minutes=2)
    store.execute("UPDATE print_jobs SET printed_at=? WHERE id=(SELECT MIN(id) FROM print_jobs)",
                  ((at + timedelta(seconds=60)).strftime("%Y-%m-%dT%H:%M:%S"),))
    assert ps.paper_out_check(store, 1, at) == 0
    store.execute("UPDATE print_jobs SET printed_at=? WHERE id=(SELECT MIN(id) FROM print_jobs)",
                  ((at - timedelta(seconds=5)).strftime("%Y-%m-%dT%H:%M:%S"),))
    assert ps.paper_out_check(store, 1, at) == 1


def test_paper_out_check_is_retried_without_a_new_error(store, monkeypatch):
    """R30: Scheitert die Prüfung (rqlite kurz weg) und ist das Papier vor dem nächsten Bon schon gewechselt, holt
    die nächste Runde sie trotzdem nach – mit der Zeit der Meldung."""
    import asyncio
    from datetime import datetime

    from app import print_service as ps
    from app.store import StoreError
    from tests.test_printing import run

    sp = ps.PrintSpooler(store)
    at = datetime(2026, 1, 1, 12, 0)
    sp._paper_todo[1] = [at]
    seen = []

    def check(_store, pid, when):
        seen.append((pid, when))
        if len(seen) == 1:
            raise StoreError("rqlite weg")
        return 0
    monkeypatch.setattr(ps, "paper_out_check", check)
    run(sp._paper_retry(1))
    assert sp._paper_todo == {1: [at]}                     # gescheitert: bleibt offen
    later = datetime(2026, 1, 1, 12, 1)
    sp._paper_todo[1].append(later)                        # zweite Meldung, bevor die erste geprüft ist
    seen_before = len(seen)

    async def idle_step():                                 # eine Runde ohne Bon und ohne Fehler
        sp._wait = lambda *_a: asyncio.sleep(0)            # type: ignore[method-assign]
        await sp._step(1, 0)
    run(idle_step())
    assert seen[seen_before:] == [(1, at), (1, later)] and not sp._paper_todo   # jede mit ihrem Fenster


def test_pdf_shows_names_outside_western_europe(tmp_path):
    """R67: «č», «ş», «ł», «ő» in einem Namen erscheinen im PDF als Zeichen, nicht als schwarzes Kästchen: die PDFs
    betten eine TrueType-Schrift mit breitem Zeichensatz ein (DejaVu Sans auf dem Pi, sonst Vera aus reportlab)."""
    import io

    from pypdf import PdfReader

    from app import pdf_font, qr
    assert pdf_font.setup() in ("DejaVuSans.ttf", "Vera.ttf")
    assert pdf_font._files(tmp_path)[0].name == "Vera.ttf"            # ohne DejaVu: Vera (immer vorhanden)
    pdf = qr.tables_pdf(["Čapek", "Łódź", "Şahin", "Erdős"], event_name="Fest", data={})
    r = PdfReader(io.BytesIO(pdf))
    text = "".join(p.extract_text() for p in r.pages)
    for name in ("Čapek", "Łódź", "Şahin", "Erdős"):
        assert name in text
    fonts = {str(f["/BaseFont"]) for p in r.pages for f in p["/Resources"]["/Font"].values()}
    assert fonts and all("Helvetica" not in f for f in fonts)          # eingebettet, nicht die eingebaute Helvetica
    # die Zeichen selbst, nicht nur der Text: hat die Schrift für jedes eine Glyphe? (Review: Vera kennt ő nicht)
    from reportlab.pdfbase.ttfonts import TTFont
    chars = set("ČapekŁódźŞahinErdős")
    vera = TTFont("x", str(pdf_font._files(tmp_path)[0])).face.charToGlyph
    assert {c for c in chars if ord(c) not in vera} == {"ź", "ő"}        # nur in der Entwicklung, siehe pdf_font
    regular = pdf_font._files()[0]
    if regular.name == "DejaVuSans.ttf":                                  # so auf dem Pi (os-pakete.txt)
        assert all(ord(c) in TTFont("y", str(regular)).face.charToGlyph for c in chars)
    assert "fonts-dejavu-core" in (Path(__file__).parents[1] / "deploy" / "os-pakete.txt").read_text()


def test_qr_bill_keeps_helvetica_and_spells_out_names():
    """R67: Die QR-Rechnung bleibt bei der eingebauten Helvetica (Style Guide: nur Arial, Frutiger, Helvetica,
    Liberation Sans); Zeichen ausserhalb davon werden umgeschrieben statt als Kästchen gezeichnet."""
    import io

    from pypdf import PdfReader

    from app import pdf_font
    assert pdf_font.latin("Čapek Łódź Erdős Müller €") == "Capek Lódz Erdos Müller €"
    buf = io.BytesIO()
    c = pdf_font.standard_canvas(buf)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, 700, "Zahlbar durch Čapek")
    c.save()
    r = PdfReader(io.BytesIO(buf.getvalue()))
    assert "Zahlbar durch Capek" in r.pages[0].extract_text()
    assert {str(f["/BaseFont"]) for f in r.pages[0]["/Resources"]["/Font"].values()} == {"/Helvetica-Bold"}


def test_phone_with_any_settings_name_can_be_removed(client):
    """R75 (Review): Einen Namen wie «Bar (1)» nehmen die Einstellungen an – entfernen (IP leer) muss dann auch gehen;
    eintragen mit diesem Namen weist «Handy» weiterhin ab."""
    import json

    from app import main
    from tests.test_api import AUTH
    devs = [{"name": "Bar (1)", "kind": "phone", "ip": "10.0.0.77", "active": True}]
    assert client.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": devs}).status_code == 200
    assert client.put("/api/admin/devices/phone", auth=AUTH, json={"name": "Bar (2)", "ip": "10.0.0.78"}).status_code == 422
    r = client.put("/api/admin/devices/phone", auth=AUTH, json={"old": "Bar (1)", "name": "Bar (1)", "ip": ""})
    assert r.status_code == 200, r.text
    assert "Bar (1)" not in [d["name"] for d in json.loads(main.store.setting("monitor_devices", "[]"))]
