"""Sicherheitsupdates des Betriebssystems für das Update-Paket holen (T-0-N/FestPOS#5, läuft in der CI beim Release).

  python3 tools/os_updates.py --pakete deploy/os-pakete.txt deploy/os-pakete/*.txt --ziel dist/os-updates \\
      --debian-keyring /usr/share/keyrings/debian-archive-keyring.gpg --rpi-keyring raspberrypi.gpg

Mehrere Paketlisten (eine pro veröffentlichtem Image, deploy/os-pakete/<Tag>.txt, alle derselben Debian-Version):
apt rechnet für jedes Image einzeln, ins Paket kommt alles zusammen. Sonst rechnete die CI nur gegen das neuste Image –
ein frisch gebautes ist auf dem neusten Stand, und Pi, die mit einem älteren Image eingerichtet wurden, bekämen nie ein
Update. Einzeln, nicht gegen eine zusammengelegte Liste: fehlt einem Image ein Paket, das ein Update neu braucht, ist
es für dieses Image «neu» (sonst übersprängen es Pi mit diesem Image, und apt fände die Abhängigkeit nicht). Der Pi
spielt nur ein, was bei ihm älter ist oder als neu markiert.

Die Pi bekommen nie Internet, um ihr System zu erneuern – darum holt die CI die Updates: apt in einer eigenen,
leeren Umgebung (nichts vom Rechner der CI), Architektur arm64, nur die offiziellen Quellen von Debian (<Version>,
<Version>-updates, <Version>-security) und Raspberry Pi. Die Debian-Version («trixie») kommt aus der Paketliste des
Images (base-files 13 = trixie), sonst aus deploy/pi-gen/config (RELEASE=…) – nie fest im Code: sonst rechnete apt
die Pakete einer anderen Debian-Version gegen das Image (Rückschritte, Pakete, die es dort gar nicht gibt). apt prüft die signierten Paketlisten selbst (signed-by mit den
angegebenen Schlüsseln). Als «installiert» gilt die Paketliste des Images (deploy/os-pakete.txt: Name<TAB>Version
<TAB>Architektur, wie dpkg-query -W sie schreibt; der Image-Bau legt sie als festpos-pakete.txt ab). apt rechnet
aus, was neuer ist (dist-upgrade, davon nur echt neuere Versionen; dann diese gezielt mit den neu nötigen Paketen,
z.B. einem neuen Kernel) und lädt genau diese .deb. Dazu
die Pakete, die FestPOS neu braucht und ältere Images noch nicht haben (EXTRA, z.B. cryptsetup für #3).

Ergebnis im Ziel: debs/*.deb, liste.json (Name, Version, Architektur, Datei, SHA-256, vorher, neu, Kernel) und
stand.json (Datum, Quellen). build_zip.py legt den Ordner als os-updates/ ins Paket; auf dem Pi spielt
deploy/festpos-os-update sie ein (update.sh), ohne Internet.
Tests: FESTPOS_APT_GET (Ersatz für apt-get), FESTPOS_DPKG_DEB (Ersatz für dpkg-deb).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PI_GEN_CONFIG = ROOT / "deploy" / "pi-gen" / "config"
CODENAMES = {"11": "bullseye", "12": "bookworm", "13": "trixie", "14": "forky"}      # Hauptversion von base-files
COMPS = "main contrib non-free non-free-firmware"
DEBIAN_URL = "http://deb.debian.org/debian"
SECURITY_URL = "http://security.debian.org/debian-security"
RPI_URL = "http://archive.raspberrypi.com/debian"


def sources(suite: str) -> list[tuple[str, tuple[str, ...], str]]:
    return [(DEBIAN_URL, (suite, f"{suite}-updates"), COMPS), (SECURITY_URL, (f"{suite}-security",), COMPS),
            (RPI_URL, (suite,), "main")]


def suite_of(pkgs, config: Path = PI_GEN_CONFIG) -> str:
    """Debian-Version des Images: aus base-files der Paketliste (13.8+deb13u8 -> trixie), sonst RELEASE= der
    pi-gen-Konfiguration. Unbekannt: Abbruch (lieber kein Update als eines für ein anderes System)."""
    found = image_suite(pkgs)
    if found:
        return found
    try:
        m = re.search(r"^RELEASE=([a-z]+)\s*$", config.read_text(encoding="utf-8"), re.M)
    except OSError:
        m = None
    if m:
        return m[1]
    raise SystemExit("Debian-Version des Images unbekannt (kein base-files in der Paketliste, kein RELEASE in "
                     f"{config}) – keine Updates des Betriebssystems")


def _order(c: str) -> int:
    """Sortierwert eines Zeichens nach dpkg: ~ vor dem Ende, Buchstaben vor anderen Zeichen."""
    if c == "~":
        return -1
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _cmp_part(a: str, b: str) -> int:
    while a or b:
        an, bn = re.match(r"\D*", a)[0], re.match(r"\D*", b)[0]
        a, b = a[len(an):], b[len(bn):]
        for i in range(max(len(an), len(bn))):
            ca = _order(an[i]) if i < len(an) else 0
            cb = _order(bn[i]) if i < len(bn) else 0
            if ca != cb:
                return 1 if ca > cb else -1
        ad, bd = re.match(r"\d*", a)[0], re.match(r"\d*", b)[0]
        a, b = a[len(ad):], b[len(bd):]
        if int(ad or 0) != int(bd or 0):
            return 1 if int(ad or 0) > int(bd or 0) else -1
    return 0


def vercmp(a: str, b: str) -> int:
    """Debian-Versionen vergleichen wie dpkg --compare-versions: 1 = a neuer, 0 = gleich, -1 = a älter."""
    def split(v: str) -> tuple[int, str, str]:
        epoch, _, rest = v.rpartition(":") if ":" in v else ("0", "", v)
        up, dash, rev = rest.rpartition("-")
        return int(epoch or 0), (up if dash else rest), (rev if dash else "")
    ea, ua, ra = split(a)
    eb, ub, rb = split(b)
    if ea != eb:
        return 1 if ea > eb else -1
    return _cmp_part(ua, ub) or _cmp_part(ra, rb)

KERNEL_RE = re.compile(r"^(linux-image-|linux-headers-|raspi-firmware|raspberrypi-kernel|raspberrypi-bootloader|"
                       r"rpi-eeprom)")
INST_RE = re.compile(r"^Inst (\S+)(?: \[([^\]]+)\])? \((\S+) ")
APT = os.environ.get("FESTPOS_APT_GET", "apt-get")
DPKG_DEB = os.environ.get("FESTPOS_DPKG_DEB", "dpkg-deb")
EXTRA = ("cryptsetup-bin",)          # Daten verschlüsseln (T-0-N/FestPOS#3, festpos-krypt)


def read_packages(path: Path) -> list[tuple[str, str, str]]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        p = line.strip().split("\t")
        if len(p) == 3 and p[0] and not line.startswith("#"):
            out.append((p[0], p[1], p[2]))
    return out


def image_suite(pkgs) -> str | None:
    """Debian-Version einer Paketliste nach base-files (None: steht nicht drin)."""
    for name, version, _ in pkgs:
        if name == "base-files":
            major = re.match(r"(?:\d+:)?(\d+)", version)
            return CODENAMES.get(major[1]) if major else None
    return None


def status_file(pkgs: list[tuple[str, str, str]]) -> str:
    """dpkg-Status, als wären genau diese Pakete installiert (für apt in der leeren Umgebung)."""
    return "".join(f"Package: {n}\nStatus: install ok installed\nPriority: optional\nArchitecture: {a}\n"
                   f"Version: {v}\nMaintainer: x\nDescription: x\n\n" for n, v, a in pkgs)


def sandbox(root: Path, pkgs, debian_key: str, rpi_key: str, suite: str) -> Path:
    for d in ("etc/apt/apt.conf.d", "etc/apt/preferences.d", "etc/apt/trusted.gpg.d", "var/lib/apt/lists/partial",
              "var/cache/apt/archives/partial", "var/lib/dpkg", "var/log/apt"):
        (root / d).mkdir(parents=True, exist_ok=True)
    (root / "var/lib/dpkg/status").write_text(status_file(pkgs), encoding="utf-8")
    archs = sorted({a for _, _, a in pkgs if a not in ("all", "")} or {"arm64"})
    lines = []
    for url, suites, comps in sources(suite):
        key = rpi_key if url == RPI_URL else debian_key
        lines += [f"deb [arch={','.join(archs)} signed-by={key}] {url} {s} {comps}" for s in suites]
    (root / "etc/apt/sources.list").write_text("\n".join(lines) + "\n", encoding="utf-8")
    conf = root / "apt.conf"
    conf.write_text(f'''Dir "{root}/";
Dir::State::status "{root}/var/lib/dpkg/status";
APT::Architecture "{archs[0]}";
APT::Architectures {{ {" ".join(f'"{a}";' for a in archs)} }};
APT::Get::AllowUnauthenticated "false";
Acquire::AllowInsecureRepositories "false";
Acquire::Languages "none";
Debug::NoLocking "true";
Dir::Etc::Parts "{root}/etc/apt/apt.conf.d";
''', encoding="utf-8")
    return conf


def apt(conf: Path, *args: str, timeout: int = 1800) -> str:
    env = {**os.environ, "APT_CONFIG": str(conf), "DEBIAN_FRONTEND": "noninteractive", "LC_ALL": "C"}
    p = subprocess.run([APT, *args], env=env, capture_output=True, text=True, timeout=timeout)
    if p.returncode:
        raise SystemExit(f"apt-get {' '.join(args)} gescheitert:\n{p.stdout[-2000:]}\n{p.stderr[-2000:]}")
    return p.stdout


def plan(sim: str) -> list[dict]:
    """«apt-get -s dist-upgrade» -> [{name, before, version}] (before None = neu nötig)."""
    out = []
    for line in sim.splitlines():
        m = INST_RE.match(line)
        if m:
            out.append({"name": m[1].split(":")[0], "before": m[2], "version": m[3]})
    return out


def deb_fields(path: Path) -> tuple[str, str, str]:
    p = subprocess.run([DPKG_DEB, "-f", str(path), "Package", "Version", "Architecture"], capture_output=True,
                       text=True, timeout=60)
    f = dict(line.split(": ", 1) for line in p.stdout.splitlines() if ": " in line)
    return f.get("Package", ""), f.get("Version", ""), f.get("Architecture", "")


def _no_step_back(planned: list[dict], suite: str) -> None:
    """Älter als im Image heisst: die Quellen passen nicht zum Image – dann lieber kein Update."""
    back = [f"{t['name']} {t['before']} -> {t['version']}" for t in planned
            if t["before"] is not None and vercmp(t["version"], t["before"]) < 0]
    if back:
        raise SystemExit(f"Älter als im Image ({suite} passt nicht?): {', '.join(back[:10])}")


def _todo(conf: Path, suite: str) -> list[dict]:
    """Was dieses Image braucht (laut dpkg-Status der Umgebung) – und gleich laden."""
    # Der nachgebaute dpkg-Status kennt nur Name, Version, Architektur – apt hält darum die installierte Version für
    # eine andere als die gleichnamige im Archiv und plant bei dist-upgrade fast alles «neu» (gleiche Version, dazu
    # Scheinpakete). Darum zwei Schritte: aus dem Plan nur, was wirklich neuer ist; dann genau das (mit EXTRA)
    # gezielt installieren lassen – apt nimmt die Abhängigkeiten dazu, die es dafür neu braucht (z.B. ein Kernel).
    upgrade = [t for t in plan(apt(conf, "-s", "dist-upgrade")) if t["before"] is not None]
    _no_step_back(upgrade, suite)
    targets = [f"{t['name']}={t['version']}" for t in upgrade if vercmp(t["version"], t["before"]) > 0]
    full = plan(apt(conf, "-s", "install", "--no-install-recommends", *targets, *EXTRA))
    _no_step_back(full, suite)
    todo = [t for t in full if t["before"] is None or vercmp(t["version"], t["before"]) > 0]   # gleich: nicht
    if todo:
        apt(conf, "--download-only", "-y", "install", "--no-install-recommends",
            *[f"{t['name']}={t['version']}" for t in todo])
    return todo


def merge(plans: list[list[dict]]) -> dict[str, dict]:
    """Pläne aller Images zusammen: «neu», wenn es ein Image neu braucht; «vorher» die älteste Version."""
    out: dict[str, dict] = {}
    for todo in plans:
        for t in todo:
            m = out.setdefault(t["name"], {"name": t["name"], "version": t["version"], "before": t["before"],
                                           "new": False})
            if m["version"] != t["version"]:                # gleiche Quellen, also gleiche Version – sonst stimmt etwas nicht
                raise SystemExit(f"{t['name']}: verschiedene Versionen geplant ({m['version']}, {t['version']})")
            m["new"] = m["new"] or t["before"] is None
            if t["before"] is not None and (m["before"] is None or vercmp(t["before"], m["before"]) < 0):
                m["before"] = t["before"]
    return out


def collect(lists: list[list[tuple[str, str, str]]], ziel: Path, debian_key: str, rpi_key: str, suite: str) -> dict:
    with tempfile.TemporaryDirectory(prefix="festpos-apt-") as tmp:
        root = Path(tmp)
        conf = sandbox(root, lists[0], debian_key, rpi_key, suite)
        apt(conf, "update", "--error-on=any")              # jede Quelle muss aktuell sein (sonst alte Listen)
        plans = []
        for pkgs in lists:                                 # pro Image: dessen Pakete als «installiert», gleiche Quellen
            (root / "var/lib/dpkg/status").write_text(status_file(pkgs), encoding="utf-8")
            plans.append(_todo(conf, suite))
        by_name = merge(plans)
        debs = ziel / "debs"
        shutil.rmtree(ziel, ignore_errors=True)
        debs.mkdir(parents=True)
        items = []
        for f in sorted((root / "var/cache/apt/archives").glob("*.deb")):
            name, version, arch = deb_fields(f)
            t = by_name.get(name)
            if not t or t["version"] != version:
                continue                                   # nur, was apt für das Upgrade wollte
            dest = debs / f.name
            shutil.copyfile(f, dest)
            items.append({"name": name, "version": version, "arch": arch, "file": f"debs/{f.name}",
                          "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(), "before": t["before"],
                          "new": t["new"], "kernel": bool(KERNEL_RE.match(name))})
        missing = sorted(set(by_name) - {i["name"] for i in items})
        if missing:
            raise SystemExit(f"apt hat nicht alle Pakete geladen: {', '.join(missing)}")
    stand = {"date": time.strftime("%Y-%m-%d"), "suite": suite, "count": len(items),
             "kernel": any(i["kernel"] for i in items), "sources": [DEBIAN_URL, SECURITY_URL, RPI_URL]}
    (ziel / "liste.json").write_text(json.dumps(items, indent=1), encoding="utf-8")
    (ziel / "stand.json").write_text(json.dumps(stand, indent=1), encoding="utf-8")
    return stand


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--pakete", required=True, nargs="+",
                    help="Paketlisten der Images (Name, Version, Architektur) – die erste ist die des neusten")
    ap.add_argument("--ziel", required=True)
    ap.add_argument("--debian-keyring", default="/usr/share/keyrings/debian-archive-keyring.gpg")
    ap.add_argument("--rpi-keyring", required=True)
    ap.add_argument("--suite", help="Debian-Version erzwingen (Standard: aus der Paketliste bzw. deploy/pi-gen/config)")
    a = ap.parse_args(argv)
    lists = [read_packages(Path(p)) for p in a.pakete]
    if not lists[0]:
        print("Paketliste leer – keine Updates des Betriebssystems im Paket.", file=sys.stderr)
        return 1
    suite = a.suite or suite_of(lists[0])
    same = [lst for lst in lists if lst and image_suite(lst) in (suite, None)]   # andere Debian-Version: nicht mischen
    if len(same) < len([lst for lst in lists if lst]):
        print(f"Paketlisten einer anderen Debian-Version übergangen (Image: {suite})", file=sys.stderr)
    same = [lst for i, lst in enumerate(same) if lst not in same[:i]]            # gleiche Liste nur einmal rechnen
    stand = collect(same, Path(a.ziel), str(Path(a.debian_keyring).resolve()), str(Path(a.rpi_keyring).resolve()), suite)
    print(f"{stand['count']} Pakete für das Betriebssystem ({suite}, {stand['date']})"
          f"{' – mit Kernel' if stand['kernel'] else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
