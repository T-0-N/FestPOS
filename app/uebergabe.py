"""Übergabe der Anlage an einen anderen Veranstalter (T60, Verleih).

Die Daten zweier Betreiber dürfen sich nie mischen. Die Übergabe geht nur, wenn der bisherige Betreiber seine
Aufzeichnungen mitnehmen konnte: alles abgeschlossen (keine offenen Bestellungen, Tische, Kartenzahlungen,
Rechnungen), die Saison archiviert (Saison-Archiv bestätigt, Gastdaten gelöscht) und das Paket für die
Steuerprüfung nach dem letzten Abschluss heruntergeladen. Dann löscht ein Schritt alles, was zum bisherigen
Betreiber gehört (Bestellungen, Abschlüsse, Protokoll, Personal, Benutzer, Rechnungen, Gutscheine, Zugänge zu
Payrexx und zur QR-Bestellung, Kopf der Quittung, MWST-Nummer, Veranstaltung, Logo …). Bleiben: Geräte, Drucker,
Netz, Preisliste, Tische, MWST-Sätze. Die Nummern beginnen wieder bei 1, die Kette der Abschlüsse neu.

Das Übergabeprotokoll (PDF) hält fest, was übergeben und gelöscht wurde, mit Fingerabdruck des Prüfschlüssels und
letztem Kettenwert – unterschreiben beide Seiten. Es steht auch als erster Eintrag im neuen Protokoll.
Der Prüfschlüssel folgt aus CLUSTER_SECRET und bleibt (ein neues CLUSTER_SECRET machte auch die verschlüsselten
Geheimnisse der Anlage unlesbar) – Entscheid: getrennte Schlüssel je Betreiber vorerst nicht.
"""
from __future__ import annotations

import io
import json
import time

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import pdf_font  # noqa: F401  (Schrift für alle Zeichen in den PDFs, R67)
from . import backup, maintenance, saison, secretbox
from . import ledger_base as lb
from .core import APP_VERSION, Config, admin, current_user, db, log, rt
from .i18n import t
from .store import Store, StoreError, now_iso

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

# Tabellen des bisherigen Betreibers (Reihenfolge: abhängige zuerst). Eigene Pläne fürs Ticketing
# (ticket_plan_seats) bleiben wie der Tischplan – sie gehören zur Anlage, nicht zum Betreiber.
TABLES = ("print_jobs", "cancellation_items", "cancellations", "corrections", "order_payments", "tab_payments",
          "tips", "receipt_copies", "receipts", "voucher_uses", "vouchers", "depot_returns", "selfuse_uses", "helpers",
          "payrexx_payments", "gast_refunds", "gast_orders", "kds_item_done", "kds_done", "invoices",
          "ticket_free", "ticket_seats", "ticket_reservations", "ticket_types", "ticket_shows", "order_items",
          "orders", "tabs", "closings", "audit_log", "staff", "passkey_used", "passkeys", "users", "message_seen",
          "messages", "customer_display", "ticket_void_codes", "kds_seen")      # R65: auch Kundenanzeige, Storno-Codes
# Einstellungen des bisherigen Betreibers (genau oder als Anfang)
SETTINGS = ("event_name", "vat_number", "receipt_header", "receipt_footer", "acct_accounts", "vat_report",
            "invoice_cfg", "invoice_no_floor", "receipt_no_floor", "operator_notice_ack", "season_last",
            "season_checked", "web_site", "web_image", "logo_image", "logo_plate", "gast_domain", "gast_instance",
            "gast_key_enc", "gast_tunnel_enc", "gast_open", "bon_logo_image", "first_steps_hidden",
            "sign_from", "backup_password_old", "backup_password_printed")
PREFIXES = ("payrexx",)
WORD_KEY = "admin.handover.word"                     # Bestätigungswort, je Sprache (R100)
CHECK_TEXT = {"orders": "admin.handover.c_orders", "tabs": "admin.handover.c_tabs", "payrexx": "admin.handover.c_payrexx",
              "invoices": "admin.handover.c_invoices", "season": "admin.handover.c_season",
              "export": "admin.handover.c_export"}


def confirm_ok(text: str) -> bool:
    """Das Bestätigungswort in irgendeiner Sprache, Gross-/Kleinschreibung egal (Anzeige und Eingabe können in
    verschiedenen Sprachen sein, z.B. Verwaltung auf Französisch, Server-Vorgabe Deutsch)."""
    from . import i18n
    words = {str(i18n.lookup(WORD_KEY, x["code"]) or "").strip().casefold() for x in i18n.available()} - {""}
    return text.strip().casefold() in words


def checks(store: Store) -> list[dict]:
    """[{key, ok, count}] – alle müssen ok sein."""
    from . import ledger, saison, tabs
    last = store.query_one("SELECT id, created_at FROM closings ORDER BY id DESC LIMIT 1")
    exported = bool(last) and bool(store.scalar(
        "SELECT 1 FROM audit_log WHERE action='pruefung_export' AND at>=? LIMIT 1", (last["created_at"],)))
    open_orders = ledger.open_orders(store)
    sc = saison.scope()
    out = [
        ("orders", open_orders == 0, open_orders),
        ("tabs", tabs.count_open(store) == 0, tabs.count_open(store)),
        ("payrexx", not ledger.payrexx_waiting(store), len(ledger.payrexx_waiting(store))),
        ("invoices", not store.scalar("SELECT COUNT(*) FROM invoices WHERE status='open'"),
         int(store.scalar("SELECT COUNT(*) FROM invoices WHERE status='open'") or 0)),
        ("season", sc["closings"] == 0, sc["closings"]),
        ("export", exported or not last, 0),
    ]
    return [{"key": k, "ok": bool(ok), "count": n} for k, ok, n in out]


def facts(store: Store) -> dict:
    """Was übergeben bzw. gelöscht wird (vor dem Löschen gelesen)."""
    cl = store.query_one("SELECT COUNT(*) AS n, MIN(id) AS a, MAX(id) AS b, MIN(created_at) AS first, "
                         "MAX(created_at) AS last FROM closings") or {}
    last = store.query_one("SELECT chain_hash FROM closings ORDER BY id DESC LIMIT 1") or {}
    count = {tb: int(store.scalar(f"SELECT COUNT(*) FROM {tb}") or 0) for tb in ("orders", "closings", "audit_log",
                                                                              "staff", "users", "invoices", "vouchers")}
    return {"event": store.setting("event_name", "") or "", "closings": {k: cl.get(k) for k in ("n", "a", "b", "first", "last")},
            "anchor": last.get("chain_hash"), "fingerprint": lb.fingerprint(), "key_id": lb.key_id(),
            "season": json.loads(store.setting("season_last", "null") or "null"), "count": count,
            "node": Config.node, "app": APP_VERSION}


# Stand der Buchungen: ändert er sich zwischen Prüfung und Löschen (neue Bestellung, Zahlung, Abschluss), scheitert
# die Übergabe statt diese Daten zu löschen
GUARD_SQL = ("SELECT " + " || '|' || ".join(
    [f"(SELECT COUNT(*) || '/' || COALESCE(MAX(id), 0) FROM {tb})"
     for tb in ("orders", "order_payments", "tab_payments", "payrexx_payments", "closings", "invoices", "tabs",
                "cancellations", "tips", "ticket_seats", "ticket_reservations", "ticket_free")]
    # zwei Übergaben gleichzeitig: die zweite sähe sonst denselben Stand und nennte im Protokoll einen alten Schlüssel
    + ["COALESCE((SELECT value FROM settings WHERE key='sign_epoch'), '0')"]))


def run_handover(store: Store, who: str | None, new_event: str) -> tuple[dict, bytes]:
    """-> (Angaben, Protokoll als PDF). Das PDF entsteht vor dem Löschen: scheitert es, bleibt alles unverändert."""
    snap = store.scalar(GUARD_SQL)
    bad = [c["key"] for c in checks(store) if not c["ok"]]
    if bad:
        raise HTTPException(409, t("err.handover.not_ready", list="; ".join(t(CHECK_TEXT[k]) for k in bad)))
    f = facts(store)
    # der neue Prüfschlüssel (nächste Epoche) steht schon im Protokoll, das vor dem Löschen entsteht
    res = {**f, "at": now_iso(), "by": who, "new_event": new_event,
           "new_fingerprint": lb.fingerprint(lb.public_key(lb.sign_epoch() + 1))}
    pdf = protocol_pdf(res)
    keys = ",".join("?" * len(SETTINGS))
    # zuerst: NOT NULL scheitert, wenn sich seit der Prüfung etwas geändert hat (die ganze Transaktion bricht ab)
    stmts = [(f"INSERT INTO settings(key, value) VALUES ('handover_guard', (SELECT 'ok' WHERE ({GUARD_SQL})=?)) "
              "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (snap,))]
    stmts += [(f"DELETE FROM {tb}", ()) for tb in TABLES]
    stmts += [(f"DELETE FROM settings WHERE key IN ({keys})", SETTINGS),
              *[("DELETE FROM settings WHERE key LIKE ?", (p + "%",)) for p in PREFIXES]]
    # Ausweise des bisherigen Personals gelten nicht mehr (neue Personen bekommen wieder Nummer 1)
    stmts.append(("INSERT INTO settings(key, value) VALUES ('staff_epoch', '1') ON CONFLICT(key) DO UPDATE SET "
                  "value=CAST(CAST(value AS INTEGER) + 1 AS TEXT)", ()))
    # T60: eigener Prüfschlüssel (Signatur der Abschlüsse) für den neuen Betreiber – der alte Fingerabdruck steht im
    # Übergabeprotokoll und im Prüfungs-Paket des bisherigen Betreibers
    stmts.append(("INSERT INTO settings(key, value) VALUES ('sign_epoch', '1') ON CONFLICT(key) DO UPDATE SET "
                  "value=CAST(CAST(value AS INTEGER) + 1 AS TEXT)", ()))
    # R65: neues Sicherungs-Passwort – das bisherige öffnet die Sicherungen des bisherigen Betreibers (auf dem Stick),
    # mit ihm verschlüsselt der neue nichts; den neuen Wert druckt der neue Veranstalter aus (Wartung › Sicherung)
    stmts += [secretbox.put_stmt(maintenance.PASSWORD, backup.new_password()),
              ("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (maintenance.PASSWORD_AT, str(int(time.time()))))]
    if new_event:
        stmts.append(("INSERT INTO settings(key,value) VALUES ('event_name', ?)", (new_event,)))
    # erster Eintrag des neuen Protokolls: was übergeben wurde (ohne Personendaten)
    stmts.append(lb.audit_stmt(who, "handover", old_event=f["event"], closings=f["closings"], anchor=f["anchor"],
                               fingerprint=f["fingerprint"], counts=f["count"], new_event=new_event))
    stmts.append(("DELETE FROM settings WHERE key='handover_guard'", ()))
    try:
        store.batch(stmts, transaction=True)
    except StoreError as e:
        if "NOT NULL" in str(e):                            # seit der Prüfung gebucht: nichts gelöscht
            raise HTTPException(409, t("err.handover.changed")) from None
        raise
    try:                                                # R65: ein nicht bestätigtes Saison-Archiv auf diesem Pi
        saison._drop_archive()
    except Exception:  # noqa: BLE001 – die Übergabe ist durch, das Protokoll muss trotzdem zurück
        # bleibt das Archiv liegen, zeigt die Seite Saison es weiter an und es lässt sich dort verwerfen
        log.exception("Übergabe: offenes Saison-Archiv nicht gelöscht")
    return res, pdf


def protocol_pdf(f: dict) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen import canvas

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    c.setTitle(t("ledger.handover.title"))
    W, H = A4
    left, right = 20 * mm, W - 20 * mm
    y = [H - 22 * mm]

    def para(s: str, size: float = 10, bold: bool = False, gap: float = 1.4) -> None:
        font = "Helvetica-Bold" if bold else "Helvetica"
        for line in simpleSplit(s, font, size, right - left) or [""]:
            c.setFont(font, size)
            c.drawString(left, y[0], line)
            y[0] -= size * gap

    cl = f["closings"]
    para(t("ledger.handover.title"), 17, True)
    para(t("ledger.handover.when", at=f["at"].replace("T", " ")[:16], node=f["node"] or "–", app=f["app"]), 9.5)
    y[0] -= 4
    para(t("ledger.handover.old", event=f["event"] or "–"), 11, True)
    para(t("ledger.handover.new", event=f["new_event"] or "–"), 11, True)
    y[0] -= 4
    para(t("ledger.handover.closings", count=cl["n"] or 0, first=cl["a"] or "–", last=cl["b"] or "–",
           start=(cl["first"] or "–")[:10], end=(cl["last"] or "–")[:10]))
    para(t("ledger.handover.anchor", anchor=(f["anchor"] or "–")[:40]))
    para(t("ledger.handover.key", fingerprint=f["fingerprint"], key_id=f["key_id"]))
    if f.get("new_fingerprint"):
        para(t("ledger.handover.new_key", fingerprint=f["new_fingerprint"]))
    season = f.get("season") or {}
    para(t("ledger.handover.season", name=season.get("name") or "–", at=(season.get("at") or "–")[:10]))
    para(t("ledger.handover.deleted", **{k: v for k, v in f["count"].items()}))
    y[0] -= 4
    para(t("ledger.handover.kept"), 9.5)
    para(t("ledger.handover.todo"), 9.5)
    para(t("ledger.handover.notice"), 9)
    for side in ("ledger.handover.sign_old", "ledger.handover.sign_new"):
        y[0] -= 8 * mm
        c.setFont("Helvetica-Bold", 10)
        c.drawString(left, y[0], t(side))
        for lab in ("ledger.verfahren.l.name", "ledger.verfahren.l.place_date", "ledger.verfahren.l.signature"):
            y[0] -= 9 * mm
            c.setFont("Helvetica", 9)
            c.drawString(left, y[0] + 1.5, t(lab))
            c.setLineWidth(0.4)
            c.line(left + 40 * mm, y[0], right, y[0])
    c.save()
    return buf.getvalue()


@admin_router.get("/handover")
async def handover_state():
    def run():
        f = facts(rt.store)
        return {"checks": checks(rt.store), "event": f["event"], "count": f["count"], "word": t(WORD_KEY)}
    return await db(run)


class HandoverIn(BaseModel):
    confirm: str = Field(max_length=20)
    new_event: str = Field(default="", max_length=60)


@admin_router.post("/handover")
async def handover(h: HandoverIn, request: Request):
    """Nur Admin, mit Bestätigung (kritische Aktion): löscht die Daten des bisherigen Betreibers -> Protokoll als PDF."""
    if not confirm_ok(h.confirm):
        raise HTTPException(400, t("err.handover.word", word=t(WORD_KEY)))
    who = (current_user(request) or {}).get("name")
    f, data = await db(run_handover, rt.store, who, " ".join(h.new_event.split()))
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="festpos-uebergabe-{f["at"][:10]}.pdf"'})
