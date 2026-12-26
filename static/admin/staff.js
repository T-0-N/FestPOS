/* FestPOS – Verwaltung › Seite «Personal» (persönliche Anmeldung am Handheld, app/staff.py): Personen mit Vorname,
   Kürzel und Rolle; wartende Anfragen («Neu hier?») freigeben, PIN zurücksetzen, sperren, löschen, alles löschen.
   Erfasst wird das Personal meist direkt am Handheld – hier ist der Überblick und der Weg für die Festleitung-Rolle. */
import { $, api, can, esc, fmtTime, guard } from "./core.js";
import { page, RENDER } from "./shell.js";
import { editDialog } from "./dlg.js";

const ROLE_KEY = { service: "admin.staff.role_service", storno: "admin.staff.role_storno", gate: "admin.staff.role_gate", lead: "admin.staff.role_lead" };
const STATE_KEY = { active: "admin.staff.state_active", pending: "admin.staff.state_pending", blocked: "admin.staff.state_blocked" };
const isAdmin = () => can("admin");
// Start-Code für die erste PIN (R56): nur in dieser Antwort sichtbar, der Pi speichert ihn nicht lesbar
function showCode(name, code) {
  const dlg = document.createElement("dialog");
  dlg.className = "dlg";
  dlg.innerHTML = `<form method="dialog" class="dlg-form"><h3>${th("admin.staff.code_for", { name })}</h3>
    <p class="kr-key">${esc(String(code).replace(/^(\d{3})/, "$1 "))}</p>
    <p class="hint">${th("admin.staff.code_hint")}</p>
    <div class="form dlg-foot"><button type="submit" class="btn pri">${th("admin.common.close")}</button></div></form>`;
  document.body.appendChild(dlg);
  dlg.addEventListener("close", () => dlg.remove());
  dlg.showModal();
}
const roleSel = (sel) => `<select name="role">${Object.keys(ROLE_KEY).filter((r) => r !== "lead" || isAdmin() || sel === "lead")
  .map((r) => `<option value="${r}" ${r === sel ? "selected" : ""}>${th(ROLE_KEY[r])}</option>`).join("")}</select>`;

RENDER.staff = async () => {
  const d = await guard(() => api("GET", "/staff"));
  if (!d || page !== "staff") return;
  const pend = d.people.filter((p) => p.state === "pending"), rest = d.people.filter((p) => p.state !== "pending");
  $("#main").innerHTML = `<h2>${th("admin.nav.staff")}</h2>
    ${d.on ? "" : `<div class="warnbox"><p>${th("admin.staff.off_box")}</p>
      <a class="btn sm" href="#pos/app" data-page="pos/app">${th("admin.staff.to_settings")}</a></div>`}
    ${pend.length ? `<div class="card"><h3>${th("admin.staff.pending_h", { count: pend.length })}</h3>
      <table class="tbl"><tbody>${pend.map((p) => `<tr data-sid="${p.id}"><td><b>${esc(p.name)}</b> · ${esc(p.short)}</td>
        <td class="hint">${esc(fmtTime(p.created_at))}</td>
        <td class="acts"><button class="btn sm s-reject">${th("admin.staff.reject")}</button>
          <button class="btn sm pri s-approve">${th("admin.staff.approve")}</button></td></tr>`).join("")}</tbody></table></div>` : ""}
    <div class="card"><div class="card-head"><h3>${th("admin.staff.list", { count: rest.length })}</h3>
      <button type="button" class="btn sm pri" id="staff-add">${th("admin.staff.add_btn")}</button></div>
      ${rest.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.staff.name")}</th><th>${th("admin.staff.short")}</th>
        <th>${th("admin.staff.role")}</th><th>${th("admin.staff.state")}</th><th>${th("admin.staff.last_login")}</th>
        <th class="num">${th("admin.staff.tabs")}</th><th></th></tr></thead><tbody>
        ${rest.map((p) => `<tr data-sid="${p.id}" class="${p.state === "blocked" ? "inactive" : ""}"><td><b>${esc(p.name)}</b>${p.label !== p.name ? ` <span class="hint">· ${th("admin.staff.on_bon", { label: p.label })}</span>` : ""}</td>
          <td>${esc(p.short)}</td><td>${th(ROLE_KEY[p.role])}</td>
          <td>${th(STATE_KEY[p.state])}${p.has_pin ? "" : ` · <span class="hint">${th("admin.staff.no_pin")}${p.start_until
            ? ` · ${th("admin.staff.code_until", { when: fmtTime(p.start_until) })}` : ""}</span>
            <button type="button" class="btn sm s-code">${th("admin.staff.code_new")}</button>`}</td>
          <td>${p.last_login ? `${esc(fmtTime(p.last_login))}${p.last_device ? ` · ${esc(p.last_device)}` : ""}` : "–"}</td>
          <td class="num">${p.tabs || ""}</td>
          <td class="acts"><button class="btn sm s-edit">${th("admin.common.edit")}</button></td></tr>`).join("")}</tbody></table></div>`
        : `<p class="hint">${th("admin.staff.none")}</p>`}
      <p class="hint">${th("admin.staff.list_hint")}</p>
    </div>
    <div class="card"><h3>${th("admin.staff.delete_all_h")}</h3>
      <p class="hint">${th("admin.staff.delete_all_hint")}</p>
      <button type="button" class="btn danger" id="staff-del-all" ${d.people.length ? "" : "disabled"}>${th("admin.staff.delete_all")}</button></div>`;
  const byId = (tr) => d.people.find((p) => String(p.id) === tr.dataset.sid);
  $("#staff-add").addEventListener("click", () => editDialog({
    title: th("admin.staff.new"),
    saveLabel: th("admin.staff.add"),
    body: `<div class="form"><label>${th("admin.staff.name")}<input name="name" required maxlength="30" autocomplete="off" style="width:200px"></label>
        <label>${th("admin.staff.short")}<input name="short" required minlength="2" maxlength="6" autocomplete="off" style="width:110px"></label>
        <label>${th("admin.staff.role")}${roleSel("service")}</label>
        <label>${th("admin.staff.pin")}<input name="pin" type="password" inputmode="numeric" autocomplete="new-password" style="width:140px"></label></div>
      <p class="hint">${th("admin.staff.pin_hint", { count: d.pin_len })}</p>`,
    onSave: async (f) => {
      const body = { name: f.name.value.trim(), short: f.short.value.trim(), role: f.role.value };
      if (f.pin.value) body.pin = f.pin.value;
      const ok = await guard(() => api("POST", "/staff", body), t("admin.staff.added", { name: body.name }));
      if (ok) RENDER.staff();
      if (ok?.start_code) showCode(`${body.name} · ${body.short.toUpperCase()}`, ok.start_code);
      return !!ok;
    },
  }));
  $("#staff-del-all").addEventListener("click", async () => {
    if (!confirm(t("admin.staff.delete_all_q", { count: d.people.length }))) return;
    if (await guard(() => api("DELETE", "/staff"), t("admin.staff.deleted_all"))) RENDER.staff();
  });
  $("#main").querySelectorAll("tr[data-sid]").forEach((tr) => {
    const p = byId(tr);
    const act = (body, msg) => guard(() => api("PUT", `/staff/${p.id}`, body), msg);
    tr.querySelector(".s-approve")?.addEventListener("click", async () => {
      if (await act({ action: "approve" }, t("admin.staff.approved", { name: p.name }))) RENDER.staff();
    });
    tr.querySelector(".s-code")?.addEventListener("click", async () => {
      const j = await guard(() => api("POST", `/staff/${p.id}/start-code`));
      if (j?.start_code) { RENDER.staff(); showCode(`${p.name} · ${p.short}`, j.start_code); }
    });
    tr.querySelector(".s-reject")?.addEventListener("click", async () => {
      if (confirm(t("admin.staff.reject_q", { name: p.name })) && await act({ action: "reject" }, t("admin.staff.rejected"))) RENDER.staff();
    });
    tr.querySelector(".s-edit")?.addEventListener("click", () => editDialog({
      title: `${esc(p.name)} · ${esc(p.short)}`,
      body: `<div class="form"><label>${th("admin.staff.name")}<input name="name" required maxlength="30" value="${esc(p.name)}" style="width:200px"></label>
          <label>${th("admin.staff.short")}<input name="short" required minlength="2" maxlength="6" value="${esc(p.short)}" style="width:110px"></label>
          <label>${th("admin.staff.role")}${roleSel(p.role)}</label></div>
        <label class="check"><input type="checkbox" name="reset"> ${th("admin.staff.reset")}</label>
        <label class="check"><input type="checkbox" name="blocked" ${p.state === "blocked" ? "checked" : ""}> ${th("admin.staff.blocked")}</label>
        <p class="hint">${th("admin.staff.edit_hint")}</p>`,
      extra: `<button type="button" class="btn danger s-del">${th("admin.common.delete")}</button>`,
      onOpen: (dlg) => dlg.querySelector(".s-del").addEventListener("click", async () => {
        if (!confirm(t("admin.staff.delete_q", { name: p.name }))) return;
        if (await guard(() => api("DELETE", `/staff/${p.id}`), t("admin.staff.deleted", { name: p.name }))) { dlg.close(); RENDER.staff(); }
      }),
      onSave: async (f) => {
        const body = {};
        if (f.name.value.trim() !== p.name) body.name = f.name.value.trim();
        if (f.short.value.trim().toUpperCase() !== p.short) body.short = f.short.value.trim();
        if (f.role.value !== p.role) body.role = f.role.value;
        const wantBlocked = f.blocked.checked;
        // Zurücksetzen und gesperrt: in derselben Anfrage (der Server schreibt alles zusammen oder nichts)
        if (f.reset.checked) { body.action = "reset"; if (wantBlocked) body.blocked = true; }
        else if (wantBlocked !== (p.state === "blocked")) body.action = wantBlocked ? "block" : "unblock";
        if (!Object.keys(body).length) return true;
        const ok = await act(body, t("admin.common.saved"));
        RENDER.staff();                                   // Stand neu zeigen (auch nach Fehler: inzwischen anderswo geändert)
        if (ok?.start_code) showCode(`${p.name} · ${p.short}`, ok.start_code);
        return !!ok;
      },
    }));
  });
};
