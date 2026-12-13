/* FestPOS – Verwaltung › Produkte › Reiter «Zeitpreise» (F7, app/pricing.py): anderer Preis oder Rabatt für ein
   Produkt oder eine Kategorie an Wochentagen und zu einer Uhrzeit (Happy Hour, Kinderteller, Schlussverkauf). */
import { $, api, chf, esc, guard, loadErrorCard, parsePrice, toast } from "./core.js";
import { editDialog } from "./dlg.js";

const DAYS = [["1", "admin.price.d1"], ["2", "admin.price.d2"], ["3", "admin.price.d3"], ["4", "admin.price.d4"],
  ["5", "admin.price.d5"], ["6", "admin.price.d6"], ["7", "admin.price.d7"]];
let RULES = [], PRODUCTS = [], CATS = [], AFTER = null, RULES_ERR = false;

const target = (r) => r.product_id ? (PRODUCTS.find((p) => p.id === r.product_id)?.name || "?")
  : t("admin.price.category", { name: CATS.find((c) => c.id === r.category_id)?.name || "?" });
const daysText = (d) => (d === "1234567" ? t("admin.price.every_day") : DAYS.filter(([k]) => d.includes(k)).map(([, l]) => t(l)).join(", "));
const valueText = (r) => (r.kind === "percent" ? t("admin.price.minus_pct", { pct: r.value }) : chf(r.value));

export async function loadPrices(products, categories) {
  PRODUCTS = products; CATS = categories;
  const d = await api("GET", "/price-rules").catch(() => null);
  RULES = d?.rules || [];
  RULES_ERR = !d;
}
export function pricesCard() {
  if (RULES_ERR) return loadErrorCard("admin.price.title", "prices");
  return `<div class="card" data-in="prices"><div class="card-head"><h3>${th("admin.price.title")}</h3>
      <button type="button" class="btn sm pri" id="price-add">${th("admin.price.add")}</button></div>
    <p class="hint">${th("admin.price.hint")}</p>
    ${RULES.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.price.name")}</th><th>${th("admin.price.for")}</th>
      <th>${th("admin.price.days")}</th><th>${th("admin.price.time")}</th><th class="num">${th("admin.price.value")}</th><th></th><th></th></tr></thead><tbody>
      ${RULES.map((r) => `<tr class="${r.active ? "" : "inactive"}"><td><b>${esc(r.name || "–")}</b></td><td>${esc(target(r))}</td>
        <td>${esc(daysText(r.days))}</td><td class="nowrap">${esc(r.start)}–${esc(r.end)}</td><td class="num">${esc(valueText(r))}</td>
        <td>${r.now ? `<span class="status ok">${th("admin.price.now")}</span>` : r.active ? "" : `<span class="status">${th("admin.price.off")}</span>`}</td>
        <td class="acts"><button class="btn sm" data-price-edit="${r.id}">${th("admin.common.edit")}</button></td></tr>`).join("")}
      </tbody></table></div>` : `<p class="hint">${th("admin.price.none")}</p>`}</div>`;
}
function form(r) {
  const forVal = r ? (r.product_id ? `p${r.product_id}` : `c${r.category_id}`) : "";
  return `<div class="form" id="priceform">
    <label>${th("admin.price.name")}<input name="name" maxlength="40" value="${esc(r?.name || "")}" placeholder="${th("admin.price.name_ex")}" style="width:180px"></label>
    <label>${th("admin.price.for")}<select name="for">
      <optgroup label="${th("admin.price.g_products")}">${PRODUCTS.map((p) => `<option value="p${p.id}" ${forVal === `p${p.id}` ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</optgroup>
      <optgroup label="${th("admin.price.g_categories")}">${CATS.map((c) => `<option value="c${c.id}" ${forVal === `c${c.id}` ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</optgroup>
    </select></label>
    <fieldset class="plain"><legend>${th("admin.price.days")}</legend>${DAYS.map(([k, l]) => `<label class="check"><input type="checkbox" name="d${k}"
      ${!r || r.days.includes(k) ? "checked" : ""}> ${th(l)}</label>`).join("")}</fieldset>
    <label>${th("admin.price.from")}<input name="start" type="time" value="${esc(r?.start || "17:00")}" required></label>
    <label>${th("admin.price.until")}<input name="end" type="time" value="${esc(r?.end || "19:00")}" required></label>
    <label>${th("admin.price.kind")}<select name="kind"><option value="price" ${r?.kind !== "percent" ? "selected" : ""}>${th("admin.price.k_price")}</option>
      <option value="percent" ${r?.kind === "percent" ? "selected" : ""}>${th("admin.price.k_percent")}</option></select></label>
    <label>${th("admin.price.value")}<input name="value" inputmode="decimal" required style="width:100px"
      value="${r ? (r.kind === "percent" ? r.value : chf(r.value).replace("'", "")) : ""}"></label>
    <label class="check"><input type="checkbox" name="active" ${!r || r.active ? "checked" : ""}> ${th("admin.price.active")}</label></div>
    <p class="hint">${th("admin.price.form_hint")}</p>`;
}
function open(r) {
  editDialog({
    title: r ? esc(r.name || target(r)) : th("admin.price.add"),
    saveLabel: r ? null : th("admin.common.add"),
    body: form(r),
    extra: r ? `<button type="button" class="btn danger" data-price-del>${th("admin.common.delete")}</button>` : "",
    onOpen: (dlg) => $("[data-price-del]", dlg)?.addEventListener("click", async () => {
      if (!confirm(t("admin.price.delete_q"))) return;
      if (await guard(() => api("DELETE", `/price-rules/${r.id}`), t("admin.common.deleted"))) { dlg.close(); AFTER?.(); }
    }),
    onSave: async (_form, dlg) => {
      const f = $("#priceform", dlg), v = (n) => f.querySelector(`[name=${n}]`);
      const kind = v("kind").value, raw = v("value").value.trim();
      const value = kind === "percent" ? Math.round(Number(raw)) : parsePrice(raw);
      if (value == null || Number.isNaN(value)) { toast(t("admin.price.value_bad"), true); return false; }
      const sel = v("for").value, days = DAYS.filter(([k]) => v(`d${k}`).checked).map(([k]) => k).join("");
      if (!days) { toast(t("err.price.days"), true); return false; }
      const body = { name: v("name").value.trim(), product_id: sel[0] === "p" ? Number(sel.slice(1)) : null,
        category_id: sel[0] === "c" ? Number(sel.slice(1)) : null, days, start: v("start").value, end: v("end").value, kind, value,
        active: v("active").checked };
      const ok = await guard(() => api(r ? "PUT" : "POST", r ? `/price-rules/${r.id}` : "/price-rules", body), t("admin.common.saved"));
      if (ok) AFTER?.();
      return !!ok;
    },
  });
}
export function bindPrices(after) {
  AFTER = after;
  $("#price-add")?.addEventListener("click", () => open(null));
  document.querySelectorAll("[data-price-edit]").forEach((b) => b.addEventListener("click", () => open(RULES.find((r) => r.id === Number(b.dataset.priceEdit)))));
}
