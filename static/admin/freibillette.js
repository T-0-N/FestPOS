/* FestPOS – Verwaltung › Ticketing › Freibillette (T88, Server: app/freibillette.py). Drei Teile:
   - Ausgeben: Anzahl, Eintritte pro Freibillett, gültig für alle oder eine Vorstellung; Namen nur auf Wunsch. Liste
     mit Status (offen, eingelöst, gesperrt), Sperren/Entsperren, Auswahl zum Drucken, Liste als Excel.
   - Gestaltung: Baukasten wie beim Bon (bondesign.js) – Bausteine in Reihenfolge (▲ ▼, Alt+↑/↓), Auge = ein/aus,
     «+ Baustein», Eigenschaften des gewählten Bausteins. Format, QR-Code-Seite, Vorlage, Akzentfarbe, Streifen. Die
     Vorschau ist ein SVG aus denselben Zeichenbefehlen wie das PDF (POST /tickets/free/layout); antippen wählt.
   - Drucken: PDF einzeln, A4 mit 4 zum Schneiden oder Etikettenbogen mit 12; Verschiebung in mm, Testseite. */
import { $, $$, api, download, esc, guard, toast } from "./core.js";
import { setDirty } from "./shell.js";

let F = null;                                   // Stand vom Server (GET /tickets/free)
let D = null;                                   // Arbeitskopie der Gestaltung
let saved = "";
let part = "issue";
let sel = 1;
let picked = null;                              // gewählte Freibillette (Set der IDs); null = alle offenen
let filter = "all", query = "";
const PR = { sheet: null, dx: 0, dy: 0 };
let prevTimer = null, seq = 0;
let creating = false, saving = false;
let imgFor = null;                              // Baustein, für den das Bild gewählt wird

const EYE = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"/><circle cx="12" cy="12" r="3"/></svg>';
const EYE_OFF = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17.9 17.9A10.4 10.4 0 0 1 12 19C5 19 1 12 1 12a18.4 18.4 0 0 1 5.1-5.9M9.9 5.2A9.7 9.7 0 0 1 12 5c7 0 11 7 11 7a18.5 18.5 0 0 1-2.2 3.2M14.1 14.1a3 3 0 1 1-4.2-4.2"/><path d="M1 1l22 22"/></svg>';
const PT = 25.4 / 72;
const ST = { open: "admin.free.st_open", used: "admin.free.st_used", blocked: "admin.free.st_blocked" };
const ACC = [["green", "admin.free.acc_green"], ["black", "admin.free.acc_black"]];
const FMT = { a6q: "admin.free.fmt_a6q", a6h: "admin.free.fmt_a6h", label: "admin.free.fmt_label" };
const QR = [["left", "admin.free.qr_left"], ["right", "admin.free.qr_right"], ["bottom", "admin.free.qr_bottom"]];
const SHEET = { a6q: { single: "admin.free.sh_a6q_single", a4x4: "admin.free.sh_a6q_a4x4" },
  a6h: { single: "admin.free.sh_a6h_single", a4x4: "admin.free.sh_a6h_a4x4" },
  label: { labels: "admin.free.sh_label_labels", single: "admin.free.sh_label_single" } };
const SHEET_SUB = { single: "admin.free.sh_single_sub", a4x4: "admin.free.sh_a4x4_sub", labels: "admin.free.sh_labels_sub" };

const spec = (typ) => F.schema[typ] || { props: [], l: typ };
const dirty = () => JSON.stringify(D) !== saved;
const nr = (n) => String(n).padStart(4, "0");
const fmtAt = (iso) => { const m = /^\d{4}-(\d\d)-(\d\d)T(\d\d:\d\d)/.exec(iso || ""); return m ? `${+m[2]}.${+m[1]}. ${m[3]}` : ""; };
const savedFormat = () => (F.design || {}).format || D.format;   // gedruckt wird die gespeicherte Gestaltung
const mark = () => setDirty(dirty(), "free-design", $("#tk-free"));
const chosen = () => F.passes.filter((x) => (picked ? picked.has(x.id) : x.state === "open"));

export function freeCard() {
  return `<div class="card" id="tk-free"><p class="hint">${th("admin.common.loading")}</p></div>`;
}

export async function mountFree() {
  const card = $("#tk-free");
  const v = await guard(() => api("GET", "/tickets/free"));
  if (!card || $("#tk-free") !== card) return;      // inzwischen andere Seite oder neu aufgebaut
  if (!v) { card.innerHTML = `<p class="hint">${th("admin.free.load_failed")}</p>`; return; }
  fromView(v);
  draw();
}

function fromView(v) {
  F = v;
  D = JSON.parse(JSON.stringify(v.design));
  saved = JSON.stringify(D);
  if (picked) picked = new Set([...picked].filter((id) => F.passes.some((x) => x.id === id)));
  if (!PR.sheet || !F.sheets[savedFormat()].includes(PR.sheet)) PR.sheet = F.sheets[savedFormat()][0];
  sel = Math.min(sel, D.blocks.length - 1);
}

const sumHTML = () => th("admin.free.sum", { passes: F.sum.passes, entries: F.sum.entries, used: F.sum.used, blocked: F.sum.blocked });

function draw() {
  const el = $("#tk-free");
  if (!el) return;
  const seg = (k, l) => `<button type="button" data-part="${k}" aria-pressed="${part === k}">${th(l)}</button>`;
  el.innerHTML = `<h3>${th("admin.free.title")} <span class="status" id="fb-sum">${sumHTML()}</span></h3>
    <p class="hint">${th("admin.free.hint")}</p>
    <div class="pe-sg fb-parts" role="group" aria-label="${th("admin.free.title")}">${seg("issue", "admin.free.p_issue")}${seg("design", "admin.free.p_design")}${seg("print", "admin.free.p_print")}</div>
    <div id="fb-body">${part === "design" ? designHTML() : part === "print" ? printHTML() : issueHTML()}</div>`;
  if (part === "design") preview();
  allState();
  mark();
}

// Haken «alle» zeigt, ob alle sichtbaren gewählt sind (teilweise = unbestimmt)
function allState() {
  const all = $("#fb-all");
  if (!all) return;
  const boxes = $$("#fb-rows input[data-pick]");
  const on = boxes.filter((x) => x.checked).length;
  all.checked = boxes.length > 0 && on === boxes.length;
  all.indeterminate = on > 0 && on < boxes.length;
}

// Filter und Suche zeichnen nur die Liste neu – das Formular «Neue Freibillette» bleibt, wie es ist
function redrawRows() {
  const body = $("#fb-rows");
  if (!body) { draw(); return; }
  body.innerHTML = rowsHTML();
  allState();
  goCount();
}

function goCount() {
  const go = $("#fb-goprint");
  if (go) go.textContent = t("admin.free.print_sel", { count: chosen().length });
}

// ------------------------------------------------------------------ Ausgeben
function rowsHTML() {
  const list = F.passes.filter((x) => (filter === "all" || x.state === filter)
    && (!query || nr(x.nr).includes(query) || (x.name || "").toLowerCase().includes(query.toLowerCase())));
  const on = (x) => (picked ? picked.has(x.id) : x.state === "open");
  const row = (x) => `<tr><td><input type="checkbox" data-pick="${esc(x.id)}" ${on(x) ? "checked" : ""} aria-label="${esc(t("admin.free.pick", { nr: nr(x.nr) }))}"></td>
      <td>${nr(x.nr)}</td><td><b>${x.entries}</b></td><td>${esc(x.show || t("admin.free.all"))}</td><td>${esc(x.name || "–")}</td>
      <td class="fb-st ${x.state}">${th(ST[x.state])}${x.state === "used" ? ` <small>${esc([fmtAt(x.used_at), x.used_by].filter(Boolean).join(" · "))}</small>` : ""}</td>
      <td>${x.state === "used" ? "" : `<button type="button" class="btn sm" data-block="${esc(x.id)}" data-v="${x.state === "blocked" ? "0" : "1"}">${th(x.state === "blocked" ? "admin.free.unblock" : "admin.free.block")}</button>`}</td></tr>`;
  return list.map(row).join("") || `<tr><td colspan="7" class="hint">${th("admin.free.none_match")}</td></tr>`;
}

function issueHTML() {
  const shows = F.shows.map((s) => `<option value="${esc(s.id)}">${esc(s.label)}</option>`).join("");
  return `<div class="fb-new">
      <h4>${th("admin.free.new_h")}</h4>
      <div class="form">
        <label>${th("admin.free.count")} <input class="in" type="number" id="fb-count" min="1" max="500" value="10" style="width:100px"></label>
        <label>${th("admin.free.entries")} <input class="in" type="number" id="fb-entries" min="1" max="20" value="2" style="width:100px"></label>
        <label>${th("admin.free.valid_for")} <select class="in" id="fb-show"><option value="">${th("admin.free.all_shows")}</option>${shows}</select></label>
      </div>
      <label class="check"><input type="checkbox" id="fb-named"> <span>${th("admin.free.named")}</span></label>
      <label class="fb-names" hidden>${th("admin.free.names")}<textarea class="in" id="fb-names" rows="4"></textarea></label>
      <div class="form"><button type="button" class="btn pri" id="fb-create" ${creating ? "disabled" : ""}>${th("admin.free.create", { count: 10 })}</button></div>
    </div>
    <h4>${th("admin.free.list_h")}</h4>
    ${F.passes.length ? `<div class="form">
        <label>${th("admin.free.show_filter")} <select class="in" id="fb-filter">${[["all", "admin.free.f_all"], ["open", "admin.free.st_open"], ["used", "admin.free.st_used"], ["blocked", "admin.free.st_blocked"]]
          .map(([v, k]) => `<option value="${v}" ${filter === v ? "selected" : ""}>${th(k)}</option>`).join("")}</select></label>
        <label>${th("admin.free.search")} <input class="in" id="fb-q" value="${esc(query)}" placeholder="${th("admin.free.search_ph")}" style="width:180px"></label></div>
      <div class="scroll"><table class="tbl fb-tbl"><thead><tr><th><input type="checkbox" id="fb-all" aria-label="${th("admin.free.pick_all")}"></th>
        <th>${th("admin.free.c_nr")}</th><th>${th("admin.free.c_entries")}</th><th>${th("admin.free.c_valid")}</th><th>${th("admin.free.c_name")}</th>
        <th>${th("admin.free.c_state")}</th><th></th></tr></thead><tbody id="fb-rows">${rowsHTML()}</tbody></table></div>
      <div class="form"><button type="button" class="btn" id="fb-goprint">${th("admin.free.print_sel", { count: chosen().length })}</button>
        <button type="button" class="btn" id="fb-xlsx">${th("admin.free.xlsx")}</button></div>
      <p class="hint">${th("admin.free.block_hint")}</p>` : `<p class="hint">${th("admin.free.empty")}</p>`}`;
}

// ------------------------------------------------------------------ Gestaltung
function summary(k) {
  const s = spec(k.type), parts = [];
  for (const p of s.props) {
    const v = k[p.k];
    if (p.t === "seg" && ["size", "lines", "width"].includes(p.k)) {
      const o = p.o.find((x) => String(x[0]) === String(v));
      if (o) parts.push(th(o[1]));
    } else if (p.t === "bool" && v) parts.push(th(p.l));
    else if ((p.t === "text" || p.t === "area") && v) parts.push(esc(String(v).split("\n")[0]));
  }
  if (k.type === "logo") parts.push(th(F.logo ? "admin.free.logo_bon" : "admin.free.logo_none"));
  if (k.type === "image") parts.push(th(k.image ? "admin.bon.image_set" : "admin.bon.image_none"));
  return parts.join(" · ");
}

function listHTML() {
  return D.blocks.map((k, i) => {
    const s = spec(k.type), fixed = !!s.fixed;
    const tag = s.req ? `<span class="bk-badge">${th("admin.bon.required")}</span>` : "";
    const eye = s.req ? "" : `<button type="button" class="bk-eye" data-eye="${i}" aria-pressed="${k.on}" aria-label="${th(k.on ? "admin.bon.hide" : "admin.bon.show")}" title="${th(k.on ? "admin.bon.hide" : "admin.bon.show")}">${k.on ? EYE : EYE_OFF}</button>`;
    return `<li class="bk-item${k.on ? "" : " off"}${i === sel ? " sel" : ""}${fixed ? " fixed" : ""}" data-i="${i}" tabindex="0" aria-current="${i === sel}">
      <span class="bk-grip ph"></span><span class="bk-txt"><b>${th(s.l)}</b><small>${summary(k)}</small></span>${tag}${eye}
      ${fixed ? "" : `<span class="bk-mv fb-mv"><button type="button" data-mv="-1" aria-label="${th("admin.bon.up")}">▲</button><button type="button" data-mv="1" aria-label="${th("admin.bon.down")}">▼</button></span>`}</li>`;
  }).join("");
}

function fieldHTML(p, k) {
  const v = k[p.k];
  if (p.t === "seg") {
    return `<div class="bk-field"><span>${th(p.l)}</span><div class="pe-sg bk-sg" role="group" aria-label="${th(p.l)}">
      ${p.o.map((o) => `<button type="button" data-p="${p.k}" data-v='${esc(JSON.stringify(o[0]))}' aria-pressed="${String(o[0]) === String(v)}">${th(o[1])}</button>`).join("")}</div></div>`;
  }
  if (p.t === "bool") return `<label class="check"><input type="checkbox" data-p="${p.k}" ${v ? "checked" : ""}> ${th(p.l)}</label>`;
  if (p.t === "text") return `<label class="bk-field">${th(p.l)}<input class="in" data-p="${p.k}" value="${esc(v || "")}" maxlength="${p.n}" ${p.ph ? `placeholder="${th(p.ph)}"` : ""}></label>`;
  if (p.t === "area") return `<label class="bk-field">${th(p.l)}<textarea class="in" data-p="${p.k}" rows="${Math.min(p.lines, 4)}" maxlength="${p.n}">${esc(v || "")}</textarea></label>`;
  if (p.t === "image") {
    return `<div class="bk-field"><span>${th(p.l)}</span><div class="bd-logo">${k.image ? `<img src="/media/${esc(k.image)}" alt="">` : `<span class="hint">${th("admin.bon.image_none")}</span>`}</div>
      <div class="form"><button type="button" class="btn sm" data-act="fb-img">${th(k.image ? "admin.bon.image_replace" : "admin.bon.image_upload")}</button></div></div>`;
  }
  return "";
}

function propsHTML() {
  const k = D.blocks[sel];
  if (!k) return "";
  const s = spec(k.type);
  const logo = k.type === "logo" ? `<p class="hint">${th(F.logo ? "admin.free.logo_from_bon" : "admin.free.logo_missing")} <a href="#pos/bon" data-page="pos/bon">${th("admin.free.logo_where")}</a></p>` : "";
  const free = s.add ? `<div class="form bk-acts"><button type="button" class="btn danger" data-act="fb-del">${th("admin.bon.remove")}</button></div>` : "";
  return `<h3>${th(s.l)}</h3><p class="hint">${th(s.h)}</p>${logo}${s.props.map((p) => fieldHTML(p, k)).join("")}${free}
    ${s.req ? `<p class="bk-note">${th("admin.free.rules")}</p>` : ""}`;
}

function addHTML() {
  return Object.entries(F.schema).filter(([, s]) => s.add).map(([typ, s]) => {
    const n = D.blocks.filter((k) => k.type === typ).length;
    return `<button type="button" class="btn sm" data-add="${typ}" ${n >= s.max ? "disabled" : ""}>${th(s.l)}</button>`;
  }).join("");
}

function designHTML() {
  const fmt = F.formats.map((f) => `<option value="${f}" ${D.format === f ? "selected" : ""}>${th(FMT[f])}</option>`).join("");
  const qr = QR.map(([q, k]) => `<option value="${q}" ${D.qr === q ? "selected" : ""}>${th(k)}</option>`).join("");
  const own = !ACC.some(([v]) => v === D.accent);
  const tpl = Object.entries(F.templates).map(([n, v]) => `<option value="${n}">${th(v.l)}</option>`).join("");
  return `<div class="bk-top"><div class="form bk-opts fb-opts">
      <label>${th("admin.free.format")}<select id="fb-format">${fmt}</select></label>
      <label>${th("admin.free.qr")}<select id="fb-qr">${qr}</select></label>
      <label>${th("admin.free.accent")}<select id="fb-acc">${ACC.map(([v, k]) => `<option value="${v}" ${D.accent === v ? "selected" : ""}>${th(k)}</option>`).join("")}
        <option value="own" ${own ? "selected" : ""}>${th("admin.free.acc_own")}</option></select></label>
      ${own ? `<label>${th("admin.free.acc_pick")}<input type="color" id="fb-color" value="${esc(D.accent)}"></label>` : ""}
      <label class="check fb-bar"><input type="checkbox" id="fb-bar" ${D.bar ? "checked" : ""}> ${th("admin.free.bar")}</label>
      <label>${th("admin.bon.template")}<select id="fb-tpl"><option value="" selected disabled>${th("admin.free.tpl_pick")}</option>${tpl}</select></label>
    </div></div>
    <div class="bk fb-bk">
      <section class="bk-col bk-list"><h3>${th("admin.bon.blocks")}</h3><p class="hint">${th("admin.free.blocks_hint")}</p>
        <ol id="fb-blocks">${listHTML()}</ol>
        <div class="bk-add"><b>${th("admin.bon.add")}</b><div class="bk-addrow" id="fb-add">${addHTML()}</div></div></section>
      <section class="bk-col bk-prev"><h3>${th("admin.bon.preview")}</h3><p class="hint">${th("admin.free.preview_hint")}</p>
        <div class="fb-paper" id="fb-prev"></div><p class="hint fb-over" id="fb-over" hidden>${th("admin.free.overflow")}</p>
        <div class="form bk-acts"><button type="button" class="btn" data-act="fb-sample">${th("admin.free.sample_pdf")}</button></div></section>
      <section class="bk-col bk-props" id="fb-props" aria-live="polite">${propsHTML()}</section>
    </div>
    <div class="bk-bar" id="fb-bar-save" ${dirty() ? "" : "hidden"}><span>${th("admin.bon.unsaved")}</span>
      <span class="bk-bar-btns"><button type="button" class="btn" data-act="fb-discard">${th("admin.bon.discard")}</button>
      <button type="button" class="btn pri" data-act="fb-save">${th("admin.common.save")}</button></span></div>
    <input type="file" id="fb-file" accept="image/png,image/jpeg,image/webp" hidden>`;
}

function svgOf(lay) {
  const a = (v) => Math.round(v * 100) / 100;
  const ops = lay.ops.map((o) => {
    if (o.t === "rect") return `<rect x="${a(o.x)}" y="${a(o.y)}" width="${a(o.w)}" height="${a(o.h)}" rx="${a(o.r || 0)}" fill="${esc(o.fill || "none")}" stroke="${esc(o.stroke || "none")}" stroke-width="${a(o.lw || 0)}"/>`;
    if (o.t === "line") return `<line x1="${a(o.x1)}" y1="${a(o.y1)}" x2="${a(o.x2)}" y2="${a(o.y2)}" stroke="${esc(o.c)}" stroke-width="${a(o.lw)}" ${o.dash ? 'stroke-dasharray="1.5 1"' : ""}/>`;
    if (o.t === "text") return `<text x="${a(o.x)}" y="${a(o.y)}" font-size="${a(o.s * PT)}" font-weight="${o.b ? 700 : 400}" fill="${esc(o.c)}" font-family="Helvetica, Arial, sans-serif" xml:space="preserve">${esc(o.v)}</text>`;
    if (o.t === "img") return `<image href="/media/${esc(o.id)}" x="${a(o.x)}" y="${a(o.y)}" width="${a(o.w)}" height="${a(o.h)}" preserveAspectRatio="xMidYMid meet"/>`;
    if (o.t === "qr" && o.m) {
      const n = o.m.length, m = o.s / n;
      let d = "";
      o.m.forEach((row, y) => { for (let x = 0; x < row.length; x++) if (row[x] === "1") d += `M${a(o.x + x * m)} ${a(o.y + y * m)}h${a(m)}v${a(m)}h${a(-m)}z`; });
      return `<path d="${d}" fill="#000"/>`;
    }
    return "";
  }).join("");
  const hits = lay.hits.map((h) => `<rect class="fb-hit${h.i === sel ? " sel" : ""}" data-hit="${h.i}" x="${a(h.x - 0.6)}" y="${a(h.y - 0.6)}" width="${a(h.w + 1.2)}" height="${a(h.h + 1.2)}" rx="1"/>`).join("");
  return `<svg class="fb-svg" viewBox="0 0 ${lay.w} ${lay.h}" role="img" aria-label="${th("admin.bon.preview")}"><rect width="${lay.w}" height="${lay.h}" fill="#fff"/>${ops}${hits}</svg>`;
}

async function preview() {
  const box = $("#fb-prev");
  if (!box) return;
  const my = ++seq;
  const lay = await api("POST", "/tickets/free/layout", { design: D }).catch(() => null);
  if (!lay || my !== seq || !$("#fb-prev")) return;
  $("#fb-prev").innerHTML = svgOf(lay);
  $("#fb-prev").dataset.ratio = String(lay.w / lay.h);
  $("#fb-over").hidden = !lay.overflow;
}

function changed({ props = true } = {}) {
  const ol = $("#fb-blocks");
  if (ol) ol.innerHTML = listHTML();
  const add = $("#fb-add");
  if (add) add.innerHTML = addHTML();
  if (props) { const p = $("#fb-props"); if (p) p.innerHTML = propsHTML(); }
  const bar = $("#fb-bar-save");
  if (bar) bar.hidden = !dirty();
  mark();
  $$(".fb-hit").forEach((h) => h.remove());       // alte Trefferflächen zeigen nach Umstellen auf falsche Bausteine
  seq++;                                          // eine noch laufende Vorschau gilt nicht mehr
  clearTimeout(prevTimer);
  prevTimer = setTimeout(preview, 250);
}

function select(i) {
  sel = i;
  $$("#fb-blocks .bk-item").forEach((li) => { const on = +li.dataset.i === i; li.classList.toggle("sel", on); li.setAttribute("aria-current", String(on)); });
  $$(".fb-hit").forEach((h) => h.classList.toggle("sel", +h.dataset.hit === i));
  const p = $("#fb-props");
  if (p) p.innerHTML = propsHTML();
}

function move(i, dir) {
  const to = i + dir;
  if (to < 1 || to >= D.blocks.length || spec(D.blocks[i].type).fixed) return;
  [D.blocks[i], D.blocks[to]] = [D.blocks[to], D.blocks[i]];
  sel = to;
  changed();
  $(`#fb-blocks .bk-item[data-i="${to}"]`)?.focus();
}

// ------------------------------------------------------------------ Drucken
function printHTML() {
  const list = chosen();
  const fmt = savedFormat(), sheets = F.sheets[fmt];
  if (!sheets.includes(PR.sheet)) PR.sheet = sheets[0];   // Format gewechselt oder zum ersten Mal: erster Bogen
  return `<p class="hint">${th("admin.free.print_hint", { count: list.length, format: t(FMT[fmt]) })}</p>
    ${sheets.map((s) => `<label class="check"><input type="radio" name="fb-sheet" value="${s}" ${PR.sheet === s ? "checked" : ""}>
      <span><b>${th(SHEET[fmt][s])}</b> – ${th(SHEET_SUB[s])}</span></label>`).join("")}
    <div class="form"><label>${th("admin.free.dx")} <input class="in" type="number" id="fb-dx" min="-20" max="20" step="0.5" value="${PR.dx}" style="width:90px"></label>
      <label>${th("admin.free.dy")} <input class="in" type="number" id="fb-dy" min="-20" max="20" step="0.5" value="${PR.dy}" style="width:90px"></label></div>
    <p class="hint">${th("admin.free.offset_hint")}</p>
    ${dirty() ? `<p class="hint fb-over">${th("admin.free.print_unsaved")}</p>` : ""}
    <div class="form"><button type="button" class="btn" data-act="fb-test">${th("admin.free.test")}</button>
      <button type="button" class="btn pri" data-act="fb-pdf" ${list.length ? "" : "disabled"}>${th("admin.free.pdf", { count: list.length })}</button></div>`;
}

async function pdf(body, name) {
  const r = await guard(() => api("POST", "/tickets/free/pdf", body, { raw: true }));
  if (!r) return;
  const url = URL.createObjectURL(await r.blob());
  Object.assign(document.createElement("a"), { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

// ------------------------------------------------------------------ Ereignisse
document.addEventListener("click", async (e) => {
  const root = e.target.closest("#tk-free");
  if (!root) return;
  const b = e.target.closest("button, [data-hit], .bk-item, a[data-page]");
  if (!b || b.matches("a")) return;
  if (b.dataset.part) { part = b.dataset.part; draw(); return; }
  if (b.id === "fb-create") { await create(); return; }
  if (b.dataset.block) {
    const v = await guard(() => api("POST", `/tickets/free/${encodeURIComponent(b.dataset.block)}/block`, { blocked: b.dataset.v === "1" }));
    if (v) {
      F = { ...F, ...v };
      const sum = $("#fb-sum");
      if (sum) sum.innerHTML = sumHTML();
      redrawRows();
      toast(t(b.dataset.v === "1" ? "admin.free.blocked_ok" : "admin.free.unblocked_ok"));
    }
    return;
  }
  if (b.id === "fb-goprint") { part = "print"; draw(); return; }
  if (b.id === "fb-xlsx") { download("/tickets/free/list.xlsx", t("admin.free.file_xlsx")); return; }
  if (b.dataset.hit != null) { select(+b.dataset.hit); return; }
  if (b.dataset.eye != null) { const k = D.blocks[+b.dataset.eye]; k.on = !k.on; changed(); return; }
  if (b.dataset.mv) { move(+b.closest(".bk-item").dataset.i, +b.dataset.mv); return; }
  if (b.dataset.add) {
    const s = spec(b.dataset.add), k = { type: b.dataset.add, on: true };
    s.props.forEach((p) => { k[p.k] = p.d; });
    const at = Math.max(1, Math.min(sel + 1, D.blocks.length));
    D.blocks.splice(at, 0, k);
    sel = at;
    changed();
    return;
  }
  if (b.dataset.p) { D.blocks[sel][b.dataset.p] = JSON.parse(b.dataset.v); changed(); return; }
  const act = b.dataset.act;
  if (act === "fb-del") { D.blocks.splice(sel, 1); sel = Math.max(1, sel - 1); changed(); return; }
  if (act === "fb-img") { imgFor = D.blocks[sel]; $("#fb-file")?.click(); return; }
  if (act === "fb-discard") { D = JSON.parse(saved); sel = Math.min(sel, D.blocks.length - 1); draw(); return; }
  if (act === "fb-save") {
    if (saving) return;
    saving = true;
    const sent = JSON.stringify(D);
    const v = await guard(() => api("PUT", "/tickets/free/design", { design: D })).finally(() => { saving = false; });
    if (v) {
      const cur = D;                                // auch ein inzwischen ersetzter Entwurf (Vorlage, Verwerfen)
      fromView(v);
      if (JSON.stringify(cur) !== sent) D = cur;    // während des Speicherns weiter bearbeitet: Änderungen behalten
      draw();
      toast(t("admin.free.saved"));
    }
    return;
  }
  if (act === "fb-sample") { await pdf({ ids: [], sheet: "single", design: D }, t("admin.free.file_sample")); return; }
  if (act === "fb-test") { await pdf({ test: true, sheet: PR.sheet, dx: PR.dx, dy: PR.dy }, t("admin.free.file_test")); return; }
  if (act === "fb-pdf") {
    await pdf({ ids: chosen().map((x) => x.id), sheet: PR.sheet, dx: PR.dx, dy: PR.dy }, t("admin.free.file_pdf"));
    return;
  }
  if (b.classList.contains("bk-item")) select(+b.dataset.i);
});

document.addEventListener("keydown", (e) => {
  const li = e.target.closest?.("#fb-blocks .bk-item");
  if (!li || (e.target !== li && (e.key === "Enter" || e.key === " "))) return;   // Auge und ▲ ▼ bedienen sich selbst
  if (e.altKey && (e.key === "ArrowUp" || e.key === "ArrowDown")) { e.preventDefault(); move(+li.dataset.i, e.key === "ArrowUp" ? -1 : 1); }
  else if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(+li.dataset.i); }
});

document.addEventListener("change", async (e) => {
  const el = e.target;
  if (!el.closest?.("#tk-free")) return;
  if (el.dataset.pick) {
    if (!picked) picked = new Set(chosen().map((x) => x.id));
    if (el.checked) picked.add(el.dataset.pick); else picked.delete(el.dataset.pick);
    goCount();
    allState();
    return;
  }
  if (el.id === "fb-all") {
    if (!picked) picked = new Set(chosen().map((x) => x.id));
    for (const b of $$("#fb-rows input[data-pick]")) {
      const x = F.passes.find((p) => p.id === b.dataset.pick);
      if (el.checked && x && x.state !== "blocked") picked.add(x.id); else if (!el.checked) picked.delete(b.dataset.pick);
    }
    redrawRows();
    return;
  }
  if (el.id === "fb-filter") { filter = el.value; redrawRows(); return; }
  if (el.id === "fb-named") { $(".fb-names").hidden = !el.checked; return; }
  if (el.name === "fb-sheet") { PR.sheet = el.value; return; }
  if (el.id === "fb-dx" || el.id === "fb-dy") { PR[el.id.slice(3)] = Math.max(-20, Math.min(20, Number(el.value) || 0)); return; }
  if (el.id === "fb-file") {
    const f = el.files?.[0], k = imgFor;           // Ziel vor dem Warten festhalten (überlappende Uploads)
    imgFor = null;
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    const r = await guard(() => api("POST", "/tickets/free/image", fd));
    el.value = "";
    if (r && k && D.blocks.includes(k)) { k.image = r.id; changed(); }
    return;
  }
  if (el.dataset.p) { D.blocks[sel][el.dataset.p] = el.type === "checkbox" ? el.checked : el.value; changed({ props: el.type === "checkbox" }); return; }
  if (el.id === "fb-format") {
    D.format = el.value;
    if (el.value === "a6h" && D.qr !== "bottom") D.qr = "bottom";
    else if (el.value !== "a6h" && D.qr === "bottom") D.qr = "left";
    draw();
    return;
  }
  if (el.id === "fb-qr") { D.qr = el.value; changed(); return; }
  if (el.id === "fb-bar") { D.bar = el.checked; changed(); return; }
  if (el.id === "fb-acc") { D.accent = el.value === "own" ? "#7a2e8e" : el.value; draw(); return; }
  if (el.id === "fb-color") { D.accent = el.value.toLowerCase(); changed(); return; }
  if (el.id === "fb-tpl" && el.value) {
    const tpl = F.templates[el.value];
    if (tpl) { D = JSON.parse(JSON.stringify(tpl.design)); sel = 1; draw(); }
  }
});

document.addEventListener("input", (e) => {
  const el = e.target;
  if (!el.closest?.("#tk-free")) return;
  if (el.id === "fb-count") { const b = $("#fb-create"); if (b) b.textContent = t("admin.free.create", { count: Math.max(1, +el.value || 1) }); return; }
  if (el.id === "fb-q") {
    query = el.value.trim();
    redrawRows();
    return;
  }
  if (el.dataset.p && (el.tagName === "TEXTAREA" || el.type === "text" || !el.type || el.type === "search")) {
    D.blocks[sel][el.dataset.p] = el.value;
    changed({ props: false });
  }
});

async function create() {
  if (creating) return;
  const count = +$("#fb-count").value, entries = +$("#fb-entries").value;
  const body = { count, entries, show_id: $("#fb-show").value || null };
  if ($("#fb-named").checked) {
    const names = $("#fb-names").value.split("\n").map((x) => x.trim()).filter(Boolean);
    if (names.length && names.length !== count) { toast(t("admin.free.names_count", { count, n: names.length }), true); return; }
    if (names.length) body.names = names;
  }
  creating = true;
  const btn = $("#fb-create");
  if (btn) btn.disabled = true;
  const v = await guard(() => api("POST", "/tickets/free", body)).finally(() => {
    creating = false;
    if ($("#fb-create")) $("#fb-create").disabled = false;
  });
  if (!v) return;
  const before = new Set(F.passes.map((x) => x.id));
  F = { ...F, ...v };
  picked = new Set(F.passes.filter((x) => !before.has(x.id)).map((x) => x.id));   // die neuen gleich zum Drucken gewählt
  draw();
  toast(t("admin.free.created", { count }));
}
