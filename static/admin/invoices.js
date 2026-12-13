/* FestPOS – Verwaltung: Rechnungen mit QR-Zahlteil (T58). Karte «Rechnungen» im Tagesabschluss (offene Posten, bezahlt,
   stornieren, Abgleich mit camt.054, Konto und Adresse nur Admin) und «Rechnung erstellen» im Bestell-Dialog. */
import { $, api, can, chf, download, esc, fmtDate, guard, toast, wordOf } from "./core.js";
import { watchForm } from "./savebar.js";
import { editDialog } from "./dlg.js";

const STATUS = { open: "admin.invoice.st_open", paid: "admin.invoice.st_paid", cancelled: "admin.invoice.st_cancelled" };
let FILTER = "open";

export function invoiceCard() {
  return `<div class="card" id="invcard"><div class="card-head"><h3>${th("admin.invoice.title")}</h3>
      <select id="inv-filter" aria-label="${th("admin.invoice.filter")}">${["open", "paid", "cancelled", "all"].map((k) =>
        `<option value="${k}" ${k === FILTER ? "selected" : ""}>${th(k === "all" ? "admin.invoice.f_all" : STATUS[k])}</option>`).join("")}</select></div>
    <p class="hint">${th("admin.invoice.hint")}</p>
    <div id="inv-list" class="hint">${th("admin.common.loading")}</div>
    <div class="form"><label class="btn" for="inv-camt">${th("admin.invoice.camt_btn")}</label>
      <input type="file" id="inv-camt" accept=".xml,application/xml,text/xml" hidden></div>
    <div id="inv-camt-out"></div>
    <p class="hint">${th("admin.invoice.camt_hint")}</p>
    ${can("admin") ? `<details id="inv-cfg"><summary>${th("admin.invoice.cfg_title")}</summary><div id="inv-cfg-body">${th("admin.common.loading")}</div></details>` : ""}
    <p class="hint">${th("admin.invoice.notice")}</p></div>`;
}

const pdfName = (id) => `festpos-rechnung-${id}.pdf`;
const cap = (s) => (s ? s.charAt(0).toLocaleUpperCase() + s.slice(1) : s);

let listSeq = 0;                                       // nur die Antwort der letzten Abfrage (Filter) zeigen
const localDay = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
async function loadList() {
  if (!$("#inv-list")) return;
  const mine = ++listSeq;
  const d = await guard(() => api("GET", `/invoices?status=${FILTER}`));
  const box = $("#inv-list");                           // nach dem Warten: das aktuelle Element
  if (!d || mine !== listSeq || !box) return;
  box.className = "";
  box.innerHTML = `${!d.ready ? `<div class="warnbox">${th("admin.invoice.not_ready")}</div>` : ""}
    <p>${th("admin.invoice.open_sum", { count: d.open.count, amount: chf(d.open.cents) })}</p>
    ${d.invoices.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.invoice.col_no")}</th>
      <th>${th("admin.invoice.col_to")}</th><th class="num">${th("admin.invoice.col_amount")}</th><th>${th("admin.invoice.col_due")}</th>
      <th>${th("admin.invoice.col_state")}</th><th></th></tr></thead><tbody>
      ${d.invoices.map((r) => `<tr data-inv="${r.id}"><td class="nowrap"><b>${r.id}</b><br><small>${esc(fmtDate(r.created_at.slice(0, 10)))}</small></td>
        <td>${esc(r.to_name)}<br><small>${esc(`${r.to_zip} ${r.to_town}`)}</small>${r.tab_label
          ? `<br><small>${esc(t("admin.invoice.of_tab", { word: cap(wordOf(d).one), table: r.tab_label }))}</small>` : ""}</td>
        <td class="num">${chf(r.amount_cents)}</td>
        <td class="nowrap">${esc(fmtDate(r.due_date))}</td>
        <td><span class="status ${r.status === "paid" ? "ok" : r.status === "cancelled" ? "" : r.overdue ? "bad" : "pending"}">${th(r.overdue ? "admin.invoice.st_overdue" : STATUS[r.status])}</span>
          ${r.status === "open" && r.payrexx_paid ? `<br><small class="err">${th("admin.invoice.payrexx_paid")}</small>` : ""}
          ${r.status === "paid" ? `<br><small>${esc(fmtDate(r.paid_at))}${r.paid_cents !== r.amount_cents ? ` · ${chf(r.paid_cents)}` : ""}</small>` : ""}
          ${r.reminders ? `<br><small data-inv-reminded>${th("admin.invoice.reminded", { count: r.reminders, date: fmtDate(r.reminded_at.slice(0, 10)) })}</small>` : ""}</td>
        <td class="acts"><button type="button" class="btn sm" data-inv-pdf="${r.id}">${th("admin.invoice.pdf")}</button>
          ${r.status === "open" ? `<button type="button" class="btn sm" data-inv-paid="${r.id}">${th("admin.invoice.paid_btn")}</button>
            <button type="button" class="btn sm" data-inv-remind="${r.id}">${th("admin.invoice.remind_btn")}</button>
            <button type="button" class="btn sm danger" data-inv-cancel="${r.id}">${th("admin.invoice.cancel_btn")}</button>` : ""}
          ${r.status === "paid" ? `<button type="button" class="btn sm" data-inv-reopen="${r.id}">${th("admin.invoice.reopen_btn")}</button>` : ""}</td></tr>`).join("")}
      </tbody></table></div>` : `<p class="hint">${th("admin.invoice.none")}</p>`}`;
}

function paidDialog(id) {
  const today = localDay();                            // Ortszeit, nicht UTC (kurz nach Mitternacht)
  editDialog({
    title: th("admin.invoice.paid_title", { no: id }),
    saveLabel: th("admin.invoice.paid_btn"),
    body: `<div class="form" id="invpaid"><label>${th("admin.invoice.paid_at")}<input name="at" type="date" value="${today}" required></label>
      <label>${th("admin.invoice.paid_amount")}<input name="amount" inputmode="decimal" placeholder="${th("admin.invoice.paid_amount_ph")}" style="width:110px"></label>
      <label>${th("admin.invoice.paid_note")}<input name="note" maxlength="200" style="width:220px"></label></div>`,
    onSave: async (f) => {
      const raw = f.amount.value.trim().replace(",", ".");
      if (raw && !/^\d+(\.\d{1,2})?$/.test(raw)) { toast(t("admin.invoice.amount_bad"), true); return false; }
      const body = { paid_at: f.at.value, note: f.note.value.trim(), ...(raw ? { paid_cents: Math.round(parseFloat(raw) * 100) } : {}) };
      const ok = await guard(() => api("PUT", `/invoices/${id}/paid`, body), t("admin.common.saved"));
      if (ok) loadList();
      return !!ok;
    },
  });
}

async function loadConfig() {
  const box = $("#inv-cfg-body");
  const d = await guard(() => api("GET", "/invoices/config"));
  if (!d || !box) return;
  const c = d.config || { country: "CH", days: 30 };
  const inp = (k, lab, attrs = "") => `<label>${th(lab)}<input name="${k}" value="${esc(c[k] ?? "")}" ${attrs}></label>`;
  box.innerHTML = `<p class="hint">${th("admin.invoice.cfg_hint")}</p>
    <div class="form" id="inv-cfg-f">
      ${inp("iban", "admin.invoice.iban", 'maxlength="34" style="width:250px" required')}
      ${inp("name", "admin.invoice.name", 'maxlength="70" required')}
      ${inp("street", "admin.invoice.street", 'maxlength="70"')}
      ${inp("house_no", "admin.invoice.house_no", 'maxlength="16" style="width:70px"')}
      ${inp("zip", "admin.invoice.zip", 'maxlength="16" style="width:80px" required')}
      ${inp("town", "admin.invoice.town", 'maxlength="35" required')}
      ${inp("country", "admin.invoice.country", 'maxlength="2" style="width:50px"')}
      ${inp("days", "admin.invoice.days", 'type="number" min="0" max="180" style="width:70px"')}
      ${inp("ref_prefix", "admin.invoice.ref_prefix", 'maxlength="10" style="width:110px"')}
      <label style="flex:1;min-width:220px">${th("admin.invoice.text")}<textarea name="text" maxlength="300" rows="2">${esc(c.text || "")}</textarea></label>
      <button type="button" class="btn" id="inv-cfg-save">${th("admin.common.save")}</button></div>
    <p class="hint" id="inv-cfg-kind">${d.config ? th(d.qr_iban ? "admin.invoice.kind_qrr" : "admin.invoice.kind_scor") : ""}</p>`;
  const w = watchForm($("#inv-cfg-f"), $("#inv-cfg-save"));
  $("#inv-cfg-save").addEventListener("click", async (e) => {
    const f = (k) => $(`#inv-cfg-f [name=${k}]`).value.trim();
    const body = { iban: f("iban"), name: f("name"), street: f("street"), house_no: f("house_no"), zip: f("zip"), town: f("town"),
      country: (f("country") || "CH").toUpperCase(), days: Number(f("days") || 30), ref_prefix: f("ref_prefix"), text: f("text") };
    const r = await guard(() => api("PUT", "/invoices/config", body), t("admin.common.saved"));
    if (r) { w?.saved([], e); $("#inv-cfg-kind").textContent = t(r.qr_iban ? "admin.invoice.kind_qrr" : "admin.invoice.kind_scor"); loadList(); }
  });
}

export function bindInvoices() {
  const card = $("#invcard");
  if (!card) return;
  loadList();
  $("#inv-filter").addEventListener("change", (e) => { FILTER = e.target.value; loadList(); });
  card.addEventListener("click", async (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.invPdf) return download(`/invoices/${b.dataset.invPdf}/pdf`, pdfName(b.dataset.invPdf));
    if (b.dataset.invPaid) return paidDialog(Number(b.dataset.invPaid));
    if (b.dataset.invRemind && confirm(t("admin.invoice.remind_ask", { no: b.dataset.invRemind }))) {
      const id = b.dataset.invRemind;
      if (await guard(() => api("POST", `/invoices/${id}/reminder`), t("admin.invoice.remind_done"))) {
        await download(`/invoices/${id}/pdf?erinnerung=1`, `festpos-erinnerung-${id}.pdf`);
        loadList();
      }
    }
    if (b.dataset.invReopen && confirm(t("admin.invoice.reopen_q", { no: b.dataset.invReopen }))) {
      if (await guard(() => api("PUT", `/invoices/${b.dataset.invReopen}/open`), t("admin.common.saved"))) loadList();
    }
    if (b.dataset.invCancel) {
      const why = prompt(t("admin.invoice.cancel_q", { no: b.dataset.invCancel }));
      if (why === null) return;
      if (await guard(() => api("PUT", `/invoices/${b.dataset.invCancel}/cancel`, { reason: why.trim() }), t("admin.invoice.cancelled"))) loadList();
    }
  });
  $("#inv-camt").addEventListener("change", async (e) => {
    const file = e.target.files[0];
    e.target.value = "";
    if (!file) return;
    const fd = new FormData();
    fd.append("file", file);
    const r = await guard(() => api("POST", "/invoices/camt", fd));
    if (!r) return;
    const list = (a) => a.map((x) => x.invoice ?? x.ref).join(", ");
    $("#inv-camt-out").innerHTML = `<div class="${r.amount.length || r.currency.length || r.unknown.length ? "warnbox" : "hint"}">
      ${th("admin.invoice.camt_paid", { count: r.paid.length })}${r.paid.length ? ` (${esc(list(r.paid))})` : ""}<br>
      ${r.already.length ? `${th("admin.invoice.camt_already", { list: list(r.already) })}<br>` : ""}
      ${r.amount.length ? `${th("admin.invoice.camt_amount", { list: list(r.amount) })}<br>` : ""}
      ${r.currency.length ? `${th("admin.invoice.camt_currency", { list: list(r.currency) })}<br>` : ""}
      ${r.unknown.length ? th("admin.invoice.camt_unknown", { count: r.unknown.length }) : ""}</div>`;
    loadList();
  });
  $("#inv-cfg")?.addEventListener("toggle", (e) => { if (e.target.open && !$("#inv-cfg-save")) loadConfig(); });
}

// Bestell-Dialog: Rechnung zu dieser Bestellung (vorhanden: PDF; sonst erstellen, wenn möglich)
export function invoiceBox(o) {
  if (!can("closing") || o.test) return "";
  return `<div class="form" id="ordinv"><span class="hint" style="margin:0">${th("admin.common.loading")}</span></div>`;
}

export async function bindInvoiceBox(dlg, o, refresh) {
  const box = $("#ordinv", dlg);
  if (!box) return;
  const d = await guard(() => api("GET", `/invoices?order_id=${o.id}`));
  if (!d) return;
  const live = d.invoices.find((r) => r.status !== "cancelled");
  const blocked = o.tab_id ? "admin.invoice.no_tab" : o.closing_id && o.payment !== "invoice" ? "admin.invoice.no_closed" : null;
  box.innerHTML = live
    ? `<span>${th("admin.invoice.of_order", { no: live.id, state: t(STATUS[live.status]) })}</span>
       <button type="button" class="btn sm" id="ordinv-pdf">${th("admin.invoice.pdf")}</button>`
    : blocked ? `<span class="hint" style="margin:0">${th(blocked)}</span>`
      : `<button type="button" class="btn" id="ordinv-new" ${d.ready ? "" : "disabled"}>${th("admin.invoice.create_btn")}</button>
         ${d.ready ? "" : `<span class="hint" style="margin:0">${th("admin.invoice.not_ready")}</span>`}`;
  $("#ordinv-pdf", dlg)?.addEventListener("click", () => download(`/invoices/${live.id}/pdf`, pdfName(live.id)));
  $("#ordinv-new", dlg)?.addEventListener("click", () => invoiceDialog(
    th("admin.invoice.create_title", { amount: chf(o.net_cents) }), th("admin.invoice.create_hint"), o.invoice_to || "",
    { order_id: o.id }, refresh));
}

/* Empfänger erfassen und Rechnung erstellen (Bestellung oder offener Tisch), danach das PDF herunterladen */
export function invoiceDialog(title, hint, name, target, after) {
  editDialog({
    title,
    saveLabel: th("admin.invoice.create_btn"),
    body: `<p class="hint">${hint}</p><div class="form" id="invnew">
      <label>${th("admin.invoice.to_name")}<input name="name" maxlength="70" required autocomplete="off" value="${esc(name)}"></label>
      <label>${th("admin.invoice.street")}<input name="street" maxlength="70"></label>
      <label>${th("admin.invoice.house_no")}<input name="house_no" maxlength="16" style="width:70px"></label>
      <label>${th("admin.invoice.zip")}<input name="zip" maxlength="16" style="width:80px" required></label>
      <label>${th("admin.invoice.town")}<input name="town" maxlength="35" required></label>
      <label>${th("admin.invoice.country")}<input name="country" maxlength="2" value="CH" style="width:50px"></label>
      <label style="flex:1;min-width:220px">${th("admin.invoice.message")}<input name="message" maxlength="140"></label></div>`,
    onSave: async (f) => {
      const v = (k) => f[k].value.trim();
      const r = await guard(() => api("POST", "/invoices", { ...target, message: v("message"),
        to: { name: v("name"), street: v("street"), house_no: v("house_no"), zip: v("zip"), town: v("town"), country: (v("country") || "CH").toUpperCase() } }),
      t("admin.invoice.created"));
      if (!r) return false;
      await download(`/invoices/${r.id}/pdf`, pdfName(r.id));
      after();
      return true;
    },
  });
}
