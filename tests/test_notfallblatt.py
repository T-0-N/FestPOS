"""docs/notfallblatt.html: genau eine Seite A4, und die Knöpfe heissen wie in der App."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
BLATT = ROOT / "docs" / "notfallblatt.html"


def test_words_match_the_app():
    text = re.sub(r"<[^>]+>", "", BLATT.read_text(encoding="utf-8"))
    de = json.loads((ROOT / "app/i18n/de.json").read_text(encoding="utf-8"))
    for key in ("app.nb.send", "app.history.title", "app.history.waiting", "app.status.srv_off"):
        assert de[key] in text, f"{key}: «{de[key]}» fehlt auf dem Notfallblatt"


def test_prints_on_one_page(tmp_path):
    sync = pytest.importorskip("playwright.sync_api")
    with sync.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except sync.Error:
            pytest.skip("Chromium fehlt")
        page = b.new_page()
        page.goto(BLATT.as_uri())
        pdf = page.pdf(prefer_css_page_size=True)
        b.close()
    assert len(re.findall(rb"/Type\s*/Page\b", pdf)) == 1
