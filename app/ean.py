"""T67: Strichcode pro Produkt (EAN-13, EAN-8, UPC-A, GTIN-14).

Gespeichert wird nur die Ziffernfolge (ohne Leerzeichen), eindeutig über alle Produkte. Die Prüfziffer wird geprüft,
damit ein Tippfehler in der Verwaltung nicht still ein falsches Produkt verknüpft. Am Handheld erkennt der Scanner
(Chrome BarcodeDetector) den Code und legt das Produkt in die Bestellung.
"""
from __future__ import annotations

import re

from .i18n import t

LENGTHS = (8, 12, 13, 14)


def check_digit_ok(code: str) -> bool:
    """GTIN-Prüfziffer (gilt für EAN-8, UPC-A, EAN-13 und GTIN-14)."""
    digits = [int(c) for c in code]
    body, check = digits[:-1], digits[-1]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def clean(raw: str | None) -> str | None:
    """Eingabe -> gespeicherter Wert. Leer = kein Strichcode (None). Ungültig: ValueError mit Meldung."""
    s = re.sub(r"[\s'’.-]", "", raw or "")
    if not s:
        return None
    if not (s.isascii() and s.isdigit()) or len(s) not in LENGTHS:
        raise ValueError(t("err.product.ean_format", value=(raw or "")[:30]))
    if not check_digit_ok(s):
        raise ValueError(t("err.product.ean_check", value=s))
    return s
