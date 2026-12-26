"""th() maskiert die Platzhalter selbst (static/i18n.js). Ein zusätzliches esc() in den Platzhaltern maskiert doppelt:
ein «&» erscheint dann als «&amp;amp;» (R106)."""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOUBLE = re.compile(r"""\bth\(\s*["'][^"']+["']\s*,\s*\{[^{}]*\besc\(""")


def test_no_esc_inside_th_params():
    bad = []
    for f in sorted((ROOT / "static").rglob("*.js")):
        if "vendor" in f.parts:
            continue
        for no, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if DOUBLE.search(line):
                bad.append(f"{f.relative_to(ROOT)}:{no}")
    assert not bad, "esc() in th()-Platzhaltern (doppelt maskiert): " + ", ".join(bad)
