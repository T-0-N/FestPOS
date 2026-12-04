"""Arbeitsspeicher pro Pi: tiefster freier Wert seit dem Start, Warnung bei Bildschirm am Pi mit weniger als 4 GB,
Swap nur als zram (deploy/festpos-swap.conf) und Reihenfolge beim Beenden, wenn der Speicher knapp wird."""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from tests.test_api import AUTH

ROOT = Path(__file__).resolve().parent.parent
GB = 1024 ** 3


def _meminfo(monkeypatch, total: int, free: int) -> None:
    from app import system
    real = system._read

    def read(path: str) -> str:
        if path == "/proc/meminfo":
            return f"MemTotal: {total // 1024} kB\nMemFree: 1 kB\nMemAvailable: {free // 1024} kB\n"
        return real(path)
    monkeypatch.setattr(system, "_read", read)
    # nie die zwischengespeicherte Meldung des Monitors (bis 30 s alt, evtl. noch mit dem Speicher des Testrechners)
    monkeypatch.setattr(system, "live_info", lambda: (system.local_info(), time.time()))


def test_lowest_free_ram_is_kept_in_memory(client, monkeypatch):
    from app import system
    monkeypatch.setattr(system, "_ram_low", {})
    _meminfo(monkeypatch, 2 * GB, int(1.8 * GB))
    first = system.local_info()
    assert first["ram_low"] == first["ram_free"] and first["ram_low_at"] > 0
    _meminfo(monkeypatch, 2 * GB, int(1.1 * GB))
    assert system.local_info()["ram_low"] == int(1.1 * GB) // 1024 * 1024
    _meminfo(monkeypatch, 2 * GB, int(1.9 * GB))
    info = system.local_info()
    assert info["ram_low"] == int(1.1 * GB) // 1024 * 1024 and info["ram_free"] > info["ram_low"]
    # nur live: kein Schreibzugriff, wenn sich nur der Tiefstwert ändert (T9)
    assert "ram_low" not in system.durable(info) and "ram_low_at" not in system.durable(info)


def _set(client, key: str, value: dict) -> None:
    from app import core
    core.rt.store.execute("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                          (key, json.dumps(value)))


def _node(client) -> dict:
    r = client.get("/api/admin/system", auth=AUTH)
    assert r.status_code == 200
    return r.json()["nodes"][0]


def test_screen_on_small_pi_warns(client, monkeypatch):
    from app import core
    node = core.Config.node
    _meminfo(monkeypatch, 2 * GB, int(1.5 * GB))
    assert _node(client)["screen_ram_low"] is False            # kein Bildschirm: Pi mit 2 GB genügt
    d = client.get("/api/admin/display", auth=AUTH).json()["nodes"][0]
    assert d["ram_small"] is True                               # Hinweis schon beim Einrichten

    _set(client, f"display_status.{node}", {"connectors": ["HDMI-A-1"], "seen": 1})   # angeschlossen
    assert _node(client)["screen_ram_low"] is True
    _set(client, f"display_status.{node}", {"connectors": [], "seen": 1})
    assert _node(client)["screen_ram_low"] is False
    _set(client, f"display_cfg.{node}", {"type": "hdmi"})                              # eingerichtet
    assert _node(client)["screen_ram_low"] is True
    _set(client, f"display_cfg.{node}", {"type": "none"})
    assert _node(client)["screen_ram_low"] is False


def test_screen_on_big_pi_no_warning(client, monkeypatch):
    from app import core
    _meminfo(monkeypatch, int(3.9 * GB), int(3 * GB))         # Pi mit 4 GB meldet etwas weniger
    _set(client, f"display_cfg.{core.Config.node}", {"type": "hdmi"})
    assert _node(client)["screen_ram_low"] is False
    assert client.get("/api/admin/display", auth=AUTH).json()["nodes"][0]["ram_small"] is False


def test_swap_only_zram_and_installed(tmp_path):
    conf = (ROOT / "deploy" / "festpos-swap.conf").read_text(encoding="utf-8")
    lines = [x.strip() for x in conf.splitlines() if x.strip() and not x.startswith("#")]
    assert lines == ["[Main]", "Mechanism=zram"]             # nie «zram+file» oder «swapfile» (SD-Karte)
    r = tmp_path / "root"
    script = f'set -e; FESTPOS_TEST_ROOT={r}; . {ROOT}/deploy/install-lib.sh; festpos_install_system {ROOT}; festpos_system_files {ROOT}'
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    target = r / "etc/rpi/swap.conf.d/80-festpos.conf"
    assert target.read_text(encoding="utf-8") == conf
    assert str(target) in out.stdout.splitlines()             # mitgesichert: «Zurück» nimmt sie wieder weg


def test_oom_order_protects_database_and_till():
    def score(unit: str) -> int:
        for line in (ROOT / "deploy" / "systemd" / unit).read_text(encoding="utf-8").splitlines():
            if line.startswith("OOMScoreAdjust="):
                return int(line.split("=", 1)[1])
        return 0
    kiosk = next(int(x.split("=", 1)[1]) for x in (ROOT / "deploy" / "festpos-kiosk.sh").read_text(encoding="utf-8").splitlines()
                 if x.startswith("OOMScoreAdjust="))
    assert score("rqlited.service") < score("festpos.service") < 0
    assert score("festpos-gast.service") > 0 and score("festpos-tunnel.service") > 0 and kiosk > 0
