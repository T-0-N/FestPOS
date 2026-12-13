"""T48: Paket für die Steuerprüfung – offene CSV-Dateien, Inhaltsangabe mit SHA-256, keine Geheimnisse, nur Admin."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from datetime import date, timedelta

from tests.test_api import AUTH
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture

TODAY = date.today().isoformat()


def _zip(client, von=TODAY, bis=TODAY, **kw):
    r = client.get(f"/api/admin/export/pruefung?von={von}&bis={bis}", auth=AUTH, **kw)
    assert r.status_code == 200, r.text
    assert f'festpos-pruefung-{von}_{bis}.zip' in r.headers["content-disposition"]
    return zipfile.ZipFile(io.BytesIO(r.content))


def test_package_contents_and_digests(client, shop):  # noqa: F811
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 2}])
    cid = client.post("/api/admin/closings", auth=AUTH, json={}).json()["id"]
    # nach dem Zurücksetzen: die Bestellungen stehen nur noch in der Bestell-CSV des Abschlusses
    assert client.post("/api/admin/reset-orders?confirm=JA", auth=AUTH).status_code == 200
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    r = client.put("/api/admin/settings", auth=AUTH, json={"event_name": "Sommerfest", "pin_enabled": True, "pin": "4711"})
    assert r.status_code == 200, r.text
    z = _zip(client)
    names = set(z.namelist())
    for n in ("bestellungen.csv", "positionen.csv", "stornos.csv", "quittungen.csv", "protokoll.csv", "abschluesse.csv",
              "stammdaten/produkte.csv", "stammdaten/personal.csv", "stammdaten/einstellungen.csv", "LIESMICH.txt",
              "inhalt.json", f"abschluesse/abschluss-{cid:05d}.csv", f"abschluesse/abschluss-{cid:05d}.json"):
        assert n in names, n
    info = json.loads(z.read("inhalt.json"))
    assert info["kind"] == "pruefung" and info["closings"] == [cid] and info["period"] == {"from": TODAY, "to": TODAY}
    assert set(info["files"]) == names - {"inhalt.json"}
    assert all(hashlib.sha256(z.read(n)).hexdigest() == h for n, h in info["files"].items())
    assert info["rows"]["bestellungen.csv"] == 1 and info["rows"]["positionen.csv"] == 1
    head = z.read("bestellungen.csv").decode("utf-8-sig").splitlines()[0].split(";")
    assert "created_at" in head and "id" in head
    assert "Bratwurst" in z.read(f"abschluesse/abschluss-{cid:05d}.csv").decode("utf-8-sig")
    assert "Ohne Gewähr" in z.read("LIESMICH.txt").decode()
    everything = b"".join(z.read(n) for n in names)
    sett = z.read("stammdaten/einstellungen.csv").decode("utf-8-sig")
    assert "event_name;Sommerfest" in sett and "pin_enabled;1" in sett
    for secret in (b"pin_hash", b"pin_salt", b"password", b"gateway_id", b"update_net_psk", b"fully_kiosk_pin"):
        assert secret not in everything, secret
    entries = client.get("/api/admin/audit", auth=AUTH).json()["entries"]
    assert any(e["action"] == "pruefung_export" for e in entries)


def test_period_outside_is_empty(client, shop):  # noqa: F811
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    old = (date.today() - timedelta(days=400)).isoformat()
    z = _zip(client, old, old)
    assert json.loads(z.read("inhalt.json"))["rows"]["bestellungen.csv"] == 0


def test_dates_checked_and_admin_only(client):
    for von, bis in (("2026-13-01", TODAY), (TODAY, "2000-01-01"), ("gestern", TODAY), ("2000-01-01", "2026-12-31")):
        assert client.get(f"/api/admin/export/pruefung?von={von}&bis={bis}", auth=AUTH).status_code == 422
    from tests.test_users import PW as UPW, _hdr
    client.post("/api/admin/users", auth=AUTH, json={"name": "Lea", "role": "lead", "password": UPW})
    r = client.get(f"/api/admin/export/pruefung?von={TODAY}&bis={TODAY}", headers=_hdr(client, "Lea"))
    assert r.status_code == 403


def test_archiv_tool_checks_package(client, shop, tmp_path):  # noqa: F811
    import subprocess
    import sys
    from pathlib import Path
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    r = client.get(f"/api/admin/export/pruefung?von={TODAY}&bis={TODAY}", auth=AUTH)
    ok, bad = tmp_path / "ok.zip", tmp_path / "bad.zip"
    ok.write_bytes(r.content)
    with zipfile.ZipFile(io.BytesIO(r.content)) as src, zipfile.ZipFile(bad, "w") as dst:
        for n in src.namelist():
            dst.writestr(n, src.read(n) + (b"x" if n == "bestellungen.csv" else b""))
    tool = Path(__file__).resolve().parent.parent / "tools" / "archiv.py"
    run = [subprocess.run([sys.executable, str(tool), str(f)], capture_output=True, text=True) for f in (ok, bad)]
    assert run[0].returncode == 0 and "SHA-256 stimmt" in run[0].stdout
    assert run[1].returncode == 1 and "bestellungen.csv" in run[1].stderr


def test_price_history(client, shop):  # noqa: F811 – T48: welcher Preis galt wann
    pid = shop["Bier 5dl"]
    prod = next(p for p in client.get("/api/admin/products", auth=AUTH).json() if p["id"] == pid)
    body = {k: prod[k] for k in ("name", "category_id", "printer_id", "single_ticket", "active", "sort")}
    assert client.put(f"/api/admin/products/{pid}", auth=AUTH, json={**body, "price_cents": 700}).status_code == 200
    csv_ = "name;preis\nBier 5dl;7.50\nMost;3.00\n".encode()
    r = client.post("/api/admin/import/products?commit=true&deactivate_missing=true", auth=AUTH,
                    files={"file": ("p.csv", csv_)})
    assert r.json()["committed"], r.text
    rows = zipfile.ZipFile(io.BytesIO(client.get(f"/api/admin/export/pruefung?von={TODAY}&bis={TODAY}",
                                                 auth=AUTH).content)).read("stammdaten/preisverlauf.csv")
    lines = [x.split(";") for x in rows.decode("utf-8-sig").splitlines()]
    head = lines[0]
    assert head == ["at", "actor", "action", "product_id", "name", "price_old_cents", "price_new_cents", "active",
                    "by_weight_old", "by_weight_new"]
    got = [dict(zip(head, x)) for x in lines[1:]]
    pick = [(g["action"], g["name"], g["price_old_cents"], g["price_new_cents"], g["active"]) for g in got]
    assert ("import", "Bier 5dl", "", "650", "1") in pick                    # erster Import (setup_shop)
    assert ("product_update", "Bier 5dl", "650", "700", "1") in pick         # Verwaltung
    assert ("import", "Bier 5dl", "700", "750", "") in pick                  # CSV-Import
    assert ("import", "Most", "", "300", "1") in pick
    assert ("import", "Bratwurst", "", "", "0") in pick                      # ausgeschaltet
    assert pick.index(("product_update", "Bier 5dl", "650", "700", "1")) < pick.index(("import", "Bier 5dl", "700", "750", ""))
    # T68: Wechsel auf «pro kg» steht mit alt/neu im Preisverlauf – aus Verwaltung und CSV-Import
    assert client.put(f"/api/admin/products/{pid}", auth=AUTH, json={**body, "price_cents": 700, "by_weight": True}).status_code == 200
    r = client.post("/api/admin/import/products?commit=true", auth=AUTH,
                    files={"file": ("p.csv", "name;preis;pro_kg\nBier 5dl;7.00;nein\n".encode())})
    assert r.json()["committed"], r.text
    rows = zipfile.ZipFile(io.BytesIO(client.get(f"/api/admin/export/pruefung?von={TODAY}&bis={TODAY}",
                                                 auth=AUTH).content)).read("stammdaten/preisverlauf.csv")
    got = [dict(zip(head, x.split(";"))) for x in rows.decode("utf-8-sig").splitlines()[1:]]
    kg = [(g["action"], g["price_old_cents"], g["price_new_cents"], g["by_weight_old"], g["by_weight_new"])
          for g in got if g["by_weight_old"] or g["by_weight_new"]]
    assert kg == [("product_update", "750", "700", "0", "1"), ("import", "700", "700", "1", "0")], kg
