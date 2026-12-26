"""Menüs aus Bestandteilen (optional, Einstellung menus_enabled): ein Produkt (z.B. «Menü Wurst & Getränk», CHF 11.–)
besteht aus festen Bestandteilen (Bratwurst) und Auswahlgruppen («Getränk»: Bier 5dl, Mineral, Cola).

Bestellt: Die Menü-Zeile trägt Preis, Umsatz und MWST (ein Satz, der des Menü-Produkts) und kommt auf keinen Bon.
Jeder Bestandteil wird eine eigene Position zum Preis 0 (order_items.menu_line = Zeile des Menüs) – mit seinem
Drucker, «(Menü …)» auf dem Bon, Restmenge beim Bestandteil, im Küchen-Monitor wie eine normale Position. Ein Storno
des Menüs nimmt seine Bestandteile mit.

Die Auswahlgruppen sind Pflicht-Optionen des Menü-Produkts (products.options, Gruppen mit dem Namen der Auswahl):
so fragt die Bestell-App wie bei jeder Option, und die gewählte Option steht auf der Quittung. Weitere Optionen des
Menü-Produkts (z.B. «ohne Senf») gehen auf die Bons der festen Bestandteile. Ein Depot gilt nur, wenn es beim
Menü-Produkt selbst eingestellt ist. Ausgeschaltet: Menü-Produkte sind gewöhnliche Produkte.

products.menu: JSON {"parts": [{"pid", "qty"}], "choices": [{"name", "pids": [...], "qty"}]}
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import i18n, ledger_base as lb, options as options_mod
from .core import admin, current_user, db, rt
from .store import Store

admin_router = APIRouter(prefix="/api/admin", dependencies=[Depends(admin)])
MAX_PARTS = 10


def enabled(store: Store) -> bool:
    return store.setting("menus_enabled", "0") == "1"


def for_phone(store: Store) -> list[int] | None:
    """Bootstrap: IDs der Menü-Produkte (Kachel «Menü») – None, wenn ausgeschaltet."""
    if not enabled(store):
        return None
    return [r["id"] for r in store.query("SELECT id, menu FROM products WHERE active=1 AND menu IS NOT NULL")
            if load(r["menu"])]


def load(raw: str | None) -> dict | None:
    try:
        m = json.loads(raw) if raw else None
    except ValueError:
        return None
    if not isinstance(m, dict):
        return None
    parts = [{"pid": int(p["pid"]), "qty": max(1, min(9, int(p.get("qty") or 1)))}
             for p in m.get("parts") or [] if isinstance(p, dict) and str(p.get("pid", "")).isdigit()]
    choices = [{"name": str(c.get("name") or "")[:40], "pids": [int(x) for x in c.get("pids") or [] if str(x).isdigit()],
                "qty": max(1, min(9, int(c.get("qty") or 1)))}
               for c in m.get("choices") or [] if isinstance(c, dict)]
    choices = [c for c in choices if c["name"] and c["pids"]]
    return {"parts": parts, "choices": choices} if parts or choices else None


def pids_of(m: dict) -> set[int]:
    return {p["pid"] for p in m["parts"]} | {x for c in m["choices"] for x in c["pids"]}


def resolve(m: dict, opts: list[str] | tuple[str, ...], products: dict[int, dict]) -> tuple[list[tuple[int, int, bool]], set[str]]:
    """Bestandteile einer Menü-Zeile -> ([(Produkt, Stück pro Menü, aus Auswahl)], verbrauchte Optionen)."""
    out, used, _ = _resolve(m, opts, products)
    return out, used


def missing(m: dict, opts: list[str] | tuple[str, ...], products: dict[int, dict]) -> list[str]:
    """Was einer Menü-Zeile fehlt (Bestandteil gibt es nicht mehr, Auswahl ohne Treffer) -> Namen fürs Protokoll."""
    return _resolve(m, opts, products)[2]


def _resolve(m: dict, opts, products: dict[int, dict]) -> tuple[list[tuple[int, int, bool]], set[str], list[str]]:
    out = [(p["pid"], p["qty"], False) for p in m["parts"] if p["pid"] in products]
    gone = [f"#{p['pid']}" for p in m["parts"] if p["pid"] not in products]
    used: set[str] = set()
    for ch in m["choices"]:
        names = {products[x]["name"].lower(): x for x in ch["pids"] if x in products}
        short: dict[str, set] = {}                   # vor R64 gekürzt gespeicherte Auswahl (30 Zeichen) …
        for x in ch["pids"]:
            if x in products:
                short.setdefault(products[x]["name"][:options_mod.OLD_LEN].rstrip().lower(), set()).add(x)   # so gekürzt
        for k, xs in short.items():                  # … nur, wenn eindeutig (sonst wie früher: nicht gefunden)
            if len(xs) == 1 and k not in names:
                names[k] = next(iter(xs))
        for o in opts:
            head, _, tail = o.partition(": ")
            v = tail if tail and head.lower() == ch["name"].lower() else o
            if v.lower() in names and o not in used:
                out.append((names[v.lower()], ch["qty"], True))
                used.add(o)
                break
        else:
            gone.append(ch["name"])
    return out, used, gone


def in_use(store: Store, pid: int) -> list[str]:
    """Menüs, die dieses Produkt als Bestandteil oder in einer Auswahl haben -> Namen."""
    return [r["name"] for r in store.query("SELECT name, menu FROM products WHERE menu IS NOT NULL AND id<>?", (pid,))
            if (m := load(r["menu"])) and pid in pids_of(m)]


def rename_stmts(store: Store, pid: int, old: str, new: str) -> list:
    """Produkt umbenannt: in den Auswahl-Optionen der Menüs den Namen mitändern (die Kasse wählt nach Namen)."""
    out = []
    for r in store.query("SELECT id, menu, options FROM products WHERE menu IS NOT NULL"):
        m = load(r["menu"])
        if not m or not any(pid in c["pids"] for c in m["choices"]):
            continue
        opts = options_mod.loads(r["options"]) or {"groups": [], "free": False}
        names = {c["name"].lower() for c in m["choices"] if pid in c["pids"]}
        for g in opts.get("groups") or []:
            if g["name"].lower() in names:
                g["choices"] = [new if c.lower() == old.lower() else c for c in g["choices"]]
        out.append(("UPDATE products SET options=? WHERE id=?", (options_mod.dumps(opts), r["id"])))
    return out


def component_items(menu_item: dict, m: dict, products: dict[int, dict], printer_ids: set[int],
                    fallback: int | None) -> list[dict]:
    """Positionen der Bestandteile einer Menü-Zeile (Preis 0, Bon an ihre Station, «(Menü …)»)."""
    comps, used = resolve(m, menu_item["opt_list"], products)
    extra = [o for o in menu_item["opt_list"] if o not in used]          # z.B. «ohne Senf»: für die festen Teile
    tag = i18n.t("bon.menu.of", name=menu_item["name"])
    out = []
    for pid, per, from_choice in comps:
        p = products[pid]
        out.append(dict(delivery=menu_item["delivery"], delivery_rank=menu_item["delivery_rank"], product_id=pid,
                        name=p["name"], price_cents=0, qty=per * menu_item["qty"],
                        printer_id=p["printer_id"] if p["printer_id"] in printer_ids else fallback,
                        single_ticket=bool(p["single_ticket"]), sort=p["sort"],
                        options=", ".join(([] if from_choice else extra) + [tag]), opt_list=[],
                        note=None if from_choice else menu_item["note"], category=p.get("category"),
                        cat_sort=p.get("cat_sort") if p.get("cat_sort") is not None else 9999,
                        vat_code=None, vat_bp=None, menu_of=menu_item["line_no"]))
    return out


def component_need(m: dict, raw_opts: tuple[str, ...], qty: int, products: dict[int, dict]) -> dict[int, int]:
    comps, _ = resolve(m, raw_opts, products)
    need: dict[int, int] = {}
    for pid, per, _c in comps:
        need[pid] = need.get(pid, 0) + per * qty
    return need


# -- Verwaltung (Recht «Produkte») ----------------------------------------------------------------------------------
class PartIn(BaseModel):
    pid: int
    qty: int = Field(default=1, ge=1, le=9)


class ChoiceIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    pids: list[int] = Field(min_length=1, max_length=30)
    qty: int = Field(default=1, ge=1, le=9)


class MenuIn(BaseModel):
    parts: list[PartIn] = Field(default_factory=list, max_length=MAX_PARTS)
    choices: list[ChoiceIn] = Field(default_factory=list, max_length=5)


def _who(request: Request) -> str:
    return (current_user(request) or {}).get("name") or "?"


@admin_router.get("/menus")
async def list_menus():
    def run():
        st = rt.store
        rows = st.query("SELECT id, name, price_cents, menu FROM products WHERE menu IS NOT NULL ORDER BY sort, name")
        return {"enabled": enabled(st), "menus": [{"id": r["id"], "name": r["name"], "price_cents": r["price_cents"],
                                                   "menu": load(r["menu"])} for r in rows if load(r["menu"])]}
    return await db(run)


@admin_router.put("/products/{pid}/menu")
async def set_menu(pid: int, m: MenuIn, request: Request):
    """Menü speichern (leer = kein Menü mehr). Die Auswahlgruppen werden Pflicht-Optionen des Produkts."""
    def run():
        st = rt.store
        prod = st.query_one("SELECT id, name, options, menu FROM products WHERE id=?", (pid,))
        if not prod:
            raise HTTPException(404)
        ids = {p.pid for p in m.parts} | {x for c in m.choices for x in c.pids}
        names = {r["id"]: r["name"] for r in st.query(
            f"SELECT id, name FROM products WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))} if ids else {}
        if pid in ids:
            raise HTTPException(422, i18n.t("err.menu.self"))
        if ids - set(names):
            raise HTTPException(422, i18n.t("err.menu.unknown"))
        if any(load(r["menu"]) for r in st.query(
                f"SELECT menu FROM products WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))) if ids else False:
            raise HTTPException(422, i18n.t("err.menu.nested"))
        old = load(prod["menu"]) or {"parts": [], "choices": []}
        old_names = {c["name"].lower() for c in old["choices"]}
        new_names = [c.name.strip() for c in m.choices]
        if len({n.lower() for n in new_names}) != len(new_names):
            raise HTTPException(422, i18n.t("err.menu.choice_twice"))
        opts = options_mod.loads(prod["options"]) or {"groups": [], "free": False}
        groups = [g for g in opts.get("groups") or [] if g["name"].lower() not in old_names | {n.lower() for n in new_names}]
        groups += [{"name": c.name.strip(), "choices": [names[x] for x in c.pids], "required": True, "multi": False}
                   for c in m.choices]
        try:
            raw_opts = options_mod.dumps({"groups": groups, "free": bool(opts.get("free"))})
        except options_mod.OptionsError as e:
            raise HTTPException(422, str(e)) from None
        menu = {"parts": [p.model_dump() for p in m.parts],
                "choices": [{"name": c.name.strip(), "pids": c.pids, "qty": c.qty} for c in m.choices]}
        raw = json.dumps(menu, ensure_ascii=False) if (m.parts or m.choices) else None
        st.batch([("UPDATE products SET menu=?, options=? WHERE id=?", (raw, raw_opts, pid)),
                  lb.audit_stmt(_who(request), "menu", product=prod["name"], menu=menu if raw else None)], True)
        return {"ok": True, "menu": load(raw), "options": options_mod.loads(raw_opts)}
    return await db(run)
