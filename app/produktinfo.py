"""Allergene (T56) und Altersgrenze (T57) pro Produkt.

Allergene: die 14 Hauptallergene (Lebensmittelinformationsverordnung, Anhang 6), gespeichert als Codes mit Komma
(«gluten,milk»; NULL = keine Angabe, "" = ausdrücklich keine). Altersgrenze: NULL, 16 oder 18 Jahre.
Die Angaben pflegt und verantwortet der Betreiber (T47); FestPOS zeigt sie nur an und erinnert – die Kontrolle des
Alters bleibt beim Personal. Aushang als PDF für den Stand.
"""
from __future__ import annotations

import io

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import pdf_font  # noqa: F401  (Schrift für alle Zeichen in den PDFs, R67)
from . import ledger_base as lb
from .core import admin, current_user, db, rt
from .i18n import t
from .store import Store, now_iso

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

# Code -> Text (Schlüssel ausgeschrieben, damit i18n_check sie findet)
ALLERGENS = {
    "gluten": "common.allergen.gluten", "crustaceans": "common.allergen.crustaceans", "eggs": "common.allergen.eggs",
    "fish": "common.allergen.fish", "peanuts": "common.allergen.peanuts", "soy": "common.allergen.soy",
    "milk": "common.allergen.milk", "nuts": "common.allergen.nuts", "celery": "common.allergen.celery",
    "mustard": "common.allergen.mustard", "sesame": "common.allergen.sesame", "sulphites": "common.allergen.sulphites",
    "lupin": "common.allergen.lupin", "molluscs": "common.allergen.molluscs",
}
AGES = (16, 18)
# weitere Schreibweisen beim CSV-Import
ALIASES = {"glutenhaltiges getreide": "gluten", "weizen": "gluten", "ei": "eggs", "nüsse": "nuts", "nuesse": "nuts",
           "schalenfrüchte": "nuts", "schwefeldioxid": "sulphites", "sulfite": "sulphites", "lupine": "lupin",
           "krebs": "crustaceans", "muscheln": "molluscs", "erdnuss": "peanuts", "laktose": "milk"}


def norm(codes: list[str] | None) -> str | None:
    """Liste -> gespeicherter Text in fester Reihenfolge; None = keine Angabe. Unbekannte Codes: ValueError."""
    if codes is None:
        return None
    bad = [c for c in codes if c not in ALLERGENS]
    if bad:
        raise ValueError(", ".join(bad))
    return ",".join(c for c in ALLERGENS if c in set(codes))


def codes(text: str | None) -> list[str] | None:
    return None if text is None else [c for c in text.split(",") if c in ALLERGENS]


def names(text: str | None, lang: str | None = None) -> str:
    return ", ".join(t(ALLERGENS[c], lang) for c in codes(text) or [])


# «ausdrücklich keine» in allen Sprachen der Oberfläche (die Fehlermeldung nennt das Wort der eigenen Sprache)
NONE_WORDS = ("keine", "kein", "-", "–", "none", "0", "aucun", "aucune", "nessuno", "nessuna", "ingüns", "ingüna")


def parse_text(s: str) -> str | None:
    """CSV-Zelle -> gespeicherter Text. Leer = keine Angabe, «keine»/«-» = ausdrücklich keine, sonst Codes oder
    deutsche Namen mit Komma oder |. Unbekanntes: ValueError."""
    v = s.strip()
    if not v:
        return None
    if v.lower() in NONE_WORDS:
        return ""
    by_name = {t(k, "de").lower(): c for c, k in ALLERGENS.items()} | ALIASES
    out, bad = [], []
    for part in v.replace("|", ",").split(","):
        p = part.strip().lower()
        if not p:
            continue
        c = p if p in ALLERGENS else by_name.get(p)
        (out.append(c) if c else bad.append(part.strip()))
    if bad:
        raise ValueError(t("err.allergen.unknown", value=", ".join(bad),
                           known=", ".join(t(k, "de") for k in ALLERGENS.values())))
    return norm(out)


def to_text(stored: str | None) -> str:
    """Für den CSV-Export: deutsche Namen, «keine» für ausdrücklich keine, leer für keine Angabe."""
    if stored is None:
        return ""
    return names(stored, "de") if stored else "keine"


def parse_age(s: str) -> int | None:
    v = s.strip().lower().removeprefix("ab").strip()
    if v in ("", "0", "-", "nein"):
        return None
    if v.isdigit() and int(v) in AGES:
        return int(v)
    raise ValueError(t("err.allergen.age", value=s))


class InfoIn(BaseModel):
    allergens: list[str] | None = Field(default=None, max_length=14)   # None = keine Angabe
    min_age: int | None = None


@admin_router.put("/products/{pid}/info")
async def product_info(pid: int, i: InfoIn, request: Request):
    try:
        al = norm(i.allergens)
    except ValueError as e:
        raise HTTPException(422, t("err.allergen.unknown", value=str(e), known=", ".join(ALLERGENS))) from e
    if i.min_age is not None and i.min_age not in AGES:
        raise HTTPException(422, t("err.allergen.age", value=str(i.min_age)))
    who = (current_user(request) or {}).get("name")
    res = await db(rt.store.batch, [("UPDATE products SET allergens=?, min_age=? WHERE id=?", (al, i.min_age, pid)),
                                    lb.audit_stmt(who, "product_info", product=pid, allergens=al, min_age=i.min_age)])
    if not res[0].rows_affected:
        raise HTTPException(404)
    return {"ok": True, "allergens": codes(al), "min_age": i.min_age}


def poster_pdf(store: Store) -> bytes:
    """Aushang: aktive Produkte nach Kategorie mit Allergenen und Altersgrenze."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen import canvas

    rows = store.query("SELECT p.name, p.allergens, p.min_age, c.name AS category FROM products p "
                       "LEFT JOIN categories c ON c.id=p.category_id WHERE p.active=1 ORDER BY c.sort, c.name, p.sort, p.name")
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(t("admin.allergen.poster_title"))
    W, H = A4
    left, right = 18 * mm, W - 18 * mm
    y = [H - 22 * mm]

    def line(s: str, size: float = 10, bold: bool = False, x: float = 0) -> None:
        font = "Helvetica-Bold" if bold else "Helvetica"
        for part in simpleSplit(s, font, size, right - left - x) or [""]:
            if y[0] < 20 * mm:
                c.showPage()
                y[0] = H - 22 * mm
            c.setFont(font, size)
            c.drawString(left + x, y[0], part)
            y[0] -= size * 1.35

    line(t("admin.allergen.poster_title"), 20, True)
    line(store.setting("event_name", "") or "", 12)
    y[0] -= 6
    cat = object()
    for r in rows:
        if r["category"] != cat:
            cat = r["category"]
            y[0] -= 4
            line(cat or "–", 12.5, True)
        info = names(r["allergens"]) if r["allergens"] else (t("admin.allergen.none") if r["allergens"] == ""
                                                              else t("admin.allergen.unknown"))
        age = f" · {t('common.age.limit', age=r['min_age'])}" if r["min_age"] else ""
        line(f"{r['name']}: {info}{age}", 10.5, x=4 * mm)
    y[0] -= 8
    line(t("admin.allergen.poster_foot", at=now_iso()[:10]), 8.5)
    c.save()
    return buf.getvalue()


@admin_router.get("/export/allergene.pdf")
async def export_poster():
    data = await db(poster_pdf, rt.store)
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="festpos-allergene.pdf"'})
