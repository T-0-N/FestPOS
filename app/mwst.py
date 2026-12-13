"""Hilfe für die MWST-Abrechnung (T53): Umsatz und MWST einer Abrechnungsperiode aus den Tagesabschlüssen.

Zählt die Abschlüsse, die im Zeitraum enden (Zeit des Pi), und fasst ihre MWST-Aufteilung (`summary.by_vat`) zusammen –
effektiv (MWST pro Satz, wie in den Abschlüssen) oder mit Saldosteuersätzen (Umsatz inkl. MWST × Satz, die Sätze trägt
der Betreiber ein). Dazu die Ziffern des Formulars der ESTV (Stand 2024) als Orientierung.

Nur eine Hilfe: Die Abrechnung macht und verantwortet der Betreiber (T47). Nicht enthalten: Umsätze ausserhalb von
FestPOS, Vorsteuer, Bezugsteuer, Entgeltsminderungen ausserhalb der Kasse. Ein XML-Export für das ePortal fehlt bewusst
(Entscheid: erst, wenn geprüft ist, welchen Standard das ePortal annimmt).
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import ledger_base as lb
from .core import admin, current_user, db, rt
from .i18n import t
from .ledger_calc import csv_cell, money
from .store import Store

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
KEY = "vat_report"
METHODS = ("effective", "saldo")
# Ziffern im Formular der ESTV ab 2024 (effektive Methode) – Orientierung, vor dem Eintragen vergleichen
ZIFFER = {"normal": "303", "reduced": "313", "lodging": "343"}
MAX_DAYS = 400


def config(store: Store) -> dict:
    try:
        c = json.loads(store.setting(KEY, "") or "{}")
    except ValueError:
        c = {}
    saldo = c.get("saldo") if isinstance(c.get("saldo"), dict) else {}
    return {"method": c.get("method") if c.get("method") in METHODS else "effective",
            "saldo": {k: int(v) for k, v in saldo.items() if k in lb.VAT_CODES and isinstance(v, int) and 0 <= v < 10000}}


def _range(von: str, bis: str) -> tuple[str, str]:
    try:
        a, b = date.fromisoformat(von), date.fromisoformat(bis)
    except ValueError as e:
        raise HTTPException(422, t("err.pruefung.dates")) from e
    if b < a or (b - a).days > MAX_DAYS:
        raise HTTPException(422, t("err.pruefung.dates"))
    return a.isoformat(), (b + timedelta(days=1)).isoformat()


def parse_extra(raw: str) -> dict[str, int]:
    """«normal:120000,reduced:5000» (Rappen inkl. MWST) -> {Code: Rappen}; Unbekanntes: 422."""
    out: dict[str, int] = {}
    for part in filter(None, (raw or "").split(",")):
        code, _, cents = part.partition(":")
        if code not in lb.VAT_CODES or not (cents.isascii() and cents.isdigit()) or int(cents) > 10**11:
            raise HTTPException(422, t("err.mwst.extra"))
        out[code] = out.get(code, 0) + int(cents)
    return out


def report(store: Store, von: str, bis: str, method: str | None = None, extra: dict[str, int] | None = None,
           vorsteuer: int = 0) -> dict:
    """extra: Umsätze ausserhalb FestPOS pro MWST-Code (inkl. MWST, Satz am Ende der Periode); vorsteuer: abziehbare
    Vorsteuer (nur effektive Methode). Beides tippt der Betreiber ein – gespeichert wird nichts (T53)."""
    a, b = _range(von, bis)
    cfg = config(store)
    method = method if method in METHODS else cfg["method"]
    closings = store.query("SELECT id, period_from, period_to, created_at, net_cents, summary FROM closings "
                           "WHERE COALESCE(period_to, created_at)>=? AND COALESCE(period_to, created_at)<? ORDER BY id",
                           (a, b))
    rows: dict[tuple[str, int], int] = {}
    vats: dict[tuple[str, int], int] = {}
    total = 0
    vat_on = False
    spanning = []
    for c in closings:
        s = json.loads(c["summary"] or "{}")
        total += c["net_cents"] or 0
        vat_on = vat_on or bool(s.get("vat_enabled"))
        for v in s.get("by_vat") or []:
            k = (v["code"], v["bp"])
            rows[k] = rows.get(k, 0) + v["gross"]
            if "vat" in v:                                 # die MWST, wie der Abschluss sie gerundet hat
                vats[k] = vats.get(k, 0) + v["vat"]
            else:
                vats[k] = vats.get(k, 0) + lb.vat_split(v["gross"], v["bp"])[0]
        if (c["period_from"] or c["created_at"]) < a:        # beginnt vor der Periode: Umsatz zählt hier ganz
            spanning.append(c["id"])
    added: dict[tuple[str, int], int] = {}
    if extra:
        rates = lb.vat_rates_on(store, bis)
        for code, cents in extra.items():
            if not cents:
                continue
            if code not in rates:                               # kein Satz am Periodenende: nicht still weglassen
                raise HTTPException(422, t("err.mwst.no_rate", code=code, day=bis))
            k = (code, rates[code])
            rows[k] = rows.get(k, 0) + cents
            added[k] = added.get(k, 0) + cents
            vats[k] = vats.get(k, 0) + lb.vat_split(cents, rates[code])[0]
            total += cents
    out = []
    for (code, bp), gross in sorted(rows.items(), key=lambda kv: (-kv[0][1], kv[0][0])):
        v = vats.get((code, bp), 0)                      # Summe der Abschlüsse, nicht neu gerundet
        n = gross - v
        sb = cfg["saldo"].get(code)
        out.append({"code": code, "bp": bp, "gross": gross, "vat": v, "net": n, "ziffer": ZIFFER.get(code),
                    "extra": added.get((code, bp), 0),
                    "saldo_bp": sb, "saldo_tax": round(gross * sb / 10000) if sb is not None else None})
    with_vat = sum(r["gross"] for r in out)
    open_orders = store.scalar("SELECT COUNT(*) FROM orders WHERE closing_id IS NULL AND test=0 "
                               "AND created_at>=? AND created_at<?", (a, b)) or 0
    return {"period": {"from": von, "to": bis}, "method": method, "config": cfg, "vat_enabled": vat_on,
            "closings": [c["id"] for c in closings], "spanning": spanning, "open_orders": open_orders,
            "total": total, "with_vat": with_vat, "without_vat": total - with_vat, "rows": out,
            "tax_effective": sum(r["vat"] for r in out), "extra_total": sum(added.values()),
            "vorsteuer": vorsteuer if method == "effective" else 0,
            "tax_due": sum(r["vat"] for r in out) - (vorsteuer if method == "effective" else 0),
            "tax_saldo": (sum(r["saldo_tax"] for r in out) if all(r["saldo_tax"] is not None for r in out) else None),
            "saldo_missing": sorted({r["code"] for r in out if r["saldo_bp"] is None})}


def report_csv(r: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow([t("admin.mwst.csv_head", von=r["period"]["from"], bis=r["period"]["to"])])
    w.writerow([t("admin.mwst.csv_note")])
    w.writerow([])
    w.writerow(["satz", "ziffer", "umsatz_inkl_mwst", "mwst", "umsatz_exkl_mwst", "saldosteuersatz", "steuer_saldo"])
    for x in r["rows"]:
        w.writerow([csv_cell(v) for v in (f"{x['code']} {x['bp'] / 100:.2f} %", x["ziffer"] or "", money(x["gross"]),
                                          money(x["vat"]), money(x["net"]),
                                          "" if x["saldo_bp"] is None else f"{x['saldo_bp'] / 100:.2f} %",
                                          "" if x["saldo_tax"] is None else money(x["saldo_tax"]))])
    w.writerow([])
    for k, v in (("umsatz_total", r["total"]), ("umsatz_ohne_mwst_satz", r["without_vat"]),
                 ("davon_ausserhalb_festpos", r["extra_total"]), ("mwst_effektiv", r["tax_effective"]),
                 ("vorsteuer", r["vorsteuer"]), ("mwst_effektiv_nach_vorsteuer", r["tax_due"]),
                 ("mwst_saldo", r["tax_saldo"])):
        w.writerow([k, "" if v is None else money(v)])
    w.writerow(["abschluesse", ", ".join(str(i) for i in r["closings"])])
    return ("﻿" + buf.getvalue()).encode("utf-8")


@admin_router.get("/vat/report")
async def vat_report(von: str = Query(..., max_length=10), bis: str = Query(..., max_length=10),
                     method: str | None = Query(None, max_length=10), fmt: str = Query("json", pattern="^(json|csv)$"),
                     extra: str = Query("", max_length=200), vorsteuer: int = Query(0, ge=0, le=10**11)):
    r = await db(report, rt.store, von, bis, method, parse_extra(extra), vorsteuer)
    if fmt == "csv":
        return Response(report_csv(r), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="festpos-mwst-{von}_{bis}.csv"'})
    return r


class ReportCfgIn(BaseModel):
    method: str = Field(pattern="^(effective|saldo)$")
    saldo: dict[str, int] = Field(default_factory=dict)


@admin_router.put("/vat/report")
async def vat_report_cfg(c: ReportCfgIn, request: Request):
    saldo = {k: v for k, v in c.saldo.items() if k in lb.VAT_CODES and 0 <= v < 10000}
    val = json.dumps({"method": c.method, "saldo": saldo})
    who = (current_user(request) or {}).get("name") or "?"
    await db(rt.store.batch, [("INSERT INTO settings(key,value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                               (KEY, val)), lb.audit_stmt(who, "vat_report", method=c.method, saldo=saldo)])
    return await db(config, rt.store)
