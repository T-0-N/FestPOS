"""Tagesabschluss: Auffälligkeiten (S2) und Kontrollcode auf Papier (S3)."""
from __future__ import annotations

import json
import re

from tests.test_api import AUTH
from tests.test_ledger import _order, _storno, shop  # noqa: F401 – Fixture

CODE_RE = re.compile(r"^[A-Z2-7]{4}-[A-Z2-7]{4}-[A-Z2-7]{4}-[A-Z2-7]{4}$")


def _st():
    from app import core
    return core.rt.store


def _codes(summary: dict) -> dict:
    return {(a["code"], a["who"]): a for a in summary["anomalies"]}


def test_anomalies_in_preview_closing_and_pdf(client, shop):  # noqa: F811
    st = _st()
    beer = shop["Bier 5dl"]
    o1, _ = _order(client, [{"product_id": beer, "qty": 4}], device="XCover 1", payment="cash")     # 26.00
    o2, _ = _order(client, [{"product_id": beer, "qty": 1}], device="XCover 2", payment="cash")
    others = [_order(client, [{"product_id": beer, "qty": 1}], device="XCover 3", payment="cash")[0] for _ in range(3)]
    assert client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]["anomalies"] == []   # nichts Auffälliges
    # Storno in der Verwaltung, 30 Minuten nach der Bestellung
    assert _storno(client, o1, {1: 1}).status_code == 200
    st.execute("UPDATE orders SET created_at=datetime(created_at, '-30 minutes') WHERE id=?", (o1,))
    # drei Stornos am selben Gerät (alles storniert: 100 % des Umsatzes)
    for oid in others:
        assert _storno(client, oid).status_code == 200
    # Zahlart nachträglich bar -> Karte
    assert client.put(f"/api/admin/orders/{o2}/payment", auth=AUTH, json={"payment": "card"}).status_code == 200
    st.execute("UPDATE orders SET no_print=1 WHERE id=?", (o2,))
    client.put("/api/admin/settings", auth=AUTH, json={"test_enabled": True, "test_pin": "1357"})
    _order(client, [{"product_id": beer, "qty": 2}], device="XCover 2", test=True)
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    a = _codes(s)
    assert a[("late_storno", "")]["orders"] == [o1] and a[("late_storno", "")]["cents"] == 650
    assert a[("admin_storno", "admin")]["count"] == 4
    assert a[("storno_share", "XCover 3")]["count"] == 3 and a[("storno_share", "XCover 3")]["pct"] == 100
    assert ("storno_share", "XCover 1") not in a                                    # nur ein Storno
    assert a[("payment_changed", "admin")]["orders"] == [o2]
    assert a[("no_print", "XCover 2")]["orders"] == [o2]
    assert a[("test_orders", "XCover 2")]["count"] == 1 and a[("test_orders", "XCover 2")]["cents"] == 1300
    # bleibt mit dem Abschluss gespeichert (in der Prüfsumme) und steht im PDF
    c = client.post("/api/admin/closings", auth=AUTH, json={}).json()
    assert {x["code"] for x in c["summary"]["anomalies"]} == {"late_storno", "admin_storno", "storno_share",
                                                              "payment_changed", "no_print", "test_orders"}
    from app.ledger_pdf import anomaly_text
    assert anomaly_text(a[("storno_share", "XCover 3")]) == "Viele Stornos bei XCover 3: 3 (100 % des Umsatzes) (CHF 19.50) – " + \
        ", ".join(f"#{n}" for n in others)
    pdf = client.get(f"/api/admin/closings/{c['id']}/pdf", auth=AUTH)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert client.get(f"/api/admin/closings/{c['id']}/verify", auth=AUTH).json()["ok"] is True


def _close(client, shop, n=1):  # noqa: F811
    _order(client, [{"product_id": shop["Mineral"], "qty": n}], payment="cash")
    r = client.post("/api/admin/closings", auth=AUTH, json={"counted_cents": 400 * n})
    assert r.status_code == 200, r.text
    return r.json()


def test_paper_code_detects_rewritten_chain(client, shop):  # noqa: F811
    from app import ledger
    c1, c2 = _close(client, shop, 1), _close(client, shop, 2)
    assert CODE_RE.match(c1["paper_code"]) and c1["paper_code"] != c2["paper_code"]
    listed = {x["id"]: x["paper_code"] for x in client.get("/api/admin/closings", auth=AUTH).json()["closings"]}
    assert listed == {1: c1["paper_code"], 2: c2["paper_code"]}
    # vom Papier abgetippt: klein, mit Leerzeichen, 0 statt O – gilt trotzdem
    typed = c2["paper_code"].lower().replace("-", " ").replace("o", "0")
    r = client.post("/api/admin/closings/2/paper", auth=AUTH, json={"code": typed}).json()
    assert r == {"match": True, "chain_ok": True, "closings": 2, "bad": []}
    assert client.post("/api/admin/closings/1/paper", auth=AUTH, json={"code": "AAAA-BBBB-CCCC-DDDD"}).json()["match"] is False
    assert client.post("/api/admin/closings/9/paper", auth=AUTH, json={"code": "AAAA-BBBB"}).status_code == 404
    # Wer den Schlüssel hat (Admin, Sicherung), rechnet Abschluss 1 und die Kette neu – die Prüfung in der Datenbank
    # stimmt dann wieder, der Code auf dem Papier nicht mehr
    st = _st()
    rows = {r["id"]: r for r in st.query("SELECT * FROM closings ORDER BY id")}
    r1 = {**rows[1], "net_cents": rows[1]["net_cents"] + 5000}
    csv1 = ledger._unpack(r1["orders_csv"])
    h1 = ledger.chain_hash(r1, r1["summary"], csv1, None)
    h2 = ledger.chain_hash(rows[2], rows[2]["summary"], ledger._unpack(rows[2]["orders_csv"]), h1)
    from app import ledger_base as lb                              # T50: mit dem Schlüssel auch neu signiert
    s1 = lb.sign_closing(r1, r1["summary"], csv1, None)
    s2 = lb.sign_closing(rows[2], rows[2]["summary"], ledger._unpack(rows[2]["orders_csv"]), s1)
    st.batch([("UPDATE closings SET net_cents=?, chain_hash=?, sig=? WHERE id=1", (r1["net_cents"], h1, s1)),
              ("UPDATE closings SET prev_hash=?, chain_hash=?, sig=? WHERE id=2", (h1, h2, s2)),
              ("UPDATE settings SET value=? WHERE key=?", (ledger.chain_head(2, h2), ledger.CHAIN_HEAD))])
    assert client.get("/api/admin/closings/1/verify", auth=AUTH).json()["ok"] is True      # Datenbank allein: unauffällig
    r = client.post("/api/admin/closings/2/paper", auth=AUTH, json={"code": c2["paper_code"]}).json()
    assert r["match"] is False                                                             # das Papier merkt es
    log = [e for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"] if e["action"] == "closing_paper"]
    assert len(log) == 3                                                                   # 404 nicht


def test_closing_bon_with_code(client, shop):  # noqa: F811
    from app import print_service as ps
    c = _close(client, shop)
    pid = client.get("/api/admin/printers", auth=AUTH).json()[0]["id"]
    r = client.post(f"/api/admin/closings/{c['id']}/bon", auth=AUTH, json={"printer_id": pid})
    assert r.status_code == 200, r.text
    st = _st()
    job = st.query_one("SELECT * FROM print_jobs WHERE id=?", (r.json()["job"],))
    assert job["kind"] == "closing" and job["note"] == str(c["id"])
    data = ps.render_job(st, job, ps.load_printers(st))
    code = c["paper_code"]
    assert code[:9].encode() in data and code[10:].encode() in data
    assert f"festpos-abschluss:{c['id']}:{code}".encode() in data                          # QR
    assert ps.job_label(job) == f"Abschluss-Bon {c['id']}"
    assert client.post("/api/admin/closings/7/bon", auth=AUTH, json={"printer_id": pid}).status_code == 404
    assert client.post(f"/api/admin/closings/{c['id']}/bon", auth=AUTH, json={"printer_id": 999}).status_code == 404


def test_old_closing_without_anomalies_still_renders(client, shop):  # noqa: F811
    c = _close(client, shop)
    st = _st()
    s = json.loads(st.query_one("SELECT summary FROM closings WHERE id=?", (c["id"],))["summary"])
    s.pop("anomalies")
    from app.ledger_pdf import closing_pdf
    assert closing_pdf({**st.query_one("SELECT * FROM closings WHERE id=?", (c["id"],)), "summary": json.dumps(s)}).startswith(b"%PDF")
