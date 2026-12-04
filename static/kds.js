/* FestPOS – Küchen- und Bar-Monitor (kds.html, F5, app/kds.py). Eigene Datei wegen der Content-Security-Policy.
   kds.html?station=<Drucker>                 offene Bestellungen dieser Station, «Fertig» antippen
   kds.html?station=<Drucker>&ansicht=abholen  Abholnummern der letzten 15 Minuten (für die Gäste)
   &farbe=hell|dunkel                          Farben übersteuern (sonst wie das Gerät)
   Zugang wie die Statusanzeige: Bildschirm am Pi, Gerät mit Zertifikat oder angemeldete Verwaltung. */
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const Q = new URLSearchParams(location.search);
let station = Number(Q.get("station")) || 0;
const pickup = Q.get("ansicht") === "abholen";
const theme = { hell: "light", dunkel: "dark" }[Q.get("farbe")];
if (theme) document.documentElement.dataset.theme = theme;
let skew = 0, last = null, polling = false;

function headers() {
  const h = { "X-Festpos-UI": "1", "X-Festpos-Lang": I18n.lang, "Content-Type": "application/json" };
  try { const tok = sessionStorage.getItem("festpos.token"); if (tok) h.Authorization = "Bearer " + tok; } catch { /* egal */ }
  return h;
}
const no = (id) => `#${String(id).padStart(4, "0")}`;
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
  if (pickup) {
    $("count").textContent = "";
    $("recent").innerHTML = "";
    $("board").innerHTML = `<section class="pickup"><h2>${esc(t("status.kds.pickup_head"))}</h2>
      ${d.ready.length ? `<div class="nums">${d.ready.map((r) => `<div class="num"><b>${no(r.order_id)}</b><span>${esc(t("status.kds.table", { table: r.table_label }))}</span></div>`).join("")}</div>`
        : `<p class="empty">${esc(t("status.kds.pickup_none"))}</p>`}</section>`;
    return;
  }
  $("count").textContent = t("status.kds.open", { count: d.tickets.length + d.more });
  $("board").innerHTML = d.tickets.length ? `<div class="grid">${d.tickets.map((k) => {
    const a = age(k.at), cls = a.s > 20 * 60 ? "late" : a.s > 10 * 60 ? "wait" : "";
    return `<article class="ticket ${cls}${k.test ? " test" : ""}" data-order="${k.order_id}">
      <div class="top"><span class="no">${no(k.order_id)}</span><span class="tbl">${esc(t("status.kds.table", { table: k.table }))}</span>
        <span class="age" data-at="${esc(k.at)}">${a.text}</span></div>
      ${k.test ? `<div class="by">${esc(t("status.kds.test"))}</div>` : ""}
      <ul>${k.items.map((i) => `<li><b>${i.qty}×</b>${esc(i.name)}${i.delivery ? `<span class="when">${esc(i.delivery)}</span>` : ""}
        ${i.options ? `<span class="opt">${esc(i.options)}</span>` : ""}${i.note ? `<span class="note">${esc(i.note)}</span>` : ""}</li>`).join("")}</ul>
      ${k.by ? `<div class="by">${esc(k.by)}</div>` : ""}
      <button type="button" class="done" data-done="${k.order_id}">${esc(t("status.kds.done"))}</button></article>`;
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
    const r = await fetch(`/api/kds?station=${asked}`, { headers: headers(), cache: "no-store" });
    if (asked !== station) return;                   // inzwischen andere Station gewählt: verwerfen (auch 404)
    if (r.status === 401 || r.status === 403) { show(t("status.kds.login")); return; }
    if (r.status === 404) { station = 0; start(); return; }
    if (!r.ok) throw new Error(r.status);
    const d = await r.json();
    if (asked !== station) return;                   // während des Lesens gewechselt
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
document.addEventListener("click", (e) => {
  const d = e.target.closest("[data-done]");
  if (d) { d.disabled = true; d.closest(".ticket")?.remove(); mark("/api/kds/done", Number(d.dataset.done)); return; }
  const u = e.target.closest("[data-undo]");
  if (u) mark("/api/kds/undo", Number(u.dataset.undo));
});
$("station").addEventListener("change", (e) => { station = Number(e.target.value); setUrl(); poll(); });
function tick() {
  const now = new Date(Date.now() + skew);
  $("clock").textContent = now.toLocaleTimeString(I18n.locale, { hour: "2-digit", minute: "2-digit" });
  document.querySelectorAll(".age[data-at]").forEach((el) => {
    const a = age(el.dataset.at);
    el.textContent = a.text;
    el.closest(".ticket")?.classList.toggle("late", a.s > 20 * 60);
    el.closest(".ticket")?.classList.toggle("wait", a.s > 10 * 60 && a.s <= 20 * 60);
  });
}
async function start() {
  if (!station) {                                     // ohne Station: die erste nehmen
    const r = await fetch("/api/kds/stations", { headers: headers() }).catch(() => null);
    if (!r || !r.ok) { show(t(r && (r.status === 401 || r.status === 403) ? "status.kds.login" : "status.kds.offline")); return; }
    const s = (await r.json()).stations || [];
    if (!s.length) { show(t("status.kds.no_station")); return; }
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
