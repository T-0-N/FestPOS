/* FestPOS – Verwaltung › «Helfer, Gutscheine & Depot» (F1/F2): Helferliste mit Kontingent für den Eigenverbrauch
   (app/staff.py), Gutscheine (app/vouchers.py) und Depot (app/depot.py). Die Seite erscheint nur, wenn unter Kasse ›
   Zusatzfunktionen das Kontingent, die Gutscheine oder das Depot eingeschaltet sind. */
import { $, api, esc, guard } from "./core.js";
import { editDialog } from "./dlg.js";
import { page, RENDER } from "./shell.js";
import { bindDepot, depotCard, loadDepot } from "./depot.js";
import { bindVouchers, loadVouchers, vouchersCard } from "./vouchers.js";

let H = { helpers: [], enabled: false, quota_on: false }, CATS = [], CATS_OK = false;

function quotaText(h) {
  const parts = Object.entries(h.quota || {}).map(([cid, n]) => {
    const name = CATS.find((c) => String(c.id) === cid)?.name || "?";
    return t("admin.helper.q_line", { cat: name, used: h.used?.[cid] || 0, of: n });
  });
  return parts.length ? parts.join(" · ") : t("admin.helper.q_none");
}
function helpersCard() {
  if (!H.quota_on) return "";
  return `<div class="card"><div class="card-head"><h3>${th("admin.helper.title")}</h3>
      <button type="button" class="btn sm pri" id="helper-add">${th("admin.helper.add")}</button></div>
    <p class="hint">${th("admin.helper.hint")}</p>
    ${H.helpers.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.helper.name")}</th><th>${th("admin.helper.group")}</th>
      <th>${th("admin.helper.today")}</th><th></th></tr></thead><tbody>
      ${H.helpers.map((h) => `<tr class="${h.active ? "" : "inactive"}"><td><b>${esc(h.name)}</b></td><td>${esc(h.group)}</td>
        <td>${esc(quotaText(h))}</td><td class="acts"><button class="btn sm" data-helper="${h.id}">${th("admin.common.edit")}</button></td></tr>`).join("")}
      </tbody></table></div>` : `<p class="hint">${th("admin.helper.none")}</p>`}</div>`;
}
function openHelper(h) {
  const cats = CATS, catsOk = CATS_OK;               // Stand beim Öffnen (ein Neuladen ändert CATS unterwegs)
  editDialog({
    title: h ? esc(h.name) : th("admin.helper.add"),
    saveLabel: h ? null : th("admin.common.add"),
    body: `<div class="form" id="helperform">
      <label>${th("admin.helper.name")}<input name="name" required maxlength="60" value="${esc(h?.name || "")}" style="width:200px"></label>
      <label>${th("admin.helper.group")}<input name="group" maxlength="40" value="${esc(h?.group || "")}" placeholder="${th("admin.helper.group_ex")}" style="width:160px"></label>
      <label class="check"><input type="checkbox" name="active" ${!h || h.active ? "checked" : ""}> ${th("admin.helper.active")}</label></div>
      <h4>${th("admin.helper.quota")}</h4><div class="form">
      ${cats.map((c) => `<label>${esc(c.name)}<input type="number" min="0" max="99" name="q${c.id}" value="${h?.quota?.[String(c.id)] ?? ""}"
        placeholder="–" style="width:80px"></label>`).join("")}</div>
      <p class="hint">${th("admin.helper.quota_hint")}</p>`,
    extra: h ? `<button type="button" class="btn danger" data-helper-del>${th("admin.common.delete")}</button>` : "",
    onOpen: (dlg) => $("[data-helper-del]", dlg)?.addEventListener("click", async () => {
      if (!confirm(t("admin.helper.delete_q"))) return;
      if (await guard(() => api("DELETE", `/helpers/${h.id}`), t("admin.common.deleted"))) { dlg.close(); RENDER.extras(); }
    }),
    onSave: async (f) => {
      const quota = catsOk ? {} : { ...(h?.quota || {}) };
      if (catsOk) cats.forEach((c) => { const v = f[`q${c.id}`].value.trim(); if (v !== "") quota[String(c.id)] = Number(v); });
      const body = { name: f.name.value.trim(), group: f.group.value.trim(), quota, active: f.active.checked };
      const ok = await guard(() => api(h ? "PUT" : "POST", h ? `/helpers/${h.id}` : "/helpers", body), t("admin.common.saved"));
      if (ok) RENDER.extras();
      return !!ok;
    },
  });
}

document.addEventListener("festpos:extras", () => { if (page === "extras") RENDER.extras(); });
RENDER.extras = async () => {
  const [hl, cats] = await Promise.all([guard(() => api("GET", "/helpers")), api("GET", "/categories").catch(() => null)]);
  if (!hl || page !== "extras") return;
  H = hl; CATS = cats || []; CATS_OK = !!cats;       // ohne Kategorien: gespeichertes Kontingent nicht überschreiben
  await Promise.all([loadVouchers(), loadDepot()]);
  if (page !== "extras") return;
  $("#main").innerHTML = `<h2>${th("admin.nav.extras")}</h2>${helpersCard()}${vouchersCard()}${depotCard()}`;
  $("#helper-add")?.addEventListener("click", () => openHelper(null));
  document.querySelectorAll("[data-helper]").forEach((b) => b.addEventListener("click", () => openHelper(H.helpers.find((x) => x.id === Number(b.dataset.helper)))));
  bindVouchers();
  bindDepot();
  document.querySelectorAll("#main [data-reload]").forEach((b) => b.addEventListener("click", () => RENDER.extras()));
};
