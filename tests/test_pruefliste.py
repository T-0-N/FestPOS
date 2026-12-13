"""T55: Prüfliste für den Betreiber – Punkte mit dem Stand der Anlage, als PDF, nur Admin, keine Bestätigung."""
from __future__ import annotations

from tests.test_api import AUTH
from tests.test_verfahren import _text


def test_items_follow_state(client):
    from app import pruefliste
    from app.core import rt
    rows = {r["title"]: r for r in pruefliste.items(rt.store)}
    assert rows["Verantwortung geklärt"]["warn"] is True                    # Hinweis noch offen
    assert rows["MWST-Nummer und Sätze"]["state"] == "" and rows["MWST-Nummer und Sätze"]["warn"] is False
    client.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": "CHE-116.281.711 MWST"})
    client.post("/api/admin/notice/ack", auth=AUTH)
    rows = {r["title"]: r for r in pruefliste.items(rt.store)}
    assert rows["Verantwortung geklärt"]["warn"] is False
    assert rows["MWST-Nummer und Sätze"]["warn"] is True and "Prüfziffer" in rows["MWST-Nummer und Sätze"]["state"]
    assert len(rows) == 14


def test_pdf_admin_only(client):
    r = client.get("/api/admin/export/pruefliste.pdf", auth=AUTH)
    assert r.status_code == 200 and r.content.startswith(b"%PDF") and "festpos-pruefliste-" in r.headers["content-disposition"]
    assert any(e["action"] == "pruefliste_pdf" for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"])
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    assert client.get("/api/admin/export/pruefliste.pdf", headers=_hdr(client, "Lea")).status_code == 403
    text = _text(r.content)
    assert "Prüfliste für den Betreiber" in text and "FestPOS bestätigt nichts" in text and "Unterschrift" in text
