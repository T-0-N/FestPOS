"""Heruntergeladenes Image (oder festpos.zip, APK) vor dem Schreiben prüfen: Signatur der Prüfsummen und Prüfsumme.

  python3 tools/image_pruefen.py festpos-1.2.0.img.xz
  python3 tools/image_pruefen.py festpos-1.2.0.img.xz --schluessel festpos-update-projekt.pub

Im selben Ordner wie die Datei müssen SHA256SUMS und SHA256SUMS.sig aus demselben Release liegen. Die Signatur macht
der Update-Schlüssel des Projekts (Namensraum «festpos-image», nicht «festpos-update»: eine Signatur der Prüfsummen
gilt nie als Signatur eines Update-Pakets). Geprüft wird mit dem öffentlichen Schlüssel aus deploy/ (oder
--schluessel). Braucht ssh-keygen (OpenSSH, unter Windows 10/11 dabei).

Zuerst steht der Fingerabdruck des verwendeten Schlüssels: Er muss gleich sein wie der veröffentlichte (README ›
Updates, SECURITY.md) – Schlüssel und Skript kommen sonst aus demselben, womöglich veränderten Release.
Ausgabe «OK …» und Rückgabewert 0 nur, wenn die Signatur gilt UND die Datei genau die Prüfsumme aus SHA256SUMS hat.
"""
from __future__ import annotations

import base64
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NAMESPACE = "festpos-image"
PROJECT_KEY = Path(__file__).resolve().parent.parent / "deploy" / "festpos-update-projekt.pub"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def expected(sums: Path, name: str) -> str | None:
    """Prüfsumme der Datei aus SHA256SUMS (Format von sha256sum: «HASH  NAME» oder «HASH *NAME»)."""
    for line in sums.read_text(encoding="utf-8").splitlines():
        h, _, n = line.strip().partition(" ")
        if n.lstrip(" *") == name and len(h) == 64:
            return h.lower()
    return None


def parse_key(key: Path) -> tuple[str, bytes] | None:
    """Genau ein öffentlicher Schlüssel («ssh-ed25519 AAAA… Kommentar») – sonst None. Eine zweite Zeile würde
    ssh-keygen als weiteren erlaubten Signierer lesen, der im angezeigten Fingerabdruck fehlt."""
    lines = [ln for ln in key.read_text(encoding="utf-8").splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if len(lines) != 1:
        return None
    parts = lines[0].split()
    if len(parts) < 2 or not parts[0].startswith(("ssh-", "ecdsa-", "sk-")):
        return None
    try:
        return parts[0], base64.b64decode(parts[1], validate=True)
    except ValueError:
        return None


def fingerprint(blob: bytes) -> str:
    """Fingerabdruck wie «ssh-keygen -lf»: SHA256 über den Schlüssel im SSH-Format, Base64 ohne «=»."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(blob).digest()).decode().rstrip("=")


def verify_signature(sums: Path, sig: Path, keys: list[tuple[str, bytes]]) -> bool:
    """SHA256SUMS.sig mit einem der Schlüssel (ssh-keygen -Y verify, Namensraum festpos-image)."""
    keygen = shutil.which("ssh-keygen")
    if not keygen:
        raise SystemExit("ssh-keygen fehlt (OpenSSH) – Signatur lässt sich nicht prüfen")
    with tempfile.TemporaryDirectory() as tmp:
        allowed = Path(tmp) / "allowed_signers"
        allowed.write_text("".join(f'festpos namespaces="{NAMESPACE}" {t} {base64.b64encode(b).decode()}\n'
                                   for t, b in keys), encoding="utf-8")
        with sums.open("rb") as data:
            r = subprocess.run([keygen, "-Y", "verify", "-f", str(allowed), "-I", "festpos", "-n", NAMESPACE,
                                "-s", str(sig)], stdin=data, capture_output=True, timeout=60)
    return r.returncode == 0


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 2
    target = Path(argv[0])
    keys = [Path(argv[i + 1]) for i, a in enumerate(argv) if a == "--schluessel" and i + 1 < len(argv)] or [PROJECT_KEY]
    sums, sig = target.parent / "SHA256SUMS", target.parent / "SHA256SUMS.sig"
    for p in (target, sums, sig, *keys):
        if not p.is_file():
            print(f"FEHLT: {p}")
            return 1
    parsed = []
    for k in keys:
        pk = parse_key(k)
        if pk is None:
            print(f"FALSCH: {k} enthält nicht genau einen öffentlichen Schlüssel – Datei nicht verwenden")
            return 1
        parsed.append(pk)
        print(f"Schlüssel {k.name}: {fingerprint(pk[1])}")
    if keys == [PROJECT_KEY]:
        print("  mit dem Fingerabdruck vergleichen, den du auf anderem Weg hast (Projektseite auf GitHub, README ›")
        print("  Updates oder SECURITY.md – nicht aus demselben Download): weicht er ab, Datei nicht verwenden")
    if not verify_signature(sums, sig, parsed):
        print("FALSCH: SHA256SUMS ist nicht mit dem Projekt-Schlüssel signiert – Datei nicht verwenden")
        return 1
    want = expected(sums, target.name)
    if not want:
        print(f"FALSCH: {target.name} steht nicht in SHA256SUMS")
        return 1
    if sha256(target) != want:
        print(f"FALSCH: {target.name} hat eine andere Prüfsumme (beschädigt oder verändert) – nicht verwenden")
        return 1
    print(f"OK: {target.name} – Signatur und Prüfsumme stimmen")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
