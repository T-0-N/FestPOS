"""Produkt-Optionen ("2 Zucker", "ohne Zwiebeln", Freitext).

Gespeichert pro Produkt als JSON in products.options:
    {"groups": [{"name": "Zucker", "choices": ["ohne", "1 Zucker", "2 Zucker"],
                 "required": true, "multi": false}, ...],
     "free": true}                       # Freitext-Bemerkung erlaubt

Textform (CSV-Spalte "optionen"): Gruppen mit ";" getrennt, Auswahl mit "|".
    Zucker*: ohne|1 Zucker|2 Zucker; Milch+: Hafer|laktosefrei
    *  = Pflicht (muss gewählt werden)
    +  = Mehrfachauswahl
"""
from __future__ import annotations

import json
import re

from . import i18n

MAX_GROUPS = 8
MAX_CHOICES = 16
MAX_LEN = 40          # Länge eines Gruppennamens / einer Auswahl (wie ein Produktname: Menü-Auswahl, R64)
OLD_LEN = 30          # bis R64: so lang wurde gekürzt – gespeicherte Menü-Auswahlen können so aussehen
NOTE_LEN = 60         # Freitext pro Position


class OptionsError(ValueError):
    pass


def _clean(s: str, n: int = MAX_LEN) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()[:n]


def normalize(data: dict | None) -> dict | None:
    """Prüft/bereinigt eine Optionsdefinition. None = Produkt hat keine Optionen."""
    if not data:
        return None
    groups = []
    for g in (data.get("groups") or [])[:MAX_GROUPS]:
        name = _clean(g.get("name", ""))
        seen, choices = set(), []
        for c in (g.get("choices") or [])[:MAX_CHOICES]:
            c = _clean(c)
            if c and c.lower() not in seen:
                seen.add(c.lower())
                choices.append(c)
        if not choices:
            if name:
                raise OptionsError(i18n.t("err.options.group_empty", name=name))
            continue
        groups.append({"name": name, "choices": choices,
                       "required": bool(g.get("required")), "multi": bool(g.get("multi"))})
    free = bool(data.get("free"))
    if not groups and not free:
        return None
    return {"groups": groups, "free": free}


def check(data: dict | None) -> None:
    """R64: Beim Speichern nicht still kürzen, sondern zu viel bzw. zu lang mit Meldung ablehnen. (Gelesen wird
    weiterhin tolerant: loads/normalize.)"""
    groups = (data or {}).get("groups") or []
    if len(groups) > MAX_GROUPS:
        raise OptionsError(i18n.t("err.options.too_many_groups", max=MAX_GROUPS))
    for g in groups:
        name = re.sub(r"\s+", " ", str(g.get("name") or "")).strip()
        if len(name) > MAX_LEN:
            raise OptionsError(i18n.t("err.options.too_long", value=name, max=MAX_LEN))
        choices = [c for c in (g.get("choices") or []) if str(c or "").strip()]
        if len(choices) > MAX_CHOICES:
            raise OptionsError(i18n.t("err.options.too_many_choices", name=name, max=MAX_CHOICES))
        for c in choices:
            c = re.sub(r"\s+", " ", str(c)).strip()
            if len(c) > MAX_LEN:
                raise OptionsError(i18n.t("err.options.too_long", value=c, max=MAX_LEN))


def dumps(data: dict | None) -> str | None:
    check(data)
    n = normalize(data)
    return json.dumps(n, ensure_ascii=False, separators=(",", ":")) if n else None


def loads(raw: str | None) -> dict | None:
    if not raw:
        return None
    try:
        return normalize(json.loads(raw))
    except (ValueError, TypeError, AttributeError):
        return None


def parse_text(text: str, free: bool = False) -> dict | None:
    """'Zucker*: ohne|1 Zucker; Milch+: Hafer' -> Definition."""
    groups = []
    for part in re.split(r"[;\n]", text or ""):
        part = part.strip()
        if not part:
            continue
        name, sep, rest = part.partition(":")
        if not sep:
            name, rest = "", part
        name = name.strip()
        flags = ""
        while name and name[-1] in "*+":
            flags += name[-1]
            name = name[:-1].rstrip()
        groups.append({"name": name, "choices": [c for c in rest.split("|")],
                       "required": "*" in flags, "multi": "+" in flags})
    check({"groups": groups})
    return normalize({"groups": groups, "free": free})


def to_text(data: dict | None) -> str:
    if not data:
        return ""
    out = []
    for g in data.get("groups", []):
        flags = ("*" if g.get("required") else "") + ("+" if g.get("multi") else "")
        head = f"{g['name']}{flags}: " if (g["name"] or flags) else ""
        out.append(head + "|".join(g["choices"]))
    return "; ".join(out)


CHOICE_LEN = MAX_LEN * 2 + 2      # «Gruppe: Auswahl»


def clean_choice_list(values: list | None, dedupe: bool = True) -> list[str]:
    """Gewählte Optionen einer Bestellposition (vom Handy). Absichtlich tolerant: eine Bestellung
    aus dem Offline-Puffer soll nicht scheitern, nur weil die Optionen inzwischen geändert wurden."""
    out = []
    for v in (values or [])[:MAX_GROUPS * MAX_CHOICES]:
        v = _clean(v, CHOICE_LEN)
        if v and (not dedupe or v not in out):
            out.append(v)
    return out


def label_choices(defn: dict | None, values: list[str]) -> list[str]:
    """Gleiche Auswahl in mehreren Gruppen («ohne» bei Zucker UND bei Milch) bekommt den Gruppennamen
    («Zucker: ohne», «Milch: ohne») – sonst weiss die Küche nicht, was gemeint ist (REV-020).

    Die App schickt das schon so. Ältere Apps (Offline-Puffer nach einem Update) schickten nur «ohne»,
    in Gruppen-Reihenfolge: kommt es so oft vor, wie es Gruppen damit gibt, ist die Zuordnung eindeutig.
    Sonst bleibt es unverändert stehen – lieber zweimal «ohne» als eine falsche Gruppe."""
    groups = (defn or {}).get("groups") or []

    def where(v: str) -> list[int]:
        return [i for i, g in enumerate(groups) if any(c.lower() == v.lower() for c in g["choices"])]

    seen: dict[str, int] = {}
    out: list[str] = []
    for v in values:
        idx = where(v)
        if len(idx) > 1:
            k = v.lower()
            n = seen.get(k, 0)
            seen[k] = n + 1
            if sum(1 for x in values if x.lower() == k) == len(idx) and groups[idx[n]]["name"]:
                out.append(f"{groups[idx[n]]['name']}: {v}")
            else:
                out.append(v)                                  # nicht eindeutig: so lassen, nicht zusammenlegen
        elif v not in out:
            out.append(v)
    return out


def check_choices(defn: dict | None, labels: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Gewählte Optionen (wie label_choices sie liefert) gegen die Definition des Produkts prüfen ->
    (unbekannte Auswahlen, Pflichtgruppen ohne Auswahl, mehrdeutige Auswahlen). Mehrdeutig: dieselbe Auswahl ohne
    Gruppennamen in mehreren Gruppen («ohne» bei Zucker und Milch) – sie zählt für keine davon. Nur zum Melden: die
    Bestellung geht trotzdem durch (siehe clean_choice_list – Offline-Puffer, Optionen inzwischen geändert)."""
    groups = (defn or {}).get("groups") or []
    hit = [False] * len(groups)
    unknown, ambiguous, plain_left = [], [], []
    for v in labels:                                   # zuerst die mit Gruppennamen («Zucker: ohne») – eindeutig
        lv = v.lower()
        named = [gi for gi, g in enumerate(groups) if g["name"] and any(lv == f"{g['name']}: {c}".lower()
                                                                      for c in g["choices"])]
        if named:
            hit[named[0]] = True
        else:
            plain_left.append(v)
    # dann ohne Namen: auf die Gruppen, die noch keine Auswahl haben. Was zu mehreren offenen Gruppen passt, wartet, bis
    # die eindeutigen zugeordnet sind (["ohne", "Hafer"]: «Hafer» belegt Milch, dann ist «ohne» eindeutig)
    pending = []
    for v in plain_left:
        plain = [gi for gi, g in enumerate(groups) if any(v.lower() == c.lower() for c in g["choices"])]
        if plain:
            pending.append((v, plain))
        else:
            unknown.append(v)
    while pending:
        rest, moved = [], False
        for v, plain in pending:
            open_ = [gi for gi in plain if not hit[gi]]
            if len(plain) == 1 or len(open_) == 1:
                hit[(open_ or plain)[0]] = True
                moved = True
            elif open_:
                rest.append((v, plain))
            # sonst: alle passenden Gruppen schon belegt – nichts zu tun
        if not moved:
            # ältere Apps (wie label_choices): dieselbe Auswahl so oft, wie es offene Gruppen damit gibt -> eine pro
            # Gruppe, in Gruppen-Reihenfolge (zwei Gruppen ohne Namen, ["ohne", "ohne"]). Sonst mehrdeutig.
            left = []
            for lv in dict.fromkeys(v.lower() for v, _ in rest):
                same = [(v, plain) for v, plain in rest if v.lower() == lv]
                open_ = sorted({gi for _, plain in same for gi in plain if not hit[gi]})
                if len(same) == len(open_):
                    for gi in open_:
                        hit[gi] = True
                else:
                    left += [v for v, _ in same]
            ambiguous += left                      # passt weiter zu mehreren offenen Gruppen: für keine zählen
            break
        pending = rest
    missing = [g["name"] or "?" for gi, g in enumerate(groups) if g.get("required") and not hit[gi]]
    return unknown, missing, ambiguous


def group_label(defn: dict | None, gi: int, choice: str) -> str:
    """Auswahl `choice` der Gruppe Nummer `gi`, mit Gruppennamen, wenn eine andere Gruppe gleich heisst
    («Beilage: Pommes» neben «Extra: Pommes») – wie die Bestell-App (static/app/order.js, optLabel)."""
    groups = (defn or {}).get("groups") or []
    g, lc = groups[gi], choice.lower()
    dup = g["name"] and any(hi != gi and any(c.lower() == lc for c in h["choices"]) for hi, h in enumerate(groups))
    return f"{g['name']}: {choice}" if dup else choice


def clean_note(s: str | None) -> str:
    return _clean(s or "", NOTE_LEN)
