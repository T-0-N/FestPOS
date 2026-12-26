"""Schrift für alle PDFs (R67): Die eingebaute Helvetica von reportlab kennt nur Westeuropäisch (WinAnsi) – «č», «ş»,
«ł» oder «ő» in einem Produkt-, Geräte- oder Personennamen erschienen als schwarzes Kästchen, auch im Kassenbuch.

Darum stehen unter den Namen «Helvetica» und «Helvetica-Bold» TrueType-Schriften mit breitem Zeichensatz: DejaVu Sans
(auf dem Pi immer installiert, Paket fonts-dejavu-core in deploy/os-pakete.txt). Nur wo sie fehlt (Entwicklung),
nimmt FestPOS Bitstream Vera, die reportlab selbst mitbringt – sie kennt Westeuropäisch und einen Teil von
Mitteleuropäisch (č, ş, ł, Ł), aber z.B. nicht ő, ź, ę, ń, ś, ż. So gilt es für jedes PDF, auch für Tabellen und Absätze
mit der Standardschrift, ohne dass jedes Modul die Schrift kennen muss.
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path

log = logging.getLogger("festpos")

DEJAVU = Path("/usr/share/fonts/truetype/dejavu")
_lock = threading.Lock()
_done: str | None = None


def _files(search: Path | None = None) -> tuple[Path, Path]:
    d = DEJAVU if search is None else search
    if (d / "DejaVuSans.ttf").is_file() and (d / "DejaVuSans-Bold.ttf").is_file():
        return d / "DejaVuSans.ttf", d / "DejaVuSans-Bold.ttf"
    import reportlab
    rl = Path(reportlab.__file__).parent / "fonts"
    return rl / "Vera.ttf", rl / "VeraBd.ttf"


def setup() -> str:
    """Einmal pro Prozess: «Helvetica» und «Helvetica-Bold» auf die TrueType-Schrift umstellen. -> verwendete Datei"""
    global _done
    with _lock:
        if _done is not None:
            return _done
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        regular, bold = _files()
        try:
            pdfmetrics.registerFont(TTFont("Helvetica", str(regular)))
            pdfmetrics.registerFont(TTFont("Helvetica-Bold", str(bold)))
            _done = regular.name
        except Exception as e:                              # noqa: BLE001 – dann bleibt die eingebaute Helvetica
            log.warning("PDF-Schrift %s nicht geladen: %s", regular, e)
            _done = ""
        return _done

# -- QR-Rechnung: echte Helvetica ---------------------------------------------------------------------------------
# Für den Zahlteil sind nur Arial, Frutiger, Helvetica und Liberation Sans zugelassen (Style Guide QR-Rechnung) – dort
# bleibt die eingebaute Helvetica; Zeichen ausserhalb WinAnsi werden umschrieben (Č -> C), statt als Kästchen.
STANDARD = {"Helvetica": "FestPOS-Helvetica", "Helvetica-Bold": "FestPOS-Helvetica-Bold"}
_SPECIAL = str.maketrans({"ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "ħ": "h", "Ħ": "H", "ı": "i", "ŀ": "l", "Ŀ": "L"})


def latin(text: str) -> str:
    """Text für die eingebaute Helvetica (WinAnsi): «Čapek» -> «Capek», «Łódź» -> «Lódz», Unbekanntes -> «?»."""
    import unicodedata
    out = []
    for ch in str(text).translate(_SPECIAL):
        try:
            ch.encode("cp1252")
            out.append(ch)
            continue
        except UnicodeEncodeError:
            pass
        base = "".join(x for x in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(x))
        try:
            base.encode("cp1252")
            out.append(base or "?")
        except UnicodeEncodeError:
            out.append("?")
    return "".join(out)


def standard_canvas(*args, **kwargs):
    """reportlab-Canvas mit der eingebauten Helvetica (QR-Rechnung): setFont nimmt «Helvetica»/«Helvetica-Bold» wie
    bisher, gezeichnet wird mit der echten Schrift; Text wird mit latin() umgeschrieben."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfgen import canvas
    for alias, face in STANDARD.items():
        if face not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(pdfmetrics.Font(face, alias, "WinAnsiEncoding"))

    class _Canvas(canvas.Canvas):
        def setFont(self, psfontname, size, leading=None):          # noqa: N802 (reportlab)
            super().setFont(STANDARD.get(psfontname, psfontname), size, leading)

        def drawString(self, x, y, text, *a, **kw):                  # noqa: N802
            return super().drawString(x, y, latin(text), *a, **kw)

        def drawRightString(self, x, y, text, *a, **kw):             # noqa: N802
            return super().drawRightString(x, y, latin(text), *a, **kw)

        def drawCentredString(self, x, y, text, *a, **kw):           # noqa: N802
            return super().drawCentredString(x, y, latin(text), *a, **kw)

        def stringWidth(self, text, fontName=None, fontSize=None):   # noqa: N802
            return super().stringWidth(latin(text), STANDARD.get(fontName, fontName) if fontName else None, fontSize)
    return _Canvas(*args, **kwargs)


setup()
