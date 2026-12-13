"""Abrechnung von Karte und TWINT einlesen und mit der Kasse vergleichen (T61).

Die Abrechnung des Anbieters (SumUp, TWINT, Wallee, Bank …) kommt als CSV-Datei: Spalten werden an ihren Namen
erkannt (Datum, Betrag, Status, Zahlungsart, Trinkgeld, Währung), Trennzeichen und Zahlenformat werden erraten.
Gezählt werden erfolgreiche Zahlungen in CHF; Rückerstattungen zählen negativ. Verglichen wird der offene Zeitraum
(ab der ersten offenen Bestellung) mit dem, was an der Kasse als Karte bzw. TWINT erfasst ist (mit Trinkgeld).
Nichts wird gespeichert: der Betrag lässt sich in den Kassensturz übernehmen, das Protokoll hält fest, dass eine
Abrechnung eingelesen wurde. Entscheid: nur Datei, keine Schnittstelle ins Internet (die Anlage läuft offline).
Ob die erkannten Spalten stimmen, prüft der Benutzer an der Anzeige – ohne Gewähr.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Request

from . import ledger_base as lb
from .core import admin, current_user, db, rt
from .i18n import t
from .store import Store

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])

MAX_FILE = 4 * 1024 * 1024                   # unter der Grenze der Anfragen (core.BODY_LIMITS)
KINDS = ("card", "twint")

# Spaltennamen (klein, ohne Akzente); Reihenfolge = Vorrang
AMOUNT_SURE = ("betrag inkl", "bruttobetrag", "gesamtbetrag", "transaktionsbetrag", "zahlungsbetrag", "total amount",
               "gross amount")                          # eindeutig: gilt auch mit «MwSt.» im Namen
AMOUNT = ("brutto", "betrag", "gross", "amount", "total", "montant", "importo", "umsatz", "summe")
NOT_AMOUNT = ("gebuhr", "fee", "kommission", "commission", "frais", "netto", "net ", "auszahlung", "payout",
              "trinkgeld", "tip", "pourboire", "mancia", "mwst", "vat", "tax", "steuer", "waehrung", "wahrung",
              "currency", "devise", "valuta", "anzahl", "count", "nummer", "id")
DATE = ("transaktionsdatum", "zahlungsdatum", "buchungsdatum", "datum", "zeitpunkt", "date", "zeit", "time",
        "created", "data", "heure")
STATUS = ("status", "zustand", "etat", "stato")
TYPE = ("zahlungsart", "zahlungsmittel", "payment method", "card type", "kartentyp", "kartenmarke", "card brand",
        "methode", "metodo", "transaktionstyp", "transaction type", "typ", "type")
TIP = ("trinkgeld", "tip", "pourboire", "mancia")
# «Betrag inkl. Trinkgeld» / «excluding tip»: das Wort muss sich auf das Trinkgeld beziehen (höchstens zwei Wörter
# dazwischen) – «including tip (excluding fees)» ist inklusive
_TIPW = r"(?:trinkgeld|tips?|pourboires?|mance?ia|mance)"
_GAP = r"\W+(?:\w+\W+){0,2}"
_IN = r"(?:inkl|incl|einschl|inbegr|y compris|compris|compres|inclus)"
_EX = r"(?:exkl|excl|ohne|without|sans|senza|hors|non compris|non inclus|esclus|escl)"
_PRE_EX, _PRE_IN = re.compile(rf"\b{_EX}\w*{_GAP}{_TIPW}\b"), re.compile(rf"\b{_IN}\w*{_GAP}{_TIPW}\b")
_POST_EX, _POST_IN = re.compile(rf"\b{_TIPW}{_GAP}{_EX}"), re.compile(rf"\b{_TIPW}{_GAP}{_IN}")


def tip_included(header: str) -> bool:
    """Enthält die Betragsspalte das Trinkgeld? Vorangestelltes Wort zuerst («including tip (excluding fees)»: ja,
    «excluding tip»: nein), dann nachgestelltes («pourboire compris»: ja, «pourboire non compris»: nein)."""
    h = _norm(header)
    for ex, inc in ((_PRE_EX, _PRE_IN), (_POST_EX, _POST_IN)):
        if ex.search(h):
            return False
        if inc.search(h):
            return True
    return False
CURRENCY = ("wahrung", "waehrung", "currency", "devise", "valuta")
OK_STATUS = ("erfolgreich", "success", "bezahlt", "paid", "abgeschlossen", "complete", "approved", "genehmigt",
             "settled", "gutgeschrieben", "ausgezahlt", "reussi", "riuscit", "autoris", "authoriz", "captured", "ok")
# zuerst geprüft: «nicht bezahlt», «incomplete», «Fehlgeschlagen» … zählen nie, auch nicht als Rückerstattung
BAD_STATUS = ("nicht", "not ", "unsuccess", "erfolglos", "echec", "non riusc", "fehl", "fail", "abgebroch", "cancel", "abgelehnt", "declin", "reject", "pending",
              "ausstehend", "offen", "open", "incomplete", "unvollstandig", "unpaid", "expired", "abgelaufen", "echou",
              "annul", "refus", "attente", "fallit", "rifiut", "attesa", "sospes", "error", "fehler", "in bearbeitung",
              "processing")
REFUND = ("ruckerstattung", "erstattung", "refund", "remboursement", "rimborso", "chargeback", "storno", "gutschrift an")
TWINT = ("twint",)
CARD = ("visa", "master", "maestro", "amex", "american express", "diners", "jcb", "postfinance", "debit", "v pay",
        "karte", "card", "kredit", "credit", "apple pay", "google pay", "samsung pay", "contactless")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").strip().lower())
    return "".join(c for c in s if not unicodedata.combining(c)).replace("ß", "ss")


def _amount_col(header: list[str]) -> int | None:
    i = _find(header, AMOUNT_SURE)
    return i if i is not None else _find(header, AMOUNT, NOT_AMOUNT)


def _find(header: list[str], keys: tuple[str, ...], avoid: tuple[str, ...] = ()) -> int | None:
    names = [_norm(h) for h in header]
    for k in keys:
        for i, n in enumerate(names):
            if k in n and not any(a in n for a in avoid if a not in k):
                return i
    return None


def parse_amount(s: str) -> int | None:
    """«1'234.50», «1.234,50», «CHF 12.50», «-5,00», «(5.00)», «5.00-» -> Rappen."""
    s = (s or "").strip()
    neg = s.startswith("(") and s.endswith(")") or s.endswith("-") or "-" in s[:5] or "−" in s
    s = re.sub(r"[^0-9.,]", "", s)
    if not s or not any(c.isdigit() for c in s):
        return None
    if "," in s and "." in s:                                   # das letzte Zeichen ist das Dezimalzeichen
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        s = s.replace("." if dec == "," else ",", "").replace(dec, ".")
    elif "," in s:
        head, _, tail = s.rpartition(",")
        s = s.replace(",", "") if len(tail) == 3 and head else head.replace(",", "") + "." + tail
    elif s.count(".") > 1:
        head, _, tail = s.rpartition(".")
        s = head.replace(".", "") + "." + tail
    try:
        cents = round(float(s) * 100)
    except ValueError:
        return None
    return -cents if neg else cents


DATE_FORMATS = ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%d.%m.%Y %H:%M:%S",
                "%d.%m.%Y %H:%M", "%d.%m.%Y", "%d.%m.%y %H:%M", "%d.%m.%y", "%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M",
                "%d/%m/%Y", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d-%m-%Y")


def parse_time(s: str) -> datetime | None:
    s = (s or "").strip().replace(", ", " ")
    s = re.sub(r"(\.\d+)?(Z|[+-]\d\d:?\d\d)$", "", s)          # Zeitzone weg: Abrechnungen zeigen Ortszeit
    for f in DATE_FORMATS:
        try:
            return datetime.strptime(s, f)
        except ValueError:
            continue
    return None


def _rows(data: bytes) -> list[list[str]]:
    if b"\0" in data[:2000] or data[:4] == b"PK\x03\x04":
        raise HTTPException(422, t("err.settlement.not_csv"))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("cp1252", errors="replace")
    sample = text[:8000]
    try:
        dialect: type[csv.Dialect] | csv.Dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = max(";,\t", key=sample.count)  # type: ignore[misc]
    return [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]


def parse(data: bytes, kind: str) -> dict:
    """CSV -> erkannte Spalten und Zahlungen [{at, cents, tip, kind, refund}]; übersprungene Zeilen gezählt."""
    if kind not in KINDS:
        raise HTTPException(422, t("err.settlement.kind"))
    rows = _rows(data)
    head = None
    for n, r in enumerate(rows[:40]):                       # Kopfzeile: die erste mit Datum und Betrag
        if _find(r, DATE) is not None and _amount_col(r) is not None:
            head = n
            break
    if head is None:
        raise HTTPException(422, t("err.settlement.no_columns"))
    hdr = rows[head]
    col = {"date": _find(hdr, DATE), "amount": _amount_col(hdr), "status": _find(hdr, STATUS),
           "type": _find(hdr, TYPE, ("status",)), "tip": _find(hdr, TIP), "currency": _find(hdr, CURRENCY)}
    if col["type"] in (col["amount"], col["date"]):
        col["type"] = None
    # «Betrag inkl. Trinkgeld»: der Betrag enthält das Trinkgeld schon – getrennt führen wie bei «Betrag» + «Trinkgeld»
    tip_in = col["amount"] is not None and tip_included(hdr[col["amount"]])
    if col["tip"] == col["amount"]:
        col["tip"] = next((i for i, h in enumerate(hdr) if i != col["amount"] and any(k in _norm(h) for k in TIP)), None)
    pays: list[dict] = []
    skip: dict[str, int] = defaultdict(int)
    for r in rows[head + 1:]:
        def cell(k: str, r: list[str] = r) -> str:
            i = col[k]
            return r[i].strip() if i is not None and i < len(r) else ""
        at, cents = parse_time(cell("date")), parse_amount(cell("amount"))
        if at is None or cents is None:
            skip["unreadable"] += 1
            continue
        status = _norm(cell("status"))
        typ = _norm(cell("type"))
        refund = any(k in status or k in typ for k in REFUND)
        if col["status"] is not None and status and (any(k in status for k in BAD_STATUS) or not any(
                k in status for k in (*OK_STATUS, *REFUND))):
            skip["status"] += 1                              # fehlgeschlagen, abgebrochen, ausstehend … (auch Rückerst.)
            continue
        cur = cell("currency").upper()
        if cur and cur != "CHF":
            skip["currency"] += 1
            continue
        if not cents:
            skip["zero"] += 1
            continue
        if refund and cents > 0:
            cents = -cents
        tip = parse_amount(cell("tip")) or 0
        if cents < 0:                                      # Rückerstattung (auch ohne Stichwort): Trinkgeld negativ
            tip = -abs(tip)
        if tip_in:
            cents -= tip                                   # Betrag ohne Trinkgeld; Betrag + Trinkgeld = Datei
        pays.append({"at": at.strftime("%Y-%m-%dT%H:%M:%S"), "cents": cents, "tip": tip,
                     "kind": "twint" if any(k in typ for k in TWINT) else "card" if any(k in typ for k in CARD) else kind,
                     "refund": refund})
    return {"columns": {k: (hdr[i] if i is not None else None) for k, i in col.items()}, "pays": pays,
            "skipped": dict(skip)}


MATCH_MIN = 20                                             # Zahlung und Buchung höchstens so weit auseinander
MATCH_LIST = 40                                            # so viele offene Zeilen pro Seite höchstens zeigen


def kasse_payments(store: Store, kind: str) -> list[dict]:
    """Einzelne Zahlungen mit dieser Zahlart im offenen Zeitraum, wie das Gerät sie kassiert hat: Teilzahlungen,
    Tischzahlungen und ganze Bestellungen – je Betrag mit Trinkgeld, Zeit und Bezug (Bestellung oder Tisch) – und
    Rückzahlungen (Storno) negativ."""
    from . import ledger
    from .ledger_calc import _tab_split
    rows = ledger._open_rows(store)
    orders = {o["id"]: o for o in rows["orders"]}
    storno: dict[int, list[dict]] = defaultdict(list)
    for c in rows["cancels"]:
        storno[c["order_id"]].append(c)
    out: list[dict] = []
    split: dict[int, list[dict]] = defaultdict(list)
    for p in rows["order_pay"]:
        split[p["order_id"]].append(p)
    for p in rows["order_pay"]:
        o = orders.get(p["order_id"]) or {}
        if (p.get("payment") or o.get("payment")) == kind:
            out.append({"at": p["created_at"], "cents": p["amount_cents"] + (p.get("tip_cents") or 0),
                        "ref": f"#{p['order_id']}"})
    for p in rows["tab_pay"]:
        if p.get("payment") == kind:
            out.append({"at": p["created_at"], "cents": p["amount_cents"] + (p.get("tip_cents") or 0),
                        "ref": p.get("table_label") or ""})
    whole = [o for o in rows["orders"] if o.get("payment") == kind and not o.get("tab_id") and o["id"] not in split]
    tips_of = {}
    for part in range(0, len(whole), 500):
        ids = [o["id"] for o in whole[part:part + 500]]
        tips_of.update({r["order_id"]: r["amount_cents"] for r in store.query(
            f"SELECT order_id, amount_cents FROM tips WHERE order_id IN ({','.join('?' * len(ids))})", tuple(ids))})
    for o in whole:                                        # Zahlung und Rückzahlung (Storno) getrennt, wie im Terminal
        paid = o["total_cents"] + tips_of.get(o["id"], 0)
        if paid:
            out.append({"at": o["created_at"], "cents": paid, "ref": f"#{o['id']}"})
        out += [{"at": c["created_at"], "cents": -c["amount_cents"], "ref": f"#{o['id']}"}
                for c in storno[o["id"]] if c["amount_cents"]]
    # Storno einer Bestellung mit Teilzahlungen: ein Storno kennt keine Zahlart. Entscheid: anteilig wie in der
    # Auswertung (pro Zahlart, ledger_calc.summarize) – jede Zahlart bekommt den Teil, um den ihr Anteil sinkt.
    for oid, pays_of in split.items():
        o = orders.get(oid) or {}
        cs = sorted((c for c in storno[oid] if c["amount_cents"]), key=lambda c: c["created_at"])
        if not cs or o.get("tab_id"):
            continue
        own = o["payment"] if o.get("payment") in lb.PAYMENTS else "none"
        pays = [(p["payment"] if p.get("payment") in lb.PAYMENTS else own, p["amount_cents"]) for p in pays_of]

        def share(net: int, pays: list[tuple[str, int]] = pays, own: str = own) -> int:
            return sum(v for k, v in _tab_split(net, pays) if (own if k == "none" else k) == kind)
        done = 0
        for c in cs:
            part = share(o["total_cents"] - done) - share(o["total_cents"] - done - c["amount_cents"])
            done += c["amount_cents"]
            if part:
                out.append({"at": c["created_at"], "cents": -part, "ref": f"#{oid}"})
    return sorted(out, key=lambda x: x["at"])


_EPOCH = datetime(1970, 1, 1)


def _secs(at: str) -> float:
    return (datetime.fromisoformat(at[:19]) - _EPOCH).total_seconds()


def match(file_pays: list[dict], kasse: list[dict]) -> dict:
    """Jede Zahlung der Datei einer Buchung der Kasse zuordnen: gleicher Betrag (mit oder ohne Trinkgeld der Datei),
    höchstens MATCH_MIN Minuten auseinander, die zeitlich nächste zuerst. Übrig bleibt, was nur auf einer Seite steht –
    das sind Hinweise, keine Fehler (z.B. Zahlung auf einem anderen Gerät erfasst, Uhr des Terminals falsch).
    Jede Zeit wird einmal gelesen; die Buchungen liegen pro Betrag nach Zeit sortiert (Suche halbierend)."""
    by_cents: dict[int, list[tuple[float, int]]] = defaultdict(list)
    for i, k in enumerate(kasse):
        by_cents[k["cents"]].append((_secs(k["at"]), i))
    for v in by_cents.values():
        v.sort()
    only_file: list[dict] = []
    matched = 0
    for p in sorted(file_pays, key=lambda x: x["at"]):
        at = _secs(p["at"])
        best: tuple[float, int, int, int] | None = None   # (Abstand, Index in der Kasse, Betrag, Stelle in der Liste)
        for cents in {p["cents"], p["cents"] + p["tip"]}:
            lst = by_cents.get(cents) or []
            j = bisect_left(lst, (at, -1))
            # die nächste spätere und die nächste frühere Buchung (bei gleicher Zeit die erste, wie bisher)
            for jj in (j, bisect_left(lst, (lst[j - 1][0], -1)) if j else -1):
                if 0 <= jj < len(lst):
                    d = abs(lst[jj][0] - at)
                    if d <= MATCH_MIN * 60 and (best is None or (d, lst[jj][1]) < best[:2]):
                        best = (d, lst[jj][1], cents, jj)
        if best is None:
            only_file.append({"at": p["at"], "cents": p["cents"], "refund": p["refund"]})
        else:
            by_cents[best[2]].pop(best[3])
            matched += 1
    only_kasse = [kasse[i] for i in sorted(i for v in by_cents.values() for _, i in v)]
    return {"matched": matched, "min": MATCH_MIN, "only_file": only_file[:MATCH_LIST], "only_file_n": len(only_file),
            "only_kasse": only_kasse[:MATCH_LIST], "only_kasse_n": len(only_kasse)}


def compare(store: Store, parsed: dict) -> dict:
    """Pro Zahlart: Summen der Abrechnung (alles und im offenen Zeitraum), pro Tag, und was die Kasse erfasst hat."""
    from . import ledger
    first = store.scalar("SELECT MIN(created_at) FROM orders WHERE closing_id IS NULL AND test=0")
    s = ledger.open_summary(store) if first else None
    bp = dict(s["by_payment"]) if s else {}
    tbp = (s["tips"].get("by_payment") or {}) if s else {}
    out: dict[str, dict] = {}
    for k in KINDS:
        rows = [p for p in parsed["pays"] if p["kind"] == k]
        if not rows:
            continue
        days: dict[str, dict] = {}
        for p in rows:
            d = days.setdefault(p["at"][:10], {"day": p["at"][:10], "count": 0, "cents": 0, "tip": 0, "refunds": 0})
            d["count"] += 1
            d["cents"] += p["cents"]
            d["tip"] += p["tip"]
            d["refunds"] += p["refund"]
        inside = [p for p in rows if first and p["at"] >= first]
        # gleiche Grundlage auf beiden Seiten: Betrag der Datei ohne Trinkgeld + Trinkgeldspalte = Kasse mit Trinkgeld
        kasse = (bp.get(k) or 0) + (tbp.get(k) or 0) if s else None
        period = sum(p["cents"] for p in inside)
        period_tip = sum(p["tip"] for p in inside)
        out[k] = {"count": len(rows), "cents": sum(p["cents"] for p in rows), "tip": sum(p["tip"] for p in rows),
                  "refunds": sum(p["refund"] for p in rows), "first": min(p["at"] for p in rows),
                  "last": max(p["at"] for p in rows), "days": sorted(days.values(), key=lambda d: d["day"]),
                  "period": {"count": len(inside), "cents": period, "tip": period_tip,
                             "before": len(rows) - len(inside)},
                  "kasse": kasse, "diff": None if kasse is None else period + period_tip - kasse,
                  "match": match(inside, kasse_payments(store, k)) if s else None}
    return {"columns": parsed["columns"], "skipped": parsed["skipped"], "from": first, "kinds": out}


@admin_router.post("/settlement")
async def settlement(request: Request):
    """Datei (multipart: file, kind) einlesen und vergleichen – speichert nichts ausser dem Protokolleintrag."""
    form = await request.form()
    f = form.get("file")
    data = await f.read(MAX_FILE + 1) if f is not None and hasattr(f, "read") else b""
    if not data:
        raise HTTPException(422, t("err.settlement.empty"))
    if len(data) > MAX_FILE:
        raise HTTPException(413, t("err.settlement.too_big"))
    parsed = parse(data, str(form.get("kind") or "card"))
    if not parsed["pays"]:
        raise HTTPException(422, t("err.settlement.no_rows"))
    res = await db(compare, rt.store, parsed)
    who = (current_user(request) or {}).get("name")
    await db(rt.store.batch, [lb.audit_stmt(who, "settlement_import", sha=hashlib.sha256(data).hexdigest()[:16],
                                            **{k: {"count": v["count"], "cents": v["cents"]}
                                               for k, v in res["kinds"].items()})])
    return res
