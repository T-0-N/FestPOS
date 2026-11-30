"""Sicherheitsupdates des Betriebssystems (T-0-N/FestPOS#5): holen in der CI (tools/os_updates.py), einspielen auf dem
Pi ohne Internet (deploy/festpos-os-update), Stand in der Verwaltung. apt, dpkg und dpkg-deb sind nachgebildet."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import pytest

from tests.test_api import AUTH

ROOT = Path(__file__).resolve().parent.parent
HELPER = ROOT / "deploy" / "festpos-os-update"

FAKE_APT_CI = r'''#!/usr/bin/env python3
import os, re, sys
from pathlib import Path
conf = Path(os.environ["APT_CONFIG"]).read_text()
root = Path(re.search(r'^Dir "([^"]+)/";', conf, re.M).group(1))
args = sys.argv[1:]
log = Path(os.environ["FAKE_LOG"]); log.write_text(log.read_text() + " ".join(args) + "\n" if log.exists() else " ".join(args) + "\n")
if args == ["update", "--error-on=any"]:
    sys.exit(int(os.environ.get("FAKE_UPDATE_RC", "0")))
if args[:2] == ["-s", "dist-upgrade"]:
    print("Reading package lists...")
    print("Inst libc6 [2.36-9+deb12u7] (2.36-9+deb12u7 Debian:12/stable [arm64])")   # Scheinupdate: gleiche Version
    print(f"Inst openssl [{os.environ.get('FAKE_BEFORE', '3.0.11-1~deb12u2')}] (3.0.15-1~deb12u1 Debian-Security:12/stable-security [arm64]) []")
    print("Inst linux-image-6.6.62+rpt-rpi-2712 (1:6.6.62-1+rpt1 Raspberry Pi:stable [arm64])")
    print("Conf openssl (3.0.15-1~deb12u1 Debian-Security:12/stable-security [arm64])")
    sys.exit(0)
if args[:2] == ["-s", "install"]:
    # gezielt: was neuer ist, dazu neu Nötiges (Kernel, EXTRA) und ein Scheineintrag gleicher Version (wie bei apt)
    print(f"Inst openssl [{os.environ.get('FAKE_BEFORE', '3.0.11-1~deb12u2')}] (3.0.15-1~deb12u1 Debian-Security:12/stable-security [arm64]) []")
    print("Inst linux-image-6.6.62+rpt-rpi-2712 (1:6.6.62-1+rpt1 Raspberry Pi:stable [arm64])")
    print("Inst cryptsetup-bin (2:2.6.1-4~deb12u2 Debian:12/stable [arm64])")
    print("Inst tzdata [2024a-0+deb12u1] (2024a-0+deb12u1 Debian:12/stable [all])")
    if os.environ.get("FAKE_D"):                       # openssl braucht libd 2.0: Update, wer sie hat, sonst neu
        have = "Package: libd\n" in (root / "var/lib/dpkg/status").read_text()
        print(f"Inst libd {'[1.0] ' if have else ''}(2.0 Debian:12/stable [arm64])")
    sys.exit(0)
if "--download-only" in args:
    a = root / "var/cache/apt/archives"
    (a / "openssl_3.0.15-1~deb12u1_arm64.deb").write_bytes(b"deb openssl")
    if not os.environ.get("FAKE_MISSING"):
        (a / "linux-image-6.6.62+rpt-rpi-2712_1%3a6.6.62-1+rpt1_arm64.deb").write_bytes(b"deb kernel")
    (a / "cryptsetup-bin_2%3a2.6.1-4~deb12u2_arm64.deb").write_bytes(b"deb cryptsetup")
    (a / "fremd_1.0_arm64.deb").write_bytes(b"nicht im Plan")
    if "libd=2.0" in args:
        (a / "libd_2.0_arm64.deb").write_bytes(b"deb libd")
    sys.exit(0)
sys.exit(3)
'''
FAKE_DPKG_DEB = r'''#!/usr/bin/env python3
import sys
from urllib.parse import unquote
name, ver, arch = unquote(sys.argv[2].rsplit("/", 1)[-1][:-4]).split("_")
print(f"Package: {name}\nVersion: {ver}\nArchitecture: {arch}")
'''


def _exe(path: Path, text: str) -> str:
    path.write_text(text)
    path.chmod(0o755)
    return str(path)


# ------------------------------------------------------------------ CI: holen
def test_ci_collects_exactly_what_apt_plans(tmp_path):
    pk = tmp_path / "pakete.txt"
    pk.write_text("openssl\t3.0.11-1~deb12u2\tarm64\nlibc6\t2.36-9+deb12u7\tarm64\ntzdata\t2024a-0+deb12u1\tall\n"
                  "base-files\t12.4+deb12u8\tarm64\n")                       # Debian-Version: aus base-files
    env = {**os.environ, "FESTPOS_APT_GET": _exe(tmp_path / "apt-get", FAKE_APT_CI),
           "FESTPOS_DPKG_DEB": _exe(tmp_path / "dpkg-deb", FAKE_DPKG_DEB), "FAKE_LOG": str(tmp_path / "log")}
    ziel = tmp_path / "os"
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "os_updates.py"), "--pakete", str(pk), "--ziel", str(ziel),
                        "--debian-keyring", "/k/debian.gpg", "--rpi-keyring", "/k/rpi.gpg"], env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    items = {i["name"]: i for i in json.loads((ziel / "liste.json").read_text())}
    assert set(items) == {"openssl", "linux-image-6.6.62+rpt-rpi-2712", "cryptsetup-bin"}     # «fremd» nicht
    assert items["cryptsetup-bin"]["new"] and items["cryptsetup-bin"]["version"] == "2:2.6.1-4~deb12u2"  # neu nötig (#3)
    o, k = items["openssl"], items["linux-image-6.6.62+rpt-rpi-2712"]
    assert o["before"] == "3.0.11-1~deb12u2" and not o["new"] and not o["kernel"]
    assert k["new"] and k["kernel"] and k["version"] == "1:6.6.62-1+rpt1"
    assert hashlib.sha256((ziel / o["file"]).read_bytes()).hexdigest() == o["sha256"]
    stand = json.loads((ziel / "stand.json").read_text())
    assert stand["count"] == 3 and stand["kernel"] and stand["suite"] == "bookworm"
    log = (tmp_path / "log").read_text()
    assert ("update --error-on=any\n-s dist-upgrade\n"
            "-s install --no-install-recommends openssl=3.0.15-1~deb12u1 cryptsetup-bin\n") in log   # nur echt Neueres
    assert ("--download-only -y install --no-install-recommends openssl=3.0.15-1~deb12u1 "
            "linux-image-6.6.62+rpt-rpi-2712=1:6.6.62-1+rpt1 cryptsetup-bin=2:2.6.1-4~deb12u2") in log
    assert "libc6=" not in log and "tzdata=" not in log                                   # gleiche Version: nie


def test_ci_sandbox_sources_and_status(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import os_updates
    conf = os_updates.sandbox(tmp_path, [("openssl", "3.0", "arm64"), ("tzdata", "1", "all")], "/k/d.gpg", "/k/r.gpg",
                              "trixie")
    src = (tmp_path / "etc/apt/sources.list").read_text()
    assert "signed-by=/k/d.gpg] http://security.debian.org/debian-security trixie-security" in src
    assert "signed-by=/k/r.gpg] http://archive.raspberrypi.com/debian trixie main" in src
    assert "[arch=arm64 " in src and "trixie-updates" in src and "bookworm" not in src
    status = (tmp_path / "var/lib/dpkg/status").read_text()
    assert "Package: openssl\nStatus: install ok installed" in status and "Architecture: all" in status
    assert 'APT::Architecture "arm64"' in conf.read_text() and 'AllowInsecureRepositories "false"' in conf.read_text()


def test_ci_fails_when_a_planned_package_is_missing(tmp_path):
    pk = tmp_path / "pakete.txt"
    pk.write_text("openssl\t3.0.11-1~deb12u2\tarm64\n")
    env = {**os.environ, "FESTPOS_APT_GET": _exe(tmp_path / "apt-get", FAKE_APT_CI), "FAKE_MISSING": "1",
           "FESTPOS_DPKG_DEB": _exe(tmp_path / "dpkg-deb", FAKE_DPKG_DEB), "FAKE_LOG": str(tmp_path / "log")}
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "os_updates.py"), "--pakete", str(pk), "--ziel",
                        str(tmp_path / "os"), "--rpi-keyring", "/k/r.gpg"], env=env, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode and "nicht alle Pakete" in r.stderr + r.stdout


def test_build_zip_carries_os_updates(tmp_path, monkeypatch):
    import tools.build_zip as bz
    src = tmp_path / "projekt"
    (src / "deploy").mkdir(parents=True)
    (src / "deploy" / "update.sh").write_bytes(b"#!/bin/bash\n")
    (src / "VERSION").write_text("99.0.5\n")
    osdir = tmp_path / "os"
    (osdir / "debs").mkdir(parents=True)
    (osdir / "debs" / "a_1_arm64.deb").write_bytes(b"x")
    (osdir / "liste.json").write_text("[]")
    monkeypatch.setattr(bz, "ROOT", src)
    monkeypatch.setattr(sys, "argv", ["build_zip.py", str(tmp_path / "out.zip"), "--os-updates", str(osdir)])
    bz.main()
    names = zipfile.ZipFile(tmp_path / "out.zip").namelist()
    assert "festpos/os-updates/debs/a_1_arm64.deb" in names and "festpos/os-updates/liste.json" in names


# ------------------------------------------------------------------ Pi: einspielen
FAKE_DPKG = r'''#!/usr/bin/env python3
import os, sys
from pathlib import Path
d = Path(os.environ["FAKE_DIR"]); a = sys.argv[1:]
(d / "log").open("a").write("dpkg " + " ".join(a) + "\n")
if a[:1] == ["--compare-versions"]:
    key = lambda v: [int(x) if x.isdigit() else x for x in v.replace("~", ".").replace("-", ".").split(".")]
    ok = {"gt": key(a[1]) > key(a[3]), "ge": key(a[1]) >= key(a[3])}[a[2]]
    sys.exit(0 if ok else 1)
if a == ["--audit"]:
    f = d / "audit"
    print(f.read_text() if f.exists() else "")
    sys.exit(0)
if a == ["--configure", "-a"]:
    (d / "audit").unlink(missing_ok=True)
sys.exit(0)
'''
FAKE_DPKG_QUERY = r'''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
d = Path(os.environ["FAKE_DIR"])
if "${Priority}" in sys.argv:                          # Priorität: aus prio.json, sonst optional
    prio = json.loads((d / "prio.json").read_text()) if (d / "prio.json").exists() else {}
    print(prio.get(sys.argv[-1], "optional"), end="")
    sys.exit(0)
inst = json.loads((d / "installed.json").read_text())
v = inst.get(sys.argv[-1].split(":")[0])
if v is None:
    sys.exit(1)
print(f"install ok installed\t{v}", end="")
'''
FAKE_SYSTEMCTL = r'''#!/usr/bin/env python3
import os, sys
from pathlib import Path
f = Path(os.environ["FAKE_DIR"]) / "active"
sys.exit(0 if sys.argv[-1] in (f.read_text().split() if f.exists() else []) else 3)
'''
FAKE_APT_PI = r'''#!/usr/bin/env python3
import os, sys
from pathlib import Path
d = Path(os.environ["FAKE_DIR"])
(d / "log").open("a").write("apt-get " + " ".join(sys.argv[1:]) + "\n")
if "-s" in sys.argv:                                   # nur durchrechnen: was apt entfernen würde (sim-remove)
    for n in ((d / "sim-remove").read_text().split() if (d / "sim-remove").exists() else []):
        print(f"Remv {n} [1.0]")
    print("Inst openssl [3.0.11] (3.0.15 local-deb [arm64])")
    sys.exit(0)
if "-f" not in sys.argv and ("install" in sys.argv or "dist-upgrade" in sys.argv) and (d / "apt-kills").exists():
    act = (d / "active").read_text().split()           # danach läuft ein Dienst nicht mehr
    (d / "active").write_text(" ".join(u for u in act if u != (d / "apt-kills").read_text().strip()))
if "--no-download" in sys.argv and any(a.endswith(".deb") for a in sys.argv):    # wie das echte apt
    print("E: Internal Error, Pathname to install is not absolute 'x.deb'", file=sys.stderr)
    sys.exit(100)
if "install" in sys.argv and "-f" not in sys.argv and (d / "apt-refuse").exists():
    names = (d / "apt-refuse").read_text().split()
    if names:                                          # wie apt (LC_ALL=C): erst die Liste, dann der Fehler
        print("The following packages will be REMOVED:\n  " + "* ".join(names) + "*\nThe following packages will be upgraded:\n  openssl")
    print("E: Packages need to be removed but remove is disabled.", file=sys.stderr)
    sys.exit(100)
if "install" in sys.argv and "-f" not in sys.argv and (d / "apt-fail").exists():
    # mitten im Einspielen abgebrochen: die ersten n Dateien sind entpackt (dpkg-query sieht die neue Version)
    import json
    debs = [a.rsplit("/", 1)[-1][:-4].split("_") for a in sys.argv if a.endswith(".deb")]
    n = int((d / "apt-fail").read_text() or 0) or len(debs)
    inst = json.loads((d / "installed.json").read_text())
    inst.update({name: ver for name, ver, _ in debs[:n]})
    (d / "installed.json").write_text(json.dumps(inst))
    (d / "audit").write_text("halb konfiguriert")
    print("E: Sub-process /usr/bin/dpkg returned an error code (1)", file=sys.stderr)
    sys.exit(100)
if "-f" in sys.argv and (d / "apt-f-fail").exists():
    sys.exit(100)
if "upgrade" in sys.argv or "dist-upgrade" in sys.argv:
    held = (d / "kept").read_text() if (d / "kept").exists() else ""
    if held:
        print("The following packages have been kept back:\n  " + held + "\n")
    print(f"1 upgraded, 0 newly installed, 0 to remove and {len(held.split())} not upgraded.")
sys.exit(0)
'''


@pytest.fixture
def pi(tmp_path):
    d = tmp_path / "fake"
    d.mkdir()
    (d / "installed.json").write_text(json.dumps({"openssl": "3.0.11", "curl": "7.88.1-10+deb12u8", "zsh": "5.9"}))
    pkg = tmp_path / "os-updates"
    (pkg / "debs").mkdir(parents=True)
    items = []
    for name, ver, new in (("openssl", "3.0.15", False), ("curl", "7.88.1-10+deb12u8", False),
                           ("vim", "9.0.1", False), ("linux-image-6.6.62", "1.0", True)):
        f = pkg / "debs" / f"{name}_{ver}_arm64.deb"
        f.write_bytes(f"deb {name}".encode())
        items.append({"name": name, "version": ver, "arch": "arm64", "file": f"debs/{f.name}",
                      "sha256": hashlib.sha256(f.read_bytes()).hexdigest(), "new": new})
    (pkg / "liste.json").write_text(json.dumps(items))
    (pkg / "stand.json").write_text(json.dumps({"date": "2026-11-20", "count": 4, "suite": "trixie"}))
    r = tmp_path / "root"
    (r / "etc").mkdir(parents=True)
    (r / "etc/os-release").write_text('PRETTY_NAME="Debian GNU/Linux 13 (trixie)"\nVERSION_CODENAME=trixie\n')
    env = {**os.environ, "FESTPOS_TEST_ROOT": str(r), "FAKE_DIR": str(d), "FESTPOS_DPKG": _exe(d / "dpkg", FAKE_DPKG),
           "FESTPOS_DPKG_QUERY": _exe(d / "dpkg-query", FAKE_DPKG_QUERY), "FESTPOS_APT_GET": _exe(d / "apt-get", FAKE_APT_PI),
           "FESTPOS_SYSTEMCTL": _exe(d / "systemctl", FAKE_SYSTEMCTL), "FESTPOS_OS_SERVICE_WAIT": "1"}
    (d / "active").write_text("NetworkManager ssh festpos")

    def run(*args):
        p = subprocess.run([sys.executable, str(HELPER), *args], env=env, capture_output=True, text=True, timeout=60)
        stand = json.loads((r / "var/lib/festpos-os/stand.json").read_text()) if (r / "var/lib/festpos-os/stand.json").exists() else {}
        log = (d / "log").read_text() if (d / "log").exists() else ""
        return p, stand, log
    return {"run": run, "pkg": pkg, "fake": d, "root": r}


def test_pi_installs_only_older_installed_and_new(pi):
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 0, p.stdout + p.stderr
    inst = [ln for ln in log.splitlines() if ln.startswith("apt-get install")]
    assert len(inst) == 1 and "--no-download" not in inst[0] and "--force-confold" in inst[0]
    assert "--no-remove" in inst[0] and "Dir::Etc::SourceList=" in inst[0]          # nur die Dateien, nie entfernen
    src = inst[0].split("Dir::Etc::SourceList=")[1].split()[0]
    assert Path(src).read_text() == "" and str(pi["root"]) in src
    assert "openssl_3.0.15" in inst[0] and "linux-image" in inst[0]                   # älter installiert / neu nötig
    assert "curl_" not in inst[0] and "vim_" not in inst[0]                            # gleich / nicht installiert
    assert stand["result"] == "ok" and stand["date"] == "2026-11-20" and stand["installed"] == 2 and stand["kernel_new"]


def test_pi_refuses_bad_checksum_and_repairs_after_apt_error(pi):
    start = (pi["fake"] / "installed.json").read_text()
    deb = next((pi["pkg"] / "debs").glob("openssl_*"))
    deb.write_bytes(b"veraendert")
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 1 and stand["result"] == "failed" and stand["error"] == "sha256" and "apt-get install" not in log
    deb.write_bytes(b"deb openssl")
    (pi["fake"] / "apt-fail").write_text("")                       # mittendrin abgebrochen, alles entpackt
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 1 and stand["result"] == "repaired" and "dpkg --configure -a" in log and "apt-get -f install" in log
    assert all("--no-remove" in ln for ln in log.splitlines()                  # Reparatur entfernt nichts
               if ln.startswith("apt-get") and not ln.startswith("apt-get -s "))   # (-s: nur durchgerechnet)
    (pi["fake"] / "installed.json").write_text(start)
    (pi["fake"] / "apt-refuse").write_text("")                     # apt lehnt ab, nichts angefangen: fehlgeschlagen
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 1 and stand["result"] == "failed" and "remove is disabled" in stand["error"]
    (pi["fake"] / "apt-refuse").write_text("chromium-l10n chromium-sandbox")   # müsste entfernen: welche
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert stand["result"] == "failed" and stand["error"] == "remove: chromium-l10n chromium-sandbox"
    assert "The following packages will be REMOVED" in p.stdout                  # im Protokoll von update.sh



def test_pi_repaired_only_when_everything_is_installed(pi):
    """Abgebrochen und repariert: «repariert» nur, wenn danach jedes Paket auf dem Stand ist; sonst «fehlgeschlagen»
    mit den offenen. Scheitert die Reparatur selbst (apt -f) oder läuft dpkg --audit nicht: «fehlgeschlagen»."""
    import json as j
    start = (pi["fake"] / "installed.json").read_text()
    (pi["fake"] / "apt-fail").write_text("1")                      # nur das erste Paket entpackt
    p, stand, _ = pi["run"]("--paket", str(pi["pkg"]))
    assert stand["result"] == "failed" and stand["open"] == 1
    (pi["fake"] / "installed.json").write_text(start)
    (pi["fake"] / "apt-fail").write_text("")                       # alle entpackt
    p, stand, _ = pi["run"]("--paket", str(pi["pkg"]))
    assert stand["result"] == "repaired" and stand["open"] == 0
    (pi["fake"] / "installed.json").write_text(start)
    (pi["fake"] / "apt-f-fail").write_text("1")                    # Reparatur mit apt scheitert
    p, stand, _ = pi["run"]("--paket", str(pi["pkg"]))
    assert stand["result"] == "failed"
    (pi["fake"] / "apt-f-fail").unlink()
    (pi["fake"] / "installed.json").write_text(start)
    (pi["fake"] / "apt-fail").write_text("")
    real = (pi["fake"] / "dpkg").read_text()                       # Vergleich scheitert nach dem Abbruch: nicht
    (pi["fake"] / "dpkg").write_text(real.replace('if a[:1] == ["--compare-versions"]:',   # «repariert»
        'if a[:1] == ["--compare-versions"] and a[2] == "ge":\n    sys.exit(2)\nif a[:1] == ["--compare-versions"]:'))
    p, stand, _ = pi["run"]("--paket", str(pi["pkg"]))
    assert stand["result"] == "failed" and stand["open"] == 2
    assert j.loads(start)["openssl"] == "3.0.11"


def test_pi_failed_audit_counts_as_broken(pi, tmp_path):
    dpkg = Path(pi["fake"] / "dpkg")
    dpkg.write_text(dpkg.read_text().replace('if a == ["--audit"]:', 'if a == ["--audit"]:\n    sys.exit(2)'))
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 1 and stand["result"] == "failed" and stand["error"] == "broken"
    assert "apt-get install" not in log


def test_pi_online_kept_back_is_not_ok(pi):
    (pi["fake"] / "kept").write_text("openssl libssl3")
    p, stand, _ = pi["run"]("--online")
    assert p.returncode == 1 and stand["result"] == "failed" and stand["open"] == 2
    assert stand["error"] == "kept back: openssl libssl3"
    (pi["fake"] / "kept").unlink()
    p, stand, _ = pi["run"]("--online")
    assert p.returncode == 0 and stand["result"] == "ok" and stand["open"] == 0


def test_pi_repair_at_boot_and_stand(pi):
    (pi["fake"] / "audit").write_text("Paket openssl ist nur halb konfiguriert")
    p, stand, log = pi["run"]("--reparieren")
    assert p.returncode == 0 and stand["result"] == "repaired" and "dpkg --configure -a" in log
    (pi["root"] / "run").mkdir(parents=True, exist_ok=True)
    (pi["root"] / "run" / "reboot-required").write_text("")
    p, stand, _ = pi["run"]("--stand")
    assert stand["reboot"] is True and stand["kernel"]
    assert pi["run"]("--unsinn")[0].returncode == 2


def test_pi_nothing_to_do(pi):
    (pi["fake"] / "installed.json").write_text(json.dumps({"openssl": "3.0.15"}))
    lst = json.loads((pi["pkg"] / "liste.json").read_text())
    (pi["pkg"] / "liste.json").write_text(json.dumps([i for i in lst if not i["new"]]))
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 0 and "apt-get" not in log and stand["result"] == "ok" and stand["open"] == 0


# ------------------------------------------------------------------ Verwaltung
def test_os_status_in_system_info_and_online_job(client, monkeypatch, tmp_path):
    from app import cards, system
    stand = tmp_path / "stand.json"
    monkeypatch.setattr(system, "OS_STAND", str(stand))
    assert system.os_status() is None                                    # ohne dpkg (Testrechner) und ohne Stand
    stand.write_text(json.dumps({"date": "2026-01-02", "result": "repaired", "error": "x" * 500, "open": 3,
                                 "removed": ["libcamera0.7", 5, "y" * 200]}))
    s = system.os_status()
    assert s["date"] == "2026-01-02" and s["result"] == "repaired" and len(s["error"]) == 300 and s["open"] == 3
    assert s["removed"] == ["libcamera0.7", "y" * 80]                                # nur Namen, gekürzt
    monkeypatch.setattr(system, "OS_STAND", str(tmp_path / "fehlt.json"))
    dpkg = tmp_path / "status"
    dpkg.write_text("x")
    monkeypatch.setattr(system, "DPKG_STATUS", str(dpkg))
    assert system.os_status()["date"] == time.strftime("%Y-%m-%d")                  # ohne Stand: Datum der Paketdatenbank
    jobs = []
    monkeypatch.setattr(cards, "submit", lambda kind, payload=None: jobs.append(kind) or "j")
    assert client.post("/api/admin/os/online", auth=AUTH).json()["started"] and jobs == ["os_online"]
    tok = client.post("/api/admin/login", json={"name": "admin", "password": "geheim"}).json()["token"]
    assert client.post("/api/admin/os/online", headers={"Authorization": f"Bearer {tok}"}).status_code == 428


def test_release_keeps_the_package_list_of_the_image():
    """Der Release-Entwurf behält festpos-pakete.txt: release.cmd übernimmt sie als deploy/os-pakete.txt."""
    wf = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "rm out/festpos-pakete.txt" not in wf and "--os-updates dist/os-updates" in wf


# ------------------------------------------------------------------ Debian-Version (Image = trixie, nie fest im Code)
def test_ci_suite_from_the_image_package_list(tmp_path):
    sys.path.insert(0, str(ROOT / "tools"))
    import os_updates
    assert os_updates.suite_of(os_updates.read_packages(ROOT / "deploy" / "os-pakete.txt")) == "trixie"   # das Image
    assert os_updates.suite_of([("base-files", "12.4+deb12u8", "arm64")]) == "bookworm"
    cfg = tmp_path / "config"
    cfg.write_text("IMG_NAME=festpos\nRELEASE=trixie\n")
    assert os_updates.suite_of([("openssl", "3.5", "arm64")], cfg) == "trixie"                            # Rückfall
    with pytest.raises(SystemExit):
        os_updates.suite_of([("openssl", "3.5", "arm64")], tmp_path / "fehlt")
    pi_gen = (ROOT / "deploy" / "pi-gen" / "config").read_text()
    assert f"RELEASE={os_updates.suite_of(os_updates.read_packages(ROOT / 'deploy' / 'os-pakete.txt'))}" in pi_gen


def test_ci_version_compare_like_dpkg():
    sys.path.insert(0, str(ROOT / "tools"))
    from os_updates import vercmp
    for a, b, want in (("1.0", "1.0", 0), ("1.0-1", "1.0", 1), ("1.0~rc1", "1.0", -1), ("1:1.0", "2.0", 1),
                       ("4.18.6+ds-2", "1:3.24.38-2~deb12u3+rpi1+rpt1", -1), ("3.0.11-1~deb12u2", "3.0.11-1~deb12u3", -1),
                       ("2.41-12+rpt1+deb13u4", "2.41-12+rpt1+deb13u3", 1), ("1.0a", "1.0", 1), ("1.0", "1.0.0", -1)):
        assert vercmp(a, b) == want, (a, b)


def test_ci_refuses_packages_older_than_the_image(tmp_path):
    """Plant apt etwas, das älter ist als im Image (Quellen einer anderen Debian-Version), bricht der Bau ab –
    lieber kein Update als eines, das das System zurücksetzt."""
    pk = tmp_path / "pakete.txt"
    pk.write_text("openssl\t3.0.16-1\tarm64\nbase-files\t13.8+deb13u8\tarm64\n")
    env = {**os.environ, "FESTPOS_APT_GET": _exe(tmp_path / "apt-get", FAKE_APT_CI), "FAKE_BEFORE": "3.0.16-1",
           "FESTPOS_DPKG_DEB": _exe(tmp_path / "dpkg-deb", FAKE_DPKG_DEB), "FAKE_LOG": str(tmp_path / "log")}
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "os_updates.py"), "--pakete", str(pk), "--ziel",
                        str(tmp_path / "os"), "--rpi-keyring", "/k/r.gpg"], env=env, capture_output=True, text=True,
                       timeout=60)
    assert r.returncode and "Älter als im Image" in r.stderr + r.stdout and "openssl 3.0.16-1" in r.stderr + r.stdout


def test_pi_refuses_updates_for_another_debian(pi):
    """Paket für bookworm, Pi hat trixie: nichts einspielen, Stand «Fehler» mit Grund."""
    (pi["pkg"] / "stand.json").write_text(json.dumps({"date": "2026-11-20", "count": 4, "suite": "bookworm"}))
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 1 and stand["result"] == "failed" and stand["error"] == "suite bookworm/trixie"
    assert "apt-get install" not in log


def test_pi_refuses_updates_when_its_debian_is_unknown(pi):
    (pi["root"] / "etc/os-release").unlink()
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 1 and stand["result"] == "failed" and stand["error"] == "suite ?"
    assert "apt-get install" not in log


def test_pi_online_uses_its_own_debian(pi):
    p, stand, _ = pi["run"]("--online")
    assert p.returncode == 0, p.stdout + p.stderr
    lst = (pi["root"] / "etc/festpos/apt-sicherheit.list").read_text()
    assert "trixie-security" in lst and "debian trixie main" in lst and "bookworm" not in lst
    (pi["root"] / "etc/os-release").write_text("PRETTY_NAME=x\n")                  # Version unbekannt: nichts holen
    p, stand, _ = pi["run"]("--online")
    assert p.returncode == 1 and stand["error"] == "suite ?"


def test_ci_counts_from_the_oldest_image(tmp_path, monkeypatch):
    """Mehrere Paketlisten (eine pro Image): gerechnet wird gegen die älteste Version pro Paket, damit auch Pi mit einem
    älteren Image ihre Updates bekommen. Listen einer anderen Debian-Version kommen nicht dazu."""
    sys.path.insert(0, str(ROOT / "tools"))
    import os_updates
    new = tmp_path / "neu.txt"
    new.write_text("base-files\t13.8+deb13u8\tarm64\nlibc6\t2.41-12+rpt1+deb13u4\tarm64\nnur-neu\t1.0\tarm64\n")
    old = tmp_path / "alt.txt"
    old.write_text("base-files\t13.8+deb13u7\tarm64\nlibc6\t2.41-12+rpt1+deb13u3\tarm64\nnur-alt\t2.0\tarm64\n")
    other = tmp_path / "bookworm.txt"
    other.write_text("base-files\t12.4+deb12u8\tarm64\nlibc6\t2.36-9+rpt2+deb12u9\tarm64\n")
    seen = {}

    def fake_collect(lists, ziel, debian_key, rpi_key, suite):
        seen.update(lists=[{n: v for n, v, _ in lst} for lst in lists], suite=suite)
        return {"count": 0, "date": "2026-11-29", "kernel": False}

    monkeypatch.setattr(os_updates, "collect", fake_collect)
    assert os_updates.main(["--pakete", str(new), str(other), str(old), str(new), "--ziel", str(tmp_path / "os"),
                            "--rpi-keyring", "/k/r.gpg"]) == 0
    assert seen["suite"] == "trixie"                                  # bookworm übergangen, doppelte Liste nur einmal
    assert seen["lists"] == [{"base-files": "13.8+deb13u8", "libc6": "2.41-12+rpt1+deb13u4", "nur-neu": "1.0"},
                             {"base-files": "13.8+deb13u7", "libc6": "2.41-12+rpt1+deb13u3", "nur-alt": "2.0"}]


def test_ci_new_for_the_image_that_lacks_it(tmp_path):
    """Braucht ein Update ein Paket, das nur das neue Image hat, ist es «neu» – sonst übersprängen es Pi mit dem alten
    Image, und apt fände beim Einspielen die Abhängigkeit nicht. «vorher» ist die älteste Version."""
    new = tmp_path / "neu.txt"
    new.write_text("openssl\t3.0.11-1~deb12u2\tarm64\nlibd\t1.0\tarm64\n")
    old = tmp_path / "alt.txt"
    old.write_text("openssl\t3.0.11-1~deb12u2\tarm64\n")
    env = {**os.environ, "FESTPOS_APT_GET": _exe(tmp_path / "apt-get", FAKE_APT_CI), "FAKE_D": "1",
           "FESTPOS_DPKG_DEB": _exe(tmp_path / "dpkg-deb", FAKE_DPKG_DEB), "FAKE_LOG": str(tmp_path / "log")}
    ziel = tmp_path / "os"
    r = subprocess.run([sys.executable, str(ROOT / "tools" / "os_updates.py"), "--pakete", str(new), str(old),
                        "--ziel", str(ziel), "--rpi-keyring", "/k/r.gpg", "--suite", "bookworm"], env=env,
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    items = {i["name"]: i for i in json.loads((ziel / "liste.json").read_text())}
    assert items["libd"]["new"] and items["libd"]["before"] == "1.0" and items["libd"]["version"] == "2.0"
    assert not items["openssl"]["new"]
    assert (tmp_path / "log").read_text().count("-s dist-upgrade") == 2            # pro Image einzeln gerechnet


def test_release_uses_all_package_lists():
    wf = (ROOT / ".github" / "workflows" / "release.yml").read_text()
    assert "--pakete deploy/os-pakete.txt $(ls deploy/os-pakete/*.txt" in wf
    newest = (ROOT / "deploy" / "os-pakete.txt").read_bytes()          # release.ps1 legt sie auch pro Tag ab
    assert any(f.read_bytes() == newest for f in (ROOT / "deploy" / "os-pakete").glob("*.txt"))


def test_pi_removes_replaced_packages_but_never_important_ones(pi):
    """Ersetzt das Update ein Paket (libcamera0.7 -> 0.8), darf apt es entfernen – zuerst durchgerechnet. Müsste es
    ein wichtiges entfernen (Netz, SSH …, oder Priority required/important), spielt der Pi nichts ein."""
    (pi["fake"] / "sim-remove").write_text("libcamera0.7 librpicam-app1")
    p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 0, p.stdout + p.stderr
    inst = [ln for ln in log.splitlines() if ln.startswith("apt-get install")]
    assert len(inst) == 1 and "--no-remove" not in inst[0] and "apt-get -s install" in log
    assert stand["result"] == "ok" and stand["removed"] == ["libcamera0.7", "librpicam-app1"]
    for bad, prio in (("network-manager", "optional"), ("openssh-server", "optional"), ("libfoo1", "important")):
        (pi["fake"] / "log").unlink()
        (pi["fake"] / "prio.json").write_text(json.dumps({"libfoo1": prio}))
        (pi["fake"] / "sim-remove").write_text(f"libcamera0.7 {bad}")
        p, stand, log = pi["run"]("--paket", str(pi["pkg"]))
        assert p.returncode == 1 and stand["result"] == "failed" and stand["error"] == f"remove: {bad}", bad
        assert not [ln for ln in log.splitlines() if ln.startswith("apt-get install")]


def test_pi_stops_when_a_service_is_gone_after_the_update(pi):
    """Läuft danach ein wichtiger Dienst nicht mehr, der vorher lief: Ende 3 (update.sh hält den Plan an)."""
    (pi["fake"] / "apt-kills").write_text("NetworkManager")
    p, stand, _ = pi["run"]("--paket", str(pi["pkg"]))
    assert p.returncode == 3 and stand["result"] == "failed" and stand["error"] == "services: NetworkManager"



@pytest.mark.parametrize("rc, stops", [(0, False), (1, False), (3, True)])
def test_update_sh_stops_the_plan_only_when_services_are_gone(tmp_path, rc, stops):
    """Schritt 6 von update.sh: Ende 3 des Helfers -> FEHLER, update.sh endet mit 1 (der Plan hält an);
    andere Fehler -> nur WARNUNG, FestPOS läuft weiter."""
    sh = (ROOT / "deploy" / "update.sh").read_text()
    step = sh[sh.index("# 6. Sicherheitsupdates"):sh.index('[ -n "$NODE_GEAENDERT" ]')]
    (tmp_path / "os-updates").mkdir()
    _exe(tmp_path / "festpos-os-update", f"#!/bin/sh\nexit {rc}\n")
    script = tmp_path / "schritt6.sh"
    script.write_text(f"set -eu\nSRC={tmp_path}\nSBIN={tmp_path}\n{step}\necho WEITER\n")
    p = subprocess.run(["bash", str(script)], capture_output=True, text=True, timeout=30)
    assert (p.returncode == 1 and "FEHLER" in p.stdout and "WEITER" not in p.stdout) if stops else \
        (p.returncode == 0 and "WEITER" in p.stdout and ("WARNUNG" in p.stdout) == (rc == 1)), p.stdout + p.stderr


def test_pi_online_replaces_packages_with_dist_upgrade(pi):
    (pi["fake"] / "sim-remove").write_text("libcamera0.7")
    p, stand, log = pi["run"]("--online")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "-s dist-upgrade" in log and [ln for ln in log.splitlines() if " dist-upgrade -y" in ln]
    assert stand["result"] == "ok" and stand["removed"] == ["libcamera0.7"]
    (pi["fake"] / "sim-remove").write_text("libcamera0.7 keepalived")
    p, stand, log = pi["run"]("--online")
    assert p.returncode == 1 and stand["error"] == "remove: keepalived"
