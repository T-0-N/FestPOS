#!/usr/bin/env python3
"""Testabdeckung messen (R113, R115) – nur auf Wunsch, nicht in der CI.

    python3 tools/abdeckung.py                     alle Tests (dauert wie tools/check.sh)
    python3 tools/abdeckung.py tests/test_kunde.py tests/test_browser_kunde.py
    python3 tools/abdeckung.py --nur-bericht       Bericht aus der letzten Messung

Gemessen werden
  * Python: app/ und die Root-Helfer in deploy/ (festpos-*), auch wenn die Tests sie als eigenen Prozess starten
    (coverage ab 7.10, «patch = subprocess»; die Tests starten Helfer über sys.executable, nicht über die Shebang-Zeile).
  * JavaScript: was in den Browser-Tests in Chromium lief (tests/js_coverage.py, FESTPOS_JS_COVERAGE), pro Datei in
    static/.

Ergebnis in dist/abdeckung/: bericht.txt (Python und JS pro Datei), html/ (Python, zeilengenau), js/ (Rohdaten).
Bash-Helfer (festpos-node.sh, festpos-zuruecksetzen …) misst das nicht.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist" / "abdeckung"
RC = """[run]
branch = false
parallel = true
patch = subprocess
data_file = {data}
source =
    {root}/app
    {root}/deploy
omit =
    {root}/deploy/pi-gen/*
    {root}/deploy/wheels/*

[report]
skip_empty = true
"""


def python_helpers() -> list[Path]:
    """Root-Helfer in deploy/, die Python sind (Shebang) – auch ohne Endung .py."""
    out = []
    for p in sorted((ROOT / "deploy").glob("festpos-*")):
        if p.is_file() and p.suffix in ("", ".py"):
            try:
                first = p.read_text(encoding="utf-8", errors="replace").split("\n", 1)[0]
            except OSError:
                continue
            if "python" in first:
                out.append(p)
    return out


def measure(args: list[str]) -> int:
    try:
        import coverage
    except ImportError:
        print("coverage fehlt: pip install 'coverage>=7.10'")
        return 2
    if tuple(int(x) for x in coverage.__version__.split(".")[:2]) < (7, 10):
        print(f"coverage {coverage.__version__} ist zu alt (ab 7.10: patch = subprocess)")
        return 2
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "js").mkdir(parents=True)
    rc = OUT / "coveragerc"
    rc.write_text(RC.format(data=OUT / ".coverage", root=ROOT))
    env = {**os.environ, "COVERAGE_RCFILE": str(rc), "FESTPOS_JS_COVERAGE": str(OUT / "js")}
    cmd = [sys.executable, "-m", "coverage", "run", "--rcfile", str(rc), "-m", "pytest", "-q", *(args or ["tests"])]
    print("$", " ".join(cmd))
    return subprocess.run(cmd, cwd=ROOT, env=env).returncode


# -- JavaScript (V8 «precise coverage») --------------------------------------------------------------------------
def _js_file(url: str) -> Path | None:
    path = urlsplit(url).path
    if "/static/" not in path and not path.endswith(".js"):
        return None
    rel = path.split("/static/", 1)[1] if "/static/" in path else path.lstrip("/")
    for base in (ROOT / "static", ROOT / "static" / "app"):
        p = base / rel
        if p.is_file() and p.suffix == ".js":
            return p
    return None


def js_report() -> list[tuple[str, int, int, list[tuple[int, int]]]]:
    """-> (Datei, gelaufene Zeichen, alle Zeichen, nie gelaufene Zeilenbereiche) – über alle Seiten zusammengefasst:
    ein Zeichen zählt als gelaufen, wenn es in irgendeiner Seite lief."""
    ran: dict[Path, bytearray] = {}
    for f in sorted((OUT / "js").glob("*.json")):
        for script in json.loads(f.read_text()):
            p = _js_file(script.get("url", ""))
            if not p:
                continue
            n = len(p.read_text(encoding="utf-8"))
            mark = bytearray(n)                             # 0 = nicht gelaufen, 1 = gelaufen (diese Seite)
            # Bereiche: zuerst die äusseren (ganze Funktion), dann die inneren – die inneren gelten
            ranges = [r for fn in script.get("functions", []) for r in fn.get("ranges", [])]
            ranges.sort(key=lambda r: (r["startOffset"], -r["endOffset"]))
            for r in ranges:
                a, b = max(0, r["startOffset"]), min(n, r["endOffset"])
                mark[a:b] = (b"\x01" if r["count"] else b"\x00") * (b - a)
            total = ran.setdefault(p, bytearray(n))
            for i, v in enumerate(mark):
                if v:
                    total[i] = 1
    out = []
    for p in sorted(ran):
        text = p.read_text(encoding="utf-8")
        hit = ran[p]
        gaps, start = [], None
        line_of = [0] * (len(text) + 1)
        line = 1
        for i, ch in enumerate(text):
            line_of[i] = line
            if ch == "\n":
                line += 1
        last = None                                         # letztes nicht gelaufenes Zeichen (ohne Leerraum)
        size = 0                                            # Zeichen Code im Bereich (Leerraum zählt nicht)
        for i in range(len(text) + 1):
            if i < len(text) and text[i].isspace() and not hit[i]:
                continue                                    # Leerraum: der Bereich bleibt offen
            dead = i < len(text) and not hit[i]
            if dead:
                if start is None:
                    start, size = i, 0
                last, size = i, size + 1
            elif start is not None:
                if size >= 40:                              # nur grössere Stücke: ganze Zweige, nicht Klammern
                    a, b = line_of[start], line_of[last]
                    if gaps and a <= gaps[-1][1] + 1:       # an den vorigen Bereich anschliessend: zusammen
                        gaps[-1] = (gaps[-1][0], max(b, gaps[-1][1]))
                    else:
                        gaps.append((a, b))
                start = None
        code = sum(1 for i, ch in enumerate(text) if not ch.isspace())
        out.append((str(p.relative_to(ROOT)), sum(1 for i, ch in enumerate(text) if hit[i] and not ch.isspace()),
                    code, gaps))
    return out


def report() -> int:
    lines = []
    data = list(OUT.glob(".coverage*"))
    if data:
        rc = str(OUT / "coveragerc")
        if any(p.name != ".coverage" for p in data):        # Teile zusammenführen (schon zusammengeführt: nichts)
            if subprocess.run([sys.executable, "-m", "coverage", "combine", "--rcfile", rc, "-q"], cwd=ROOT).returncode:
                print("coverage combine gescheitert", file=sys.stderr)
                return 1
        helpers = [str(p) for p in python_helpers()]
        rep = subprocess.run([sys.executable, "-m", "coverage", "report", "--rcfile", rc, "--sort=cover",
                              "--include", ",".join([f"{ROOT}/app/*", *helpers])],
                             cwd=ROOT, capture_output=True, text=True)
        if rep.returncode:
            sys.stderr.write(rep.stdout + rep.stderr)
            return 1
        txt = rep.stdout
        if subprocess.run([sys.executable, "-m", "coverage", "html", "--rcfile", rc, "-q", "-d", str(OUT / "html"),
                           "--include", ",".join([f"{ROOT}/app/*", *helpers])], cwd=ROOT).returncode:
            print("coverage html gescheitert", file=sys.stderr)
            return 1
        lines += ["== Python (app/ und Root-Helfer in deploy/)", txt.replace(str(ROOT) + "/", "")]
        missing = [str(p.relative_to(ROOT)) for p in python_helpers() if str(p.relative_to(ROOT)) not in txt]
        if missing:
            lines += ["Root-Helfer ohne Messung (kein Test startet sie):", *(f"  {m}" for m in missing), ""]
    js = js_report()
    if js:
        lines.append("== JavaScript (Browser-Tests, Chromium) – gelaufen / Zeichen Code, Zeilen nie gelaufen")
        for name, hit, total, gaps in sorted(js, key=lambda x: x[1] / max(1, x[2])):
            shown = ", ".join(f"{a}" if a == b else f"{a}-{b}" for a, b in gaps[:12]) + (" …" if len(gaps) > 12 else "")
            lines.append(f"{name:42} {100 * hit / max(1, total):5.1f} %   {shown}")
        static = {str(p.relative_to(ROOT)) for p in (ROOT / "static").rglob("*.js") if "vendor" not in p.parts}
        never = sorted(static - {x[0] for x in js})
        if never:
            lines += ["", "JavaScript, das in keinem Browser-Test lief:", *(f"  {n}" for n in never)]
    if not lines:
        print("Keine Messung gefunden – zuerst ohne --nur-bericht laufen lassen.")
        return 1
    (OUT / "bericht.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nBericht: {OUT / 'bericht.txt'}  ·  Python zeilengenau: {OUT / 'html' / 'index.html'}")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--nur-bericht"]:
        return report()
    code = measure(argv)
    rc = report()                                           # Bericht auch, wenn Tests scheiterten
    return code or rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
