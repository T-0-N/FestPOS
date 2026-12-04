"""Auswertung über die Saison (F3): Verkauf pro Festtag und Stunde, Renner und Ladenhüter, Vergleich zum Vorjahr und ein
Mengenvorschlag für den Einkauf im nächsten Jahr.

Quelle sind die Tagesabschlüsse (bleiben über die Saisons erhalten, ohne Gastdaten): pro Abschluss Datum, Bestellungen,
Umsatz, verkaufte Menge pro Produkt (nach Storno). Stunden aus der Auswertung des Abschlusses (by_hour, seit dieser
Version) oder, für ältere, aus den Bestellungen, solange sie noch da sind. Ein «Festtag» ist das Datum, an dem der
Abschluss endet; mehrere Abschlüsse am selben Tag zählen zusammen. Jahr = Jahr des Festtags.

Vorschlag pro Produkt: Menge pro Festtag (Durchschnitt) × geplante Festtage × (1 + Reserve), aufgerundet.
"""
from __future__ import annotations

import csv
import io
import json
import math
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from . import i18n
from .core import admin, db, rt
from .store import Store

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
TOP = 5


def _day(c: dict) -> str:
    return str(c.get("period_to") or c["created_at"])[:10]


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


def season(store: Store, year: int | None, days_next: int | None = None, reserve: int = 10) -> dict:
    rows = store.query("SELECT id, created_at, period_from, period_to, orders, net_cents, summary FROM closings ORDER BY id")
    years = sorted({int(_day(c)[:4]) for c in rows}, reverse=True)
    if not rows:
        return {"years": [], "year": None, "days": [], "products": [], "hours": {}, "top": [], "flop": [],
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
            "plan_days": plan, "reserve": reserve}


def suggest_csv(data: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow([i18n.t("admin.ana.c_product"), i18n.t("admin.ana.c_qty", year=data["year"]),
                i18n.t("admin.ana.c_per_day"), i18n.t("admin.ana.c_prev"), i18n.t("admin.ana.c_suggest",
                                                                                     days=data["plan_days"], reserve=data["reserve"])])
    for p in data["products"]:
        w.writerow([p["name"], p["qty"], f"{p['per_day']:.1f}", "" if p["prev_qty"] is None else p["prev_qty"], p["suggest"]])
    return ("﻿" + buf.getvalue()).encode("utf-8")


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
