"""Review 2026-12, Gruppe Deploy und Root-Helfer: Sicherung entpacken (R38)."""
from __future__ import annotations

import pytest

from app import backup


def test_unpack_limits_entry_count_and_total(monkeypatch):
    """R38: Nicht nur jede Datei, auch Anzahl und Summe sind begrenzt – sonst füllt eine Sicherung mit vielen
    grossen Einträgen den Arbeitsspeicher des Pi."""
    ok = backup.pack({"festpos.sqlite": b"x" * 1000, "conf.json": b"{}"}, "x" * 12)
    assert set(backup.unpack(ok, "x" * 12)) == {"festpos.sqlite", "conf.json"}
    many = backup.pack({f"tls/{i}": b"" for i in range(backup.UNPACK_COUNT_MAX + 1)}, "x" * 12)
    with pytest.raises(ValueError, match="format"):
        backup.unpack(many, "x" * 12)
    monkeypatch.setattr(backup, "UNPACK_TOTAL_MAX", 1500)
    with pytest.raises(ValueError, match="format"):
        backup.unpack(backup.pack({"a": b"x" * 1000, "b": b"x" * 1000}, "x" * 12), "x" * 12)


def test_krypt_tree_does_not_open_a_fifo(tmp_path):
    """R39: Eine FIFO unter /var/lib/festpos liess festpos-krypt beim Vergleichen hängen (open() wartet auf einen
    Schreiber) – dann starteten FestPOS und rqlite nicht. Jetzt wird nur die Art verglichen."""
    import os
    import subprocess
    import sys
    from pathlib import Path
    d = tmp_path / "daten"
    d.mkdir()
    (d / "a.txt").write_text("x")
    os.mkfifo(d / "pipe")
    helper = Path(__file__).resolve().parent.parent / "deploy" / "festpos-krypt"
    code = ("import importlib.machinery, importlib.util, sys; from pathlib import Path\n"
            f"l = importlib.machinery.SourceFileLoader('krypt', {str(helper)!r})\n"
            "s = importlib.util.spec_from_loader('krypt', l); m = importlib.util.module_from_spec(s); l.exec_module(m)\n"
            f"t = m.tree(Path({str(d)!r})); print(sorted(t)); assert t['pipe'][0] == 's' and t['a.txt'][0] == 'f'\n")
    env = {"PATH": os.environ["PATH"], "FESTPOS_RELEASE_LIB": str(helper.parent.parent)}
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, timeout=20, env=env)
    assert r.returncode == 0, r.stderr
