"""Review 2026-12, Gruppe Server (NIEDRIG): R6, R12, R13, R50, R62, R63 und zwei Nachträge zu R72/R74."""
from __future__ import annotations

import asyncio
import datetime as dt
import gc

from tests.test_api import AUTH
from tests.test_kds import _printers
from tests.test_ledger import _order, shop  # noqa: F401 – Fixture


def _login(client) -> str:
    from app import core
    core.login_throttle.clear()
    return client.post("/api/admin/login", json={"password": "geheim"}).json()["token"]


def test_cloudflare_rejected_before_login(client):
    """R6: Über Cloudflare kommt nichts an FestPOS heran – auch nicht bis zur Anmeldung (sonst gälte der Tunnel als
    lokal und 401/403 verrieten ein richtiges Passwort)."""
    for hdr in ({"cf-ray": "abc"}, {"cf-connecting-ip": "203.0.113.5"}):
        assert client.get("/api/admin/settings", headers=hdr).status_code == 403
        assert client.get("/api/admin/settings", auth=AUTH, headers=hdr).status_code == 403
        r = client.post("/api/admin/login", headers=hdr, json={"password": "geheim"})
        assert r.status_code == 403 and "token" not in r.text
    assert client.get("/api/admin/settings", auth=AUTH).status_code == 200


def test_kds_item_undo_only_own_station(client, shop):  # noqa: F811
    """R12: «Wieder offen» an einer Station löscht nicht das Häkchen einer anderen Station (Position inzwischen
    umgeleitet: das Häkchen stammt von der früheren Station)."""
    from app import core
    kitchen, bar = _printers(client)["Küche"], _printers(client)["Getränkeausgabe"]
    _order(client, [{"product_id": shop["Bratwurst"], "qty": 1}])
    item = client.get(f"/api/kds?station={kitchen}", auth=AUTH).json()["tickets"][0]["items"][0]["id"]
    core.rt.store.execute("INSERT INTO kds_item_done(item_id, station_id, done_at, by_who) VALUES (?,?,?,?)",
                          (item, bar, "2026-12-01T12:00:00", "Bar"))
    assert client.post("/api/kds/item", auth=AUTH, json={"item_id": item, "station": kitchen, "ok": False}).status_code == 200
    rows = core.rt.store.query("SELECT station_id FROM kds_item_done WHERE item_id=?", (item,))
    assert [r["station_id"] for r in rows] == [bar]


def test_emergency_local_ok_fails_closed():
    """R13: Eine unlesbare Adresse gilt nicht als lokal; nur «kein Client» (Testclient) ausdrücklich."""
    from app import emergency
    assert emergency.local_ok(None) and emergency.local_ok("testclient")
    for bad in ("nonsense", "999.1.1.1", "192.168.1.5;rm"):
        assert emergency.local_ok(bad) is False, bad


def test_spawn_keeps_task_until_done():
    """R50: Hintergrundaufgaben bleiben festgehalten, bis sie fertig sind (asyncio hält sie nur schwach)."""
    from app import core
    seen = []

    async def job():
        await asyncio.sleep(0.05)
        seen.append(1)

    async def main():
        task = core.spawn(job(), "r50")
        assert task in core._spawned
        del task
        gc.collect()
        await asyncio.sleep(0.2)

    asyncio.run(main())
    assert seen == [1] and not any(t.get_name() == "r50" for t in core._spawned)


def test_logout_ends_only_this_login(client):
    """R62: «Abmelden» sperrt das Token auf dem Server – auch eine Kopie und jedes verlängerte Token derselben
    Anmeldung. Andere Anmeldungen desselben Kontos bleiben."""
    from app import core
    a, b = _login(client), _login(client)
    ha, hb = {"Authorization": f"Bearer {a}"}, {"Authorization": f"Bearer {b}"}
    sid = core.session_id(a)
    refreshed = core.refresh_session(a, core.session_user(a)[1])["token"]
    assert core.session_id(refreshed) == sid
    assert client.get("/api/admin/settings", headers=ha).status_code == 200
    assert client.post("/api/admin/me/logout", headers=ha).status_code == 200
    for tok in (a, refreshed):
        assert client.get("/api/admin/settings", headers={"Authorization": f"Bearer {tok}"}).status_code == 401
    assert client.get("/api/admin/settings", headers=hb).status_code == 200
    # Eintrag versteckt, abgelaufene werden beim nächsten Abmelden aufgeräumt
    assert not any(k.startswith("logout.") for k in client.get("/api/admin/settings", auth=AUTH).json())
    core.rt.store.execute("INSERT INTO settings(key, value) VALUES ('logout.alt', '1')")
    import time
    from app import users
    now = int(time.time())
    for key, age in (("knapp", 3600), ("tage", 20 * 86400), ("weg", users.LOGOUT_KEEP_S + 60)):
        core.rt.store.execute("INSERT INTO settings(key, value) VALUES (?, ?)", (f"logout.{key}", str(now - age)))
    assert client.post("/api/admin/me/logout", headers=hb).status_code == 200
    keys = {r["key"] for r in core.rt.store.query("SELECT key FROM settings WHERE key LIKE 'logout.%'")}
    # Spielraum für Uhren: auch ein seit 20 Tagen abgelaufener Eintrag bleibt (ein Pi mit nachgehender Uhr)
    assert keys == {f"logout.{sid}", f"logout.{core.session_id(b)}", "logout.knapp", "logout.tage"}
    assert client.post("/api/admin/me/logout", auth=AUTH).status_code == 200        # Basic Auth: nichts zu sperren


def test_monitor_tick_runs_every_step(monkeypatch):
    """R63: Scheitert ein Schritt des Monitor-Takts, laufen die übrigen trotzdem (auch der Netz-Umzug). Ohne App:
    jeder Schritt ist ersetzt, die ersten beiden scheitern."""
    from app import main
    ran = []

    def boom():
        raise RuntimeError("weg")
    steps = [(main.system_mod, "tick"), (main.devices, "learn_macs"), (main.mac_change, "tick"),
             (main.dhcp_mod, "sync"), (main.dhcp_mod, "gateway_sync"), (main.printer_net, "sync"),
             (main.time_admin, "tick"), (main.fully_apk, "sync_tick"), (main, "_payrexx_tick"), (main, "_keep_tick"),
             (main, "_tunnel_tick"), (main, "_secrets_tick"), (main.fully, "share_expire"), (main.umzug_mod, "tick"),
             (main.gateway_mod, "tick")]
    for i, (mod, name) in enumerate(steps):
        monkeypatch.setattr(mod, name, boom if i < 2 else (lambda n=name, m=mod: ran.append(f"{m.__name__}.{n}")))
    main._tick()
    assert len(ran) == len(steps) - 2 and ran[-2:] == ["app.umzug.tick", "app.gateway.tick"]


def test_renamed_phone_keeps_reserved_ip(client, monkeypatch):
    """Nachtrag R74: Ein Handy umbenennen, dessen (unveränderte) IP inzwischen ein Drucker hat, sperrt das Speichern
    der ganzen Liste nicht. Ein neues Handy mit dieser IP bleibt abgewiesen."""
    import json
    from app import core
    assert client.put("/api/admin/devices/phone", auth=AUTH,
                      json={"name": "XCover", "ip": "192.168.50.101", "active": True}).status_code == 200
    core.rt.store.execute("INSERT INTO printers(name, host) VALUES (?,?)", ("Bar", "192.168.50.101"))
    devs = json.loads(client.get("/api/admin/settings", auth=AUTH).json()["monitor_devices"])
    for d in devs:
        if d.get("kind") == "phone" and d.get("ip") == "192.168.50.101":
            d["name"] = "XCover Kasse"
    r = client.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": devs})
    assert r.status_code == 200, r.text
    more = devs + [{"name": "XCover 9", "kind": "phone", "ip": "192.168.50.101", "active": True}]
    assert client.put("/api/admin/settings", auth=AUTH, json={"monitor_devices": more}).status_code == 409


def test_device_cert_valid_from_ca_start(tmp_path):
    """Nachtrag R72: Ein Gerätezertifikat gilt ab Beginn der CA – lief die Uhr beim Ausstellen vor, nimmt der Pi es
    nach dem Zurückstellen trotzdem an."""
    from cryptography import x509
    from cryptography.hazmat.primitives.serialization import pkcs12
    from app import certs
    ca_cert, ca_key = certs.make_ca("Test-CA") if hasattr(certs, "make_ca") else _ca()
    p12, pw, _serial, _until = certs.issue(ca_cert, ca_key, "XCover")
    cert = pkcs12.load_key_and_certificates(p12, pw.encode())[1]
    assert isinstance(cert, x509.Certificate)
    assert cert.not_valid_before_utc <= ca_cert.not_valid_before_utc
    assert cert.not_valid_after_utc > dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)


def _ca():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test-CA")])
    start = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=30)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(start)
            .not_valid_after(start + dt.timedelta(days=3650))
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .sign(key, hashes.SHA256()))
    return cert, key
