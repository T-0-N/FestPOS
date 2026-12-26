"""Kassenbuch – PDF eines Tagesabschlusses (reportlab). Liest nur den gespeicherten Abschluss (Zeile aus closings)."""
from __future__ import annotations

import io
import json

from . import pdf_font  # noqa: F401  (Schrift für alle Zeichen in den PDFs, R67)
from .i18n import t
from .ledger_calc import money


# -- PDF des Abschlusses ----------------------------------------------------------------------------------
PAY_KEYS = {"cash": "ledger.pay.cash", "card": "ledger.pay.card", "twint": "ledger.pay.twint",
            "other": "ledger.pay.other", "payrexx": "ledger.pay.payrexx", "selfuse": "ledger.pay.selfuse",
            "voucher": "ledger.pay.voucher", "invoice": "ledger.pay.invoice", "none": "ledger.pay.none"}
VAT_KEYS = {"normal": "ledger.vat.normal", "reduced": "ledger.vat.reduced", "lodging": "ledger.vat.lodging"}


def _who(v: str | None) -> str:
    if v and v.startswith("device:"):
        return t("ledger.who.device", name=v[7:])
    if v and v.startswith("staff:"):                            # persönliche Anmeldung (app/staff.py)
        return t("ledger.who.staff", short=v[6:])
    return v or "–"


def _dt(v: str | None) -> str:
    return (v or "–").replace("T", " ")[:16]


def anomaly_text(a: dict, cur: str = "CHF") -> str:
    """Eine Auffälligkeit (app/anomalies.py) als Zeile: «Späte Stornos: 3 (CHF 24.00) – #12, #15, #20»."""
    from .anomalies import TEXT
    key = TEXT.get(str(a.get("code")))
    head = t(key, count=a.get("count", 0), who=a.get("who") or "?", pct=a.get("pct", 0)) if key else str(a.get("code"))
    nums = ", ".join(f"#{n}" for n in a.get("orders") or [])
    return f"{head} ({cur} {money(a.get('cents') or 0)})" + (f" – {nums}" if nums else "")


def closing_pdf(r: dict) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas

    s = json.loads(r["summary"])
    cur = s.get("currency") or "CHF"
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(t("ledger.pdf.title", no=r["id"]))
    W, H = A4
    left, right = 18 * mm, W - 18 * mm
    y = [H - 20 * mm]

    def need(h: float) -> None:
        if y[0] - h < 18 * mm:
            c.showPage()
            y[0] = H - 20 * mm

    def text(s_: str, *, size: float = 10, bold: bool = False, x: float | None = None, gap: float = 1.35) -> None:
        need(size * gap)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(left if x is None else x, y[0], s_)
        y[0] -= size * gap

    def row(cols: list[tuple[str, float, str]], *, bold: bool = False, size: float = 9.5) -> None:
        """cols: (Text, x-Position, l|r)"""
        need(size * 1.4)
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        for txt, x, al in cols:
            (c.drawRightString if al == "r" else c.drawString)(x, y[0], txt)
        y[0] -= size * 1.4

    def rule() -> None:
        need(6)
        c.setLineWidth(0.5)
        c.line(left, y[0] + 3, right, y[0] + 3)
        y[0] -= 4

    text(t("ledger.pdf.title", no=r["id"]), size=16, bold=True, gap=1.5)
    text(s.get("event_name") or "", size=11)
    if s.get("vat_enabled") and s.get("vat_number"):
        text(t("ledger.pdf.vat_number", number=s["vat_number"]), size=9.5)
    y[0] -= 4
    for k, v in ((t("ledger.pdf.created"), f"{_dt(r['created_at'])} – {_who(r['by_user'])}"),
                 (t("ledger.pdf.period"), f"{_dt(r['period_from'])} – {_dt(r['period_to'])}"),
                 (t("ledger.pdf.orders"), t("ledger.pdf.orders_range", count=r["orders"], first=r["first_order"] or "–",
                                           last=r["last_order"] or "–"))):
        row([(k, left, "l"), (v, left + 45 * mm, "l")])
    y[0] -= 4
    text(t("ledger.pdf.turnover"), size=12, bold=True)
    for k, v, b in ((t("ledger.pdf.gross"), r["gross_cents"], False), (t("ledger.pdf.storno"), -r["storno_cents"], False),
                    (t("ledger.pdf.net"), r["net_cents"], True)):
        row([(k, left, "l"), (f"{cur} {money(v)}", left + 110 * mm, "r")], bold=b)
    y[0] -= 4
    text(t("ledger.pdf.by_payment"), size=12, bold=True)
    for k, v in s["by_payment"].items():
        row([(t(PAY_KEYS.get(k, "ledger.pay.none")), left, "l"), (f"{cur} {money(v)}", left + 110 * mm, "r")])
    y[0] -= 4
    cr = s.get("corrections") or {}
    if (s.get("payrexx") or {}).get("count") or cr.get("count") or (s.get("late_payments") or {}).get("count"):
        row([(t("ledger.pdf.payrexx", count=s["payrexx"]["count"]), left, "l"),
             (f"{cur} {money(s['payrexx']['cents'])}", left + 110 * mm, "r")])
    pm = (s.get("payrexx") or {}).get("manual") or {}
    if pm.get("count"):                                       # F1: von Hand bestätigt – mit Payrexx vergleichen
        row([(t("ledger.pdf.payrexx_manual", count=pm["count"]), left + 4 * mm, "l"),
             (f"{cur} {money(pm['cents'])}", left + 110 * mm, "r")], bold=True, size=8.5)
    pd = s.get("price_diff") or {}
    if pd.get("count"):                                       # Preis beim Kassieren anders (offline, Preis geändert)
        row([(t("ledger.pdf.price_diff", count=pd["count"]), left, "l"),
             (f"{cur} {money(pd['cents'])}", left + 110 * mm, "r")], bold=True, size=8.5)
    lp = s.get("late_payments") or {}
    if lp.get("count"):                                       # T45: Kartenzahlungen früherer Tage (im Betrag oben)
        row([(t("ledger.pdf.late_payments", count=lp["count"], tip=money(lp["tip"])), left, "l"),
             (f"{cur} +{money(lp['cents'])}", left + 110 * mm, "r")])
    if cr.get("count"):                                       # T45: Rückerstattungen früherer Tage (im Betrag oben)
        row([(t("ledger.pdf.corrections", count=cr["count"], tip=money(cr["tip"])), left, "l"),
             (f"{cur} −{money(cr['cents'])}", left + 110 * mm, "r")])
        for x in cr.get("list") or []:
            row([(t("ledger.pdf.correction_line", order=x["order"], at=(x["at"] or "").replace("T", " ")[:16],
                    why=x.get("why") or ""), left + 4 * mm, "l"), (f"−{money(x['amount'])}", left + 110 * mm, "r")])
    tp = s.get("tips") or {}
    if tp.get("total") or tp.get("paid_out"):               # Trinkgeld: kein Umsatz, keine MWST
        y[0] -= 4
        text(t("ledger.pdf.tips"), size=12, bold=True)
        for k, v in (tp.get("by_payment") or {}).items():
            row([(t(PAY_KEYS.get(k, "ledger.pay.none")), left, "l"), (f"{cur} {money(v)}", left + 110 * mm, "r")])
        row([(t("ledger.pdf.tips_total"), left, "l"), (f"{cur} {money(tp.get('total'))}", left + 110 * mm, "r")],
            bold=True)
        for d in tp.get("by_device") or []:
            row([(t("ledger.pdf.tips_device", device=d["device"][:40]), left, "l"),
                 (money(d["amount"]), left + 110 * mm, "r")], size=8.5)
        text(t("ledger.pdf.tips_hint"), size=8.5)
    dep = s.get("depot")                                    # F2: Depot – kein Umsatz, keine MWST
    if dep:
        y[0] -= 4
        text(t("ledger.pdf.depot"), size=12, bold=True)
        for k, v in ((t("ledger.pdf.depot_out"), dep["out"]), (t("ledger.pdf.depot_back"), -dep["back"]),
                     (t("ledger.pdf.depot_paid"), -dep["paid"]), (t("ledger.pdf.depot_saldo"), dep["saldo"])):
            row([(k, left, "l"), (f"{cur} {money(v)}", left + 110 * mm, "r")], bold=k == t("ledger.pdf.depot_saldo"))
        for x in dep["kinds"]:
            row([(t("ledger.pdf.depot_kind", name=x["name"][:30], out=x["out"], back=x["back"] + x["paid"]), left + 4 * mm, "l"),
                 (money(x["cents"]), left + 110 * mm, "r")], size=8.5)
        text(t("ledger.pdf.depot_hint"), size=8.5)
    y[0] -= 4
    text(t("ledger.pdf.cash_check"), size=12, bold=True)
    tip_in = ((t("ledger.pdf.tips_total"), tp["total"]),) if tp.get("total") else ()
    tip_out = ((t("ledger.pdf.tip_out"), tp["paid_out"]),) if tp.get("paid_out") is not None else ()
    for k, v in ((t("ledger.pdf.float"), r["float_cents"]), *tip_in, (t("ledger.pdf.card"), r["card_cents"]),
                 (t("ledger.pdf.twint"), r["twint_cents"]), (t("ledger.pdf.other"), r["other_cents"]), *tip_out,
                 (t("ledger.pdf.expected"), r["expected_cents"]), (t("ledger.pdf.counted"), r["counted_cents"]),
                 (t("ledger.pdf.difference"), r["difference_cents"])):
        row([(k, left, "l"), ("–" if v is None else f"{cur} {money(v)}", left + 110 * mm, "r")],
            bold=k == t("ledger.pdf.difference"))
    if r.get("note"):
        text(t("ledger.pdf.note", note=r["note"]), size=9.5)
    if s.get("by_vat"):
        y[0] -= 4
        text(t("ledger.pdf.vat"), size=12, bold=True)
        row([(t("ledger.pdf.vat_rate"), left, "l"), (t("ledger.pdf.vat_gross"), left + 80 * mm, "r"),
             (t("ledger.pdf.vat_amount"), left + 115 * mm, "r"), (t("ledger.pdf.vat_net"), left + 150 * mm, "r")],
            bold=True)
        for v in s["by_vat"]:
            row([(f"{t(VAT_KEYS.get(v['code'], 'ledger.vat.normal'))} {v['bp'] / 100:.1f} %", left, "l"),
                 (money(v["gross"]), left + 80 * mm, "r"), (money(v["vat"]), left + 115 * mm, "r"),
                 (money(v["net"]), left + 150 * mm, "r")])
    y[0] -= 4
    text(t("ledger.pdf.by_device"), size=12, bold=True)
    row([(t("ledger.pdf.device"), left, "l"), (t("ledger.pdf.count"), left + 70 * mm, "r"),
         (t("ledger.pdf.storno"), left + 110 * mm, "r"), (t("ledger.pdf.net"), left + 150 * mm, "r")], bold=True)
    for d in s["by_device"]:
        row([(d["device"][:40], left, "l"), (str(d["orders"]), left + 70 * mm, "r"),
             (money(d["storno"]), left + 110 * mm, "r"), (money(d["net"]), left + 150 * mm, "r")])
    if s.get("by_staff"):                                     # persönliche Anmeldung: Abrechnung pro Person
        y[0] -= 4
        text(t("ledger.pdf.by_staff"), size=12, bold=True)
        row([(t("ledger.pdf.staff"), left, "l"), (t("ledger.pdf.staff_cash"), left + 70 * mm, "r"),
             (t("ledger.pdf.staff_other"), left + 110 * mm, "r"), (t("ledger.pdf.staff_tips"), left + 150 * mm, "r")],
            bold=True)
        for d in s["by_staff"]:
            bp = d.get("by_payment") or {}
            cash = bp.get("cash", 0) + bp.get("none", 0)
            row([(d["staff"][:40], left, "l"), (money(cash), left + 70 * mm, "r"),
                 (money(sum(bp.values()) - cash), left + 110 * mm, "r"), (money(d.get("tips", 0)), left + 150 * mm, "r")])
        text(t("ledger.pdf.by_staff_hint"), size=8.5)
    if s.get("storno_list"):
        y[0] -= 4
        text(t("ledger.pdf.stornos"), size=12, bold=True)
        for x in s["storno_list"]:
            row([(f"#{x['order']:04d}", left, "l"), (_dt(x["at"])[11:], left + 18 * mm, "l"),
                 (_who(x["by"])[:22], left + 32 * mm, "l"), (x["reason"][:48], left + 72 * mm, "l"),
                 (money(-x["amount"]), right, "r")], size=8.5)
    y[0] -= 4
    text(t("ledger.pdf.by_product"), size=12, bold=True)
    row([(t("ledger.pdf.product"), left, "l"), (t("ledger.pdf.qty"), left + 95 * mm, "r"),
         (t("ledger.pdf.price"), left + 125 * mm, "r"), (t("ledger.pdf.amount"), left + 160 * mm, "r")], bold=True)
    for p in s["by_product"]:
        q = p["qty"] - p["storno_qty"]
        row([(p["name"][:50], left, "l"), (str(q), left + 95 * mm, "r"), (money(p["price"]), left + 125 * mm, "r"),
             (money(p["amount"]), left + 160 * mm, "r")], size=9)
    y[0] -= 4
    rc = s.get("receipts") or {}
    if rc.get("count") or rc.get("copies"):
        text(t("ledger.pdf.receipts"), size=12, bold=True)
        text(t("ledger.pdf.receipts_line", count=rc.get("count", 0), first=rc.get("first") or "–",
               last=rc.get("last") or "–", amount=money(rc.get("amount", 0)), copies=rc.get("copies", 0),
               gaps=", ".join(rc.get("gaps") or []) or "–"), size=9)
        y[0] -= 4
    anom = s.get("anomalies") or []                         # S2: Auffälligkeiten (ältere Abschlüsse: keine)
    if "anomalies" in s:
        text(t("ledger.pdf.anomalies"), size=12, bold=True)
        if not anom:
            text(t("ledger.pdf.anomalies_none"), size=9)
        for a in anom:
            text(anomaly_text(a, cur), size=9)
        y[0] -= 4
    text(t("ledger.pdf.check"), size=12, bold=True)
    ch = s["check"]
    text(t("ledger.pdf.check_digests", ok=ch["ok"], bad=len(ch["bad"]), other=ch["other_key"],
           missing=ch["missing"]), size=9)
    if ch["bad"]:
        text(t("ledger.pdf.check_bad", list=", ".join(ch["bad"][:30])), size=9, bold=True)
    text(t("ledger.pdf.check_gaps", list=", ".join(ch["gaps"]) or "–"), size=9)
    text(t("ledger.pdf.hash", hash=r["chain_hash"]), size=8)
    text(t("ledger.pdf.prev_hash", hash=r["prev_hash"] or "–"), size=8)
    from .ledger import paper_code                           # S3: zum Aufbewahren auf Papier
    text(t("ledger.pdf.paper_code", code=paper_code(r["chain_hash"])), size=11, bold=True)
    text(t("ledger.pdf.paper_hint"), size=8)
    if r.get("sig"):                                          # T50: signiert – Fingerabdruck des Prüfschlüssels
        from . import ledger_base as lb
        text(t("ledger.pdf.signed", fingerprint=lb.fingerprint()), size=8)
    text(t("ledger.pdf.notice"), size=7.5)                    # T47: ohne Gewähr, Betreiber verantwortlich
    y[0] -= 14
    need(30 * mm)
    c.setLineWidth(0.5)
    for i, k in enumerate(("ledger.pdf.sign_counted", "ledger.pdf.sign_checked")):
        x = left + i * 90 * mm
        c.line(x, y[0], x + 75 * mm, y[0])
        c.setFont("Helvetica", 8.5)
        c.drawString(x, y[0] - 11, t(k))
    c.showPage()
    c.save()
    return buf.getvalue()

