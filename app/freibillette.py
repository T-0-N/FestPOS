"""Freibillette (T88): Eintritt für Gönnerinnen und Gönner – meist ohne Namen, für eine oder mehrere Personen.

Verwaltung › Ticketing › Freibillette (Recht «tickets»):
  * Ausgeben: Anzahl, Eintritte pro Freibillett, gültig für alle Vorstellungen oder eine; Namen nur auf Wunsch.
    Liste mit Status (offen, eingelöst, gesperrt), Sperren/Entsperren, Liste als Excel.
  * Gestaltung: ein Baukasten wie beim Bon (app/bon_design.py) – Bausteine in Reihenfolge, Vorschau, Eigenschaften.
    Format A6 quer (Standard), A6 hoch oder Etikette 105 × 48 mm; QR-Code links, rechts oder unten.
  * Drucken: PDF für den normalen Drucker – einzeln, A4 mit 4 Stück zum Schneiden oder Etikettenbogen mit 12;
    Verschiebung in mm und eine Testseite für vorgestanzte Bogen.

Fälschungssicher: jedes Freibillett hat einen zufälligen Code (96 Bit, wie die Tickets, «festpos-free:<Code>» im QR).
Geprüft wird immer online (Einlass, app/tickets.check_code); der erste Scan entwertet es für alle Eintritte
zusammen. Die gedruckte Nummer dient nur zum Wiederfinden und sagt nichts über den Code.

Layout: layout() rechnet die Karte einmal in Millimetern aus (Textzeilen mit den Schriftbreiten von reportlab) und
gibt Zeichenbefehle zurück. Daraus entstehen das PDF (pdf()) und die Vorschau in der Verwaltung (SVG im Browser) –
die Vorschau zeigt also genau, was gedruckt wird.

Vorbereitet für später: ticket_seats.free_id (ein Platz an der Ticketkasse für ein Freibillett, Kategorie CHF 0.00).
"""
from __future__ import annotations

import copy
import io
import json
import re
import secrets
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from . import pdf_font  # noqa: F401  (Schrift für alle Zeichen in den PDFs, R67)
from . import ledger_base as lb
from .bon_design import DesignError, _block, _flag, _seg, _text, _value
from .core import admin, current_user, db, rt
from .i18n import t
from .store import Store, StoreError, now_iso

admin_router = APIRouter(prefix="/api/admin/tickets/free", dependencies=[Depends(admin)])

PREFIX = "festpos-free:"
KEY = "free_design"
MAX_CREATE = 500                          # Freibillette pro Erstellen
MAX_ENTRIES = 20                          # Eintritte pro Freibillett
MAX_PDF = 1000
MAX_BLOCKS = 30
NAME_RE = re.compile(r"[\x00-\x1f\x7f<>]")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
PT = 25.4 / 72                            # 1 pt in mm
FONT, BOLD = "Helvetica", "Helvetica-Bold"

FORMATS = {"a6q": (148.0, 105.0), "a6h": (105.0, 148.0), "label": (105.0, 48.0)}
QR_MM = {"a6q": {"s": 32, "m": 40, "l": 48}, "a6h": {"s": 30, "m": 38, "l": 46}, "label": {"s": 26, "m": 32, "l": 36}}
MARGIN = {"a6q": 6.0, "a6h": 6.0, "label": 4.0}
ACCENTS = {"green": "#019724", "black": "#000000"}
SHEETS = {"a6q": ("single", "a4x4"), "a6h": ("single", "a4x4"), "label": ("labels", "single")}
TEXT_PT = {"s": 8, "1": 10, "2": 14, "3": 20, "4": 28}
ENTRY_PT = {"2": 14, "3": 18, "4": 24}
LOGO_MM = {"s": 10, "m": 15, "l": 24}
STATE_KEY = {"open": "srv.free.st_open", "used": "srv.free.st_used", "blocked": "srv.free.st_blocked"}
MIN_SCALE = 0.4
GAP = 1.6                                 # mm zwischen den Bausteinen

ALIGN = [["left", "admin.bon.o.left"], ["center", "admin.bon.o.center"], ["right", "admin.bon.o.right"]]
P_ALIGN = _seg("align", "admin.bon.p.align", "left", ALIGN)
SIZES = {"s": "admin.free.o.size_s", "1": "admin.free.o.size_1", "2": "admin.free.o.size_2", "3": "admin.free.o.size_3",
         "4": "admin.free.o.size_4"}


def _sizes(*vals: str) -> list:
    return [[v, SIZES[v]] for v in vals]


SCHEMA = {
    "qr": _block("admin.free.blk.qr", "admin.free.blk.qr_hint", [
        _seg("size", "admin.bon.p.size", "m", [["s", "admin.bon.o.qr_s"], ["m", "admin.bon.o.qr_m"],
                                               ["l", "admin.bon.o.qr_l"]])], req=True, fixed="top"),
    "logo": _block("admin.bon.blk.logo", "admin.free.blk.logo_hint", [
        _seg("size", "admin.bon.p.size", "m", [["s", "admin.bon.o.qr_s"], ["m", "admin.bon.o.qr_m"],
                                               ["l", "admin.bon.o.qr_l"]]), P_ALIGN]),
    "entries": _block("admin.free.blk.entries", "admin.free.blk.entries_hint", [
        _seg("size", "admin.bon.p.size", "4", [["2", "admin.free.o.size_2"], ["3", "admin.free.o.size_3"],
                                               ["4", "admin.free.o.size_4"]]),
        _flag("frame", "admin.free.p.frame", True), _flag("invert", "admin.bon.p.invert", False),
        _text("one", "admin.free.p.one", 40, placeholder="admin.free.ph_one"),
        _text("many", "admin.free.p.many", 40, placeholder="admin.free.ph_many"), P_ALIGN], req=True),
    "valid": _block("admin.free.blk.valid", "admin.free.blk.valid_hint", [
        _text("text", "admin.free.p.valid", 60, placeholder="admin.free.ph_valid"),
        _seg("size", "admin.bon.p.size", "2", _sizes("s", "1", "2", "3")), _flag("bold", "admin.bon.p.bold", True),
        P_ALIGN], req=True),
    "name": _block("admin.free.blk.name", "admin.free.blk.name_hint", [
        _text("text", "admin.free.p.name", 60, placeholder="admin.free.ph_name"),
        _seg("size", "admin.bon.p.size", "2", _sizes("s", "1", "2", "3")), _flag("bold", "admin.bon.p.bold", True),
        P_ALIGN]),
    "text": _block("admin.bon.blk.text", "admin.free.blk.text_hint", [
        _text("text", "admin.bon.p.text", 240, 4), _seg("size", "admin.bon.p.size", "1", _sizes("s", "1", "2", "3", "4")),
        _flag("bold", "admin.bon.p.bold", False), _flag("accent", "admin.free.p.accent", False), P_ALIGN],
        add=True, most=10),
    "rule": _block("admin.bon.blk.rule", "admin.free.blk.rule_hint", [
        _flag("dash", "admin.free.p.dash", False)], add=True, most=5),
    "space": _block("admin.bon.blk.space", "admin.free.blk.space_hint", [
        _seg("lines", "admin.bon.p.lines", "fill", [["1", "admin.bon.o.one"], ["2", "admin.bon.o.two"],
                                                     ["fill", "admin.free.o.fill"]])], add=True, most=5),
    "image": _block("admin.bon.blk.image", "admin.bon.blk.image_hint", [
        {"k": "image", "t": "image", "l": "admin.bon.p.image", "d": None},
        _seg("width", "admin.bon.p.width", "12", [["13", "admin.bon.o.w13"], ["12", "admin.bon.o.w12"],
                                                  ["1", "admin.free.o.w1"]]), P_ALIGN], add=True, most=2),
}
TOP = {"format": "a6q", "qr": "left", "accent": "green", "bar": True}


def _txt(key: str, **kw) -> dict:
    return {"text": t(key, **kw)}


def _blocks(spec: list[tuple[str, dict]]) -> list[dict]:
    out = []
    for typ, vals in spec:
        s = SCHEMA[typ]
        out.append({"type": typ, "on": vals.pop("on", s["on"]),
                    **{p["k"]: copy.deepcopy(p["d"]) for p in s["props"]}, **vals})
    return out


def _event(store: Store) -> str:
    return (store.setting("event_name", "") or "").strip()


def template(store: Store | None, name: str) -> dict:
    """Vorlagen: standard | logo (grosses Logo) | plain (schlicht, schwarz)."""
    ev = _event(store) if store else ""
    title = t("srv.free.title")
    if name == "logo":
        top = {**TOP}
        spec = [("qr", {}), ("logo", {"size": "l", "align": "center", "on": True}),
                ("text", {**_txt("srv.free.title"), "size": "3", "bold": True, "align": "center"}),
                ("entries", {"align": "center"}), ("valid", {"align": "center"}), ("name", {"align": "center"}),
                ("space", {}), ("text", {**_txt("srv.free.thanks"), "bold": True, "align": "center"})]
    elif name == "plain":
        top = {**TOP, "accent": "black", "bar": False}
        spec = [("qr", {"size": "l"}), ("text", {"text": title, "size": "3", "bold": True}),
                ("text", {"text": ev, "size": "1"}) if ev else ("space", {"lines": "1"}),
                ("entries", {"size": "3"}), ("valid", {"size": "1", "bold": False}), ("name", {"size": "1"}),
                ("space", {}), ("text", {**_txt("srv.free.hint"), "size": "s"})]
    else:
        top = {**TOP}
        spec = [("qr", {}), ("logo", {"size": "s", "align": "right", "on": False}),
                ("text", {"text": title, "size": "4", "bold": True}),
                ("text", {"text": ev, "size": "2", "bold": True, "accent": True}) if ev else ("space", {"lines": "1"}),
                ("entries", {}), ("valid", {}), ("name", {}), ("space", {}),
                ("text", {**_txt("srv.free.thanks"), "size": "1", "bold": True}),
                ("text", {**_txt("srv.free.hint"), "size": "s"})]
    return {"version": 1, **top, "blocks": _blocks(spec)}


TEMPLATES = {"standard": "admin.free.tpl.standard", "logo": "admin.free.tpl.logo", "plain": "admin.free.tpl.plain"}


def clean(d: dict | None, strict: bool = True) -> dict:
    """Gestaltung prüfen (strict: Fehler -> DesignError) bzw. reparieren (gespeicherte Einstellung lesen). Fehlende
    PFLICHT-Bausteine ergänzt, der QR-Code steht immer zuerst (er hat seinen eigenen Platz)."""
    if not isinstance(d, dict):
        if strict:
            raise DesignError("design")
        d = {}
    out: dict = {"version": 1}
    for k, ok in (("format", lambda v: isinstance(v, str) and v in FORMATS),
                  ("qr", lambda v: isinstance(v, str) and v in ("left", "right", "bottom")),
                  ("accent", lambda v: isinstance(v, str) and (v in ACCENTS or HEX_RE.match(v))),
                  ("bar", lambda v: isinstance(v, bool))):
        v = d.get(k, TOP[k])
        if not ok(v):
            if strict:
                raise DesignError(k)
            v = TOP[k]
        out[k] = v.lower() if k == "accent" else v
    blocks = d.get("blocks")
    if not isinstance(blocks, list) or len(blocks) > MAX_BLOCKS:
        if strict:
            raise DesignError("blocks")
        blocks = []
    res: list[dict] = []
    count: dict[str, int] = {}
    for raw in blocks:
        typ = raw.get("type") if isinstance(raw, dict) else None
        s = SCHEMA.get(typ) if isinstance(typ, str) else None
        if s is None:
            if strict:
                raise DesignError(str(typ))
            continue
        count[typ] = count.get(typ, 0) + 1
        if count[typ] > s["max"]:
            if strict:
                raise DesignError(typ)
            continue
        on = raw.get("on", True)
        if not isinstance(on, bool) or (s["req"] and not on):
            if strict:
                raise DesignError(typ)
            on = True
        blk = {"type": typ, "on": on}
        for p in s["props"]:
            blk[p["k"]] = _value(p, raw.get(p["k"]), strict)
        res.append(blk)
    have = {b["type"] for b in res}
    for typ in ("entries", "valid", "name", "logo"):     # fehlende ergänzen (nicht PFLICHT: ausgeblendet)
        if typ not in have:
            blk = _blocks([(typ, {})])[0]
            blk["on"] = SCHEMA[typ]["req"]
            res.append(blk)
    qr = [b for b in res if b["type"] == "qr"] or _blocks([("qr", {})])
    out["blocks"] = qr[:1] + [b for b in res if b["type"] != "qr"]
    return out


def load(store: Store) -> dict:
    raw = store.setting(KEY, "")
    if not raw:
        return template(store, "standard")
    try:
        return clean(json.loads(raw), strict=False)
    except ValueError:
        return template(store, "standard")


def image_ids(d: dict) -> set[str]:
    return {b["image"] for b in d["blocks"] if b["type"] == "image" and b.get("on") and isinstance(b.get("image"), str)}


def logo_id(store: Store) -> str | None:
    from . import bon_design
    return bon_design.logo_id(store)


def image_sizes(store: Store, d: dict) -> dict[str, tuple[int, int]]:
    """Breite und Höhe der Bilder (Pixel) – fürs Layout. Fehlt Pillow oder das Bild: nicht gezeichnet."""
    from . import bon_design
    ids = set(image_ids(d))
    if any(b["type"] == "logo" and b["on"] for b in d["blocks"]):
        lid = logo_id(store)
        if lid:
            ids.add(lid)
    out = {}
    for i in ids:
        im = bon_design.logo_image(store, i)
        if im is not None:
            out[i] = im.size
    return out


# -- Layout ------------------------------------------------------------------------------------------------------
def _width(text: str, size: float, bold: bool) -> float:
    from reportlab.pdfbase.pdfmetrics import stringWidth
    return stringWidth(text, BOLD if bold else FONT, size) * PT


def _wrap(text: str, size: float, bold: bool, width: float) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for word in para.split(" "):
            cand = f"{cur} {word}" if cur else word
            if _width(cand, size, bold) <= width or not cur:
                cur = cand
            else:
                lines.append(cur)
                cur = word
            while _width(cur, size, bold) > width and len(cur) > 1:      # zu langes Wort: hart umbrechen
                n = len(cur)
                while n > 1 and _width(cur[:n], size, bold) > width:
                    n -= 1
                lines.append(cur[:n])
                cur = cur[n:]
        lines.append(cur)
    return lines


def _ax(align: str, x: float, w: float, inner: float) -> float:
    return x + (w - inner if align == "right" else (w - inner) / 2 if align == "center" else 0)


def color_of(d: dict) -> str:
    return ACCENTS.get(d["accent"], d["accent"])


def sample(store: Store | None = None) -> dict:
    """Beispiel für Vorschau und Testseite."""
    return {"nr": 12, "code": "festpos-free:Beispiel-0012", "entries": 2, "show": t("srv.free.all_shows"),
            "name": ""}


def layout(d: dict, card: dict, *, logo: str | None = None, sizes: dict | None = None) -> dict:
    """Karte in mm (Ursprung oben links). card: {nr, code, entries, show, name}. -> {w, h, ops, hits, overflow, scale}.
    ops: rect / line / text (y = Grundlinie, s in pt) / qr / img. Passt der Inhalt nicht (z.B. eine Gestaltung für A6
    auf der Etikette), wird alles ausser dem QR-Code verkleinert (scale < 1, höchstens bis 0.4)."""
    k = 1.0
    for _ in range(6):
        lay = _layout(d, card, logo, sizes or {}, k)
        if not lay["overflow"] or k <= MIN_SCALE:
            return lay
        k = max(MIN_SCALE, k * min(0.95, lay["room"] / lay["used"]))
    return lay


def _layout(d: dict, card: dict, logo: str | None, sizes: dict, k: float) -> dict:
    fmt = d["format"]
    W, H = FORMATS[fmt]
    m = MARGIN[fmt]
    acc = color_of(d)
    ops: list[dict] = []
    hits: list[dict] = []
    blocks = d["blocks"]
    qrb = blocks[0]
    q = float(QR_MM[fmt][qrb.get("size") or "m"])
    bar = 3.0 if d["bar"] else 0.0
    side = d["qr"]
    nr_txt = t("srv.free.nr", nr=f"{int(card['nr']):04d}")
    nr_pt = 8 if fmt != "label" else 7
    if bar:
        if fmt == "a6h":
            ops.append({"t": "rect", "x": 0, "y": 0, "w": W, "h": bar, "fill": acc})
        else:
            ops.append({"t": "rect", "x": 0 if side != "right" else W - bar, "y": 0, "w": bar, "h": H, "fill": acc})
    top = m + (bar if fmt == "a6h" else 0)
    left = m + (bar if fmt != "a6h" and side != "right" else 0)
    right = W - m - (bar if fmt != "a6h" and side == "right" else 0)
    bottom = H - m
    nr_h = nr_pt * PT * 1.5
    if side in ("left", "right"):
        q = min(q, bottom - top - nr_h)
        col = q + 4
        qx = left if side == "left" else right - q
        qy = top + (bottom - top - q - nr_h) / 2
        x0, x1 = (left + col, right) if side == "left" else (left, right - col)
        sep = x0 - 2 if side == "left" else x1 + 2
        ops.append({"t": "line", "x1": sep, "y1": top, "x2": sep, "y2": bottom, "c": "#bbbbbb", "lw": 0.25, "dash": True})
        y_end = bottom
    else:
        qx, qy = (W - q) / 2, bottom - nr_h - q
        x0, x1 = left, right
        y_end = qy - 3
    ops.append({"t": "qr", "x": qx, "y": qy, "s": q, "v": card["code"]})
    nw = _width(nr_txt, nr_pt, True)
    ops.append({"t": "text", "x": qx + (q - nw) / 2, "y": qy + q + nr_pt * PT * 1.25, "s": nr_pt, "b": True,
                "c": "#555555", "v": nr_txt})
    hits.append({"i": 0, "x": qx, "y": qy, "w": q, "h": q + nr_h})
    width = x1 - x0

    # erst die Höhen messen, dann die Abstände «füllt bis unten» verteilen
    parts: list[tuple[int, dict, float, list]] = []          # (Index, Baustein, Höhe, Zeichenbefehle relativ)
    for i, b in enumerate(blocks[1:], start=1):
        if not b.get("on"):
            continue
        typ, al = b["type"], b.get("align", "left")
        rel: list[dict] = []
        h = 0.0
        if typ in ("text", "valid", "name"):
            if typ == "text":
                txt = (b.get("text") or "").strip()
            elif typ == "valid":
                txt = (b.get("text") or t("srv.free.valid")).replace("{show}", card["show"])
            else:
                if not card.get("name"):
                    continue
                txt = (b.get("text") or t("srv.free.name")).replace("{name}", card["name"])
            if not txt:
                continue
            bold = bool(b.get("bold"))
            size = TEXT_PT[b.get("size") or "1"] * k
            longest = max((_width(w, size, bold) for w in txt.split()), default=0.0)
            if longest > width:                          # ein Wort zu breit: kleiner statt trennen
                size = max(5.0, size * width / longest)
            col = acc if b.get("accent") else "#000000"
            lh = size * PT * 1.18
            for n, line in enumerate(_wrap(txt, size, bold, width)):
                lw = _width(line, size, bold)
                rel.append({"t": "text", "x": _ax(al, 0, width, lw), "y": n * lh + size * PT * 0.92, "s": size,
                            "b": bold, "c": col, "v": line})
            h = len(rel) * lh
        elif typ == "entries":
            n = int(card["entries"])
            tpl = (b.get("one") if n == 1 else b.get("many")) or t("srv.free.one" if n == 1 else "srv.free.many")
            if "{n}" not in tpl:
                tpl = "{n} " + tpl
            pre, post = tpl.split("{n}", 1)
            size = ENTRY_PT[b.get("size") or "4"] * k
            big = size * 1.6
            pre, post = pre.upper(), post.upper()
            w_pre, w_n, w_post = _width(pre, size, True), _width(str(n), big, True), _width(post, size, True)
            pad = 2.4 if b.get("frame") or b.get("invert") else 0.0
            inner = w_pre + w_n + w_post
            if inner + 2 * pad > width:                  # zu breit: Zahl und Text kleiner
                f = (width - 2 * pad) / inner
                size, big = size * f, big * f
                w_pre, w_n, w_post = w_pre * f, w_n * f, w_post * f
                inner *= f
            box_w = min(width, inner + 2 * pad)
            box_h = big * PT * 0.95 + 2 * pad
            bx = _ax(al, 0, width, box_w)
            fg = "#000000"
            if b.get("invert"):
                rel.append({"t": "rect", "x": bx, "y": 0, "w": box_w, "h": box_h, "fill": "#000000", "r": 2})
                fg = "#ffffff"
            elif b.get("frame"):
                rel.append({"t": "rect", "x": bx + 0.4, "y": 0.4, "w": box_w - 0.8, "h": box_h - 0.8, "stroke": "#000000",
                            "lw": 0.8, "r": 2})
            base = pad + big * PT * 0.74
            x = bx + pad
            for txt, s, w in ((pre, size, w_pre), (str(n), big, w_n), (post, size, w_post)):
                if txt.strip():
                    rel.append({"t": "text", "x": x, "y": base, "s": s, "b": True, "c": fg, "v": txt})
                x += w
            h = box_h
        elif typ in ("logo", "image"):
            iid = logo if typ == "logo" else b.get("image")
            if not iid or iid not in sizes:
                continue
            pw, ph = sizes[iid]
            if typ == "logo":
                ih = float(LOGO_MM[b.get("size") or "m"]) * k
                iw = ih * pw / ph
                if iw > width:
                    iw, ih = width, width * ph / pw
            else:
                iw = width * {"13": 1 / 3, "12": 0.5, "1": 1.0}[b.get("width") or "12"] * k
                ih = iw * ph / pw
            rel.append({"t": "img", "x": _ax(al, 0, width, iw), "y": 0, "w": iw, "h": ih, "id": iid})
            h = ih
        elif typ == "rule":
            rel.append({"t": "line", "x1": 0, "y1": 0.6, "x2": width, "y2": 0.6, "c": "#000000", "lw": 0.3,
                        "dash": bool(b.get("dash"))})
            h = 1.2
        elif typ == "space":
            h = {"1": 2.5, "2": 5.0}.get(b.get("lines") or "fill", 0.0) * k
        parts.append((i, b, h, rel))
    gap = GAP * k
    used = sum(p[2] for p in parts) + gap * max(0, len(parts) - 1)
    room = y_end - top
    fills = [p for p in parts if p[1]["type"] == "space" and (p[1].get("lines") or "fill") == "fill"]
    extra = max(0.0, room - used) / len(fills) if fills else 0.0
    y = top
    for i, b, h, rel in parts:
        if b["type"] == "space" and (b.get("lines") or "fill") == "fill":
            h = extra
        for o in rel:
            o = dict(o)
            for kx in ("x", "x1", "x2"):
                if kx in o:
                    o[kx] += x0
            for ky in ("y", "y1", "y2"):
                if ky in o:
                    o[ky] += y
            ops.append(o)
        hits.append({"i": i, "x": x0, "y": y, "w": width, "h": max(h, 1.5)})
        y += h + gap
    return {"w": W, "h": H, "ops": ops, "hits": hits, "overflow": used > room + 0.5, "scale": round(k, 2),
            "room": room, "used": used}


# -- PDF ---------------------------------------------------------------------------------------------------------
def _draw(c, lay: dict, ox: float, oy: float, page_h: float, images: dict) -> None:
    """Zeichenbefehle einer Karte auf die PDF-Seite (ox, oy: linke obere Ecke der Karte in mm)."""
    from reportlab.lib.colors import HexColor
    from reportlab.lib.units import mm
    from reportlab.lib.utils import ImageReader

    from .qr import _draw_qr

    def X(v: float) -> float:
        return (ox + v) * mm

    def Y(v: float) -> float:
        return (page_h - oy - v) * mm

    for o in lay["ops"]:
        k = o["t"]
        if k == "rect":
            c.setLineWidth(o.get("lw", 0.3) * mm)
            if o.get("fill"):
                c.setFillColor(HexColor(o["fill"]))
            if o.get("stroke"):
                c.setStrokeColor(HexColor(o["stroke"]))
            c.roundRect(X(o["x"]), Y(o["y"] + o["h"]), o["w"] * mm, o["h"] * mm, o.get("r", 0) * mm,
                        stroke=1 if o.get("stroke") else 0, fill=1 if o.get("fill") else 0)
        elif k == "line":
            c.setStrokeColor(HexColor(o["c"]))
            c.setLineWidth(o["lw"] * mm)
            c.setDash(1.5 * mm, 1 * mm) if o.get("dash") else c.setDash()
            c.line(X(o["x1"]), Y(o["y1"]), X(o["x2"]), Y(o["y2"]))
            c.setDash()
        elif k == "text":
            c.setFillColor(HexColor(o["c"]))
            c.setFont(BOLD if o["b"] else FONT, o["s"])
            c.drawString(X(o["x"]), Y(o["y"]), o["v"])
        elif k == "qr":
            _draw_qr(c, o["v"], X(o["x"]), Y(o["y"] + o["s"]), o["s"] * mm)
        elif k == "img" and o["id"] in images:
            c.drawImage(ImageReader(images[o["id"]]), X(o["x"]), Y(o["y"] + o["h"]), o["w"] * mm, o["h"] * mm,
                        mask="auto", preserveAspectRatio=True)


def _cells(fmt: str, sheet: str) -> tuple[tuple[float, float], list[tuple[float, float]]]:
    """Seitengrösse und linke obere Ecken der Karten auf einer Seite (mm)."""
    W, H = FORMATS[fmt]
    if sheet == "a4x4":
        pw, ph = (297.0, 210.0) if fmt == "a6q" else (210.0, 297.0)
        x0, y0 = (pw - 2 * W) / 2, (ph - 2 * H) / 2
        return (pw, ph), [(x0 + c * W, y0 + r * H) for r in range(2) for c in range(2)]
    if sheet == "labels":
        pw, ph = 210.0, 297.0
        x0, y0 = (pw - 2 * W) / 2, (ph - 6 * H) / 2
        return (pw, ph), [(x0 + c * W, y0 + r * H) for r in range(6) for c in range(2)]
    return (W, H), [(0.0, 0.0)]


def pdf(store: Store, d: dict, cards: list[dict], sheet: str, dx: float = 0.0, dy: float = 0.0,
        test: bool = False) -> bytes:
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    from . import bon_design
    fmt = d["format"]
    (pw, ph), cells = _cells(fmt, sheet)
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(pw * mm, ph * mm), pageCompression=1)
    c.setTitle(t("srv.free.pdf_title"))
    lid = logo_id(store)
    sizes = image_sizes(store, d)
    images = {i: bon_design.logo_image(store, i) for i in sizes}
    W, H = FORMATS[fmt]
    if test:                                     # Testseite: nur die Rahmen der Karten (vorgestanzte Bogen)
        from reportlab.lib.colors import black
        c.setStrokeColor(black)
        c.setLineWidth(0.3 * mm)
        c.setFont(FONT, 8)
        for x, y in cells:
            x, y = x + dx, y + dy
            c.rect(x * mm, (ph - y - H) * mm, W * mm, H * mm)
            c.drawString((x + 3) * mm, (ph - y - 6) * mm, t("srv.free.test", dx=f"{dx:g}", dy=f"{dy:g}"))
        c.showPage()
        c.save()
        return buf.getvalue()
    for start in range(0, len(cards), len(cells)):
        for (x, y), card in zip(cells, cards[start:start + len(cells)]):
            _draw(c, layout(d, card, logo=lid, sizes=sizes), x + dx, y + dy, ph, images)
        if sheet == "a4x4":                                       # Schnittmarken aussen (zum Schneiden)
            from reportlab.lib.colors import HexColor
            c.setStrokeColor(HexColor("#999999"))
            c.setLineWidth(0.2 * mm)
            xs = sorted({x + dx for x, _ in cells} | {x + dx + W for x, _ in cells})
            ys = sorted({y + dy for _, y in cells} | {y + dy + H for _, y in cells})
            for xv in xs:
                for y1, y2 in ((0.0, min(ys) - 1), (max(ys) + 1, ph)):
                    if y2 - y1 > 1:
                        c.line(xv * mm, (ph - y1) * mm, xv * mm, (ph - y2) * mm)
            for yv in ys:
                for x1, x2 in ((0.0, min(xs) - 1), (max(xs) + 1, pw)):
                    if x2 - x1 > 1:
                        c.line(x1 * mm, (ph - yv) * mm, x2 * mm, (ph - yv) * mm)
        c.showPage()
    c.save()
    return buf.getvalue()


# -- Freibillette ------------------------------------------------------------------------------------------------
def show_text(store: Store, show_id: str | None, shows: dict | None = None) -> str:
    from . import tickets
    if not show_id:
        return t("srv.free.all_shows")
    s = (shows or {}).get(show_id) or store.query_one("SELECT * FROM ticket_shows WHERE id=?", (show_id,))
    return tickets.show_label(s) if s else "?"


def card_of(store: Store, r: dict, shows: dict | None = None) -> dict:
    return {"nr": r["nr"], "code": PREFIX + r["code"], "entries": r["entries"],
            "show": show_text(store, r["show_id"], shows), "name": r["name"] or ""}


def state_of(r: dict) -> str:
    return "blocked" if r["blocked"] else "used" if r["used_at"] else "open"


def listing(store: Store) -> dict:
    from . import tickets
    shows = {s["id"]: s for s in store.query("SELECT * FROM ticket_shows")}
    rows = store.query("SELECT id, nr, entries, show_id, name, blocked, used_at, used_by, used_show, created_at "
                       "FROM ticket_free ORDER BY nr")
    out = []
    for r in rows:
        out.append({"id": r["id"], "nr": r["nr"], "entries": r["entries"], "show_id": r["show_id"],
                    "show": show_text(store, r["show_id"], shows) if r["show_id"] else None, "name": r["name"],
                    "state": state_of(r), "used_at": r["used_at"], "used_by": r["used_by"],
                    "used_show": tickets.show_label(shows[r["used_show"]]) if r["used_show"] in shows else None,
                    "created_at": r["created_at"]})
    today = tickets.festtag()
    return {"passes": out,
            "sum": {"passes": len(out), "entries": sum(x["entries"] for x in out),
                    "used": sum(1 for x in out if x["state"] == "used"),
                    "blocked": sum(1 for x in out if x["state"] == "blocked")},
            "shows": [{"id": s["id"], "label": tickets.show_label(s)} for s in sorted(
                shows.values(), key=lambda s: (s["day"], s["time"] or "", s["title"] or "")) if not tickets.is_past(s, today)]}


def view(store: Store) -> dict:
    lid = logo_id(store)
    d = load(store)
    return {**listing(store), "design": d, "schema": SCHEMA, "formats": list(FORMATS), "sheets": SHEETS,
            "templates": {n: {"l": key, "design": template(store, n)} for n, key in TEMPLATES.items()},
            "logo": f"/media/{lid}" if lid else None}


class CreateIn(BaseModel):
    count: int = Field(ge=1, le=MAX_CREATE)
    entries: int = Field(ge=1, le=MAX_ENTRIES)
    show_id: str | None = Field(default=None, max_length=40)
    names: list[str] | None = Field(default=None, max_length=MAX_CREATE)


def _actor(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "admin"


def create(store: Store, c: CreateIn, actor: str) -> dict:
    if c.show_id and not store.query_one("SELECT 1 FROM ticket_shows WHERE id=?", (c.show_id,)):
        raise HTTPException(422, t("err.free.show"))
    names = [NAME_RE.sub("", (x or "")).strip()[:60] for x in (c.names or [])]
    if names and len(names) != c.count:
        raise HTTPException(422, t("err.free.names", count=c.count))
    ts = now_iso()
    for _ in range(3):              # gleichzeitig erstellt (anderer Pi): Nummern neu vergeben
        stmts = [("INSERT INTO ticket_free(id, nr, code, entries, show_id, name, blocked, created_at, created_by, "
                  "updated_at) SELECT ?, COALESCE(MAX(nr), 0) + 1, ?, ?, ?, ?, 0, ?, ?, ? FROM ticket_free",
                  (secrets.token_hex(8), secrets.token_urlsafe(12), c.entries, c.show_id or None,
                   (names[i] if names else "") or None, ts, actor, ts)) for i in range(c.count)]
        stmts.append(lb.audit_stmt(actor, "free_create", count=c.count, entries=c.entries, show=c.show_id,
                                   named=bool(names)))
        try:
            store.batch(stmts, transaction=True)
            break
        except StoreError as e:
            if not e.is_unique_violation:
                raise
    else:
        raise HTTPException(409, t("err.free.busy"))
    return listing(store)


class BlockIn(BaseModel):
    blocked: bool


def set_blocked(store: Store, fid: str, blocked: bool, actor: str) -> dict:
    r = store.query_one("SELECT nr FROM ticket_free WHERE id=?", (fid,))
    if not r:
        raise HTTPException(404, t("err.free.unknown"))
    store.batch([("UPDATE ticket_free SET blocked=?, updated_at=? WHERE id=?", (1 if blocked else 0, now_iso(), fid)),
                 lb.audit_stmt(actor, "free_block" if blocked else "free_unblock", nr=r["nr"])], transaction=True)
    return listing(store)


class DesignIn(BaseModel):
    design: dict


class PdfIn(BaseModel):
    ids: list[str] = Field(default_factory=list, max_length=MAX_PDF)
    sheet: str = Field(default="single", pattern="^(single|a4x4|labels)$")
    dx: float = Field(default=0, ge=-20, le=20)
    dy: float = Field(default=0, ge=-20, le=20)
    test: bool = False
    design: dict | None = None                    # ungespeicherte Gestaltung (Beispiel aus der Vorschau)


class LayoutIn(BaseModel):
    design: dict


def _design_in(d: dict) -> dict:
    try:
        return clean(d, strict=True)
    except DesignError as e:
        raise HTTPException(422, t("err.free.design", what=str(e))) from None


@admin_router.get("")
async def free_get():
    return await db(view, rt.store)


@admin_router.post("")
async def free_create(c: CreateIn, request: Request):
    return await db(create, rt.store, c, _actor(request))


@admin_router.post("/{fid}/block")
async def free_block(fid: str, b: BlockIn, request: Request):
    return await db(set_blocked, rt.store, fid, b.blocked, _actor(request))


@admin_router.put("/design")
async def free_design(v: DesignIn, request: Request):
    from .catalog import DROP_UNUSED_IMAGES
    d = _design_in(v.design)
    await db(rt.store.batch, [("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET "
                               "value=excluded.value", (KEY, json.dumps(d, ensure_ascii=False))),
                              lb.audit_stmt(_actor(request), "free_design", format=d["format"]), DROP_UNUSED_IMAGES])
    return await db(view, rt.store)


@admin_router.post("/image")
async def free_image(file: UploadFile = File(...)):
    """Bild für den Baustein «Bild». Bleibt erst mit dem Speichern der Gestaltung."""
    from .bon_design import IMAGE_BOX, _upload
    iid, stmts = await _upload(file, IMAGE_BOX)
    await db(rt.store.batch, stmts)
    return {"id": iid, "url": f"/media/{iid}"}


def preview(store: Store, d: dict) -> dict:
    from .qr import qr_matrix
    lay = layout(d, sample(store), logo=logo_id(store), sizes=image_sizes(store, d))
    for o in lay["ops"]:
        if o["t"] == "qr":
            o["m"] = ["".join("1" if x else "0" for x in row) for row in qr_matrix(o["v"])]
    return lay


@admin_router.post("/layout")
async def free_layout(v: LayoutIn):
    return await db(preview, rt.store, _design_in(v.design))


def make_pdf(store: Store, p: PdfIn) -> bytes:
    d = clean(p.design, strict=True) if p.design is not None else load(store)
    if p.sheet not in SHEETS[d["format"]]:
        raise HTTPException(422, t("err.free.sheet"))
    if p.test or not p.ids:
        cards = [] if p.test else [sample(store)]
    else:
        marks = ",".join("?" * len(p.ids))
        rows = store.query(f"SELECT * FROM ticket_free WHERE id IN ({marks}) ORDER BY nr", tuple(p.ids))
        if not rows:
            raise HTTPException(404, t("err.free.unknown"))
        shows = {s["id"]: s for s in store.query("SELECT * FROM ticket_shows")}
        cards = [card_of(store, r, shows) for r in rows]
    return pdf(store, d, cards, p.sheet, p.dx, p.dy, p.test)


@admin_router.post("/pdf")
async def free_pdf(p: PdfIn):
    try:
        raw = await db(make_pdf, rt.store, p)
    except DesignError as e:
        raise HTTPException(422, t("err.free.design", what=str(e))) from None
    return Response(raw, media_type="application/pdf", headers={
        "Content-Disposition": 'attachment; filename="freibillette.pdf"', "Cache-Control": "no-store"})


def xlsx(store: Store) -> bytes:
    from .tickets import xlsx_bytes
    data = listing(store)
    head = [t("srv.free.x_nr"), t("srv.free.x_entries"), t("srv.free.x_show"), t("srv.free.x_name"),
            t("srv.free.x_state"), t("srv.free.x_used"), t("srv.free.x_where")]
    rows = [head] + [[f"{x['nr']:04d}", str(x["entries"]), x["show"] or t("srv.free.all_shows"), x["name"] or "",
                      t(STATE_KEY[x["state"]]), (x["used_at"] or "").replace("T", " ")[:16],
                      x["used_by"] or ""] for x in data["passes"]]
    return xlsx_bytes(rows, [8, 10, 30, 24, 12, 18, 18], t("srv.free.x_sheet"))


@admin_router.get("/list.xlsx")
async def free_xlsx():
    raw = await db(xlsx, rt.store)
    return Response(raw, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="freibillette.xlsx"'})


# -- Einlass -----------------------------------------------------------------------------------------------------
def current_show(store: Store) -> dict | None:
    """Die Vorstellung, die jetzt läuft oder als nächste heute beginnt (Einlass, Zähler)."""
    from . import tickets
    today = tickets.festtag()
    shows = store.query("SELECT * FROM ticket_shows WHERE day=? AND closed=0 ORDER BY COALESCE(time, '')", (today,))
    if not shows:
        return None
    now = datetime.now()
    best = shows[0]
    for s in shows:                       # die letzte, die höchstens eine Stunde vor ihrem Beginn steht
        st = tickets.start_of(s)
        if st and (st - now).total_seconds() <= 3600:
            best = s
    return best


def check(store: Store, code: str, who: str) -> dict:
    """Freibillett am Eingang prüfen und für alle Eintritte entwerten: valid | used | blocked | wrong_show | unknown."""
    from . import tickets
    r = store.query_one("SELECT * FROM ticket_free WHERE code=?", (code,))
    if not r:
        return {"state": "unknown", "kind": "free"}
    show = store.query_one("SELECT * FROM ticket_shows WHERE id=?", (r["show_id"],)) if r["show_id"] else None
    if r["show_id"] and not show:                 # Vorstellung inzwischen gelöscht: gilt nicht (nie «für alle»)
        return {"state": "unknown", "kind": "free"}
    info = {"kind": "free", "nr": r["nr"], "entries": r["entries"], "name": r["name"],
            "show": tickets.show_label(show) if show else t("srv.free.all_shows")}
    if r["blocked"]:
        return {"state": "blocked", **info}
    if r["used_at"]:
        return {"state": "used", "used_at": r["used_at"], "used_by": r["used_by"], **info}
    if show and show["day"] != tickets.festtag():
        return {"state": "wrong_show", **info}
    now = current_show(store)
    if not show and not now:                      # heute keine Vorstellung: nicht entwerten (gälte sonst für keine)
        return {"state": "no_show", **info}
    if show and now and show["id"] != now["id"]:  # zwei Vorstellungen am Tag: das für 14 Uhr gilt nicht um 20 Uhr
        return {"state": "wrong_show", **info}
    ts = now_iso()
    res = store.batch([("UPDATE ticket_free SET used_at=?, used_by=?, used_show=?, updated_at=? "
                        "WHERE id=? AND used_at IS NULL AND blocked=0",
                        (ts, who.removeprefix("device:")[:60], (show or now or {}).get("id"), ts, r["id"])),
                       lb.audit_if_changed_stmt(who, "free_check", nr=r["nr"], entries=r["entries"])],
                      transaction=True)
    if not res[0].rows_affected:
        again = store.query_one("SELECT blocked, used_at, used_by FROM ticket_free WHERE id=?", (r["id"],)) or {}
        if again.get("blocked"):
            return {"state": "blocked", **info}
        return {"state": "used", "used_at": again.get("used_at"), "used_by": again.get("used_by"), **info}
    return {"state": "valid", **info}


def gate_stats(store: Store) -> dict:
    """Zähler fürs Einlass-Handheld: jetzige Vorstellung, eingelassen / verkauft, Eintritte mit Freibillett."""
    from . import tickets
    s = current_show(store)
    if not s:
        return {"show": None}
    r = store.query_one("SELECT COUNT(*) AS sold, SUM(CASE WHEN used_at IS NOT NULL THEN 1 ELSE 0 END) AS used "
                        "FROM ticket_seats WHERE show_id=? AND order_id IS NOT NULL", (s["id"],)) or {}
    free = store.scalar("SELECT COALESCE(SUM(entries), 0) FROM ticket_free WHERE used_show=?", (s["id"],))
    return {"show": {"id": s["id"], "label": tickets.show_label(s), "title": s["title"]},
            "sold": int(r.get("sold") or 0), "admitted": int(r.get("used") or 0), "free": int(free or 0)}


def season_stmts(today: str) -> list:
    """Saisonabschluss: Freibillette vergangener Vorstellungen und – wenn keine Vorstellung mehr kommt – auch die für
    alle Vorstellungen löschen (mit Namen: Personendaten)."""
    past = "SELECT id FROM ticket_shows WHERE day < ? OR closed=1"
    return [(f"DELETE FROM ticket_free WHERE show_id IN ({past}) OR (show_id IS NOT NULL AND show_id NOT IN "
             "(SELECT id FROM ticket_shows))", (today,)),
            ("DELETE FROM ticket_free WHERE show_id IS NULL AND NOT EXISTS "
             "(SELECT 1 FROM ticket_shows WHERE day >= ? AND closed=0)", (today,))]
