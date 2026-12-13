/* FestPOS – Verwaltung: Einstieg für neue Veranstalter (T62). Karte «Erster Anlass» in der Übersicht (nur Admin):
   die Schritte bis zum ersten Fest mit Stand und Link; ausblendbar. Vorlagen der Preisliste: imports.js. */
import { $, api, esc, guard } from "./core.js";

const STEP = { notice: "admin.first.s_notice", event: "admin.first.s_event", printers: "admin.first.s_printers",
  prices: "admin.first.s_prices", vat: "admin.first.s_vat", phones: "admin.first.s_phones", users: "admin.first.s_users",
  test: "admin.first.s_test", checklist: "admin.first.s_checklist", closing: "admin.first.s_closing" };

export function firstStepsCard(d) {
  if (!d?.show) return "";
  const open = d.steps.filter((s) => !s.done).length;
  return `<div class="card" id="first-steps"><div class="head-row"><h3>${th("admin.first.title")}</h3>
      <button type="button" class="btn sm" id="first-hide">${th("admin.first.hide")}</button></div>
    <p class="hint">${th("admin.first.hint", { open, count: d.steps.length })}</p>
    <ol class="chk">${d.steps.map((s) => `<li class="${s.done ? "ok" : "warn"}" data-step="${s.key}"><span class="todo-t">
      ${s.done ? "✓ " : ""}${th(STEP[s.key])}${s.done ? "" : ` – <a href="#${esc(s.page)}" data-page="${esc(s.page)}">${th("admin.first.go")}</a>`}</span></li>`).join("")}</ol>
    <p class="hint">${th("admin.first.guide")}</p></div>`;
}

export function bindFirstSteps(rerender) {
  $("#first-hide")?.addEventListener("click", async () => {
    if (await guard(() => api("POST", "/first-steps/hide", {}))) rerender();
  });
}
