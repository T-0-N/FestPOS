"""T47: Hinweis zur Verantwortung des Betreibers – Übersicht bis zur Bestätigung durch einen Admin, Protokoll, PDF."""
from __future__ import annotations

from tests.test_api import AUTH
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture


def test_notice_until_admin_acknowledges(client):
    assert client.get("/api/admin/stats", auth=AUTH).json()["notice_open"] is True
    n = client.get("/api/admin/notice", auth=AUTH).json()
    assert n["open"] is True and n["ack"] is None and n["version"] >= 1
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    lead = _hdr(client, "Lea")
    assert client.get("/api/admin/notice", headers=lead).status_code == 200                 # lesen: alle
    assert client.post("/api/admin/notice/ack", headers=lead).status_code == 403            # bestätigen: nur Admin
    r = client.post("/api/admin/notice/ack", auth=AUTH)
    assert r.status_code == 200 and r.json()["open"] is False and r.json()["ack"]["by"] == "admin"
    assert client.get("/api/admin/stats", auth=AUTH).json()["notice_open"] is False
    assert any(a["action"] == "notice_ack" for a in client.get("/api/admin/audit", auth=AUTH).json()["entries"])
    # neue Fassung des Hinweises: erscheint wieder
    from app import betreiber
    old = betreiber.NOTICE_VERSION
    try:
        betreiber.NOTICE_VERSION = old + 1
        assert client.get("/api/admin/stats", auth=AUTH).json()["notice_open"] is True
    finally:
        betreiber.NOTICE_VERSION = old


def test_closing_pdf_says_without_warranty(client, shop):  # noqa: F811
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    cid = client.post("/api/admin/closings", auth=AUTH, json={}).json()["id"]
    pdf = client.get(f"/api/admin/closings/{cid}/pdf", auth=AUTH)
    assert pdf.status_code == 200
    import io
    try:
        from pypdf import PdfReader
    except ImportError:                                  # ohne pypdf: nur prüfen, dass es ein PDF ist
        assert pdf.content.startswith(b"%PDF")
        return
    text = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
    assert "ohne Gewähr" in text
