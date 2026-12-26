"""T60: Übergabe an einen anderen Veranstalter – erst wenn alles abgeschlossen und archiviert ist; danach keine Daten
des bisherigen Betreibers mehr, Geräte und Preisliste bleiben, neue Kette ab Nummer 1."""
from __future__ import annotations

from datetime import date

from tests.test_api import AUTH
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture

PW = "Saison-Passwort-2026!"
TODAY = date.today().isoformat()


def _state(client):
    return {c["key"]: c["ok"] for c in client.get("/api/admin/handover", auth=AUTH).json()["checks"]}


def test_handover(client, shop, monkeypatch, tmp_path):  # noqa: F811
    from app.core import rt
    client.put("/api/admin/settings", auth=AUTH, json={"event_name": "Sommerfest Muster"})
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": "CHE-116.281.710 MWST"})
    from tests.test_users import PW as UPW
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}], payment="cash")
    st = _state(client)
    assert st["orders"] is False and st["season"] is True                        # noch offen
    r = client.post("/api/admin/handover", auth=AUTH, json={"confirm": "ÜBERGEBEN"})
    assert r.status_code == 409 and "Tagesabschluss" in r.json()["detail"]
    assert client.post("/api/admin/handover", auth=AUTH, json={"confirm": "ja"}).status_code == 400
    assert client.post("/api/admin/closings", auth=AUTH, json={}).status_code == 200
    st = _state(client)
    assert st["orders"] and not st["season"] and not st["export"]
    # Paket für die Steuerprüfung, Saison archivieren und Gastdaten löschen
    assert client.get("/api/admin/export/pruefung", auth=AUTH, params={"von": TODAY, "bis": TODAY}).status_code == 200
    p = client.post("/api/admin/season/archive", auth=AUTH, json={"password": PW}).json()
    data = client.get("/api/admin/season/archive", auth=AUTH).content
    client.post("/api/admin/season/verify", auth=AUTH, files={"file": ("x.festpos", data)}, data={"password": PW})
    assert client.post("/api/admin/season/close", auth=AUTH, json={"sha": p["sha"]}).status_code == 200
    assert all(_state(client).values())
    fp = client.get("/api/admin/closings/signing-key", auth=AUTH).json()["fingerprint"]
    # R65: Reste des bisherigen Betreibers (Kundenanzeige, Storno-Codes, Monitor) und das Sicherungs-Passwort
    from app import maintenance, saison
    s0 = rt.store
    s0.execute("INSERT INTO customer_display(device_id, data, at) VALUES ('x1', '{\"name\":\"Gast\"}', '2026-01-01T10:00:00')")
    s0.execute("INSERT INTO ticket_void_codes(code, show_id, seat, voided_at) VALUES ('C1', 's1', 'A1', '2026-01-01T10:00:00')")
    s0.execute("INSERT INTO kds_seen(station_id, seen_at) VALUES (1, '2026-01-01T10:00:00')")
    maintenance.ensure_password()
    pw_before = s0.setting(maintenance.PASSWORD)
    s0.execute("INSERT INTO settings(key, value) VALUES ('backup_password_old', 'alt')")
    monkeypatch.setattr(saison, "ARCHIV_DIR", tmp_path / "archiv")
    archive = "festpos-saison-2026-01-01_2026-01-31.festpos"                 # noch nicht bestätigt, auf diesem Pi
    saison._save_pending({"name": archive, "sha": "x"})
    (saison.ARCHIV_DIR / archive).write_bytes(b"FESTPOS")
    assert saison._pending()

    r = client.post("/api/admin/handover", auth=AUTH, json={"confirm": "übergeben", "new_event": "Herbstmarkt"})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    assert "festpos-uebergabe-" in r.headers["content-disposition"]
    s = rt.store
    for tb in ("orders", "order_items", "closings", "users", "staff", "receipts", "invoices", "customer_display",
               "ticket_void_codes", "kds_seen"):
        assert s.scalar(f"SELECT COUNT(*) FROM {tb}") == 0, tb
    pw_after = s.setting(maintenance.PASSWORD)
    assert pw_after and pw_after != pw_before and not s.setting("backup_password_old")
    assert saison._pending() is None and not (saison.ARCHIV_DIR / archive).exists()
    log = s.query("SELECT action, details FROM audit_log")
    assert [x["action"] for x in log] == ["handover"] and "Sommerfest Muster" in log[0]["details"]
    assert fp in log[0]["details"]
    assert s.setting("event_name") == "Herbstmarkt" and not s.setting("vat_number") and not s.setting("season_last")
    assert s.scalar("SELECT COUNT(*) FROM products") == 3                        # Preisliste bleibt
    assert int(s.setting("staff_epoch", "0")) >= 1
    # T60: eigener Prüfschlüssel für den neuen Betreiber, die Prüfsummen (Kette) bleiben gleich
    assert s.setting("sign_epoch") == "1"
    fp2 = client.get("/api/admin/closings/signing-key", auth=AUTH).json()["fingerprint"]
    assert fp2 != fp
    try:
        import io

        from pypdf import PdfReader
        text = " ".join(x.extract_text() for x in PdfReader(io.BytesIO(r.content)).pages)
        assert fp in text and fp2 in text
    except ImportError:
        pass
    # neuer Betreiber: neue Kette ab Nummer 1, prüfbar
    oid, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    assert oid == 1
    cid = client.post("/api/admin/closings", auth=AUTH, json={}).json()["id"]
    assert cid == 1 and client.get(f"/api/admin/closings/{cid}/verify", auth=AUTH).json()["ok"]
    from app import ledger_base as lb
    s.execute("UPDATE settings SET value='0' WHERE key='sign_epoch'")             # mit dem alten Schlüssel: falsch
    assert lb.fingerprint() == fp
    assert not client.get(f"/api/admin/closings/{cid}/verify", auth=AUTH).json()["ok"]
    s.execute("UPDATE settings SET value='1' WHERE key='sign_epoch'")


def test_only_admin(client):
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    lead = _hdr(client, "Lea")
    assert client.get("/api/admin/handover", headers=lead).status_code == 403
    assert client.post("/api/admin/handover", headers=lead, json={"confirm": "ÜBERGEBEN"}).status_code == 403


def test_handover_guard_against_changes(client, shop, monkeypatch):  # noqa: F811
    """Ändert sich zwischen Prüfung und Löschen etwas (hier: eine Bestellung verschwindet), wird nichts gelöscht."""
    from app import uebergabe
    from app.core import rt
    oid, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}], payment="cash")
    _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")
    monkeypatch.setattr(uebergabe, "checks", lambda store: [])

    def pdf(res):
        rt.store.execute("DELETE FROM orders WHERE id=?", (oid,))
        return b"%PDF-1.4"
    monkeypatch.setattr(uebergabe, "protocol_pdf", pdf)
    r = client.post("/api/admin/handover", auth=AUTH, json={"confirm": "übergeben"})
    assert r.status_code == 409, r.text
    assert rt.store.scalar("SELECT COUNT(*) FROM orders") == 1 and not rt.store.setting("handover_guard")


def test_handover_guard_sees_new_sign_key(client, shop, monkeypatch):  # noqa: F811
    """Zwei Übergaben gleichzeitig ohne neue Buchung: die zweite scheitert, weil der Prüfschlüssel inzwischen neu ist
    (sonst nennte ihr Protokoll einen Schlüssel, den die Abschlüsse nicht mehr verwenden)."""
    from app import uebergabe
    from app.core import rt
    monkeypatch.setattr(uebergabe, "checks", lambda store: [])
    before = rt.store.setting("sign_epoch")

    def pdf(res):                                        # die andere Übergabe ist inzwischen durch
        rt.store.execute("INSERT INTO settings(key, value) VALUES ('sign_epoch', '7') "
                         "ON CONFLICT(key) DO UPDATE SET value='7'")
        return b"%PDF-1.4"
    monkeypatch.setattr(uebergabe, "protocol_pdf", pdf)
    r = client.post("/api/admin/handover", auth=AUTH, json={"confirm": "übergeben"})
    assert r.status_code == 409, r.text
    assert rt.store.setting("sign_epoch") == "7" != before and not rt.store.setting("handover_guard")


def test_confirm_word_any_language():
    """R100: das Bestätigungswort kommt aus den Sprachdateien und gilt in jeder Sprache, Schreibweise egal."""
    from app import uebergabe
    assert uebergabe.confirm_ok("ÜBERGEBEN") and uebergabe.confirm_ok(" übergeben ")
    assert uebergabe.confirm_ok("handover") and uebergabe.confirm_ok("Transférer")
    assert not uebergabe.confirm_ok("ja") and not uebergabe.confirm_ok("")


def test_handover_returns_protocol_when_archive_cleanup_fails(client, monkeypatch):
    """Nachtrag R65: Lässt sich das offene Saison-Archiv nach der Übergabe nicht löschen, kommt das Protokoll trotzdem
    zurück – die Übergabe ist schon durch; das Archiv bleibt auf der Seite Saison sichtbar."""
    from app import saison, uebergabe

    def boom():
        raise OSError("nur lesbar")
    monkeypatch.setattr(uebergabe, "checks", lambda store: [])
    monkeypatch.setattr(saison, "_drop_archive", boom)
    r = client.post("/api/admin/handover", auth=AUTH, json={"confirm": "übergeben"})
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
