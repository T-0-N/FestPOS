"""T54: MWST-Nummer prüfen – Form CHE-123.456.789 MWST und Prüfziffer, nur als Warnung (Speichern geht trotzdem)."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.test_api import AUTH

CASES = [("", None), ("CHE-116.281.710 MWST", None), ("che-116.281.710 mwst", None), ("CHE116281710 TVA", None),
         ("CHE-116.281.710", "suffix"), ("CHE-116.281.711 MWST", "checksum"), ("123", "format"),
         ("CHE-116.281.71 MWST", "format")]


def test_uid_problem():
    from app.ledger_base import uid_problem
    for number, want in CASES:
        assert uid_problem(number) == want, number


def test_vat_get_reports_problem_but_saves(client):
    r = client.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": "CHE-116.281.711 MWST"})
    assert r.status_code == 200 and r.json()["number"] == "CHE-116.281.711 MWST"
    assert r.json()["number_problem"] == "checksum"
    r = client.put("/api/admin/vat", auth=AUTH, json={"enabled": True, "number": "CHE-116.281.710 MWST"})
    assert r.json()["number_problem"] is None


@pytest.mark.skipif(not shutil.which("node"), reason="node fehlt")
def test_js_same_as_python():
    src = (Path(__file__).resolve().parent.parent / "static" / "admin" / "kasse.js").read_text()
    fn = re.search(r"export function uidProblem\(number\) \{.*?\n\}\n", src, re.S).group(0).replace("export ", "")
    js = fn + f"console.log(JSON.stringify({json.dumps([c[0] for c in CASES])}.map(uidProblem)));"
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [c[1] for c in CASES]
