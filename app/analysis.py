"""Auswertung über die Saison (F3): Verkauf pro Festtag und Stunde, Renner und Ladenhüter, Vergleich zum Vorjahr und ein
Mengenvorschlag für den Einkauf im nächsten Jahr.

Quelle sind die Tagesabschlüsse (bleiben über die Saisons erhalten, ohne Gastdaten): pro Abschluss Datum, Bestellungen,
Umsatz, verkaufte Menge pro Produkt (nach Storno). Stunden aus der Auswertung des Abschlusses (by_hour, seit dieser
Version) oder, für ältere, aus den Bestellungen, solange sie noch da sind. Ein «Festtag» ist das Datum, an dem der
Abschluss endet; mehrere Abschlüsse am selben Tag zählen zusammen. Jahr = Jahr des Festtags.

Vorschlag pro Produkt: Menge pro Festtag (Durchschnitt) × geplante Festtage × (1 + Reserve), aufgerundet.

Als PDF (T82): die Kennzahlen und die Abschnitte, die in der Verwaltung gerade aufgeklappt sind (SECTIONS).
"""
from __future__ import annotations

import csv
import io
import json
import math
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from . import pdf_font  # noqa: F401  (Schrift für alle Zeichen in den PDFs, R67)
from . import i18n
from .core import admin, db, rt
from .csv_import import csv_cell
from .selfuse import day_start
from .store import Store

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
TOP = 5
SECTIONS = ("top", "flop", "day", "hour", "kds", "products")       # Reihenfolge wie in der Verwaltung


def _day(c: dict) -> str:
    """Festtag des Abschlusses: wie überall in FestPOS ab DAY_START Uhr (R66) – ein Abschluss um 01:00 gehört noch
    zum Vorabend, zwei Abschlüsse eines Abends (23:00 und 01:00) ergeben einen Festtag."""
    raw = str(c.get("period_to") or c["created_at"])
    try:
        return day_start(datetime.fromisoformat(raw[:19]))[:10]
    except ValueError:
        return raw[:10]


def _hours(store: Store, closings: list[dict]) -> dict[str, dict]:
    out: dict[str, dict] = defaultdict(lambda: {"orders": 0, "gross": 0})
    missing = []
    for c in closings:
        bh = json.loads(c["summary"]).get("by_hour")
        if isinstance(bh, dict):
            for h, v in bh.items():
                out[h]["orders"] += int(v.get("orders") or 0)
                out[h]["gross"] += int(v.get("gross") or 0)
        else:
            missing.append(c["id"])
    if missing:                                              # ältere Abschlüsse: aus den Bestellungen, falls noch da
        marks = ",".join("?" * len(missing))
        for r in store.query(f"SELECT substr(created_at, 12, 2) AS h, COUNT(*) AS n, SUM(total_cents) AS g FROM orders "
                             f"WHERE test=0 AND closing_id IN ({marks}) GROUP BY h", tuple(missing)):
            out[r["h"]]["orders"] += int(r["n"] or 0)
            out[r["h"]]["gross"] += int(r["g"] or 0)
    return dict(sorted(out.items()))


def _kds(closings: list[dict]) -> list[dict]:
    """Zeit von der Bestellung bis «Fertig» am Küchen-Monitor (T65 E10) pro Station: gesamt, pro Festtag, pro Stunde.
    Aus den Tagesabschlüssen (summary.kds, seit dieser Version). Minuten mit einer Stelle."""
    def add(e: dict, v: dict) -> None:
        e["n"] += int(v.get("n") or 0)
        e["sum_s"] += int(v.get("sum_s") or 0)
        e["max_s"] = max(e["max_s"], int(v.get("max_s") or 0))

    def fin(e: dict) -> dict:
        return {"n": e["n"], "avg_min": round(e["sum_s"] / e["n"] / 60, 1) if e["n"] else 0,
                "max_min": round(e["max_s"] / 60, 1)}
    new = lambda: {"n": 0, "sum_s": 0, "max_s": 0}                                  # noqa: E731
    st: dict[str, dict] = {}
    for c in closings:
        k = json.loads(c["summary"]).get("kds")
        if not isinstance(k, dict):
            continue
        for name, v in k.items():
            e = st.setdefault(name, {"all": new(), "days": defaultdict(new), "hours": defaultdict(new)})
            add(e["all"], v)
            add(e["days"][_day(c)], v)
            for h, hv in (v.get("by_hour") or {}).items():
                add(e["hours"][h], hv)
    return [{"station": name, **fin(e["all"]),
             "days": [{"day": d, **fin(v)} for d, v in sorted(e["days"].items())],
             "hours": [{"hour": h, **fin(v)} for h, v in sorted(e["hours"].items())]}
            for name, e in sorted(st.items(), key=lambda x: x[0].lower())]


def season(store: Store, year: int | None, days_next: int | None = None, reserve: int = 10) -> dict:
    rows = store.query("SELECT id, created_at, period_from, period_to, orders, net_cents, summary FROM closings ORDER BY id")
    years = sorted({int(_day(c)[:4]) for c in rows}, reverse=True)
    if not rows:
        return {"years": [], "year": None, "days": [], "products": [], "hours": {}, "top": [], "flop": [], "kds": [],
                "suggest": [], "totals": {"orders": 0, "net": 0, "days": 0}}
    year = year if year in years else years[0]
    mine = [c for c in rows if _day(c).startswith(str(year))]
    prev = [c for c in rows if _day(c).startswith(str(year - 1))]

    def products(closings: list[dict]) -> tuple[dict[str, dict], int]:
        prod: dict[str, dict] = {}
        days = {_day(c) for c in closings}
        for c in closings:
            for p in json.loads(c["summary"]).get("by_product") or []:
                e = prod.setdefault(p["name"], {"name": p["name"], "qty": 0, "amount": 0, "days": set()})
                q = int(p.get("qty") or 0) - int(p.get("storno_qty") or 0)
                e["qty"] += q
                e["amount"] += int(p.get("amount") or 0)
                if q:
                    e["days"].add(_day(c))
        return prod, len(days)

    prod, n_days = products(mine)
    prod_prev, n_prev = products(prev)
    by_day: dict[str, dict] = {}
    for c in mine:
        d = by_day.setdefault(_day(c), {"day": _day(c), "orders": 0, "net": 0, "closings": []})
        d["orders"] += int(c["orders"] or 0)
        d["net"] += int(c["net_cents"] or 0)
        d["closings"].append(c["id"])
    plan = days_next or n_days
    out_prod = []
    for e in sorted(prod.values(), key=lambda x: (-x["qty"], x["name"].lower())):
        per_day = e["qty"] / n_days if n_days else 0
        pp = prod_prev.get(e["name"])
        out_prod.append({"name": e["name"], "qty": e["qty"], "amount": e["amount"], "days_sold": len(e["days"]),
                         "per_day": round(per_day, 1),
                         "prev_qty": pp["qty"] if pp else None,
                         "prev_per_day": round(pp["qty"] / n_prev, 1) if pp and n_prev else None,
                         "suggest": max(0, math.ceil(per_day * plan * (100 + reserve) / 100))})
    sold = [p for p in out_prod if p["qty"] > 0]
    return {"years": years, "year": year, "prev_year": year - 1 if prev else None,
            "totals": {"orders": sum(d["orders"] for d in by_day.values()), "net": sum(d["net"] for d in by_day.values()),
                       "days": n_days, "prev_days": n_prev, "prev_net": sum(int(c["net_cents"] or 0) for c in prev) if prev else None},
            "days": sorted(by_day.values(), key=lambda d: d["day"]),
            "hours": _hours(store, mine), "products": out_prod,
            "top": sorted(sold, key=lambda p: -p["amount"])[:TOP],
            "flop": sorted(sold, key=lambda p: (p["qty"], p["name"].lower()))[:TOP],
            "plan_days": plan, "reserve": reserve, "kds": _kds(mine)}


def suggest_csv(data: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow([i18n.t("admin.ana.c_product"), i18n.t("admin.ana.c_qty", year=data["year"]),
                i18n.t("admin.ana.c_per_day"), i18n.t("admin.ana.c_prev"), i18n.t("admin.ana.c_suggest",
                                                                                     days=data["plan_days"], reserve=data["reserve"])])
    for p in data["products"]:
        w.writerow([csv_cell(p["name"]), p["qty"], f"{p['per_day']:.1f}", "" if p["prev_qty"] is None else p["prev_qty"], p["suggest"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _date(day: str) -> str:
    y, m, d = day[:10].split("-")
    return f"{d}.{m}.{y}"


def _num(v: float) -> str:
    return f"{v:.1f}"


def report_pdf(data: dict, sections: list[str], currency: str = "CHF") -> bytes:
    """Auswertung als PDF (A4, reportlab): Kopf mit Saison und Kennzahlen, dann die gewählten Abschnitte als Tabellen."""
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    from .ledger_calc import money
    t = i18n.t
    st = getSampleStyleSheet()
    h1, h2, small = st["Title"], st["Heading2"], st["BodyText"]
    h1.alignment = 0
    small.fontSize, small.leading = 8.5, 11
    chf = lambda c: f"{currency} {money(c)}"                                       # noqa: E731
    esc = lambda v: str(v).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")   # noqa: E731
    style = TableStyle([("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 9), ("FONT", (0, 1), (-1, -1), "Helvetica", 9),
                        ("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.black), ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
                        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f2f2")]),
                        ("VALIGN", (0, 0), (-1, 0), "BOTTOM"),
                        ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)])
    width = A4[0] - 36 * mm

    th_l = ParagraphStyle("thl", fontName="Helvetica-Bold", fontSize=9, leading=11)
    th_r = ParagraphStyle("thr", parent=th_l, alignment=2)

    def table(head: list[str], rows: list[list], first: float = 0.4) -> Table:
        n = len(head)
        cols = [width * first] + [width * (1 - first) / (n - 1)] * (n - 1) if n > 1 else [width]
        top = [Paragraph(esc(h), th_l if i == 0 else th_r) for i, h in enumerate(head)]     # lange Titel umbrechen
        tb = Table([top] + rows, colWidths=cols, repeatRows=1)
        tb.setStyle(style)
        return tb

    def section(title: str, *parts) -> None:
        story.append(KeepTogether([Paragraph(esc(title), h2), *parts[:1]]))
        story.extend(parts[1:])
        story.append(Spacer(1, 4 * mm))

    tot = data["totals"]
    story: list = [Paragraph(esc(f"{t('admin.nav.analysis')} {data['year']}"), h1)]
    kpi = [[t("admin.ana.days", year=data["year"]), str(tot["days"])], [t("admin.overview.orders"), str(tot["orders"])],
           [t("admin.ana.net"), chf(tot["net"])]]
    if tot.get("prev_net") is not None:
        kpi.append([t("admin.ana.c_prev"), t("admin.ana.prev_net", year=data["prev_year"], net=chf(tot["prev_net"]),
                                              days=tot["prev_days"])])
    kt = Table(kpi, colWidths=[width * 0.4, width * 0.6])
    kt.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Helvetica", 10), ("FONT", (1, 0), (1, -1), "Helvetica-Bold", 10)]))
    story += [kt, Spacer(1, 5 * mm)]
    for sec in [x for x in SECTIONS if x in sections]:
        if sec == "top" and data["top"]:
            section(t("admin.ana.top"), table([t("admin.ana.c_product"), t("admin.ana.amount"), t("admin.ana.c_qty", year=data["year"])],
                                              [[p["name"], chf(p["amount"]), p["qty"]] for p in data["top"]]))
        elif sec == "flop" and data["flop"]:
            section(t("admin.ana.flop"), table([t("admin.ana.c_product"), t("admin.ana.c_qty", year=data["year"])],
                                               [[p["name"], p["qty"]] for p in data["flop"]], 0.6))
        elif sec == "day" and data["days"]:
            section(t("admin.ana.by_day"), table([t("admin.ana.day"), t("admin.overview.orders"), t("admin.ana.net")],
                                                 [[_date(d["day"]), d["orders"], chf(d["net"])] for d in data["days"]]))
        elif sec == "hour" and data["hours"]:
            section(t("admin.ana.by_hour"), table([t("admin.ana.hour"), t("admin.overview.orders")],
                                                  [[f"{h}:00", v["orders"]] for h, v in data["hours"].items()], 0.6))
        elif sec == "kds" and data["kds"]:
            head = ["", t("admin.overview.orders"), t("admin.ana.kds_avg"), t("admin.ana.kds_max")]
            row = lambda label, v: [label, v["n"], _num(v["avg_min"]), _num(v["max_min"])]   # noqa: E731
            parts = []
            for s_ in data["kds"]:
                parts.append(Paragraph(f"<b>{esc(s_['station'])}</b>", small))
                parts.append(table(head, [row(t("admin.ana.kds_all"), s_)] + [row(_date(x["day"]), x) for x in s_["days"]]
                                   + [row(f"{x['hour']}:00", x) for x in s_["hours"]]))
            section(t("admin.ana.kds"), *parts)
        elif sec == "products" and data["products"]:
            head = [t("admin.ana.c_product"), t("admin.ana.c_qty", year=data["year"]), t("admin.ana.c_per_day"),
                    t("admin.ana.c_prev"), t("admin.ana.amount"),
                    t("admin.ana.c_suggest", days=data["plan_days"], reserve=data["reserve"])]
            section(t("admin.ana.products"), table(head, [[Paragraph(esc(p["name"]), small), p["qty"], _num(p["per_day"]),
                                                            "–" if p["prev_qty"] is None else p["prev_qty"], chf(p["amount"]),
                                                            p["suggest"]] for p in data["products"]], 0.3))
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=16 * mm,
                            title=f"{t('admin.nav.analysis')} {data['year']}")
    doc.build(story)
    return buf.getvalue()


@admin_router.get("/analysis")
async def analysis(year: int | None = Query(None, ge=2000, le=2999), days: int | None = Query(None, ge=1, le=60),
                   reserve: int = Query(10, ge=0, le=100)):
    return await db(season, rt.store, year, days, reserve)


@admin_router.get("/analysis/suggest.csv")
async def analysis_csv(year: int | None = Query(None, ge=2000, le=2999), days: int | None = Query(None, ge=1, le=60),
                       reserve: int = Query(10, ge=0, le=100)):
    data = await db(season, rt.store, year, days, reserve)
    if not data["products"]:
        raise HTTPException(404, i18n.t("err.ana.none"))
    return Response(suggest_csv(data), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="festpos-einkauf-{data["year"] + 1}.csv"'})


@admin_router.get("/analysis/report.pdf")
async def analysis_pdf(year: int | None = Query(None, ge=2000, le=2999), days: int | None = Query(None, ge=1, le=60),
                       reserve: int = Query(10, ge=0, le=100), sec: str = Query(",".join(SECTIONS), max_length=100)):
    """T82: Auswertung als PDF – sec: die aufgeklappten Abschnitte, mit Komma getrennt (leer = nur Kennzahlen)."""
    data = await db(season, rt.store, year, days, reserve)
    if not data["years"]:
        raise HTTPException(404, i18n.t("err.ana.no_closing"))
    want = [x for x in sec.split(",") if x in SECTIONS]
    pdf = await db(report_pdf, data, want, await db(rt.store.setting, "currency", "CHF"))
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="festpos-auswertung-{data["year"]}.pdf"'})
