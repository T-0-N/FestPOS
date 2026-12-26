"""Kassenbuch – reine Rechnung ohne Datenbank: Auswertung eines Zeitraums (summarize), Kassensturz, CSV der
Bestellungen. Aufgerufen von ledger.py (Tagesabschluss, offener Zeitraum); hier nichts, was liest oder schreibt.
"""
from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from typing import Any

from . import ledger_base as lb
from .csv_import import csv_cell
from .i18n import t


def money(c: int | None) -> str:
    c = int(c or 0)
    sign = "-" if c < 0 else ""
    c = abs(c)
    return f"{sign}{c // 100}.{c % 100:02d}"


def apply_corrections(s: dict, rows: dict) -> None:
    """T45: Korrekturen früherer Tage in die Zahlen dieses Zeitraums – Umsatz (und MWST) um den Umsatzteil, Trinkgeld
    um den Trinkgeldteil, Payrexx um den ganzen Betrag. Die Kasse ändert sich dadurch nicht (Geld ging über Payrexx)."""
    all_cs = rows.get("corrections") or []

    def part(cs):
        return {"count": len(cs), "cents": sum(c["amount_cents"] for c in cs),
                "goods": sum(c["goods_cents"] for c in cs), "tip": sum(c["tip_cents"] for c in cs),
                "list": [{"id": c["id"], "order": c["order_id"], "at": c["created_at"], "amount": c["amount_cents"],
                          "goods": c["goods_cents"], "tip": c["tip_cents"], "why": c.get("why")} for c in cs]}
    s["corrections"] = part([c for c in all_cs if c["kind"] == "refund"])          # Rückerstattungen: minus
    s["late_payments"] = part([c for c in all_cs if c["kind"] == "late_payment"])  # spät bestätigt: plus
    delta = s["late_payments"]["cents"] - s["corrections"]["cents"]
    dtip = s["late_payments"]["tip"] - s["corrections"]["tip"]
    if "payrexx" in s and delta:
        s["payrexx"]["cents"] += delta
    if "tips" in s and dtip:
        s["tips"]["total"] += dtip
        bp = s["tips"].setdefault("by_payment", {})
        bp["payrexx"] = bp.get("payrexx", 0) + dtip


def _alloc_orders(nets: list[int], alloc: dict[str, int]) -> list[list[tuple[str, int]]]:
    """Betrag eines Tisches (pro Zahlart, Summe = Summe der Bestellungen) auf seine Bestellungen verteilen (T40): jede
    Bestellung bekommt genau ihren Betrag, jede Zahlart genau ihre Summe, kein Teil ist negativ. Der Reihe nach je den
    Anteil am noch Offenen, abgerundet; die Rappen-Reste nach grösstem Rest – nie mehr, als die Zahlart noch hat."""
    left = {k: v for k, v in alloc.items() if v > 0}
    remaining = sum(nets)
    out: list[list[tuple[str, int]]] = []
    for net in nets:
        if net <= 0 or remaining <= 0:
            out.append([])
            continue
        if net >= remaining:
            share = dict(left)
        else:
            q = {k: divmod(v * net, remaining) for k, v in left.items()}
            share = {k: a for k, (a, _) in q.items()}
            for k in sorted(q, key=lambda k: q[k][1], reverse=True)[:net - sum(share.values())]:
                share[k] += 1
        for k, v in share.items():
            left[k] -= v
        remaining -= net
        out.append([(k, v) for k, v in share.items() if v])
    return out


# R18 (Entscheid): ein Storno nach der Zahlung geht zuerst gegen Bargeld, dann gegen Karte usw.; ein eingelöster
# Gutschein zuletzt – sein Anteil bleibt verbraucht, solange der Rest der Bestellung ihn deckt
STORNO_ORDER = ("cash", "card", "payrexx", "twint", "other", "invoice", "selfuse", "none", "voucher")


def _tab_split(net: int, pays: list[tuple[str, int]]) -> list[tuple[str, int]]:
    """Betrag einer Bestellung (bzw. eines offenen Tisches) nach ihren Zahlungen aufteilen (Zahlart, Rappen). Summe
    stimmt exakt; was noch nicht bezahlt ist, bleibt «none». Ist nach einem Storno weniger offen als bezahlt, sinkt
    zuerst das Bargeld, dann die Karte usw. (STORNO_ORDER) – der Gutschein zuletzt."""
    total = sum(a for _, a in pays)
    if total <= 0 or net == 0:
        return [("none", net)]
    by: dict[str, int] = defaultdict(int)
    for k, a in pays:
        by[k] += a
    if 0 < net < total:
        cut = total - net
        rank = {k: n for n, k in enumerate(STORNO_ORDER)}
        for k in sorted(by, key=lambda k: (rank.get(k, len(STORNO_ORDER) - 1.5), k)):
            take = min(by[k], cut)
            by[k] -= take
            cut -= take
        return [(k, v) for k, v in by.items() if v] or [("none", 0)]
    base = min(net, total) if net > 0 else net
    raw = {k: base * a / total for k, a in by.items()}
    out = {k: int(v) for k, v in raw.items()}
    rest = base - sum(out.values())
    for k in sorted(raw, key=lambda k: raw[k] - out[k], reverse=True)[:abs(rest)]:
        out[k] += 1 if rest > 0 else -1
    res = [(k, v) for k, v in out.items() if v]
    if net > base:
        res.append(("none", net - base))
    return res or [("none", 0)]


def _ranges(ids: list[int]) -> list[str]:
    out: list[list[int]] = []
    for i in sorted(ids):
        if out and out[-1][1] == i - 1:
            out[-1][1] = i
        else:
            out.append([i, i])
    return [f"{a}" if a == b else f"{a}–{b}" for a, b in out]


CORRECTION_DEVICE = "\0korrektur"                       # Schlüssel der Zeile «Rückerstattungen früherer Tage»


def summarize(rows: dict, test_ids: set[int] | None = None) -> dict:
    """Auswertung eines Zeitraums (reine Rechnung, keine Datenbank): Summen, pro Zahlart, Handy, Produkt,
    MWST-Satz, dazu die Prüfung der Prüfsummen und Lücken in der Nummernfolge."""
    orders, items, cancels, citems = rows["orders"], rows["items"], rows["cancels"], rows["citems"]
    items_of: dict[int, list[dict]] = defaultdict(list)
    for i in items:
        items_of[i["order_id"]].append(i)
    storno_of: dict[int, int] = defaultdict(int)
    for c in cancels:
        storno_of[c["order_id"]] += c["amount_cents"]
    lines_of: dict[int, list[dict]] = defaultdict(list)
    for ci in citems:
        lines_of[ci["cancellation_id"]].append(ci)

    # F2: Depot ist kein Umsatz – Brutto und Storno ohne Depot-Zeilen, das Depot steht unter «depot»
    from . import depot as depot_mod
    depot = depot_mod.period(items, citems, rows.get("depot_ret") or [])
    depot_items = sum(i["price_cents"] * i["qty"] for i in items if i.get("depot_id"))
    depot_storno = sum(ci["amount_cents"] for ci in citems if ci.get("depot_id"))
    gross = sum(o["total_cents"] for o in orders) - depot_items
    storno = sum(c["amount_cents"] for c in cancels) - depot_storno
    by_payment: dict[str, int] = defaultdict(int)
    dev: dict[str, dict] = {}
    # offene Tische: Betrag des Tisches nach seinen Zahlungen aufteilen (pro Zahlart), dann auf seine Bestellungen
    tab_pays: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for p in rows.get("tab_pay") or []:
        tab_pays[p["tab_id"]].append((p["payment"] if p.get("payment") in lb.PAYMENTS else "none", p["amount_cents"]))
    tab_orders: dict[int, list[dict]] = defaultdict(list)
    for o in orders:
        if o.get("tab_id"):
            tab_orders[o["tab_id"]].append(o)
    parts_of: dict[int, list[tuple[str, int]]] = {}
    for tid, olist in tab_orders.items():
        nets = [o["total_cents"] - storno_of[o["id"]] for o in olist]
        alloc = dict(_tab_split(sum(nets), tab_pays.get(tid, [])))
        for o, parts in zip(olist, _alloc_orders(nets, alloc)):
            parts_of[o["id"]] = parts
    # Teilzahlungen einer sofort kassierten Bestellung: der Betrag nach ihren Zahlarten (ohne eigene Zahlart: wie die
    # Bestellung); was nicht über Teilzahlungen bezahlt ist, zählt wie bisher zur Zahlart der Bestellung
    order_pays: dict[int, list[tuple[str, int]]] = defaultdict(list)
    for p in rows.get("order_pay") or []:
        order_pays[p["order_id"]].append((p.get("payment"), p["amount_cents"]))
    for o in orders:
        if o.get("tab_id") or o["id"] not in order_pays:
            continue
        own = o["payment"] if o.get("payment") in lb.PAYMENTS else "none"
        pays = [(k if k in lb.PAYMENTS else own, a) for k, a in order_pays[o["id"]]]
        split = _tab_split(o["total_cents"] - storno_of[o["id"]], pays)
        merged: dict[str, int] = defaultdict(int)
        for k, v in split:
            merged[own if k == "none" else k] += v
        parts_of[o["id"]] = [(k, v) for k, v in merged.items() if v] or [(own, 0)]
    for o in orders:
        net = o["total_cents"] - storno_of[o["id"]]
        parts = parts_of[o["id"]] if o["id"] in parts_of else \
            [(o["payment"] if o.get("payment") in lb.PAYMENTS else "none", net)]
        who = lb.device_label(o.get("device_cert"), o.get("device")) or "?"       # «XCover101 (Bedienung)»
        d = dev.setdefault(who, {"device": who, "orders": 0, "gross": 0,
                                                     "storno": 0, "net": 0, "by_payment": defaultdict(int)})
        d["orders"] += 1
        d["gross"] += o["total_cents"]
        d["storno"] += storno_of[o["id"]]
        d["net"] += net
        for pay, cents in parts:
            by_payment[pay] += cents
            d["by_payment"][pay] += cents

    prod: dict[tuple, dict] = {}
    vat: dict[tuple, int] = defaultdict(int)
    # Eigenverbrauch ohne MWST (Einstellung selfuse_vat, app/selfuse.py): diese Bestellungen zählen nicht zur MWST
    no_vat = {o["id"] for o in orders if o.get("payment") == "selfuse"} if rows.get("selfuse_no_vat") else set()
    for i in items:
        if i.get("depot_id"):
            continue
        p = prod.setdefault((i["name"], i["price_cents"]), {"name": i["name"], "price": i["price_cents"], "qty": 0,
                                                            "storno_qty": 0, "amount": 0})
        p["qty"] += i["qty"]
        p["amount"] += i["price_cents"] * i["qty"]
        if i.get("vat_bp") is not None and i["order_id"] not in no_vat:
            vat[(i.get("vat_code") or "normal", i["vat_bp"])] += i["price_cents"] * i["qty"]
    for ci in citems:
        if ci.get("depot_id"):
            continue
        p = prod.setdefault((ci["name"], ci["price_cents"]), {"name": ci["name"], "price": ci["price_cents"],
                                                              "qty": 0, "storno_qty": 0, "amount": 0})
        p["storno_qty"] += ci["qty"]
        p["amount"] -= ci["amount_cents"]
        if ci.get("vat_bp") is not None and ci.get("order_id") not in no_vat:
            vat[(ci.get("vat_code") or "normal", ci["vat_bp"])] -= ci["amount_cents"]
    corr = rows.get("corrections") or []                # T45: Korrekturen früherer Tage
    corr_goods = sum(c["goods_cents"] for c in corr if c["kind"] == "refund")
    for c in corr:
        if c["kind"] == "late_payment":                 # Zahlart wechselt zu Payrexx, der Umsatz bleibt
            frm = (c.get("why") or "von:none").split(":", 1)[1]
            by_payment[frm if frm in lb.PAYMENTS else "none"] -= c["goods_cents"]
            by_payment["payrexx"] += c["goods_cents"]
            continue
        cv = c.get("vat")
        for code, bp, cents in (json.loads(cv) if isinstance(cv, str) else (cv or [])):
            vat[(code, bp)] -= cents
    if corr_goods:
        by_payment["payrexx"] -= corr_goods
        dev[CORRECTION_DEVICE] = {"device": t("ledger.correction.device"), "orders": 0, "gross": 0, "storno": 0,
                                  "net": -corr_goods, "by_payment": defaultdict(int, {"payrexx": -corr_goods})}
    by_vat = []
    for (code, bp), g in sorted(vat.items(), key=lambda kv: (-kv[0][1], kv[0][0])):
        v, n = lb.vat_split(g, bp)
        by_vat.append({"code": code, "bp": bp, "gross": g, "vat": v, "net": n})

    # Prüfung: Prüfsummen und Nummernfolge
    check: dict[str, Any] = {"ok": 0, "bad": [], "other_key": 0, "missing": 0}
    for o in orders:
        r = lb.check_digest(o.get("digest"), lb.order_body(o, items_of[o["id"]]))
        if r == "bad":
            check["bad"].append(f"#{o['id']:04d}")
        else:
            check[r] += 1
    for c in cancels:
        body = lb.cancel_body(c, [{"line_no": x["line_no"], "qty": x["qty"], "amount_cents": x["amount_cents"]}
                                  for x in lines_of[c["id"]]])
        r = lb.check_digest(c.get("digest"), body)
        if r == "bad":
            check["bad"].append(f"S{c['id']}")
        else:
            check[r] += 1
    # Quittungen: Anzahl, Nummern, Kopien, Prüfsummen, Lücken in der Nummernfolge
    recs = rows.get("receipts") or []
    rnos = [r["no"] for r in recs if r.get("no")]
    rset = set(rnos)
    rbad = []
    for r in recs:
        res = lb.check_digest(r.get("digest"), lb.receipt_body(r))
        if res == "bad":
            rbad.append(f"Q{r['no'] or r['id']}")
        else:
            check[res] += 1
    check["bad"] += rbad
    receipt_info = {"count": len(recs), "first": min(rnos) if rnos else None, "last": max(rnos) if rnos else None,
                    "amount": sum(r["total_cents"] for r in recs), "copies": len(rows.get("rcopies") or []),
                    "gaps": _ranges([n for n in range(min(rnos), max(rnos) + 1) if n not in rset]) if rnos else [],
                    "list": [{"no": r["no"], "order": r["order_id"], "at": r["created_at"], "part": r.get("part"),
                              "amount": r["total_cents"]} for r in recs]}
    # Offline kassiert, inzwischen Preis geändert: gebucht ist der Preis des Servers, kassiert wurde der des Handys
    pdiff = [o for o in orders if o.get("client_total") is not None and o["client_total"] != o["total_cents"]]
    price_diff = {"count": len(pdiff), "cents": sum(o["total_cents"] - o["client_total"] for o in pdiff),
                  "list": [{"order": o["id"], "booked": o["total_cents"], "at_phone": o["client_total"]} for o in pdiff]}
    ids = [o["id"] for o in orders]
    gaps: list[str] = []
    if ids:
        present = set(ids) | set(test_ids or ())
        gaps = _ranges([i for i in range(min(ids), max(ids) + 1) if i not in present])

    return {
        "orders": len(orders), "first_order": min(ids) if ids else None, "last_order": max(ids) if ids else None,
        "period_from": orders[0]["created_at"] if orders else None,
        "period_to": orders[-1]["created_at"] if orders else None,
        "gross": gross, "storno": storno, "net": gross - storno - corr_goods, "stornos": len(cancels),
        "by_payment": {k: by_payment.get(k, 0) for k in (*lb.PAYMENTS, "none") if k in by_payment},
        "by_device": sorted(({**d, "by_payment": dict(d["by_payment"])} for d in dev.values()),
                            key=lambda d: d["device"].lower()),
        "by_product": sorted(prod.values(), key=lambda p: (-p["amount"], p["name"].lower())),
        "by_vat": by_vat,
        "storno_list": [{"id": c["id"], "order": c["order_id"], "at": c["created_at"], "reason": c["reason"],
                         "by": c.get("by_user") or (f"device:{c['by_device']}" if c.get("by_device") else "?"),
                         "amount": c["amount_cents"]} for c in cancels],
        "check": {**check, "gaps": gaps,
                  "bad": check["bad"] + [f"K{c['id']}" for c in corr
                                         if lb.check_digest(c.get("digest"), lb.correction_body(c)) == "bad"]},
        "receipts": receipt_info,
        "price_diff": price_diff,
        **({"depot": depot} if depot else {}),
    }


def cash_check(net: int, *, float_cents: int | None, counted: int | None, card: int | None, twint: int | None,
               other: int | None, payrexx: int = 0, tip: int = 0, tip_out: int | None = None,
               no_cash: int = 0, depot: int = 0) -> tuple[int, int | None]:
    """Bargeld laut Kasse = Wechselgeld + Umsatz + Trinkgeld − Karte − TWINT − Andere − Payrexx (T13, genau bekannt)
    − Trinkgeld ausbezahlt. Karte, TWINT und Payrexx enthalten ihr Trinkgeld (wie auf deren Abrechnung), darum zählt
    hier das ganze Trinkgeld. Differenz = gezählt − erwartet."""
    # no_cash: Eigenverbrauch, Gutscheine und Rechnungen (genau bekannt) – kein Geld in der Kasse
    expected = ((float_cents or 0) + net + (tip or 0) - (card or 0) - (twint or 0) - (other or 0) - (payrexx or 0)
                - (tip_out or 0) - (no_cash or 0) + (depot or 0))   # F2: Depot-Saldo (ausgegeben − zurück)
    return expected, (None if counted is None else counted - expected)


# -- CSV / Tagesabschluss ---------------------------------------------------------------------------------
CSV_HEADER = ["typ", "nummer", "zeit", "tisch", "geraet_benutzer", "zahlart", "position", "produkt", "optionen",
              "menge", "einzelpreis", "betrag", "mwst_satz", "grund", "pruefsumme", "mitnehmen"]   # T52: neu am Schluss


def period_csv(rows: dict, tip_list: list[dict] | None = None) -> bytes:
    """Alle Bestellungen und Stornos des Zeitraums, Stornos als Gegenbuchung (negative Menge und Betrag), am Schluss
    das Trinkgeld (typ «trinkgeld», kein Umsatz, ohne MWST)."""
    items_of: dict[int, list[dict]] = defaultdict(list)
    for i in rows["items"]:
        items_of[i["order_id"]].append(i)
    lines_of: dict[int, list[dict]] = defaultdict(list)
    for ci in rows["citems"]:
        lines_of[ci["cancellation_id"]].append(ci)
    buf = io.StringIO()
    raw = csv.writer(buf, delimiter=";", lineterminator="\r\n")

    class _Pad:                                       # Zeilen ohne die neueren Spalten: leer auffüllen
        @staticmethod
        def writerow(row: list) -> None:
            raw.writerow(row + [""] * (len(CSV_HEADER) - len(row)))
    w = _Pad()
    w.writerow(CSV_HEADER)
    bp = lambda v: "" if v is None else f"{v / 100:.2f}"            # noqa: E731
    for o in rows["orders"]:
        for i in items_of[o["id"]]:
            w.writerow([csv_cell(x) for x in (
                "bestellung", o["id"], o["created_at"].replace("T", " "), o["table_label"],
                lb.device_label(o.get("device_cert"), o.get("device")),
                o.get("payment") or "", i.get("line_no") or "", i["name"],
                ", ".join(x for x in (i.get("options"), i.get("note"), i.get("delivery")) if x), i["qty"],
                money(i["price_cents"]), money(i["price_cents"] * i["qty"]), bp(i.get("vat_bp")), "",
                o.get("digest") or "", "1" if o.get("takeaway") else "")])
    for c in rows["cancels"]:
        for ci in lines_of[c["id"]]:
            w.writerow([csv_cell(x) for x in (
                "storno", c["order_id"], c["created_at"].replace("T", " "), "",
                c.get("by_user") or c.get("by_device") or "", "", ci["line_no"], ci["name"], "", -ci["qty"],
                money(ci["price_cents"]), money(-ci["amount_cents"]), bp(ci.get("vat_bp")), c["reason"],
                c.get("digest") or "")])
    for p in rows.get("tab_pay") or []:              # offene Tische: jede Zahlung (Betrag an die Rechnung)
        w.writerow([csv_cell(v) for v in (
            "tischzahlung", f"T{p['tab_id']}", p["created_at"].replace("T", " "), p.get("table_label") or "",
            p.get("by_user") or p.get("by_device") or "", p.get("payment") or "", "", "", "", "", "",
            money(p["amount_cents"]), "", "", "")])
    for x in tip_list or []:
        w.writerow([csv_cell(v) for v in (
            "trinkgeld", x["order"], x["at"].replace("T", " "), x["table"], x["device"], x["payment"], "", "", "", "",
            "", money(x["amount"]), "", "", "")])
    for c in rows.get("corrections") or []:          # T45: Rückerstattung früherer Tage (Umsatz und Trinkgeld minus)
        if c["kind"] == "late_payment":              # Kartenzahlung früherer Tage, nachträglich bestätigt
            w.writerow([csv_cell(v) for v in (
                "nachzahlung", c["order_id"], c["created_at"].replace("T", " "), "", "", "payrexx", "", "", "", "", "",
                money(c["amount_cents"]), "", c.get("why") or "", c.get("digest") or "")])
            continue
        cv = json.loads(c.get("vat") or "[]")
        for _code, bp_, cents in cv or [[None, None, c["goods_cents"]]]:
            if cents:
                w.writerow([csv_cell(v) for v in (
                    "korrektur", c["order_id"], c["created_at"].replace("T", " "), "", c.get("by_user") or "",
                    "payrexx", "", "", "", "", "", money(-cents), bp(bp_), c.get("why") or "", c.get("digest") or "")])
        if c["tip_cents"]:
            w.writerow([csv_cell(v) for v in (
                "korrektur_trinkgeld", c["order_id"], c["created_at"].replace("T", " "), "", c.get("by_user") or "",
                "payrexx", "", "", "", "", "", money(-c["tip_cents"]), "", c.get("why") or "", "")])
    return ("﻿" + buf.getvalue()).encode("utf-8")

