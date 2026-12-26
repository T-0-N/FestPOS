"""S4: Image, Update-Paket und APK lassen sich vor dem Schreiben prüfen (signierte SHA256SUMS, tools/image_pruefen.py)."""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "tools" / "image_pruefen.py"
pytestmark = pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="ssh-keygen fehlt")


def _key(tmp: Path, name: str) -> Path:
    k = tmp / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", name, "-f", str(k)], check=True)
    return k


def _sign(key: Path, sums: Path, ns: str = "festpos-image") -> None:
    sig = sums.with_name("SHA256SUMS.sig")
    sig.unlink(missing_ok=True)
    subprocess.run(["ssh-keygen", "-q", "-Y", "sign", "-f", str(key), "-n", ns, str(sums)], check=True, capture_output=True)


def _run(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-I", str(TOOL), *map(str, args)], capture_output=True, text=True, timeout=60)


def test_signed_image_ok_and_every_change_fails(tmp_path):
    rel = tmp_path / "release"
    rel.mkdir()
    img = rel / "festpos-9.9.9.img.xz"
    img.write_bytes(b"\xfd7zXZ image " * 1000)
    (rel / "festpos.zip").write_bytes(b"PK zip")
    sums = rel / "SHA256SUMS"
    sums.write_text("".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in (img, rel / "festpos.zip")))
    key, other = _key(tmp_path, "projekt"), _key(tmp_path, "fremd")
    pub = key.with_suffix(".pub")
    _sign(key, sums)
    r = _run(img, "--schluessel", pub)
    assert r.returncode == 0 and r.stdout.splitlines()[-1].startswith("OK"), r.stdout + r.stderr
    assert r.stdout.startswith("Schlüssel ") and "SHA256:" in r.stdout.splitlines()[0]   # Fingerabdruck zuerst
    assert _run(rel / "festpos.zip", "--schluessel", pub).returncode == 0

    img.write_bytes(img.read_bytes() + b"x")                       # Datei verändert
    r = _run(img, "--schluessel", pub)
    assert r.returncode == 1 and "andere Prüfsumme" in r.stdout
    sums.write_text(f"{hashlib.sha256(img.read_bytes()).hexdigest()}  {img.name}\n")   # Prüfsummen angepasst …
    r = _run(img, "--schluessel", pub)
    assert r.returncode == 1 and "nicht mit dem Projekt-Schlüssel" in r.stdout          # … Signatur passt nicht mehr
    _sign(other, sums)                                                                  # fremder Schlüssel
    assert _run(img, "--schluessel", pub).returncode == 1
    _sign(key, sums, ns="festpos-update")                                               # Signatur eines Update-Pakets
    assert _run(img, "--schluessel", pub).returncode == 1
    _sign(key, sums)
    assert _run(img, "--schluessel", pub).returncode == 0
    (rel / "SHA256SUMS.sig").unlink()
    assert "FEHLT" in _run(img, "--schluessel", pub).stdout


def test_key_file_with_a_second_signer_is_refused(tmp_path):
    """Eine zweite Zeile in der Schlüssel-Datei wäre ein weiterer Signierer, den der Fingerabdruck nicht zeigt."""
    rel = tmp_path / "release"
    rel.mkdir()
    img = rel / "festpos.zip"
    img.write_bytes(b"PK zip")
    sums = rel / "SHA256SUMS"
    sums.write_text(f"{hashlib.sha256(img.read_bytes()).hexdigest()}  {img.name}\n")
    key, other = _key(tmp_path, "projekt"), _key(tmp_path, "fremd")
    _sign(other, sums)
    both = tmp_path / "beide.pub"
    both.write_text(key.with_suffix(".pub").read_text() + other.with_suffix(".pub").read_text())
    r = _run(img, "--schluessel", both)
    assert r.returncode == 1 and "nicht genau einen" in r.stdout, r.stdout
    r = _run(img, "--schluessel", other.with_suffix(".pub"))                  # ein Schlüssel pro Datei: geht
    assert r.returncode == 0, r.stdout + r.stderr
