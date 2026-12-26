"""R109: Die Test-Werkzeuge kommen unter Linux und in der CI mit Prüfsummen (requirements-dev-linux.txt). Die Datei muss
zu requirements-dev.txt passen – sonst installierte die CI andere Versionen als Windows und macOS."""
from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location("pin_requirements", ROOT / "tools" / "pin-requirements.py")
pin = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pin)                                       # type: ignore[union-attr]


def test_dev_lock_matches_dev_requirements():
    dev, lock, runtime = (pin.pinned(ROOT / n) for n in ("requirements-dev.txt", "requirements-dev-linux.txt",
                                                       "requirements.txt"))
    assert dev, "requirements-dev.txt ohne feste Versionen?"
    for name, ver in dev.items():
        assert lock.get(name, runtime.get(name)) == ver, \
            f"{name}=={ver}: requirements-dev-linux.txt veraltet – python3 tools/pin-requirements.py --dev"
    assert not set(lock) & set(runtime), "requirements-dev-linux.txt darf nichts aus requirements.txt doppeln"


def test_every_dev_lock_entry_has_a_hash():
    text = (ROOT / "requirements-dev-linux.txt").read_text(encoding="utf-8")
    blocks = [b for b in text.split("\n") if "==" in b and not b.startswith("#")]
    assert blocks
    entries = text.split("==")[1:]
    assert len(entries) == len(blocks) and all("--hash=sha256:" in e for e in entries)


def test_ci_and_setup_install_with_hashes():
    for f in (".github/workflows/ci.yml", "tools/setup-dev.sh"):
        text = (ROOT / f).read_text(encoding="utf-8")
        assert "--require-hashes --no-deps -r requirements-dev-linux.txt" in text, f
        assert "-r requirements-dev.txt" not in text, f
