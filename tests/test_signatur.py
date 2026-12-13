"""T50: Jeder Tagesabschluss mit Ed25519 signiert – prüfbar ohne Pi mit dem öffentlichen Schlüssel (tools/archiv.py)."""
from __future__ import annotations

import base64
import io
import subprocess
import sys
import zipfile
from datetime import date
from pathlib import Path

from tests.test_api import AUTH
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture

ROOT = Path(__file__).resolve().parent.parent
TODAY = date.today().isoformat()


def _close(client, shop, n):  # noqa: F811
    _order(client, [{"product_id": shop["Bratwurst"], "qty": n}])
    return client.post("/api/admin/closings", auth=AUTH, json={}).json()["id"]


def test_closings_signed_and_checked(client, shop):  # noqa: F811
    from app.core import rt
    c1, c2 = _close(client, shop, 1), _close(client, shop, 2)
    rows = rt.store.query("SELECT id, sig FROM closings ORDER BY id")
    assert [r["id"] for r in rows] == [c1, c2] and all(r["sig"] for r in rows)
    v = client.get(f"/api/admin/closings/{c2}/verify", auth=AUTH).json()
    assert v["ok"] is True and v["sig"] == "ok"
    k = client.get("/api/admin/closings/signing-key", auth=AUTH).json()
    assert len(base64.b64decode(k["public_key"])) == 32 and len(k["fingerprint"]) == 19 and "PUBLIC KEY" in k["pem"]
    pem = client.get("/api/admin/closings/signing-key?fmt=pem", auth=AUTH)
    assert pem.status_code == 200 and pem.content.startswith(b"-----BEGIN PUBLIC KEY-----")
    # Betrag in der Datenbank geändert, Prüfsumme und Kette (mit Schlüssel) neu, aber nicht neu signiert -> auffällig
    from app import ledger
    r = rt.store.query_one("SELECT * FROM closings WHERE id=?", (c2,))
    r2 = {**r, "net_cents": r["net_cents"] + 100}
    h = ledger.chain_hash(r2, r2["summary"], ledger._unpack(r2["orders_csv"]), r2["prev_hash"])
    rt.store.batch([("UPDATE closings SET net_cents=?, chain_hash=? WHERE id=?", (r2["net_cents"], h, c2)),
                    ("UPDATE settings SET value=? WHERE key=?", (ledger.chain_head(c2, h), ledger.CHAIN_HEAD))])
    v = client.get(f"/api/admin/closings/{c2}/verify", auth=AUTH).json()
    assert v["hash_ok"] is True and v["sig"] == "bad" and v["ok"] is False


def test_tool_checks_signatures_in_package(client, shop, tmp_path):  # noqa: F811
    _close(client, shop, 1)
    _close(client, shop, 3)
    data = client.get(f"/api/admin/export/pruefung?von={TODAY}&bis={TODAY}", auth=AUTH).content
    pem = tmp_path / "key.pem"
    pem.write_bytes(client.get("/api/admin/closings/signing-key?fmt=pem", auth=AUTH).content)
    ok = tmp_path / "ok.zip"
    ok.write_bytes(data)
    tool = [sys.executable, str(ROOT / "tools" / "archiv.py")]
    r = subprocess.run([*tool, str(ok), "--schluessel", str(pem)], capture_output=True, text=True)
    assert r.returncode == 0 and "Signaturen: 2 gültig" in r.stdout, r.stdout + r.stderr
    # anderer Schlüssel -> falsch
    other = tmp_path / "other.b64"
    other.write_text(base64.b64encode(b"\x01" * 32).decode())
    r = subprocess.run([*tool, str(ok), "--schluessel", str(other)], capture_output=True, text=True)
    assert r.returncode == 1 and "Signatur stimmt nicht" in r.stderr
    # Bestell-CSV eines Abschlusses geändert und Inhaltsangabe neu gerechnet -> Signatur merkt es
    import hashlib
    import json
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(io.BytesIO(data)) as src:
        files = {n: src.read(n) for n in src.namelist()}
    name = sorted(n for n in files if n.startswith("abschluesse/") and n.endswith(".csv"))[0]
    files[name] += b"x"
    info = json.loads(files["inhalt.json"])
    info["files"][name] = hashlib.sha256(files[name]).hexdigest()
    files["inhalt.json"] = json.dumps(info).encode()
    with zipfile.ZipFile(bad, "w") as z:
        for n, x in files.items():
            z.writestr(n, x)
    r = subprocess.run([*tool, str(bad)], capture_output=True, text=True)
    assert r.returncode == 1 and "Signatur stimmt nicht" in r.stderr


def test_v2_and_stripped_signature(client, shop):  # noqa: F811
    """Neue Signaturen tragen «v2:» und decken die Zahlungsarten mit ab; eine entfernte Signatur ist falsch,
    alte v1-Signaturen bleiben gültig."""
    from app import ledger, ledger_base as lb
    from app.core import rt
    c1, c2 = _close(client, shop, 1), _close(client, shop, 2)
    rows = rt.store.query("SELECT * FROM closings ORDER BY id")
    assert all(r["sig"].startswith(lb.SIG_V2) for r in rows)
    assert ledger.sign_from(rt.store) == c1
    # letzte Signatur entfernt (Prüfsumme bleibt) -> falsch, nicht «ohne»
    rt.store.execute("UPDATE closings SET sig=NULL WHERE id=?", (c2,))
    v = client.get(f"/api/admin/closings/{c2}/verify", auth=AUTH).json()
    assert v["sig"] == "bad" and v["ok"] is False
    # v1-Signatur (ohne Zahlungsarten) bleibt prüfbar
    r = rows[0]
    csv_b = lb.unpack_csv(r["orders_csv"])
    old = base64.b64encode(lb._sign_key().sign(lb.closing_message(r, r["summary"], csv_b, None, version=1))).decode()
    assert lb.sig_version(old) == 1
    assert lb.check_closing_sig(lb.public_key(), {**r, "sig": old}, r["summary"], csv_b, None) == "ok"
    # Zahlungsart geändert -> v2 falsch
    assert lb.check_closing_sig(lb.public_key(), {**r, "card_cents": (r.get("card_cents") or 0) + 1}, r["summary"],
                                csv_b, None) == "bad"
    # ohne Signatur vor dem ersten signierten: «none»; danach: «bad»
    assert lb.check_closing_sig(lb.public_key(), {**r, "sig": None}, "", b"", None, signed_from=c1 + 1) == "none"
    assert lb.check_closing_sig(lb.public_key(), {**r, "sig": None}, "", b"", None, signed_from=c1) == "bad"
    # beschädigte CSV -> falsch statt Absturz
    res = lb.check_sigs(lb.public_key(), [{**r, "orders_csv": "kaputt"}], lambda c: lb.unpack_csv(c["orders_csv"]))
    assert res == {c1: "bad"}


def test_tool_needs_key_and_sound_json(client, shop, tmp_path):  # noqa: F811
    import hashlib
    import json
    _close(client, shop, 1)
    data = client.get(f"/api/admin/export/pruefung?von={TODAY}&bis={TODAY}", auth=AUTH).content
    tool = [sys.executable, str(ROOT / "tools" / "archiv.py")]

    def variant(name, files_change=None, info_change=None):
        with zipfile.ZipFile(io.BytesIO(data)) as src:
            files = {n: src.read(n) for n in src.namelist()}
        files.update(files_change or {})
        info = json.loads(files["inhalt.json"])
        info.update(info_change or {})
        info["files"] = {n: hashlib.sha256(x).hexdigest() for n, x in files.items() if n != "inhalt.json"}
        files["inhalt.json"] = json.dumps(info).encode()
        p = tmp_path / name
        with zipfile.ZipFile(p, "w") as z:
            for n, x in files.items():
                z.writestr(n, x)
        return subprocess.run([*tool, str(p)], capture_output=True, text=True)

    r = variant("nokey.zip", info_change={"sign": {}})
    assert r.returncode == 1 and "kein Prüfschlüssel" in r.stderr, r.stdout + r.stderr
    r = variant("badjson.zip", files_change={"abschluesse.json": b"{kaputt"})
    assert r.returncode == 1 and "abschluesse.json" in r.stderr, r.stdout + r.stderr

    # alle Signaturen entfernt und «signiert ab» in der Datei hochgesetzt: mit eigenem Schlüssel trotzdem falsch
    pem = tmp_path / "key.pem"
    pem.write_bytes(client.get("/api/admin/closings/signing-key?fmt=pem", auth=AUTH).content)
    with zipfile.ZipFile(io.BytesIO(data)) as src:
        cl = json.loads(src.read("abschluesse.json"))
    stripped = json.dumps([{**c, "sig": None} for c in cl]).encode()
    info = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("inhalt.json"))
    sign = {**info["sign"], "before": None, "from": 999}
    p = tmp_path / "stripped.zip"
    r = variant("stripped.zip", files_change={"abschluesse.json": stripped}, info_change={"sign": sign})
    assert r.returncode == 0 and "Hinweis" in r.stdout                 # ohne eigenen Schlüssel: nur ein Hinweis
    r = subprocess.run([*tool, str(p), "--schluessel", str(pem)], capture_output=True, text=True)
    assert r.returncode == 1 and "Signatur stimmt nicht" in r.stderr, r.stdout + r.stderr
    r = subprocess.run([*tool, str(p), "--schluessel", str(pem), "--signiert-ab", "999"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr                       # ausdrücklich: ältere Abschlüsse ohne Signatur

    # alle Abschlüsse entfernt: mit Schlüssel ein Fehler; fehlende Nummern zeigt --abschluesse
    q = tmp_path / "empty.zip"
    r = variant("empty.zip", files_change={"abschluesse.json": b"[]"})
    assert r.returncode == 0, r.stdout + r.stderr                       # ohne Schlüssel: Zeitraum ohne Abschluss
    r = subprocess.run([*tool, str(q), "--schluessel", str(pem)], capture_output=True, text=True)
    assert r.returncode == 1 and "keine Tagesabschlüsse" in r.stderr, r.stdout + r.stderr
    r = subprocess.run([*tool, str(q), "--abschluesse", "1-1"], capture_output=True, text=True)
    assert r.returncode == 1 and "fehlt im Paket: 1" in r.stderr, r.stdout + r.stderr
    good = tmp_path / "good.zip"
    good.write_bytes(data)
    r = subprocess.run([*tool, str(good), "--schluessel", str(pem), "--abschluesse", "1"], capture_output=True, text=True)
    assert r.returncode == 0 and "alle vorhanden" in r.stdout, r.stdout + r.stderr


def test_fingerprint_sees_swapped_payments(client, shop):  # noqa: F811
    """Zwei Zahlarten gleichzeitig getauscht (cash/card -> invoice/cash): der Fingerabdruck ändert sich trotzdem."""
    from app import ledger
    from app.core import rt
    a, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="cash")
    b, _ = _order(client, [{"product_id": shop["Mineral"], "qty": 1}], payment="card")
    before = rt.store.scalar(f"SELECT {ledger.FINGERPRINT_SQL}")
    rt.store.execute("UPDATE orders SET payment='invoice' WHERE id=?", (a,))
    rt.store.execute("UPDATE orders SET payment='cash' WHERE id=?", (b,))
    assert rt.store.scalar(f"SELECT {ledger.FINGERPRINT_SQL}") != before


def test_pi_check_uses_own_signing_start(client, shop):  # noqa: F811
    """Archiv-Prüfung auf dem Pi: alle Signaturen entfernt und «signiert ab» in der Datei hochgesetzt -> falsch, weil
    der Pi seinen eigenen Beginn der Signaturen kennt."""
    import hashlib
    import json

    from app import backup, saison
    _close(client, shop, 1)
    _close(client, shop, 2)
    pw = "Saison-Passwort-2026!"
    client.post("/api/admin/season/archive", auth=AUTH, json={"password": pw})
    members = backup.unpack(client.get("/api/admin/season/archive", auth=AUTH).content, pw)
    assert saison.verify(members)["ok"] is True
    cl = json.loads(members["abschluesse.json"])
    members["abschluesse.json"] = json.dumps([{**c, "sig": None} for c in cl]).encode()
    info = json.loads(members["archiv.json"])
    info["sign"] = {**info["sign"], "before": None, "from": 999}
    info["files"]["abschluesse.json"] = hashlib.sha256(members["abschluesse.json"]).hexdigest()
    members["archiv.json"] = json.dumps(info).encode()
    r = saison.verify(members)
    assert r["ok"] is False and r["signatures"]["bad"] == 2, r
    # ohne eigenen Beginn (wie nach der Übergabe): nicht «in Ordnung ohne Signatur», sondern «nicht prüfbar»
    from app import ledger_base as lb
    from app.core import rt
    rt.store.execute("DELETE FROM settings WHERE key=?", (lb.SIGN_FROM,))
    r = saison.verify(members)
    assert r["signatures"]["unverified"] == 2 and r["signatures"]["none"] == 0, r
    client.delete("/api/admin/season/archive", auth=AUTH)              # offenes Archiv nicht liegen lassen
