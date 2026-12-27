"""Bestellung anlegen: Validierung, Snapshot und Druckjobs in EINEM atomaren Batch.

Kein interaktiver Transaktionsablauf nötig (rqlite-tauglich): alle Fremdschlüssel werden per
Subquery über die eindeutige client_uuid aufgelöst.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from . import ledger_base as lb, pools, stock
from .i18n import t
from .options import check_choices, clean_choice_list, clean_note, label_choices, loads as load_options
from .print_service import JobSpec, money, plan_jobs
from .store import Stmt, Store, StoreError, now_iso


class OrderError(ValueError):
    def __init__(self, msg: str, stock: list[dict] | None = None, code: str | None = None):
        super().__init__(msg)
        self.stock = stock or []                    # ausverkauft / nicht genug: [{product_id, name, left}]
        self.code = code                            # price: Summe stimmt nicht (expect_total)


@dataclass
class OrderResult:
    order_id: int
    table_label: str
    total_cents: int
    created_at: str
    duplicate: bool = False                       # client_uuid schon bekannt (Retry vom Handy)
    printer_ids: set[int] = field(default_factory=set)
    warnings: list[str] = field(default_factory=list)
    pickup: int | None = None                     # T52: Abholnummer (Mitnehmen)


_OID = "(SELECT id FROM orders WHERE client_uuid=?)"


def delivery_times(store: Store) -> list[str]:
    """Lieferzeitpunkte aus der Einstellung, z.B. ["Sofort", "Pause", "Schluss"]. Der erste ist der Standard."""
    raw = store.setting("delivery_times", "Sofort, Pause, Schluss")
    out: list[str] = []
    for part in raw.replace(";", ",").split(","):
        part = " ".join(part.split())[:20]
        if part and part.lower() not in (x.lower() for x in out):
            out.append(part)
    return out or ["Sofort"]


def allowed_times(product: dict, times: list[str]) -> list[str]:
    """Erlaubte Lieferzeitpunkte eines Produkts (Reihenfolge wie in der Einstellung). [] = keine Lieferzeit."""
    if not product.get("delivery"):
        return []
    raw = product.get("delivery_allowed")
    if not raw:
        return list(times)
    want = {t.strip().lower() for t in raw.split(",") if t.strip()}
    return [t for t in times if t.lower() in want] or list(times)


def resolve_when(product: dict, when: str, times: list[str]) -> str | None:
    """Gewünschte Lieferzeit -> gespeicherter Wert (None = Standard/sofort). Unbekannt oder nicht erlaubt:
    Vorgabe des Produkts (Standard, falls erlaubt, sonst der erste erlaubte Zeitpunkt)."""
    allowed = allowed_times(product, times)
    if not allowed:
        return None
    match = next((t for t in allowed if t.lower() == (when or "").lower()), None)
    if match is None:
        match = times[0] if times[0] in allowed else allowed[0]
    return None if match == times[0] else match


MAX_GRAMS = 100_000                                    # T68: höchstens 100 kg pro Position


def weight_price(per_kg: int, grams: int) -> int:
    """T68: Preis für ein Gewicht (Rappen) aus dem Preis pro kg, auf 5 Rappen gerundet (halbe aufwärts) – gleich wie
    am Handheld (weightPrice in static/app.js)."""
    return (int(per_kg) * int(grams) * 2 + 5000) // 10000 * 5


def weight_text(grams: int) -> str:
    """350 g, 1.25 kg (ab 1 kg in kg)."""
    return f"{grams} g" if grams < 1000 else f"{grams / 1000:.3f}".rstrip("0").rstrip(".") + " kg"


def _norm_line(line) -> tuple[int, int, tuple[str, ...], str, str, int]:
    """(pid, qty) oder {"product_id", "qty", "options": [...], "note": "", "when": "", "grams": 0}
    -> (pid, qty, options, note, when, grams). grams: Gewicht bei Produkten nach Gewicht (T68), sonst 0."""
    if isinstance(line, dict):
        return (int(line["product_id"]), int(line["qty"]),
                tuple(clean_choice_list(line.get("options"), dedupe=False)), clean_note(line.get("note")),
                " ".join(str(line.get("when") or "").split())[:20], int(line.get("grams") or 0))
    pid, qty = line[0], line[1]
    return int(pid), int(qty), (), "", "", 0


OFFLINE_PRICE_MAX = timedelta(hours=2)                  # R25: so weit zurück gilt die Zeit der Aufnahme am Handy
OFFLINE_PRICE_MIN = timedelta(seconds=60)                # jünger: gleich gesendet -> Uhr des Pi wie bisher
_MS = timedelta(milliseconds=1)


def price_time(captured_ms: int | None, sent_ms: int | None, now: datetime | None = None) -> datetime | None:
    """Zeitpunkt für die Zeitpreise (R25): Kommt eine Bestellung spät an (ohne Netz aufgenommen und nachgesendet),
    gilt der Preis zur Zeit der Aufnahme – höchstens OFFLINE_PRICE_MAX zurück. Die Verzögerung misst das Handy selbst
    (Aufnahme und Senden mit derselben Uhr): eine falsch gestellte Handy-Uhr oder ein Wechsel der Sommerzeit ändert sie
    nicht. Ohne beide Zeiten, gleich gesendet oder unplausibel: None = die Uhr des Pi."""
    if not isinstance(captured_ms, int) or not isinstance(sent_ms, int):
        return None
    delay_ms = sent_ms - captured_ms                         # zuerst prüfen: ein riesiger Wert sprengt timedelta
    if not OFFLINE_PRICE_MIN / _MS < delay_ms <= OFFLINE_PRICE_MAX / _MS:
        return None
    delay = timedelta(milliseconds=delay_ms)
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    return (now - delay).astimezone().replace(tzinfo=None)     # Ortszeit zum Zeitpunkt der Aufnahme


LineKey = tuple[int, tuple[str, ...], str, str, int]       # Produkt, Optionen, Bemerkung, Lieferzeit, Gramm


# Schritte von create_order, in dieser Reihenfolge: _collect_lines, _load_products, _build_items, _menu_parts, _plan,
# dann die Schreibbefehle (_line_stmts, _job_stmts, _note_stmts) und der Batch.

def _collect_lines(lines: list) -> dict[LineKey, int]:
    """Positionen des Warenkorbs, gleiche zusammengezählt (Reihenfolge wie im Warenkorb)."""
    qty_by_key: dict[LineKey, int] = {}
    for line in lines:
        key = _norm_line(line)
        if key[1] > 0:
            if not 0 <= key[5] <= MAX_GRAMS:
                raise OrderError(t("err.order.weight"))
            k = (key[0], key[2], key[3], key[4], key[5])
            qty_by_key[k] = qty_by_key.get(k, 0) + key[1]
    return qty_by_key


@dataclass
class _Goods:
    """Produkte einer Bestellung, geprüft: bekannt, aktiv, Gewicht, Bestand."""
    products: dict[int, dict]                     # auch Bestandteile der Menüs
    menus: dict[int, dict]                        # Menüs aus Bestandteilen
    need: dict[int, int]                          # Stück pro Produkt samt Bestandteilen (Restmenge)
    ordered: dict[int, int]                       # Stück pro direkt bestelltem Produkt, auch Menüs (Depot)


def _load_products(store: Store, qty_by_key: dict[LineKey, int]) -> _Goods:
    pids = {k[0] for k in qty_by_key}
    marks = ",".join("?" * len(pids))
    products = {p["id"]: p for p in store.query(
        f"SELECT p.*, c.name AS category, c.sort AS cat_sort, c.vat_code AS cat_vat_code, "
        f"c.vat_code_takeaway AS cat_vat_code_takeaway FROM products p "
        f"LEFT JOIN categories c ON c.id = p.category_id WHERE p.id IN ({marks}) AND p.active=1", tuple(pids))}
    missing = pids - set(products)
    if missing:
        raise OrderError(t("err.order.unknown_products", ids=", ".join(str(x) for x in sorted(missing))))
    if any(bool(products[k[0]].get("by_weight")) != (k[4] > 0) for k in qty_by_key):   # T68: Gewicht nur und immer
        raise OrderError(t("err.order.weight"))                                         # bei Produkten nach Gewicht
    from . import menus as menus_mod                   # Menüs aus Bestandteilen: Bestandteile mitladen und mitzählen
    menus = {pid: m for pid in pids if (m := menus_mod.load(products[pid].get("menu")))} \
        if menus_mod.enabled(store) else {}
    extra_ids = set().union(*(menus_mod.pids_of(m) for m in menus.values())) - set(products) if menus else set()
    if extra_ids:
        products.update({p["id"]: p for p in store.query(
            f"SELECT p.*, c.name AS category, c.sort AS cat_sort, c.vat_code AS cat_vat_code FROM products p "
            f"LEFT JOIN categories c ON c.id = p.category_id WHERE p.id IN ({','.join('?' * len(extra_ids))})",
            tuple(extra_ids))})
    need: dict[int, int] = {}
    for k, qty in qty_by_key.items():
        need[k[0]] = need.get(k[0], 0) + qty
    ordered = dict(need)
    for k, qty in qty_by_key.items():
        if k[0] in menus:
            for cp, n in menus_mod.component_need(menus[k[0]], k[1], qty, products).items():
                need[cp] = need.get(cp, 0) + n
    short = stock.problems(products, need)             # ausverkauft / nicht mehr genug (auch im Testmodus): alle melden
    if short:
        raise OrderError(stock.message(short), short)
    return _Goods(products, menus, need, ordered)


def _build_items(store: Store, qty_by_key: dict[LineKey, int], g: _Goods, times: list[str], *, printer_ids: set[int],
                 fallback: int | None, prices: dict[int, int] | None, price_at: datetime | None,
                 takeaway: bool) -> list[dict]:
    """Positionen mit Preis, MWST, Drucker und Lieferzeit, sortiert wie auf dem Bon."""
    products, menus = g.products, g.menus
    merged: dict[tuple, int] = {}
    for (pid, raw_opts, note, raw_when, grams), qty in qty_by_key.items():
        when = resolve_when(products[pid], raw_when, times)   # nur erlaubte Zeitpunkte, sonst Vorgabe
        opts = tuple(label_choices(load_options(products[pid].get("options")), list(raw_opts)))
        merged[(pid, opts, note, when, grams)] = merged.get((pid, opts, note, when, grams), 0) + qty
    if any(q > 999 for q in merged.values()):          # auch nach dem Zusammenfassen gleicher Positionen (REV-038)
        raise OrderError(t("err.order.qty"))
    # MWST zum Bestellzeitpunkt mitspeichern (ändert sich ein Satz, bleiben alte Bestellungen richtig)
    rates = lb.vat_rates_on(store) if lb.vat_enabled(store) else {}
    from . import pricing                              # F7: Zeitpreise/Happy Hour – Preis zur Zeit der Aufnahme (R25)
    rules_now = [] if prices else pricing.active_now(store, price_at)
    items = []
    for (pid, opts, note, when, grams), qty in merged.items():
        p = products[pid]
        vat_code = vat_code_of(p, takeaway) if rates else None
        price = prices.get(pid, p["price_cents"]) if prices else pricing.price_of(p, rules_now)[0]
        # T68: Preis pro kg -> Preis dieser Position; Gewicht und Preis pro kg stehen vor den Optionen (Bon, Journal)
        shown = ([t("common.weight.line", weight=weight_text(grams), price=money(price))] if grams else []) + list(opts)
        if grams:
            price = weight_price(price, grams)
        items.append(dict(delivery=when, delivery_rank=times.index(when) if when else 0, product_id=pid, name=p["name"], price_cents=price, qty=qty,
                          printer_id=None if pid in menus else p["printer_id"] if p["printer_id"] in printer_ids else fallback,
                          single_ticket=bool(p["single_ticket"]), sort=p["sort"], grams=grams or None,
                          options=", ".join(shown) or None, opt_list=list(opts), note=note or None,
                          category=p["category"], cat_sort=p["cat_sort"] if p["cat_sort"] is not None else 9999,
                          vat_code=vat_code, vat_bp=rates.get(vat_code) if vat_code else None))
    # nach Lieferzeit, Kategorie, Produkt; gleiches Produkt mit verschiedenen Optionen in Warenkorb-Reihenfolge
    items.sort(key=lambda i: (i["delivery_rank"], i["cat_sort"], (i["category"] or "").lower(), i["sort"],
                              i["name"].lower()))
    return items


def _menu_parts(goods: list[dict], g: _Goods, printer_ids: set[int],
                fallback: int | None) -> tuple[list[dict], list[tuple[str, str]]]:
    """Menüs -> (Bestandteile als Positionen, fehlende Bestandteile als (Menü, Bestandteil))."""
    from . import menus as menus_mod
    menus, products = g.menus, g.products
    comps = [c for it in goods if it["product_id"] in menus     # Bestandteile der Menüs: Preis 0, Bon an ihre Station
             for c in menus_mod.component_items(it, menus[it["product_id"]], products, printer_ids, fallback)]
    gaps = [(it["name"], part) for it in goods if it["product_id"] in menus
            for part in menus_mod.missing(menus[it["product_id"]], it["opt_list"], products)]
    return comps, gaps


def _plan(goods: list[dict], comps: list[dict], tickets: list[dict], g: _Goods, gaps: list[tuple[str, str]],
          opt_problems: list[dict], pinfo: dict[int, dict], *, silent: bool, pickup_printer: int | None,
          ticket_printer: int | None) -> tuple[list[JobSpec], list[str]]:
    """Druckaufträge und Hinweise ans Handheld. silent: ohne Bons (Übung ohne Druck, nachgebucht).
    tickets: die Positionen des Ticketings; pickup_printer: Drucker für den Abholbon (None = keiner)."""
    jobs, warnings = plan_jobs([i for i in goods if i["product_id"] not in g.menus] + comps, set(pinfo))
    if silent:
        jobs, warnings = [], []
    warnings += [p["text"] for p in opt_problems]
    warnings += [t("err.menu.part_missing", menu=m, part=part) for m, part in gaps]   # nie still: Bestandteil fehlt
    # R28: Drucker ausgeschaltet – der Druckdienst legt seine Bons auf den eingeschalteten Ersatzdrucker; fehlt der,
    # warten sie: nie still
    for sid in sorted({j.station_id for j in jobs if j.station_id in pinfo and not pinfo[j.station_id]["enabled"]}):
        tgt = pinfo.get(pinfo[sid]["fail_target"]) \
            if pinfo[sid]["fail_mode"] == "reroute" and pinfo[sid]["fail_target"] != sid else None
        if not (tgt and tgt["enabled"] and not tgt["monitor_only"]):
            warnings.append(t("err.order.printer_off", printer=pinfo[sid]["name"]))
    if pickup_printer and not silent:
        jobs.append(JobSpec(pickup_printer, "pickup"))        # Abholbon für den Gast (Mitnehmen)
    if tickets and not silent:
        if ticket_printer:                             # T69: ein Ticket-Bon pro Platz
            jobs += [JobSpec(ticket_printer, "ticket", it["line_no"]) for it in tickets]
        else:
            warnings.append(t("err.ticket.no_printer"))
    return jobs, warnings


def _line_stmts(client_uuid: str, items: list[dict]) -> list[Stmt]:
    return [(f"INSERT INTO order_items(order_id, product_id, name, price_cents, qty, printer_id, single_ticket, sort, "
             f"line_no, options, note, category, cat_sort, delivery, vat_code, vat_bp, depot_id, menu_line, grams, ticket_id, "
             f"stock_from, stock_use) VALUES ({_OID},?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
             (client_uuid, i["product_id"], i["name"], i["price_cents"], i["qty"], i["printer_id"],
              int(i["single_ticket"]), i["sort"], i["line_no"], i["options"], i["note"], i["category"],
              i["cat_sort"], i["delivery"], i["vat_code"], i["vat_bp"], i.get("depot_id"), i.get("menu_of"),
              i.get("grams"), i.get("ticket_id"), *i.get("stock_src", (None, None)))) for i in items]


def _job_stmts(client_uuid: str, jobs: list[JobSpec], ts: str) -> list[Stmt]:
    stmts: list[Stmt] = []
    for j in jobs:
        if j.kind == "pickup":
            stmts.append((f"INSERT INTO print_jobs(order_id, station_id, printer_id, kind, created_at) "
                          f"VALUES ({_OID},?,?,'pickup',?)", (client_uuid, j.station_id, j.station_id, ts)))
        elif j.kind == "ticket":
            stmts.append((f"INSERT INTO print_jobs(order_id, station_id, printer_id, kind, item_id, created_at) "
                          f"VALUES ({_OID},?,?,'ticket',(SELECT id FROM order_items WHERE order_id={_OID} AND line_no=?),?)",
                          (client_uuid, j.station_id, j.station_id, client_uuid, j.line_no, ts)))
        elif j.kind == "table":
            stmts.append((f"INSERT INTO print_jobs(order_id, station_id, printer_id, kind, n, of_n, delivery, created_at) "
                          f"VALUES ({_OID},?,?,'table',?,?,?,?)",
                          (client_uuid, j.station_id, j.station_id, j.n, j.of_n, j.delivery, ts)))
        else:
            stmts.append((f"INSERT INTO print_jobs(order_id, station_id, printer_id, kind, item_id, n, of_n, delivery, "
                          f"created_at) VALUES ({_OID},?,?,'single',"
                          f"(SELECT id FROM order_items WHERE order_id={_OID} AND line_no=?),?,?,?,?)",
                          (client_uuid, j.station_id, j.station_id, client_uuid, j.line_no, j.n, j.of_n,
                           j.delivery, ts)))
    return stmts


def _note_stmts(client_uuid: str, table_label: str, who: str, test: bool, opt_problems: list[dict],
                gaps: list[tuple[str, str]]) -> list[Stmt]:
    """Protokoll für die Festleitung: unpassende Optionen, Menü ohne einen Bestandteil."""
    stmts: list[Stmt] = []
    if opt_problems:
        stmts.append(lb.audit_stmt(who, "order_options",
                                   uuid=client_uuid, table=table_label, problems=[p["text"] for p in opt_problems],
                                   test=bool(test)))
    if gaps:                                           # Menü ohne einen Bestandteil: im Protokoll für die Festleitung
        stmts.append(lb.audit_stmt(who, "menu_missing",
                                   uuid=client_uuid, table=table_label, missing=[f"{m}: {part}" for m, part in gaps],
                                   test=bool(test)))
    return stmts


def create_order(store: Store, *, client_uuid: str, table_label: str,
                 lines: list, device: str | None = None, test: bool = False, print_test: bool = True,
                 payment: str | None = None, device_cert: str | None = None, tab_owner: str | None = None,
                 no_print: bool = False, open_tab: bool = True, prices: dict[int, int] | None = None,
                 expect_total: int | None = None, extra: list[Stmt] | None = None,
                 client_total: int | None = None, client_at: str | None = None, price_at: datetime | None = None,
                 tab_owner_name: str | None = None, staff_id: int | None = None,
                 tab_chain: list[tuple[int, str, str]] | None = None,
                 depot: bool = False, depot_back: dict[int, int] | None = None,
                 takeaway: bool = False, pickup_printer: int | None = None, counter: bool = False,
                 tickets: list[dict] | None = None, ticket_key: list | None = None,
                 ticket_printer: int | None = None) -> OrderResult:
    """lines: Positionen. Gleiches Produkt mit unterschiedlichen Optionen = eigene Positionen
    (z.B. 2x Kaffee + 1x Kaffee "2 Zucker"). Identische Positionen werden zusammengezählt.
    test: Übungsbestellung aus dem Testmodus der App – zählt nirgends mit; Bons nur mit print_test
    (Einstellung «Testbestellungen drucken»), dann gross als TEST gekennzeichnet.
    payment: Zahlart, falls an der Kasse schon gewählt, bevor die Bestellung beim Server ankam.
    tab_owner: Gerät bzw. Person (app/tabs.py) – mit «Tisch offen lassen» kommt die Bestellung auf den offenen Tisch.
    tab_owner_name/staff_id: persönliche Anmeldung (app/staff.py) – Name des Tisch-Eigentümers, wer bestellt hat.
    tab_chain: Personen als Tisch-Eigentümer in Reihenfolge, geprüft beim Schreiben (tabs.order_stmts).
    no_print: «Nachbuchen ohne Bon» – war schon geliefert: keine Bons, sonst wie jede Bestellung (Umsatz, MWST,
    Restmenge, offener Tisch).
    open_tab=False: nie auf einen offenen Tisch – schon bezahlt (QR-Bestellung, T38).
    prices: {Produkt: Rappen} – Preise zum Zeitpunkt, als der Gast bestellt hat (QR-Bestellung: er hat sie bezahlt).
    expect_total: Summe muss genau stimmen, sonst OrderError (nichts angelegt).
    extra: weitere Schreibbefehle im SELBEN Batch (T43: QR-Bestellung – Verknüpfung und Payrexx-Buchung entstehen
    zusammen mit der Bestellung). Die Bestellung finden sie über (SELECT id FROM orders WHERE client_uuid=?).
    client_total: Total, das das Handy beim Kassieren zeigte. Weicht es ab (Preis geändert, während die Bestellung
    offline wartete), gilt der Preis des Servers – die Abweichung steht im Protokoll und im Tagesabschluss.
    client_at: Zeit am Handy beim Kassieren (ISO, nur zur Information; gebucht wird mit der Zeit des Servers).
    price_at: Zeitpunkt für die Zeitpreise einer nachgesendeten Bestellung (price_time, R25); None = jetzt.
    depot: Depot der Produkte als eigene Zeilen dazu (F2, app/depot.py – nur an der Kasse, nicht bei QR-Bestellungen);
    depot_back: {Depot-Art: Stück} zurückgegeben und mit dieser Bestellung verrechnet (das Total bleibt ≥ 0).
    takeaway: zum Mitnehmen (T52, nur wenn eingeschaltet) – MWST nach dem Satz beim Mitnehmen des Produkts bzw. der
    Kategorie (nicht festgelegt: wie vor Ort). Welche Abgabe als «mitnehmen» gilt, entscheidet der Betreiber.
    Mitnehmen hat keinen Tisch: der Server vergibt eine Abholnummer (pro Festtag ab 1, über alle Pi eindeutig), die
    Bestellung heisst «M<Nummer>» und kommt nie auf einen offenen Tisch. pickup_printer: Drucker für den Abholbon des
    Gastes (None = keiner; Einstellung und Drucker pro Gerät: pickup_printer_for()).
    counter: Theke (T66) – Abholnummer wie beim Mitnehmen, aber vor Ort (MWST wie am Tisch), heisst «T<Nummer>».
    tickets: Ticketing (T69, app/tickets.py) – eine Position pro Platz ({ticket_id, name, price_cents, options,
    vat_code, vat_bp}), ohne Produkt und ohne Küchenbon; dafür ein Ticket-Bon pro Platz auf ticket_printer. Die Plätze
    selbst bucht der Aufrufer über extra im selben Batch. ticket_key: Inhalt für den Prüfwert (Vorstellung, Platz, Art).
    Gleiche client_uuid mit anderem Inhalt (request_hash): abgelehnt, nie still die alte Bestellung."""
    table_label = (table_label or "").strip()
    client_uuid = (client_uuid or "").strip()
    if not table_label:
        raise OrderError(t("err.order.table_missing"))
    if not client_uuid:
        raise OrderError(t("err.order.uuid_missing"))
    qty_by_key = _collect_lines(lines)
    tickets = list(tickets or [])
    if not qty_by_key and not tickets:
        raise OrderError(t("err.order.empty"))
    if any(q > 999 for q in qty_by_key.values()):
        raise OrderError(t("err.order.qty"))

    depot_back = {int(k): int(v) for k, v in (depot_back or {}).items() if int(v)}
    pick = bool(takeaway) or bool(counter)             # Mitnehmen oder Theke: Abholnummer statt Tisch (auch wenn inzwischen
    here = pick and not takeaway                       # ausgeschaltet – Offline-Puffer); Theke ohne Mitnehmen: vor Ort (T66)
    takeaway = bool(takeaway) and takeaway_enabled(store)   # MWST beim Mitnehmen nur eingeschaltet
    req_hash = request_hash(table_label, qty_by_key, test=test, no_print=no_print, depot_back=depot_back,
                            takeaway=pick and not here, counter=here, tickets=ticket_key)
    existing = _existing(store, client_uuid, req_hash)
    if existing:
        return existing
    if pick or tickets:
        open_tab = False                               # Mitnehmen und Tickets: nie auf einen offenen Tisch
    else:
        table_label = _check_table(store, table_label, test)

    times = delivery_times(store)
    g = _load_products(store, qty_by_key)

    prows = store.query("SELECT id, name, enabled, fail_mode, fail_target, monitor_only FROM printers")
    printer_ids = {r["id"] for r in prows}
    fallback = default_printer(store, printer_ids, {r["id"] for r in prows if r["enabled"]})
    pinfo = {r["id"]: r for r in prows}
    items = _build_items(store, qty_by_key, g, times, printer_ids=printer_ids, fallback=fallback, prices=prices,
                         price_at=price_at, takeaway=takeaway)
    goods = list(items)
    if depot or depot_back:                            # F2: Depot-Zeilen nach den Produkten (ohne Bon, ohne MWST)
        from . import depot as depot_mod
        try:
            items += depot_mod.order_lines(store, g.products, g.ordered, depot_back)
        except ValueError as e:
            raise OrderError(str(e)) from None
    items += [dict(delivery=None, delivery_rank=0, product_id=None, name=k["name"], price_cents=k["price_cents"], qty=1,
                   printer_id=None, single_ticket=False, sort=0, grams=None, options=k.get("options"), opt_list=[],
                   note=None, category=None, cat_sort=9999, vat_code=k.get("vat_code"), vat_bp=k.get("vat_bp"),
                   ticket_id=k.get("ticket_id")) for k in tickets]          # T69: ein Ticket pro Platz
    for n, it in enumerate(items, start=1):
        it["line_no"] = n
    total = sum(i["price_cents"] * i["qty"] for i in items)
    if total < 0:                                      # mehr Depot zurück als die Bestellung: auszahlen
        raise OrderError(t("err.depot.too_much"))
    comps, gaps = _menu_parts(goods, g, printer_ids, fallback)
    for n, it in enumerate(comps, start=len(items) + 1):
        it["line_no"] = n
    items += comps
    if expect_total is not None and total != expect_total:
        raise OrderError(t("err.order.total_changed"), code="price")
    opt_problems = option_problems(g.products, goods)   # gemeldet, nicht abgelehnt (Offline-Puffer)
    jobs, warnings = _plan(goods, comps, [i for i in items if "ticket_id" in i], g, gaps, opt_problems, pinfo,
                           silent=(test and not print_test) or no_print, pickup_printer=pickup_printer if pick else None,
                           ticket_printer=ticket_printer)
    day = (pickup_day() + ("-test" if test else "")) if pick else None    # Übungen: eigene Nummern
    tries = 8 if pick else 1
    for attempt in range(tries):
        pickup_no = _next_pickup(store, day) + attempt if pick else None
        if pick:
            table_label = f"{'T' if here else 'M'}{pickup_no}"
        ts = now_iso()
        if payment not in lb.PAYMENTS:
            payment = None
        device_cert = (device_cert or "").strip()[:64] or None
        order_row = dict(client_uuid=client_uuid, table_label=table_label, device=device, total_cents=total,
                         created_at=ts, test=int(bool(test)), device_cert=device_cert, takeaway=int(takeaway))
        digest = lb.order_digest(order_row, items)

        from . import tabs                                 # offener Tisch: anlegen, falls es keinen gibt (gleicher Batch)
        tab = tabs.order_stmts(store, table_label=table_label, test=test, owner=tab_owner,
                               owner_name=tab_owner_name or lb.device_label(device_cert, device), ts=ts,
                               chain=tab_chain) if open_tab else None
        stmts = tab[0] if tab else []
        at_order = len(stmts)                              # Index der Bestellung im Batch (doppelt gesendet: siehe unten)
        stmts += [("INSERT INTO orders(client_uuid, table_label, device, device_cert, total_cents, created_at, test, payment, "
                   "digest, tab_id, no_print, client_total, client_at, request_hash, staff_id, takeaway, pickup_no, "
                   "pickup_day, counter) VALUES (?,?,?,?,?,?,?,?,?,(SELECT id FROM tabs WHERE open_key=?),?,?,?,?,?,?,?,?,?) "
                   "RETURNING id",
                   (client_uuid, table_label, device, device_cert, total, ts, int(bool(test)), payment, digest,
                    tab[1] if tab else None, int(bool(no_print)), client_total, (client_at or None) and client_at[:32],
                    req_hash, staff_id, 1 if takeaway else None, pickup_no, day, 1 if here else None))]
        if client_total is not None and client_total != total:  # Preis inzwischen geändert: kassiert wurde anders
            stmts.append(lb.audit_stmt(f"device:{lb.device_label(device_cert, device) or '?'}", "price_diff",
                                       uuid=client_uuid, table=table_label, booked=total, at_phone=client_total,
                                       test=bool(test)))
        if not test:                                       # woraus gezählt wird, für «Ware noch da» beim Storno
            for i in items:
                i["stock_src"] = pools.source(g.products.get(i["product_id"]))
        stmts += _line_stmts(client_uuid, items)
        # Restmenge herunterzählen (nicht bei Übungen). Reicht sie inzwischen nicht mehr (anderes Handy war schneller),
        # schlägt der CHECK (stock >= 0) fehl und die ganze Bestellung wird nicht angelegt – keine Bons.
        counted = [] if test else [pid for pid in g.need if g.products[pid].get("stock") is not None]
        stock_at = len(stmts)                              # nur ein CHECK in DIESEN Befehlen heisst «Restmenge reicht nicht»
        stmts += [("UPDATE products SET stock = stock - ? WHERE id=? AND stock IS NOT NULL", (g.need[pid], pid))
                  for pid in counted]
        if not test:
            stmts += pools.take_stmts(g.products, g.need)      # gemeinsamer Vorrat: zählt nur, sperrt nie
        stmts += _job_stmts(client_uuid, jobs, ts)
        who = f"device:{lb.device_label(device_cert, device) or '?'}"
        stmts += _note_stmts(client_uuid, table_label, who, test, opt_problems, gaps)
        stmts += list(extra or [])
        try:
            res = store.batch(stmts, transaction=True)
        except StoreError as e:
            if e.is_unique_violation and e.index == at_order:  # paralleler Retry hat gewonnen
                dup = _existing(store, client_uuid, req_hash)
                if dup:
                    return dup
                if pick and attempt < tries - 1:   # Abholnummer inzwischen vergeben (anderer Pi): nächste
                    continue
            if (counted and "CHECK constraint failed" in str(e) and e.index is not None
                    and stock_at <= e.index < stock_at + len(counted)):  # Restmenge reicht nicht mehr: aktuellen Stand melden
                fresh = {r["id"]: {**g.products[r["id"]], **r} for r in store.query(
                    f"SELECT id, soldout, stock FROM products WHERE id IN ({','.join('?' * len(g.need))})", tuple(g.need))}   # mit Menü-Bestandteilen
                short = stock.problems(fresh, g.need) or [{"product_id": p, "name": g.products[p]["name"], "left": 0}
                                                        for p in counted]
                raise OrderError(stock.message(short), short) from None
            raise
        break

    return OrderResult(res[at_order].rows[0]["id"], table_label, total, ts,
                       printer_ids={j.station_id for j in jobs}, warnings=warnings, pickup=pickup_no)


def option_problems(products: dict[int, dict], items: list[dict]) -> list[dict]:
    """Optionen, die nicht zum Produkt passen: Auswahl gibt es nicht (mehr), Pflichtauswahl fehlt. Die Bestellung geht
    trotzdem durch – sie kann aus dem Offline-Puffer stammen, und die Optionen wurden inzwischen geändert. Gemeldet wird
    es dem Handy (Hinweis) und im Protokoll, damit Küche und Festleitung nachfragen können."""
    out = []
    for it in items:
        unknown, missing, ambiguous = check_choices(load_options(products[it["product_id"]].get("options")),
                                                    it["opt_list"])
        out += [{"text": t("err.order.option_missing", name=it["name"], group=g)} for g in missing]
        out += [{"text": t("err.order.option_ambiguous", name=it["name"], choice=c)} for c in ambiguous]
        out += [{"text": t("err.order.option_unknown", name=it["name"], choice=c)} for c in unknown]
    return out


NACHBUCHEN = ("off", "all", "storno")


def nachbuchen_mode(store: Store) -> str:
    """Verwaltung › Einstellungen › Kasse: «Nachbuchen ohne Bon» aus | alle Bedienungen | nur mit Storno-Recht."""
    v = store.setting("nachbuchen", "all")
    return v if v in NACHBUCHEN else "all"


def may_nachbuchen(store: Store, cert: dict | None) -> bool:
    mode = nachbuchen_mode(store)
    if mode == "off":
        return False
    return mode == "all" or (bool(cert) and lb.device_role(store, cert) in lb.STORNO_ROLES)


def tables_mode(store: Store) -> str:
    """free = jede Eingabe | warn = App fragt nach, Server nimmt an | strict = nur erfasste Tische."""
    mode = store.setting("tables_mode", "")
    if mode not in ("free", "warn", "strict"):
        mode = "strict" if store.setting("tables_strict", "0") == "1" else "free"   # ältere Einstellung
    return mode


def _check_table(store: Store, label: str, test: bool = False) -> str:
    """Erzwingen: nur erfasste Tische (Schreibweise wie erfasst). Ohne erfasste Tische greift die
    Prüfung nicht – sonst könnte gar nicht mehr bestellt werden. Sonst: erfasste Schreibweise übernehmen."""
    row = store.query_one("SELECT label FROM tables WHERE label=? COLLATE NOCASE", (label,))
    if row:
        return row["label"]
    if tables_mode(store) != "strict":
        return label
    # R105: Läuft an diesem Tisch noch ein offener Tisch (Tisch inzwischen gelöscht oder ersetzt), darf weiter
    # nachbestellt werden – auch Bestellungen, die das Handheld ohne Netz gespeichert hat.
    tab = store.query_one("SELECT table_label FROM tabs WHERE table_label=? COLLATE NOCASE AND closed_at IS NULL "
                          "AND test=? ORDER BY id DESC LIMIT 1", (label, int(bool(test))))   # Übung nur für Übung
    if tab:
        return tab["table_label"]
    if store.scalar("SELECT COUNT(*) FROM tables"):
        word = t("common.word.seat" if store.setting("table_word", "Tisch") == "Platz" else "common.word.table")
        raise OrderError(t("err.order.table_unknown", word=word, table=label))
    return label


def default_printer(store: Store, printer_ids: set[int] | None = None, enabled_ids: set[int] | None = None) -> int | None:
    """Drucker für Produkte ohne eigenen Drucker: Einstellung 'default_printer_id', sonst der erste angelegte
    Drucker (kleinste ID) – jeweils bevorzugt ein EINGESCHALTETER (REV-045)."""
    if printer_ids is None or enabled_ids is None:
        rows = store.query("SELECT id, enabled FROM printers")
        printer_ids = {r["id"] for r in rows}
        enabled_ids = {r["id"] for r in rows if r["enabled"]}
    if not printer_ids:
        return None
    try:
        chosen = int(store.setting("default_printer_id", "") or 0)
    except ValueError:
        chosen = 0
    usable = enabled_ids or printer_ids                   # alle aus: lieber warten als Bons verlieren
    if chosen in usable:
        return chosen
    return min(usable)


_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def pickup_day() -> str:
    """Festtag der Abholnummern: beginnt wie beim Eigenverbrauch um DAY_START Uhr (Nummern ab 1 pro Festtag)."""
    from . import selfuse
    return selfuse.day_start()[:10]


def _next_pickup(store: Store, day: str | None) -> int:
    return int(store.scalar("SELECT COALESCE(MAX(pickup_no), 0) FROM orders WHERE pickup_day=?", (day,)) or 0) + 1


def pickup_printer_for(store: Store, serial: str | None) -> int | None:
    """Drucker für den Abholbon: Einstellung pro Gerät (pickup_printers, {Geräte-ID: Drucker}), sonst pickup_printer_id;
    nur mit «Abholbon drucken» und solange es den Drucker gibt. serial: Gerätezertifikat der Anfrage."""
    if store.setting("pickup_bon", "0") != "1":
        return None
    from . import device_ids
    device_id = device_ids.device_id_of(store, serial) if serial else None
    try:
        per = json.loads(store.setting("pickup_printers", "{}") or "{}")
    except ValueError:
        per = {}
    pid = int((per.get(device_id) if device_id and isinstance(per, dict) else None) or
              store.setting("pickup_printer_id", "0") or 0)
    return pid if pid and store.scalar("SELECT 1 FROM printers WHERE id=?", (pid,)) else None


def takeaway_enabled(store: Store) -> bool:
    """T52: Umschalter «Mitnehmen / vor Ort» (Verwaltung › Kasse › MWST), Standard aus."""
    return store.setting("takeaway_enabled", "0") == "1"


def vat_code_of(p: dict, takeaway: bool = False) -> str:
    """MWST-Code einer Position: Produkt vor Kategorie, «normal» ohne Angabe. Beim Mitnehmen zuerst der Satz beim
    Mitnehmen (Produkt, dann Kategorie), sonst wie vor Ort."""
    here = p.get("vat_code") or p.get("cat_vat_code") or "normal"
    if not takeaway:
        return here
    return p.get("vat_code_takeaway") or p.get("cat_vat_code_takeaway") or here


def request_hash(table_label: str, qty_by_key: dict, *, test: bool, no_print: bool,
                 depot_back: dict[int, int] | None = None, takeaway: bool = False, counter: bool = False,
                 tickets: list | None = None) -> str:
    """Prüfwert des Inhalts einer Bestellung, wie das Handy sie geschickt hat (Tisch, Positionen, Übung, ohne Bon) –
    nicht die Zahlart: die reicht das Handy unterwegs nach."""
    # T68: Gewicht nur, wenn gesetzt – frühere Prüfwerte bleiben gleich
    lines = sorted([pid, list(opts), note, when, qty, *([grams] if grams else [])]
                   for (pid, opts, note, when, *rest), qty in qty_by_key.items() for grams in [rest[0] if rest else 0])
    # Tisch wie _check_table (SQLite COLLATE NOCASE): nur A–Z ohne Unterschied, «Straße» bleibt nicht «strasse»
    table = table_label.translate(_ASCII_LOWER)
    raw: dict = {"t": table, "l": lines, "x": int(bool(test)), "n": int(bool(no_print))}
    if depot_back:                                     # F2: verrechnetes Depot gehört zum Inhalt
        raw["d"] = sorted([k, v] for k, v in depot_back.items())
    if takeaway:                                       # T52: nur wenn gesetzt – frühere Prüfwerte bleiben gleich
        raw["m"] = 1
    if counter:                                        # T66: Theke, vor Ort
        raw["c"] = 1
    if tickets:                                        # T69: Vorstellung, Platz, Ticketart
        raw["k"] = sorted(tickets)
    body = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()[:32]


def _existing(store: Store, client_uuid: str, req_hash: str | None = None) -> OrderResult | None:
    row = store.query_one("SELECT id, table_label, total_cents, created_at, request_hash, pickup_no FROM orders "
                          "WHERE client_uuid=?", (client_uuid,))
    if not row:
        return None
    if req_hash and row["request_hash"] and row["request_hash"] != req_hash:
        raise OrderError(t("err.order.uuid_reused"), code="uuid")      # andere Bestellung mit derselben Kennung
    return OrderResult(row["id"], row["table_label"], row["total_cents"], row["created_at"], duplicate=True,
                       pickup=row.get("pickup_no"))
