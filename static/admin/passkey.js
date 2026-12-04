/* FestPOS – Verwaltung › Passkeys (S5, app/passkey.py): statt des Codes aus der Authenticator-App bei der Anmeldung
   und beim Bestätigen. Nur unter einem Namen (https://festpos.local:8443), nie unter der IP-Adresse – das verlangen die
   Browser. Einrichten nur mit eingeschaltetem zweiten Faktor (Code und Wiederherstellungs-Codes bleiben die Grundlage). */
import { $, api, esc, fmtTime, TOKEN, toast } from "./core.js";

export const pkSupported = () => !!window.PublicKeyCredential && !!navigator.credentials;
// Unter einer IP-Adresse gehen Passkeys nicht: dann gar nicht erst anbieten
export const pkHere = () => pkSupported() && !/^\d+\.\d+\.\d+\.\d+$|^\[/.test(location.hostname);

const b64u = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf))).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const unb64u = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0));

async function call(method, path, body) {
  let r;
  try {
    r = await fetch("/api/admin" + path, { method, body: body === undefined ? undefined : JSON.stringify(body),
      headers: { ...(TOKEN ? { Authorization: "Bearer " + TOKEN } : {}), "Content-Type": "application/json", "X-Festpos-UI": "1",
        "X-Festpos-Lang": I18n.lang } });
  } catch { return { ok: false, msg: t("admin.common.server_unreachable") }; }
  const d = await r.json().catch(() => null);
  if (r.ok) return { ok: true, data: d };
  const det = d?.detail;
  return { ok: false, status: r.status, msg: typeof det === "string" ? det : t("admin.common.error_status", { status: r.status }) };
}
export const pkCall = call;

// Passkey benutzen: Optionen vom Server -> Browser fragt (Fingerabdruck, PIN …) -> Antwort für den Server
export async function pkGet(o) {
  const pk = o.publicKey;
  let cred;
  try {
    cred = await navigator.credentials.get({ publicKey: { ...pk, challenge: unb64u(pk.challenge),
      allowCredentials: (pk.allowCredentials || []).map((c) => ({ ...c, id: unb64u(c.id) })) } });
  } catch { return null; }                             // abgebrochen oder kein passender Passkey
  if (!cred) return null;
  const r = cred.response;
  return { token: o.token, cred_id: b64u(cred.rawId), client_data: b64u(r.clientDataJSON), auth_data: b64u(r.authenticatorData),
    signature: b64u(r.signature) };
}
async function pkCreate(o) {
  const pk = o.publicKey;
  let cred;
  try {
    cred = await navigator.credentials.create({ publicKey: { ...pk, challenge: unb64u(pk.challenge),
      user: { ...pk.user, id: unb64u(pk.user.id) }, excludeCredentials: (pk.excludeCredentials || []).map((c) => ({ ...c, id: unb64u(c.id) })) } });
  } catch { return null; }
  if (!cred) return null;
  return { client_data: b64u(cred.response.clientDataJSON), attestation: b64u(cred.response.attestationObject) };
}

// Benutzermenü › Zweiter Faktor › Passkeys: Liste, hinzufügen (mit Passwort), löschen
export async function openPasskeys() {
  const r = await call("GET", "/me/passkeys");
  if (!r.ok) { toast(r.msg, true); return; }
  const d = r.data, usable = d.usable_here && pkSupported();
  const dlg = document.createElement("dialog");
  dlg.className = "dlg pk-dlg";
  dlg.innerHTML = `<form method="dialog">
    <h3>${th("admin.passkey.title")}</h3>
    <p class="hint">${th("admin.passkey.intro")}</p>
    ${d.passkeys.length ? `<ul class="pk-list">${d.passkeys.map((p) => `<li><b>${esc(p.name || "")}</b>
      <span class="hint">${th("admin.passkey.added", { time: fmtTime(p.created_at) })}${p.last_used ? " · " + th("admin.passkey.used", { time: fmtTime(p.last_used) }) : ""}</span>
      <button type="button" class="btn sm danger" data-del="${p.id}">${th("admin.common.delete")}</button></li>`).join("")}</ul>`
      : `<p>${th("admin.passkey.none")}</p>`}
    ${!d.totp_on ? `<p class="warnbox">${th("err.passkey.totp_first")}</p>`
      : !usable ? `<p class="warnbox">${th("admin.passkey.not_here")}</p>`
      : `<div class="form col"><label class="field">${th("admin.passkey.name")}<input name="name" maxlength="60" placeholder="${th("admin.passkey.name_ex")}"></label>
        <label class="field">${th("admin.confirm.password")}<input type="password" name="password" autocomplete="current-password"></label>
        <label class="field">${th("admin.login.code")}<input name="totp" autocomplete="one-time-code" inputmode="numeric" maxlength="20" spellcheck="false"></label></div>`}
    <p class="err" hidden></p>
    <div class="form dlg-foot"><button type="button" class="btn" data-x>${th("admin.common.close")}</button>
      ${d.totp_on && usable ? `<button type="submit" class="btn pri">${th("admin.passkey.add")}</button>` : ""}</div></form>`;
  document.body.appendChild(dlg);
  dlg.addEventListener("close", () => dlg.remove());
  const err = (m) => { const e = $(".err", dlg); e.textContent = m || ""; e.hidden = !m; };
  $("[data-x]", dlg).addEventListener("click", () => dlg.close());
  dlg.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-del]");
    if (!b || !confirm(t("admin.passkey.delete_q"))) return;
    // kritische Aktion: api() fragt bei Bedarf nach Passwort und Code (428 -> «Bitte bestätigen»)
    try { await api("DELETE", `/me/passkeys/${b.dataset.del}`); } catch (ex) { err(ex.message); return; }
    dlg.close();
    openPasskeys();
  });
  $("form", dlg).addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    if (!f.password?.value) { err(t("admin.passkey.need_password")); f.password?.focus(); return; }
    if (!f.totp?.value.trim()) { err(t("admin.passkey.need_code")); f.totp?.focus(); return; }
    const o = await call("POST", "/me/passkeys/options");
    if (!o.ok) { err(o.msg); return; }
    const c = await pkCreate(o.data);
    if (!c) { err(t("admin.passkey.cancelled")); return; }
    const x = await call("POST", "/me/passkeys", { token: o.data.token, name: f.name.value.trim(), password: f.password.value, code: f.totp.value.trim(), ...c });
    if (!x.ok) { err(x.msg); return; }
    toast(t("admin.passkey.added_done"));
    dlg.close();
    openPasskeys();
  });
  dlg.showModal();
}
