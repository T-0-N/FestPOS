/* FestPOS – Verwaltung › Produkte › Reiter «Vorräte» (app/pools.py): gemeinsamer Vorrat, z.B. ein Fass, aus dem
   mehrere Produkte zählen. Hier Menge, Warnung und Auffüllen; welches Produkt wie viel braucht, steht am Produkt
   (Bearbeiten › Bestand). */
import { $, api, can, esc, guard, loadErrorCard, toast } from "./core.js";
import { editDialog } from "./dlg.js";
import { newId } from "./ledger.js";

const UNITS = [["l", "admin.pool.u_l"], ["pcs", "admin.pool.u_pcs"], ["port", "admin.pool.u_port"]];
let POOLS = [], ERR = false;
export const poolById = (id) => POOLS.find((v) => v.id === id) || null;
export const poolList = () => POOLS;
export const poolPieces = (v, use) => Math.floor(Math.round(v.left * 1000) / Math.round(use * 1000));
export const unitName = (u) => t(UNITS.find(([k]) => k === u)?.[1] || "admin.pool.u_l");

export async function loadPools() {
  const d = await api("GET", "/pools").catch(() => null);
  POOLS = d?.pools || [];
  ERR = !d;
}
const untilText = (v) => (!v.products.length ? "–" : v.left <= 0 ? `<span class="status bad">${th("admin.pool.empty")}</span>`
  : v.until ? (v.low ? `<span class="status pending">${th("admin.pool.until", { time: v.until })}</span>` : th("admin.pool.until", { time: v.until }))
    : v.far ? th("admin.pool.far") : th("admin.pool.few"));
export function poolsCard() {
  if (ERR) return loadErrorCard("admin.pool.title", "pools");
  return `<div class="card" data-in="pools"><div class="card-head"><h3>${th("admin.pool.title")}</h3>
      <button type="button" class="btn sm pri" id="pool-add">${th("admin.pool.add")}</button></div>
    <p class="hint">${th("admin.pool.hint")}</p>
    ${POOLS.length ? `<div class="scroll"><table class="tbl" id="pooltable"><thead><tr><th>${th("admin.pool.name")}</th><th>${th("admin.pool.products")}</th>
      <th class="num">${th("admin.stock.left")}</th><th>${th("admin.pool.until_col")}</th><th class="num">${th("admin.stock.warn")}</th><th></th></tr></thead><tbody>
      ${POOLS.map((v) => `<tr data-pool="${v.id}"><td><b>${esc(v.name)}</b></td>
        <td>${v.products.length ? v.products.map((p) => `<span class="nowrap">${esc(p.name)} ${esc(unitText(p.use, v.unit))}</span>`).join(" · ")
          : `<span class="hint">${th("admin.pool.no_products")}</span>`}</td>
        <td class="num nowrap">${v.low && v.left > 0 && v.warn != null && v.left <= v.warn ? `<span class="status pending">${esc(unitText(v.left, v.unit))}</span>` : esc(unitText(v.left, v.unit))}</td>
        <td>${untilText(v)}</td><td class="num nowrap">${v.warn == null ? "–" : esc(unitText(v.warn, v.unit))}</td>
        <td class="acts">${v.refill ? `<button type="button" class="btn sm" data-pool-fill="${v.id}">+ ${esc(unitText(v.refill, v.unit))}</button> ` : ""}<button
          type="button" class="btn sm" data-pool-edit="${v.id}">${th("admin.common.edit")}</button></td></tr>`).join("")}
      </tbody></table></div><p class="hint">${th("admin.pool.until_hint")}</p>` : `<p class="hint">${th("admin.pool.none")}</p>`}</div>`;
}
// Anlegen oder bearbeiten; done(id) nach dem Speichern bzw. Löschen (id = null)
export function openPool(v, done) {
  const num = (x) => (x == null ? "" : esc(x));
  editDialog({
    title: v ? esc(v.name) : th("admin.pool.new"),
    saveLabel: v ? null : th("admin.common.add"),
    body: `<div class="form" id="poolform">
        <label>${th("admin.pool.name")}<input name="name" required maxlength="40" value="${esc(v?.name || "")}" placeholder="${th("admin.pool.name_ex")}" style="width:220px"></label>
        <label>${th("admin.pool.unit")}<select name="unit">${UNITS.map(([k, l]) => `<option value="${k}" ${v?.unit === k ? "selected" : ""}>${th(l)}</option>`).join("")}</select></label>
      </div><div class="form">
        <label>${th("admin.stock.left")}<input name="left" type="number" step="any" min="0" max="99999" required value="${num(v?.left)}" style="width:110px"></label>
        <label>${th("admin.stock.warn")}<input name="warn" type="number" step="any" min="0" max="99999" value="${num(v?.warn)}" style="width:110px"></label>
        <label>${th("admin.pool.refill")}<input name="refill" type="number" step="any" min="0" max="99999" value="${num(v?.refill)}" style="width:110px"></label>
      </div><p class="hint">${th("admin.pool.form_hint")}</p>`,
    extra: v ? `<button type="button" class="btn danger" data-pool-del>${th("admin.common.delete")}</button>` : "",
    onOpen: (dlg) => $("[data-pool-del]", dlg)?.addEventListener("click", async () => {
      if (!confirm(t("admin.pool.delete_q", { name: v.name }))) return;
      if (await guard(() => api("DELETE", `/pools/${v.id}`), t("admin.common.deleted"))) { dlg.close(); done(null); }
    }),
    onSave: async (f) => {
      const n = (x) => (x.value.trim() === "" ? null : +x.value);
      const body = { name: f.name.value.trim(), unit: f.unit.value, warn: n(f.warn), refill: n(f.refill) || null };
      // Menge nur mitschicken, wenn hier geändert: sonst überschriebe sie, was inzwischen verkauft wurde
      if (!v || n(f.left) !== v.left) body.left = n(f.left);
      const r = await guard(() => api(v ? "PUT" : "POST", v ? `/pools/${v.id}` : "/pools", body), t("admin.common.saved"));
      if (r) await done(v ? v.id : r.id);
      return !!r;
    },
  });
}
export function bindPools(after) {
  if (!can("stock")) return;
  $("#pool-add")?.addEventListener("click", () => openPool(null, after));
  document.querySelectorAll("[data-pool-edit]").forEach((b) => b.addEventListener("click", () => openPool(poolById(+b.dataset.poolEdit), after)));
  document.querySelectorAll("[data-pool-fill]").forEach((b) => {
    const key = newId();                               // gleiche Nummer bei Wiederholung: zählt nur einmal
    b.addEventListener("click", async () => {
      const v = poolById(+b.dataset.poolFill), add = unitText(v.refill, v.unit);
      if (!confirm(t("admin.pool.fill_q", { name: v.name, add }))) return;
      b.disabled = true;
      if (await guard(() => api("POST", `/pools/${v.id}/fill`, { key, add: v.refill }))) {
        toast(t("admin.pool.filled", { name: v.name, add }));
        after();
      } else b.disabled = false;
    });
  });
}
