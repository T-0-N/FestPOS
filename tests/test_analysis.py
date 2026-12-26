"""F3: Saison-Auswertung aus den Tagesabschlüssen – Festtage, Stunden, Renner/Ladenhüter, Vorjahr, Einkaufsvorschlag."""
from __future__ import annotations

import json

from tests.test_api import AUTH
from tests.test_ledger import _order, _storno, shop  # noqa: F401 – Fixture


def _close_on(client, day: str):
    """Abschluss erstellen und auf einen Festtag datieren (Bestellungen 18–19 Uhr)."""
    from app import core
    st = core.rt.store
    r = client.post("/api/admin/closings", auth=AUTH, json={})
    assert r.status_code == 200, r.text
    cid = r.json()["id"]
    st.execute("UPDATE closings SET period_to=?, created_at=? WHERE id=?", (f"{day}T23:00:00", f"{day}T23:05:00", cid))
    return cid


def test_season_products_days_hours_and_suggestion(client, shop):  # noqa: F811
    from app import core
    bier, wurst = shop["Bier 5dl"], shop["Bratwurst"]
    _order(client, [{"product_id": bier, "qty": 10}])
    o, _ = _order(client, [{"product_id": wurst, "qty": 2}])
    _storno(client, o, {1: 1})                                          # eine Wurst storniert
    c1 = _close_on(client, "2026-06-12")
    _order(client, [{"product_id": bier, "qty": 6}])
    c2 = _close_on(client, "2026-06-13")
    _order(client, [{"product_id": bier, "qty": 4}])                    # Vorjahr
    c0 = _close_on(client, "2025-06-14")
    s = json.loads(core.rt.store.query_one("SELECT summary FROM closings WHERE id=?", (c1,))["summary"])
    assert sum(v["orders"] for v in s["by_hour"].values()) == 2        # neu im Abschluss: pro Stunde

    d = client.get("/api/admin/analysis?year=2026", auth=AUTH).json()
    assert d["years"] == [2026, 2025] and d["year"] == 2026 and d["prev_year"] == 2025
    assert d["totals"]["days"] == 2 and d["totals"]["orders"] == 3 and d["totals"]["prev_days"] == 1
    assert [x["day"] for x in d["days"]] == ["2026-06-12", "2026-06-13"] and d["days"][0]["closings"] == [c1]
    p = {x["name"]: x for x in d["products"]}
    assert p["Bier 5dl"]["qty"] == 16 and p["Bier 5dl"]["per_day"] == 8.0 and p["Bier 5dl"]["prev_qty"] == 4
    assert p["Bratwurst"]["qty"] == 1 and p["Bratwurst"]["days_sold"] == 1      # nach Storno
    assert p["Bier 5dl"]["suggest"] == 18                                       # 8 × 2 Tage × 1.10 = 17.6 -> 18
    assert d["top"][0]["name"] == "Bier 5dl" and d["flop"][0]["name"] == "Bratwurst"
    assert sum(v["orders"] for v in d["hours"].values()) == 3
    d3 = client.get("/api/admin/analysis?year=2026&days=3&reserve=0", auth=AUTH).json()
    assert {x["name"]: x for x in d3["products"]}["Bier 5dl"]["suggest"] == 24
    # Vorjahr allein, und älterer Abschluss ohne Stunden: aus den Bestellungen
    s0 = json.loads(core.rt.store.query_one("SELECT summary FROM closings WHERE id=?", (c0,))["summary"])
    s0.pop("by_hour")
    core.rt.store.execute("UPDATE closings SET summary=? WHERE id=?", (json.dumps(s0), c0))
    d0 = client.get("/api/admin/analysis?year=2025", auth=AUTH).json()
    assert sum(v["orders"] for v in d0["hours"].values()) == 1 and d0["prev_year"] is None
    csv = client.get("/api/admin/analysis/suggest.csv?year=2026", auth=AUTH)
    assert csv.status_code == 200 and "festpos-einkauf-2027.csv" in csv.headers["content-disposition"]
    lines = csv.content.decode("utf-8-sig").splitlines()
    assert lines[0].startswith("Produkt;Menge 2026;") and lines[1].startswith("Bier 5dl;16;8.0;4;18")
    assert c2


def test_empty_season(client):
    d = client.get("/api/admin/analysis", auth=AUTH).json()
    assert d["years"] == [] and d["products"] == []
    assert client.get("/api/admin/analysis/suggest.csv", auth=AUTH).status_code == 404


def test_report_pdf_only_open_sections(client, shop):  # noqa: F811
    """T82: Auswertung als PDF – Kennzahlen immer, dazu nur die gewählten (aufgeklappten) Abschnitte."""
    _order(client, [{"product_id": shop["Bier 5dl"], "qty": 3}])
    _close_on(client, "2026-06-12")
    r = client.get("/api/admin/analysis/report.pdf?year=2026&sec=products,day,unbekannt", auth=AUTH)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    assert "festpos-auswertung-2026.pdf" in r.headers["content-disposition"]
    only = client.get("/api/admin/analysis/report.pdf?year=2026&sec=", auth=AUTH)
    assert only.status_code == 200 and only.content.startswith(b"%PDF")
    try:
        import io

        from pypdf import PdfReader
    except ImportError:
        return
    text = lambda pdf: " ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf)).pages)   # noqa: E731
    full, bare = text(r.content), text(only.content)
    assert "Auswertung 2026" in full and "Produkte und Einkaufsvorschlag" in full and "Pro Festtag" in full
    assert "12.06.2026" in full and "Bier 5dl" in full and "Renner" not in full
    assert "Festtage 2026" in bare and "Bier 5dl" not in bare and "Pro Festtag" not in bare


def test_report_pdf_without_closing(client):
    assert client.get("/api/admin/analysis/report.pdf", auth=AUTH).status_code == 404


def test_closing_after_midnight_counts_for_the_evening_and_csv_is_safe(client, shop):  # noqa: F811
    """R66: Festtag ab 06:00 – zwei Abschlüsse eines Abends (23:00 und 01:00) sind ein Festtag; Produktnamen im
    Einkaufs-CSV mit Formel-Schutz."""
    from app import core
    st = core.rt.store
    bier = shop["Bier 5dl"]
    _order(client, [{"product_id": bier, "qty": 2}])
    _close_on(client, "2026-06-12")
    _order(client, [{"product_id": bier, "qty": 2}])
    cid = client.post("/api/admin/closings", auth=AUTH, json={}).json()["id"]
    st.execute("UPDATE closings SET period_to=?, created_at=? WHERE id=?", ("2026-06-13T01:00:00", "2026-06-13T01:05:00", cid))
    d = client.get("/api/admin/analysis?year=2026", auth=AUTH).json()
    assert [x["day"] for x in d["days"]] == ["2026-06-12"] and d["totals"]["days"] == 1
    from app import analysis                                              # Namen kommen aus den Abschlüssen
    d["products"][0]["name"] = "=HYPERLINK(1)"
    lines = analysis.suggest_csv(d).decode("utf-8-sig").splitlines()
    assert lines[1].startswith("'=HYPERLINK(1);"), lines
