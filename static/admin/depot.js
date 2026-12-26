/* FestPOS – Verwaltung › «Helfer, Gutscheine & Depot» › Depot (F2, app/depot.py): Depot-Arten mit Betrag und Depot pro
   Produkt. Nur sichtbar, wenn unter Kasse › Zusatzfunktionen das Depot eingeschaltet ist. */
import { $, $$, api, chf, esc, guard, loadErrorCard, parsePrice, toast } from "./core.js";
import { editDialog } from "./dlg.js";

let D = { kinds: [], enabled: false }, PRODUCTS = [];
const refresh = () => document.dispatchEvent(new CustomEvent("festpos:extras"));

export async function loadDepot() {
  const [d, p] = await Promise.all([api("GET", "/depot").catch(() => null), api("GET", "/products").catch(() => [])]);
  D = d || { kinds: [], enabled: false, error: true }; PRODUCTS = p || [];
}
export function depotCard() {
  if (D.error) return loadErrorCard("admin.depot.title");
  if (!D.enabled) return "";
  const opts = (sel) => `<option value="">${th("admin.depot.none")}</option>${D.kinds.map((k) => `<option value="${k.id}" ${sel === k.id ? "selected" : ""}>${esc(k.name)} (${chf(k.cents)})</option>`).join("")}`;
  return `<div class="card" id="dcard"><div class="card-head"><h3>${th("admin.depot.title")}</h3>
      <button type="button" class="btn pri" id="depot-add">${th("admin.depot.add")}</button></div>
    <p class="hint">${th("admin.depot.hint")}</p>
    ${D.kinds.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.depot.name")}</th><th class="num">${th("admin.depot.cents")}</th>
      <th>${th("admin.depot.products")}</th><th></th></tr></thead><tbody>
      ${D.kinds.map((k) => `<tr class="${k.active ? "" : "inactive"}"><td><b>${esc(k.name)}</b></td><td class="num">${chf(k.cents)}</td>
        <td>${k.products}</td><td class="acts"><button class="btn sm" data-depot="${k.id}">${th("admin.common.edit")}</button></td></tr>`).join("")}
      </tbody></table></div>
      <h4>${th("admin.depot.per_product")}</h4>
      <div class="scroll"><table class="tbl"><tbody>
      ${PRODUCTS.filter((p) => p.active).map((p) => `<tr><td>${esc(p.name)}<small class="muted"> ${esc(p.category || "")}</small></td>
        <td><select data-pdepot="${p.id}" aria-label="${th("admin.depot.for", { name: p.name })}">${opts(p.depot_id)}</select></td></tr>`).join("")}
      </tbody></table></div>` : `<p class="hint">${th("admin.depot.empty")}</p>`}</div>`;
}
function openKind(k) {
  editDialog({
    title: k ? esc(k.name) : th("admin.depot.add"),
    saveLabel: k ? null : th("admin.common.add"),
    body: `<div class="form" id="depotform">
      <label>${th("admin.depot.name")}<input name="name" required maxlength="30" value="${esc(k?.name || "")}" placeholder="${th("admin.depot.name_ex")}" style="width:160px"></label>
      <label>${th("admin.depot.cents")}<input name="cents" required inputmode="decimal" value="${k ? (k.cents / 100).toFixed(2) : ""}" placeholder="2.00" style="width:100px"></label>
      <label class="check"><input type="checkbox" name="active" ${!k || k.active ? "checked" : ""}> ${th("admin.depot.active")}</label></div>`,
    extra: k ? `<button type="button" class="btn danger" data-depot-del>${th("admin.common.delete")}</button>` : "",
    onOpen: (dlg) => $("[data-depot-del]", dlg)?.addEventListener("click", async () => {
      if (!confirm(t("admin.depot.delete_q"))) return;
      if (await guard(() => api("DELETE", `/depot/${k.id}`), t("admin.common.deleted"))) { dlg.close(); refresh(); }
    }),
    onSave: async (f) => {
      const cents = parsePrice(f.cents.value.trim());
      if (cents == null) { toast(t("admin.invoice.amount_bad"), true); return false; }
      const body = { name: f.name.value.trim(), cents, sort: k?.sort || 0, active: f.active.checked };
      const ok = await guard(() => api(k ? "PUT" : "POST", k ? `/depot/${k.id}` : "/depot", body), t("admin.common.saved"));
      if (ok) refresh();
      return !!ok;
    },
  });
}
export function bindDepot() {
  if (!$("#dcard")) return;
  $("#depot-add").addEventListener("click", () => openKind(null));
  $$("[data-depot]").forEach((b) => b.addEventListener("click", () => openKind(D.kinds.find((x) => x.id === Number(b.dataset.depot)))));
  $$("[data-pdepot]").forEach((s) => s.addEventListener("change", async () => {
    const p = PRODUCTS.find((x) => x.id === Number(s.dataset.pdepot));
    const depot_id = s.value ? Number(s.value) : null;
    s.disabled = true;                               // während des Speicherns keine zweite Änderung
    const ok = await guard(() => api("PUT", `/products/${s.dataset.pdepot}/depot`, { depot_id }), t("admin.common.saved"));
    s.disabled = false;
    if (ok) { if (p) p.depot_id = depot_id; } else s.value = p?.depot_id ? String(p.depot_id) : "";   // Fehler: wie vorher
  }));
}
