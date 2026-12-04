/* FestPOS – Verwaltung › Produkte › Reiter «Menüs» (app/menus.py; nur wenn unter Kasse › Zusatzfunktionen
   eingeschaltet): ein Produkt aus festen Bestandteilen und Auswahlgruppen. */
import { $, $$, api, chf, esc, guard, loadErrorCard } from "./core.js";
import { editDialog } from "./dlg.js";

let M = { menus: [], enabled: false }, PRODUCTS = [];

export async function loadMenus(products) {
  PRODUCTS = products;
  M = await api("GET", "/menus").catch(() => null) || { menus: [], enabled: false, error: true };
}
const pname = (id) => PRODUCTS.find((p) => p.id === id)?.name || "?";
const summary = (m) => [...m.parts.map((p) => `${p.qty > 1 ? `${p.qty}× ` : ""}${pname(p.pid)}`),
  ...m.choices.map((c) => t("admin.menu.choice_of", { name: c.name, list: c.pids.map(pname).join(", ") }))].join(" · ");

export function menusCard() {
  if (M.error) return loadErrorCard("admin.menu.title", "menus");
  if (!M.enabled) return "";
  return `<div class="card" data-in="menus"><div class="card-head"><h3>${th("admin.menu.title")}</h3>
      <button type="button" class="btn pri" id="menu-add">${th("admin.menu.add")}</button></div>
    <p class="hint">${th("admin.menu.hint")}</p>
    ${M.menus.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.menu.product")}</th><th class="num">${th("admin.menu.price")}</th>
      <th>${th("admin.menu.parts")}</th><th></th></tr></thead><tbody>
      ${M.menus.map((x) => `<tr><td><b>${esc(x.name)}</b></td><td class="num">${chf(x.price_cents)}</td><td>${esc(summary(x.menu))}</td>
        <td class="acts"><button class="btn sm" data-menu="${x.id}">${th("admin.common.edit")}</button></td></tr>`).join("")}
      </tbody></table></div>` : `<p class="hint">${th("admin.menu.none")}</p>`}</div>`;
}

const prodOpts = (sel, skip) => PRODUCTS.filter((p) => p.id !== skip).map((p) => `<option value="${p.id}" ${p.id === sel ? "selected" : ""}>${esc(p.name)}</option>`).join("");
const partRow = (p, skip) => `<div class="form menu-part"><label>${th("admin.menu.part")}<select name="pp">${prodOpts(p?.pid, skip)}</select></label>
  <label>${th("admin.menu.qty")}<input name="pq" type="number" min="1" max="9" value="${p?.qty || 1}" style="width:70px"></label>
  <button type="button" class="btn sm" data-rm aria-label="${th("admin.common.delete")}">×</button></div>`;
const choiceRow = (c, skip) => `<div class="form menu-choice"><label>${th("admin.menu.choice_name")}<input name="cn" maxlength="40" value="${esc(c?.name || "")}" placeholder="${th("admin.menu.choice_ex")}" style="width:140px"></label>
  <label>${th("admin.menu.choice_list")}<select name="cp" multiple size="5">${PRODUCTS.filter((p) => p.id !== skip).map((p) => `<option value="${p.id}" ${c?.pids.includes(p.id) ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select></label>
  <label>${th("admin.menu.qty")}<input name="cq" type="number" min="1" max="9" value="${c?.qty || 1}" style="width:70px"></label>
  <button type="button" class="btn sm" data-rm aria-label="${th("admin.common.delete")}">×</button></div>`;

function openMenu(x) {
  const m = x?.menu || { parts: [], choices: [] };
  editDialog({
    title: x ? esc(x.name) : th("admin.menu.add"),
    body: `<div class="form"><label>${th("admin.menu.product")}<select name="menu_pid" ${x ? "disabled" : ""}>${prodOpts(x?.id)}</select></label></div>
      <h4>${th("admin.menu.fixed")}</h4><div id="menu-parts">${m.parts.map((p) => partRow(p, x?.id)).join("")}</div>
      <button type="button" class="btn sm" id="menu-part-add">${th("admin.menu.add_part")}</button>
      <h4>${th("admin.menu.choices")}</h4><div id="menu-choices">${m.choices.map((c) => choiceRow(c, x?.id)).join("")}</div>
      <button type="button" class="btn sm" id="menu-choice-add">${th("admin.menu.add_choice")}</button>
      <p class="hint">${th("admin.menu.dialog_hint")}</p>`,
    extra: x ? `<button type="button" class="btn danger" data-menu-del>${th("admin.menu.remove")}</button>` : "",
    onOpen: (dlg) => {
      const skip = () => Number($("[name=menu_pid]", dlg).value);
      $("#menu-part-add", dlg).addEventListener("click", () => $("#menu-parts", dlg).insertAdjacentHTML("beforeend", partRow(null, skip())));
      $("#menu-choice-add", dlg).addEventListener("click", () => $("#menu-choices", dlg).insertAdjacentHTML("beforeend", choiceRow(null, skip())));
      dlg.addEventListener("click", (e) => { if (e.target.closest("[data-rm]")) e.target.closest(".form").remove(); });
      $("[data-menu-del]", dlg)?.addEventListener("click", async () => {
        if (!confirm(t("admin.menu.remove_q"))) return;
        if (await guard(() => api("PUT", `/products/${x.id}/menu`, { parts: [], choices: [] }), t("admin.common.saved"))) { dlg.close(); document.dispatchEvent(new CustomEvent("festpos:products")); }
      });
    },
    onSave: async (f) => {
      const dlg = f.closest("dialog") || document;
      const pid = x ? x.id : Number(f.menu_pid.value);
      const parts = $$(".menu-part", dlg).map((r) => ({ pid: Number($("[name=pp]", r).value), qty: Number($("[name=pq]", r).value) || 1 }));
      const choices = $$(".menu-choice", dlg).map((r) => ({ name: $("[name=cn]", r).value.trim(),
        pids: [...$("[name=cp]", r).selectedOptions].map((o) => Number(o.value)), qty: Number($("[name=cq]", r).value) || 1 }));
      const ok = await guard(() => api("PUT", `/products/${pid}/menu`, { parts, choices }), t("admin.common.saved"));
      if (ok) document.dispatchEvent(new CustomEvent("festpos:products"));
      return !!ok;
    },
  });
}
export function bindMenus() {
  $("#menu-add")?.addEventListener("click", () => openMenu(null));
  $$("[data-menu]").forEach((b) => b.addEventListener("click", () => openMenu(M.menus.find((m) => m.id === Number(b.dataset.menu)))));
}
