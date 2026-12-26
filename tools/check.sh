#!/bin/bash
# FestPOS – alle Prüfungen wie in der CI: Lint (ruff, shellcheck, JavaScript-Syntax), Sprachdateien und Tests (pytest).
#
#   tools/check.sh                alles
#   tools/check.sh --schnell      ohne die langsamen Cluster-Tests mit echtem rqlite
#   tools/check.sh -j 16          Tests in 16 Prozessen (auch: FESTPOS_TEST_PROZESSE=16); -j 1 = nacheinander
#
# Die Tests laufen parallel (pytest-xdist): ohne Angabe 2 Prozesse pro Kern, höchstens 16 – viele Tests warten auf
# Testserver, Browser oder Cluster, darum mehr Prozesse als Kerne. Mehr Kerne = schneller.
#
# Voraussetzungen: pip install --require-hashes -r requirements.txt, dann unter Linux
# pip install --require-hashes --no-deps -r requirements-dev-linux.txt (sonst pip install -r requirements-dev.txt),
# ausserdem die Programme shellcheck, node (JS-Syntax) und openssl; rqlited im PATH oder RQLITED=/pfad.
set -euo pipefail
cd "$(dirname "$0")/.."
fehler=0
schnell=0
prozesse=${FESTPOS_TEST_PROZESSE:-}
while [ $# -gt 0 ]; do
  case "$1" in
    --schnell) schnell=1 ;;
    -j) prozesse=${2:-}; shift ;;
    -j*) prozesse=${1#-j} ;;
    *) echo "unbekannt: $1 (erlaubt: --schnell, -j N)"; exit 2 ;;
  esac
  shift
done
if [ -z "$prozesse" ]; then
  kerne=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 2)
  prozesse=$((kerne * 2)); [ "$prozesse" -gt 16 ] && prozesse=16
fi
case "$prozesse" in ''|*[!0-9]*) echo "-j braucht eine Zahl"; exit 2 ;; esac
schritt() { echo; echo "==> $*"; }

schritt "ruff"
# Alle Python-Skripte unter deploy/ (am Shebang erkannt): ein neuer Root-Helfer fällt nicht durch die Maschen (R109)
deploy_py=$(for f in deploy/*; do if [ -f "$f" ] && head -n1 "$f" | grep -q '^#!.*python'; then echo "$f"; fi; done)
# shellcheck disable=SC2086
ruff check app tests tools $deploy_py deploy/pi-gen/os_list.py || fehler=1

schritt "mypy (Kassen-Module)"
if python3 -m mypy --version >/dev/null 2>&1; then
  python3 -m mypy || fehler=1
else
  echo "mypy fehlt – pip install -r requirements-dev.txt"; fehler=1
fi

schritt "shellcheck"
if command -v shellcheck >/dev/null; then
  shellcheck -S warning deploy/*.sh deploy/festpos-rqlited deploy/festpos-notfall deploy/festpos-zuruecksetzen \
    deploy/festpos-zertifikate deploy/festpos-haertung deploy/festpos-name tools/*.sh deploy/pi-gen/*.sh deploy/pi-gen/stage-festpos/*.sh \
    deploy/pi-gen/stage-festpos/*/*.sh || fehler=1
else
  echo "shellcheck fehlt – übersprungen"; fehler=1
fi

schritt "Testregeln"
# Strenge CSP: in Browser-Tests nie page.wait_for_function, sondern _until aus tests/test_browser_receipt.py
if grep -n '\.wait_for_function(' tests/*.py; then
  echo "wait_for_function in den Tests: _until(page, js) verwenden"; fehler=1
fi

schritt "Sprachdateien"
python3 tools/i18n_check.py || fehler=1

schritt "Doku-Verweise"
python3 tools/doku_verweise.py || fehler=1     # «siehe …» zeigt auf eine Überschrift, die es gibt

schritt "JavaScript-Syntax"
if command -v node >/dev/null; then
  for f in static/*.js static/app/*.js static/gast/*.js; do node --check "$f" || fehler=1; done
  # Skripte einer Seite teilen sich die globalen Namen (t, $ …): zusammen prüfen, sonst fällt eine doppelte
  # Deklaration erst im Browser auf
  app_skripte=$(grep -o '<script src="[^"]*"' static/index.html | sed 's/<script src="//; s/"$//' | tr '\n' ' ')
  for seite in "$app_skripte" "status-frame.js i18n.js status.js" "common.js i18n.js kds.js" "common.js i18n.js kunde.js"; do
    (cd static && cat $seite) | node --check --input-type=commonjs - || { echo "Seite: $seite"; fehler=1; }
  done
  # Verwaltung: ES-Module (jedes hat seinen eigenen Namensraum)
  for f in static/admin/*.js; do node --check --input-type=module - < "$f" || { echo "Modul: $f"; fehler=1; }; done
  for f in static/*.html; do         # eingebettete Skripte
    python3 - "$f" <<'PY' | node --check --input-type=commonjs - || fehler=1
import re, sys
print("\n".join(re.findall(r"<script>(.*?)</script>", open(sys.argv[1], encoding="utf-8").read(), re.S)))
PY
  done
else
  echo "node fehlt – übersprungen"
fi
# Imports und Exports der Verwaltung (vergessener Import, Zuweisung an einen importierten Namen …)
python3 tools/js_module_check.py static/admin || fehler=1

# Nur im Entwicklungs-Repo (dort gibt es .oeffentlich/): nichts Privates in Dateien, die veröffentlicht werden
if [ -f .oeffentlich/pruefen.py ]; then
  schritt "Veröffentlichung"
  python3 .oeffentlich/pruefen.py || fehler=1
fi

parallel=()
if [ "$prozesse" -gt 1 ]; then
  if python3 -c "import xdist" 2>/dev/null; then
    parallel=(-n "$prozesse" --dist loadfile)      # eine Testdatei bleibt in einem Prozess (gemeinsame Testserver)
  else
    echo "pytest-xdist fehlt (pip install -r requirements-dev.txt) – Tests laufen nacheinander"
  fi
fi
schritt "pytest${parallel:+ ($prozesse Prozesse)}"
if [ "$schnell" = 1 ]; then
  python3 -m pytest -q "${parallel[@]}" -k "not cluster and not rqlited_wrapper and not rqlite" || fehler=1
else
  python3 -m pytest -q "${parallel[@]}" || fehler=1
fi

echo
if [ "$fehler" = 0 ]; then echo "ALLES OK"; else echo "FEHLER (siehe oben)"; fi
exit "$fehler"
