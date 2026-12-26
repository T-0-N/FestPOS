/* FestPOS – Bestell-App › Persönliche Anmeldung (app/staff.py): jede Person meldet sich mit Name (Kachel oder Kürzel)
   und eigener PIN an – statt einer PIN fürs Gerät. «Neu hier?» mit Freigabe durch die Festleitung, Personal für die
   Festleitung am Handheld, Abmelden mit Übergabe der offenen Tische.

   Die PIN prüft der Pi. Ohne Verbindung kommt nur wieder hinein, wer innerhalb der eingestellten Dauer schon an diesem
   Gerät angemeldet war (langsamer PBKDF2-Prüfwert nur dieser Person, staffKnown). Der Ausweis (Token) geht mit jeder
   Anfrage mit (net.js) und reist mit jeder Bestellung im Ausgang (send.js): so bleibt eine später gesendete Bestellung
   bei der Person, die sie aufgenommen hat. Warenkorb pro Person (app.js cartKey). */
"use strict";

const staffCfg = () => S.boot?.staff || { on: false };
const staffOn = () => !!staffCfg().on;
const staffPeople = () => staffCfg().people || [];
const staffLen = () => staffCfg().pin_len || 4;          // Länge für neue PINs (Einstellung)
// Länge der Tastatur: beim Anmelden die der eigenen PIN (bleibt, auch wenn die Einstellung inzwischen anders ist)
const START_LEN = 6;                                     // Start-Code für die erste PIN (app/staff.py, R56)
const padLen = () => (SL.step === "code" ? START_LEN : SL.step === "pin" ? personOf(SL.id)?.pin_len
  : SL.step === "approvepin" ? personOf(SL.lead)?.pin_len : null) || staffLen();
const staffValid = () => !!S.staff?.token && S.staff.exp > Date.now();
const staffLead = () => staffOn() && staffValid() && S.staff.role === "lead";
const ROLE_KEY = { service: "app.staff.role_service", storno: "app.staff.role_storno", lead: "app.staff.role_lead", gate: "app.staff.role_gate" };
const LEAD_GRANTS = ["service", "storno", "gate"];        // was die Festleitung am Handheld vergeben darf
const roleText = (r) => th(ROLE_KEY[r] || ROLE_KEY.service);
const personOf = (id) => staffPeople().find((p) => p.id === id);
// Anmelde-Bildschirm: Schritt (pick, pin, code, newpin, newpin2, enrol, wait, approve, approvepin), gewählte Person,
// Eingabe; code: geprüfter Start-Code (Person ohne PIN, geht mit der neuen PIN an den Pi)
const SL = { step: "pick", id: null, pin: "", first: "", filter: "", msg: "", enrol: null, lead: null, busy: false, code: "" };
let slFails = 0, slBlockedUntil = 0;

// Gekannte Personen dieses Geräts (Wiederanmelden ohne Verbindung) – abgelaufene fallen weg
function staffKnown() {
  const k = store.get("staffKnown", {}), now = Date.now(), out = {};
  for (const [id, v] of Object.entries(k || {})) if (v && v.exp > now) out[id] = v;
  return out;
}
const staffRecent = () => store.get("staffRecent", []).filter((id) => personOf(id));

// ---------- Anmelde-Bildschirm (liegt über allem, wie die PIN-Sperre)
function staffLockStart() {
  SL.pin = ""; SL.first = ""; SL.msg = ""; SL.enrol = null; SL.lead = null; SL.filter = ""; SL.code = "";
  if (S.staff && personOf(S.staff.id)) { SL.step = "pin"; SL.id = S.staff.id; }
  else { SL.step = "pick"; SL.id = null; }
}
function showStaffLock() {
  let el = $("#lock");
  if (!el) { el = document.createElement("div"); el.id = "lock"; el.className = "lock"; document.body.appendChild(el); }
  const title = { enrol: "app.staff.new_title", wait: "app.staff.wait_title", approve: "app.staff.approve_title",
    approvepin: "app.staff.approve_title", code: "app.staff.newpin_title", newpin: "app.staff.newpin_title", newpin2: "app.staff.newpin_title" }[SL.step] || "app.staff.title";
  el.innerHTML = `<section class="view table-view">
    <header class="top lock-top">${logoImg()}<h1><i class="lock-ico">${ICON.lock}</i>${th(title)}</h1><span class="net" data-s="${S.net}"><i></i><span>${esc(S.boot?.cert?.name || "")}</span></span></header>
    ${slBody()}
  </section>`;
  if (SL.step === "enrol") $("#slname")?.focus();
}
function slBody() {
  switch (SL.step) {
    case "pin": case "code": case "newpin": case "newpin2": case "approvepin": return slPadView();
    case "enrol": return slEnrolView();
    case "wait": return slWaitView();
    default: return slPickView();
  }
}
// Kacheln: zuerst die Personen, die zuletzt an diesem Gerät waren; mit vielen Personen ein Suchfeld (Kürzel/Name)
function slTiles(list, act = "sl-pick") {
  return list.map((p) => `<button class="sl-p" data-act="${act}" data-id="${p.id}"><b>${esc(p.name)}</b><small>${esc(p.short)}</small></button>`).join("");
}
function slMatches() {
  const f = SL.filter.trim().toLowerCase();
  const all = staffPeople();
  if (!f) return all;
  return all.filter((p) => p.short.toLowerCase() === f).concat(
    all.filter((p) => p.short.toLowerCase() !== f && (p.short.toLowerCase().startsWith(f) || p.name.toLowerCase().includes(f))));
}
// Bei der Freigabe («approve») wählen die Kacheln die Festleitung (sl-lead), sonst die Person zum Anmelden (sl-pick)
function slListHTML() {
  const people = staffPeople(), act = SL.step === "approve" ? "sl-lead" : "sl-pick";
  if (!people.length) return `<p class="sl-empty">${th("app.staff.nobody")}</p>`;
  if (SL.filter.trim()) {
    const m = slMatches();
    return m.length ? `<div class="sl-grid">${slTiles(m, act)}</div>` : `<p class="sl-empty">${th("app.staff.no_match")}</p>`;
  }
  if (SL.step === "approve") return `<div class="sl-grid">${slTiles(people, act)}</div>`;
  const recent = staffRecent().map(personOf).filter(Boolean);
  return `${recent.length ? `<h2 class="sl-h">${th("app.staff.recent")}</h2><div class="sl-grid">${slTiles(recent)}</div>
    <h2 class="sl-h">${th("app.staff.all")}</h2>` : ""}<div class="sl-grid">${slTiles(people)}</div>`;
}
function slPickView() {
  const many = staffPeople().length > 6;
  return `<p class="sl-lead">${th(SL.step === "approve" ? "app.staff.approve_pick" : "app.staff.pick")}</p>
    ${many ? `<label class="field sl-filter">${th("app.staff.filter")}<input id="slfilter" value="${esc(SL.filter)}" maxlength="30"
      autocomplete="off" autocapitalize="characters" enterkeyhint="go"></label>` : ""}
    <div id="sllist">${slListHTML()}</div>
    <p id="pinmsg" class="pinmsg">${esc(SL.msg)}</p>
    <div class="sl-foot">${SL.step === "approve"
      ? `<button class="link" data-act="sl-back">${th("app.common.back")}</button>`
      : `<button class="link" data-act="sl-new">${th("app.staff.new_link")}</button>`}</div>`;
}
function slPadView() {
  const who = SL.step === "approvepin" ? personOf(SL.lead) : SL.enrol ? { label: SL.enrol.name } : personOf(SL.id);
  const label = SL.step === "code" ? t("app.staff.code") : SL.step === "newpin" ? t("app.staff.newpin")
    : SL.step === "newpin2" ? t("app.staff.newpin2") : t("app.staff.pin_of", { name: who?.label || "?" });
  const hint = SL.step === "code" ? th("app.staff.code_hint")
    : SL.step.startsWith("newpin") ? `${SL.code ? `${th("app.staff.code_ok")}<br>` : ""}${th("app.staff.newpin_hint", { count: staffLen() })}` : "";
  return `<div class="table-display"><span>${esc(label)}</span><output id="pinout" class="num pindots">${pinDots(SL.pin.length, padLen())}</output></div>
    ${hint ? `<p class="sl-hint">${hint}</p>` : ""}
    <div class="pad">
      ${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button data-act="sl-d" data-d="${n}">${n}</button>`).join("")}
      <span></span><button data-act="sl-d" data-d="0">0</button>
      <button class="k-fn" data-act="sl-del" aria-label="${th("app.common.delete")}">${ICON.del}</button>
    </div>
    <p id="pinmsg" class="pinmsg">${esc(SL.msg)}</p>
    <div class="sl-foot"><button class="link" data-act="sl-back">${th(SL.step === "pin" && !SL.enrol ? "app.staff.other" : "app.common.back")}</button></div>`;
}
function slEnrolView() {
  const e = SL.enrol || {};
  return `<p class="sl-lead">${th("app.staff.new_text")}</p>
    <label class="field">${th("app.staff.first_name")}<input id="slname" value="${esc(e.name || "")}" maxlength="30" autocomplete="off" enterkeyhint="next"></label>
    <label class="field">${th("app.staff.short")}<input id="slshort" value="${esc(e.short || "")}" maxlength="6" autocomplete="off"
      autocapitalize="characters" enterkeyhint="done"></label>
    <p class="sl-hint">${th("app.staff.short_hint")}</p>
    <p id="pinmsg" class="pinmsg">${esc(SL.msg)}</p>
    <div class="spacer"></div>
    <button class="go" data-act="sl-enrol-next">${th("app.staff.new_next")}</button>
    <div class="sl-foot"><button class="link" data-act="sl-back">${th("app.common.cancel")}</button></div>`;
}
function slWaitView() {
  return `<p class="sl-lead">${th("app.staff.wait_text", { name: SL.enrol?.name || "" })}</p>
    <p id="pinmsg" class="pinmsg">${esc(SL.msg)}</p>
    <div class="spacer"></div>
    <button class="go" data-act="sl-approve">${th("app.staff.approve_now")}</button>
    <div class="sl-foot"><button class="link" data-act="sl-done">${th("app.staff.wait_later")}</button></div>`;
}
function slMsg(text) {
  SL.msg = text || "";
  const m = $("#pinmsg");
  if (m) m.textContent = SL.msg;
}
function slGo(step, extra = {}) { Object.assign(SL, { step, pin: "", msg: "" }, extra); showStaffLock(); }

// ---------- Eingaben (input.js leitet alle «sl-…» und «st-…» hierher)
function staffAct(act, b) {
  if (act.startsWith("st-")) return staffMenuAct(act, b);
  switch (act) {
    case "sl-pick": {
      const p = personOf(+b.dataset.id);
      if (!p) return;
      buzz(8);
      slGo(p.has_pin === false ? "code" : "pin", { id: p.id, enrol: null, code: "" });
      break;
    }
    case "sl-lead": buzz(8); slGo("approvepin", { lead: +b.dataset.id }); break;
    case "sl-d":
      if (SL.busy || SL.pin.length >= padLen()) return;
      SL.pin += b.dataset.d; buzz(8);
      $("#pinout").innerHTML = pinDots(SL.pin.length, padLen());
      if (SL.pin.length === padLen()) slComplete();
      break;
    case "sl-del": SL.pin = SL.pin.slice(0, -1); $("#pinout").innerHTML = pinDots(SL.pin.length, padLen()); break;
    case "sl-back":
      if (SL.step === "approvepin") slGo("approve");
      else if (SL.step === "approve") slGo("wait");
      else if (SL.enrol && SL.step.startsWith("newpin")) slGo("enrol");
      else slGo("pick", { id: null, enrol: null });
      break;
    case "sl-new": slGo("enrol", { enrol: { name: "", short: "" }, id: null }); break;
    case "sl-enrol-next": slEnrolNext(); break;
    case "sl-approve": slGo("approve"); break;
    case "sl-done": slGo("pick", { id: null, enrol: null }); break;
  }
}
// Suchfeld: nur die Liste neu, das Feld behält den Fokus
document.addEventListener("input", (e) => {
  if (e.target.id !== "slfilter") return;
  SL.filter = e.target.value;
  const l = $("#sllist");
  if (l) l.innerHTML = slListHTML();
});
document.addEventListener("keydown", (e) => {          // Kürzel eingetippt + Enter: genau ein Treffer -> PIN
  if (e.target.id !== "slfilter" || e.key !== "Enter") return;
  const m = slMatches();
  if (m.length === 1 || (m[0] && m[0].short.toLowerCase() === SL.filter.trim().toLowerCase())) {
    if (SL.step === "approve") slGo("approvepin", { lead: m[0].id });           // Freigabe: Festleitung gewählt
    else slGo(m[0].has_pin === false ? "code" : "pin", { id: m[0].id, code: "" });
  }
});

// Gleiche Ziffern oder eine Folge (1234, 9876) – wie der Server (staff.weak_pin)
function weakPin(pin) {
  if (new Set(pin).size === 1) return true;
  const steps = new Set([...pin].slice(1).map((c, i) => (+c - +pin[i] + 10) % 10));
  return steps.size === 1 && (steps.has(1) || steps.has(9));
}
async function slComplete() {
  const pin = SL.pin;
  if (SL.step === "pin") return staffLogin(SL.id, pin);
  if (SL.step === "approvepin") return slApprove(pin);
  if (SL.step === "code") return slCheckCode(SL.id, pin);
  if (SL.step === "newpin") {
    if (weakPin(pin)) { SL.pin = ""; showStaffLock(); slMsg(t("app.staff.pin_weak")); buzz([80, 60, 80]); return; }
    slGo("newpin2", { first: pin });
    return;
  }
  if (SL.step === "newpin2") {
    if (pin !== SL.first) { slGo("newpin", { first: "" }); slMsg(t("app.staff.pin_mismatch")); buzz([80, 60, 80]); return; }
    if (SL.enrol) return slEnrolSend(pin);
    return slSetPin(SL.id, pin);
  }
}
async function slPost(path, body) {
  SL.busy = true;
  try {
    const r = await api(path, { method: "POST", body: JSON.stringify(body), timeout: 12000 });
    let j = {};
    try { j = await r.json(); } catch { /* egal */ }
    return { r, j };
  } catch { return { r: null, j: {} }; } finally { SL.busy = false; }
}
const slDetail = (j, fallback) => (typeof j.detail === "string" ? j.detail : j.detail?.text || fallback);
function slWrong(text) {
  SL.pin = "";
  const out = $("#pinout");
  if (out) out.innerHTML = pinDots(0, padLen());
  slMsg(text);
  buzz([80, 60, 80]);
}
async function staffLogin(id, pin) {
  if (Date.now() < slBlockedUntil) return slWrong(t("app.lock.wait"));
  const { r, j } = await slPost("/api/phone/staff/login", { id, pin });
  if (r?.ok) return staffLoggedIn(j, pin);
  if (r?.status === 409 && j.detail?.code === "need_pin") { slGo("code", { id, code: "" }); slMsg(slDetail(j, "")); return; }
  // R82: Pi antwortet, kann aber nicht prüfen (Neustart, Leaderwechsel, kein Quorum: 5xx, 408) – wie ohne Verbindung.
  // Entscheid: nicht bei 429 – das ist die Sperre nach falschen PINs, die der lokale Prüfwert nicht umgehen darf.
  if (r && !(r.status >= 500 || r.status === 408)) return slWrong(slDetail(j, t("app.lock.wrong")));
  // ohne Verbindung: nur, wer innerhalb der Dauer schon an diesem Gerät angemeldet war
  const k = staffKnown()[id];
  if (k && await pbkdf2Hex(pin, k.salt, k.iter) === k.hash) {
    slFails = 0;
    return staffUse({ ...k.staff, token: k.token, exp: k.exp }, true);
  }
  slFails += 1;
  if (slFails >= 5) { slBlockedUntil = Date.now() + 30000; slFails = 0; }
  slWrong(t(k ? "app.lock.wrong" : "app.staff.offline_first"));
}
// Start-Code prüfen (Person ohne PIN): erst danach die neue PIN, damit niemand eine fremde Person übernimmt (R56)
async function slCheckCode(id, code) {
  const { r, j } = await slPost("/api/phone/staff/check-code", { id, code });
  if (SL.step !== "code" || SL.id !== id) return;          // inzwischen zurück oder andere Person: Antwort veraltet
  if (r?.ok) return slGo("newpin", { id, code });
  slWrong(r ? slDetail(j, t("app.staff.failed")) : t("app.staff.offline_first"));
}
async function slSetPin(id, pin) {
  const { r, j } = await slPost("/api/phone/staff/set-pin", { id, pin, code: SL.code });
  if (r?.ok) return staffLoggedIn(j, pin);
  const again = j.detail?.code === "start_code";        // Code inzwischen ungültig (neuer erstellt, abgelaufen)
  slGo(again ? "code" : "newpin", { id, ...(again ? { code: "" } : {}) });
  slMsg(r ? slDetail(j, t("app.staff.failed")) : t("app.staff.offline_first"));
}
// «Neu hier?»: Name und Kürzel prüfen, dann PIN zweimal
function slEnrolNext() {
  const name = ($("#slname")?.value || "").trim().replace(/\s+/g, " "), short = ($("#slshort")?.value || "").trim().toUpperCase();
  SL.enrol = { name, short };
  if (!name) return slMsg(t("app.staff.name_missing"));
  if (!/^[0-9A-ZÄÖÜ]{2,6}$/.test(short)) return slMsg(t("app.staff.short_bad"));
  if (staffPeople().some((p) => p.short.toUpperCase() === short)) return slMsg(t("app.staff.short_taken", { short }));
  slGo("newpin");
}
async function slEnrolSend(pin) {
  const { r, j } = await slPost("/api/phone/staff/enrol", { ...SL.enrol, pin });
  if (r?.ok) { SL.enrol = { ...SL.enrol, id: j.id, pin }; slGo("wait"); return; }
  slGo("enrol");
  slMsg(r ? slDetail(j, t("app.staff.failed")) : t("app.staff.offline_first"));
}
// Freigabe sofort am selben Gerät: Festleitung wählt sich und tippt ihre PIN – danach ist die neue Person angemeldet
async function slApprove(pin) {
  const e = SL.enrol;
  const { r, j } = await slPost(`/api/phone/staff/${e.id}/approve`, { lead_id: SL.lead, lead_pin: pin });
  if (!r?.ok) return slWrong(r ? slDetail(j, t("app.lock.wrong")) : t("app.staff.offline_first"));
  toast(t("app.staff.approved", { name: e.name }));
  await loadBoot();
  const res = await slPost("/api/phone/staff/login", { id: e.id, pin: e.pin });
  if (res.r?.ok) return staffLoggedIn(res.j, e.pin);
  slGo("pick", { enrol: null });
}

// ---------- Angemeldet
async function staffLoggedIn(j, pin) {
  const k = staffKnown();
  const first = !store.get("staffSeen", []).includes(j.staff.id);
  k[j.staff.id] = { ...j.offline, token: j.token, exp: j.exp * 1000, staff: j.staff };
  store.set("staffKnown", k);
  store.set("staffRecent", [j.staff.id, ...store.get("staffRecent", []).filter((x) => x !== j.staff.id)].slice(0, 6));
  if (first) store.set("staffSeen", [...store.get("staffSeen", []), j.staff.id].slice(-200));
  slFails = 0;
  staffUse({ ...j.staff, token: j.token, exp: j.exp * 1000 }, false);
  if (first && S.boot?.tutorial_auto) setTimeout(() => { if (!S.tour && !S.locked) startTour(); }, 400);
}
// Person übernehmen: anderer Warenkorb (pro Person), Name im Kopf und auf dem Bon, Rechte neu vom Server
// Der Pi nimmt den Ausweis nicht mehr (abgelaufen, gesperrt, Rolle geändert; Review 2026-12, R7): Anmeldung zeigen.
// Die Person bleibt gewählt; was im Ausgang wartet, geht weiter. sent: der Ausweis dieser Anfrage – eine späte Antwort
// zu einem älteren Ausweis sperrt eine inzwischen neue Anmeldung nicht.
async function staffRejected(r, sent) {
  let j = {};
  try { j = await r.json(); } catch { /* egal */ }
  if (j.detail?.code !== "staff_login" || (S.staff?.token || undefined) !== sent) return;
  if (S.staff) { S.staff = { ...S.staff, exp: 0 }; store.set("staff", S.staff); }
  lock();
}
function staffUse(person, offline) {
  const changed = S.staff?.id !== person.id;
  S.staff = person;
  store.set("staff", person);
  S.device = person.label;
  store.set("device", person.label);
  S.locked = false; S.pinInput = "";
  store.set("locked", false); store.set("unlocked", true); store.set("lastActive", Date.now());
  hideLock();
  buzz(30);
  if (changed) {
    S.cart = loadCart(); S.depotBack = store.get(cartKey("depot"), null); S.table = null; S.input = ""; S.pay = null; S.nb = null;
    S.view = "table"; history.replaceState({ view: "table" }, "");
  }
  render();
  toast(t(offline ? "app.staff.hello_offline" : "app.staff.hello", { name: person.name }));
  loadBoot();
  if (tabsOn()) loadTabs(true);
}
// Abmelden: offene Tische behalten oder übergeben, dann zurück zur Anmeldung (Warenkorb bleibt bei der Person)
async function staffLogout(force = false) {
  if (!S.staff) return;
  if (!force && tabsOn() && staffValid()) {
    await loadTabs(true);
    const mine = TABS.list.filter((x) => x.mine && !x.test);
    if (mine.length) return openLogoutTabs(mine);
  }
  api("/api/phone/staff/logout", { method: "POST" }).catch(() => {});
  closeSheet();
  if (S.test) setTest(false, "app");
  S.staff = null;
  store.del("staff");
  S.device = "";
  store.set("device", "");
  S.cart = loadCart(); S.depotBack = store.get(cartKey("depot"), null); S.table = null; S.input = ""; S.pay = null; S.nb = null;
  S.view = "table"; history.replaceState({ view: "table" }, "");
  render();
  toast(t("app.staff.bye"));
  lock();
}
function openLogoutTabs(mine) {
  S.logoutTabs = mine.map((x) => x.id);
  openSheet(`<h2>${th("app.staff.tabs_title", { count: mine.length })}</h2>
    <p class="muted">${th("app.staff.tabs_text", { tables: mine.map((x) => x.table).join(", ") })}</p>
    <div class="actions"><button class="alt" data-act="st-tabs-give">${th("app.staff.tabs_give")}</button>
      <button class="go" data-act="st-logout-keep">${th("app.staff.tabs_keep")}</button>
      <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`);
}
function openGiveTabs() {
  const others = staffPeople().filter((p) => p.id !== S.staff?.id);
  openSheet(`<h2>${th("app.staff.give_title")}</h2>
    ${others.length ? `<div class="sl-grid">${slTiles(others, "st-give")}</div>` : `<p class="muted">${th("app.staff.give_nobody")}</p>`}
    <div class="actions"><button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`);
}
async function giveTabs(to) {
  const r = await api("/api/phone/staff/transfer", { method: "POST", body: JSON.stringify({ tabs: S.logoutTabs || [], to }) }).catch(() => null);
  let j = {};
  try { j = await r?.json(); } catch { /* egal */ }
  if (!r?.ok) return toast(r ? slDetail(j, t("app.staff.failed")) : t("app.staff.offline_first"), true);
  toast(t("app.staff.given", { name: j.to }));
  staffLogout(true);
}

// ---------- Einstellungen und Personal (Festleitung)
function staffSettingsHTML() {
  const p = S.staff;
  return `<div class="sl-me"><span>${th("app.staff.me")}</span><b>${esc(p?.label || "")}</b><small>${esc(p?.short || "")} · ${roleText(p?.role)}</small></div>
    <div class="actions"><button class="alt" data-act="st-logout">${th("app.staff.logout")}</button>
      ${staffLead() ? `<button class="alt" data-act="st-admin">${th("app.staff.manage")}</button>` : ""}</div>`;
}
const ST = { list: [], add: null };
async function openStaffAdmin() {
  let j = null;
  try { const r = await api("/api/phone/staff"); if (r.ok) j = await r.json(); else toast(slDetail(await r.json(), t("app.staff.failed")), true); }
  catch { toast(t("app.staff.offline_first"), true); }
  if (!j) return;
  ST.list = j.people;
  const pend = ST.list.filter((p) => p.state === "pending"), rest = ST.list.filter((p) => p.state !== "pending");
  const row = (p) => `<button class="tl-row${p.state === "blocked" ? " late" : ""}" data-act="st-person" data-id="${p.id}">
      <b>${esc(p.name)} · ${esc(p.short)}</b><span>${roleText(p.role)}${p.state === "blocked" ? ` · ${th("app.staff.blocked")}` : ""}${p.has_pin ? "" : ` · ${th("app.staff.no_pin")}`}</span>
      <strong>${p.tabs ? th("app.staff.n_tabs", { count: p.tabs }) : ""}</strong></button>`;
  openSheet(`<h2>${th("app.staff.manage")}</h2>
    ${pend.length ? `<h3 class="sl-h">${th("app.staff.pending")}</h3><div class="tab-list">${pend.map((p) => `<div class="sl-pend"><b>${esc(p.name)} · ${esc(p.short)}</b>
      <button class="alt" data-act="st-reject" data-id="${p.id}">${th("app.staff.reject")}</button>
      <button class="alt" data-act="st-ok" data-id="${p.id}">${th("app.staff.approve")}</button></div>`).join("")}</div>` : ""}
    ${pend.length ? `<h3 class="sl-h">${th("app.staff.people")}</h3>` : ""}<div class="tab-list">${rest.map(row).join("")}</div>
    <div class="actions"><button class="go" data-act="st-add">${th("app.staff.add")}</button>
      <button class="alt" data-act="close-sheet">${th("app.status.close")}</button></div>`);
}
function openStaffPerson(p) {
  const self = p.id === S.staff?.id, lead = p.role === "lead";
  openSheet(`<h2>${esc(p.name)} · ${esc(p.short)}</h2>
    <p class="muted">${roleText(p.role)}${p.last_login ? ` · ${th("app.staff.last", { when: fmtWhen(p.last_login) })}` : ""}</p>
    ${lead && !self ? `<p class="muted">${th("app.staff.lead_admin")}</p>` : `<div class="actions">
      ${!self ? `<div class="seg">${LEAD_GRANTS.map((r) => `<button data-act="st-role" data-id="${p.id}" data-v="${r}" aria-pressed="${p.role === r}">${roleText(r)}</button>`).join("")}</div>` : ""}
      <button class="alt" data-act="st-reset" data-id="${p.id}">${th("app.staff.reset")}</button>
      ${!p.has_pin && p.state !== "pending" ? `<button class="alt" data-act="st-code" data-id="${p.id}">${th("app.staff.code_new")}</button>` : ""}
      ${!self ? `<button class="alt${p.state === "blocked" ? "" : " danger"}" data-act="${p.state === "blocked" ? "st-unblock" : "st-block"}" data-id="${p.id}">${th(p.state === "blocked" ? "app.staff.unblock" : "app.staff.block")}</button>` : ""}
    </div>`}
    <div class="actions"><button class="alt" data-act="st-admin">${th("app.common.back")}</button></div>`);
}
// Start-Code nach «PIN zurücksetzen» bzw. «Neuer Start-Code»: nur hier sichtbar, der Pi speichert ihn nicht lesbar
function openStaffCode(p, code) {
  openSheet(`<h2>${th("app.staff.code_for", { name: `${p.name} · ${p.short}` })}</h2>
    <div class="table-display"><span>${th("app.staff.code")}</span><output class="num">${esc(String(code).replace(/^(\d{3})/, "$1 "))}</output></div>
    <p class="muted">${th("app.staff.code_show")}</p>
    <div class="actions"><button class="go" data-act="st-admin">${th("app.status.close")}</button></div>`);
}
const fmtWhen = (iso) => { try { return I18n.fmtTime(Date.parse(iso)); } catch { return iso; } };
// Person hinzufügen (Festleitung): Name, Kürzel, Rolle – dann tippt die neue Person ihre PIN zweimal
function openStaffAdd() {
  const a = ST.add || { name: "", short: "", role: "service" };
  ST.add = a;
  openSheet(`<h2>${th("app.staff.add")}</h2>
    <label class="field">${th("app.staff.first_name")}<input id="stname" value="${esc(a.name)}" maxlength="30" autocomplete="off"></label>
    <label class="field">${th("app.staff.short")}<input id="stshort" value="${esc(a.short)}" maxlength="6" autocomplete="off" autocapitalize="characters"></label>
    <div class="seg">${LEAD_GRANTS.map((r) => `<button data-act="st-add-role" data-v="${r}" aria-pressed="${a.role === r}">${roleText(r)}</button>`).join("")}</div>
    <p class="muted small">${th("app.staff.add_hint")}</p>
    <p id="stmsg" class="pinmsg"></p>
    <div class="actions"><button class="go" data-act="st-add-next">${th("app.staff.add_next")}</button>
      <button class="alt" data-act="st-admin">${th("app.common.back")}</button></div>`);
}
function stAddFields() {
  if (!ST.add) return;
  ST.add.name = ($("#stname")?.value ?? ST.add.name).trim().replace(/\s+/g, " ");
  ST.add.short = ($("#stshort")?.value ?? ST.add.short).trim().toUpperCase();
}
function openStaffAddPin(step) {
  ST.add.step = step; ST.add.pin = "";
  openSheet(`<h2>${esc(ST.add.name)} · ${esc(ST.add.short)}</h2>
    <p class="muted">${th(step === 1 ? "app.staff.add_pin1" : "app.staff.add_pin2", { count: staffLen() })}</p>
    <div class="table-display small"><span>${th(step === 1 ? "app.staff.newpin" : "app.staff.newpin2")}</span><output id="stpin" class="num pindots">${pinDots(0, staffLen())}</output></div>
    <div class="pad small">
      ${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button data-act="st-d" data-d="${n}">${n}</button>`).join("")}
      <span></span><button data-act="st-d" data-d="0">0</button>
      <button class="k-fn" data-act="st-del" aria-label="${th("app.common.delete")}">${ICON.del}</button>
    </div>
    <p id="stmsg" class="pinmsg"></p>
    <div class="actions"><button class="alt" data-act="st-add">${th("app.common.back")}</button></div>`);
}
async function stManage(id, action, role) {
  const r = await api(`/api/phone/staff/${id}/${action === "approve" ? "approve" : "manage"}`, { method: "POST",
    body: JSON.stringify(action === "approve" ? {} : { action, role }) }).catch(() => null);
  let j = {};
  try { j = await r?.json(); } catch { /* egal */ }
  if (!r?.ok) { toast(r ? slDetail(j, t("app.staff.failed")) : t("app.staff.offline_first"), true); return false; }
  toast(t("app.common.saved"));
  loadBoot();
  return j || {};
}
async function stCode(id, action) {                       // zurücksetzen bzw. neuer Code -> Code zeigen
  const p = ST.list.find((x) => x.id === id), j = await stManage(id, action);
  if (!j) return;
  if (j.start_code && p) openStaffCode(p, j.start_code);
  else openStaffAdmin();
}
async function staffMenuAct(act, b) {
  const id = b.dataset.id ? +b.dataset.id : null;
  switch (act) {
    case "st-logout": closeSheet(); staffLogout(); break;
    case "st-logout-keep": staffLogout(true); break;
    case "st-tabs-give": openGiveTabs(); break;
    case "st-give": giveTabs(id); break;
    case "st-admin": ST.add = null; openStaffAdmin(); break;
    case "st-person": { const p = ST.list.find((x) => x.id === id); if (p) openStaffPerson(p); break; }
    case "st-ok": if (await stManage(id, "approve")) openStaffAdmin(); break;
    case "st-reject": if (confirm(t("app.staff.reject_q"))) { if (await stManage(id, "reject")) openStaffAdmin(); } break;
    case "st-reset": if (confirm(t("app.staff.reset_q"))) await stCode(id, "reset"); break;
    case "st-code": await stCode(id, "code"); break;
    case "st-block": if (confirm(t("app.staff.block_q"))) { if (await stManage(id, "block")) openStaffAdmin(); } break;
    case "st-unblock": if (await stManage(id, "unblock")) openStaffAdmin(); break;
    case "st-role": if (await stManage(id, "role", b.dataset.v)) openStaffAdmin(); break;
    case "st-add": stAddFields(); if (ST.add) ST.add.step = 0; openStaffAdd(); break;
    case "st-add-role": stAddFields(); ST.add.role = b.dataset.v; openStaffAdd(); break;
    case "st-add-next": {
      stAddFields();
      const a = ST.add, msg = $("#stmsg");
      if (!a.name) { msg.textContent = t("app.staff.name_missing"); break; }
      if (!/^[0-9A-ZÄÖÜ]{2,6}$/.test(a.short)) { msg.textContent = t("app.staff.short_bad"); break; }
      if (staffPeople().some((p) => p.short.toUpperCase() === a.short)) { msg.textContent = t("app.staff.short_taken", { short: a.short }); break; }
      openStaffAddPin(1);
      break;
    }
    case "st-d": {
      const a = ST.add;
      if (!a || a.pin.length >= staffLen()) break;
      a.pin += b.dataset.d; buzz(8);
      $("#stpin").innerHTML = pinDots(a.pin.length, staffLen());
      if (a.pin.length === staffLen()) stAddPinDone();
      break;
    }
    case "st-del": if (ST.add) { ST.add.pin = ST.add.pin.slice(0, -1); $("#stpin").innerHTML = pinDots(ST.add.pin.length, staffLen()); } break;
  }
}
async function stAddPinDone() {
  const a = ST.add, msg = $("#stmsg");
  if (a.step === 1) {
    if (weakPin(a.pin)) { a.pin = ""; $("#stpin").innerHTML = pinDots(0, staffLen()); msg.textContent = t("app.staff.pin_weak"); buzz([80, 60, 80]); return; }
    a.first = a.pin;
    openStaffAddPin(2);
    return;
  }
  if (a.pin !== a.first) { openStaffAddPin(1); $("#stmsg").textContent = t("app.staff.pin_mismatch"); buzz([80, 60, 80]); return; }
  const r = await api("/api/phone/staff/add", { method: "POST", body: JSON.stringify({ name: a.name, short: a.short, role: a.role, pin: a.pin }) }).catch(() => null);
  let j = {};
  try { j = await r?.json(); } catch { /* egal */ }
  if (!r?.ok) { openStaffAdd(); $("#stmsg").textContent = r ? slDetail(j, t("app.staff.failed")) : t("app.staff.offline_first"); return; }
  toast(t("app.staff.added", { name: a.name }));
  ST.add = null;
  await loadBoot();
  openStaffAdmin();
}

// PBKDF2 (WebCrypto) für das Wiederanmelden ohne Verbindung – gleich wie staff.offline_check auf dem Pi
async function pbkdf2Hex(pin, saltHex, iter) {
  try {
    const salt = new Uint8Array(saltHex.match(/../g).map((h) => parseInt(h, 16)));
    const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(pin), "PBKDF2", false, ["deriveBits"]);
    const bits = await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: iter }, key, 256);
    return [...new Uint8Array(bits)].map((x) => x.toString(16).padStart(2, "0")).join("");
  } catch { return ""; }
}
