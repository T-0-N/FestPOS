"""Prüfliste für den Betreiber (T55): was er vor und während dem Einsatz als Kasse selbst prüfen und einrichten sollte.

Pro Punkt: was zu prüfen ist, und – wo FestPOS es weiss – der Stand dieser Anlage (z.B. «MWST eingeschaltet, Nummer:
Prüfziffer stimmt nicht»). Als PDF zum Abhaken für Kassier und Revisionsstelle. Ausdrücklich keine Bestätigung durch
FestPOS: abgehakt wird von Hand, die Prüfung durch Fachleute ist Sache des Betreibers (T47).
"""
from __future__ import annotations

import io

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from . import pdf_font  # noqa: F401  (Schrift für alle Zeichen in den PDFs, R67)
from . import ledger_base as lb
from .core import APP_VERSION, admin, current_user, db, rt
from .i18n import t
from .store import Store, now_iso

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])


def _d(v: str | None) -> str:
    return (v or "–").replace("T", " ")[:10]


def items(store: Store) -> list[dict]:
    """[{title, hint, state, warn}] – state: Stand der Anlage (oder ""), warn: FestPOS sieht hier etwas Offenes."""
    from . import betreiber, maintenance, saison
    s = store.setting
    vat_on = lb.vat_enabled(store)
    number = s("vat_number", "") or ""
    problem = lb.uid_problem(number)
    header = (s("receipt_header", "") or "").strip()
    rp = int(s("receipt_printer_id", "0") or 0)
    cl = store.query_one("SELECT COUNT(*) AS n, MAX(created_at) AS last FROM closings") or {}
    diff = store.scalar("SELECT COUNT(*) FROM closings WHERE COALESCE(difference_cents, 0) <> 0") or 0
    open_old = store.scalar("SELECT COUNT(*) FROM orders WHERE closing_id IS NULL AND test=0 AND created_at < "
                            "strftime('%Y-%m-%dT%H:%M:%S', 'now', 'localtime', '-2 days')") or 0
    pw = maintenance.password_info()
    last = saison._last()
    checked = saison._checked()
    gast = s("gast_open", "0") == "1"
    users = store.query("SELECT role, totp FROM users WHERE active=1")
    no2fa = sum(1 for u in users if u["role"] == "admin" and not u["totp"])
    out = [
        ("ledger.check.notice", "ledger.check.notice_hint",
         t("ledger.check.s_notice_open") if betreiber.open_(store) else t("ledger.check.s_notice_ok"), betreiber.open_(store)),
        ("ledger.check.vat_duty", "ledger.check.vat_duty_hint",
         t("ledger.check.s_vat_on") if vat_on else t("ledger.check.s_vat_off"), False),
        ("ledger.check.vat_number", "ledger.check.vat_number_hint",
         (t("ledger.check.s_number_missing") if not number else t("ledger.check.s_number_problem") if problem
          else t("ledger.check.s_number_ok", number=number)) if vat_on else "", vat_on and (not number or bool(problem))),
        ("ledger.check.receipt", "ledger.check.receipt_hint",
         t("ledger.check.s_receipt", header=header.replace("\n", " · ")[:80] or "–",
           printer=t("ledger.verfahren.on") if rp else t("ledger.verfahren.off")), not header and bool(rp)),
        ("ledger.check.closing", "ledger.check.closing_hint",
         t("ledger.check.s_closing", count=cl.get("n") or 0, last=_d(cl.get("last")))
         + (" " + t("ledger.check.s_open_old", count=open_old) if open_old else ""), bool(open_old)),
        ("ledger.check.cash", "ledger.check.cash_hint", t("ledger.check.s_diff", count=diff) if diff else "", False),
        ("ledger.check.backup", "ledger.check.backup_hint",
         t("ledger.check.s_backup_printed") if pw["set"] and pw["printed"] else t("ledger.check.s_backup_unprinted"),
         not (pw["set"] and pw["printed"])),
        ("ledger.check.archive", "ledger.check.archive_hint",
         (t("ledger.check.s_archive", date=_d(last.get("at"))) if last else t("ledger.check.s_archive_never"))
         + " " + (t("ledger.check.s_checked", date=_d(checked.get("at"))) if checked else ""),
         saison.due() or saison.check_due()),
        ("ledger.check.privacy", "ledger.check.privacy_hint",
         t("ledger.check.s_privacy_due") if saison.due() else "", saison.due()),
        ("ledger.check.users", "ledger.check.users_hint",
         t("ledger.check.s_users", count=len(users), no2fa=no2fa), bool(no2fa)),
        ("ledger.check.key", "ledger.check.key_hint", t("ledger.check.s_key", fingerprint=lb.fingerprint()), False),
        ("ledger.check.doc", "ledger.check.doc_hint", "", False),
        ("ledger.check.gast", "ledger.check.gast_hint",
         t("ledger.check.s_gast_on") if gast else t("ledger.check.s_gast_off"), False),
        ("ledger.check.advisor", "ledger.check.advisor_hint", "", False),
    ]
    return [{"title": t(a), "hint": t(b), "state": st, "warn": bool(w)} for a, b, st, w in out]


def pdf(rows: list[dict], event: str) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(t("ledger.check.title"))
    W, H = A4
    left, right = 18 * mm, W - 18 * mm
    y = [H - 20 * mm]

    def need(h: float) -> None:
        if y[0] - h < 18 * mm:
            c.showPage()
            y[0] = H - 20 * mm

    def para(s: str, *, size: float = 9.5, bold: bool = False, x: float = 0, gap: float = 1.35) -> None:
        font = "Helvetica-Bold" if bold else "Helvetica"
        for line in simpleSplit(s, font, size, right - left - x) or [""]:
            need(size * gap)
            c.setFont(font, size)
            c.drawString(left + x, y[0], line)
            y[0] -= size * gap

    para(t("ledger.check.title"), size=17, bold=True, gap=1.4)
    para(event or "FestPOS", size=11.5)
    para(t("ledger.check.stand", at=now_iso().replace("T", " ")[:16], app=APP_VERSION), size=9)
    y[0] -= 3
    para(t("ledger.check.intro"), bold=True)
    y[0] -= 4
    for n, r in enumerate(rows, 1):
        lines = len(simpleSplit(r["hint"], "Helvetica", 9, right - left - 9 * mm)) + (2 if r["state"] else 1)
        need(9.5 * 1.35 * (lines + 1))
        c.setLineWidth(0.8)
        c.rect(left, y[0] - 1.5, 3.6 * mm, 3.6 * mm)                  # zum Abhaken von Hand
        para(f"{n}. {r['title']}", bold=True, x=9 * mm)
        para(r["hint"], size=9, x=9 * mm)
        if r["state"]:
            para(t("ledger.check.state_warn" if r["warn"] else "ledger.check.state_ok", state=r["state"]),
                 size=8.5, bold=r["warn"], x=9 * mm)
        y[0] -= 4
    y[0] -= 6
    para(t("ledger.check.footer"), size=8.5)
    for lab in ("ledger.verfahren.l.name", "ledger.verfahren.l.place_date", "ledger.verfahren.l.signature"):
        need(10 * mm)
        y[0] -= 7 * mm
        c.setFont("Helvetica", 9)
        c.drawString(left, y[0] + 1.5, t(lab))
        c.setLineWidth(0.4)
        c.line(left + 40 * mm, y[0], right, y[0])
    c.save()
    return buf.getvalue()


@admin_router.get("/export/pruefliste.pdf")
async def export_pruefliste(request: Request):
    """Nur Admin: Prüfliste für den Betreiber mit dem Stand dieser Anlage (T55)."""
    rows = await db(items, rt.store)
    data = await db(pdf, rows, await db(rt.store.setting, "event_name", ""))
    await db(lb.audit, rt.store, (current_user(request) or {}).get("name"), "pruefliste_pdf",
             open=sum(1 for r in rows if r["warn"]))
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="festpos-pruefliste-{now_iso()[:10]}.pdf"'})

