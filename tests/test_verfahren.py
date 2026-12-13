"""T49: Verfahrensdokumentation als PDF-Vorlage – Stand der Anlage, ohne Geheimnisse, Unterschriftsseite, nur Admin."""
from __future__ import annotations

import io

import pytest

from tests.test_api import AUTH


def _text(pdf: bytes) -> str:
    """Text des PDFs. Ohne pypdf wird der Test sichtbar übersprungen (am Ende aufrufen, nach den übrigen Prüfungen);
    leerer Text ist ein Fehler, nicht ein Bestehen."""
    pypdf = pytest.importorskip("pypdf")
    text = " ".join(p.extract_text() for p in pypdf.PdfReader(io.BytesIO(pdf)).pages)
    assert text.strip(), "PDF ohne lesbaren Text"
    return text


def test_pdf_from_current_state(client):
    r = client.put("/api/admin/settings", auth=AUTH, json={"event_name": "Sommerfest", "payment_mode": "required",
                                                          "pin_enabled": True, "pin": "4711"})
    assert r.status_code == 200, r.text
    from tests.test_users import PW as UPW
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    r = client.get("/api/admin/export/verfahren.pdf", auth=AUTH)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert "festpos-verfahren-" in r.headers["content-disposition"]
    entries = client.get("/api/admin/audit", auth=AUTH).json()["entries"]
    assert any(e["action"] == "verfahren_pdf" for e in entries)
    text = _text(r.content)
    for want in ("Vorlage ohne Gewähr", "Sommerfest", "Pflicht vor der nächsten Bestellung", "Lea", "Festleitung",
                 "Unterschrift", "FestPOS bestätigt damit nichts"):
        assert want in text, want
    assert "4711" not in text and UPW not in text


def test_facts_have_no_secrets(client):
    from app import verfahren
    from app.core import rt
    f = verfahren.facts(rt.store)
    flat = repr(f)
    for secret in ("pw_hash", "pin_hash", "totp\":", "password"):
        assert secret not in flat
    assert f["closings"]["count"] == 0 and f["receipts"]["count"] == 0


def test_admin_only(client):
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    assert client.get("/api/admin/export/verfahren.pdf", headers=_hdr(client, "Lea")).status_code == 403


def test_devices_with_names(client):
    """T49: Geräte mit Namen pro Rolle; erneuert = ein Gerät, gesperrt fehlt."""
    from app import verfahren
    from app.core import rt
    st = rt.store
    for i, (name, serial, dev, revoked) in enumerate((("XCover 1", "a1", "a1", None), ("XCover 1", "a2", "a1", None),
                                                      ("Bar-Tablet", "b1", "b1", None), ("Qx-Alt", "c1", "c1", "2026-01-01"))):
        st.execute("INSERT INTO device_certs(name, serial, created_at, expires_at, revoked_at, replaces, device_id) "
                   "VALUES (?,?,?,?,?,?,?)", (name, serial, f"2026-0{i + 1}-01", "2099-01-01", revoked,
                                              "a1" if serial == "a2" else None, dev))
    st.execute("INSERT INTO device_role_ids(device_id, role) VALUES ('b1', 'lead')")
    f = verfahren.facts(st)
    assert f["devices"] == {"lead": ["Bar-Tablet"], "service": ["XCover 1"]}
    text = _text(client.get("/api/admin/export/verfahren.pdf", auth=AUTH).content)
    if text:
        assert "Bar-Tablet" in text and "XCover 1" in text and "Qx-Alt" not in text
