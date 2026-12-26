/* FestPOS – Verwaltung › «Ticketing» (T69, eigener Menüpunkt T83, ab Festleitung mit dem Recht «tickets»). Ein- und
   ausgeschaltet wird es unter Kasse & App › Kasse › Zusatzfunktionen. Reiter:
   - Einstellungen: welche Handhelds verkaufen/kontrollieren (steht in den Gerätefunktionen, T80), «nicht abgeholt» ab
     Minuten vor Beginn, Drucker, MWST, QR-Code; Vorstellung wechseln am Handheld frei, mit Ticketing-PIN oder mit der
     PIN einer Person der Festleitung (T87).
   - Vorstellungen: Datum (Pflicht), Zeit, Titel, Saalplan; Kategorien wie die Vorlage oder eigene.
   - Kategorien: Vorlage für neue Vorstellungen (Name, Preis, Reihenfolge); geändert -> Rückfrage, ob die künftigen
     Vorstellungen «wie Vorlage» nachgezogen werden (T84).
   - Freibillette: ausgeben, gestalten, als PDF drucken (T88, freibillette.js).
   - Import: Reservationen als CSV/Excel pro Vorstellung (zuerst eine Vorschau), Excel-Vorlage zum Herunterladen (T85).
   Server: app/tickets.py. */
import { $, $$, api, can, chf, download, esc, guard, parsePrice, toast } from "./core.js";
import { editDialog } from "./dlg.js";
import { watchForm } from "./savebar.js";
import { applyTabs, pageHead, RENDER, view } from "./shell.js";
import { FN, fnFailed, loadFn, setFn, whereHint, whoHTML } from "./funktionen.js";
import { freeCard, mountFree } from "./freibillette.js";

let T = null;                                          // Stand vom Server (GET /tickets)
const VATS = [["", "admin.tickets.vat_none"], ["normal", "admin.tickets.vat_normal"], ["reduced", "admin.tickets.vat_reduced"], ["lodging", "ledger.vat.lodging"]];

const fmtDay = (s) => s.label.replace(/ · \d\d:\d\d$/, "");
const planName = (id) => { const a = T.areas.find((x) => x.id === id); return a ? t(a.kind === "ticket" ? "admin.tickets.plan_own" : "admin.tickets.plan_table", { name: a.name }) : t("admin.tickets.plan_none"); };
const planOptions = (cur) => `<option value="">${th("admin.tickets.plan_none")}</option>${T.areas.map((a) =>
  `<option value="${a.id}" ${a.id === cur ? "selected" : ""}>${esc(planName(a.id))}</option>`).join("")}`;
const typesText = (list) => list.map((x) => `${x.name} ${chf(x.price_cents)}`).join(" · ");
const coming = () => T.shows.filter((s) => !s.past);
const showName = (s) => s.label + (s.title ? ` · ${s.title}` : "");

let LOADS = 0;                                          // nur der neueste Ladevorgang zeichnet
RENDER.tickets = async () => {
  const run = ++LOADS;
  const [s, fn] = await Promise.all([guard(() => api("GET", "/tickets")), loadFn()]);
  if (!s || view !== "tickets" || run !== LOADS) return;
  setFn(fn);
  T = s;
  $("#main").innerHTML = `<div id="tkpage">${pageHead()}
    <div data-in="settings">${settingsCard()}</div>
    <div data-in="shows">${showsCard()}</div>
    <div data-in="cats">${catsCard()}</div>
    <div data-in="free">${freeCard()}</div>
    <div data-in="import">${importCard()}</div></div>`;
  applyTabs();
  bind();
  mountFree();
};

// ------------------------------------------------------------------ Einstellungen
function lockHTML() {
  const leadOk = T.staff_on || T.lock === "lead";
  const radio = (v, title, sub, dis = false) => `<label class="check tk-lock-opt ${dis ? "off" : ""}"><input type="radio" name="tk-lock" value="${v}"
      ${T.lock === v ? "checked" : ""} ${dis ? "disabled" : ""}> <span><b>${th(title)}</b><span class="sub">${th(sub)}</span></span></label>`;
  return `<h4>${th("admin.tickets.lock_h")}</h4>
    <div class="tk-lock">
      ${radio("free", "admin.tickets.lock_free", "admin.tickets.lock_free_sub")}
      ${radio("pin", "admin.tickets.lock_pin", "admin.tickets.lock_pin_sub")}
      <div class="form tk-lock-pin"><label>${th(T.pin_set ? "admin.tickets.pin_new" : "admin.tickets.pin")}
        <input class="in" type="password" id="tk-pin" inputmode="numeric" autocomplete="new-password" maxlength="8"
          placeholder="${T.pin_set ? th("admin.tickets.pin_is_set") : ""}" style="width:150px"></label></div>
      ${radio("lead", "admin.tickets.lock_lead", leadOk ? "admin.tickets.lock_lead_sub" : "admin.tickets.lock_lead_off", !leadOk)}
    </div>
    <p class="hint">${th("admin.tickets.lock_hint")}</p>`;
}

function settingsCard() {
  const fns = Object.values(FN?.devices || {});
  const devs = FN?.failed ? `${fnFailed()}${whereHint()}` : `${whoHTML("admin.tickets.who_sell", fns.filter((d) => d.ticket_sell))}
    ${whoHTML("admin.tickets.who_check", fns.filter((d) => d.ticket_check))}${whereHint()}`;
  const onOff = can("admin") ? `<a href="#pos/kasse" data-page="pos/kasse">${th("admin.tickets.onoff_where")}</a>` : th("admin.tickets.onoff_where");
  return `<div class="card" id="tk-set"><h3>${th("admin.tickets.t_settings")} <span class="status ${T.enabled ? "ok" : ""}">${th(T.enabled ? "admin.kasse.st_on" : "admin.kasse.st_off")}</span></h3>
    <p class="hint">${th("admin.tickets.hint")} ${th("admin.tickets.onoff")} ${onOff}.</p>
    ${devs}
    <div class="form" style="margin-top:10px">
      <label>${th("admin.tickets.release")} <input class="in" type="number" id="tk-rel" min="0" max="1440" value="${T.release_min}" style="width:90px"></label>
      <label>${th("admin.tickets.printer")} <select class="in" id="tk-prn"><option value="0">${th("admin.tickets.printer_default")}</option>
        ${T.printers.map((p) => `<option value="${p.id}" ${p.id === T.printer_id ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>
      ${T.vat_enabled ? `<label>${th("admin.tickets.vat")} <select class="in" id="tk-vat">${VATS.map(([v, k]) =>
        `<option value="${v}" ${T.vat_code === v ? "selected" : ""}>${th(k)}</option>`).join("")}</select></label>` : ""}
    </div>
    <p class="hint">${th("admin.tickets.release_hint")}</p>
    <label class="sw"><input type="checkbox" id="tk-qr" ${T.qr ? "checked" : ""}><i aria-hidden="true"></i> ${th("admin.tickets.qr")}</label>
    <p class="hint">${th("admin.tickets.qr_hint")}</p>
    ${lockHTML()}
    <div class="form"><button class="btn pri" id="tk-save">${th("admin.common.save")}</button></div></div>`;
}

// ------------------------------------------------------------------ Vorstellungen
function showsCard() {
  const rows = T.shows.map((s) => `<tr class="${s.past ? "muted" : ""}" data-show="${esc(s.id)}">
      <td>${esc(fmtDay(s))}</td><td>${esc(s.time || "–")}</td><td>${esc(s.title || "")}</td><td>${esc(planName(s.area_id))}</td>
      <td>${s.tpl ? `<span class="tk-mark" title="${esc(typesText(s.types))}">${th("admin.tickets.cats_tpl")}</span>`
        : `<span class="tk-mark own">${th("admin.tickets.cats_own")}</span> <small class="tk-types">${esc(typesText(s.types))}</small>`}</td>
      <td class="num">${s.reserved}</td><td class="num">${s.sold}</td><td class="num">${s.free}</td>
      <td class="nowrap">${s.past ? `<span class="status">${th("admin.tickets.past")}</span> ` : ""}
        <button class="btn sm" data-act="edit">${th("admin.common.edit")}</button></td></tr>`).join("");
  const n = coming().length;
  return `<div class="card" id="tk-shows"><h3>${th("admin.tickets.shows")} <span class="status">${th("admin.tickets.shows_n", { coming: n, past: T.shows.length - n })}</span></h3>
    ${T.shows.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.tickets.day")}</th><th>${th("admin.tickets.time")}</th>
      <th>${th("admin.tickets.show_title")}</th><th>${th("admin.tickets.plan")}</th><th>${th("admin.tickets.types")}</th>
      <th class="num">${th("admin.tickets.reserved")}</th><th class="num">${th("admin.tickets.sold")}</th><th class="num">${th("admin.tickets.free")}</th><th></th></tr></thead>
      <tbody>${rows}</tbody></table></div>` : `<p class="hint">${th("admin.tickets.no_shows")}</p>`}
    ${T.past_res ? `<p class="hint">${th("admin.tickets.cleanup_hint")}
      <button class="btn sm" id="tk-clean">${th("admin.tickets.cleanup", { count: T.past_res })}</button></p>` : ""}
    <form class="form" id="tk-add" style="margin-top:10px">
      <label>${th("admin.tickets.day")} * <input class="in" type="date" name="day" required></label>
      <label>${th("admin.tickets.time")} <input class="in" type="time" name="time"></label>
      <label>${th("admin.tickets.show_title")} <input class="in" name="title" maxlength="80"></label>
      <label>${th("admin.tickets.plan")} <select class="in" name="area">${planOptions(null)}</select></label>
      <button class="btn pri">${th("admin.tickets.add")}</button></form>
    <p class="hint">${th(T.template.length ? "admin.tickets.new_tpl" : "admin.tickets.new_last")}</p>
    <p class="hint">${th("admin.tickets.shows_hint")}</p></div>`;
}

// Zeile einer Kategorie (Vorlage und eigene einer Vorstellung): Name, Preis, ✕; in der Vorlage davor ↑ ↓
function typeRow(x = {}, order = false) {
  return `<tr data-type="${esc(x.id || "")}">${order ? `<td class="ord nowrap"><button type="button" class="btn sm" data-up aria-label="${th("admin.tickets.cat_up")}">↑</button><button
      type="button" class="btn sm" data-down aria-label="${th("admin.tickets.cat_down")}">↓</button></td>` : ""}
    <td class="tk-cat-name"><input class="in" name="tn" maxlength="40" value="${esc(x.name || "")}" aria-label="${th("admin.tickets.type")}"></td>
    <td><input class="in num" name="tp" inputmode="decimal" value="${x.price_cents !== undefined ? chf(x.price_cents) : ""}" aria-label="${th("admin.tickets.price")}"></td>
    <td><button type="button" class="btn sm" data-del aria-label="${th("admin.tickets.type_remove")}">✕</button></td></tr>`;
}
// Zeilen lesen: {id, name, price_cents}; null bei einem ungültigen Preis (Meldung schon gezeigt)
function readTypes(box) {
  const out = [];
  for (const tr of $$("tbody tr", box)) {
    const name = $('[name="tn"]', tr).value.trim(), raw = $('[name="tp"]', tr).value.trim();
    if (!name) continue;
    const price = parsePrice(raw || "0");                             // keine negativen Preise (null)
    if (price === null) { toast(t("admin.tickets.price_bad", { name }), true); return null; }
    out.push({ id: tr.dataset.type || null, name, price_cents: price });
  }
  return out;
}
// ✕ entfernt eine Zeile, ↑ ↓ verschieben sie (Reihenfolge = Reihenfolge am Handheld)
function bindRows(box) {
  box.addEventListener("click", (e) => {
    const tr = e.target.closest("tbody tr");
    if (!tr) return;
    if (e.target.closest("[data-del]")) tr.remove();
    else if (e.target.closest("[data-up]") && tr.previousElementSibling) tr.previousElementSibling.before(tr);
    else if (e.target.closest("[data-down]") && tr.nextElementSibling) tr.nextElementSibling.after(tr);
    else return;
    box.dispatchEvent(new Event("change", { bubbles: true }));       // Speicherleiste (T78)
  });
}

// Vorstellung bearbeiten: Datum, Zeit, Titel, Saalplan, vergangen; Kategorien wie die Vorlage oder eigene
function editShow(s) {
  const hasTpl = T.template.length > 0, useTpl = s.tpl && hasTpl;
  editDialog({
    title: esc(t("admin.tickets.edit_title", { show: s.label })),
    body: `<div class="form">
        <label>${th("admin.tickets.day")} * <input class="in" type="date" name="day" value="${esc(s.day)}" required></label>
        <label>${th("admin.tickets.time")} <input class="in" type="time" name="time" value="${esc(s.time || "")}"></label>
        <label>${th("admin.tickets.show_title")} <input class="in" name="title" maxlength="80" value="${esc(s.title || "")}"></label>
        <label>${th("admin.tickets.plan")} <select class="in" name="area">${planOptions(s.area_id)}</select></label></div>
      <label class="check"><input type="checkbox" name="closed" ${s.closed ? "checked" : ""}> ${th("admin.tickets.closed")}</label>
      <h4>${th("admin.tickets.types")}</h4>
      <label class="check"><input type="radio" name="cats" value="tpl" ${useTpl ? "checked" : ""} ${hasTpl ? "" : "disabled"}>
        <span>${th("admin.tickets.cats_use_tpl")} <span class="muted">${hasTpl ? `(${esc(typesText(T.template))})` : th("admin.tickets.cats_no_tpl")}</span></span></label>
      <label class="check"><input type="radio" name="cats" value="own" ${useTpl ? "" : "checked"}> <span>${th("admin.tickets.cats_use_own")}</span></label>
      <div id="tk-own">
        <table class="tbl tk-cats" id="tk-types"><thead><tr><th>${th("admin.tickets.type")}</th><th>${th("admin.tickets.price")}</th><th></th></tr></thead>
          <tbody>${s.types.map((x) => typeRow(x)).join("")}</tbody></table>
        <button type="button" class="btn sm" id="tk-type-add">${th("admin.tickets.type_add")}</button></div>
      <p class="hint">${th("admin.tickets.types_hint")} ${th("admin.tickets.cats_hint")}</p>`,
    extra: `<button type="button" class="btn danger" id="tk-del">${th("admin.tickets.delete")}</button>`,
    onOpen: (dlg) => {
      const own = $("#tk-own", dlg);
      const sync = () => { own.hidden = $('[name="cats"]:checked', dlg)?.value === "tpl"; };
      sync();
      dlg.addEventListener("change", (e) => { if (e.target.name === "cats") sync(); });
      $("#tk-type-add", dlg).addEventListener("click", () => $("#tk-types tbody", dlg).insertAdjacentHTML("beforeend", typeRow()));
      bindRows($("#tk-types", dlg));
      $("#tk-del", dlg).addEventListener("click", async () => {
        if (!confirm(t("admin.tickets.delete_confirm", { show: s.label }))) return;
        if (await guard(() => api("DELETE", `/tickets/shows/${s.id}`), t("admin.common.saved"))) { dlg.close(); RENDER.tickets(); }
      });
    },
    onSave: async (f, dlg) => {
      const body = { day: f.day.value, time: f.time.value || null, title: f.title.value || null,
        area_id: f.area.value ? +f.area.value : null, closed: f.closed.checked };
      if (f.cats.value === "tpl") body.tpl = true;
      else {
        const types = readTypes($("#tk-types", dlg));
        if (!types) return false;
        if (!types.length) { toast(t("admin.tickets.types_none"), true); return false; }
        body.types = types;
      }
      const r = await guard(() => api("PUT", `/tickets/shows/${s.id}`, body), t("admin.common.saved"));
      if (r) RENDER.tickets();
      return !!r;
    },
  });
}

// ------------------------------------------------------------------ Kategorien (Vorlage)
const lastWithTypes = () => [...T.shows].reverse().find((s) => s.types.length);
function catsCard() {
  const last = lastWithTypes();
  return `<div class="card" id="tk-cats"><h3>${th("admin.tickets.cats_h")}</h3>
    <p class="hint">${th("admin.tickets.cats_lead")}</p>
    ${T.template.length ? "" : `<p class="hint">${th("admin.tickets.cats_empty")}
      ${last ? `<button type="button" class="btn sm" id="tk-cats-take">${th("admin.tickets.cats_take", { show: last.label })}</button>` : ""}</p>`}
    <div class="scroll"><table class="tbl tk-cats" id="tk-tpl"><thead><tr><th></th><th>${th("admin.tickets.type")}</th><th>${th("admin.tickets.price")}</th><th></th></tr></thead>
      <tbody>${T.template.map((x) => typeRow(x, true)).join("")}</tbody></table></div>
    <div class="form" style="margin-top:8px"><button type="button" class="btn sm" id="tk-tpl-add">${th("admin.tickets.type_add")}</button></div>
    <p class="hint">${th("admin.tickets.types_hint")} ${th("admin.tickets.cats_sold")}</p>
    <div class="form"><button class="btn pri" id="tk-tpl-save">${th("admin.common.save")}</button></div></div>`;
}
// Was sich an der Vorlage ändert (für die Rückfrage)
function tplChanges(next) {
  const key = (n) => n.trim().toLowerCase(), old = new Map(T.template.map((x) => [key(x.name), x]));
  const out = [];
  for (const x of next) {
    const o = old.get(key(x.name));
    if (!o) out.push(t("admin.tickets.tpl_new", { name: x.name, price: chf(x.price_cents) }));
    else if (o.price_cents !== x.price_cents) out.push(t("admin.tickets.tpl_price", { name: x.name, old: chf(o.price_cents), price: chf(x.price_cents) }));
    old.delete(key(x.name));
  }
  for (const o of old.values()) out.push(t("admin.tickets.tpl_gone", { name: o.name }));
  const order = (l) => l.map((x) => key(x.name)).join("|");
  if (!out.length && order(next) !== order(T.template)) out.push(t("admin.tickets.tpl_order"));
  return out;
}
async function saveTemplate(types, apply, e, w) {
  const body = { types: types.map(({ name, price_cents }) => ({ name, price_cents })), apply };
  const r = await guard(() => api("PUT", "/tickets/template", body), apply ? null : t("admin.common.saved"));
  if (!r) return false;
  if (apply) toast(t("admin.tickets.tpl_applied", { count: r.applied }));
  w?.saved([], e);
  RENDER.tickets();
  return true;
}
// Rückfrage: künftige Vorstellungen «wie Vorlage» nachziehen? Eigene und vergangene bleiben.
function askApply(types, changes, targets, e, w) {
  const keep = coming().filter((s) => !s.tpl);
  editDialog({
    title: th("admin.tickets.tpl_ask_h"),
    saveLabel: th("admin.tickets.tpl_apply", { count: targets.length }),
    body: `<div class="tk-ask"><ul>${changes.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
      <p>${th("admin.tickets.tpl_ask")}</p>
      <ul>${targets.map((s) => `<li>${esc(showName(s))}</li>`).join("")}
        ${keep.map((s) => `<li class="keep">${esc(t("admin.tickets.tpl_keeps", { show: showName(s) }))}</li>`).join("")}</ul>
      <p class="hint">${th("admin.tickets.tpl_ask_hint")}</p></div>`,
    extra: `<button type="button" class="btn" id="tk-tpl-only">${th("admin.tickets.tpl_only")}</button>`,
    onOpen: (dlg) => $("#tk-tpl-only", dlg).addEventListener("click", async (ev) => {
      ev.target.disabled = true;
      try { if (await saveTemplate(types, false, e, w)) dlg.close(); } finally { ev.target.disabled = false; }
    }),
    onSave: () => saveTemplate(types, true, e, w),
  });
}

// ------------------------------------------------------------------ Import
function importCard() {
  const list = coming();
  return `<div class="card" id="tk-imp"><h3>${th("admin.tickets.import")}</h3>
    <p class="hint">${th("admin.tickets.imp_lead")}</p>
    <div class="tk-tplbox"><b>${th("admin.tickets.tplx_h")}</b>
      <button type="button" class="btn" id="tk-tplx">${th("admin.tickets.tplx_go")}</button>
      <p class="hint">${th("admin.tickets.tplx_hint")}</p></div>
    ${list.length ? `<form id="tk-impform">
      <div class="form">
        <label>${th("admin.tickets.imp_show")} <select class="in" name="show">${list.map((s) =>
          `<option value="${esc(s.id)}">${esc(showName(s))}</option>`).join("")}</select></label>
        <label>${th("admin.tickets.imp_file")} <input type="file" name="file" accept=".csv,.txt,.xlsx" class="in"></label></div>
      <label class="check"><input type="radio" name="mode" value="replace" checked> <span><b>${th("admin.tickets.imp_replace")}</b> – ${th("admin.tickets.imp_replace_hint")}</span></label>
      <label class="check"><input type="radio" name="mode" value="add"> <span><b>${th("admin.tickets.imp_add")}</b> – ${th("admin.tickets.imp_add_hint")}</span></label>
      <p class="hint">${th("admin.tickets.imp_hint")}</p>
      <div id="tk-rep"></div>
      <div class="form"><button class="btn pri" id="tk-imp-go" disabled>${th("admin.tickets.imp_go")}</button></div></form>`
      : `<p class="hint">${th("admin.tickets.imp_no_shows")}</p>`}</div>`;
}
const reportHTML = (r) => !r ? "" : `<div class="tk-report">
    <p>${th("admin.tickets.imp_found", { res: r.reservations, seats: r.seats })}</p>
    <p class="hint">${th("admin.tickets.imp_columns", { cols: r.columns.join(", ") })}</p>
    ${r.other_days ? `<p class="hint">${th("admin.tickets.imp_other_days", { count: r.other_days })}</p>` : ""}
    ${r.bad_days ? `<p class="warnbox">${th("admin.tickets.imp_bad_days", { count: r.bad_days })}</p>` : ""}
    ${r.unknown.length ? `<p class="warnbox">${th("admin.tickets.imp_unknown", { seats: r.unknown.join(", ") })}</p>` : ""}
    ${r.conflicts.length ? `<p class="warnbox">${th("admin.tickets.imp_conflicts", { seats: r.conflicts.join(", ") })}</p>` : ""}
    ${r.existing.reservations ? `<p>${th("admin.tickets.imp_existing", { res: r.existing.reservations, seats: r.existing.seats })}</p>` : ""}</div>`;
// Reservationen laden: Vorstellung und Datei wählen -> Vorschau (erkannte Spalten, Anzahl, unbekannte und belegte Plätze)
// -> übernehmen. Eine neue Datei, Art oder Vorstellung macht die alte Vorschau ungültig.
function bindImport() {
  const f = $("#tk-impform");
  if (!f) return;
  const go = $("#tk-imp-go", f), rep = $("#tk-rep", f);
  let report = null, seq = 0, committing = false;      // committing: Übernehmen läuft – kein zweites, auch nach neuer Vorschau
  const send = (commit) => {
    const fd = new FormData();
    fd.append("file", f.file.files[0]); fd.append("mode", f.mode.value); fd.append("commit", commit ? "true" : "false");
    return guard(() => api("POST", `/tickets/shows/${encodeURIComponent(f.show.value)}/import`, fd));
  };
  const preview = async () => {
    const my = ++seq;
    report = null; rep.innerHTML = ""; go.disabled = true;
    if (!f.file.files[0]) return;
    const r = await send(false);
    if (my !== seq) return;                             // inzwischen nochmals geändert: nur die neuste Vorschau zählt
    report = r; rep.innerHTML = reportHTML(r); go.disabled = !r || committing;
  };
  f.addEventListener("change", (e) => { if (["file", "mode", "show"].includes(e.target.name)) preview(); });
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!report || go.disabled || committing) return;
    committing = true;
    go.disabled = true;
    const sent = { file: f.file.files[0], mode: f.mode.value, show: f.show.value,
                   name: f.show.selectedOptions[0]?.textContent || "" };
    let r = null;
    try { r = await send(true); } finally { committing = false; }
    if (!r) { go.disabled = !report; return; }         // misslungen: die (evtl. neuere) Vorschau gilt
    // gespeichert: jede ältere oder noch laufende Vorschau rechnete mit dem Stand davor – verwerfen, Knopf bleibt aus
    seq++; report = null; rep.innerHTML = ""; go.disabled = true;
    toast(t("admin.tickets.imp_done_show", { show: sent.name, res: r.reservations, seats: r.seats }));
    await RENDER.tickets();
    // inzwischen (auch während des Neuladens) andere Datei, Art oder Vorstellung gewählt: ins neue Formular, frische Vorschau
    const keep = f.file.files[0] && (f.file.files[0] !== sent.file || f.mode.value !== sent.mode || f.show.value !== sent.show)
      ? { files: f.file.files, mode: f.mode.value, show: f.show.value } : null;
    const nf = $("#tk-impform");
    if (!keep || !nf || nf === f || ![...nf.show.options].some((o) => o.value === keep.show)) return;
    nf.show.value = keep.show; nf.mode.value = keep.mode; nf.file.files = keep.files;
    nf.file.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

// ------------------------------------------------------------------ Bedienung
function bind() {
  const lockPin = () => {                               // PIN-Feld nur bei «Mit Ticketing-PIN»
    $(".tk-lock-pin").hidden = $('[name="tk-lock"]:checked')?.value !== "pin";
  };
  lockPin();
  $("#tk-set").addEventListener("change", (e) => { if (e.target.name === "tk-lock") lockPin(); });
  $("#tk-save").addEventListener("click", async (e) => {
    const lock = $('[name="tk-lock"]:checked')?.value || "free", pin = $("#tk-pin").value.trim();
    if (pin && !/^\d{4,8}$/.test(pin)) { toast(t("admin.tickets.pin_bad"), true); return; }
    if (lock === "pin" && !pin && !T.pin_set) { toast(t("admin.tickets.pin_first"), true); $("#tk-pin").focus(); return; }
    const body = { release_min: Math.max(0, Math.min(1440, Math.round(+$("#tk-rel").value || 0))), qr: $("#tk-qr").checked,
      vat_code: $("#tk-vat")?.value ?? T.vat_code, printer_id: +$("#tk-prn").value, lock, ...(pin ? { pin } : {}) };
    const r = await guard(() => api("PUT", "/tickets/settings", body), t("admin.common.saved"));
    if (r) { setW?.saved([], e); RENDER.tickets(); }
  });
  $("#tk-add").addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target, btn = f.querySelector("button");
    if (btn.disabled) return;                           // Doppelklick: nicht zweimal anlegen
    btn.disabled = true;
    try {
      const r = await guard(() => api("POST", "/tickets/shows", { day: f.day.value, time: f.time.value || null, title: f.title.value || null,
        area_id: f.area.value ? +f.area.value : null }), t("admin.common.saved"));
      if (r) RENDER.tickets();
    } finally { btn.disabled = false; }
  });
  $("#tk-clean")?.addEventListener("click", async () => {      // ohne Saisonabschluss: nur die Personendaten
    if (!confirm(t("admin.tickets.cleanup_confirm", { count: T.past_res }))) return;
    if (await guard(() => api("POST", "/tickets/cleanup"), t("admin.common.saved"))) RENDER.tickets();
  });
  $("#tk-shows").addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]"), row = e.target.closest("[data-show]");
    if (b?.dataset.act === "edit" && row) editShow(T.shows.find((x) => x.id === row.dataset.show));
  });
  // Kategorien (Vorlage)
  const tpl = $("#tk-tpl");
  bindRows(tpl);
  $("#tk-tpl-add").addEventListener("click", () => {
    $("tbody", tpl).insertAdjacentHTML("beforeend", typeRow({}, true));
    $("tbody tr:last-child input", tpl).focus();
  });
  $("#tk-cats-take")?.addEventListener("click", () => {    // ohne Vorlage: die Kategorien der letzten Vorstellung
    $("tbody", tpl).innerHTML = lastWithTypes().types.map((x) => typeRow({ name: x.name, price_cents: x.price_cents }, true)).join("");
    tpl.dispatchEvent(new Event("change", { bubbles: true }));
  });
  $("#tk-tpl-save").addEventListener("click", async (e) => {
    const types = readTypes(tpl);
    if (!types) return;
    if (new Set(types.map((x) => x.name.toLowerCase())).size !== types.length) { toast(t("err.ticket.type_name"), true); return; }
    const changes = tplChanges(types), targets = coming().filter((s) => s.tpl);
    if (types.length && changes.length && targets.length) askApply(types, changes, targets, e, tplW);
    else await saveTemplate(types, false, e, tplW);
  });
  bindImport();
  $("#tk-tplx").addEventListener("click", () => download("/tickets/template.xlsx", t("srv.ticket.tpl_file")));
  // T78: «Geändert – Speichern» wie bei den anderen Einstellungen
  const setW = watchForm($("#tk-set"), $("#tk-save"));
  // neu gezeichnet, während Zeilen dazugekommen, entfernt oder verschoben waren: die Zeilen übernehmen, wie sie dastanden
  // (mit IDs und Werten; die Ereignisse hängen an der Tabelle, nicht an den Zeilen)
  const carry = (old, now) => { $("#tk-tpl tbody", now)?.replaceChildren(...$$("#tk-tpl tbody tr", old)); };
  const tplW = watchForm($("#tk-cats"), $("#tk-tpl-save"), { carry });
}
