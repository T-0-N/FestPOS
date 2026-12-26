#!/usr/bin/env python3
"""Verweise auf Abschnitte in der Doku prüfen: «siehe „X“», «Abschnitt «X»», «ANLEITUNG «X»» usw.

Ein Verweis gilt, wenn eine Überschrift oder ein fetter Absatz-Titel am Zeilenanfang («**X:**») in README.md, SECURITY.md,
deploy/ANLEITUNG.md oder docs/*.md X als ganze Wörter enthält (Gross-/Kleinschreibung egal; «Test» passt
zu «Test-Drucker» und «Test:», nicht zu «Protest» oder «Testlauf»).
Aufruf: python3 tools/doku_verweise.py – Ausgabe «OK» oder die Liste der Verweise ohne Ziel (Exit 1)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["README.md", "SECURITY.md", "deploy/ANLEITUNG.md", *sorted(p.relative_to(ROOT).as_posix()
                                                                     for p in (ROOT / "docs").glob("*.md"))]
# Wort davor, dann ein Titel in «…» oder „…“
REF = re.compile(r"\b(?:[Ss]iehe|Abschnitt|ANLEITUNG|README|Kapitel)\s+(?:«([^»\n]{2,80})»|„([^“\n]{2,80})“)")
HEAD = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.M)
# fetter Absatz-Titel: am Zeilenanfang, auch nach «- », «1. » oder «| » (Liste, Tabelle) – nicht fett mitten im Satz
BOLD = re.compile(r"^[ \t]*(?:(?:[-*]|\d+\.)[ \t]+|\|[ \t]*)?\*\*([^*\n]{2,80})\*\*", re.M)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.replace("*", "").replace("`", "")).strip().lower()


def headings(root: Path = ROOT) -> list[str]:
    out = []
    for f in FILES:
        p = root / f
        if p.is_file():
            text = p.read_text(encoding="utf-8")
            out += [_norm(h) for h in HEAD.findall(text) + BOLD.findall(text)]
    return out


def broken(root: Path = ROOT) -> list[str]:
    heads = headings(root)
    bad = []
    for f in FILES:
        p = root / f
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8")
        for m in REF.finditer(text):
            title = re.compile(r"(?<!\w)" + re.escape(_norm(m.group(1) or m.group(2))) + r"(?!\w)")
            if not any(title.search(h) for h in heads):
                bad.append(f"{f}:{text.count(chr(10), 0, m.start()) + 1}: «{m.group(1) or m.group(2)}»")
    return bad


def main() -> int:
    bad = broken()
    if bad:
        print("Verweis ohne passende Überschrift:\n  " + "\n  ".join(bad))
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
