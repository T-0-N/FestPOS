/* FestPOS – Bestell-App › Depot (F2, app/depot.py; nur wenn eingeschaltet): Das Depot eines Produkts kommt
   automatisch als eigene Zeile in den Warenkorb (ohne MWST, ohne Bon). «↩ Depot zurück»: Anzahl pro Art, dann
   auszahlen (sofort, braucht den Pi) oder mit der nächsten Bestellung verrechnen (S.depotBack). */
"use strict";

const depotCfg = () => S.boot?.depot || null;
const depotKind = (id) => depotCfg()?.kinds.find((k) => k.id === Number(id)) || null;
const depotOf = (p) => (p && depotCfg() ? depotKind(depotCfg().products[String(p.id)]) : null);
const depotBack = () => (depotCfg() && S.depotBack) || {};
const saveDepot = () => (S.tour ? true : store.set(cartKey("depot"), S.depotBack || null));
// Depot-Zeilen wie auf dem Server (app/depot.py order_lines): pro Art zuerst ausgegeben, dann zurück
function depotLines(lines) {
  const cfg = depotCfg();
  if (!cfg) return [];
  const out = {}, back = depotBack();
  lines.forEach((l) => { const k = depotOf(l.p); if (k) out[k.id] = (out[k.id] || 0) + l.q; });
  return [
    ...cfg.kinds.filter((k) => out[k.id]).map((k) => ({ depot: k.id, name: t("app.depot.out", { name: k.name }), price: k.cents, qty: out[k.id] })),
    ...cfg.kinds.filter((k) => back[k.id] > 0).map((k) => ({ depot: k.id, name: t("app.depot.back_line", { name: k.name }), price: -k.cents, qty: back[k.id], back: true })),
  ];
}
const depotTotal = (lines) => depotLines(lines).reduce((s, d) => s + d.price * d.qty, 0);
const depotTagHTML = (p) => { const k = depotOf(p); return k ? `<span class="depottag">${th("app.depot.tag", { amount: chf(k.cents) })}</span>` : ""; };
function depotRowHTML() {
  if (!depotCfg()?.kinds.length) return "";
  const back = depotLines([]), sum = back.reduce((s, d) => s + d.qty, 0);
  return `<div class="depotrow">${sum ? `<span>${th("app.depot.pending", { count: sum, amount: chf(-depotTotal([])) })}</span>` : "<span></span>"}
    <button class="chip" data-act="depot-open">${th("app.depot.open")}</button></div>`;
}
function depotCartHTML(lines) {
  return depotLines(lines).map((d) => `<div class="row depot"><span class="nm">${esc(d.name)}<small>${th("app.depot.no_vat")}</small>
      ${d.back ? `<button class="link sm" data-act="depot-unback" data-id="${d.depot}">${th("app.depot.unback")}</button>` : ""}</span>
    <span class="dq">${d.qty}×</span><span class="sum">${chf(d.price * d.qty)}</span></div>`).join("");
}

// «↩ Depot zurück»
let DSEL = {}, DKEY = "";                          // Auswahl und Schlüssel (nochmals senden = gleiche Auszahlung)
function openDepot() {
  DSEL = {}; DKEY = uuid();
  openSheet(depotSheetHTML(), { outside: "warn" });
}
function depotSheetHTML() {
  const sum = Object.entries(DSEL).reduce((s, [id, q]) => s + (depotKind(id)?.cents || 0) * q, 0);
  return `<h2>${th("app.depot.title")}</h2><p class="muted">${th("app.depot.hint")}</p>
    ${depotCfg().kinds.map((k) => `<div class="row"><span class="nm">${esc(k.name)}<small>${th("app.depot.each", { amount: chf(k.cents) })}</small></span>
      <div class="qty"><button data-act="depot-sub" data-id="${k.id}" aria-label="${th("app.common.less")}">${ICON.minus}</button>
        <output>${DSEL[k.id] || 0}</output>
        <button data-act="depot-add" data-id="${k.id}" aria-label="${th("app.common.more")}">${ICON.plus}</button></div></div>`).join("")}
    <div class="row" style="border:0"><span class="nm">${th("app.depot.sum")}</span><span class="sum">${chf(sum)}</span></div>
    <div class="actions"><button class="go" data-act="depot-pay" ${sum ? "" : "disabled"}>${th("app.depot.pay", { amount: `${cur()} ${chf(sum)}` })}</button>
      <button class="alt" data-act="depot-offset" ${sum ? "" : "disabled"}>${th("app.depot.offset")}</button>
      <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`;
}
function depotStep(id, d) {
  DSEL[id] = Math.max(0, Math.min(999, (DSEL[id] || 0) + d));
  if (!DSEL[id]) delete DSEL[id];
  DKEY = uuid();                                   // andere Anzahl = andere Auszahlung
  const sh = document.querySelector(".sheet"); if (sh) sh.innerHTML = depotSheetHTML();
}
function depotOffset() {
  if (depotBusy) return;                           // Auszahlung läuft: nicht zusätzlich verrechnen
  const b = { ...(S.depotBack || {}) };
  Object.entries(DSEL).forEach(([id, q]) => { b[id] = (b[id] || 0) + q; });
  S.depotBack = b; saveDepot();
  closeSheet(); renderOrder();
  toast(t("app.depot.offset_done"));
}
function depotUnback(id) {
  const b = { ...(S.depotBack || {}) };
  delete b[id];
  S.depotBack = Object.keys(b).length ? b : null; saveDepot();
  if (document.querySelector(".sheet")) openCart();
  renderOrder();
}
let depotBusy = false;
async function depotPay() {
  if (depotBusy || S.tour) { if (S.tour) closeSheet(); return; }
  const back = { ...DSEL };
  if (!Object.keys(back).length) return;
  depotBusy = true;
  let r = null, j = {};
  try { r = await api("/api/depot/return", { method: "POST", body: JSON.stringify({ key: DKEY, back, test: !!S.test }) }); }
  catch { r = null; }
  depotBusy = false;
  try { j = r ? await r.json() : {}; } catch { j = {}; }
  if (!r?.ok) { toast(typeof j.detail === "string" ? j.detail : t("app.depot.need_server"), true); buzz([60, 40, 60]); return; }
  closeSheet();
  buzz(40);
  toast(t("app.depot.paid", { amount: `${cur()} ${chf(j.cents)}` }));
}
