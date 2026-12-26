/* FestPOS – Bestell-App › Quittung für den Gast und Zahlart (aus / freiwillig / Pflicht). */
"use strict";

// ---------- Quittung für den Gast (Verwaltung › Einstellungen › Kasse: Drucker für Quittungen)
// Unten links an der Kasse: ganze Bestellung (ist schon alles quittiert: Kopie). Bei «Einzeln» pro Person in der Zeile
// «Person 1 · 10.50 ✓». Nur mit Verbindung (die Nummer vergibt der Server) und erst, wenn die Bestellung angekommen ist.
// In der Einführung sichtbar (sie zeigt darauf), antippen geht dort nicht.
const receiptOn = () => !!S.boot?.receipt && !!S.pay && S.pay.status !== "rejected";
function footReceipt() {
  if (!receiptOn() || S.payMode === "part") return "";
  const h = S.pay, done = (h.receipts || []).some((r) => !r.part);
  return `<button class="alt rcpt" id="rcptbtn" data-act="receipt" ${h.status === "sent" ? "" : "disabled"}
    aria-label="${th(done ? "app.receipt.again" : "app.receipt.print")}">${ICON.receipt}<small>${th(done ? "app.receipt.copy_short" : "app.receipt.short")}</small></button>`;
}
function partReceiptBtn(p, i) {
  if (!S.boot?.receipt || S.tour || S.pay?.status !== "sent" || !p.items || !Object.keys(p.items).length) return "";
  return `<button class="link sm rcpt-l" data-act="receipt-part" data-n="${i}">${ICON.receipt}${th(p.receipt ? "app.receipt.copy_short" : "app.receipt.short")}</button>`;
}
// Eine bezahlte Person antippen (Chip oder Liste): Quittung und – bei jeder Person, nicht nur der letzten –
// «Zahlung rückgängig». Nicht mit Quittung (fortlaufende Nummer, Prüfsumme) und nicht mit Karte/TWINT über Payrexx
// (schon abgebucht: Rückerstattung in der Verwaltung); das Fenster sagt warum.
function openPartPerson(n) {
  const P = S.part, p = P.paid[n];
  if (!p) return;
  const no = p.person || n + 1, can = S.boot?.receipt && !S.tour && S.pay?.status === "sent";
  const rc = p.person ? (can ? `<button class="alt" data-act="receipt-split" data-n="${p.person}">${th(p.receipt ? "app.receipt.again" : "app.receipt.print")}</button>` : "")
    : partReceiptBtn(p, n) ? `<button class="alt" data-act="receipt-part" data-n="${n}">${th(p.receipt ? "app.receipt.again" : "app.receipt.print")}</button>` : "";
  const why = p.payment === "voucher" ? t("app.voucher.no_undo", { code: p.voucher || "" }) : p.receipt ? t("app.split.undo_receipt") : p.payrexx ? t("app.split.undo_payrexx") : "";
  const undo = !why && !(S.pay?.tab && S.tabSettling) ? `<button class="alt danger" data-act="part-undo" data-n="${n}">${th("app.split.undo_person", { n: no })}</button>` : "";
  const what = [itemNames(p.items), kindOf(p) ? payLabel(kindOf(p)) : ""].filter(Boolean).join(" · ");
  openSheet(`<h2>${p.person || Object.keys(p.items || {}).length ? th("app.pay.person", { n: no }) : th("app.split.part_payment")} · ${chf(p.amount)}</h2>
    <p class="muted">${esc(what) || th("app.pay.own_title")}</p>${why ? `<p class="muted small">${esc(why)}</p>` : ""}
    <div class="actions">${rc}${undo}<button class="go" data-act="close-sheet">${th("app.status.close")}</button></div>`);
}
// Teilen: Quittung über den Anteil dieser Person (ohne Positionen, MWST anteilig; app/receipts.py)
function receiptSplit(n) {
  const h = S.pay, p = S.part.paid.find((x) => x.person === n);
  if (!h || !p) return;
  if (p.receipt?.id) { printReceipt({ copy_of: p.receipt.id }); return; }
  printReceipt({ share: { person: n, persons: splitPlan().N, amount: p.amount }, payment: kindOf(p) }, (j) => {
    const r = j.receipts?.[0];
    if (r && !j.copy) { p.receipt = { id: r.id, no: r.no }; savePaid(); }
  });
}
function receiptToast(j) {
  const r = j.receipts?.[0] || {};
  const nos = (j.receipts || []).map((x) => (x.no ? String(x.no).padStart(5, "0") : t("app.test.tag"))).join(", ");
  const key = j.copy ? "app.receipt.copy_printing" : r.test ? "app.receipt.test_printing" : "app.receipt.printing";
  let msg = t(key, { no: nos, printer: j.printer || "" });
  const pr = (PST.printers || []).find((x) => x.name === j.printer);
  if (pr && pr.state === "rerouted") msg += " " + t("app.receipt.printer_rerouted", { target: pr.target });
  else if (pr && pr.state === "down") msg += " " + t("app.receipt.printer_down");
  toast(msg, !!pr && pr.state !== "ok");
}
function rememberReceipts(h, j) {
  if (j.copy || !h) return;
  const have = new Set((h.receipts || []).map((x) => x.id));
  const add = (j.receipts || []).filter((x) => !have.has(x.id)).map((x) => ({ id: x.id, no: x.no, part: x.part || null }));
  if (add.length) updateHist(h.id, { receipts: [...(h.receipts || []), ...add] });
}
let rcptBusy = false;
async function printReceipt(body, onDone) {
  const h = S.pay;
  if (!h || rcptBusy) return;
  if (h.status !== "sent") { toast(t("app.receipt.wait_sent"), true); return; }
  if (S.net === "off") { toast(t("app.receipt.offline"), true); return; }
  rcptBusy = true;
  buzz(20);
  try {
    // offener Tisch (tabs.js): Quittung über alle Bestellungen des Tisches, mit der an der Kasse gewählten Zahlart
    const who = h.tab ? { tab_id: h.tab, payment: h.payment || null } : { order_uuid: h.id };
    const r = await api("/api/orders/receipt", { method: "POST", body: JSON.stringify({ ...who, request_id: uuid(), ...body }) });
    let j = {};
    try { j = await r.json(); } catch { /* leer */ }
    if (!r.ok) { toast(typeof j.detail === "string" ? j.detail : t("app.net.error_status", { status: r.status }), true); return; }
    rememberReceipts(h, j);
    if (onDone) onDone(j);
    receiptToast(j);
  } catch {
    setNet("off");
    toast(t("app.receipt.offline"), true);
  } finally {
    rcptBusy = false;
    if (S.view === "pay") { renderPayState(); refreshPanel(); }
  }
}
function receiptWhole() { printReceipt({}); }
function receiptPart(n) {
  const h = S.pay, p = S.part.paid[n];
  if (!h || !p) return;
  if (p.receipt?.id) { printReceipt({ copy_of: p.receipt.id }); return; }
  const items = Object.entries(p.items || {}).map(([id, q]) => {
    const it = h.items.find((i) => i.id === +id);
    return it ? { product_id: it.pid, qty: q, options: it.opt || null } : null;
  }).filter(Boolean);
  if (!items.length) return;
  printReceipt({ items, part: n + 1 }, (j) => {
    const r = j.receipts?.[0];
    if (r && !j.copy) { p.receipt = { id: r.id, no: r.no }; savePaid(); }
  });
}

// ---------- Zahlart (Verwaltung › Einstellungen: aus / freiwillig / Pflicht)
// Ohne Einstellung ändert sich für die Bedienung nichts. Die Zahlart geht mit der Bestellung mit, solange sie noch
// im Gerät wartet, sonst wird sie nachgereicht (auch offline: Warteschlange «payq», wie der Ausgang).
const payModeCfg = () => (["optional", "required"].includes(S.boot?.payment_mode) ? S.boot.payment_mode : "off");
const PAY_KINDS = [["cash", "ledger.pay.cash"], ["card", "ledger.pay.card"], ["twint", "ledger.pay.twint"]];
const payLabel = (v) => (v === "other" ? t("ledger.pay.other") : v === "payrexx" ? t("ledger.pay.payrexx")
  : v === "selfuse" ? t("ledger.pay.selfuse") : v === "voucher" ? t("ledger.pay.voucher") : v === "invoice" ? t("ledger.pay.invoice")
  : t(PAY_KINDS.find(([x]) => x === v)?.[1] || "ledger.pay.none"));
// F1: Eigenverbrauch und Gutscheine (Verwaltung › Kasse › Zusatzfunktionen) – hinter «Mehr …» in der Zahlart
const extras = () => S.boot?.extras || {};
// «Mehr» (Eigenverbrauch, Gutschein): nicht beim Abrechnen eines offenen Tisches – dort lehnt der Server beides ab (R85)
const moreOn = () => !S.pay?.tab && !!(extras().selfuse || extras().vouchers);
// Pflicht: «Nächste Bestellung» erst mit Zahlart (abgelehnte Bestellungen ausgenommen – da gibt es nichts zu kassieren)
const payMissing = () => payModeCfg() === "required" && !!S.pay && !S.pay.payment && S.pay.status !== "rejected" && !S.tour
  && !(S.pay.tabMode && !S.pay.tab)                  // Tisch bleibt offen: bezahlt wird beim Abrechnen
  && !(partState().rest <= 0 && S.part.paid.length && S.part.paid.every((p) => p.payment));   // jede Person mit Zahlart
// T58: «Rechnung» (Konto in der Verwaltung eingetragen): ganze Bestellung, nicht offener Tisch, keine Übung, nichts
// schon teilweise bezahlt. Am Handheld nur der Name – Adresse und QR-Rechnung erstellt der Kassier in der Verwaltung.
const invoiceOn = () => !!S.boot?.invoice && !!S.pay && !S.pay.tab && !S.pay.tabMode && !S.pay.test && !S.tour
  && S.payMode === "change" && !S.part.paid.length && S.pay.payment !== "payrexx";
function invoiceBtn(h) {
  if (!invoiceOn() && h.payment !== "invoice") return "";
  return `<button data-act="pay-invoice" aria-pressed="${h.payment === "invoice" || !!S.inv}" ${h.payment === "invoice" ? "disabled" : ""}>${
    h.payment === "invoice" ? `${th("ledger.pay.invoice")} ✓` : th("ledger.pay.invoice")}</button>`;
}
function invoicePanel() {
  const h = S.pay;
  if (h.payment === "invoice") return `<div class="panel"><p class="inv-done">${th("app.invoice.done", { name: h.invoice_to || "" })}</p>
    <p class="muted">${th("app.invoice.text")}</p></div>`;
  return `<div class="panel"><label class="field">${th("app.invoice.to")}<input id="invname" maxlength="70" autocomplete="off"
      enterkeyhint="done" value="${esc(S.inv?.name || "")}"></label><p class="muted">${th("app.invoice.text")}</p></div>`;
}
function openInvoice() {
  const h = S.pay;
  if (!h || !invoiceOn() || h.payment === "invoice") return;
  if (h.status !== "sent") { toast(t("app.invoice.wait_sent"), true); return; }
  S.inv = { name: "" };
  S.given = "";
  buzz(15);
  refreshPanel();
  const row = $("#payrow"); if (row) row.outerHTML = payRowHTML();
  $("#invname")?.focus();
}
document.addEventListener("input", (e) => {
  if (e.target.id !== "invname" || !S.inv) return;
  S.inv.name = e.target.value;
  const b = $('#payfoot [data-act="invoice-go"]'); if (b) b.disabled = !S.inv.name.trim();
});
let invBusy = false;
async function invoiceGo() {
  const h = S.pay, name = (S.inv?.name || "").trim();
  if (!h || !name || invBusy) return;
  invBusy = true;
  let r = null, j = null;
  try { r = await api("/api/orders/invoice", { method: "POST", body: JSON.stringify({ client_uuid: h.id, name }) }); }
  catch { r = null; }
  invBusy = false;
  if (!r) { toast(t("app.invoice.offline"), true); return; }
  try { j = await r.json(); } catch { j = null; }
  if (!r.ok) { toast(typeof j?.detail === "string" ? j.detail : t("app.net.error_status", { status: r.status }), true); return; }
  payq = payq.filter((x) => x.id !== h.id); store.set("payq", payq);     // eine vorher getippte Zahlart nicht nachreichen
  const o = outbox.find((x) => x.client_uuid === h.id); if (o) { delete o.payment; store.set("outbox", outbox); }
  updateHist(h.id, { payment: "invoice", invoice_to: name });
  S.inv = null;
  buzz(40);
  toast(t("app.invoice.done", { name }));
  closeSheet(); S.input = ""; S.table = null; history.replaceState({ view: "table" }, ""); S.view = "table"; render();
}
function payRowHTML() {
  const h = S.pay, mode = payModeCfg();
  if (!h || h.status === "rejected" || (mode === "off" && !tapOn() && !moreOn() && !invoiceBtn(h))) return "";
  // T13: Karte/TWINT mit NFC (Payrexx) – bezahlt: grün statt Knopf
  const qr = h.payment === "payrexx" ? `<span class="status ok qrdone">${th("app.payrexx.paid_row")}</span>`
    : tapBtn("payrexx-all", t("ledger.pay.payrexx"));
  return `<div class="payrow${mode === "required" && !h.payment ? " need" : ""}" id="payrow">
    <span>${th("app.payment.title")}${mode === "optional" ? ` <small>${th("app.payment.optional")}</small>` : ""}</span>
    ${mode === "off" && !moreOn() && !invoiceBtn(h) ? "" : `<div class="seg">${mode === "off" ? "" : PAY_KINDS.map(([v, k]) => `<button data-act="pay-kind" data-v="${v}" aria-pressed="${h.payment === v && !S.inv}" ${h.payment === "payrexx" || h.payment === "invoice" ? "disabled" : ""}>${th(k)}</button>`).join("")}${invoiceBtn(h)}${moreOn()
      ? `<button data-act="pay-more" aria-pressed="${h.payment === "selfuse" || h.payment === "voucher"}" ${h.payment === "payrexx" ? "disabled" : ""}>${
        h.payment === "selfuse" || h.payment === "voucher" ? `${esc(payLabel(h.payment))} ✓` : th("app.extra.more")}</button>` : ""}</div>`}
    ${qr}
  </div>`;
}
function openPayMore() {
  const h = S.pay;
  if (!h || S.tour || h.payment === "payrexx") return;
  if (h.status !== "sent") { toast(t("app.extra.wait_sent"), true); return; }
  const x = extras();
  openSheet(`<h2>${th("app.extra.title")}</h2><div class="actions">
    ${x.vouchers && !h.tab ? `<button class="alt" data-act="voucher-open">${th("app.voucher.open")}<br><small class="muted">${th("app.voucher.open_sub")}</small></button>` : ""}
    ${x.selfuse && !h.tab ? `<button class="alt" data-act="selfuse-open">${th("app.selfuse.open")}<br><small class="muted">${th("app.selfuse.open_sub")}</small></button>` : ""}
    <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`);
}
// Eigenverbrauch: ganze Bestellung, nur mit Verbindung (Kontingent prüft der Server)
const SELFUSE = { helpers: null, pick: null };
async function openSelfuse() {
  const h = S.pay;
  if (!h) return;
  SELFUSE.pick = null; SELFUSE.helpers = null;
  if (extras().selfuse_quota) {
    try {
      const r = await api("/api/phone/helpers");
      if (!r.ok) throw new Error(r.status);
      SELFUSE.helpers = (await r.json()).helpers || [];
    } catch { toast(t("app.selfuse.offline"), true); return; }
  }
  openSheet(selfuseHTML(), { outside: "warn" });
}
function selfuseHTML() {
  const h = S.pay, list = SELFUSE.helpers;
  const left = (x) => (x.left.length ? x.left.map((l) => t("app.selfuse.left", { cat: l.category, left: l.left, of: l.of })).join(", ") : t("app.selfuse.no_quota"));
  return `<h2>${th("app.selfuse.title")}</h2><p class="muted">${th("app.selfuse.text")}</p>
    <div class="row"><span class="nm">${th("app.selfuse.order", { no: String(h.order_id || "").padStart(4, "0") })}</span><span class="sum">${chf(h.total ?? 0)}</span></div>
    ${list ? (list.length ? list.map((x) => `<div class="row"><span class="nm">${esc(x.name)}<small>${esc([x.group, left(x)].filter(Boolean).join(" · "))}</small></span>
        <button class="chip" data-act="selfuse-pick" data-id="${x.id}" aria-pressed="${SELFUSE.pick === x.id}">${th("app.selfuse.pick")}</button></div>`).join("")
        : `<p class="muted">${th("app.selfuse.none")}</p>`)
      : `<label class="field">${th("app.selfuse.name")}<input id="selfusename" maxlength="60" placeholder="${th("app.selfuse.name_ph")}" autocomplete="off"></label>`}
    <div class="actions"><button class="go" data-act="selfuse-go" ${list && !SELFUSE.pick ? "disabled" : ""}>${list && SELFUSE.pick
      ? th("app.selfuse.go_for", { name: list.find((x) => x.id === SELFUSE.pick)?.name || "" }) : th("app.selfuse.go")}</button>
      <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`;
}
function selfusePick(id) {
  SELFUSE.pick = id; buzz(8);
  const sh = document.querySelector(".sheet"); if (sh) sh.innerHTML = selfuseHTML();
}
async function selfuseGo() {
  const h = S.pay;
  if (!h) return;
  const body = { client_uuid: h.id, helper_id: SELFUSE.pick || null, name: $("#selfusename")?.value.trim() || "" };
  let r;
  try { r = await api("/api/orders/selfuse", { method: "POST", body: JSON.stringify(body) }); } catch { toast(t("app.selfuse.offline"), true); return; }
  let j = null; try { j = await r.json(); } catch { /* egal */ }
  if (!r.ok) { toast(typeof j?.detail === "string" ? j.detail : t("app.net.error_status", { status: r.status }), true); return; }
  payq = payq.filter((x) => x.id !== h.id); store.set("payq", payq);     // eine vorher getippte Zahlart nicht nachreichen
  updateHist(h.id, { payment: "selfuse" });
  closeSheet(); buzz(15);
  toast(t("app.selfuse.done"));
  const row = $("#payrow"); if (row) row.outerHTML = payRowHTML();
}
// Gutschein (F1): QR scannen oder Code tippen -> Vorschau -> einlösen. Eingelöst ist er eine Teilzahlung (wie bei
// «Teilen/Einzeln»), die der Server angelegt hat: der Rest wird normal bezahlt.
// key: Schlüssel der Einlösung (vom Handheld) – bleibt für dieselbe Bestellung und denselben Code gleich: kam die
// Antwort nicht an, meldet «nochmals» dieselbe Einlösung (auch nach Schliessen und Öffnen des Blatts), statt den
// Gutschein als eingelöst abzulehnen
// keys: Schlüssel einer Einlösung ohne Antwort, pro Bestellung und Gutschein («nochmals» bucht nicht doppelt, auch
// wenn dazwischen bei einer anderen Bestellung eingelöst wurde)
const VCH = { code: "", info: null, keys: {} };
// Code wie der Server ihn liest (app/vouchers.py norm): «gs abcd-efgh», «GSABCDEFGH» … -> GS-ABCD-EFGH
function vchNorm(code) {
  let c = code.trim().toUpperCase();
  if (c.includes(":")) c = c.slice(c.lastIndexOf(":") + 1);
  c = c.replace(/[^\p{L}\p{N}]/gu, "").replace(/0/g, "O").replace(/1/g, "I");
  if (c.length === 10 && c.startsWith("GS")) c = c.slice(2);
  return c.length === 8 ? `GS-${c.slice(0, 4)}-${c.slice(4)}` : code.trim().toUpperCase();
}
const vchFor = (id, code) => `${id}|${vchNorm(code)}`;   // dieselbe Einlösung in jeder Schreibweise
function openVoucher() {
  VCH.code = ""; VCH.info = null;
  openSheet(voucherHTML(), { outside: "warn" });
}
function voucherHTML() {
  const i = VCH.info, v = i?.voucher;
  const what = v ? (v.kind === "value" ? t("app.voucher.value", { amount: chf(v.value_cents), left: chf(v.left_cents) })
    : t("app.voucher.product", { name: v.product || "?" })) : "";
  return `<h2>${th("app.voucher.title")}</h2>
    <div class="actions"><button class="alt" data-act="voucher-scan">${th("app.voucher.scan")}</button></div>
    <label class="field">${th("app.voucher.code")}<input id="vchcode" value="${esc(VCH.code)}" maxlength="20" autocapitalize="characters"
      autocomplete="off" spellcheck="false" placeholder="GS-XXXX-XXXX"></label>
    ${v ? `<div class="row"><span class="nm">${esc(what)}${v.note ? `<small>${esc(v.note)}</small>` : ""}</span></div>
      <div class="row"><span class="nm">${th("app.voucher.counts")}</span><span class="sum">${chf(i.cents)}</span></div>
      <div class="row"><span class="nm">${th(v.kind === "value" ? "app.voucher.left_after" : "app.voucher.open_after")}</span>
        <span class="sum">${chf(v.kind === "value" ? i.left_after : i.open_after)}</span></div>` : ""}
    <div class="actions"><button class="go" data-act="${v ? "voucher-go" : "voucher-check"}">${v ? th("app.voucher.go", { amount: chf(i.cents) })
      : th("app.voucher.check")}</button><button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`;
}
async function voucherCall(path, redeem = false) {
  const h = S.pay;
  VCH.code = ($("#vchcode")?.value || VCH.code).trim();
  if (!h || !VCH.code) return null;
  const body = { code: VCH.code, client_uuid: h.id };
  if (redeem) {
    const want = vchFor(h.id, VCH.code);
    body.key = VCH.keys[want] ||= `gs-${uuid()}`;
  }
  let r;
  try { r = await api(path, { method: "POST", body: JSON.stringify(body) }); }
  catch { toast(t("app.selfuse.offline"), true); return null; }
  let j = null; try { j = await r.json(); } catch { /* egal */ }
  if (!r.ok) { toast(typeof j?.detail === "string" ? j.detail : t("app.net.error_status", { status: r.status }), true); return null; }
  return j;
}
async function voucherCheck() {
  const j = await voucherCall("/api/orders/voucher/check");
  if (!j) return;
  VCH.info = j;
  const sh = document.querySelector(".sheet"); if (sh) sh.innerHTML = voucherHTML();
}
async function voucherGo() {
  const sent = S.pay?.id;                          // die Bestellung, für die der Server einlöst
  const j = await voucherCall("/api/orders/voucher", true);
  if (!j) return;                                  // offline: der Schlüssel bleibt – «nochmals» bucht nicht doppelt
  for (const [k, v] of Object.entries(VCH.keys)) if (v === j.key) delete VCH.keys[k];   // nur diese Einlösung
  // nur die eingelöste Bestellung, nie eine andere (die gerade offene, wenn sie aus dem Verlauf gefallen ist)
  const h = history_.find((x) => x.id === sent) || (S.pay?.id === sent ? S.pay : null), items = {};
  if (j.kind === "product") {                       // Produktgutschein: ein Stück dieser Position gilt als bezahlt
    const it = h?.items?.find((x) => x.pid === j.product_id);
    if (it) items[it.id] = 1;
  }
  const part = { amount: j.cents, items, payment: "voucher", key: j.key, voucher: j.code };
  if ((h?.paid || []).some((x) => x.key === j.key) || (S.pay?.id === sent && S.part?.paid?.some((x) => x.key === j.key))) {
    closeSheet(); toast(t("app.voucher.done", { amount: chf(j.cents) })); return;     // schon eingetragen
  }
  if (S.pay?.id !== sent) {                        // inzwischen eine andere Bestellung offen: bei der eingelösten buchen
    // nicht mehr im Verlauf: nichts senden (eine leere Liste nähme ihre Teilzahlungen zurück); der Gutschein
    // ist auf dem Server gebucht und bleibt
    if (h) { updateHist(sent, { paid: [...(h.paid || []), part] }); if (!h.tabMode) queueParts(sent); }
    toast(t("app.voucher.done", { amount: chf(j.cents) }));
    return;
  }
  S.part.paid.push(part);
  savePaid();
  closeSheet(); buzz(15);
  toast(t("app.voucher.done", { amount: chf(j.cents) }));
  refreshPanel();
  const row = $("#payrow"); if (row) row.outerHTML = payRowHTML();
}
// Scanner (Tisch-QR) für einen Gutschein: «festpos-gutschein:GS-…» oder nur der Code
function voucherScan() {
  closeSheet();
  scanFor = (raw) => {
    const m = /GS-?[A-Z0-9]{4}-?[A-Z0-9]{4}/i.exec(String(raw || ""));
    if (!m) return false;
    VCH.code = m[0].toUpperCase();
    setTimeout(() => { openSheet(voucherHTML(), { outside: "warn" }); voucherCheck(); }, 80);
    return true;
  };
  startScan();
}
function setPayment(v) {
  const h = S.pay;
  if (S.inv) { S.inv = null; refreshPanel(); }      // «Rechnung» gewählt, dann doch bar: zurück zum Rückgeld
  if (!h || S.tour || h.payment === v || h.payment === "payrexx" || h.payment === "invoice") return;   // Karte/TWINT bestätigt: bleibt (Server ebenso)
  updateHist(h.id, { payment: v });
  buzz(15);
  const o = outbox.find((x) => x.client_uuid === h.id);
  if (o) { o.payment = v; store.set("outbox", outbox); }          // geht mit der Bestellung mit
  else if (h.status === "sent" && !h.tab) queuePay(h.id, v);       // offener Tisch: Zahlart geht mit der Zahlung
  const row = $("#payrow"); if (row) row.outerHTML = payRowHTML();
}
// Einzeln gewählt und noch etwas offen (auch wenn noch niemand bezahlt hat)
const partOpen = () => S.view === "pay" && (S.payMode === "part" || S.part.paid.length > 0) && !!S.pay
  && S.pay.status !== "rejected" && !S.tour && partState().rest > 0;
// Einzeln begonnen (jemand hat bezahlt oder etwas ist gewählt) und noch etwas offen
const partBusy = () => partOpen() && (S.part.paid.length > 0 || Object.keys(S.part.sel).length > 0);
function askLeavePart(act) {
  buzz([40, 30, 40]);
  document.querySelectorAll(".toast").forEach((e) => e.remove());   // Hinweis würde die Knöpfe verdecken
  openSheet(`<h2>${th("app.pay.leave_title")}</h2>
    <p>${th("app.pay.leave_text", { cur: cur(), amount: chf(partState().rest) })}</p>
    <div class="actions"><button class="go" data-act="close-sheet">${th("app.pay.leave_back")}</button>
      <button class="alt" data-act="${act}" data-force="1">${th("app.pay.leave_anyway")}</button></div>`);
}
function needPayment() {
  buzz([40, 30, 40]);
  toast(t("app.payment.choose_first"), true);
  const row = $("#payrow");
  if (row) { row.classList.remove("nudge"); void row.offsetWidth; row.classList.add("nudge"); }
}
function queuePay(id, payment) {
  payq = [...payq.filter((x) => x.id !== id), { id, payment }];
  store.set("payq", payq);
  flushPay();
}
let payFlushing = false, payTimer = null;
async function flushPay() {
  if (payFlushing || !payq.length) return;
  payFlushing = true;
  clearTimeout(payTimer);
  try {
    while (payq.length) {
      const p = payq[0];
      let r;
      try { r = await api("/api/orders/payment", { method: "POST", body: JSON.stringify({ client_uuid: p.id, payment: p.payment }) }); }
      catch { break; }
      if (r.status >= 500 || [403, 408, 429].includes(r.status)) break;   // Ausfall, Zertifikat: später nochmals
      if (!r.ok) {                                   // schon abgeschlossen oder unbekannt: nicht endlos wiederholen
        let msg = t("app.net.error_status", { status: r.status });
        try { const j = await r.json(); if (typeof j.detail === "string") msg = j.detail; } catch { /* egal */ }
        toast(t("app.payment.not_saved", { msg }), true);
      }
      payq = payq.filter((x) => x !== p);           // nur diesen Eintrag (inzwischen neu gewählt: der bleibt)
      store.set("payq", payq);
    }
  } finally {
    payFlushing = false;
    if (payq.length) payTimer = setTimeout(flushPay, 5000);
  }
}

// ---------- Trinkgeld (Verwaltung › Einstellungen › Kasse, app/tips.py)
// Unter dem Ziffernblock «+ Trinkgeld» (Rückgeld, Teilen, Einzeln). Es gehört zur Bestellung: h.tips = [{k, a, x}],
// k = c (Rückgeld) | s<n> (Teilen, n-tes Trinkgeld) | p<n> (Einzeln, fester Schlüssel der Zahlung, siehe partTk),
// a = Rappen, x = mit Payrexx bezahlt
// (steht dort im Betrag). Der Pi bekommt die Summe ohne Payrexx – nachgereicht wie die Zahlart (Warteschlange «tipq»).
const TIP_MAX = 100000;
const tipOn = () => !!S.boot?.tips && !!S.pay && S.pay.status !== "rejected" && !S.tour;
const tipsOf = (h) => h?.tips || [];
const tipOf = (k) => tipsOf(S.pay).find((x) => x.k === k);
const tipAt = (k) => tipOf(k)?.a || 0;
const tipSum = (h, withPayrexx = true) => tipsOf(h).reduce((s, x) => s + (withPayrexx || !x.x ? x.a : 0), 0);
function setTip(k, a, payrexx = false) {
  const h = S.pay;
  if (!h || S.tour) return;
  const list = tipsOf(h).filter((x) => x.k !== k);
  if (a > 0) list.push(payrexx ? { k, a, x: 1 } : { k, a });
  updateHist(h.id, { tips: list });
  if (!h.tab) queueTip(h.id, tipSum(h, false));      // offener Tisch: Trinkgeld geht mit der Zahlung
  const bon = $("#bon"); if (bon && S.view === "pay") bon.outerHTML = bonHTML();   // «Trinkgeld …» unter dem Total
}
// Einzeln: fester Trinkgeld-Schlüssel für die Person, die gerade zahlt – eine Nummer nach der höchsten schon vergebenen.
// Die Zahlung behält ihn (p.tk); nach «rückgängig» einer früheren Person bekommt die nächste so nie einen Schlüssel, der
// schon zu einer Zahlung gehört (deren Trinkgeld erschiene sonst nochmals). Ohne tk (ältere Einträge): die Position.
function partTk(paid = S.part?.paid || []) {
  const n = paid.reduce((m, p, i) => {
    const k = p.tk || (p.person ? "" : `p${i + 1}`);
    return /^p\d+$/.test(k) ? Math.max(m, +k.slice(1)) : m;
  }, 0);
  return `p${n + 1}`;
}
// Teilen: Trinkgeld pro Person «s<Person>» (fest an der Person, auch nach «rückgängig» einer anderen)
// Wofür gilt «+ Trinkgeld» gerade: Platz, Betrag ohne Trinkgeld, eingetippter Betrag
function tipCtx() {
  if (S.payMode === "split") {
    const n = S.splitStep || splitPlan().next || 1;
    return { k: `s${n}`, due: splitPlan().persons.find((p) => p.n === n)?.amount || 0, given: S.splitGiven };
  }
  if (S.payMode === "part" && partStep() === "pay") return { k: partTk(), due: partSel().amount, given: S.part.given };
  return { k: "c", due: partState().rest, given: S.given };
}
// Zeile «inkl. Trinkgeld 1.00 ✓» unter Gegeben/Rückgeld und der Knopf unter dem Ziffernblock
function tipLine(k) {
  const x = k && tipOf(k);
  if (!tipOn() || !x) return "";
  return x.x ? `<p class="tipline">${th("app.tip.included_paid", { amount: chf(x.a) })}</p>`
    : `<button class="link sm tipline" data-act="tip">${th("app.tip.included", { amount: chf(x.a) })}</button>`;
}
function tipBtn(k) {
  if (!tipOn() || (k && tipOf(k)) || (k === "c" && S.pay.payment === "payrexx")) return "";
  return `<button class="alt part-btn tip-btn" data-act="tip">${th("app.tip.add")}</button>`;
}
function openTip() {
  const c = tipCtx(), a = tipAt(c.k);
  S.tipEdit = { k: c.k, due: c.due, given: parseEntry(c.given || ""), v: a ? (a / 100).toFixed(2).replace(/\.00$/, "") : "" };
  openSheet(tipSheet());
}
function tipSheet() {
  const E = S.tipEdit, v = parseEntry(E.v || ""), up = Math.floor(E.due / 100) * 100 + 100 - E.due;
  const exact = E.given > E.due ? E.given - E.due : 0;
  const chip = (val, label) => `<button class="chip wide" data-act="tip-set" data-v="${val}" aria-pressed="${v === val}">${label}</button>`;
  const rest = E.given ? E.given - E.due - v : null;
  const out = rest == null ? `<div class="c-out ${v ? "good" : "none"}"><span>${th("app.tip.with_total")}</span><b>${chf(E.due + v)}</b></div>`
    : rest >= 0 ? `<div class="c-out good"><span>${th("app.tip.change_after")}</span><b>${chf(rest)}</b></div>`
    : `<div class="c-out short"><span>${th("app.pay.missing")}</span><b>${chf(-rest)}</b></div>`;
  const ok = v > 0 && v <= TIP_MAX;
  return `<div id="tipsheet"><h2>${th("app.tip.title")}</h2>
    <p class="muted">${E.given ? th("app.tip.sub_given", { total: chf(E.due), given: chf(E.given) }) : th("app.tip.sub", { total: chf(E.due) })}</p>
    <div class="tipgrid">${chip(up, th("app.tip.round", { amount: chf(E.due + up), tip: chf(up) }))}
      ${exact && exact !== up ? chip(exact, th("app.tip.exact", { given: chf(E.given), tip: chf(exact) })) : ""}
      ${[100, 200, 500].map((x) => `<button class="chip" data-act="tip-plus" data-v="${x}">+${x / 100}</button>`).join("")}</div>
    <div class="calc"><div class="c-given"><span>${th("app.tip.amount")}</span><output>${esc(E.v || "")}</output></div>${out}</div>
    ${keypad("tip")}
    <div class="actions"><button class="go" data-act="tip-ok" ${ok ? "" : "disabled"}>${ok ? th("app.tip.ok", { amount: chf(v) }) : th("app.tip.enter")}</button>
      <button class="alt" data-act="tip-none">${th("app.tip.none")}</button></div></div>`;
}
function refreshTip() { const el = $("#tipsheet"); if (el && S.tipEdit) el.outerHTML = tipSheet(); }
function tipPick(cents, add) {
  const E = S.tipEdit;
  if (!E) return;
  const v = Math.min(TIP_MAX, (add ? parseEntry(E.v || "") : 0) + cents);
  E.v = (v / 100).toFixed(2).replace(/\.00$/, "");
  buzz();
  refreshTip();
}
function tipDone(none) {
  const E = S.tipEdit;
  if (!E) return;
  const v = none ? 0 : parseEntry(E.v || "");
  if (v > TIP_MAX) return;
  setTip(E.k, v);
  S.tipEdit = null;
  closeSheet();
  buzz(30);
  refreshPanel();
}
// Teilzahlungen einer sofort kassierten Bestellung an den Server: jeweils alle, die am Handy gelten –
// was fehlt, nimmt der Server zurück. Nachgereicht wie Zahlart und Trinkgeld (Warteschlange «partq»).
const payKey = () => randKey("p");
function queueParts(id) {
  partq = [...partq.filter((x) => x !== id), id];
  store.set("partq", partq);
  if (partFlushing) partAgain.add(id);
  flushParts();
}
let partFlushing = false, partTimer = null;
const partAgain = new Set();       // während des Sendens weiter kassiert: nicht aus partq nehmen, gleich nochmals senden
async function flushParts() {
  if (partFlushing || !partq.length) return;
  partFlushing = true;
  clearTimeout(partTimer);
  let failed = false;
  try {
    for (const id of [...partq]) {
      if (outbox.some((o) => o.client_uuid === id)) continue;       // Bestellung noch unterwegs: danach
      const h = history_.find((x) => x.id === id);
      if (!h) {                                      // nicht mehr im Verlauf: nie eine leere Liste senden – sie
        partq = partq.filter((x) => x !== id);       // nähme die Teilzahlungen dieser Bestellung zurück
        store.set("partq", partq);
        continue;
      }
      partAgain.delete(id);
      const payments = (h.paid || []).map((p, i) => ({ key: p.key, amount_cents: p.amount, payment: p.payment || null,
        tip_cents: tipsOf(h).find((x) => x.k === (p.tk || (p.person ? `s${p.person}` : `p${i + 1}`)))?.a || 0,
        person: p.person || (Object.keys(p.items || {}).length ? i + 1 : null),
        items: Object.keys(p.items || {}).length ? p.items : null })).filter((p) => p.key);
      let r;
      try { r = await api("/api/orders/payments", { method: "POST", body: JSON.stringify({ client_uuid: id, payments }) }); }
      catch { failed = true; break; }
      if (r.status >= 500 || [403, 408, 429].includes(r.status)) { failed = true; break; }   // Ausfall: später nochmals
      if (!r.ok) {                                   // abgeschlossen, unbekannt oder zu viel: nicht endlos wiederholen
        let msg = t("app.net.error_status", { status: r.status });
        try { const j = await r.json(); if (typeof j.detail === "string") msg = j.detail; } catch { /* egal */ }
        toast(t("app.split.not_saved", { msg }), true);
      }
      if (partAgain.has(id)) continue;               // gesendet war der alte Stand: die neue Zahlung muss noch hin
      partq = partq.filter((x) => x !== id);
      store.set("partq", partq);
    }
  } finally {
    partFlushing = false;
    const soon = !failed && partq.some((x) => partAgain.has(x));
    if (partq.length) partTimer = setTimeout(flushParts, soon ? 0 : 5000);
  }
}
function queueTip(id, cents) {
  tipq = [...tipq.filter((x) => x.id !== id), { id, cents }];
  store.set("tipq", tipq);
  flushTip();
}
let tipFlushing = false, tipTimer = null;
async function flushTip() {
  if (tipFlushing || !tipq.length) return;
  tipFlushing = true;
  clearTimeout(tipTimer);
  try {
    for (const p of [...tipq]) {
      if (outbox.some((o) => o.client_uuid === p.id)) continue;      // Bestellung noch unterwegs: danach nachreichen
      let r;
      try { r = await api("/api/orders/tip", { method: "POST", body: JSON.stringify({ client_uuid: p.id, tip_cents: p.cents }) }); }
      catch { break; }
      if (r.status >= 500 || [403, 408, 429].includes(r.status)) break;   // Ausfall, Zertifikat: später nochmals
      if (!r.ok) {                                   // schon abgeschlossen oder abgelehnt: nicht endlos wiederholen
        let msg = t("app.net.error_status", { status: r.status });
        try { const j = await r.json(); if (typeof j.detail === "string") msg = j.detail; } catch { /* egal */ }
        toast(t("app.tip.not_saved", { msg }), true);
      }
      tipq = tipq.filter((x) => x !== p);           // nur diesen Eintrag (inzwischen geändert: der neue bleibt)
      store.set("tipq", tipq);
    }
  } finally {
    tipFlushing = false;
    if (tipq.length) tipTimer = setTimeout(flushTip, 5000);
  }
}
