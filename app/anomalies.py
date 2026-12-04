"""Auffälligkeiten im Tagesabschluss: Hinweise auf Fehler oder Missbrauch beim Bargeld – ohne jemanden zu verdächtigen.

Gezeigt in der Vorschau des Abschlusses (Verwaltung), gespeichert in seiner Auswertung (summary.anomalies, damit in der
Prüfsumme) und im PDF. Jeder Eintrag: {code, count, cents, who (Gerät/Benutzer oder leer), orders (Nummern, höchstens
MAX_LIST)}. Die Codes übersetzt die Verwaltung bzw. das PDF (ledger.anom.<code>).

  late_storno     Storno lange nach der Bestellung (Ware meist schon ausgegeben)
  storno_share    viele Stornos eines Geräts im Verhältnis zu seinem Umsatz
  no_print        «Nachbuchen ohne Bon» (es gab keinen Bon für Küche oder Ausgabe)
  payment_changed Zahlart nachträglich geändert (z.B. bar -> Karte: Bargeld fehlt dann nicht mehr)
  admin_storno    Storno in der Verwaltung statt am Handy
  test_orders     Übungsbestellungen (Testmodus) während des Betriebs: zählen nirgends mit
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime

from . import ledger_base as lb
from .store import Store

TEXT = {"late_storno": "ledger.anom.late_storno", "storno_share": "ledger.anom.storno_share",   # Code -> Text
        "no_print": "ledger.anom.no_print", "payment_changed": "ledger.anom.payment_changed",
        "admin_storno": "ledger.anom.admin_storno", "test_orders": "ledger.anom.test_orders"}
LATE_STORNO_MIN = 20          # Storno später als so viele Minuten nach der Bestellung
SHARE_MIN_COUNT = 3           # Storno-Anteil: erst ab so vielen Stornos eines Geräts …
SHARE_MIN_PCT = 10            # … und mehr als so viel Prozent seines Umsatzes
MAX_LIST = 20                 # so viele Bestellnummern pro Eintrag


def _ts(s: str | None) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)[:19]) if s else None
    except ValueError:
        return None


def _entry(code: str, ids: list[int], cents: int = 0, who: str = "") -> dict:
    ids = sorted(set(ids))
    return {"code": code, "count": len(ids), "cents": cents, "who": who, "orders": ids[:MAX_LIST]}


def find(store: Store, rows: dict) -> list[dict]:
    """Auffälligkeiten der Bestellungen und Stornos in rows (wie für den Abschluss gelesen)."""
    orders = {o["id"]: o for o in rows["orders"]}
    out: list[dict] = []
    if not orders and not rows["cancels"]:
        return out
    who_of = {oid: lb.device_label(o.get("device_cert"), o.get("device")) or "?" for oid, o in orders.items()}

    late, late_cents = [], 0
    by_dev: dict[str, list] = defaultdict(lambda: [0, 0, []])     # Gerät -> [Stornos, Rappen, Bestellungen]
    admin_ids: dict[str, list[int]] = defaultdict(list)
    for c in rows["cancels"]:
        o = orders.get(c["order_id"])
        made, undone = _ts(o["created_at"]) if o else None, _ts(c["created_at"])
        if made and undone and (undone - made).total_seconds() > LATE_STORNO_MIN * 60:
            late.append(c["order_id"])
            late_cents += c["amount_cents"]
        if o:
            d = by_dev[who_of[o["id"]]]
            d[0] += 1
            d[1] += c["amount_cents"]
            d[2].append(c["order_id"])
        if c.get("by_user") and not c.get("by_device"):
            admin_ids[c["by_user"]].append(c["order_id"])
    if late:
        out.append(_entry("late_storno", late, late_cents))

    gross: dict[str, int] = defaultdict(int)
    for oid, o in orders.items():
        gross[who_of[oid]] += o["total_cents"]
    for who in sorted(by_dev):
        n, cents, ids = by_dev[who]
        if n >= SHARE_MIN_COUNT and cents * 100 > SHARE_MIN_PCT * max(gross[who], 1):
            e = _entry("storno_share", ids, cents, who)
            e["count"], e["pct"] = n, round(cents * 100 / max(gross[who], 1))
            out.append(e)

    np: dict[str, list[int]] = defaultdict(list)
    for oid, o in orders.items():
        if o.get("no_print"):
            np[who_of[oid]].append(oid)
    for who in sorted(np):
        out.append(_entry("no_print", np[who], sum(orders[i]["total_cents"] for i in np[who]), who))

    for user in sorted(admin_ids):
        ids = admin_ids[user]
        out.append(_entry("admin_storno", ids, sum(c["amount_cents"] for c in rows["cancels"]
                                                   if c.get("by_user") == user and not c.get("by_device")), user))

    since = min((o["created_at"] for o in orders.values()), default=None) or \
        min((c["created_at"] for c in rows["cancels"]), default=None)
    if since:
        changed: dict[str, list[int]] = defaultdict(list)
        for a in store.query("SELECT actor, details FROM audit_log WHERE action='payment' AND at >= ? ORDER BY id",
                             (since,)):
            try:
                d = json.loads(a["details"] or "{}")
            except ValueError:
                continue
            oid = d.get("order")
            if oid in orders and d.get("old") and d.get("old") != d.get("new"):
                changed[a["actor"] or "?"].append(oid)
        for actor in sorted(changed):
            out.append(_entry("payment_changed", changed[actor], sum(orders[i]["total_cents"] for i in set(changed[actor])),
                              actor))
        test: dict[str, list] = defaultdict(lambda: [[], 0])
        for o in store.query("SELECT id, device, device_cert, total_cents FROM orders WHERE test=1 AND created_at >= ? "
                             "ORDER BY id", (since,)):
            t = test[lb.device_label(o.get("device_cert"), o.get("device")) or "?"]
            t[0].append(o["id"])
            t[1] += o["total_cents"]
        for who in sorted(test):
            out.append(_entry("test_orders", test[who][0], test[who][1], who))
    return out
