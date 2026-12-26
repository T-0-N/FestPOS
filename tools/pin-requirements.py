#!/usr/bin/env python3
"""requirements.txt (exakte Versionen + Prüfsummen) aus requirements.in neu erzeugen (REV-031).

Braucht Internet (PyPI). Ablauf:
    python3 tools/pin-requirements.py            # löst auf, schreibt requirements.txt
    python3 tools/pin-requirements.py --dev      # Test-Werkzeuge: requirements-dev.txt -> requirements-dev-linux.txt

requirements-dev-linux.txt (R109): die Test-Werkzeuge aus requirements-dev.txt samt Abhängigkeiten, mit Prüfsummen, für
Linux und die CI. Darin steht nur, was nicht schon in requirements.txt steht; installiert wird es nach requirements.txt
mit  pip install --require-hashes --no-deps -r requirements-dev-linux.txt  (danach  pip check). Unter Windows und macOS
bleibt  pip install -r requirements-dev.txt  (feste Versionen, ohne Prüfsummen).

Die Pakete für den Pi (aarch64) holt tools/pakete.py beim Bauen von ZIP und Image (mit diesen Prüfsummen).

Aufgelöst wird in einer frischen venv mit dem Python, das dieses Skript ausführt (für den Pi: Python 3.13).
Aufgeführt werden nur Dateien, die für Linux (aarch64 = Pi, x86_64 = Tests/CI) mit Python 3.13 passen.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = "3.13"
PLATFORMS = ["manylinux2014_aarch64", "manylinux_2_17_aarch64", "manylinux_2_28_aarch64", "manylinux_2_34_aarch64"]


def wanted(filename: str) -> bool:
    if filename.endswith((".tar.gz", ".zip")):
        return True                                            # Quellpaket
    m = re.match(r".+-(?P<py>[^-]+)-(?P<abi>[^-]+)-(?P<plat>[^-]+)\.whl$", filename)
    if not m:
        return False
    py, abi, plat = m["py"], m["abi"], m["plat"]
    if plat == "any":
        return True
    if not re.search(r"(many)linux.*_(aarch64|x86_64)", plat):
        return False
    return "cp313" in py or abi == "abi3" or py.startswith("py3")


def hashed(name: str, ver: str, extra: str = "") -> list[str]:
    """Zeilen «name==ver \\ --hash=…» mit den Prüfsummen von PyPI (nur Dateien, die wanted() zulässt)."""
    with urllib.request.urlopen(f"https://pypi.org/pypi/{name}/{ver}/json", timeout=30) as r:
        files = json.load(r)["urls"]
    hashes = sorted({f["digests"]["sha256"] for f in files if wanted(f["filename"])})
    if not hashes:
        sys.exit(f"Keine passende Datei für {name}=={ver}")
    return [f"{name}{extra}=={ver} \\", *[f"    --hash=sha256:{h} \\" for h in hashes[:-1]],
            f"    --hash=sha256:{hashes[-1]}"]


def freeze(*installs: list[str]) -> list[str]:
    """In einer frischen venv nacheinander installieren und «name==ver» aller Pakete zurückgeben."""
    with tempfile.TemporaryDirectory() as tmp:
        venv = Path(tmp) / "v"
        subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True)
        pip = str(venv / "bin" / "pip")
        subprocess.run([pip, "install", "-q", "--upgrade", "pip"], check=True)
        for args in installs:
            subprocess.run([pip, "install", "-q", *args], check=True)
        return subprocess.run([pip, "freeze"], check=True, capture_output=True, text=True).stdout.split()


def pinned(path: Path) -> dict[str, str]:
    """{name (klein, - statt _): Version} aus einer Datei mit «name==ver»-Zeilen."""
    out = {}
    for line in path.read_text().splitlines():
        m = re.match(r"([A-Za-z0-9_.-]+)(?:\[[^\]]+\])?==([^\s\\;#]+)", line.strip())
        if m:
            out[re.sub(r"[-_.]+", "-", m[1]).lower()] = m[2]
    return out


def main() -> None:
    req_in = ROOT / "requirements.in"
    frozen = freeze(["-r", str(req_in)])
    extras = {}
    for line in req_in.read_text().splitlines():
        m = re.match(r"([A-Za-z0-9_.-]+)(\[[^\]]+\])?==", line.strip())
        if m and m[2]:
            extras[m[1].lower()] = m[2]
    out = ["# FestPOS – exakte Versionen mit Prüfsummen. NICHT von Hand ändern:",
           "# requirements.in anpassen und  python3 tools/pin-requirements.py  ausführen.",
           f"# Python {PY} (Raspberry Pi OS Trixie); Dateien für Linux aarch64 (Pi) und x86_64 (Tests/CI).", ""]
    for line in sorted(frozen, key=str.lower):
        name, ver = line.split("==")
        out += hashed(name, ver, extras.get(name.lower(), ""))
    (ROOT / "requirements.txt").write_text("\n".join(out) + "\n")
    print(f"requirements.txt: {len(frozen)} Pakete")


def main_dev() -> None:
    """requirements-dev-linux.txt: Test-Werkzeuge mit Prüfsummen, ohne was requirements.txt schon festlegt."""
    runtime = pinned(ROOT / "requirements.txt")
    frozen = freeze(["--require-hashes", "-r", str(ROOT / "requirements.txt")],
                    ["-r", str(ROOT / "requirements-dev.txt")])
    out = ["# FestPOS – Test-Werkzeuge mit Prüfsummen (Linux, CI). NICHT von Hand ändern:",
           "# requirements-dev.txt anpassen und  python3 tools/pin-requirements.py --dev  ausführen.",
           "# Installieren nach requirements.txt:  pip install --require-hashes --no-deps -r requirements-dev-linux.txt",
           f"# Python {PY}; Dateien für Linux aarch64 und x86_64.", ""]
    n = 0
    for line in sorted(frozen, key=str.lower):
        name, ver = line.split("==")
        key = re.sub(r"[-_.]+", "-", name).lower()
        if key in runtime:
            if runtime[key] != ver:
                sys.exit(f"{name}: requirements.txt hat {runtime[key]}, die Test-Werkzeuge brauchen {ver}")
            continue
        out += hashed(name, ver)
        n += 1
    (ROOT / "requirements-dev-linux.txt").write_text("\n".join(out) + "\n")
    print(f"requirements-dev-linux.txt: {n} Pakete")


if __name__ == "__main__":
    main_dev() if sys.argv[1:] == ["--dev"] else main()
