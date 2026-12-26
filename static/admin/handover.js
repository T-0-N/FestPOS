/* FestPOS – Verwaltung › Wartung › Sicherung: Anlage an einen anderen Veranstalter übergeben (T60, nur Admin).
   Zeigt, was vorher erledigt sein muss; danach löscht ein Schritt die Daten des bisherigen Veranstalters und lädt das
   Übergabeprotokoll (PDF) herunter. */
import { $, api, esc, guard, toast } from "./core.js";

export function handoverCard() {
  return `<div class="card" data-in="backup" id="handover"><h3>${th("admin.handover.title")}</h3>
    <p class="hint">${th("admin.handover.hint")}</p>
    <div id="ho-state" class="hint">${th("admin.common.loading")}</div>
    <form class="form" id="ho-form">
      <label>${th("admin.handover.new_event")}<input name="ev" maxlength="60" autocomplete="off" style="width:220px"></label>
      <label><span id="ho-word">${th("admin.handover.confirm_label", { word: t("admin.handover.word") })}</span><input name="c" autocomplete="off" style="width:160px"></label>
      <button class="btn danger" id="ho-go" disabled>${th("admin.handover.button")}</button>
    </form></div>`;
}

const CHECK = { orders: "admin.handover.c_orders", tabs: "admin.handover.c_tabs", payrexx: "admin.handover.c_payrexx",
  invoices: "admin.handover.c_invoices", season: "admin.handover.c_season", export: "admin.handover.c_export" };

export async function handoverInit() {
  const box = $("#ho-state");
  if (!box) return;
  const s = await guard(() => api("GET", "/handover"));
  if (!s || box !== $("#ho-state")) return;            // Seite inzwischen neu aufgebaut: dieses Ergebnis verwerfen
  const bad = s.checks.filter((c) => !c.ok);
  box.className = "";
  box.innerHTML = `<p class="hint">${th("admin.handover.count", s.count)}</p>
    ${bad.length ? `<div class="warnbox"><p>${th("admin.handover.missing")}</p><ul class="plainlist">${bad.map((c) =>
      `<li>${th(CHECK[c.key])}${c.count ? ` (${esc(String(c.count))})` : ""}</li>`).join("")}</ul></div>`
      : `<p><span class="status ok">${th("admin.handover.ready")}</span></p>`}`;
  const form = $("#ho-form");
  $("#ho-word").innerHTML = th("admin.handover.confirm_label", { word: s.word });    // R100: Wort vom Server
  $("#ho-go").disabled = bad.length > 0 || !!form.dataset.busy;
  form.onsubmit = async (e) => {                       // ersetzt einen früheren Handler (nach erneutem Laden)
    e.preventDefault();
    const f = e.target;
    if (f.dataset.busy) return;                        // läuft schon: nicht ein zweites Mal löschen
    if (f.c.value.trim().toLocaleUpperCase() !== s.word.toLocaleUpperCase()) return toast(t("err.handover.word", { word: s.word }), true);
    f.dataset.busy = "1";
    $("#ho-go").disabled = true;
    const r = await guard(() => api("POST", "/handover", { confirm: f.c.value.trim(), new_event: f.ev.value.trim() }, { raw: true }));
    delete f.dataset.busy;
    if (!r) { $("#ho-go").disabled = false; return; }
    const url = URL.createObjectURL(await r.blob());
    const name = (r.headers.get("content-disposition") || "").match(/filename="([^"]+)"/)?.[1] || "festpos-uebergabe.pdf";
    Object.assign(document.createElement("a"), { href: url, download: name }).click();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    toast(t("admin.handover.done"));
    f.reset();
    handoverInit();
  };
}
