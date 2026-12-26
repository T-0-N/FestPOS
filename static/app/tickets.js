/* FestPOS – Bestell-App › Ticketing (T69, Server: app/tickets.py).
   1. Vorstellung wählen (bleibt bis zum nächsten Tag), 2. Saalplan mit Suche nach Platz, Name, Telefon, E-Mail oder
   Adresse; freie Plätze antippen = auswählen, reservierte = Reservation öffnen. Reservation anpassen (Plätze entfernen
   oder dazu, Angaben ändern, freigeben). Kassieren: nur die Anzahl pro ermässigter Ticketart wählen, der Rest ist die
   erste Art; danach die gewohnte Kasse (Bestellung mit einem Ticket pro Platz). Einlass: QR-Code des Tickets scannen.
   Geräte: «Produkte und Tickets» (Knopf in der Tischwahl) oder «Nur Tickets» (startet hier). Ticketkontrolle (T80):
   Knopf «Einlass» – auch auf Handhelds ohne Ticketkasse (bestellen und kontrollieren, oder nur Einlass: startet in
   der Einlass-Ansicht). Nur online – ein Platz darf nie zweimal verkauft werden.
   T87: «Wechseln» der Vorstellung je nach Einstellung frei, mit der Ticketing-PIN (prüft das Handheld, auch ohne
   Verbindung) oder mit der PIN einer Person der Festleitung (prüft der Pi; ist die angemeldete Person selbst
   Festleitung, ohne PIN). Die erste Wahl am Tag bleibt frei. Ein Wechsel mit PIN steht im Protokoll. */
"use strict";

const tkCfg = () => S.boot?.tickets || null;
const tkOn = () => !!tkCfg() && !S.tour;
const tkOnly = () => ["only", "check"].includes(tkCfg()?.mode) && !S.tour;   // startet hier (ohne Bestellen)
const tkSells = () => ["both", "only"].includes(tkCfg()?.mode);                  // Ticketkasse
const tkChecks = () => !!tkCfg()?.check && !!tkCfg()?.qr;                        // Ticketkontrolle (QR-Code auf den Tickets)
const TK = { show: null, day: null, held: null, data: null, shows: null, err: false, q: "", sel: [], addTo: null, pick: null, poll: null, busy: false,
  sw: null, side: null };                              // side (T86): Reservation, die rechts in der Spalte steht
// T86: Tablet quer – der Plan links über die ganze Höhe, rechts eine feste Spalte (Suche, Auswahl, Kategorien, Total,
// Bezahlen) statt der Blätter von unten; der Plan bleibt dabei sichtbar und bedienbar
const TK_WIDE = matchMedia("(min-width: 900px) and (orientation: landscape)");
const tkWide = () => TK_WIDE.matches && tkSells();                                           // T87: Wechsel mit PIN freigegeben {from, how, lead_id} (fürs Protokoll)
const TKU = { step: "pin", pin: "", lead: null, busy: false };   // T87: Freigabe zum Wechseln (Blatt)
let tkuFails = 0, tkuBlockedUntil = 0;
const TK_CHK = { valid: "app.tk.chk_valid", used: "app.tk.chk_used", unknown: "app.tk.chk_unknown", cancelled: "app.tk.chk_cancelled",
  other_day: "app.tk.chk_other_day_stop" };
const TK_TABLE = /^TK /;                                // Bestellung aus dem Ticketing: «TK <erster Platz>»

// R86: Festtag wie auf dem Server (app/selfuse.py DAY_START): beginnt um 6 Uhr Ortszeit, nicht um Mitternacht
// (Stunde der Uhr vergleichen statt 6 h abziehen – sonst verschiebt die Zeitumstellung die Grenze um eine Stunde)
const TK_DAY_START_H = 6;
const tkToday = () => {
  const d = new Date();
  if (d.getHours() < TK_DAY_START_H) d.setDate(d.getDate() - 1);
  return `${d.getFullYear()}-${d.getMonth() + 1}-${d.getDate()}`;
};
function tkSaved() {
  const v = store.get("tkShow", null);
  return v && v.day === tkToday() ? v.id : null;
}
const tkBtnHTML = () => (!tkOn() || tkOnly() ? "" : tkSells() ? `<button class="takebtn tkbtn" data-act="tk-open">${ICON.ticket}${th("app.tk.button")}</button>`
  : tkChecks() ? `<button class="takebtn tkbtn" data-act="tk-check">${ICON.qr}${th("app.tk.check")}</button>` : "");

async function tkGet(path, opts) {
  try {
    const r = await api(path, opts);
    let j = null;
    try { j = await r.json(); } catch { j = null; }
    if (!r.ok) { toast(typeof j?.detail === "string" ? j.detail : t("app.net.error_status", { status: r.status }), true); buzz([60, 40, 60]); return null; }
    return j;
  } catch {
    toast(t("app.tk.offline"), true);
    return null;
  }
}

// ------------------------------------------------------------------ Ansicht
function renderTickets() {
  if (!tkOn() || (!tkSells() && !tkOnly())) { S.view = "table"; renderTable(); return; }
  if (!tkSells()) { tkCheckView(); return; }            // nur Einlass
  if (TK.show && TK.day !== tkToday())                   // über Mitternacht offen: die Vorstellung gilt nicht mehr
    Object.assign(TK, { show: null, data: null, shows: null, err: false, sel: [], addTo: null, pick: null });
  if (!TK.show) { TK.show = tkSaved(); TK.day = tkToday(); }
  if (!TK.show || TK.pick) { tkShowsView(); return; }
  tkPlanView();
}
function tkHeader(title = "app.tk.title") {
  return header(th(title), tkOnly() ? { named: true } : { back: true });
}

// 1. Vorstellung wählen
async function tkShowsView() {
  stopTkPoll();
  const list = TK.shows?.shows;
  const sel = TK.pick && TK.pick !== true ? TK.pick : list?.find((s) => s.id === TK.show)?.id || list?.[0]?.id;
  const chosen = list?.find((s) => s.id === sel);
  app.innerHTML = `<section class="view tk-view">
    ${tkHeader()}
    <div class="tk-shows">${!list ? (TK.err ? `<p class="muted">${th("app.tk.offline")}</p>
      <button class="alt" data-act="tk-retry">${th("admin.common.reload")}</button>` : `<p class="muted">${th("app.tk.loading")}</p>`) : list.length ? list.map((s) => `
      <button class="tk-show" data-act="tk-pick" data-s="${esc(s.id)}" aria-pressed="${s.id === sel}">
        <span><b>${esc(s.label)}</b>${s.types.length ? `<em>${esc(s.types.join(" · "))}</em>` : ""}${s.title ? `<small>${esc(s.title)}</small>` : ""}</span>
        <span class="tk-free"><b>${s.free}</b><small>${th("app.tk.free")}</small></span></button>`).join("")
      : `<p class="muted">${th("app.tk.no_shows")}</p>`}
      ${list?.length && TK.shows.hidden ? `<p class="muted">${th("app.tk.hidden", { count: TK.shows.hidden })}</p>` : ""}</div>
    <div class="spacer"></div>
    <button class="go" data-act="tk-choose" ${chosen ? "" : "disabled"}>${chosen ? th("app.tk.go_show", { show: chosen.label }) : th("app.tk.choose")}</button>
  </section>`;
  if (!list && !TK.err) {
    const j = await tkGet("/api/tickets/shows");
    if (S.view !== "tickets" || TK.shows) return;
    if (j) TK.shows = j; else TK.err = true;              // keine Verbindung: «Nochmals laden» statt ewig «Wird geladen»
    tkShowsView();
  }
}
function tkChoose() {
  const b = $('.tk-show[aria-pressed="true"]');
  if (!b) return;
  const sw = TK.sw;
  // nach einem Ladefehler: dieselbe Vorstellung wieder frei, eine andere (am selben Tag) nur mit Freigabe (T87)
  if (!sw && TK.held && TK.held === TK.show && b.dataset.s !== TK.held && TK.day === tkToday() && tkLock() !== "free") {
    tkChangeAsk();
    return;
  }
  TK.sw = null; TK.held = null;
  if (sw && sw.from !== b.dataset.s)                    // T87: Protokoll (ohne Verbindung geht es ohne Eintrag)
    api("/api/tickets/switch", { method: "POST", body: JSON.stringify({ from_id: sw.from, to_id: b.dataset.s, how: sw.how,
      lead_id: sw.lead_id || null, proof: sw.proof || null }) }).catch(() => {});
  TK.show = b.dataset.s; TK.day = tkToday(); TK.pick = null; TK.data = null; TK.sel = []; TK.q = ""; TK.addTo = null; TK.side = null; TK.sale = null;
  store.set("tkShow", { id: TK.show, day: tkToday() });
  buzz(20);
  render();
}

// 2. Saalplan
const tkSt = (seat) => TK.data?.taken?.[seat] || null;
const tkRes = (id) => TK.data?.reservations?.find((r) => r.id === id) || null;
const tkDue = () => !!TK.data?.show?.release_due;
const tkNotPicked = (r) => tkDue() && !r.sold.length && r.seats.length;       // nicht abgeholt (ab X Minuten vor Beginn)
function tkMatches() {
  const q = TK.q.trim().toLowerCase();
  if (q.length < 2 && !TK.data?.seats?.some((s) => s.toLowerCase() === q)) return [];
  const digits = q.replace(/\D/g, "");
  return (TK.data?.reservations || []).filter((r) => {
    const text = [r.name, r.first_name, r.email, r.address, r.note, ...r.seats, ...r.sold].filter(Boolean).join(" ").toLowerCase();
    return text.includes(q) || (digits.length >= 3 && (r.phone || "").replace(/\D/g, "").includes(digits));
  }).slice(0, 6);
}
// Treffer einmal pro Suche und Stand rechnen (nicht für jeden Platz neu)
let tkMemo = { q: null, data: null, list: [], seats: new Set() };
function tkHitInfo() {
  if (tkMemo.q === TK.q && tkMemo.data === TK.data) return tkMemo;
  const list = tkMatches();
  tkMemo = { q: TK.q, data: TK.data, list, seats: new Set(list.flatMap((r) => [...r.seats, ...r.sold])) };
  return tkMemo;
}
function tkSeatClass(seat) {
  const st = tkSt(seat), cls = [];
  if (TK.sel.includes(seat)) cls.push("sel");
  else if (st?.s === "sold") cls.push("sold");
  else if (st?.s === "res") cls.push(tkNotPicked(tkRes(st.r) || { sold: [1] }) ? "res late" : "res");
  if (tkHitInfo().seats.has(seat) || (TK.q && seat.toLowerCase() === TK.q.trim().toLowerCase())) cls.push("hit");
  return cls.join(" ");
}
function tkPlanHTML() {
  const d = TK.data, p = d.plan;
  if (!p) {
    return `<div class="tk-grid" id="tkgrid">${d.seats.map((s) => `<button class="tk-s ${tkSeatClass(s)}" data-act="tk-seat" data-t="${esc(s)}"><b>${esc(s)}</b></button>`).join("")}</div>`;
  }
  const pct = (v, total) => `${(v / total) * 100}%`;
  const labels = (p.labels || []).map((l) => `<div class="pl-fx" style="left:${pct(l.x, 1000)};top:${pct(l.y, p.ratio)};width:${pct(l.w, 1000)};height:${pct(l.h, p.ratio)}${l.r ? `;transform:rotate(${l.r}deg)` : ""}"><span>${esc(l.t)}</span></div>`).join("");
  const seats = p.seats.map((x) => `<button class="tk-s ${x.s} ${tkSeatClass(x.l)}" data-act="tk-seat" data-t="${esc(x.l)}"
      style="left:${pct(x.x, 1000)};top:${pct(x.y, p.ratio)};width:${pct(x.w, 1000)};height:${pct(x.h, p.ratio)}${x.r ? `;transform:rotate(${x.r}deg)` : ""}"
      aria-label="${esc(t("app.tk.seat", { seat: x.l }))}"><b>${esc(x.l)}</b></button>`).join("");
  return `<div class="pl-wrap" id="plwrap">
      <div class="pl tk-pl" id="pl" style="--op:${(p.opacity ?? 50) / 100}">${p.image ? `<img src="${esc(p.image)}" alt="" draggable="false">` : ""}${labels}${seats}</div>
      <div class="pl-zoom">
        <button data-act="plan-zoom" data-d="in" aria-label="${th("app.plan.zoom_in")}">${ICON.plus}</button>
        <button data-act="plan-zoom" data-d="out" aria-label="${th("app.plan.zoom_out")}">${ICON.minus}</button>
        <button data-act="plan-zoom" data-d="fit" aria-label="${th("app.plan.zoom_fit")}">${ICON.fit}</button>
      </div></div>`;
}
function tkHitsHTML() {
  return tkHitInfo().list.map((r) => `<button class="tk-hit" data-act="tk-res" data-r="${esc(r.id)}">
      <span><b>${esc([r.name, r.first_name].filter(Boolean).join(" "))}</b>
      <small>${esc([...r.seats, ...r.sold].join(", "))} · ${th(tkNotPicked(r) ? "app.tk.not_picked" : r.seats.length ? "app.tk.reserved" : "app.tk.paid")}</small></span>
      <em>${th("app.tk.n_seats", { count: r.seats.length + r.sold.length })}</em></button>`).join("");
}
function tkFootHTML() {
  if (TK.addTo) {
    const r = tkRes(TK.addTo);
    return `<div class="tk-band" role="status"><b>${th("app.tk.add_band", { name: r?.name || "" })}</b></div>
      <button class="go" data-act="tk-add-done">${th("app.tk.add_done")}</button>`;
  }
  const n = TK.sel.length;
  return `${n ? `<div class="tk-band"><b>${th("app.tk.selected", { seats: TK.sel.join(", ") })}</b>
      <button class="link" data-act="tk-reserve">${th("app.tk.reserve")}</button></div>` : ""}
    <button class="go" data-act="tk-sell-sel" ${n ? "" : "disabled"}>${n ? th("app.tk.sell_n", { count: n }) : th("app.tk.tap")}</button>`;
}
// T86: Inhalt der Spalte rechts – Platz hinzufügen, Verkauf einer Reservation, Reservation, Auswahl oder Hinweis
function tkSideHTML() {
  if (TK.addTo) return `<div class="tk-grow"></div>${tkFootHTML()}`;
  if (TK.sale?.pending) return tkSaleHTML(true);         // Antwort nicht angekommen: derselbe Verkauf zum Wiederholen
  if (TK.sale?.res) { if (tkRes(TK.sale.res)) return tkSaleHTML(true); TK.sale = null; }
  const r = TK.side && tkRes(TK.side);
  if (r) return tkResHTML(r);
  TK.side = null;
  if (TK.sel.length) { tkSaleFor(TK.sel); return tkSaleHTML(true); }
  TK.sale = null;
  return `<div class="tk-hint">${th("app.tk.side_hint")}</div><div class="tk-grow"></div><button class="go" disabled>${th("app.tk.tap")}</button>`;
}
function tkSide() { const p = $("#tkpanel"); if (p) p.innerHTML = tkSideHTML(); }
// Auswahl geändert: die Anzahl pro Kategorie bleibt, höchstens so viele wie Plätze
function tkSaleFor(seats) {
  if (TK.sale?.pending) return;                         // abgeschickt: Plätze und Anzahl bleiben, bis es geklärt ist
  if (!TK.sale || TK.sale.res) TK.sale = { seats: [...seats], res: null, counts: {} };
  const s = TK.sale;
  s.seats = [...seats];
  let over = Object.values(s.counts).reduce((a, n) => a + n, 0) - s.seats.length;
  for (const k of Object.keys(s.counts).reverse()) {
    if (over <= 0) break;
    const cut = Math.min(over, s.counts[k]);
    s.counts[k] -= cut; over -= cut;
  }
}
function tkPlanView() {
  const d = TK.data, wide = !!d && tkWide();
  const search = `<input class="tk-q" id="tkq" type="search" value="${esc(TK.q)}" placeholder="${th("app.tk.search")}" autocomplete="off" enterkeyhint="search">
    <div class="tk-hits" id="tkhits">${d ? tkHitsHTML() : ""}</div>`;
  app.innerHTML = `<section class="view tk-view plan-view${wide ? " tk-wide" : ""}">
    ${tkHeader("app.tk.order_title")}
    <div class="tk-bar"><b>${esc(d?.show?.label || "")}</b>${d?.show?.title ? `<small>${esc(d.show.title)}</small>` : ""}
      ${tkChecks() ? `<button class="tk-mini" data-act="tk-check">${ICON.qr}${th("app.tk.check")}</button>` : ""}
      <button class="tk-mini" data-act="tk-change">${th("app.tk.change")}</button></div>
    ${wide ? "" : search}
    ${d ? tkPlanHTML() : `<p class="muted">${th("app.tk.loading")}</p>`}
    <div class="pl-legend tk-legend"><span><i></i>${th("app.tk.l_free")}</span><span><i class="res"></i>${th("app.tk.l_res")}</span>
      <span><i class="sold"></i>${th("app.tk.l_sold")}</span><span><i class="sel"></i>${th("app.tk.l_sel")}</span>
      ${tkDue() ? `<span><i class="late"></i>${th("app.tk.l_late")}</span>` : ""}</div>
    ${wide ? `<aside class="tk-side">${search}<div class="tk-panel" id="tkpanel">${tkSideHTML()}</div></aside>`
      : d ? tkFootHTML() : `<button class="go" disabled>${th("app.tk.tap")}</button>`}
  </section>`;
  if (d?.plan) { if (PZ.area !== `tk:${TK.show}`) PZ = { z: 1, x: 0, y: 0, area: `tk:${TK.show}` }; layoutPlan(); }
  if (!d) tkLoad();
  startTkPoll();
}
async function tkLoad() {
  const sid = TK.show;
  const j = await tkGet(`/api/tickets/show/${encodeURIComponent(sid)}`);
  if (sid !== TK.show || TK.pick) return;                // inzwischen andere Vorstellung gewählt: Antwort verwerfen
  if (!j) {                                              // Auswahl wieder offen – eine andere Vorstellung nur mit Freigabe
    if (!TK.data) { TK.held = sid; TK.pick = true; TK.shows = null; TK.err = false; if (S.view === "tickets") render(); }
    return;
  }
  tkSet(j);
}
function tkSet(j) {
  if (j?.show?.id && j.show.id !== TK.show) return;      // Antwort zu einer anderen Vorstellung
  TK.data = j;
  TK.sel = TK.sel.filter((s) => !tkSt(s));               // inzwischen belegt: nicht mehr gewählt
  if (S.view === "tickets" && tkSells() && !document.querySelector(".sheet")) tkPlanView();   // nur Einlass: Ansicht bleibt
}
// Nur die Treffer und die Markierung neu – das Suchfeld behält den Fokus
function tkRefresh() {
  const h = $("#tkhits");
  if (h) h.innerHTML = tkHitsHTML();
  document.querySelectorAll(".tk-s").forEach((el) => {
    const keep = [...el.classList].filter((c) => ["bench", "rect", "round"].includes(c));
    el.className = `tk-s ${keep.join(" ")} ${tkSeatClass(el.dataset.t)}`;
  });
}
function startTkPoll() {
  if (TK.poll) return;
  TK.poll = setInterval(() => {
    if (S.view !== "tickets" || !TK.show || TK.pick) { stopTkPoll(); return; }
    if (!document.querySelector(".sheet") && !TK.busy && document.activeElement?.id !== "tkq") tkLoad();
  }, 15000);
}
function stopTkPoll() { clearInterval(TK.poll); TK.poll = null; }
document.addEventListener("input", (e) => {
  if (e.target.id !== "tkq") return;
  TK.q = e.target.value;
  tkRefresh();
});

// Platz antippen
function tkSeat(seat) {
  if (Date.now() - planGesture.endedAt < 350) return;    // Ende eines Verschiebens/Zooms ist kein Antippen
  const st = tkSt(seat);
  if (TK.addTo) {
    if (st) { toast(t("app.tk.taken", { seat }), true); return; }
    const r = tkRes(TK.addTo);
    if (r) tkPutRes(r.id, () => ({ seats: [...(tkRes(r.id)?.seats || []), seat] }));
    return;
  }
  if (st?.s === "res" && !TK.sel.includes(seat)) { tkOpenRes(st.r); return; }
  if (st?.s === "sold") { toast(t("app.tk.is_sold", { seat }), true); return; }
  if (TK.side || TK.sale?.res) { TK.side = null; if (!TK.sale?.pending) TK.sale = null; }   // quer: Reservation rechts weg
  TK.sel = TK.sel.includes(seat) ? TK.sel.filter((x) => x !== seat) : [...TK.sel, seat];
  buzz(10);
  tkPlanView();
}

// ------------------------------------------------------------------ Reservation
function tkOpenRes(id) {
  const r = tkRes(id);
  if (!r) return;
  TK.side = id;
  if (tkWide() && document.querySelector(".tk-wide")) {
    if (!TK.sale?.pending) { TK.sale = null; TK.sel = []; }   // offener Verkauf bleibt vorne; «Zurück» zeigt die Reservation
    tkPlanView();
    return;
  }
  openSheet(tkResHTML(r));
}
function tkResHTML(r) {
  const late = tkNotPicked(r);
  return `<h2>${esc([r.name, r.first_name].filter(Boolean).join(" "))} · ${th("app.tk.n_seats", { count: r.seats.length + r.sold.length })}</h2>
    ${late ? `<p class="sheet-warn">${th("app.tk.late_text")}</p>` : ""}
    <p class="muted tk-info">${[r.phone, r.email, r.address].filter(Boolean).map(esc).join(" · ")}${r.note ? `<br>«${esc(r.note)}»` : ""}</p>
    <div class="tk-rseats">${r.seats.map((s) => `<span class="tk-rs"><b>${esc(s)}</b>
        <button class="tk-x" data-act="tk-seat-del" data-r="${esc(r.id)}" data-t="${esc(s)}" aria-label="${esc(t("app.tk.seat_remove", { seat: s }))}">✕</button></span>`).join("")}
      ${r.sold.map((s) => `<span class="tk-rs paid"><b>${esc(s)}</b><small>${th("app.tk.paid")}</small></span>`).join("")}</div>
    <div class="actions">
      ${r.seats.length ? `<button class="go" data-act="tk-sell-res" data-r="${esc(r.id)}">${th("app.tk.sell_n", { count: r.seats.length })}</button>` : ""}
      <button class="alt" data-act="tk-add-seat" data-r="${esc(r.id)}">${th("app.tk.add_seat")}</button>
      <button class="alt" data-act="tk-edit" data-r="${esc(r.id)}">${th("app.tk.edit")}</button>
      ${r.seats.length ? `<button class="alt danger" data-act="tk-release" data-r="${esc(r.id)}" data-v="${late ? 1 : 0}">${th(late ? "app.tk.release" : "app.tk.delete")}</button>` : ""}
    </div>`;
}
function tkForm(r = {}) {
  // Länge wie der Server (ResIn in app/tickets.py): zu lange Eingaben gar nicht erst zulassen
  const f = (id, key, v, max, type = "text", req = false) => `<label class="field">${th(key)}${req ? " *" : ""}<input id="${id}" type="${type}" value="${esc(v || "")}" maxlength="${max}" autocomplete="off"></label>`;
  return `${f("tkn", "app.tk.f_name", r.name, 80, "text", true)}${f("tkf", "app.tk.f_first", r.first_name, 60)}${f("tkp", "app.tk.f_phone", r.phone, 40, "tel")}
    ${f("tke", "app.tk.f_email", r.email, 120, "email")}${f("tka", "app.tk.f_address", r.address, 160)}${f("tkb", "app.tk.f_note", r.note, 300)}`;
}
const tkFormVal = () => ({ name: $("#tkn").value.trim(), first_name: $("#tkf").value.trim() || null, phone: $("#tkp").value.trim() || null,
  email: $("#tke").value.trim() || null, address: $("#tka").value.trim() || null, note: $("#tkb").value.trim() || null });
function tkEdit(id) {
  const r = tkRes(id);
  openSheet(`<h2>${th("app.tk.edit")}</h2>${tkForm(r)}
    <div class="actions"><button class="go" data-act="tk-edit-ok" data-r="${esc(id)}">${th("app.tk.save")}</button>
      <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`);
}
function tkReserve() {
  openSheet(`<h2>${th("app.tk.reserve_title", { seats: TK.sel.join(", ") })}</h2>${tkForm()}
    <div class="actions"><button class="go" data-act="tk-reserve-ok">${th("app.tk.reserve")}</button>
      <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`);
  setTimeout(() => $("#tkn")?.focus(), 60);
}
// Änderungen an Reservationen nacheinander: jede baut auf dem Stand auf, den die vorherige zurückgab (sonst würde ein
// zweites schnelles Antippen den eben hinzugefügten Platz wieder entfernen). body: Objekt oder Funktion (spät gebaut).
let tkChain = Promise.resolve();
function tkPutRes(id, body) {
  const run = async () => {
    TK.busy = true;
    const b = typeof body === "function" ? body() : body;
    const bg = document.querySelector(".sheet-bg");      // das Blatt, aus dem die Änderung kam
    const j = await tkGet(`/api/tickets/reservations/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(b) });
    TK.busy = false;
    if (!j) return false;
    buzz(20);
    if (bg && bg.isConnected) closeSheet();               // inzwischen ein anderes Blatt offen: das bleibt
    tkSet(j);                                             // Stand übernehmen; neu zeichnen nur in der Ticket-Ansicht
    return true;
  };
  const p = tkChain.then(run, run);
  tkChain = p.catch(() => false);
  return p;
}

// ------------------------------------------------------------------ Kassieren: Anzahl pro ermässigter Art
function tkSell(seats, resId = null) {
  if (!seats.length) return;
  TK.sale = { seats, res: resId, counts: {} };
  if (!resId) TK.side = null;                           // Auswahl verkaufen: eine früher angesehene Reservation gilt nicht mehr
  tkSellSheet();
}
function tkTotal(s) {                                   // Total wie angezeigt: ermässigte Arten nach Anzahl, Rest erste Art
  const types = TK.data.types, used = types.slice(1).reduce((a, x) => a + (s.counts[x.id] || 0), 0);
  return { used, total: types.slice(1).reduce((a, x) => a + (s.counts[x.id] || 0) * x.price_cents, 0) + (s.seats.length - used) * types[0].price_cents };
}
function tkSellSheet(update = false) {
  if (tkWide() && document.querySelector(".tk-wide")) { tkSide(); return; }   // quer: rechts in der Spalte
  const html = tkSaleHTML(false);
  const sh = update && document.querySelector(".sheet");
  if (sh) sh.innerHTML = html;                          // Anzahl geändert: ohne neues Einblenden
  else openSheet(html);
}
function tkSaleHTML(side) {
  const s = TK.sale, types = TK.data.types, n = s.seats.length;
  const { used, total } = tkTotal(s);
  const row = (x, q, fixed) => `<div class="row tk-cnt"><span class="nm">${esc(x.name)}<small>${cur()} ${chf(x.price_cents)}</small></span>
    ${fixed ? `<output class="tk-fix">${q}</output>` : `<div class="qty"><button data-act="tk-cnt" data-id="${esc(x.id)}" data-d="-1" ${q && !s.pending ? "" : "disabled"} aria-label="${th("app.common.less")}">${ICON.minus}</button>
      <output>${q}</output><button data-act="tk-cnt" data-id="${esc(x.id)}" data-d="1" ${used < n && !s.pending ? "" : "disabled"} aria-label="${th("app.common.more")}">${ICON.plus}</button></div>`}</div>`;
  const r = s.res && tkRes(s.res);
  const chips = side && !s.res && !s.pending ? `<div class="tk-chips">${s.seats.map((x) => `<button class="tk-chip" data-act="tk-unsel" data-t="${esc(x)}"
      aria-label="${esc(t("app.tk.seat_remove", { seat: x }))}">${esc(x)}<i aria-hidden="true">✕</i></button>`).join("")}</div>`
    : `<p class="muted">${r && side ? `${esc([r.name, r.first_name].filter(Boolean).join(" "))} · ` : `${esc(TK.data.show.label)} · `}${th("app.tk.seats_list", { seats: s.seats.join(", ") })}</p>`;
  return `<h2>${th("app.tk.sell_title", { count: n })}</h2>${chips}
    <div class="tk-cnts">${row(types[0], n - used, true)}${types.slice(1).map((x) => row(x, s.counts[x.id] || 0, false)).join("")}</div>
    <p class="muted">${th("app.tk.counts_hint", { first: types[0].name })}</p>
    ${side ? `<div class="tk-grow"></div>` : ""}
    <div class="row tk-tot"><span class="nm">${th("app.pay.total", { cur: cur() })}</span><span class="sum">${chf(total)}</span></div>
    ${side ? `<button class="link tk-alt" data-act="${s.res || s.pending ? "tk-side-back" : "tk-reserve"}">${th(s.res || s.pending ? "app.common.back" : "app.tk.reserve_instead")}</button>` : ""}
    <div class="actions"><button class="go" data-act="tk-sell-go">${th("app.tk.sell_go", { cur: cur(), total: chf(total) })}</button></div>`;
}
async function tkSellGo(btn) {
  const s = TK.sale;
  if (!s || TK.busy) return;
  TK.busy = true;
  btn.disabled = true;
  s.pending = true;                                     // ab jetzt fest: Plätze und Anzahl gehören zu dieser Nummer
  // dieselbe Auswahl nochmals: dieselbe Nummer – kam die Antwort nicht an, gibt der Pi den schon gebuchten Verkauf zurück
  const key = JSON.stringify([TK.show, [...s.seats].sort(), Object.entries(s.counts).filter(([, n]) => n).sort()]);
  const pend = store.get("tkPending", null);
  const id = pend?.key === key ? pend.id : uuid();
  store.set("tkPending", { key, id });
  const body = { client_uuid: id, show_id: TK.show, seats: s.seats, counts: s.counts, device: S.device || null,
    client_total: tkTotal(s).total, client_at: Date.now() };   // Preis inzwischen geändert: der Pi vermerkt die Abweichung
  if (S.test) body.test = true;
  if (staffOn() && S.staff?.token) body.staff = S.staff.token;
  let j = await tkGet("/api/tickets/sell", { method: "POST", body: JSON.stringify(body), timeout: 15000 });
  if (!j && navigator.onLine) j = await tkGet("/api/tickets/sell", { method: "POST", body: JSON.stringify(body), timeout: 15000 });   // gleiche Nummer: nur einmal
  TK.busy = false;
  if (!j) {                                             // bleibt zum Wiederholen (gleiche Nummer)
    btn.disabled = false;
    tkLoad();
    if (S.view === "tickets" && TK.sale === s && document.querySelector(".tk-view.plan-view")) tkSellSheet(true);   // nur hier neu zeichnen
    return;
  }
  store.set("tkPending", null);
  const items = j.lines.map((l, i) => ({ id: i + 1, pid: null, name: l.name, opt: l.options || "", price: l.price_cents, qty: l.qty }));
  history_ = trimHist([{ id, table: j.table, items, total: j.total_cents, ts: Date.now(), test: S.test || undefined, status: "sent",
    order_id: j.order_id, warnings: j.warnings || [], ticket: TK.show }, ...history_]);
  store.set("history", history_);
  TK.sel = []; TK.sale = null; TK.side = null; TK.q = ""; TK.data = null;
  closeSheet();
  buzz(40);
  openPay(id, true);
  if (j.warnings?.length) toast(j.warnings.join(" · "), true);
}

// ------------------------------------------------------------------ Einlass: QR-Code prüfen (Scanner bleibt offen)
// Handheld nur für den Einlass (T80) bzw. Rolle «Einlass» (T88): Startansicht mit Zählern der jetzigen Vorstellung,
// den letzten Scans dieses Handhelds und einem Knopf zum Scanner
const TK_FREE = { valid: "app.tk.free_valid", used: "app.tk.free_used", blocked: "app.tk.free_blocked",
  wrong_show: "app.tk.free_wrong", no_show: "app.tk.free_no_show", unknown: "app.tk.free_unknown" };
const TK_GATE = { stats: null, at: 0, busy: false, again: false };
const tkRecent = () => { const v = store.get("tkRecent", []); return Array.isArray(v) ? v : []; };
function tkRecentAdd(ok, text) {
  const d = new Date(), at = `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
  store.set("tkRecent", [{ ok, text, at }, ...tkRecent()].slice(0, 6));
}
async function tkGateLoad(force = false) {
  if (TK_GATE.busy) { if (force) TK_GATE.again = true; return; }   // nach dem Scan: gleich nochmals holen
  if (!force && Date.now() - TK_GATE.at < 15000) return;
  TK_GATE.busy = true;
  TK_GATE.again = false;
  try {
    const r = await api("/api/tickets/gate");
    if (r.ok) { TK_GATE.stats = await r.json(); TK_GATE.at = Date.now(); }
  } catch { /* offline: Zähler bleiben, wie sie waren */ }
  TK_GATE.busy = false;
  if (TK_GATE.again) { tkGateLoad(true); return; }
  if (document.querySelector(".tk-gate")) tkCheckView(false);
}
function tkCheckView(load = true) {
  if (load) stopTkPoll();
  const st = TK_GATE.stats, rec = tkRecent();
  app.innerHTML = `<section class="view tk-view tk-gate">
    ${tkHeader("app.tk.gate_title")}
    <div class="tk-shows">
      ${st?.show ? `<div class="tk-gstat"><span class="lbl">${th("app.tk.gate_now")}</span><b class="show">${esc([st.show.title, st.show.label].filter(Boolean).join(" · "))}</b>
        <div class="nums"><div><b id="tk-adm">${st.admitted}</b><span>${th("app.tk.gate_admitted", { count: st.sold })}</span></div>
        <div><b id="tk-free">${st.free}</b><span>${th("app.tk.gate_free")}</span></div></div></div>` : ""}
      <p class="muted">${th(tkChecks() ? "app.tk.gate_hint" : "app.tk.gate_no_qr")}</p>
      ${rec.length ? `<h3 class="tk-glast">${th("app.tk.gate_recent")}</h3><ul class="tk-glist">${rec.map((r) =>
        `<li><b class="${r.ok ? "ok" : "bad"}">${r.ok ? "✓" : "✕"}</b><span>${esc(r.text)}</span><time>${esc(r.at)}</time></li>`).join("")}</ul>` : ""}
    </div>
    <button class="go" data-act="tk-check" ${tkChecks() ? "" : "disabled"}>${ICON.qr}${th("app.tk.gate_go")}</button>
  </section>`;
  if (!load) return;
  tkGateLoad();
  TK.poll = setInterval(() => { if (document.querySelector(".tk-gate")) tkGateLoad(); else stopTkPoll(); }, 30000);
}
function tkFreeResult(j) {
  const ok = j.state === "valid";
  const n = t("app.tk.free_entries", { count: j.entries || 0 });
  const nr = j.nr ? t("app.tk.free_nr", { nr: String(j.nr).padStart(4, "0") }) : "";
  const time = j.used_at ? I18n.fmtTime(j.used_at) : "";
  const head = th(TK_FREE[j.state] || TK_FREE.unknown, { time, show: j.show || "" });
  const sub = j.state === "unknown" ? "" : j.state === "blocked" ? `${esc(nr)} – ${th("app.tk.free_to_desk")}`
    : [nr, ok ? j.show : n, j.name, j.state === "used" ? j.used_by : ""].filter(Boolean).map(esc).join(" · ");
  return { ok, html: `<b>${ok ? "✓" : "✕"} ${head}</b>${ok ? `<b class="tk-big">${esc(n)}</b>` : ""}<span>${sub}</span>`,
    text: `${t("app.tk.free_word")} ${nr}${ok ? ` · ${n}` : ` · ${t(TK_FREE[j.state] || TK_FREE.unknown, { time, show: j.show || "" })}`}` };
}
async function tkCheckHit(me, raw) {
  const now = Date.now();
  if (raw === me.last && now - me.lastAt < 2500) return;
  me.last = raw; me.lastAt = now;
  const res = $("#ean-res", me.el);
  const code = String(raw || "").trim();
  if (!code.startsWith("festpos-ticket:") && !code.startsWith("festpos-free:")) {
    buzz([40, 60, 40]);
    res.className = "ean-res bad"; res.hidden = false;
    res.innerHTML = `<b>✕ ${th("app.tk.chk_not_ticket")}</b>`;
    return;
  }
  if (scan !== me || me.stop) return;                   // Scanner inzwischen zu
  await tkCheckSend(me, code, false);
}
// R10: Ticket eines anderen Tages wird nicht entwertet; «Trotzdem einlassen» schickt es bestätigt nochmals
async function tkCheckSend(me, code, otherDay) {
  const res = $("#ean-res", me.el);
  me.busy = true;
  const j = await tkGet("/api/tickets/check", { method: "POST", body: JSON.stringify({ code, other_day: otherDay }) });
  me.busy = false;
  if (!j || scan !== me || me.stop) return;              // nur der Scanner, der noch offen ist, zeigt das Ergebnis
  let ok, text;
  if (j.kind === "free") {                               // Freibillett (T88): ein Scan für alle Eintritte
    const f = tkFreeResult(j);
    ok = f.ok; text = f.text;
    res.innerHTML = f.html;
  } else {
    ok = j.state === "valid";
    const where = j.seat ? th("app.tk.chk_where", { seat: j.seat, show: j.show || "", type: j.type || "" }) : "";
    const time = j.used_at ? I18n.fmtTime(j.used_at) : "";
    res.innerHTML = `<b>${ok ? "✓" : "✕"} ${th(TK_CHK[j.state] || "app.tk.chk_unknown", { time })}</b><span>${where}${ok && j.today === false ? ` · ${th("app.tk.chk_other_day")}` : ""}</span>`
      + (j.state === "other_day" ? `<button type="button" class="btn sm" data-tk-other>${th("app.tk.chk_admit_anyway")}</button>` : "");
    res.querySelector("[data-tk-other]")?.addEventListener("click", () => { if (!me.busy && scan === me && !me.stop) tkCheckSend(me, code, true); });
    text = [j.seat ? t("app.tk.gate_seat", { seat: j.seat }) : "", ok ? j.type : t(TK_CHK[j.state] || "app.tk.chk_unknown", { time })]
      .filter(Boolean).join(" · ");
  }
  buzz(ok ? 80 : [80, 60, 80, 60, 80]);
  res.className = `ean-res ${ok ? "ok" : "bad"}`; res.hidden = false;
  tkRecentAdd(ok, text);
  if (ok) { me.n += 1; $("#ean-done", me.el).textContent = t("app.tk.chk_done", { count: me.n }); }
  if (document.querySelector(".tk-gate")) { TK_GATE.at = 0; tkGateLoad(true); }   // Zähler und «Zuletzt» nachführen
}

// ------------------------------------------------------------------ T87: Vorstellung wechseln mit PIN
const tkLock = () => tkCfg()?.lock || "free";
function tkChange(how = null, leadId = null, proof = null) {
  TK.sw = how ? { from: TK.show, how, lead_id: leadId, proof } : null;
  TK.pick = true; TK.shows = null; TK.err = false; TK.sel = []; TK.addTo = null; TK.side = null; TK.sale = null; stopTkPoll(); render();
}
function tkChangeAsk() {
  const lock = tkLock();
  if (lock === "lead" && staffLead()) { tkChange("self"); return; }     // selbst Festleitung: ohne PIN
  if (lock !== "pin" && lock !== "lead") { tkChange(); return; }
  Object.assign(TKU, { step: lock === "lead" ? "lead" : "pin", pin: "", lead: null, busy: false });
  tkUnlockSheet();
}
const tkuLen = () => (TKU.step === "leadpin" ? personOf(TKU.lead)?.pin_len || staffLen() : tkCfg()?.pin?.length || 4);
function tkUnlockSheet() {
  // Saalplan noch nicht geladen: Bezeichnung aus der Auswahl (sonst «–»)
  const now = TK.data?.show?.label || TK.shows?.shows?.find((x) => x.id === TK.show)?.label || "–";
  const pad = (act) => `<div class="table-display small"><span>${esc(TKU.step === "leadpin" ? t("app.staff.pin_of", { name: personOf(TKU.lead)?.label || "?" })
      : t("app.tk.lock_pin"))}</span><output id="tkuout" class="num pindots">${pinDots(0, tkuLen())}</output></div>
    <div class="pad small">
      ${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button data-act="${act}" data-d="${n}">${n}</button>`).join("")}
      <span></span><button data-act="${act}" data-d="0">0</button>
      <button class="k-fn" data-act="tk-upin-del" aria-label="${th("app.common.delete")}">${ICON.del}</button>
    </div>
    <p id="tkumsg" class="pinmsg"></p>`;
  const body = TKU.step === "lead" ? `<p class="muted">${th("app.tk.lock_lead_pick")}</p>
      <div class="sl-grid tk-leads">${slTiles(staffPeople(), "tk-ulead")}</div>`
    : `<p class="muted">${th(TKU.step === "pin" ? "app.tk.lock_pin_text" : "app.tk.lock_lead_text", { show: now })}</p>${pad("tk-upin")}`;
  openSheet(`<h2>${th("app.tk.lock_title")}</h2>${body}
    <div class="actions">${TKU.step === "leadpin" ? `<button class="alt" data-act="tk-uback">${th("app.common.back")}</button>` : ""}
      <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>`);
}
async function tkUnlockTyped() {
  const out = $("#tkuout"), msg = $("#tkumsg"), len = tkuLen();
  if (out) out.innerHTML = pinDots(TKU.pin.length, len);
  if (TKU.pin.length < len) return;
  if (Date.now() < tkuBlockedUntil) { if (msg) msg.textContent = t("app.lock.wait"); TKU.pin = ""; return; }
  const wrong = (text) => {
    TKU.pin = ""; buzz([80, 60, 80]);
    if (out) out.innerHTML = pinDots(0, len);
    if (msg) msg.textContent = text;
  };
  if (TKU.step === "pin") {                             // Ticketing-PIN: das Handheld prüft (auch ohne Verbindung)
    const cfg = tkCfg()?.pin;
    if (cfg?.hash && await hashPin(cfg.salt, TKU.pin) === cfg.hash) {
      tkuFails = 0; closeSheet(); buzz(20); tkChange("pin"); return;
    }
    tkuFails += 1;
    if (tkuFails >= 5) tkuBlockedUntil = Date.now() + 30000;
    wrong(t(tkuFails >= 5 ? "app.lock.wrong_blocked" : "app.lock.wrong"));
    return;
  }
  if (TKU.busy) return;                                 // Personal-PIN: prüft der Pi (zählt Fehlversuche wie beim Anmelden)
  TKU.busy = true;
  const lead = TKU.lead;
  let r = null, j = null;
  try {
    r = await api("/api/tickets/unlock", { method: "POST", body: JSON.stringify({ lead_id: lead, pin: TKU.pin }) });
    j = await r.json().catch(() => null);
  } catch { r = null; }
  TKU.busy = false;
  if (!out || $("#tkuout") !== out || TKU.lead !== lead) return;   // Blatt geschlossen oder andere Person gewählt
  if (!r) { wrong(t("app.tk.lock_offline")); return; }
  if (!r.ok) { wrong(typeof j?.detail === "string" ? j.detail : t("app.net.error_status", { status: r.status })); return; }
  closeSheet(); buzz(20); tkChange("lead", lead, j?.proof || null);
}

// ------------------------------------------------------------------ Knöpfe (aus input.js: alles mit «tk-»)
function tkAct(act, b) {
  switch (act) {
    case "tk-open": TK.pick = null; go("tickets"); break;
    case "tk-retry": TK.err = false; tkShowsView(); break;
    case "tk-change": tkChangeAsk(); break;
    case "tk-upin": if (TKU.pin.length < 8) { TKU.pin += b.dataset.d; buzz(8); tkUnlockTyped(); } break;
    case "tk-upin-del": TKU.pin = TKU.pin.slice(0, -1); tkUnlockTyped(); break;
    // neue Person: eine noch laufende Prüfung gilt nicht mehr (ihre Antwort wird verworfen)
    case "tk-ulead": Object.assign(TKU, { step: "leadpin", lead: +b.dataset.id, pin: "", busy: false }); buzz(8); tkUnlockSheet(); break;
    case "tk-uback": Object.assign(TKU, { step: "lead", lead: null, pin: "", busy: false }); tkUnlockSheet(); break;
    case "tk-pick": document.querySelectorAll(".tk-show").forEach((x) => x.setAttribute("aria-pressed", x === b));
      TK.pick = b.dataset.s; buzz(8); tkShowsView(); break;
    case "tk-choose": tkChoose(); break;
    case "tk-seat": tkSeat(b.dataset.t); break;
    case "tk-res": tkOpenRes(b.dataset.r); break;
    case "tk-reserve": tkReserve(); break;
    case "tk-reserve-ok": {
      const v = tkFormVal();
      if (!v.name) { toast(t("app.tk.name_needed"), true); return; }
      tkGet("/api/tickets/reservations", { method: "POST", body: JSON.stringify({ show_id: TK.show, seats: TK.sel, ...v }) })
        .then((j) => { if (j) { TK.sel = []; closeSheet(); buzz(20); tkSet(j); } });
      break;
    }
    case "tk-edit": tkEdit(b.dataset.r); break;
    case "tk-edit-ok": {
      const v = tkFormVal();
      if (!v.name) { toast(t("app.tk.name_needed"), true); return; }
      tkPutRes(b.dataset.r, v);
      break;
    }
    case "tk-seat-del": {
      const r = tkRes(b.dataset.r);
      if (r) tkPutRes(r.id, () => ({ seats: (tkRes(r.id)?.seats || []).filter((s) => s !== b.dataset.t) })).then((ok) => { if (ok && tkRes(r.id)) tkOpenRes(r.id); });
      break;
    }
    case "tk-add-seat": TK.addTo = b.dataset.r; TK.sel = []; closeSheet(); tkPlanView(); break;
    case "tk-add-done": { const id = TK.addTo; TK.addTo = null; tkPlanView(); if (tkRes(id)) tkOpenRes(id); break; }
    case "tk-release": {
      const r = tkRes(b.dataset.r);
      if (!r || !confirm(t(b.dataset.v === "1" ? "app.tk.release_q" : "app.tk.delete_q", { name: r.name, seats: r.seats.join(", ") }))) return;
      tkGet(`/api/tickets/reservations/${encodeURIComponent(r.id)}?release=${b.dataset.v === "1"}`, { method: "DELETE" })
        .then((j) => { if (j) { closeSheet(); buzz(20); tkSet(j); } });
      break;
    }
    case "tk-sell-sel": tkSell([...TK.sel]); break;
    case "tk-sell-res": { const r = tkRes(b.dataset.r); if (r) tkSell([...r.seats], r.id); break; }
    case "tk-cnt": {
      const s = TK.sale, k = b.dataset.id;
      if (!s || s.pending) break;                       // offener Verkauf: Anzahl fest, sonst gälte eine neue Nummer
      s.counts[k] = Math.max(0, (s.counts[k] || 0) + +b.dataset.d);
      buzz(8);
      tkSellSheet(true);
      break;
    }
    case "tk-sell-go": tkSellGo(b); break;
    case "tk-unsel": TK.sel = TK.sel.filter((x) => x !== b.dataset.t); buzz(8); tkPlanView(); break;   // T86: ✕ rechts
    case "tk-side-back":                                // ohne Antwort ist er vielleicht gebucht: nur auf Nachfrage verwerfen
      if (TK.sale?.pending && !confirm(t("app.tk.drop_pending_q"))) break;
      TK.sale = null; tkSide(); break;
    case "tk-check": startScan("ticket"); break;
    default:
  }
}

// T86: Tablet gedreht – zwischen Spalte rechts und Blatt von unten wechseln (Auswahl und Anzahl bleiben)
TK_WIDE.addEventListener("change", () => {
  if (S.view !== "tickets" || !document.querySelector(".tk-view.plan-view") || !tkSells()) return;
  const sheet = document.querySelector(".sheet");
  if (TK_WIDE.matches) {
    if (sheet && $("#tkn")) return;                       // Formular offen: erst fertig ausfüllen
    if (!sheet) { TK.side = null; if (TK.sale?.res) TK.sale = null; }
    closeSheet();
    tkPlanView();
    return;
  }
  tkPlanView();
  if (TK.sale && (TK.sale.res || TK.sale.pending || TK.sel.length)) tkSellSheet();
  else if (TK.side && tkRes(TK.side)) tkOpenRes(TK.side);
  else TK.sale = null;
});
