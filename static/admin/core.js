/* FestPOS – Verwaltung › Grundlagen: Hilfen ($, esc, chf …), Anmeldung (Token, Rolle), api(), guard(), Meldungen, Downloads. */

export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];
export const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
export const chf = (c) => {
  const fr = Math.floor(Math.abs(c) / 100).toString().replace(/\B(?=(\d{3})+(?!\d))/g, "'");
  return (c < 0 ? "−" : "") + fr + "." + String(Math.abs(c) % 100).padStart(2, "0");
};
export function parsePrice(s) {                         // Betrag in Rappen; nicht lesbar oder negativ -> null (R93)
  const v = String(s).replace(/chf|fr\.?|\s|'/gi, "").replace(",", ".").replace(/\.[-–]$|\.$/, "");
  if (!/^\d+(\.\d{1,2})?$/.test(v)) return null;
  const [fr, rp = ""] = v.split(".");
  return +fr * 100 + +((rp + "00").slice(0, 2));
}
// Heute in Ortszeit als JJJJ-MM-TT (toISOString wäre UTC: kurz nach Mitternacht noch der Vortag, R101)
export const localDay = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`; };
// R103: Ein Bereich, der sich selbst auffrischt, wartet, solange dort jemand tippt, etwas eingegeben, angekreuzt oder
// eine Datei gewählt hat. Offene <details> (z.B. ein Fehlerprotokoll) bleiben beim Neuzeichnen offen.
export function boxBusy(el, checks = true) {             // checks=false: Häkchen allein halten nicht an
  if (!el) return false;
  const a = document.activeElement;
  if (a && el.contains(a) && a.matches(checks ? "input, select, textarea" : "input:not([type=checkbox]):not([type=radio]), select, textarea")) return true;
  return [...el.querySelectorAll("input, textarea")].some((x) => (x.type === "file" ? x.files?.length > 0
    : x.type === "checkbox" || x.type === "radio" ? checks && x.checked !== x.defaultChecked : x.value !== x.defaultValue));
}
export function softDraw(el, html) {
  if (!el || boxBusy(el)) return false;
  const open = [...el.querySelectorAll("details")].map((d) => d.open);
  el.innerHTML = html;
  const ds = el.querySelectorAll("details");
  if (ds.length === open.length) ds.forEach((d, i) => { if (open[i]) d.open = true; });
  return true;
}
export const fmtTime = (iso) => iso ? iso.replace("T", " ").slice(5, 16).replace(/^(\d\d)-(\d\d)/, "$2.$1.") : "";
export const fmtDate = (iso) => {
  if (!iso) return "–";
  try { return new Date(iso.slice(0, 10) + "T12:00:00").toLocaleDateString(I18n.locale, { day: "2-digit", month: "2-digit", year: "numeric" }); }
  catch { return iso.slice(0, 10).split("-").reverse().join("."); }
};
export const LANG_KEY = "festpos.admin.lang";
export const myLang = () => { try { return localStorage.getItem(LANG_KEY) || ""; } catch { return ""; } };
export let LANGS = [];                                 // verfügbare Sprachen (aus den Einstellungen)
// FestPOS-Netz (T-0-N/FestPOS#2, GET /netinfo): Netz, VIP und Beispieladressen – statt fester 192.168.55.x
export let NET = { net: "192.168.55.0/24", vip: "192.168.55.10", examples: {} };
export const netEx = (k) => NET.examples?.[k] || "";
let NET_KNOWN = false;                                 // erst nach /netinfo: sonst nur die Vorgabe oben
export function setNet(n) { if (n?.net) { NET = n; NET_KNOWN = true; } }
export const netKnown = () => NET_KNOWN;

// ------------------------------------------------------------------ API
export let TOKEN = sessionStorage.getItem("festpos.token") || "";
sessionStorage.removeItem("festpos.admin");          // ältere Versionen speicherten hier das Passwort
const auth = () => "Bearer " + TOKEN;
// Wer angemeldet ist: Name, Rolle und Rechte (auth.py: orders, jobs, … und «admin» nur für die Rolle Admin). Was
// erlaubt ist, entscheidet der Server – hier wird nur ausgeblendet, was ohnehin abgelehnt würde. can("x") = Recht x,
// can(["x", "y"]) = eines davon, can("base") = angemeldet.
export let ME = (() => { try { return JSON.parse(sessionStorage.getItem("festpos.me") || "null"); } catch { return null; } })();
export const can = (need) => !!ME && [need].flat().some((p) => p === "base" || (ME.perms || []).includes(p));
export const ROLE_KEY = { view: "admin.users.role_view", lead: "admin.users.role_lead", admin: "admin.users.role_admin" };
// Name einer Rolle: feste übersetzt, eigene wie eingetragen (roles: Liste aus GET /users, sonst die eigene Rolle)
export const roleName = (id, roles = []) => (ROLE_KEY[id] ? t(ROLE_KEY[id])
  : roles.find((r) => r.id === id)?.name || (id === ME?.role ? ME?.role_name : null) || id);
export function setMe(m) { ME = m; try { sessionStorage.setItem("festpos.me", JSON.stringify(m)); } catch { /* egal */ } }
export function forgetLogin() { TOKEN = ""; ME = null; for (const k of ["festpos.token", "festpos.me", "festpos.idle"]) sessionStorage.removeItem(k); }

// Zustand eines Druckers aus dem Fehlercode (nie aus dem Text – der ist übersetzt)
const ERR = { paper_out: "admin.err.paper_out", cover_open: "admin.err.cover_open", printer_error: "admin.err.printer_error",
  no_status: "admin.err.no_status",
  rerouted: "admin.err.rerouted", uncertain: "admin.err.uncertain", render: "admin.err.render",
  monitor: "admin.err.monitor", monitor_only: "admin.err.monitor_only" };          // T65 E4: Station nur Monitor
export const errLabel = (code) => t(ERR[code] || "admin.err.unreachable");
class ApiError extends Error {
  constructor(msg, status = 0, detail = null) { super(msg); this.status = status; this.detail = detail; }    // status: z.B. 428 = Passwort nötig (Sicherung); detail: Antwort des Servers
}
// Anmeldeformular bei «nicht angemeldet»: setzt shell.js (ein Import von dort gäbe einen Ring core <-> shell)
let showLogin = () => {};
export function setLoginView(fn) { showLogin = fn; }
// Kritische Aktion (T-0-N/FestPOS#9): Server antwortet 428 «confirm_needed» -> Fenster «Bitte bestätigen», danach
// dieselbe Anfrage nochmals; 403 «totp_setup» -> zweiten Faktor einrichten. Beides setzt twofa.js.
let confirmView = async () => false, setupView = () => {};
export function setTwofaViews(confirm, setup) { confirmView = confirm; setupView = setup; }
const detailText = (d, status) => (typeof d === "string" ? d : typeof d?.text === "string" ? d.text
  : Array.isArray(d) ? d.map((x) => `${x.loc?.slice(-1)[0]}: ${x.msg}`).join(", ") : t("admin.common.error_status", { status }));
export async function api(method, path, body, { raw = false, again = false } = {}) {
  const headers = { Authorization: auth(), "X-Festpos-UI": "1", "X-Festpos-Lang": I18n.lang };
  let payload = body;
  if (body && !(body instanceof FormData)) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  let r;
  try { r = await fetch("/api/admin" + path, { method, headers, body: payload }); }
  catch { throw new ApiError(t("admin.common.server_unreachable")); }
  if (r.status === 401) { forgetLogin(); showLogin(t("admin.login.again")); throw new ApiError(t("admin.login.not_logged_in")); }
  if (r.status === 428 || r.status === 403) {
    const d = await r.clone().json().then((x) => x?.detail).catch(() => null);
    if (d?.code === "confirm_needed" && !again) {
      if (await confirmView()) return api(method, path, body, { raw, again: true });
      throw new ApiError(t("admin.confirm.cancelled"));            // ohne 428: Sicherung fragt sonst nach dem Passwort
    }
    if (d?.code === "totp_setup") setupView();
  }
  if (raw) {
    if (r.ok) return r;
    let d = null;
    try { d = (await r.json()).detail; } catch { /* keine JSON-Antwort */ }
    throw new ApiError(detailText(d, r.status), r.status);
  }
  let data = null;
  try { data = await r.json(); } catch { /* leer */ }
  if (!r.ok && !(r.status === 422 && data?.summary)) {
    throw new ApiError(detailText(data?.detail, r.status), r.status, data?.detail ?? null);
  }
  return data;
}
// Karte, deren Daten nicht geladen werden konnten (Netz, Server): Fehler zeigen statt «ausgeschaltet» oder «leer»
export const loadErrorCard = (titleKey, tab = "") => `<div class="card"${tab ? ` data-in="${tab}"` : ""}><h3>${th(titleKey)}</h3>
  <p class="err">${th("admin.common.load_failed")}</p><button type="button" class="btn" data-reload>${th("admin.common.reload")}</button></div>`;
export async function guard(fn, okMsg) {
  try { const r = await fn(); if (okMsg) toast(okMsg); return r; }
  catch (e) { if (!(e instanceof ApiError && e.message === t("admin.login.not_logged_in"))) toast(e.message, true); return undefined; }
}

let toastTimer;
export function toast(msg, bad = false) {
  $$(".toast").forEach((e) => e.remove());
  const el = document.createElement("div");
  el.className = "toast" + (bad ? " bad" : ""); el.textContent = msg; el.setAttribute("role", "status");
  // T77: Bei offenem Fenster (showModal, oberste Ebene) läge die Meldung sonst dahinter – also ins Fenster; schliesst
  // es, wandert die Meldung zurück auf die Seite und bleibt bis zum Ablauf sichtbar.
  const dlg = [...document.querySelectorAll("dialog[open]")].pop();
  if (dlg) {
    dlg.appendChild(el);
    dlg.addEventListener("close", () => { if (el.parentNode === dlg) document.body.appendChild(el); }, { once: true });
  } else document.body.appendChild(el);
  clearTimeout(toastTimer); toastTimer = setTimeout(() => el.remove(), bad ? 7000 : 2500);
}
export const flash = (el) => { el.classList.remove("saved"); void el.offsetWidth; el.classList.add("saved"); };
export const wordOf = (st) => (st?.table_word === "Platz"
  ? { one: t("admin.word.seat"), many: t("admin.word.seats") } : { one: t("admin.word.table"), many: t("admin.word.tables") });

export const piName = (id) => String(id ?? "").toUpperCase();

// Downloads laufen über fetch + Blob: funktioniert auch, solange das Zertifikat am PC
// nicht installiert ist (Chrome blockiert dann normale Download-Links stillschweigend).
export async function download(path, name) {
  const r = await guard(() => api("GET", path, null, { raw: true }));
  if (!r) return;
  const url = URL.createObjectURL(await r.blob());
  Object.assign(document.createElement("a"), { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}

// von anderen Modulen gesetzt (importierte Variablen sind dort nur lesbar)
export function setLangs(v) { LANGS = v; }
export function setToken(v) { TOKEN = v; }
