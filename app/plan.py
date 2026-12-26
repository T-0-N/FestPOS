"""Tischplan: Bereiche (Saal, Terrasse …) mit eigenem Plan, wahlweise auf einem hochgeladenen Grundriss.

Koordinaten: Jeder Plan ist 1000 Einheiten breit und plan_areas.ratio Einheiten hoch (mit Grundriss: wie das Bild).
Ein Tisch hat Lage (px, py = linke obere Ecke), Grösse (pw, ph), Drehung (rot, Grad, um die Mitte) und Form
(bench = Festbank, rect = eckig, round = rund). Ein Tisch ohne px ist nicht im Plan (am Handy nur über die Nummer).
Beschriftungen (Bühne, Bar …) stehen als JSON in plan_areas.labels (r = Drehung in Grad, fehlt = 0). Weil alles relativ zur Breite gilt, bleiben die
Tische an ihrem Platz, wenn ein neuer Grundriss mit demselben Ausschnitt hochgeladen wird.

Am Handy kommt der Plan mit /api/bootstrap (plan_for_phone); der Grundriss über /media/… (Service Worker: offline).

Eigene Pläne fürs Ticketing (T69, kind='ticket'): gleiche Bereiche, aber mit Plätzen (ticket_plan_seats) statt Tischen;
sie erscheinen nicht in der Tischwahl.
"""
from __future__ import annotations

import asyncio
import base64
import io
import json

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from .catalog import DROP_UNUSED_IMAGES, process_image
from .core import admin, db, rt
from .i18n import t
from .store import Store, nocase

admin_router = APIRouter(prefix="/api/admin/plan", dependencies=[Depends(admin)])

WIDTH = 1000                    # Breite jedes Plans in Plan-Einheiten
RATIO_DEFAULT = 1400            # ohne Grundriss: hochkant wie ein Handy
RATIO_MIN, RATIO_MAX = 250, 4000
IMAGE_BOX = (2000, 2000)        # Grundriss: höchstens so gross (WebP), scharf genug zum Zoomen am Handy
MAX_IMAGE = 15 * 1024 * 1024    # Upload (Foto oder Scan eines Plans)
SHAPES = ("bench", "rect", "round")
STARTS = ("plan", "number", "off")
MAX_LABELS = 60


def start_mode(store: Store) -> str:
    """Womit die Tischwahl am Handy beginnt: plan | number | off (kein Plan, wie früher)."""
    v = store.setting("plan_start", "plan")
    return v if v in STARTS else "plan"


def _labels(raw: str | None) -> list[dict]:
    try:
        v = json.loads(raw or "[]")
    except ValueError:
        return []
    return v if isinstance(v, list) else []


def _area_out(r: dict) -> dict:
    return {"id": r["id"], "name": r["name"], "sort": r["sort"], "ratio": r["ratio"], "opacity": r["opacity"],
            "image": f"/media/{r['image_id']}" if r.get("image_id") else None, "labels": _labels(r.get("labels")),
            "kind": r.get("kind") or "table"}


def _table_out(r: dict) -> dict:
    placed = r.get("px") is not None and r.get("area_id") is not None
    return {"id": r["id"], "label": r["label"], "sort": r["sort"], "area_id": r.get("area_id") if placed else None,
            "x": r.get("px"), "y": r.get("py"), "w": r.get("pw"), "h": r.get("ph"), "rot": r.get("rot") or 0,
            "shape": r.get("shape") or "rect", "placed": placed}


def load(store: Store) -> dict:
    areas = store.query("SELECT * FROM plan_areas ORDER BY sort, name")
    tables = store.query("SELECT id, label, sort, area_id, px, py, pw, ph, rot, shape FROM tables ORDER BY sort, label")
    seats = store.query("SELECT area_id, label, px, py, pw, ph, rot, shape FROM ticket_plan_seats ORDER BY area_id, py, px")
    return {"areas": [_area_out(a) for a in areas], "tables": [_table_out(x) for x in tables], "start": start_mode(store),
            "ticketing": store.setting("ticket_enabled", "0") == "1",
            "seats": [{"area_id": r["area_id"], "label": r["label"], "x": r["px"], "y": r["py"], "w": r["pw"], "h": r["ph"],
                       "rot": r["rot"] or 0, "shape": r["shape"] or "rect"} for r in seats]}


def plan_for_phone(store: Store) -> dict | None:
    """Für /api/bootstrap: nur Bereiche mit mindestens einem Tisch im Plan; None = kein Plan (Tischwahl wie früher)."""
    if start_mode(store) == "off":
        return None
    areas = {a["id"]: a for a in store.query("SELECT * FROM plan_areas WHERE kind='table' ORDER BY sort, name")}
    tables: dict[int, list] = {}
    for r in store.query("SELECT label, area_id, px, py, pw, ph, rot, shape FROM tables "
                         "WHERE px IS NOT NULL AND area_id IS NOT NULL ORDER BY sort, label"):
        if r["area_id"] in areas:
            tables.setdefault(r["area_id"], []).append(
                {"l": r["label"], "x": r["px"], "y": r["py"], "w": r["pw"], "h": r["ph"], "r": r["rot"] or 0,
                 "s": r["shape"] or "rect"})
    out = []
    for aid, a in areas.items():
        if aid in tables:
            area = _area_out(a)
            out.append({"id": aid, "name": area["name"], "ratio": area["ratio"], "opacity": area["opacity"],
                        "image": area["image"], "labels": area["labels"], "tables": tables[aid]})
    return {"start": start_mode(store), "areas": out} if out else None


# -- Verwaltung ----------------------------------------------------------------------------------------
@admin_router.get("")
async def get_plan():
    return await db(load, rt.store)


class AreaIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    kind: str = Field(default="table", pattern="^(table|ticket)$")   # ticket = eigener Plan nur fürs Ticketing (T69)


@admin_router.post("/areas")
async def add_area(a: AreaIn):
    name = " ".join(a.name.split())
    if not name:
        raise HTTPException(422, t("err.plan.name"))
    base = await db(rt.store.scalar, "SELECT COALESCE(MAX(sort), 0) FROM plan_areas") or 0
    await db(rt.store.execute, "INSERT INTO plan_areas(name, sort, ratio, opacity, kind) VALUES (?,?,?,?,?)",
             (name, base + 1, RATIO_DEFAULT, 50, a.kind))
    return await db(load, rt.store)


class LabelIn(BaseModel):
    t: str = Field(min_length=1, max_length=30)
    x: int = Field(ge=-WIDTH, le=2 * WIDTH)
    y: int = Field(ge=-RATIO_MAX, le=2 * RATIO_MAX)
    w: int = Field(ge=10, le=WIDTH)
    h: int = Field(ge=10, le=RATIO_MAX)
    r: int = Field(default=0, ge=-360, le=360)          # Drehung der Beschriftung (Grad, um die Mitte)


class TablePosIn(BaseModel):
    id: int
    x: int = Field(ge=-WIDTH, le=2 * WIDTH)
    y: int = Field(ge=-RATIO_MAX, le=2 * RATIO_MAX)
    w: int = Field(ge=10, le=WIDTH)
    h: int = Field(ge=10, le=RATIO_MAX)
    rot: int = Field(default=0, ge=-360, le=360)
    shape: str = Field(default="rect", pattern="^(" + "|".join(SHAPES) + ")$")


class SeatIn(BaseModel):
    """Platz eines eigenen Plans (T69): Beschriftung wie im Export der Reservationen («C4»)."""
    label: str = Field(min_length=1, max_length=20)
    x: int = Field(ge=-WIDTH, le=2 * WIDTH)
    y: int = Field(ge=-RATIO_MAX, le=2 * RATIO_MAX)
    w: int = Field(ge=10, le=WIDTH)
    h: int = Field(ge=10, le=RATIO_MAX)
    rot: int = Field(default=0, ge=-360, le=360)
    shape: str = Field(default="rect", pattern="^(" + "|".join(SHAPES) + ")$")


class AreaPut(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    sort: int | None = Field(default=None, ge=0, le=100000)
    opacity: int | None = Field(default=None, ge=0, le=100)
    ratio: int | None = Field(default=None, ge=RATIO_MIN, le=RATIO_MAX)
    labels: list[LabelIn] | None = Field(default=None, max_length=MAX_LABELS)
    tables: list[TablePosIn] | None = Field(default=None, max_length=1000)   # Lage dieser Tische (in diesem Bereich)
    remove: list[int] | None = Field(default=None, max_length=1000)          # diese Tische aus dem Plan nehmen
    seats: list[SeatIn] | None = Field(default=None, max_length=3000)        # eigener Plan: alle Plätze (ersetzt)


def _rot(v: int) -> int:
    v = v % 360
    return v - 360 if v > 180 else v


def _taken(store: Store, aid: int, keep: list[str] | None = None) -> None:
    """R68: Vorstellungen (noch nicht vorbei) mit diesem Plan und reservierten oder verkauften Plätzen, die es danach
    nicht mehr gäbe (keep = Beschriftungen, die bleiben; None = der ganze Plan fällt weg) -> 409 mit den Vorstellungen.
    Plätze, die schon vorher nicht (mehr) im Plan waren, zählen nicht."""
    from .tickets import festtag
    rows = store.query("SELECT s.day, s.time, s.title, t.seat FROM ticket_seats t JOIN ticket_shows s ON s.id=t.show_id "
                       "WHERE s.area_id=? AND s.closed=0 AND s.day>=? ORDER BY s.day, s.time", (aid, festtag()))
    if not rows:
        return
    now = {nocase(x) for x in _plan_labels(store, aid)}
    kept = {nocase(x) for x in keep or []}
    shows = []
    for r in rows:
        if nocase(r["seat"]) in now and nocase(r["seat"]) not in kept:
            name = " ".join(x for x in (r["day"], r["time"], r["title"]) if x)
            if name not in shows:
                shows.append(name)
    if shows:
        raise HTTPException(409, t("err.plan.seats_taken", shows=", ".join(shows)[:200]))


def _plan_labels(store: Store, aid: int) -> list[str]:
    """Beschriftungen, die im Plan dieses Bereichs stehen: Plätze eines eigenen Plans und Tische."""
    return [r["label"] for r in store.query("SELECT label FROM ticket_plan_seats WHERE area_id=? "
                                            "UNION ALL SELECT label FROM tables WHERE area_id=?", (aid, aid))]


def _tables_leaving(store: Store, aid: int, p: AreaPut) -> None:
    """R68 auch für Tische: «Aus dem Plan nehmen» (remove) und das Verschieben eines Tisches aus einem anderen Bereich
    hierher nehmen ihn aus dem bisherigen Plan – nicht, wenn eine kommende Vorstellung dort diesen Platz belegt hat."""
    moving = [x.id for x in p.tables or []]
    leaving: dict[int, set[int]] = {}
    if moving:
        for r in store.query(f"SELECT id, area_id FROM tables WHERE id IN ({','.join('?' * len(moving))}) "
                             "AND area_id IS NOT NULL AND area_id<>?", (*moving, aid)):
            leaving.setdefault(r["area_id"], set()).add(r["id"])
    if p.remove:
        leaving.setdefault(aid, set()).update(p.remove)
    for src, ids in leaving.items():
        gone = {r["label"] for r in store.query(
            f"SELECT label FROM tables WHERE area_id=? AND id IN ({','.join('?' * len(ids))})", (src, *ids))}
        if gone:
            _taken(store, src, [x for x in _plan_labels(store, src) if x not in gone])


def save_area(store: Store, aid: int, p: AreaPut) -> None:
    area = store.query_one("SELECT id, kind FROM plan_areas WHERE id=?", (aid,))
    if not area:
        raise HTTPException(404, t("err.plan.not_found"))
    stmts = []
    if p.tables and area.get("kind") == "ticket":        # eigener Plan fürs Ticketing: nur Plätze, keine Tische
        raise HTTPException(422, t("err.plan.tables_kind"))
    if p.seats is not None:
        if area.get("kind") != "ticket":
            raise HTTPException(422, t("err.plan.seats_kind"))
        labels = [" ".join(x.label.split()) for x in p.seats]
        if any(not x for x in labels):
            raise HTTPException(422, t("err.plan.seat_label"))
        folded = [nocase(x) for x in labels]          # wie COLLATE NOCASE in ticket_seats
        dup = {x for x in folded if folded.count(x) > 1}
        if dup:
            raise HTTPException(422, t("err.plan.seat_dup", seats=", ".join(sorted(dup))[:80]))
        _taken(store, aid, labels)
        stmts.append(("DELETE FROM ticket_plan_seats WHERE area_id=?", (aid,)))
        stmts += [("INSERT INTO ticket_plan_seats(area_id, label, px, py, pw, ph, rot, shape) VALUES (?,?,?,?,?,?,?,?)",
                   (aid, lab, x.x, x.y, x.w, x.h, _rot(x.rot), x.shape)) for x, lab in zip(p.seats, labels)]
    if p.tables or p.remove:
        _tables_leaving(store, aid, p)
    sets, args = [], []
    if p.name is not None:
        name = " ".join(p.name.split())
        if not name:
            raise HTTPException(422, t("err.plan.name"))
        sets.append("name=?"), args.append(name)
    for col in ("sort", "opacity", "ratio"):
        if getattr(p, col) is not None:
            sets.append(f"{col}=?"), args.append(getattr(p, col))
    if p.labels is not None:
        sets.append("labels=?")
        args.append(json.dumps([{"t": " ".join(x.t.split()), "x": x.x, "y": x.y, "w": x.w, "h": x.h,
                                 **({"r": _rot(x.r)} if _rot(x.r) else {})} for x in p.labels], ensure_ascii=False))
    if sets:
        stmts.append((f"UPDATE plan_areas SET {', '.join(sets)} WHERE id=?", (*args, aid)))
    for x in p.tables or []:
        stmts.append(("UPDATE tables SET area_id=?, px=?, py=?, pw=?, ph=?, rot=?, shape=? WHERE id=?",
                      (aid, x.x, x.y, x.w, x.h, _rot(x.rot), x.shape, x.id)))
    for tid in p.remove or []:
        stmts.append(("UPDATE tables SET area_id=NULL, px=NULL, py=NULL, pw=NULL, ph=NULL, rot=0 WHERE id=? AND area_id=?",
                      (tid, aid)))
    if stmts:
        store.batch(stmts, transaction=True)


@admin_router.put("/areas/{aid}")
async def put_area(aid: int, p: AreaPut):
    await db(save_area, rt.store, aid, p)
    return await db(load, rt.store)


@admin_router.delete("/areas/{aid}")
async def delete_area(aid: int):
    """Bereich weg: seine Tische bleiben (nur nicht mehr im Plan), der Grundriss wird gelöscht. Nicht, solange eine
    kommende Vorstellung mit diesem Plan reservierte oder verkaufte Plätze hat (R68)."""
    await db(_taken, rt.store, aid)
    await db(rt.store.batch, [
        ("UPDATE tables SET area_id=NULL, px=NULL, py=NULL, pw=NULL, ph=NULL, rot=0 WHERE area_id=?", (aid,)),
        ("DELETE FROM ticket_plan_seats WHERE area_id=?", (aid,)),
        ("UPDATE ticket_shows SET area_id=NULL WHERE area_id=?", (aid,)),
        ("DELETE FROM plan_areas WHERE id=?", (aid,)), DROP_UNUSED_IMAGES], transaction=True)
    return await db(load, rt.store)


def image_ratio(b64: str) -> int | None:
    """Höhe des Plans (Breite 1000) nach dem Seitenverhältnis des Bildes."""
    try:
        from PIL import Image
        w, h = Image.open(io.BytesIO(base64.b64decode(b64))).size
    except Exception:  # noqa: BLE001  (ohne Pillow oder unlesbar: Verhältnis bleibt)
        return None
    return max(RATIO_MIN, min(RATIO_MAX, round(WIDTH * h / w))) if w else None


@admin_router.post("/areas/{aid}/image")
async def upload_image(aid: int, file: UploadFile = File(...)):
    if not await db(rt.store.query_one, "SELECT id FROM plan_areas WHERE id=?", (aid,)):
        raise HTTPException(404, t("err.plan.not_found"))
    raw = await file.read(MAX_IMAGE + 1)
    if len(raw) > MAX_IMAGE:
        raise HTTPException(413, t("err.file.too_large"))
    iid, mime, b64 = await asyncio.to_thread(process_image, raw, IMAGE_BOX)
    ratio = await asyncio.to_thread(image_ratio, b64)
    stmts = [("INSERT OR IGNORE INTO images(id,mime,data) VALUES (?,?,?)", (iid, mime, b64)),
             ("UPDATE plan_areas SET image_id=? WHERE id=?", (iid, aid))]
    if ratio:
        stmts.append(("UPDATE plan_areas SET ratio=? WHERE id=?", (ratio, aid)))
    stmts.append(DROP_UNUSED_IMAGES)
    await db(rt.store.batch, stmts, transaction=True)
    return await db(load, rt.store)


@admin_router.delete("/areas/{aid}/image")
async def delete_image(aid: int):
    await db(rt.store.batch, [("UPDATE plan_areas SET image_id=NULL WHERE id=?", (aid,)), DROP_UNUSED_IMAGES],
             transaction=True)
    return await db(load, rt.store)


class StartIn(BaseModel):
    start: str = Field(pattern="^(" + "|".join(STARTS) + ")$")


@admin_router.put("/settings")
async def put_settings(s: StartIn):
    await db(rt.store.execute, "INSERT INTO settings(key, value) VALUES ('plan_start', ?) "
             "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (s.start,))
    return await db(load, rt.store)
