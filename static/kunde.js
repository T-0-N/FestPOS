/* FestPOS – Gästeanzeige (kunde.html, T70, app/kunde.py). Eigene Datei wegen der Content-Security-Policy.
   kunde.html?g=<Geräte-ID>   zeigt die Bezahlseite dieses Handhelds für den Gast: Ruhe (Logo, Willkommen), «Zu bezahlen»
                              mit Positionen, nach «Gegeben» Total, Erhalten und Rückgeld. T90: schon beim Aufnehmen
                              die angetippten Positionen mit Total, «noch nicht bestellt».
   &farbe=hell|dunkel         Farben übersteuern (sonst wie das Gerät)
   Zugang wie die Statusanzeige: Bildschirm am Pi, Gerät mit Zertifikat oder angemeldete Verwaltung. */
"use strict";
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const Q = new URLSearchParams(location.search);
const dev = Q.get("g") || "";
const theme = { hell: "light", dunkel: "dark" }[Q.get("farbe")];
if (theme) document.documentElement.dataset.theme = theme;
const money = (c) => { const v = Math.abs(c || 0); return `${c < 0 ? "-" : ""}${Math.floor(v / 100)}.${String(v % 100).padStart(2, "0")}`; };
let lastSig = "", polling = false;

function idleHTML(d) {
  return `<div class="kd-idle">${d.logo ? `<img class="${d.logo_plate ? "plate" : ""}" src="${esc(d.logo)}" alt="">` : ""}
    <b>${esc(t("status.kunde.welcome"))}</b>${d.event_name ? `<em>${esc(d.event_name)}</em>` : ""}
    <span>${esc(t("status.kunde.idle_text"))}</span></div>`;
}
const listHTML = (d) => `<div class="kd-list">${(d.items || []).filter((i) => i.qty).map((i) => `<div>
    <span>${esc(`${i.qty}× ${i.name}`)}${i.opt ? `<small>${esc(i.opt)}</small>` : ""}</span><span>${esc(money(i.amount))}</span></div>`).join("")}</div>`;
function cartHTML(d) {                                  // T90: Warenkorb am Handheld, noch nicht gesendet
  return `<div class="kd-top">${esc(d.title || "")}</div><div class="kd-note">${esc(t("status.kunde.cart_note"))}</div>${listHTML(d)}
    <div class="kd-sum"><div class="kd-row total"><span>${esc(t("status.kunde.total", { cur: d.currency }))}</span><b>${esc(money(d.total))}</b></div></div>`;
}
function payHTML(d) {
  const top = `<div class="kd-top">${esc(d.title || "")}</div>`;
  if (d.change == null) {
    return `${top}<div class="kd-pay"><small>${esc(t("status.kunde.to_pay"))}</small><b>${esc(d.currency)} ${esc(money(d.due))}</b>
      ${d.due !== d.total ? `<small>${esc(t("status.kunde.total_of", { total: money(d.total) }))}</small>` : ""}</div>${listHTML(d)}`;
  }
  return `${top}${listHTML(d)}<div class="kd-sum">
    <div class="kd-row total"><span>${esc(t("status.kunde.total", { cur: d.currency }))}</span><b>${esc(money(d.due))}</b></div>
    <div class="kd-row"><span>${esc(t("status.kunde.given"))}</span><span>${esc(money(d.given))}</span></div>
    <div class="kd-row change"><span>${esc(t("status.kunde.change"))}</span><b>${esc(money(d.change))}</b></div>
    <div class="kd-thanks">${esc(t("status.kunde.thanks"))}</div></div>`;
}
function show(d) {
  const sig = JSON.stringify(d);
  if (sig === lastSig) return;
  lastSig = sig;
  $("kd").className = `kd-${d.state === "pay" ? "paying" : d.state === "cart" ? "cart" : "rest"}`;
  $("kd").innerHTML = d.state === "pay" ? payHTML(d) : d.state === "cart" ? cartHTML(d) : idleHTML(d);
}
function offline(key) {
  $("off").hidden = !key;
  if (key) $("off").textContent = t(key);
}
async function poll() {
  if (polling) return;
  polling = true;
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 5000);   // samt Lesen des Inhalts begrenzt
  try {
    if (!dev) { lastSig = ""; $("kd").innerHTML = `<div class="kd-idle"><span>${esc(t("status.kunde.no_device"))}</span></div>`; return; }
    const r = await fetch(`/api/kunde?g=${encodeURIComponent(dev)}`, { headers: { "X-Festpos-UI": "1", "X-Festpos-Lang": I18n.lang },
      cache: "no-store", signal: ctl.signal }).catch(() => null);
    if (!r) { offline("status.kunde.offline"); return; }
    if (r.status === 401 || r.status === 403) { offline("status.kunde.login"); return; }
    if (r.status === 404) { offline("status.kunde.not_paired"); show({ state: "idle" }); return; }
    if (!r.ok) { offline("status.kunde.offline"); return; }
    const d = await r.json().catch(() => null);
    if (!d) { offline("status.kunde.offline"); return; }
    offline("");
    show(d);
  } finally { clearTimeout(timer); polling = false; }
}
(async () => {
  let lang = "";
  try { lang = localStorage.getItem("festpos.admin.lang") || ""; } catch { /* egal */ }
  await I18n.load(lang);
  I18n.apply();
  poll();
  setInterval(poll, 1500);
})();
