"""Paket für die Steuerprüfung (T48): alle Aufzeichnungen eines Zeitraums in offenem Format.

Ein ZIP mit CSV-Dateien (Semikolon, UTF-8 mit BOM, eine Zeile pro Datensatz, Spaltennamen wie in der Datenbank),
dazu jeder Tagesabschluss des Zeitraums mit seiner Bestell-CSV und seiner Auswertung (JSON), die Inhaltsangabe
inhalt.json (SHA-256 und Zeilenzahl jeder Datei) und LIESMICH.txt mit dem Aufbau. Lesbar ohne FestPOS; die
Prüfsummen der Buchungen (HMAC) und die Kette der Abschlüsse prüft FestPOS (Verwaltung › Tagesabschluss).

Zeitraum nach Datum (von–bis, je ganzer Tag, Zeit des Pi). Bestellungen nach dem Zurücksetzen («Bestellungen
löschen») sind nur noch in der Bestell-CSV ihres Abschlusses enthalten – darum liegen die Abschlüsse immer bei.
Nicht enthalten: Geheimnisse (PIN, Passwörter, Schlüssel, Zahlungslinks, Zugangs-Token, IP-Adressen der Gäste).
Personendaten nur, wo sie zum Beleg gehören (Name und Ort auf Quittungen über CHF 400 mit MWST, Personal-Kürzel).

Ob das Paket für eine bestimmte Prüfung genügt, entscheidet der Betreiber (T47) – FestPOS gibt dafür keine Gewähr.
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import json
import zipfile
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from . import ledger_base as lb
from .core import APP_VERSION, Config, admin, current_user, db, rt
from .i18n import t
from .ledger_calc import csv_cell
from .store import Store, now_iso

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
FORMAT = 1
MAX_DAYS = 3700                       # gut 10 Jahre

# Datei -> (Tabelle, Spalte mit der Zeit, Spalten oder None = alle, Bedingung zusätzlich)
# Ausgelassen: Geheimnisse und Zahlungslinks (siehe oben)
TABLES: dict[str, tuple[str, str, list[str] | None, str]] = {
    "bestellungen.csv": ("orders", "created_at", None, ""),
    "stornos.csv": ("cancellations", "created_at", None, ""),
    "korrekturen.csv": ("corrections", "created_at", None, ""),
    "teilzahlungen.csv": ("order_payments", "created_at", None, ""),
    "tische.csv": ("tabs", "opened_at", None, ""),
    "tischzahlungen.csv": ("tab_payments", "created_at", None, ""),
    "trinkgeld.csv": ("tips", "updated_at", None, ""),
    "quittungen.csv": ("receipts", "created_at", None, ""),
    "quittung_kopien.csv": ("receipt_copies", "created_at", None, ""),
    "gutscheine_eingeloest.csv": ("voucher_uses", "created_at", None, ""),
    "depot_zurueck.csv": ("depot_returns", "created_at", None, ""),
    "eigenverbrauch.csv": ("selfuse_uses", "created_at", None, ""),
    "kartenzahlungen.csv": ("payrexx_payments", "created_at",
                            ["id", "key", "order_id", "part", "amount_cents", "tip_cents", "status", "transaction_id",
                             "test", "device", "error", "created_at", "checked_at", "paid_at", "refunded_cents",
                             "tab_id", "extra_tx", "double_at", "closing_id", "late"], ""),
    "online_bestellungen.csv": ("gast_orders", "created_at",
                                ["id", "key", "table_label", "lines", "amount_cents", "lang", "status", "reason",
                                 "transaction_id", "method", "order_id", "refunded_cents", "tip_cents", "refund_open",
                                 "error", "created_at", "checked_at", "paid_at", "cancelled_at"], ""),
    "rueckerstattungen.csv": ("gast_refunds", "created_at", None, ""),
    "rechnungen.csv": ("invoices", "created_at", None, ""),                # T58: mit Empfänger (Personendaten)
    "protokoll.csv": ("audit_log", "at", None, ""),
}
# Stammdaten: Stand beim Erstellen (der Verlauf der Preise steht im Protokoll, Aktion product_update)
MASTER: dict[str, tuple[str, list[str] | None]] = {
    "produkte.csv": ("products", ["id", "name", "price_cents", "category_id", "printer_id", "active", "vat_code",
                                  "vat_code_takeaway", "depot_id", "menu", "options", "allergens", "min_age",
                                  "by_weight", "ean"]),
    "kategorien.csv": ("categories", ["id", "name", "sort", "vat_code", "vat_code_takeaway"]),
    "mwst_saetze.csv": ("vat_rates", None),
    "gutscheine.csv": ("vouchers", ["id", "kind", "value_cents", "left_cents", "product_id", "used", "note",
                                    "valid_until", "created_at", "voided_at"]),
    "depot_arten.csv": ("depot_kinds", None),
    "drucker.csv": ("printers", ["id", "name"]),
    "personal.csv": ("staff", ["id", "name", "short", "role", "state", "created_at"]),
}


def _csv(rows: list[dict], cols: list[str] | None = None) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    head = cols or (list(rows[0].keys()) if rows else [])
    w.writerow(head)
    for r in rows:
        w.writerow([csv_cell("" if r.get(c) is None else r.get(c)) for c in head])
    return ("﻿" + buf.getvalue()).encode("utf-8")


def _cols(store: Store, table: str) -> list[str]:
    return [r["name"] for r in store.query(f"PRAGMA table_info({table})")]


def visible_settings(store: Store) -> list[dict]:
    """Einstellungen wie in der Verwaltung sichtbar – ohne Geheimnisse und internen Zustand (settings_admin)."""
    from .settings_admin import HIDDEN_PREFIXES, HIDDEN_SETTINGS
    return [r for r in store.query("SELECT key, value FROM settings ORDER BY key")
            if r["key"] not in HIDDEN_SETTINGS and not r["key"].startswith(HIDDEN_PREFIXES)]


def _range(von: str, bis: str) -> tuple[str, str]:
    try:
        a, b = date.fromisoformat(von), date.fromisoformat(bis)
    except ValueError as e:
        raise HTTPException(422, t("err.pruefung.dates")) from e
    if b < a or (b - a).days > MAX_DAYS:
        raise HTTPException(422, t("err.pruefung.dates"))
    return a.isoformat(), (b + timedelta(days=1)).isoformat()      # bis = Beginn des Folgetags (ausschliesslich)


PRICE_COLS = ["at", "actor", "action", "product_id", "name", "price_old_cents", "price_new_cents", "active",
              "by_weight_old", "by_weight_new"]                 # T68: Preis pro kg statt pro Stück (leer = unverändert)


def price_history(store: Store, until: str) -> list[dict]:
    """T48: welcher Preis galt wann – aus dem Protokoll (Verwaltung und CSV-Import) bis zum Ende des Zeitraums, auch
    vor seinem Beginn (der Preis am ersten Tag stammt oft von früher). Ältere Importe ohne «prices» nur, soweit ihre
    gekürzte Liste reicht."""
    out: list[dict] = []
    for a in store.query("SELECT at, actor, action, details FROM audit_log WHERE at<? AND action IN "
                         "('product_create','product_update','product_delete','import') ORDER BY id", (until,)):
        try:
            d = json.loads(a["details"] or "{}")
        except ValueError:
            continue
        base = {"at": a["at"], "actor": a["actor"], "action": a["action"]}
        if a["action"] == "product_create":
            out.append({**base, "name": d.get("name"), "price_new_cents": d.get("price"), "active": d.get("active"),
                        "by_weight_new": d.get("by_weight")})
        elif a["action"] == "product_update":
            o, n = d.get("old") or {}, d.get("new") or {}
            out.append({**base, "product_id": d.get("id"), "name": n.get("name"), "price_old_cents": o.get("price"),
                        "price_new_cents": n.get("price"), "active": n.get("active"),
                        "by_weight_old": o.get("by_weight"), "by_weight_new": n.get("by_weight")})
        elif a["action"] == "product_delete":
            out.append({**base, "product_id": d.get("id"), "name": d.get("name"), "price_old_cents": d.get("price")})
        elif "prices" in d:
            out += [{**base, "name": x[0], "price_old_cents": x[1], "price_new_cents": x[2], "active": x[3],
                     **(dict(zip(("by_weight_old", "by_weight_new"), x[4])) if len(x) > 4 and x[4] else {})}
                    for x in d["prices"]]
        else:
            for c in d.get("changes") or []:
                pc = (c.get("changes") or {}).get("price_cents")
                if pc:
                    out.append({**base, "name": c.get("name"), "price_old_cents": pc[0], "price_new_cents": pc[1]})
    for r in out:
        for k in ("active", "by_weight_old", "by_weight_new"):
            if isinstance(r.get(k), bool):
                r[k] = int(r[k])
    return out


def build(store: Store, von: str, bis: str) -> tuple[str, bytes, dict]:
    """ZIP erstellen -> (Dateiname, Inhalt, Inhaltsangabe)."""
    a, b = _range(von, bis)
    files: dict[str, bytes] = {}
    rows_n: dict[str, int] = {}

    def put(name: str, rows: list[dict], cols: list[str] | None = None) -> None:
        files[name] = _csv(rows, cols)
        rows_n[name] = len(rows)

    for name, (table, col, cols, extra) in TABLES.items():
        have = _cols(store, table)
        use = [c for c in (cols or have) if c in have]
        rows = store.query(f"SELECT {', '.join(use)} FROM {table} WHERE {col}>=? AND {col}<? {extra} ORDER BY 1",
                           (a, b))
        put(name, rows, use)
    ids = [r["id"] for r in store.query("SELECT id FROM orders WHERE created_at>=? AND created_at<?", (a, b))]
    items: list[dict] = []
    for part in range(0, len(ids), 500):
        chunk = ids[part:part + 500]
        items += store.query(f"SELECT * FROM order_items WHERE order_id IN ({','.join('?' * len(chunk))}) "
                             f"ORDER BY order_id, line_no", tuple(chunk))
    put("positionen.csv", items, _cols(store, "order_items"))
    put("storno_positionen.csv", store.query(
        "SELECT ci.* FROM cancellation_items ci JOIN cancellations c ON c.id=ci.cancellation_id "
        "WHERE c.created_at>=? AND c.created_at<? ORDER BY ci.id", (a, b)), _cols(store, "cancellation_items"))
    for name, (table, cols) in MASTER.items():
        have = _cols(store, table)
        use = [c for c in (cols or have) if c in have]
        put(f"stammdaten/{name}", store.query(f"SELECT {', '.join(use)} FROM {table} ORDER BY id"), use)
    put("stammdaten/einstellungen.csv", visible_settings(store), ["key", "value"])
    put("stammdaten/preisverlauf.csv", price_history(store, b), PRICE_COLS)
    # Tagesabschlüsse, deren Zeitraum den gewählten berührt (auch über Mitternacht): Kopf, Bestell-CSV und Auswertung
    from .ledger import _unpack, sign_from
    closings = store.query("SELECT * FROM closings WHERE COALESCE(period_to, created_at)>=? "
                           "AND COALESCE(period_from, period_to, created_at)<? ORDER BY id", (a, b))
    head_cols = [c for c in _cols(store, "closings") if c not in ("summary", "orders_csv")]
    put("abschluesse.csv", closings, head_cols)
    # T50: dieselben Abschlüsse unverändert (Auswertung als Text) – damit lässt sich die Signatur nachrechnen
    files["abschluesse.json"] = json.dumps([{k: v for k, v in c.items() if k != "orders_csv"} for c in closings],
                                           ensure_ascii=False, indent=1).encode()
    before = store.query_one("SELECT sig FROM closings WHERE id<? ORDER BY id DESC LIMIT 1",
                             (closings[0]["id"],)) if closings else None
    for c in closings:
        files[f"abschluesse/abschluss-{c['id']:05d}.csv"] = _unpack(c["orders_csv"])
        files[f"abschluesse/abschluss-{c['id']:05d}.json"] = json.dumps(json.loads(c["summary"]), ensure_ascii=False,
                                                                       indent=1, sort_keys=True).encode()
    files["LIESMICH.txt"] = t("admin.pruefung.readme").encode()
    info = {"format": FORMAT, "kind": "pruefung", "created_at": now_iso(), "app": APP_VERSION, "node": Config.node,
            "event": store.setting("event_name", "") or "", "period": {"from": von, "to": bis},
            "key_id": lb.key_id(), "closings": [c["id"] for c in closings], "rows": rows_n,
            "sign": {"public_key": base64.b64encode(lb.public_key()).decode(), "fingerprint": lb.fingerprint(),
                     "before": before["sig"] if before else None, "from": sign_from(store)},
            "files": {n: hashlib.sha256(x).hexdigest() for n, x in sorted(files.items())}}
    files["inhalt.json"] = json.dumps(info, ensure_ascii=False, indent=1).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for n, x in sorted(files.items()):
            z.writestr(n, x)
    return f"festpos-pruefung-{von}_{bis}.zip", out.getvalue(), info


@admin_router.get("/export/pruefung")
async def export_pruefung(request: Request, von: str = Query(..., max_length=10), bis: str = Query(..., max_length=10)):
    """Nur Admin: Paket für die Steuerprüfung (enthält Protokoll und Personendaten von Belegen)."""
    name, data, info = await db(build, rt.store, von, bis)
    await db(lb.audit, rt.store, (current_user(request) or {}).get("name"), "pruefung_export", von=von, bis=bis,
             closings=len(info["closings"]), sha=hashlib.sha256(data).hexdigest()[:16])
    return Response(data, media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
