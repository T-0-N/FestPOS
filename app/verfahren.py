"""Verfahrensdokumentation dieser Anlage als PDF-Vorlage (T49).

Aus dem tatsächlichen Stand: Version und Updates, Pi und Drucker, Handhelds pro Rolle, Einstellungen zu MWST,
Zahlart, Quittung und Tagesabschluss, Benutzer der Verwaltung und Personal (ohne Geheimnisse), die Abläufe und eine
Seite zum Unterschreiben. Ausdrücklich eine Vorlage: der Betreiber prüft, ergänzt und verantwortet sie (T47) – FestPOS
bestätigt damit nichts.
"""
from __future__ import annotations

import base64
import io
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from . import pdf_font  # noqa: F401  (Schrift für alle Zeichen in den PDFs, R67)
from . import ledger_base as lb
from .core import APP_VERSION, Config, admin, current_user, db, rt
from .i18n import t
from .ledger_pdf import VAT_KEYS
from .store import Store, now_iso

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

UPDATES = ("update_pi", "update_usb", "update_upload")
# Abläufe: je Titel und Absatz
FLOWS = (("ledger.verfahren.flow.order.title", "ledger.verfahren.flow.order"),
         ("ledger.verfahren.flow.payment.title", "ledger.verfahren.flow.payment"),
         ("ledger.verfahren.flow.storno.title", "ledger.verfahren.flow.storno"),
         ("ledger.verfahren.flow.receipt.title", "ledger.verfahren.flow.receipt"),
         ("ledger.verfahren.flow.closing.title", "ledger.verfahren.flow.closing"),
         ("ledger.verfahren.flow.backup.title", "ledger.verfahren.flow.backup"),
         ("ledger.verfahren.flow.archive.title", "ledger.verfahren.flow.archive"),
         ("ledger.verfahren.flow.log.title", "ledger.verfahren.flow.log"))
PAY_MODE = {"off": "ledger.verfahren.pm.off", "optional": "ledger.verfahren.pm.optional",
            "required": "ledger.verfahren.pm.required"}
HEAD_KEYS = ("ledger.verfahren.l.operator", "ledger.verfahren.l.event", "ledger.verfahren.l.responsible",
             "ledger.verfahren.l.cashier", "ledger.verfahren.l.advisor")
SIGN_KEYS = ("ledger.verfahren.l.board", "ledger.verfahren.l.cashier")
SIGN_LINES = ("ledger.verfahren.l.name", "ledger.verfahren.l.place_date", "ledger.verfahren.l.signature")


def _on(store: Store, key: str) -> str:
    return t("ledger.verfahren.on") if store.setting(key, "0") == "1" else t("ledger.verfahren.off")


def facts(store: Store) -> dict:
    """Alles, was ins PDF kommt – ohne Geheimnisse (Passwörter, PIN, Schlüssel, Adressen der Gäste)."""
    s = store.setting
    rates = store.query("SELECT code, rate_bp, valid_from FROM vat_rates ORDER BY code, valid_from")
    updates = store.query(f"SELECT at, action, details FROM audit_log WHERE action IN ({','.join('?' * len(UPDATES))}) "
                          f"ORDER BY id DESC LIMIT 15", UPDATES)
    users = store.query("SELECT name, role, active, created_at, last_login, totp FROM users ORDER BY name")
    staff = store.query("SELECT role, state, COUNT(*) AS n FROM staff GROUP BY role, state ORDER BY role, state")
    # T49: Geräte mit Namen – gültige Geräte (Erneuerungen gehören zum selben Gerät), Rolle nach Geräte-ID
    from . import device_ids
    lins = device_ids.lineages(store)
    roles = {r["device_id"]: r["role"] for r in store.query("SELECT device_id, role FROM device_role_ids")}
    devices = sorted(({"role": roles.get(k, "service"), "name": x["name"]} for k, x in lins.items()
                      if x["valid"] and not x["removed"]), key=lambda d: (d["role"], d["name"].casefold()))
    printers = store.query("SELECT id, name, host, port, enabled FROM printers ORDER BY id")
    rp = int(s("receipt_printer_id", "0") or 0)
    rc = store.query_one("SELECT COUNT(*) AS n, MIN(no) AS a, MAX(no) AS b FROM receipts WHERE no IS NOT NULL") or {}
    cl = store.query_one("SELECT COUNT(*) AS n, MAX(created_at) AS last FROM closings") or {}
    first = store.scalar("SELECT MIN(at) FROM audit_log")
    pm = s("payment_mode", "off")
    return {
        "event": s("event_name", "") or "", "app": APP_VERSION, "node": Config.node, "peers": len(Config.peers) or 1,
        "created_at": now_iso(), "first_log": first, "key_id": lb.key_id(), "sign_fp": lb.fingerprint(),
        "sign_from": int(s("sign_from", "") or 0) or None,
        "sign_key": base64.b64encode(lb.public_key()).decode(), "currency": s("currency", "CHF") or "CHF",
        "updates": [{"at": u["at"], "kind": u["action"], "version": (json.loads(u["details"] or "{}") or {}).get("version")}
                    for u in updates],
        "printers": [{"name": p["name"], "addr": f"{p['host']}:{p['port']}", "enabled": bool(p["enabled"]),
                      "receipt": p["id"] == rp} for p in printers],
        "devices": {r: [d["name"] for d in devices if d["role"] == r] for r in dict.fromkeys(d["role"] for d in devices)},
        "settings": [
            (t("ledger.verfahren.s.vat"), _on(store, "vat_enabled")),
            (t("ledger.verfahren.s.vat_number"), s("vat_number", "") or "–"),
            (t("ledger.verfahren.s.payment_mode"), t(PAY_MODE[pm]) if pm in PAY_MODE else pm),
            (t("ledger.verfahren.s.tips"), _on(store, "tips_enabled")),
            (t("ledger.verfahren.s.vouchers"), _on(store, "vouchers_enabled")),
            (t("ledger.verfahren.s.depot"), _on(store, "depot_enabled")),
            (t("ledger.verfahren.s.selfuse"), _on(store, "selfuse_enabled")),
            (t("ledger.verfahren.s.tab_mode"), t("ledger.verfahren.tab.open") if s("tab_mode", "now") == "open" else t("ledger.verfahren.tab.now")),
            (t("ledger.verfahren.s.staff_login"), _on(store, "staff_login")),
            (t("ledger.verfahren.s.test"), _on(store, "test_enabled")),
        ],
        "vat_rates": [{"code": r["code"], "rate": r["rate_bp"] / 100, "from": r["valid_from"]} for r in rates],
        "receipts": {"printer": next((p["name"] for p in printers if p["id"] == rp), None),
                     "header": s("receipt_header", "") or "", "footer": s("receipt_footer", "") or "",
                     "count": rc.get("n") or 0, "first": rc.get("a"), "last": rc.get("b")},
        "closings": {"count": cl.get("n") or 0, "last": cl.get("last")},
        "users": [{"name": u["name"], "role": u["role"], "active": bool(u["active"]), "since": u["created_at"],
                   "last": u["last_login"], "twofa": bool(u["totp"])} for u in users],
        "staff": [{"role": r["role"], "state": r["state"], "n": r["n"]} for r in staff],
    }


ROLES = ("service", "storno", "lead", "gate")


def _role(r: str) -> str:
    return t(f"admin.staff.role_{r}") if r in ROLES else r


def _device_role(r: str) -> str:
    """Rolle eines Geräts (Handheld bzw. Statusanzeige) – andere Texte als die Rollen des Personals (R69)."""
    return t(f"admin.devices.role_{r}") if r in lb.DEVICE_ROLES else r


def _user_role(r: str) -> str:
    return t(f"admin.users.role_{r}") if r in ("admin", "lead", "view") else r


def _state(v: str) -> str:
    return t(f"admin.staff.state_{v}") if v in ("active", "blocked", "pending") else v


def _d(v: str | None) -> str:
    return (v or "–").replace("T", " ")[:16]


def pdf(f: dict) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(t("ledger.verfahren.title"))
    W, H = A4
    left, right = 18 * mm, W - 18 * mm
    y = [H - 20 * mm]

    def need(h: float) -> None:
        if y[0] - h < 18 * mm:
            c.showPage()
            y[0] = H - 20 * mm

    def para(s: str, *, size: float = 9.5, bold: bool = False, indent: float = 0, gap: float = 1.35) -> None:
        font = "Helvetica-Bold" if bold else "Helvetica"
        for line in (simpleSplit(s, font, size, right - left - indent) or [""]):
            need(size * gap)
            c.setFont(font, size)
            c.drawString(left + indent, y[0], line)
            y[0] -= size * gap

    def head(s: str) -> None:
        y[0] -= 8
        need(40)
        para(s, size=12.5, bold=True, gap=1.5)

    def kv(k: str, v: str) -> None:
        lines = simpleSplit(v, "Helvetica", 9.5, right - left - 62 * mm) or [""]
        need(9.5 * 1.35 * min(len(lines), 3))           # kurze Werte zusammen; lange laufen auf die nächste Seite
        c.setFont("Helvetica", 9.5)
        c.drawString(left, y[0], k)
        for line in lines:
            need(9.5 * 1.35)                             # Platz pro Zeile (z. B. lange Gerätelisten)
            c.setFont("Helvetica", 9.5)
            c.drawString(left + 62 * mm, y[0], line)
            y[0] -= 9.5 * 1.35

    def lines(n: int, label: str = "") -> None:
        for i in range(n):
            need(10 * mm)
            y[0] -= 7 * mm
            c.setLineWidth(0.4)
            if label and i == 0:
                c.setFont("Helvetica", 9)
                c.drawString(left, y[0] + 1.5, label)
                c.line(left + 40 * mm, y[0], right, y[0])
            else:
                c.line(left, y[0], right, y[0])
        y[0] -= 4 * mm

    para(t("ledger.verfahren.title"), size=17, bold=True, gap=1.4)
    para(f["event"] or "FestPOS", size=11.5)
    para(t("ledger.verfahren.stand", at=_d(f["created_at"]), app=f["app"], node=str(f["node"]).upper()), size=9.5)
    y[0] -= 4
    para(t("ledger.verfahren.template"), size=9.5, bold=True)

    head(t("ledger.verfahren.h.operator"))
    para(t("ledger.verfahren.operator_hint"))
    for k in HEAD_KEYS:
        lines(1, t(k))

    head(t("ledger.verfahren.h.system"))
    kv(t("ledger.verfahren.k.app"), f["app"])
    kv(t("ledger.verfahren.k.pis"), t("ledger.verfahren.pis", count=f["peers"], node=str(f["node"]).upper()))
    kv(t("ledger.verfahren.k.since"), _d(f["first_log"]))
    kv(t("ledger.verfahren.k.key"), f["key_id"])
    kv(t("ledger.verfahren.k.sign_fp"), f["sign_fp"])
    kv(t("ledger.verfahren.k.sign_key"), f["sign_key"])
    kv(t("ledger.verfahren.k.sign_from"), str(f["sign_from"]) if f["sign_from"] else t("ledger.verfahren.sign_from_none"))
    if not f["devices"]:
        kv(t("ledger.verfahren.k.devices"), "–")
    for r, names in f["devices"].items():
        kv(t("ledger.verfahren.k.devices"), f"{_device_role(r)} ({len(names)}): {', '.join(names)}")
    for p in f["printers"]:
        kv(t("ledger.verfahren.k.printer"), p["name"] + f" ({p['addr']})" + ("" if p["enabled"] else " – " + t("ledger.verfahren.off"))
           + (" – " + t("ledger.verfahren.receipt_printer") if p["receipt"] else ""))
    if f["updates"]:
        kv(t("ledger.verfahren.k.updates"), "; ".join(f"{_d(u['at'])[:10]} {u['version'] or '?'}" for u in f["updates"]))

    head(t("ledger.verfahren.h.settings"))
    for k, v in f["settings"]:
        kv(k, v)
    if f["vat_rates"]:
        kv(t("ledger.verfahren.k.vat_rates"), "; ".join(f"{t(VAT_KEYS[r['code']]) if r['code'] in VAT_KEYS else r['code']} {r['rate']:.1f} % "
                                                f"{t('ledger.verfahren.from', date=r['from'])}" for r in f["vat_rates"]))

    head(t("ledger.verfahren.h.receipts"))
    r = f["receipts"]
    kv(t("ledger.verfahren.k.receipt_printer"), r["printer"] or t("ledger.verfahren.no_receipts"))
    kv(t("ledger.verfahren.k.receipt_header"), r["header"].replace("\n", " · ") or "–")
    kv(t("ledger.verfahren.k.receipt_footer"), r["footer"].replace("\n", " · ") or "–")
    kv(t("ledger.verfahren.k.receipt_count"), t("ledger.verfahren.receipt_count", count=r["count"], first=r["first"],
                                         last=r["last"]) if r["count"] else "0")
    kv(t("ledger.verfahren.k.closings"), t("ledger.verfahren.closings", count=f["closings"]["count"], last=_d(f["closings"]["last"])))

    head(t("ledger.verfahren.h.users"))
    kv("admin", t("ledger.verfahren.admin_conf"))
    for u in f["users"]:
        kv(u["name"], ", ".join(x for x in (
            _user_role(u["role"]), "" if u["active"] else t("ledger.verfahren.blocked"), t("ledger.verfahren.twofa") if u["twofa"] else "",
            t("ledger.verfahren.last_login", at=_d(u["last"])) if u["last"] else "") if x))
    if f["staff"]:
        kv(t("ledger.verfahren.k.staff"), "; ".join(
            f"{_role(x['role'])}{'' if x['state'] == 'active' else ' (' + _state(x['state']) + ')'}: {x['n']}"
            for x in f["staff"]))

    head(t("ledger.verfahren.h.flows"))
    for title, body in FLOWS:
        para(t(title), bold=True)
        para(t(body))
        y[0] -= 3

    head(t("ledger.verfahren.h.additions"))
    para(t("ledger.verfahren.additions_hint"))
    lines(8)

    c.showPage()
    y[0] = H - 20 * mm
    para(t("ledger.verfahren.h.sign"), size=14, bold=True, gap=1.5)
    para(t("ledger.verfahren.sign_text"))
    for k in SIGN_KEYS:
        y[0] -= 10
        para(t(k), bold=True)
        for lab in SIGN_LINES:
            lines(1, t(lab))
    y[0] -= 10
    para(t("ledger.verfahren.footer"), size=8.5)
    c.save()
    return buf.getvalue()


@admin_router.get("/export/verfahren.pdf")
async def export_verfahren(request: Request):
    """Nur Admin: Verfahrensdokumentation dieser Anlage als PDF-Vorlage (T49)."""
    f = await db(facts, rt.store)
    data = await db(pdf, f)
    await db(lb.audit, rt.store, (current_user(request) or {}).get("name"), "verfahren_pdf", app=f["app"])
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="festpos-verfahren-{f["created_at"][:10]}.pdf"'})
