/* FestPOS – Küchen- und Bar-Monitor (kds.html, F5, app/kds.py). Eigene Datei wegen der Content-Security-Policy.
   kds.html?station=<Drucker>                 offene Bestellungen dieser Station, «Fertig» antippen
   kds.html?station=<Drucker>&ansicht=abholen  Abholnummern der letzten 15 Minuten (für die Gäste)
   &farbe=hell|dunkel                          Farben übersteuern (sonst wie das Gerät)
   &kiosk=1                                    Bildschirm am Pi (wechselt mit der Einstellung zurück zur Statusanzeige)
   Zugang wie die Statusanzeige: Bildschirm am Pi, Gerät mit Zertifikat oder angemeldete Verwaltung.
   T65: Hinweis «umgeleitet» (E1), Tisch auf der Abholanzeige pro Station (E3), Ton und grüner Rand bei neuer Bestellung
   (E5), Position antippen = abhaken (E6), Filter nach Lieferzeit mit Zwischenzeilen (E7), Leiste «Offen» (E8),
   Grenzen orange/rot pro Station (E9). Filter und Ton merkt sich das Gerät. */
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const Q = new URLSearchParams(location.search);
let station = Number(Q.get("station")) || 0;
const pickup = Q.get("ansicht") === "abholen";
const kiosk = Q.get("kiosk") === "1";                // Bildschirm am Pi: folgt der Einstellung in der Verwaltung (T65)
const theme = { hell: "light", dunkel: "dark" }[Q.get("farbe")];
if (theme) document.documentElement.dataset.theme = theme;
let skew = 0, last = null, polling = false;
const pref = {                                       // pro Gerät gemerkt; ohne Speicher (privat, gesperrt): Standard
  get(k, d) { try { return localStorage.getItem(`festpos.kds.${k}`) ?? d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(`festpos.kds.${k}`, v); } catch { /* egal */ } },
};
const seen = new Set();                              // E5: schon gezeigte Bestellungen (nach dem ersten Laden)
const fresh = new Map();                             // Bestellung -> neu bis (ms): grüner Rand
let seenStation = 0, audio = null;
const NEW_MS = 8000;
const soundOn = () => pref.get("sound", "0") === "1";
const sumOn = () => pref.get("sum", "1") === "1";      // E8: Leiste «Offen» pro Monitor ein/aus
function beep() {                                     // kurzer Doppelton (WebAudio, keine Datei – CSP)
  if (!soundOn()) return;
  try {
    audio = audio || new AudioContext();
    if (audio.state === "suspended") audio.resume();
    [0, 0.22].forEach((at) => {
      const o = audio.createOscillator(), g = audio.createGain();
      o.frequency.value = 880; g.gain.value = 0.25;
      o.connect(g); g.connect(audio.destination);
      o.start(audio.currentTime + at); o.stop(audio.currentTime + at + 0.15);
    });
  } catch { /* ohne Ton */ }
}
// Ton erst nach einem Antippen möglich (Vorgabe des Browsers): jedes Antippen weckt ihn
document.addEventListener("pointerdown", () => { if (soundOn() && audio?.state === "suspended") audio.resume(); });
const filterOf = () => pref.get(`filter.${station}`, "");
const whenOf = (i, times) => i.delivery || times[0] || "";
function headers() {
  const h = { "X-Festpos-UI": "1", "X-Festpos-Lang": I18n.lang, "Content-Type": "application/json" };
  try { const tok = sessionStorage.getItem("festpos.token"); if (tok) h.Authorization = "Bearer " + tok; } catch { /* egal */ }
  return h;
}
const no = (id) => `#${String(id).padStart(4, "0")}`;
// Mitnehmen (T52): «Mitnehmen 17» statt «Tisch M17»; Theke (T66): «Theke 17»
const where = (table, pickup, counter) => pickup ? t(counter ? "status.kds.counter" : "status.kds.pickup", { no: pickup })
  : t("status.kds.table", { table });
function age(at) {
  const s = Math.max(0, Math.round((Date.now() + skew - new Date(at).getTime()) / 1000));
  return { s, text: `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` };
}
function setUrl() {
  const q = new URLSearchParams(location.search);
  q.set("station", String(station));
  history.replaceState(null, "", "?" + q.toString());
}
function show(msg) { $("msg").hidden = !msg; $("msg").textContent = msg || ""; }

function render(d) {
  last = d;
  $("title").textContent = pickup ? t("status.kds.pickup_title") : d.station.name;
  document.title = d.station.name;
  const sel = $("station");
  // nur neu aufbauen, wenn sich die Stationen ändern (sonst schliesst sich die offene Auswahl bei jeder Abfrage)
  const opts = d.stations.map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join("");
  if (sel.dataset.sig !== opts) { sel.innerHTML = opts; sel.dataset.sig = opts; }
  sel.value = String(d.station.id);
  const q = new URLSearchParams(location.search);
  if (pickup) q.delete("ansicht"); else q.set("ansicht", "abholen");
  $("view").href = "?" + q.toString();
  $("view").textContent = t(pickup ? "status.kds.to_board" : "status.kds.to_pickup");
  const cfg = d.config || { warn: 10, late: 20, pickup_table: true };
  $("tools").hidden = pickup;
  if (pickup) {
    $("count").textContent = "";
    $("recent").innerHTML = "";
    $("info").hidden = true; $("sum").hidden = true;
    $("board").innerHTML = `<section class="pickup${cfg.pickup_table ? "" : " big"}"><h2>${esc(t("status.kds.pickup_head"))}</h2>
      ${d.ready.length ? `<div class="nums">${d.ready.map((r) => `<div class="num"><b>${r.pickup_no ? r.pickup_no : no(r.order_id)}</b>${
        cfg.pickup_table || r.pickup_no ? `<span>${esc(where(r.table_label, r.pickup_no, r.counter))}</span>` : ""}</div>`).join("")}</div>`
        : `<p class="empty">${esc(t("status.kds.pickup_none"))}</p>`}</section>`;
    return;
  }
  // E5: neue Bestellungen (nicht beim ersten Laden und nicht nach dem Wechsel der Station)
  if (seenStation !== d.station.id) { seen.clear(); fresh.clear(); seenStation = d.station.id; d.tickets.forEach((k) => seen.add(k.order_id)); }
  const now = Date.now();
  const added = d.tickets.filter((k) => !seen.has(k.order_id));
  added.forEach((k) => { seen.add(k.order_id); fresh.set(k.order_id, now + NEW_MS); });
  if (added.length) beep();
  // E7: Filter nach Lieferzeit (Alle / Sofort / Pause …) – nur Zeiten, die es gibt
  const times = d.times || [];
  const flt = times.includes(filterOf()) ? filterOf() : "";
  $("tools").innerHTML = `${times.length > 1 ? `<span class="chips" role="group" aria-label="${esc(t("status.kds.filter"))}">${["", ...times].map((w) =>
    `<button type="button" class="chip${w === flt ? " on" : ""}" data-filter="${esc(w)}" aria-pressed="${w === flt}">${esc(w || t("status.kds.filter_all"))}</button>`).join("")}</span>` : ""}
    <button type="button" class="chip${sumOn() ? " on" : ""}" data-sumtoggle aria-pressed="${sumOn()}">${esc(t("status.kds.summary_btn"))}</button>
    <button type="button" class="chip bell${soundOn() ? " on" : ""}" data-sound aria-pressed="${soundOn()}" title="${esc(t("status.kds.sound_title"))}">${
      esc(t(soundOn() ? "status.kds.sound_on" : "status.kds.sound_off"))}</button>`;
  // E1: Bons gehen gerade an einen anderen Drucker
  $("info").hidden = !d.rerouted?.length;
  $("info").textContent = d.rerouted?.length ? t("status.kds.rerouted", { printers: d.rerouted.join(", ") }) : "";
  // E8: offene Mengen pro Produkt
  const sum = d.summary || [];
  $("sum").hidden = !sum.length || !sumOn();
  $("sum").innerHTML = sum.length ? `<span>${esc(t("status.kds.summary"))}</span>${sum.map((x) => `<b>${x.qty}× ${esc(x.name)}</b>`).join("")}` : "";
  $("count").textContent = t("status.kds.open", { count: d.tickets.length + d.more });
  const shown = d.tickets.map((k) => {
    const items = flt ? k.items.filter((i) => whenOf(i, times) === flt) : k.items;
    return { ...k, items, hidden: k.items.length - items.length };      // ausgeblendet: nicht ganz «fertig» melden
  }).filter((k) => k.items.length);
  const item = (i) => `<li class="${i.ok ? "ok" : ""}" data-item="${i.id}" role="button" tabindex="0" aria-pressed="${i.ok}"><b>${i.qty}×</b>${esc(i.name)}
    ${i.options ? `<span class="opt">${esc(i.options)}</span>` : ""}${i.note ? `<span class="note">${esc(i.note)}</span>` : ""}</li>`;
  const items = (k) => {                              // sofort zuerst, dann pro Lieferzeit eine Zwischenzeile
    const groups = [...new Set(k.items.map((i) => whenOf(i, times)))].sort((a, b) => times.indexOf(a) - times.indexOf(b));
    return groups.map((w) => `${w !== (times[0] || "") ? `<li class="later">${esc(w)}</li>` : ""}${
      k.items.filter((i) => whenOf(i, times) === w).map(item).join("")}`).join("");
  };
  $("board").innerHTML = shown.length ? `<div class="grid">${shown.map((k, n) => {
    const a = age(k.at), cls = a.s > cfg.late * 60 ? "late" : a.s > cfg.warn * 60 ? "wait" : "";
    return `<article class="ticket ${cls}${k.test ? " test" : ""}${(fresh.get(k.order_id) || 0) > now ? " new" : ""}" data-order="${k.order_id}">
      <div class="top"><span class="no">${no(k.order_id)}</span><span class="tbl${k.pickup ? " pick" : ""}">${esc(where(k.table, k.pickup, k.counter))}</span>
        <span class="age" data-at="${esc(k.at)}">${a.text}</span></div>
      ${k.test ? `<div class="by">${esc(t("status.kds.test"))}</div>` : ""}
      <ul>${items(k)}</ul>
      ${n === 0 ? `<div class="tap">${esc(t("status.kds.tap_hint"))}</div>` : ""}
      ${k.by ? `<div class="by">${esc(k.by)}</div>` : ""}
      ${k.hidden ? `<div class="by">${esc(t("status.kds.hidden", { count: k.hidden }))}</div>` : ""}
      <button type="button" class="done" data-done="${k.order_id}"${k.hidden ? " disabled" : ""}>${esc(t("status.kds.done"))}</button></article>`;
  }).join("")}</div>${d.more ? `<p class="empty">${esc(t("status.kds.more", { count: d.more }))}</p>` : ""}`
    : `<p class="empty">${esc(t("status.kds.empty"))}</p>`;
  $("recent").innerHTML = d.ready.length ? `<span>${esc(t("status.kds.recent"))}</span>${d.ready.slice(0, 6).map((r) =>
    `<button type="button" data-undo="${r.order_id}" title="${esc(t("status.kds.undo"))}">↺ ${no(r.order_id)}</button>`).join("")}` : "";
}

async function poll() {
  if (polling || !station) return;
  polling = true;
  const asked = station;                             // Station dieser Abfrage (kann sich unterwegs ändern)
  try {
    const r = await fetch(`/api/kds?station=${asked}${pickup ? "&ansicht=abholen" : ""}`, { headers: headers(), cache: "no-store" });
    if (asked !== station) return;                   // inzwischen andere Station gewählt: verwerfen (auch 404)
    if (r.status === 401 || r.status === 403) { show(t("status.kds.login")); return; }
    if (r.status === 404) { station = 0; start(); return; }
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    if (asked !== station) return;                   // während des Lesens gewechselt
    if (kiosk && d.screen && d.screen !== `${pickup ? "pickup" : "kds"}:${station}`) {   // Bildschirm am Pi umgestellt
      const [kind, id] = d.screen.split(":");
      location.replace(kind === "status" || !id ? "status.html?kiosk=1"
        : `kds.html?station=${encodeURIComponent(id)}&kiosk=1${kind === "pickup" ? "&ansicht=abholen" : ""}`);
      return;
    }
    skew = new Date(d.server_time).getTime() - Date.now();
    show("");
    render(d);
  } catch { show(t("status.kds.offline")); } finally {
    polling = false;
    if (asked !== station) poll();                   // gleich die neu gewählte Station holen
  }
}
async function mark(path, order) {
  const r = await fetch(path, { method: "POST", headers: headers(), body: JSON.stringify({ order_id: order, station: last?.station?.id || station }) }).catch(() => null);
  if (r && r.status === 404) { poll(); return; }        // schon von einem anderen Bildschirm geändert
  if (!r || !r.ok) {
    show(t(!r ? "status.kds.offline" : r.status === 401 ? "status.kds.login" : r.status === 403 ? "status.kds.forbidden" : "status.kds.offline"));
    return;
  }
  poll();
}
const itemChain = new Map();                          // pro Position nacheinander senden: der letzte Tipp gilt
function markItem(li) {                               // E6: Position abhaken / wieder offen (nur Anzeige)
  const ok = !li.classList.contains("ok"), id = Number(li.dataset.item), st = last?.station?.id || station;
  li.classList.toggle("ok", ok); li.setAttribute("aria-pressed", String(ok));
  const run = async () => {
    const r = await fetch("/api/kds/item", { method: "POST", headers: headers(),
      body: JSON.stringify({ item_id: id, station: st, ok }) }).catch(() => null);
    if (!r || !r.ok) show(t(!r ? "status.kds.offline" : r.status === 401 ? "status.kds.login" : "status.kds.item_failed"));
  };
  const next = (itemChain.get(id) || Promise.resolve()).then(run);
  itemChain.set(id, next);
  next.finally(() => { if (itemChain.get(id) === next) { itemChain.delete(id); poll(); } });
}
document.addEventListener("click", (e) => {
  const f = e.target.closest("[data-filter]");
  if (f) { pref.set(`filter.${station}`, f.dataset.filter); if (last) render(last); return; }
  if (e.target.closest("[data-sumtoggle]")) { pref.set("sum", sumOn() ? "0" : "1"); if (last) render(last); return; }
  if (e.target.closest("[data-sound]")) {
    pref.set("sound", soundOn() ? "0" : "1");
    if (soundOn()) { audio = audio || (window.AudioContext ? new AudioContext() : null); beep(); }
    if (last) render(last);
    return;
  }
  const li = e.target.closest("[data-item]");
  if (li) { markItem(li); return; }
  const d = e.target.closest("[data-done]");
  if (d) { d.disabled = true; d.closest(".ticket")?.remove(); mark("/api/kds/done", Number(d.dataset.done)); return; }
  const u = e.target.closest("[data-undo]");
  if (u) mark("/api/kds/undo", Number(u.dataset.undo));
});
document.addEventListener("keydown", (e) => {         // Position mit Enter oder Leertaste abhaken (role=button)
  const li = e.target.closest?.("[data-item]");
  if (!li || (e.key !== "Enter" && e.key !== " ")) return;
  e.preventDefault();
  markItem(li);
});
$("station").addEventListener("change", (e) => { station = Number(e.target.value); setUrl(); poll(); });
function tick() {
  const now = new Date(Date.now() + skew);
  $("clock").textContent = now.toLocaleTimeString(I18n.locale, { hour: "2-digit", minute: "2-digit" });
  const cfg = last?.config || { warn: 10, late: 20 };
  document.querySelectorAll(".age[data-at]").forEach((el) => {
    const a = age(el.dataset.at);
    el.textContent = a.text;
    el.closest(".ticket")?.classList.toggle("late", a.s > cfg.late * 60);
    el.closest(".ticket")?.classList.toggle("wait", a.s > cfg.warn * 60 && a.s <= cfg.late * 60);
  });
  document.querySelectorAll(".ticket.new").forEach((el) => {   // grüner Rand nur kurz
    if ((fresh.get(Number(el.dataset.order)) || 0) <= Date.now()) el.classList.remove("new");
  });
}
let startTimer = null;
// R91: Pi kurz weg oder noch keine Station – später nochmals, statt für immer «offline» (nur ein Versuch zugleich)
function startLater(ms) { if (!startTimer) startTimer = setTimeout(() => { startTimer = null; start(); }, ms); }
async function start() {
  if (!station) {                                     // ohne Station: die erste nehmen
    const r = await fetch("/api/kds/stations", { headers: headers() }).catch(() => null);
    const login = r && (r.status === 401 || r.status === 403);
    if (!r || !r.ok) { show(t(login ? "status.kds.login" : "status.kds.offline")); if (!login) startLater(3000); return; }
    const s = (await r.json().catch(() => ({}))).stations || [];
    if (!s.length) { show(t("status.kds.no_station")); startLater(10000); return; }
    station = s[0].id;
    setUrl();
  }
  poll();
}
(async () => {
  let lang = "";
  try { lang = localStorage.getItem("festpos.admin.lang") || ""; } catch { /* egal */ }
  await I18n.load(lang);
  I18n.apply();
  setInterval(poll, 3000);
  setInterval(tick, 1000);
  start();
})();
