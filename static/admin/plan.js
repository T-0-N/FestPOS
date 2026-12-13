/* FestPOS – Verwaltung › Tische › Tischplan: Bereiche, Grundriss, Tische frei platzieren (ziehen, grösser, drehen),
   Beschriftungen (auch gedreht), Reihe einfügen, Rückgängig und Vorschau fürs Handy. Ohne Bibliothek (strenge CSP),
   Maus und Finger. Hilfslinien beim Ziehen: Kanten und Mitten anderer Tische und der Planmitte rasten ein. Neue Tische
   und Beschriftungen bekommen Form und Grösse der zuletzt bearbeiteten (gemerkt in diesem Browser).
   Koordinaten wie app/plan.py: der Plan ist 1000 breit und area.ratio hoch; Tische x/y = linke obere Ecke.
   Eigene Pläne fürs Ticketing (T69, area.kind = "ticket"): statt Tischen Plätze (Schlüssel «s<Index>», S.seats),
   gespeichert als ganze Liste; Reihe einfügen legt die Plätze direkt an, die Beschriftung lässt sich ändern. */
import { $, api, esc, guard, toast } from "./core.js";

const W = 1000;
const SIZE = { bench: [60, 240], rect: [120, 80], round: [90, 90] };      // neue Tische (Plan-Einheiten)
const BADGE = 40, PHONE = 328;          // Nummer am Handy: Kreis 40 px; Planbreite auf einem 360-px-Handy
const SNAP = 10;
const GUIDE_PX = 7;                       // Hilfslinie rastet ein, wenn eine Kante näher als 7 Bildschirmpixel ist
const LAST_KEY = "festpos.plan.last";
const SHAPE_KEY = { bench: "admin.plan.shape_bench", rect: "admin.plan.shape_rect", round: "admin.plan.shape_round" };

let P = null;                 // Stand vom Server (GET /plan)
let S = null;                 // Editor: { aid, sel:Set, undo:[], redo:[], grid, phone, removed:Set }
let root = null, saveTimer = null, drag = null;
// Beschriftungen vergleichen wie der Server (SQLite COLLATE NOCASE): nur A–Z ohne Unterschied
const nocase = (s) => s.replace(/[A-Z]/g, (c) => c.toLowerCase());

const area = () => P.areas.find((a) => a.id === S.aid);
const isTicket = () => area()?.kind === "ticket";
const placed = () => (isTicket() ? [] : P.tables.filter((x) => x.placed && x.area_id === S.aid));
// Formen im Plan: Tische bzw. Plätze eines eigenen Plans – [Schlüssel, Element]
const shapes = () => (isTicket() ? S.seats.map((x, i) => [keyOf("s", i), x]) : placed().map((x) => [keyOf("t", x.id), x]));
const seatsOf = (aid) => P.seats.filter((x) => x.area_id === aid).map(({ label, x, y, w, h, rot, shape }) => ({ label, x, y, w, h, rot, shape }));
const countOf = (a) => (a.kind === "ticket" ? (a.id === S.aid ? S.seats.length : seatsOf(a.id).length)
  : P.tables.filter((t2) => t2.placed && t2.area_id === a.id).length);
const unplaced = () => P.tables.filter((x) => !x.placed);
const keyOf = (kind, id) => `${kind}${id}`;
const snap = (v) => (S.grid ? Math.round(v / SNAP) * SNAP : Math.round(v));
const rk = (k) => (k[0] === "l" ? "r" : "rot");           // Drehung: Tisch «rot», Beschriftung «r»

// Zuletzt bearbeitete Form und Grösse (Tisch bzw. Beschriftung) – Vorlage für neue
function lastOf(kind) {
  try { return JSON.parse(localStorage.getItem(LAST_KEY) || "{}")[kind] || null; } catch { return null; }
}
function remember(k) {
  const it = itemOf(k);
  if (!it) return;
  const v = k[0] !== "l" ? { shape: it.shape, w: it.w, h: it.h } : { w: it.w, h: it.h, r: it.r || 0 };
  try {
    const all = JSON.parse(localStorage.getItem(LAST_KEY) || "{}");
    all[k[0] === "l" ? "l" : "t"] = v;
    localStorage.setItem(LAST_KEY, JSON.stringify(all));
  } catch { /* privates Fenster: dann Standardgrösse */ }
}
function sizeFor(shape) {
  const l = lastOf("t");
  return l && l.shape === shape && l.w > 0 && l.h > 0 ? [l.w, l.h] : SIZE[shape];
}
const lastShape = () => (SIZE[lastOf("t")?.shape] ? lastOf("t").shape : "rect");

export async function mountPlan(el, word) {
  root = el;
  root.dataset.word = word.many;
  const p = await guard(() => api("GET", "/plan"));
  if (!p) return;
  P = p;
  S = { aid: null, sel: new Set(), undo: [], redo: [], grid: true, phone: false, removed: new Set(), seats: [] };
  pick(P.areas[0]?.id ?? null);
  draw();
}

function pick(aid) {
  S.aid = aid;
  S.sel.clear(); S.undo = []; S.redo = [];
  S.seats = aid ? seatsOf(aid) : [];
}

// ------------------------------------------------------------------ Zeichnen
function draw() {
  const a = area();
  root.innerHTML = `<h3>${th("admin.plan.title")}</h3>
    <p class="hint">${th("admin.plan.intro")}</p>
    <div class="pe-areas">${P.areas.map((x) => `<button class="btn sm${x.id === S.aid ? " on" : ""}${x.kind === "ticket" ? " pe-tk" : ""}" data-area="${x.id}">${esc(areaName(x))}</button>`).join("")}
      <button class="btn sm" data-act="area-add">${th("admin.plan.area_add")}</button>
      ${P.ticketing ? `<button class="btn sm" data-act="area-add-ticket">${th("admin.plan.area_add_ticket")}</button>` : ""}</div>
    ${a ? editorHTML(a) : `<p class="hint">${th("admin.plan.no_area")}</p>`}
    ${startHTML()}`;
  if (a) paint();
}

const areaName = (x) => `${x.kind === "ticket" ? `${t("admin.plan.ticket_prefix")} ` : ""}${x.name} · ${countOf(x)}`;

function editorHTML(a) {
  return `<div class="pe-bar">
      <button class="btn sm" data-act="img-pick">${th(a.image ? "admin.plan.image_replace" : "admin.plan.image_add")}</button>
      <input type="file" id="pe-file" accept="image/png,image/jpeg,image/webp" hidden>
      ${a.image ? `<label class="pe-op">${th("admin.plan.opacity")} <input type="range" id="pe-op" min="10" max="100" step="5" value="${a.opacity}"></label>
        <button class="btn sm" data-act="img-del">${th("admin.plan.image_remove")}</button>` : ""}
      <span class="pe-sep"></span>
      <button class="btn sm${S.grid ? " on" : ""}" data-act="grid" aria-pressed="${S.grid}">${th("admin.plan.grid")}</button>
      <button class="btn sm${S.phone ? " on" : ""}" data-act="phone" aria-pressed="${S.phone}">${th("admin.plan.phone_view")}</button>
      <span class="pe-sep"></span>
      <button class="btn sm" data-act="undo" ${S.undo.length ? "" : "disabled"}>${th("admin.plan.undo")}</button>
      <button class="btn sm" data-act="redo" ${S.redo.length ? "" : "disabled"} aria-label="${th("admin.plan.redo")}">↷</button>
      <span class="pe-state" id="pe-state"></span>
    </div>
    <div class="pe">
      <div class="pe-left">
        <div class="pe-cv${S.phone ? " phone" : ""}${S.grid ? " grid" : ""}" id="pe-cv" tabindex="0" style="aspect-ratio:${W} / ${a.ratio};--op:${a.opacity / 100}"
          aria-label="${th("admin.plan.canvas", { name: a.name })}">
          ${a.image ? `<img src="${esc(a.image)}" alt="" draggable="false">` : ""}<div id="pe-items"></div><div class="pe-lasso" id="pe-lasso" hidden></div>
        </div>
        <p class="hint">${th("admin.plan.how")}</p>
      </div>
      <div class="pe-side" id="pe-side"></div>
    </div>`;
}

function startHTML() {
  const opts = [["plan", "admin.plan.start_plan", "admin.plan.start_plan_hint"], ["number", "admin.plan.start_number", "admin.plan.start_number_hint"],
    ["off", "admin.plan.start_off", "admin.plan.start_off_hint"]];
  return `<div class="pe-start"><h4>${th("admin.plan.start_title")}</h4>
    ${opts.map(([v, l, h]) => `<label class="check"><input type="radio" name="pe-start" value="${v}" ${P.start === v ? "checked" : ""}> <b>${th(l)}</b>&nbsp;– ${th(h)}</label>`).join("")}</div>`;
}

// Tische und Beschriftungen in % der Planfläche (so passt es zu jeder Breite des Editors)
function paint() {
  const a = area(), items = $("#pe-items", root);
  if (!items) return;
  const pct = (v, total) => `${(v / total) * 100}%`;
  const one = S.sel.size === 1;
  const lab = a.labels.map((l, i) => {
    const k = keyOf("l", i), sel = S.sel.has(k);
    return `<div class="pe-l${sel ? " sel" : ""}" data-k="${k}" style="left:${pct(l.x, W)};top:${pct(l.y, a.ratio)};width:${pct(l.w, W)};height:${pct(l.h, a.ratio)}${l.r ? `;transform:rotate(${l.r}deg)` : ""}">
      <span>${esc(l.t)}</span>${sel && one ? `<i class="hd" data-h="se"></i><i class="rt" data-h="rot"></i>` : ""}</div>`;
  });
  const tbl = shapes().map(([k, x]) => {
    const sel = S.sel.has(k);
    // T75: der ganze Tisch dreht (Anfasser an den gedrehten Ecken), nur die Nummer bleibt gerade
    return `<div class="pe-t ${x.shape}${sel ? " sel" : ""}" data-k="${k}" style="left:${pct(x.x, W)};top:${pct(x.y, a.ratio)};width:${pct(x.w, W)};height:${pct(x.h, a.ratio)}${x.rot ? `;transform:rotate(${x.rot}deg)` : ""}">
      <i class="sh"></i><b${x.rot ? ` style="transform:rotate(${-x.rot}deg)"` : ""}>${esc(x.label)}</b>
      ${sel && one ? `<i class="hd" data-h="se"></i><i class="rt" data-h="rot"></i>` : ""}</div>`;
  });
  const gd = (S.guides || []).map((g) => (g.v ? `<i class="pe-guide v" style="left:${pct(g.at, W)}"></i>` : `<i class="pe-guide h" style="top:${pct(g.at, a.ratio)}"></i>`));
  items.innerHTML = lab.join("") + tbl.join("") + gd.join("");
  root.querySelectorAll(".pe-areas [data-area]").forEach((b) => {
    const x = P.areas.find((ar) => ar.id === +b.dataset.area);
    if (x) b.textContent = areaName(x);
  });
  // Handy-Ansicht: Nummern so gross wie am Handy (360 px) – zeigt, wo es eng wird
  const cv = $("#pe-cv", root);
  cv.style.setProperty("--badge", `${(BADGE / PHONE) * cv.clientWidth}px`);
  side();
}

function side() {
  const el = $("#pe-side", root);
  if (!el) return;
  const sel = [...S.sel];
  const tables = sel.filter((k) => k[0] !== "l").map(itemOf).filter(Boolean);
  const labels = sel.filter((k) => k[0] === "l").map((k) => area().labels[+k.slice(1)]).filter(Boolean);
  let box = "";
  if (tables.length === 1 && !labels.length) {
    const x = tables[0];
    box = `<div class="pe-box"><h4>${th(isTicket() ? "admin.plan.seat" : "admin.plan.table", { label: x.label })}</h4>
      ${isTicket() ? `<div class="pe-row"><label>${th("admin.plan.seat_label")} <input class="in" id="pe-sl" maxlength="20" value="${esc(x.label)}"></label></div>` : ""}
      <div class="pe-row"><span>${th("admin.plan.shape")}</span><div class="pe-sg">${["bench", "rect", "round"].map((s) =>
        `<button data-shape="${s}" aria-pressed="${x.shape === s}">${th(SHAPE_KEY[s])}</button>`).join("")}</div></div>
      <div class="pe-row"><span>${th("admin.plan.size")}</span>
        <label>${th("admin.plan.width")} <input type="number" class="in" id="pe-w" min="10" max="1000" value="${x.w}"></label>
        <label>${th("admin.plan.height")} <input type="number" class="in" id="pe-h" min="10" max="4000" value="${x.h}"></label></div>
      <div class="pe-row"><span>${th("admin.plan.rotate")}</span><div class="pe-sg">${[0, 30, 45, 90, -45].map((r) =>
        `<button data-rot="${r}" aria-pressed="${x.rot === r}">${r}°</button>`).join("")}</div>
        <input type="number" class="in" id="pe-r" min="-180" max="180" value="${x.rot}" aria-label="${th("admin.plan.rotate")}"></div>
      <div class="pe-row"><button class="btn sm" data-act="remove">${th("admin.plan.remove")}</button></div></div>`;
  } else if (labels.length === 1 && !tables.length) {
    const l = labels[0];
    box = `<div class="pe-box"><h4>${th("admin.plan.label")}</h4>
      <div class="pe-row"><label>${th("admin.plan.label_text")} <input class="in" id="pe-lt" maxlength="30" value="${esc(l.t)}"></label></div>
      <div class="pe-row"><span>${th("admin.plan.label_rotate")}</span><div class="pe-sg">${[0, 90, -90, 45, -45].map((r) =>
        `<button data-rot="${r}" aria-pressed="${(l.r || 0) === r}">${r}°</button>`).join("")}</div>
        <input type="number" class="in" id="pe-r" min="-180" max="180" value="${l.r || 0}" aria-label="${th("admin.plan.label_rotate")}"></div>
      <div class="pe-row"><button class="btn sm danger" data-act="remove">${th("admin.plan.label_delete")}</button></div></div>`;
  } else if (sel.length > 1) {
    box = `<div class="pe-box"><h4>${th("admin.plan.selected", { count: sel.length })}</h4>
      <div class="pe-row"><span>${th("admin.plan.align")}</span>
        <button class="btn sm" data-align="left">${th("admin.plan.align_left")}</button>
        <button class="btn sm" data-align="top">${th("admin.plan.align_top")}</button>
        <button class="btn sm" data-align="hspace">${th("admin.plan.align_hspace")}</button>
        <button class="btn sm" data-align="vspace">${th("admin.plan.align_vspace")}</button></div>
      <div class="pe-row"><button class="btn sm" data-act="remove">${th("admin.plan.remove")}</button></div></div>`;
  }
  const free = isTicket() ? [] : unplaced();
  // Prüfung «zu nah»: nicht bei jeder Bewegung beim Ziehen, erst danach wieder (onUp zeichnet immer neu). Für die
  // Anzahl nur die betroffenen Beschriftungen (keine Liste aller Paare), aufgezählt höchstens 6 Paare.
  if (!drag || !S.crowd) { const near = new Set(); crowded(1, Infinity, near); S.crowd = [near, crowded(2, 6)]; }
  const [near, bad] = S.crowd;
  el.innerHTML = `${box}
    <div class="pe-box"><h4>${th("admin.plan.add_title")}</h4>
      ${isTicket() ? `<p class="hint" style="margin:0 0 6px">${th("admin.plan.seats_hint")}</p>` : `<div class="pe-row"><span>${th("admin.plan.unplaced")}</span>`}${isTicket() ? "" : `${free.length
        ? `<div class="chips pe-free">${free.map((x) => `<button class="btn sm" data-place="${x.id}">${esc(x.label)}</button>`).join("")}</div>`
        : `<span class="hint" style="margin:0">${th("admin.plan.unplaced_none")}</span>`}</div>`}
      ${free.length > 1 && !isTicket() ? `<div class="pe-row"><span></span><button class="btn sm" data-act="place-all">${th("admin.plan.place_all", { count: free.length })}</button></div>` : ""}
      <form class="pe-row" id="pe-rowform"><span>${th("admin.plan.row")}</span>
        <label>${th("admin.plan.row_count")} <input type="number" class="in" name="n" min="1" max="30" value="5"></label>
        <label>${th("admin.plan.row_from")} <input class="in" name="from" maxlength="12" value="${esc(nextNumber())}" style="width:70px"></label>
        <select class="in" name="dir"><option value="h">${th("admin.plan.row_h")}</option><option value="v">${th("admin.plan.row_v")}</option></select>
        <select class="in" name="shape">${["rect", "bench", "round"].map((s) => `<option value="${s}"${s === lastShape() ? " selected" : ""}>${th(SHAPE_KEY[s])}</option>`).join("")}</select>
        <button class="btn sm">${th("admin.plan.row_add")}</button></form>
      <div class="pe-row"><span>${th("admin.plan.labels")}</span><button class="btn sm" data-act="label-add">${th("admin.plan.label_add")}</button></div>
    </div>
    <div class="pe-box"><h4>${th("admin.plan.check_title")}</h4>
      <p class="hint" style="margin:0 0 6px">${th(!shapes().length ? "admin.plan.check_empty" : near.size ? "admin.plan.check_near" : "admin.plan.check_ok",
        { count: near.size })}</p>
      ${bad.length ? `<ul class="pe-warn">${bad.map((w) => `<li>${th("admin.plan.check_close", { a: w[0], b: w[1] })}</li>`).join("")}</ul>
        <p class="hint" style="margin:0">${th("admin.plan.check_close_hint")}</p>` : ""}
    </div>
    <div class="pe-box"><h4>${th("admin.plan.area_title", { name: area().name })}</h4>
      <div class="pe-row"><label>${th("admin.plan.area_name")} <input class="in" id="pe-an" maxlength="40" value="${esc(area().name)}"></label>
        <button class="btn sm danger" data-act="area-del">${th("admin.plan.area_delete")}</button></div></div>`;
}

// Nummern, die am Handy (360 px) übereinander lägen: Mittelpunkte näher als ein Kreis. zoom 1 = ganzer Plan,
// 2 = doppelt gezoomt (geht mit zwei Fingern oder Doppeltipp). Liefert die Paare.
// max: höchstens so viele Paare (für die Liste); ohne: alle (für die Anzahl betroffener Nummern).
// Raster in Zellen von Badge-Grösse: nur Nachbarzellen vergleichen statt alle Paare.
// Plätze/Tische, deren Mitte am Handheld (Breite PHONE, Zoom) näher als ein Antipp-Feld ist: Raster, nur Nachbarzellen.
// labels gesetzt: nur die betroffenen Beschriftungen sammeln (ohne Paare); sonst höchstens max Paare.
function crowded(zoom = 1, max = Infinity, labels = null) {
  const px = (PHONE * zoom) / W, out = [], lim = BADGE + 2, grid = new Map();
  const pts = shapes().map(([, x]) => ({ l: x.label, cx: (x.x + x.w / 2) * px, cy: (x.y + x.h / 2) * px }));
  pts.forEach((p, i) => {
    const gx = Math.floor(p.cx / lim), gy = Math.floor(p.cy / lim);
    for (let ox = -1; ox <= 1; ox++) {
      for (let oy = -1; oy <= 1; oy++) {
        for (const j of grid.get(`${gx + ox}:${gy + oy}`) || []) {
          if (out.length >= max) return;
          if (Math.abs(pts[j].cx - p.cx) >= lim || Math.abs(pts[j].cy - p.cy) >= lim) continue;
          if (labels) { labels.add(pts[j].l); labels.add(p.l); } else out.push([pts[j].l, p.l]);
        }
      }
    }
    const k = `${gx}:${gy}`;
    grid.set(k, [...(grid.get(k) || []), i]);
  });
  return out;
}

function nextNumber() {
  if (isTicket()) {                                      // eigener Plan: nächste Nummer in der Reihe der letzten Platzes
    const m = (S.seats.at(-1)?.label || "A0").match(/^(.*?)(\d+)$/);
    return m ? `${m[1]}${+m[2] + 1}` : "A1";
  }
  const nums = P.tables.map((x) => x.label).filter((l) => /^\d+$/.test(l)).map(Number);
  return String(nums.length ? Math.max(...nums) + 1 : 1);
}

// ------------------------------------------------------------------ Ändern, Rückgängig, Speichern
const snapshot = () => JSON.stringify({ t: P.tables.map(({ id, x, y, w, h, rot, shape, placed, area_id }) => ({ id, x, y, w, h, rot, shape, placed, area_id })),
  l: area().labels, removed: [...S.removed], s: S.seats });
function restore(json) {
  const s = JSON.parse(json);
  s.t.forEach((v) => { const x = P.tables.find((t) => t.id === v.id); if (x) Object.assign(x, v); });
  area().labels = s.l;
  S.removed = new Set(s.removed);
  S.seats = s.s || [];
}
function change(fn, { now = false } = {}) {
  S.undo.push(snapshot());
  if (S.undo.length > 100) S.undo.shift();
  S.redo = [];
  fn();
  if (S.sel.size === 1) remember([...S.sel][0]);
  paint();
  barState();
  save(now);
}
function barState() {
  const u = root.querySelector('[data-act="undo"]'), r = root.querySelector('[data-act="redo"]');
  if (u) u.disabled = !S.undo.length;
  if (r) r.disabled = !S.redo.length;
}
function save(now = false) {
  clearTimeout(saveTimer);
  const st = $("#pe-state", root);
  if (st) { st.textContent = t("admin.plan.saving"); st.className = "pe-state"; }
  saveTimer = setTimeout(() => { saveTimer = null; flush(); }, now ? 0 : 500);
}
// Immer nur ein Speichern unterwegs: das nächste wartet und schickt dann den aktuellen Stand (sonst könnte ein
// älterer Stand nach einem neueren ankommen und bleiben)
let saving = Promise.resolve(true);
function flush() {
  saving = saving.then(put, put);
  return saving;
}
async function put() {
  const a = area();
  if (!a) return true;
  const body = a.kind === "ticket" ? { labels: a.labels, seats: S.seats }
    : { labels: a.labels, tables: placed().map(({ id, x, y, w, h, rot, shape }) => ({ id, x, y, w, h, rot, shape })), remove: [...S.removed] };
  const p = await guard(() => api("PUT", `/plan/areas/${a.id}`, body));
  const st = $("#pe-state", root);
  if (!p) { if (st) { st.textContent = t("admin.plan.save_failed"); st.className = "pe-state bad"; } return false; }
  S.removed.clear();
  P.seats = p.seats;
  if (st) { st.textContent = t("admin.plan.saved"); st.className = "pe-state ok"; }
  return true;
}

// freie Stelle für neue Tische: Mitte, dann versetzt
function freeSpot(w, h, n = 0) {
  const a = area();
  const cx = W / 2 - w / 2 + ((n % 6) - 2.5) * 40, cy = a.ratio / 2 - h / 2 + Math.floor(n / 6) * 40;
  return [snap(Math.max(0, Math.min(W - w, cx))), snap(Math.max(0, Math.min(a.ratio - h, cy)))];
}
function place(x, n = 0, shape = lastShape()) {
  const [w, h] = sizeFor(shape);
  const [px, py] = freeSpot(w, h, n);
  Object.assign(x, { placed: true, area_id: S.aid, x: px, y: py, w, h, rot: 0, shape });
  S.removed.delete(x.id);
}

// ------------------------------------------------------------------ Ziehen, Grösse, Drehen, Rahmen
function toPlan(e) {
  const r = $("#pe-cv", root).getBoundingClientRect(), a = area();
  return [((e.clientX - r.left) / r.width) * W, ((e.clientY - r.top) / r.height) * a.ratio];
}
function itemOf(k) {
  if (k[0] === "s") return S.seats[+k.slice(1)];
  return k[0] === "t" ? P.tables.find((x) => keyOf("t", x.id) === k) : area().labels[+k.slice(1)];
}

function onDown(e) {
  if (e.button > 0) return;
  const cv = $("#pe-cv", root);
  if (!cv?.contains(e.target)) return;
  cv.focus({ preventScroll: true });
  const [px, py] = toPlan(e);
  const hit = e.target.closest("[data-k]"), handle = e.target.closest("[data-h]");
  e.preventDefault();
  cv.setPointerCapture?.(e.pointerId);
  if (handle && hit) {
    const it = itemOf(hit.dataset.k);
    drag = { mode: handle.dataset.h, k: hit.dataset.k, start: [px, py], orig: { ...it }, before: snapshot(), moved: false };
    return;
  }
  if (hit) {
    const k = hit.dataset.k;
    if (e.shiftKey || e.ctrlKey || e.metaKey) { S.sel.has(k) ? S.sel.delete(k) : S.sel.add(k); paint(); return; }
    if (!S.sel.has(k)) { S.sel = new Set([k]); paint(); }
    drag = { mode: "move", start: [px, py], orig: [...S.sel].map((key) => [key, { ...itemOf(key) }]), before: snapshot(), moved: false };
    return;
  }
  if (!e.shiftKey) S.sel.clear();
  drag = { mode: "lasso", start: [px, py] };
  paint();
}

function onMove(e) {
  if (!drag) return;
  const [px, py] = toPlan(e), a = area();
  const dx = px - drag.start[0], dy = py - drag.start[1];
  if (!drag.moved && Math.hypot(dx, dy) < 3) return;
  drag.moved = true;
  if (drag.mode === "move") {
    const g = guides(dx, dy);
    S.guides = [g.x && { v: true, at: g.x.at }, g.y && { v: false, at: g.y.at }].filter(Boolean);
    for (const [k, o] of drag.orig) {
      const it = itemOf(k);
      const nx = Math.max(-o.w / 2, Math.min(W - o.w / 2, o.x + dx + (g.x?.d || 0)));
      const ny = Math.max(-o.h / 2, Math.min(a.ratio - o.h / 2, o.y + dy + (g.y?.d || 0)));
      it.x = g.x ? Math.round(nx) : snap(nx);                // an der Hilfslinie genau, sonst am Raster
      it.y = g.y ? Math.round(ny) : snap(ny);
    }
  } else if (drag.mode === "se") {
    const it = itemOf(drag.k), o = drag.orig, rad = ((o[rk(drag.k)] || 0) * Math.PI) / 180;
    const lx = dx * Math.cos(rad) + dy * Math.sin(rad), ly = -dx * Math.sin(rad) + dy * Math.cos(rad);   // in Tischrichtung
    it.w = Math.max(20, snap(o.w + lx));
    it.h = Math.max(20, snap(o.h + ly));
    if (it.shape === "round") it.h = it.w;
    // T75: gedreht wird um die Mitte – damit die gegenüberliegende Ecke stehen bleibt, wandert die Mitte um die halbe
    // Grössenänderung in Tischrichtung mit
    const gw = (it.w - o.w) / 2, gh = (it.h - o.h) / 2;
    it.x = Math.round(o.x + o.w / 2 + gw * Math.cos(rad) - gh * Math.sin(rad) - it.w / 2);
    it.y = Math.round(o.y + o.h / 2 + gw * Math.sin(rad) + gh * Math.cos(rad) - it.h / 2);
  } else if (drag.mode === "rot") {
    const it = itemOf(drag.k), o = drag.orig;
    const cx = o.x + o.w / 2, cy = o.y + o.h / 2;
    let deg = (Math.atan2(px - cx, -(py - cy)) * 180) / Math.PI;
    deg = e.shiftKey ? Math.round(deg) : Math.round(deg / 15) * 15;
    it[rk(drag.k)] = deg > 180 ? deg - 360 : deg;
  } else if (drag.mode === "lasso") {
    const box = $("#pe-lasso", root), x0 = Math.min(px, drag.start[0]), y0 = Math.min(py, drag.start[1]);
    const x1 = Math.max(px, drag.start[0]), y1 = Math.max(py, drag.start[1]);
    Object.assign(box.style, { left: `${(x0 / W) * 100}%`, top: `${(y0 / a.ratio) * 100}%`, width: `${((x1 - x0) / W) * 100}%`, height: `${((y1 - y0) / a.ratio) * 100}%` });
    box.hidden = false;
    drag.box = [x0, y0, x1, y1];
    return;
  }
  paint();
}

function onUp() {
  if (!drag) return;
  const d = drag;
  drag = null;
  if (d.mode === "lasso") {
    $("#pe-lasso", root).hidden = true;
    if (d.box) {
      const [x0, y0, x1, y1] = d.box, inside = (it) => { const cx = it.x + it.w / 2, cy = it.y + it.h / 2; return cx >= x0 && cx <= x1 && cy >= y0 && cy <= y1; };
      shapes().forEach(([k, x]) => { if (inside(x)) S.sel.add(k); });
      area().labels.forEach((l, i) => { if (inside(l)) S.sel.add(keyOf("l", i)); });
      paint();
    }
    return;
  }
  if (S.guides?.length || d.moved) { S.guides = []; paint(); }   // auch ohne Hilfslinie: «zu nah» neu prüfen
  if (!d.moved) return;
  if (S.sel.size === 1) remember([...S.sel][0]);
  S.undo.push(d.before);
  S.redo = [];
  barState();
  save();
}

// Hilfslinien: linke Kante, Mitte und rechte Kante (bzw. oben, Mitte, unten) der gezogenen Auswahl gegen die anderen
// Tische und Beschriftungen und die Planmitte. Liefert pro Richtung die nächste Linie {d: Korrektur, at: Lage}.
function guides(dx, dy) {
  const cv = $("#pe-cv", root), a = area();
  const tol = (GUIDE_PX * W) / Math.max(1, cv.clientWidth);
  const moved = drag.orig.map(([, o]) => o);
  const x0 = Math.min(...moved.map((o) => o.x)) + dx, x1 = Math.max(...moved.map((o) => o.x + o.w)) + dx;
  const y0 = Math.min(...moved.map((o) => o.y)) + dy, y1 = Math.max(...moved.map((o) => o.y + o.h)) + dy;
  const others = [...shapes(), ...a.labels.map((l, i) => [keyOf("l", i), l])]
    .filter(([k]) => !S.sel.has(k)).map(([, it]) => it);
  const best = (mine, lines) => {
    let b = null;
    for (const at of lines) for (const m of mine) {
      const d = at - m;
      if (Math.abs(d) <= tol && (!b || Math.abs(d) < Math.abs(b.d))) b = { d, at };
    }
    return b;
  };
  return {
    x: best([x0, (x0 + x1) / 2, x1], [W / 2, ...others.flatMap((o) => [o.x, o.x + o.w / 2, o.x + o.w])]),
    y: best([y0, (y0 + y1) / 2, y1], [a.ratio / 2, ...others.flatMap((o) => [o.y, o.y + o.h / 2, o.y + o.h])]),
  };
}

function onKey(e) {
  if (e.target.closest("input, select, textarea")) return;
  const z = (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z";
  if (z) { e.preventDefault(); e.shiftKey ? redo() : undo(); return; }
  if (!S.sel.size) return;
  const step = e.shiftKey ? 10 : 2, mv = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
  if (mv) {
    e.preventDefault();
    change(() => [...S.sel].forEach((k) => { const it = itemOf(k); it.x += mv[0]; it.y += mv[1]; }));
  } else if (e.key === "Delete" || e.key === "Backspace") {
    e.preventDefault();
    removeSelected();
  } else if (e.key === "Escape") {
    S.sel.clear(); paint();
  }
}

function undo() {
  if (!S.undo.length) return;
  S.redo.push(snapshot());
  restore(S.undo.pop());
  S.sel.clear();
  paint(); barState(); save();
}
function redo() {
  if (!S.redo.length) return;
  S.undo.push(snapshot());
  restore(S.redo.pop());
  S.sel.clear();
  paint(); barState(); save();
}

function removeSelected() {
  const keys = [...S.sel];
  change(() => {
    const labelIdx = keys.filter((k) => k[0] === "l").map((k) => +k.slice(1)).sort((a, b) => b - a);
    labelIdx.forEach((i) => area().labels.splice(i, 1));
    keys.filter((k) => k[0] === "s").map((k) => +k.slice(1)).sort((a, b) => b - a).forEach((i) => S.seats.splice(i, 1));
    keys.filter((k) => k[0] === "t").forEach((k) => {
      const x = itemOf(k);
      if (x) { Object.assign(x, { placed: false, area_id: null }); S.removed.add(x.id); }
    });
    S.sel.clear();
  });
}

function align(how) {
  const its = [...S.sel].map(itemOf).filter(Boolean);
  if (its.length < 2) return;
  change(() => {
    if (how === "left") { const v = Math.min(...its.map((i) => i.x)); its.forEach((i) => { i.x = v; }); }
    if (how === "top") { const v = Math.min(...its.map((i) => i.y)); its.forEach((i) => { i.y = v; }); }
    if (how === "hspace" || how === "vspace") {
      const k = how === "hspace" ? "x" : "y", s = how === "hspace" ? "w" : "h";
      const sorted = [...its].sort((a, b) => a[k] - b[k]);
      const first = sorted[0][k], lastEnd = sorted.at(-1)[k] + sorted.at(-1)[s];
      const total = sorted.reduce((n, i) => n + i[s], 0), gap = (lastEnd - first - total) / (sorted.length - 1);
      let pos = first;
      sorted.forEach((i) => { i[k] = Math.round(pos); pos += i[s] + gap; });
    }
  });
}

// ------------------------------------------------------------------ Reihe einfügen (legt fehlende Tische an)
async function addRow(f) {
  const n = Math.max(1, Math.min(30, +f.n.value || 1)), from = f.from.value.trim(), shape = f.shape.value, dir = f.dir.value;
  const m = from.match(/^(.*?)(\d+)$/);
  if (!m) { toast(t("admin.plan.row_bad"), true); return; }
  const labels = Array.from({ length: n }, (_, i) => `${m[1]}${+m[2] + i}`);
  if (isTicket()) { seatRow(labels, shape, dir); return; }
  const missing = labels.filter((l) => !P.tables.some((x) => nocase(x.label) === nocase(l)));
  if (missing.length && !(await guard(() => api("POST", "/tables", { labels: missing })))) return;
  const fresh = await guard(() => api("GET", "/plan"));
  if (!fresh) return;
  P.tables = fresh.tables.map((x) => ({ ...x, ...(P.tables.find((o) => o.id === x.id) || {}) }));   // ungespeicherte Lage behalten
  const [w, h] = sizeFor(shape), gap = shape === "bench" ? 70 : 30, a = area();   // Festbänke: Platz für die Bänke
  const span = n * (dir === "h" ? w : h) + (n - 1) * gap;
  let x0 = dir === "h" ? (W - span) / 2 : W / 2 - w / 2, y0 = dir === "h" ? a.ratio / 2 - h / 2 : (a.ratio - span) / 2;
  x0 = Math.max(0, x0); y0 = Math.max(0, y0);
  change(() => {
    S.sel.clear();
    labels.forEach((l, i) => {
      const x = P.tables.find((t2) => nocase(t2.label) === nocase(l));
      if (!x) return;
      Object.assign(x, { placed: true, area_id: S.aid, w, h, rot: 0, shape,
        x: snap(dir === "h" ? x0 + i * (w + gap) : x0), y: snap(dir === "h" ? y0 : y0 + i * (h + gap)) });
      S.removed.delete(x.id);
      S.sel.add(keyOf("t", x.id));
    });
  }, { now: true });
  toast(t("admin.plan.row_done", { count: n }));
}

// Eigener Plan (T69): Plätze direkt anlegen; schon vorhandene Beschriftungen werden übersprungen
function seatRow(labels, shape, dir) {
  const have = new Set(S.seats.map((x) => nocase(x.label)));
  const fresh = labels.filter((l) => !have.has(nocase(l)));
  if (!fresh.length) { toast(t("admin.plan.seat_exists"), true); return; }
  const [w, h] = sizeFor(shape), gap = Math.round((dir === "h" ? w : h) / 6), a = area(), n = fresh.length;
  // passt die Reihe nicht in den Plan, geht sie auf der nächsten Linie weiter (jede Linie in der Mitte)
  const along = dir === "h" ? w : h, across = dir === "h" ? h : w, room = dir === "h" ? W : a.ratio;
  const per = Math.max(1, Math.floor((room + gap) / (along + gap))), lines = Math.ceil(n / per);
  const cross0 = Math.max(0, ((dir === "h" ? a.ratio : W) - (lines * across + (lines - 1) * gap)) / 2);
  const pos = fresh.map((l, i) => {
    const line = Math.floor(i / per), cnt = Math.min(per, n - line * per);
    const a0 = Math.max(0, (room - (cnt * along + (cnt - 1) * gap)) / 2) + (i % per) * (along + gap);
    const c0 = cross0 + line * (across + gap);
    return dir === "h" ? [snap(a0), snap(c0)] : [snap(c0), snap(a0)];
  });
  if (pos.some(([x, y]) => x + w > 2 * W || y + h > 2 * a.ratio)) { toast(t("admin.plan.row_too_long"), true); return; }
  change(() => {
    S.sel.clear();
    fresh.forEach((l, i) => {
      S.seats.push({ label: l, w, h, rot: 0, shape, x: pos[i][0], y: pos[i][1] });
      S.sel.add(keyOf("s", S.seats.length - 1));
    });
  }, { now: true });
  toast(t("admin.plan.row_done", { count: n }));
}

// ------------------------------------------------------------------ Ereignisse
function bind() {
  root.addEventListener("pointerdown", onDown);
  root.addEventListener("pointermove", onMove);
  root.addEventListener("pointerup", onUp);
  root.addEventListener("pointercancel", onUp);
  root.addEventListener("keydown", onKey);
  root.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b || !root.contains(b)) return;
    if (b.dataset.area) { if (await flushNow()) { pick(+b.dataset.area); draw(); } return; }
    if (b.dataset.place) { const x = P.tables.find((t2) => t2.id === +b.dataset.place); change(() => { place(x, placed().length); S.sel = new Set([keyOf("t", x.id)]); }); return; }
    if (b.dataset.shape) {
      const x = itemOf([...S.sel][0]);
      change(() => { const [w, h] = sizeFor(b.dataset.shape); Object.assign(x, { shape: b.dataset.shape, w, h }); });
      return;
    }
    if (b.dataset.rot !== undefined) { const k = [...S.sel][0]; change(() => { itemOf(k)[rk(k)] = +b.dataset.rot; }); return; }
    if (b.dataset.align) { align(b.dataset.align); return; }
    switch (b.dataset.act) {
      case "area-add": case "area-add-ticket": {
        const ticket = b.dataset.act === "area-add-ticket";
        const name = prompt(t(ticket ? "admin.plan.area_prompt_ticket" : "admin.plan.area_prompt"));
        if (!name?.trim() || !(await flushNow())) return;
        const before = new Set(P.areas.map((x) => x.id));
        const p = await guard(() => api("POST", "/plan/areas", { name, kind: ticket ? "ticket" : "table" }));
        if (p) { P = p; pick(P.areas.find((x) => !before.has(x.id))?.id ?? P.areas.at(-1).id); draw(); }
        return;
      }
      case "area-del": {
        if (!confirm(t("admin.plan.area_delete_confirm", { name: area().name }))) return;
        const p = await guard(() => api("DELETE", `/plan/areas/${S.aid}`));
        if (p) { P = p; pick(P.areas[0]?.id ?? null); draw(); }
        return;
      }
      case "img-pick": $("#pe-file", root).click(); return;
      case "img-del": {
        if (!confirm(t("admin.plan.image_remove_confirm"))) return;
        await flushNow();
        const p = await guard(() => api("DELETE", `/plan/areas/${S.aid}/image`));
        if (p) { P = p; draw(); }
        return;
      }
      case "grid": S.grid = !S.grid; draw(); return;
      case "phone": S.phone = !S.phone; draw(); return;
      case "undo": undo(); return;
      case "redo": redo(); return;
      case "remove": removeSelected(); return;
      case "place-all": change(() => { const base = placed().length; unplaced().forEach((x, i) => place(x, base + i)); }); return;
      case "label-add": {
        const a = area();
        const l = lastOf("l"), w = l?.w > 0 ? l.w : 300, h = l?.h > 0 ? l.h : 80;
        change(() => { a.labels.push({ t: t("admin.plan.label_new"), x: snap(W / 2 - w / 2), y: snap(a.ratio / 2 - h / 2), w, h, ...(l?.r ? { r: l.r } : {}) }); S.sel = new Set([keyOf("l", a.labels.length - 1)]); });
        return;
      }
      default:
    }
  });
  root.addEventListener("change", async (e) => {
    const el = e.target;
    if (el.id === "pe-file" && el.files[0]) {
      await flushNow();
      const fd = new FormData(); fd.append("file", el.files[0]);
      const p = await guard(() => api("POST", `/plan/areas/${S.aid}/image`, fd), t("admin.plan.image_saved"));
      if (p) { P = p; draw(); }
      return;
    }
    if (el.name === "pe-start") { const p = await guard(() => api("PUT", "/plan/settings", { start: el.value }), t("admin.common.saved")); if (p) P.start = p.start; return; }
    if (el.id === "pe-op") {
      const v = +el.value;
      const p = await guard(() => api("PUT", `/plan/areas/${S.aid}`, { opacity: v }));
      if (p) { area().opacity = v; $("#pe-cv", root).style.setProperty("--op", v / 100); }
      return;
    }
    if (el.id === "pe-an") {
      const name = el.value.trim();
      if (!name || name === area().name) return;
      const p = await guard(() => api("PUT", `/plan/areas/${S.aid}`, { name }), t("admin.common.saved"));
      if (p) { area().name = name; draw(); }
      return;
    }
    const it = S.sel.size === 1 ? itemOf([...S.sel][0]) : null;
    if (!it) return;
    if (el.id === "pe-w" || el.id === "pe-h") change(() => { it[el.id === "pe-w" ? "w" : "h"] = Math.max(10, Math.min(4000, Math.round(+el.value) || 10)); if (it.shape === "round") it.h = it.w; });
    if (el.id === "pe-r") change(() => { it[rk([...S.sel][0])] = Math.max(-180, Math.min(180, Math.round(+el.value) || 0)); });
    if (el.id === "pe-lt" && el.value.trim()) change(() => { it.t = el.value.trim().slice(0, 30); });
    if (el.id === "pe-sl") {                             // Platz umbenennen: Beschriftung eindeutig im Plan
      const v = el.value.trim().replace(/\s+/g, " ").slice(0, 20);   // wie der Server: Leerzeichen zusammengefasst
      if (!v || S.seats.some((x) => x !== it && nocase(x.label) === nocase(v))) { toast(t("admin.plan.seat_exists"), true); el.value = it.label; return; }
      el.value = v;
      change(() => { it.label = v; });
    }
  });
  root.addEventListener("submit", (e) => {
    if (e.target.id !== "pe-rowform") return;
    e.preventDefault();
    addRow(e.target);
  });
}
let resizeBound = false;

// Vor einem Wechsel des Bereichs: speichern, bis nichts mehr offen ist (auch was während des Speicherns geändert wurde).
// false: Speichern ging nicht – dann bleibt der Editor auf dem Bereich, nichts geht verloren.
async function flushNow() {
  for (;;) {
    if (saveTimer) { clearTimeout(saveTimer); saveTimer = null; flush(); }
    const busy = saving;
    if (!(await busy)) { save(); return false; }
    if (!saveTimer && saving === busy) return true;     // während des Wartens nichts mehr geändert
  }
}

export function planCard() {
  return `<div class="card pe-card" id="plancard"><p class="hint">${th("admin.common.loading")}</p></div>`;
}

export async function startPlan(word) {
  const el = $("#plancard");
  if (!el) return;
  await mountPlan(el, word);
  bind();
  if (!resizeBound) {
    resizeBound = true;
    window.addEventListener("resize", () => { if (root?.isConnected && S?.aid && area()) paint(); });
  }
}
