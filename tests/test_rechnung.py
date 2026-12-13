"""T58: Zahlart «auf Rechnung» mit QR-Rechnung – Referenzen, Rechnung zur Bestellung, Kassensturz, camt.054, Rechte."""
from __future__ import annotations

from datetime import date

import pytest

from app import rechnung
from tests.test_api import AUTH
from tests.test_ledger import _order, _storno, shop  # noqa: F401 – Fixture

CFG = {"name": "Festverein Muster", "street": "Hauptstrasse", "house_no": "1", "zip": "8000", "town": "Zürich",
       "country": "CH", "iban": "CH44 3199 9123 0008 8901 2", "days": 30, "text": "Danke für den Besuch."}
TO = {"name": "Erika Beispiel", "street": "Seeweg", "house_no": "5", "zip": "3000", "town": "Bern"}


def test_references_and_iban():
    assert rechnung.mod10("21000000000313947143000901") == 7                    # Beispiel der Bankenvereinigung
    assert rechnung.ref_ok("210000000003139471430009017") and not rechnung.ref_ok("210000000003139471430009018")
    assert rechnung.ref_ok("RF18539007547034") and not rechnung.ref_ok("RF19539007547034")
    assert rechnung.ref_ok(rechnung.scor("FP", 12)) and rechnung.scor("", 7).startswith("RF")
    q = rechnung.qrr("123", 45)
    assert len(q) == 27 and q.startswith("123") and rechnung.ref_ok(q)
    assert rechnung.iban_ok("CH44 3199 9123 0008 8901 2") and rechnung.is_qr_iban("CH4431999123000889012")
    assert rechnung.iban_ok("CH9300762011623852957") and not rechnung.is_qr_iban("CH9300762011623852957")
    assert not rechnung.iban_ok("CH9300762011623852958") and not rechnung.iban_ok("DE89370400440532013000")
    assert rechnung.ref_pretty("210000000003139471430009017") == "21 00000 00003 13947 14300 09017"


def test_invoice_flow(client, shop):  # noqa: F811
    assert client.post("/api/admin/invoices", auth=AUTH, json={"order_id": 1, "to": TO}).status_code in (404, 409)
    assert client.put("/api/admin/invoices/config", auth=AUTH, json={**CFG, "iban": "CH4431999123000889013"}).status_code == 422
    r = client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    assert r.status_code == 200 and r.json()["qr_iban"] is True and r.json()["config"]["iban"] == "CH4431999123000889012"
    oid, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}, {"product_id": shop["Bratwurst"], "qty": 1}],
                    payment="cash")                                               # 13.00 + 8.00
    assert _storno(client, oid, {1: 1}).status_code == 200
    o = client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()
    r = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO, "message": "Vereinsessen"})
    assert r.status_code == 200, r.text
    inv = r.json()
    assert inv["amount_cents"] == o["net_cents"] and inv["ref_type"] == "QRR" and rechnung.ref_ok(inv["reference"])
    assert inv["status"] == "open" and inv["due_date"] > date.today().isoformat() and inv["to_name"] == "Erika Beispiel"
    assert client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()["payment"] == "invoice"
    assert client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO}).status_code == 409   # schon
    lst = client.get("/api/admin/invoices", auth=AUTH).json()
    assert lst["open"] == {"count": 1, "cents": inv["amount_cents"]} and lst["ready"] is True
    pdf = client.get(f"/api/admin/invoices/{inv['id']}/pdf", auth=AUTH)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    payload = rechnung.qr_payload(rechnung.config(_store(client)), inv).split("\n")
    assert payload[:4] == ["SPC", "0200", "1", "CH4431999123000889012"] and payload[-1] == "EPD" and len(payload) == 31
    assert payload[18] == f"{inv['amount_cents'] // 100}.{inv['amount_cents'] % 100:02d}" and payload[27] == "QRR"

    # Kassensturz: «Rechnung» ist kein Bargeld
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"]["invoice"] == inv["amount_cents"] and s["no_cash"] == inv["amount_cents"]

    # camt.054: Zahlung mit der Referenz -> bezahlt; nochmals -> schon bezahlt; unbekannte Referenz
    xml = _camt([(inv["reference"], inv["amount_cents"]), ("RF18539007547034", 500)])
    r = client.post("/api/admin/invoices/camt", auth=AUTH, content=xml).json()
    assert [x["invoice"] for x in r["paid"]] == [inv["id"]] and len(r["unknown"]) == 1
    assert client.post("/api/admin/invoices/camt", auth=AUTH, content=xml).json()["already"][0]["invoice"] == inv["id"]
    assert client.post("/api/admin/invoices/camt", auth=AUTH, content=b"<x><!DOCTYPE").status_code == 422
    paid = client.get("/api/admin/invoices", auth=AUTH, params={"status": "paid"}).json()["invoices"][0]
    assert paid["paid_cents"] == inv["amount_cents"] and paid["paid_note"] == "camt"
    assert client.put(f"/api/admin/invoices/{inv['id']}/cancel", auth=AUTH, json={}).status_code == 409
    assert client.put(f"/api/admin/invoices/{inv['id']}/open", auth=AUTH).status_code == 200
    r = client.put(f"/api/admin/invoices/{inv['id']}/paid", auth=AUTH, json={"paid_at": "2026-12-01", "note": "bar"})
    assert r.json()["status"] == "paid" and r.json()["paid_cents"] == inv["amount_cents"]
    acts = {e["action"] for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"]}
    assert {"invoice_config", "invoice_create", "invoice_camt", "invoice_paid", "invoice_reopen"} <= acts

    # Storno einer offenen Rechnung, danach neue möglich; Abschluss, dann Bestellungen löschen: Rechnung bleibt
    oid2, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    i2 = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid2, "to": TO}).json()
    assert client.put(f"/api/admin/invoices/{i2['id']}/cancel", auth=AUTH, json={"reason": "falsch"}).status_code == 200
    i3 = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid2, "to": TO}).json()
    assert i3["id"] == i2["id"] + 1 and i3["reference"] != i2["reference"]
    c = client.post("/api/admin/closings", auth=AUTH, json={"counted_cents": 0, "float_cents": 0})
    assert c.status_code == 200, c.text
    assert client.post("/api/admin/reset-orders?confirm=JA", auth=AUTH).status_code == 200, "reset"
    left = client.get("/api/admin/invoices", auth=AUTH, params={"status": "all"}).json()["invoices"]
    assert len(left) == 3 and client.get(f"/api/admin/invoices/{i3['id']}/pdf", auth=AUTH).status_code == 200


def test_rights_and_test_orders(client, shop):  # noqa: F811
    client.put("/api/admin/invoices/config", auth=AUTH, json={**CFG, "iban": "CH9300762011623852957"})
    client.put("/api/admin/settings", auth=AUTH, json={"test_enabled": True, "test_pin": "2468"})
    oid, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], test=True)
    r = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO})
    assert r.status_code == 409 and "Übung" in r.json()["detail"]
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    lead = _hdr(client, "Lea")
    assert client.get("/api/admin/invoices", headers=lead).status_code == 200
    assert client.put("/api/admin/invoices/config", headers=lead, json=CFG).status_code == 403
    oid2, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    r = client.post("/api/admin/invoices", headers=lead, json={"order_id": oid2, "to": TO})
    assert r.status_code == 200 and r.json()["ref_type"] == "SCOR" and r.json()["reference"].startswith("RF")


def _store(client):
    from app.core import rt
    return rt.store


def _camt(rows: list[tuple[str, int]]) -> bytes:
    ntry = "".join(f"""<Ntry><Amt Ccy="CHF">{c / 100:.2f}</Amt><CdtDbtInd>CRDT</CdtDbtInd><BookgDt><Dt>2026-12-03</Dt></BookgDt>
      <NtryDtls><TxDtls><Amt Ccy="CHF">{c / 100:.2f}</Amt><RmtInf><Strd><CdtrRefInf><Tp><CdOrPrtry><Prtry>QRR</Prtry></CdOrPrtry></Tp>
      <Ref>{r}</Ref></CdtrRefInf></Strd></RmtInf></TxDtls></NtryDtls></Ntry>""" for r, c in rows)
    return (f'<?xml version="1.0" encoding="UTF-8"?><Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.054.001.08">'
            f"<BkToCstmrDbtCdtNtfctn><Ntfctn>{ntry}</Ntfctn></BkToCstmrDbtCdtNtfctn></Document>").encode()


def test_season_archives_settled_invoices(client, shop, monkeypatch):  # noqa: F811
    """Bezahlte und stornierte Rechnungen kommen ins Saison-Archiv und werden danach gelöscht; offene bleiben,
    Nummern laufen weiter."""
    import json

    from app import backup
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    ids = []
    for _ in range(3):
        oid, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
        ids.append(client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO}).json()["id"])
    client.put(f"/api/admin/invoices/{ids[0]}/paid", auth=AUTH, json={"paid_at": "2026-12-01"})
    client.put(f"/api/admin/invoices/{ids[1]}/cancel", auth=AUTH, json={})
    assert client.post("/api/admin/closings", auth=AUTH, json={}).status_code == 200
    pw = "Saison-Passwort-2026!"
    p = client.post("/api/admin/season/archive", auth=AUTH, json={"password": pw}).json()
    assert p["invoices"]["count"] == 2 and p["invoices"]["ids"] == ids[:2] and len(p["invoices"]["sha"]) == 64
    data = client.get("/api/admin/season/archive", auth=AUTH).content
    assert b"Erika Beispiel" not in data
    members = backup.unpack(data, pw)
    assert [r["id"] for r in json.loads(members["rechnungen.json"])] == ids[:2]
    r = client.post("/api/admin/season/verify", auth=AUTH, files={"file": ("x.festpos", data)}, data={"password": pw})
    assert r.json()["check"]["ok"]
    # seit dem Archiv neu bezahlt (anderes Datum): nicht mit dem alten Stand löschen
    assert client.put(f"/api/admin/invoices/{ids[0]}/open", auth=AUTH, json={}).status_code == 200
    client.put(f"/api/admin/invoices/{ids[0]}/paid", auth=AUTH, json={"paid_at": "2026-12-02"})
    assert client.post("/api/admin/season/close", auth=AUTH, json={"sha": p["sha"]}).status_code == 409
    from app import main
    main.store.execute("UPDATE invoices SET paid_at='2026-12-01' WHERE id=?", (ids[0],))
    # Änderung zwischen Prüfung und Löschen (hier beim Zeitstempel): Sperre in der Transaktion -> nichts gelöscht
    from app import saison
    real = saison.now_iso

    def late_change():
        main.store.execute("UPDATE invoices SET paid_note='nachher' WHERE id=?", (ids[0],))
        return real()
    monkeypatch.setattr(saison, "now_iso", late_change)
    assert client.post("/api/admin/season/close", auth=AUTH, json={"sha": p["sha"]}).status_code == 409
    assert main.store.scalar("SELECT COUNT(*) FROM invoices") == 3 and not main.store.setting("season_guard")
    monkeypatch.setattr(saison, "now_iso", real)
    main.store.execute("UPDATE invoices SET paid_note=NULL WHERE id=?", (ids[0],))
    # Änderung gleich nach der Prüfsumme der Rechnungen: der Stand ist schon vorher festgehalten -> 409
    real_sha = saison._inv_sha

    def change_after_sha(rows):
        main.store.execute("UPDATE invoices SET paid_note='danach' WHERE id=?", (ids[0],))
        return real_sha(rows)
    monkeypatch.setattr(saison, "_inv_sha", change_after_sha)
    assert client.post("/api/admin/season/close", auth=AUTH, json={"sha": p["sha"]}).status_code == 409
    assert main.store.scalar("SELECT COUNT(*) FROM invoices") == 3
    monkeypatch.setattr(saison, "_inv_sha", real_sha)
    main.store.execute("UPDATE invoices SET paid_note=NULL WHERE id=?", (ids[0],))
    # Notiz mit NUL: «vorher\0alt» -> «vorher\0neu» muss die Sperre auch sehen (quote() sähe beide gleich)
    main.store.execute("UPDATE invoices SET paid_note=? WHERE id=?", ("vorher\0alt", ids[0]))
    p = client.post("/api/admin/season/archive", auth=AUTH, json={"password": pw}).json()
    data = client.get("/api/admin/season/archive", auth=AUTH).content
    assert client.post("/api/admin/season/verify", auth=AUTH, files={"file": ("x.festpos", data)},
                       data={"password": pw}).json()["check"]["ok"]

    def nul_change(rows):
        main.store.execute("UPDATE invoices SET paid_note=? WHERE id=?", ("vorher\0neu", ids[0]))
        return real_sha(rows)
    monkeypatch.setattr(saison, "_inv_sha", nul_change)
    assert client.post("/api/admin/season/close", auth=AUTH, json={"sha": p["sha"]}).status_code == 409
    monkeypatch.setattr(saison, "_inv_sha", real_sha)
    main.store.execute("UPDATE invoices SET paid_note=NULL WHERE id=?", (ids[0],))
    p = client.post("/api/admin/season/archive", auth=AUTH, json={"password": pw}).json()
    data = client.get("/api/admin/season/archive", auth=AUTH).content
    client.post("/api/admin/season/verify", auth=AUTH, files={"file": ("x.festpos", data)}, data={"password": pw})
    assert client.post("/api/admin/season/close", auth=AUTH, json={"sha": p["sha"]}).status_code == 200
    left = client.get("/api/admin/invoices", auth=AUTH, params={"status": "all"}).json()["invoices"]
    assert [x["id"] for x in left] == [ids[2]]
    oid, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    assert client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO}).json()["id"] == ids[2] + 1


def test_phone_invoice(client, shop):  # noqa: F811
    """T58 am Handheld: Zahlart «Rechnung» mit Name des Empfängers; erst mit Konto, nie für offene Tische/Teilzahlungen."""
    oid, cu = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 2}])
    assert client.get("/api/bootstrap").json()["invoice"] is False
    r = client.post("/api/orders/invoice", json={"client_uuid": cu, "name": "Turnverein"})
    assert r.status_code == 409                                         # noch kein Konto
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    assert client.get("/api/bootstrap").json()["invoice"] is True
    assert client.post("/api/orders/invoice", json={"client_uuid": "x" * 36, "name": "A"}).status_code == 404
    assert client.post("/api/orders/invoice", json={"client_uuid": cu, "name": "   "}).status_code == 422
    r = client.post("/api/orders/invoice", json={"client_uuid": cu, "name": "  Turnverein   Muster "})
    assert r.status_code == 200 and r.json()["order_id"] == oid
    o = client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()
    assert o["payment"] == "invoice" and o["invoice_to"] == "Turnverein Muster"
    log = client.get("/api/admin/audit", auth=AUTH).json()["entries"][0]
    assert log["action"] == "payment" and log["details"]["new"] == "invoice" and "Turnverein" not in str(log)
    # danach erstellt der Kassier die Rechnung; eine zweite Anfrage geht nicht mehr
    inv = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": {"name": o["invoice_to"], "zip": "8000",
                                                                                        "town": "Zürich"}})
    assert inv.status_code == 200, inv.text
    assert client.post("/api/orders/invoice", json={"client_uuid": cu, "name": "B"}).status_code == 409


def test_tab_invoice_and_reminder(client, shop):  # noqa: F811
    """T58: Sammelrechnung für einen offenen Tisch (Rest als Zahlung «Rechnung», Tisch zu) und Zahlungserinnerung."""
    import uuid

    from app import core, tabs
    from app.orders import create_order
    client.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "any"})
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    st = core.rt.store
    for lines in ([{"product_id": shop["Bier 5dl"], "qty": 2}], [{"product_id": shop["Bier 5dl"], "qty": 1},
                                                                 {"product_id": shop["Bratwurst"], "qty": 1}]):
        create_order(st, client_uuid=str(uuid.uuid4()), table_label="7", lines=lines)
    tid = st.scalar("SELECT id FROM tabs WHERE closed_at IS NULL AND table_label='7'")
    tabs.pay(st, tab_id=tid, key="bar-000001", amount=500, payment="cash")      # 27.50 total, 5.00 bar
    assert client.post("/api/admin/invoices", auth=AUTH, json={"to": TO}).status_code == 422
    assert client.post("/api/admin/invoices", auth=AUTH, json={"order_id": 1, "tab_id": tid, "to": TO}).status_code == 422
    r = client.post("/api/admin/invoices", auth=AUTH, json={"tab_id": tid, "to": TO})
    assert r.status_code == 200, r.text
    inv = r.json()
    assert inv["amount_cents"] == 2250 and inv["tab_id"] == tid and inv["tab_label"] == "7" and inv["order_id"] is None
    lines = {x["name"]: x for x in inv["lines"]}
    assert lines["Bier 5dl"]["qty"] == 3 and lines["Bier 5dl"]["amount"] == 1950 and lines["Bratwurst"]["qty"] == 1
    assert lines["Bereits bezahlt"]["amount"] == -500
    assert st.scalar("SELECT closed_at FROM tabs WHERE id=?", (tid,))
    pays = st.query("SELECT payment, amount_cents FROM tab_payments WHERE tab_id=? AND undone_at IS NULL ORDER BY id", (tid,))
    assert pays == [{"payment": "cash", "amount_cents": 500}, {"payment": "invoice", "amount_cents": 2250}]
    s = client.get("/api/admin/closings/open", auth=AUTH).json()["summary"]
    assert s["by_payment"]["invoice"] == 2250 and s["by_payment"]["cash"] == 500
    assert client.post("/api/admin/invoices", auth=AUTH, json={"tab_id": tid, "to": TO}).status_code == 409   # zu
    pdf = client.get(f"/api/admin/invoices/{inv['id']}/pdf", auth=AUTH)
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    # Zahlungserinnerung: zählt hoch, PDF mit demselben Zahlteil; nur offene
    r = client.post(f"/api/admin/invoices/{inv['id']}/reminder", auth=AUTH)
    assert r.status_code == 200 and r.json()["reminders"] == 1 and r.json()["reminded_at"]
    assert client.post(f"/api/admin/invoices/{inv['id']}/reminder", auth=AUTH).json()["reminders"] == 2
    pdf = client.get(f"/api/admin/invoices/{inv['id']}/pdf?erinnerung=1", auth=AUTH)
    assert pdf.status_code == 200 and "festpos-erinnerung-" in pdf.headers["content-disposition"]
    try:
        import io

        from pypdf import PdfReader
        text = " ".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages)
        assert "Zahlungserinnerung zu Rechnung" in text and "gegenstandslos" in text and "Tisch 7" in text
    except ImportError:
        pass
    acts = [e["action"] for e in client.get("/api/admin/audit", auth=AUTH).json()["entries"]]
    assert acts.count("invoice_reminder") == 2
    client.put(f"/api/admin/invoices/{inv['id']}/paid", auth=AUTH, json={"paid_at": date.today().isoformat()})
    assert client.post(f"/api/admin/invoices/{inv['id']}/reminder", auth=AUTH).status_code == 409
    assert client.post("/api/admin/invoices/9999/reminder", auth=AUTH).status_code == 404


def test_tab_invoice_withdrawn_when_tab_changed(client, shop, monkeypatch):  # noqa: F811
    import uuid

    from app import core, tabs
    from app.orders import create_order
    client.put("/api/admin/settings", auth=AUTH, json={"tab_mode": "open", "tab_who": "any"})
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    st = core.rt.store
    create_order(st, client_uuid=str(uuid.uuid4()), table_label="8", lines=[{"product_id": shop["Mineral"], "qty": 1}])
    tid = st.scalar("SELECT id FROM tabs WHERE closed_at IS NULL AND table_label='8'")

    def nothing_booked():
        assert st.scalar("SELECT COUNT(*) FROM invoices") == 0
        assert st.scalar("SELECT COUNT(*) FROM tab_payments WHERE tab_id=?", (tid,)) == 0
        assert not st.scalar("SELECT closed_at FROM tabs WHERE id=?", (tid,))
        assert not st.setting("invoice_guard")
        assert not st.scalar("SELECT COUNT(*) FROM audit_log WHERE action IN ('invoice_create','tab_pay','tab_close')")

    # 1. Fehler der Datenbank beim Schliessen: Rechnung, Zahlung und Schliessen gehen zusammen zurück
    from app.store import StoreError
    real = tabs.close_stmts
    monkeypatch.setattr(tabs, "close_stmts", lambda *a: [*real(*a), ("INSERT INTO gibt_es_nicht VALUES (1)", ())])
    with pytest.raises(StoreError):
        rechnung.create_for_tab(st, tid, rechnung.Party(**TO), "", "admin")
    nothing_booked()
    monkeypatch.setattr(tabs, "close_stmts", real)
    # 2. zwischen Lesen des Betrags und Buchen kommt eine Bestellung dazu: keine Rechnung, deren Positionen nicht zum
    #    Betrag passen – nichts gebucht, der Tisch bleibt offen
    lines = rechnung.tab_lines

    def late_order(store, tab_id):
        create_order(st, client_uuid=str(uuid.uuid4()), table_label="8", lines=[{"product_id": shop["Mineral"], "qty": 1}])
        return lines(store, tab_id)
    monkeypatch.setattr(rechnung, "tab_lines", late_order)
    assert client.post("/api/admin/invoices", auth=AUTH, json={"tab_id": tid, "to": TO}).status_code == 409
    nothing_booked()
    monkeypatch.setattr(rechnung, "tab_lines", lines)
    # 3. danach unverändert: Rechnung über alles, Tisch zu
    r = client.post("/api/admin/invoices", auth=AUTH, json={"tab_id": tid, "to": TO})
    assert r.status_code == 200, r.text
    assert st.scalar("SELECT closed_at FROM tabs WHERE id=?", (tid,))
    assert st.scalar("SELECT amount_cents FROM invoices") == st.scalar("SELECT SUM(amount_cents) FROM tab_payments WHERE tab_id=?", (tid,))


def test_review_guards(client, shop):  # noqa: F811
    """Rechnung nur für offene Bestellungen; Zahlart einer Bestellung mit Rechnung bleibt «Rechnung»; Empfänger-
    Angaben des Vereins pro Rechnung festgehalten; camt in anderer Währung bleibt offen."""
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    closed, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")
    assert client.post("/api/admin/closings", auth=AUTH, json={"counted_cents": 400, "float_cents": 0}).status_code == 200
    r = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": closed, "to": TO})
    assert r.status_code == 409, r.text
    oid, _ = _order(client, [{"product_id": shop["Bier 5dl"], "qty": 1}], payment="cash")
    inv = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO}).json()
    r = client.put(f"/api/admin/orders/{oid}/payment", auth=AUTH, json={"payment": "cash"})
    assert r.status_code in (409, 422), r.text
    assert client.get(f"/api/admin/orders/{oid}", auth=AUTH).json()["payment"] == "invoice"
    # Vereinsangaben später geändert -> die Rechnung behält die alten
    client.put("/api/admin/invoices/config", auth=AUTH, json={**CFG, "name": "Neuer Name"})
    row = _store(client).query_one("SELECT * FROM invoices WHERE id=?", (inv["id"],))
    assert rechnung.creditor_of(_store(client), row)["name"] == "Festverein Muster"
    # Zahlung in EUR -> nicht bezahlt, eigene Liste
    xml = _camt([(inv["reference"], inv["amount_cents"])]).replace(b'Ccy="CHF"', b'Ccy="EUR"')
    r = client.post("/api/admin/invoices/camt", auth=AUTH, content=xml).json()
    assert not r["paid"] and r["currency"][0]["invoice"] == inv["id"]
    assert client.get("/api/admin/invoices", auth=AUTH).json()["open"]["count"] == 1


def test_phone_request_race_with_payrexx(client, shop, monkeypatch):  # noqa: F811
    """Handheld wählt «Rechnung», während Payrexx die Zahlung bestätigt: die Änderung prüft selbst nochmals -> 409,
    Zahlart bleibt, kein Protokolleintrag."""
    from fastapi import HTTPException
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    oid, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")
    st = _store(client)
    o = st.query_one("SELECT client_uuid FROM orders WHERE id=?", (oid,))
    monkeypatch.setattr(rechnung, "_check_order", lambda store, o: None)     # Prüfung schon vorbei …
    st.execute("UPDATE orders SET payment='payrexx' WHERE id=?", (oid,))      # … dann bezahlt
    n = st.scalar("SELECT COUNT(*) FROM audit_log")
    with pytest.raises(HTTPException) as e:
        rechnung.phone_request(st, o["client_uuid"], "Muster", "device:T")
    assert e.value.status_code == 409
    assert st.query_one("SELECT payment, invoice_to FROM orders WHERE id=?", (oid,)) == {"payment": "payrexx",
                                                                                         "invoice_to": None}
    assert st.scalar("SELECT COUNT(*) FROM audit_log") == n
    # schon «Rechnung» mit demselben Namen, dann abgeschlossen: keine Zeile geändert -> 409, nicht «ok»
    st.execute("UPDATE orders SET payment='invoice', invoice_to='Muster' WHERE id=?", (oid,))
    assert client.post("/api/admin/closings", auth=AUTH, json={}).status_code == 200
    with pytest.raises(HTTPException) as e:
        rechnung.phone_request(st, o["client_uuid"], "Muster", "device:T")
    assert e.value.status_code == 409


def test_payrexx_after_invoice_is_reported(client, shop):  # noqa: F811
    """Rechnung zuerst, dann bestätigt Payrexx eine laufende Zahlung: die Zahlung bleibt bestätigt, gemeldet im
    Protokoll und in der Rechnungsliste."""
    from app import payrexx
    client.put("/api/admin/invoices/config", auth=AUTH, json=CFG)
    oid, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}])
    st = _store(client)
    st.execute("INSERT INTO payrexx_payments(key, order_id, part, amount_cents, status, created_at) "
               "VALUES ('inv-1', ?, 'all', 400, 'waiting', '2026-12-06T20:00:00')", (oid,))
    inv = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO}).json()
    r = st.query_one("SELECT p.*, o.tab_id, o.test FROM payrexx_payments p JOIN orders o ON o.id=p.order_id "
                     "WHERE p.key='inv-1'")
    assert payrexx._confirm(r, "tx-1") is True
    assert st.scalar("SELECT status FROM payrexx_payments WHERE key='inv-1'") == "confirmed"
    assert st.scalar("SELECT COUNT(*) FROM audit_log WHERE action='payrexx_invoice_open'") == 1
    row = next(x for x in client.get("/api/admin/invoices", auth=AUTH).json()["invoices"] if x["id"] == inv["id"])
    assert row["status"] == "open" and row["payrexx_paid"]
    r = st.query_one("SELECT p.*, o.tab_id, o.test FROM payrexx_payments p JOIN orders o ON o.id=p.order_id "
                     "WHERE p.key='inv-1'")
    assert payrexx._confirm(r, "tx-1") is False                       # schon bestätigt: kein zweiter Eintrag
    assert st.scalar("SELECT COUNT(*) FROM audit_log WHERE action='payrexx_invoice_open'") == 1
    def flag():
        return next(x for x in client.get("/api/admin/invoices", auth=AUTH).json()["invoices"]
                    if x["id"] == inv["id"])["payrexx_paid"]
    st.execute("UPDATE payrexx_payments SET refunded_cents=100 WHERE key='inv-1'")           # teilweise zurück
    assert flag()
    # fehlgeschlagener Auftrag über den vollen Betrag (Online-Bestellung): zählt nicht, nur ausgeführte Rückerstattungen
    st.execute("UPDATE payrexx_payments SET key='gast-99' WHERE key='inv-1'")
    st.execute("INSERT INTO gast_refunds(key, gast_id, amount_cents, status, created_at) "
               "VALUES ('admin:x', 99, 400, 'failed', '2026-12-06T20:05:00')")
    assert flag()                                                    # bleibt verknüpft bis zum Schluss
    st.execute("UPDATE payrexx_payments SET refunded_cents=amount_cents WHERE key='gast-99'")  # voll zurück
    assert not flag()
    # Rechnung storniert: nur der fehlgeschlagene volle Auftrag -> keine neue Rechnung, auch nicht nach dem Ändern der
    # Zahlart; erst voll ausgeführt zurück -> wieder möglich
    from app.i18n import t
    assert client.put(f"/api/admin/invoices/{inv['id']}/cancel", auth=AUTH, json={"reason": "Payrexx"}).status_code == 200
    st.execute("UPDATE payrexx_payments SET refunded_cents=0 WHERE key='gast-99'")   # nur der fehlgeschlagene Auftrag
    r = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO})
    assert r.status_code == 409 and r.json()["detail"] == t("err.invoice.paid")
    assert client.put(f"/api/admin/orders/{oid}/payment", auth=AUTH, json={"payment": "cash"}).status_code == 200
    r = client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO})   # auch nach Zahlart-Wechsel
    assert r.status_code == 409 and r.json()["detail"] == t("err.invoice.paid")
    st.execute("UPDATE payrexx_payments SET refunded_cents=amount_cents WHERE key='gast-99'")
    assert client.post("/api/admin/invoices", auth=AUTH, json={"order_id": oid, "to": TO}).status_code == 200
    # ganz zurückerstattete Zahlung: eine wiederholte Bestätigung oder die Reparatur setzt die Zahlart nicht zurück
    assert st.scalar("SELECT payment FROM orders WHERE id=?", (oid,)) == "invoice"
    r = st.query_one("SELECT p.*, o.tab_id, o.test FROM payrexx_payments p JOIN orders o ON o.id=p.order_id "
                     "WHERE p.key='gast-99'")
    payrexx._confirm(r, "tx-1")
    payrexx._repair(r)
    assert st.scalar("SELECT payment FROM orders WHERE id=?", (oid,)) == "invoice"
