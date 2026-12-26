/* FestPOS – Verwaltung › «Helfer, Gutscheine & Depot» › Gutscheine (F1, app/vouchers.py): anlegen (Wert oder Produkt, Anzahl,
   gültig bis, Notiz), als QR-Bon drucken, Stand (offen / eingelöst / abgelaufen / ungültig), ungültig machen. */
import { $, $$, api, chf, esc, fmtDate, guard, loadErrorCard, parsePrice, toast } from "./core.js";

let V = { vouchers: [], enabled: false }, PRODUCTS = [], PRINTERS = [];
const ST = { open: ["ok", "admin.voucher.s_open"], used: ["", "admin.voucher.s_used"], expired: ["pending", "admin.voucher.s_expired"],
  voided: ["bad", "admin.voucher.s_voided"] };

export async function loadVouchers() {
  const [v, p, pr] = await Promise.all([api("GET", "/vouchers").catch(() => null), api("GET", "/products").catch(() => []),
    api("GET", "/printers").catch(() => [])]);
  V = v || { vouchers: [], enabled: false, error: true }; PRODUCTS = p || []; PRINTERS = pr || [];
}
export function vouchersCard() {
  if (V.error) return loadErrorCard("admin.voucher.title");
  if (!V.enabled) return "";
  const what = (v) => (v.kind === "value" ? `${chf(v.value_cents)}${v.left_cents !== v.value_cents ? ` (${t("admin.voucher.left", { amount: chf(v.left_cents) })})` : ""}`
    : t("admin.voucher.product_one", { name: v.product || "?" }));
  return `<div class="card" id="vcard"><h3>${th("admin.voucher.title")}</h3>
    <p class="hint">${th("admin.voucher.hint")}</p>
    <form class="form" id="vform">
      <label>${th("admin.voucher.kind")}<select name="kind"><option value="value">${th("admin.voucher.k_value")}</option>
        <option value="product">${th("admin.voucher.k_product")}</option></select></label>
      <label data-for="value">${th("admin.voucher.value")}<input name="value" inputmode="decimal" placeholder="20.00" style="width:100px"></label>
      <label data-for="product" hidden>${th("admin.voucher.product")}<select name="product">${PRODUCTS.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select></label>
      <label>${th("admin.voucher.count")}<input name="count" type="number" min="1" max="500" value="1" style="width:80px"></label>
      <label>${th("admin.voucher.valid")}<input name="valid" type="date"></label>
      <label class="grow">${th("admin.voucher.note")}<input name="note" maxlength="80" placeholder="${th("admin.voucher.note_ex")}"></label>
      <button class="btn pri">${th("admin.voucher.create")}</button></form>
    ${V.vouchers.length ? `<div class="form"><label>${th("admin.closing.bon_printer")}<select id="vprinter">${PRINTERS.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join("")}</select></label>
      <button type="button" class="btn" id="vprint">${th("admin.voucher.print_open")}</button></div>
      <div class="scroll"><table class="tbl"><thead><tr><th><input type="checkbox" id="vall" aria-label="${th("admin.voucher.all")}"></th><th>${th("admin.voucher.code")}</th>
      <th>${th("admin.voucher.what")}</th><th>${th("admin.voucher.note")}</th><th>${th("admin.voucher.valid")}</th><th>${th("admin.voucher.state")}</th><th></th></tr></thead><tbody>
      ${V.vouchers.map((v) => `<tr><td><input type="checkbox" data-vsel="${v.id}" ${v.state === "open" ? "" : "disabled"}></td><td class="mono nowrap">${esc(v.code)}</td>
        <td>${esc(what(v))}</td><td>${esc(v.note)}</td><td class="nowrap">${v.valid_until ? esc(fmtDate(v.valid_until)) : "–"}</td>
        <td><span class="status ${ST[v.state][0]}">${th(ST[v.state][1])}</span></td>
        <td class="acts">${v.state === "open" ? `<button class="btn sm" data-vvoid="${v.id}">${th("admin.voucher.void")}</button>` : ""}</td></tr>`).join("")}
      </tbody></table></div>` : `<p class="hint">${th("admin.voucher.none")}</p>`}</div>`;
}
export function bindVouchers() {
  const f = $("#vform");
  if (!f) return;
  const kind = () => f.kind.value;
  f.kind.addEventListener("change", () => $$("[data-for]", f).forEach((el) => { el.hidden = el.dataset.for !== kind(); }));
  f.addEventListener("submit", async (e) => {
    e.preventDefault();
    const value = kind() === "value" ? parsePrice(f.value.value.trim()) : 0;
    if (kind() === "value" && !value) return toast(t("err.voucher.value"), true);
    const body = { kind: kind(), value_cents: value || 0, product_id: kind() === "product" ? Number(f.product.value) : null,
      count: Number(f.count.value) || 1, note: f.note.value.trim(), valid_until: f.valid.value };
    const go = e.submitter || $("button[type=submit]", f);
    if (go?.disabled) return;                              // R98: kein zweiter Satz bei Doppelklick
    if (go) go.disabled = true;
    let r;
    try { r = await guard(() => api("POST", "/vouchers", body), t("admin.voucher.created")); }
    finally { if (go) go.disabled = false; }
    if (r) document.dispatchEvent(new CustomEvent("festpos:extras"));
  });
  $("#vall")?.addEventListener("change", (e) => $$("[data-vsel]:not(:disabled)").forEach((c) => { c.checked = e.target.checked; }));
  $("#vprint")?.addEventListener("click", async () => {
    const ids = $$("[data-vsel]:checked").map((c) => Number(c.dataset.vsel));
    if (!ids.length) return toast(t("admin.voucher.pick_first"), true);
    await guard(() => api("POST", "/vouchers/print", { printer_id: Number($("#vprinter").value), ids }), t("admin.voucher.printing", { count: ids.length }));
  });
  $("#vcard").addEventListener("click", async (e) => {
    const b = e.target.closest("[data-vvoid]");
    if (!b || !confirm(t("admin.voucher.void_q"))) return;
    if (await guard(() => api("POST", `/vouchers/${b.dataset.vvoid}/void`, {}))) document.dispatchEvent(new CustomEvent("festpos:extras"));
  });
}
