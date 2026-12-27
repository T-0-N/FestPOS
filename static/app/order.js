/* FestPOS – Bestell-App › 2. Bestellen: Kategorien, Kacheln, Warenkorb, Optionen wählen. */
"use strict";

// ---------- 2. Bestellen
// Reihenfolge der Kategorien zum Wischen: wie die Knöpfe, «Weitere» (ohne Kategorie) zuletzt
function catOrder() {
  const ids = cats().map((c) => c.id);
  if (products().some((p) => p.category_id == null)) ids.push("none");
  return ids;
}
function renderOrder() {
  const cs = cats();
  const uncategorized = products().filter((p) => p.category_id == null);
  // "none" = Knopf "Weitere" (Produkte ohne Kategorie); null hiesse "noch nichts gewählt"
  if (S.cat === "none" ? !uncategorized.length : (S.cat == null || !cs.find((c) => c.id === S.cat))) S.cat = cs[0]?.id ?? null;
  const list = products().filter((p) => cs.length === 0 || p.category_id === S.cat ||
    (S.cat === "none" && p.category_id == null));
  const slide = S.slide > 0 ? " slide-r" : S.slide < 0 ? " slide-l" : "";
  S.slide = 0;
  app.innerHTML = `<section class="view${nbOn() ? " nb-mode" : ""}">
    ${header(esc(tableTitle(S.table)), counterOn() && isPick(S.table) ? { named: true } : { back: true })}
    <div class="ordhead">${nbBandHTML()}${counterSegHTML()}${depotRowHTML()}${againHTML()}
    ${cs.length ? `<nav class="cats" aria-label="${th("app.order.categories")}"><div class="cat-row">
      ${cs.map((c) => `<button class="cat" style="--c:${c.color}" data-act="cat" data-id="${c.id}" aria-pressed="${c.id === S.cat}">${esc(c.name)}</button>`).join("")}
      ${uncategorized.length ? `<button class="cat" data-act="cat" data-id="none" aria-pressed="${S.cat === "none"}">${th("app.order.other_cat")}</button>` : ""}
    </div><div class="cat-row"></div></nav>` : ""}
    </div>
    <div class="grid img-${imgMode()}${swipeOn() && catOrder().length > 1 ? " swipe" : ""}${slide}">
      ${list.length ? list.map(tileHTML).join("") :
        `<p class="empty">${S.boot ? th("app.order.empty_cat") : th("app.order.no_pricelist")}</p>`}
    </div>
    ${eanOn() ? `<button class="eanbtn" data-act="ean-scan" aria-label="${th("app.ean.scan")}">${ICON.barcode}<small>EAN</small></button>` : ""}
    <div class="bar">
      <button class="cartbtn" data-act="cart" aria-label="${th("app.cart.show")}"><i class="carticon">${ICON.cart}</i><span class="ct"><small id="cnt"></small><b id="tot" class="num"></b></span></button>
      <button class="go" data-act="send" id="send">${th(nbOn() ? "app.nb.send_short" : "app.order.send")}</button>
    </div>
  </section>`;
  updateBar();
  layoutCats();
  const top = $("header.top"), oh = $(".ordhead");     // Kategorien unter dem Kopf (im Testmodus ist er höher)
  if (top && oh) oh.style.top = `${top.offsetHeight}px`;
}

// Kategorien: passen sie nicht auf eine Zeile, auf 2 Zeilen verteilen (ungefähr gleich breit).
// Reicht auch das nicht, lassen sich beide Zeilen zusammen seitlich wischen.
function layoutCats() {
  const nav = $(".cats");
  if (!nav) return;
  const [r1, r2] = nav.querySelectorAll(".cat-row");
  const btns = [...nav.querySelectorAll(".cat")];
  btns.forEach((b) => r1.appendChild(b));
  nav.classList.remove("two");
  if (r1.scrollWidth > nav.clientWidth - 20) {
    nav.classList.add("two");                                // kompaktere Knöpfe, dann messen
    const gap = 6, w = btns.map((b) => b.offsetWidth + gap);
    const half = w.reduce((a, b) => a + b, 0) / 2;
    let acc = 0, k = 0;
    while (k < btns.length - 1 && acc + w[k] / 2 < half) acc += w[k++];
    btns.slice(k).forEach((b) => r2.appendChild(b));
  }
  nav.classList.toggle("two", r2.children.length > 0);
  nav.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: "nearest", inline: "nearest" });
}

// ---------- Produkt-Infos (T56 Allergene, T57 Altersgrenze): Angaben des Veranstalters, im Blatt beim langen Drücken
const ALLG = { gluten: "common.allergen.gluten", crustaceans: "common.allergen.crustaceans", eggs: "common.allergen.eggs",
  fish: "common.allergen.fish", peanuts: "common.allergen.peanuts", soy: "common.allergen.soy", milk: "common.allergen.milk",
  nuts: "common.allergen.nuts", celery: "common.allergen.celery", mustard: "common.allergen.mustard",
  sesame: "common.allergen.sesame", sulphites: "common.allergen.sulphites", lupin: "common.allergen.lupin",
  molluscs: "common.allergen.molluscs" };
const ageCheck = () => !!S.boot?.age_check;
const hasInfo = (p) => !!p && (p.allergens != null || !!p.min_age);
function ageBoxHTML(p) {                             // zuoberst, nur mit eingeschalteter Altersprüfung
  return ageCheck() && p.min_age ? `<div class="agechk"><b>${th("app.info.age_title", { age: p.min_age })}</b>${th("app.info.age_text")}</div>` : "";
}
function infoHTML(p) {                               // unter den Optionen
  if (!hasInfo(p)) return "";
  const codes = p.allergens == null ? null : p.allergens.split(",").filter((c) => ALLG[c]);
  return `<div class="pinfo">
    ${codes ? `<div class="allg-h">${th("app.info.allergens")}</div>${codes.length
      ? `<div class="allg">${codes.map((c) => `<b>${th(ALLG[c])}</b>`).join("")}</div>` : `<p class="allg-n">${th("app.info.none")}</p>`}` : ""}
    ${p.min_age && !ageCheck() ? `<p class="allg-n"><b>${th("app.info.age_title", { age: p.min_age })}</b></p>` : ""}
    <p class="allg-n">${th("app.info.note")}</p></div>`;
}

function tileHTML(p) {
  const q = qtyOf(p.id);
  const img = imgMode() !== "none" && p.image_id;
  const out = soldOut(p);
  return `<button class="tile${q ? " on" : ""}${img ? " has-img" : ""}${out ? " soldout" : ""}" style="--c:${p.color || catColor(p.category_id)}" data-act="add" data-id="${p.id}" data-st="${esc(stockSig(p))}">
    <span class="nm">${esc(p.name)}${hasInfo(p) ? ` <i class="infotag" title="${th("app.info.tile")}">i</i>` : ""}</span>
    ${allowedOf(p).length === 1 && isLater(allowedOf(p)[0]) ? `<span class="whentag">⏱ ${esc(allowedOf(p)[0])}</span>` : ""}
    ${out ? `<span class="stocktag out">${th("app.stock.tag_soldout")}</span>` : stockTag(p) ? `<span class="stocktag">${esc(stockTag(p))}</span>` : ""}
    ${S.boot?.menus?.includes(p.id) ? `<span class="menutag">${th("app.menu.tag")}</span>` : ""}${depotTagHTML(p)}
    ${p.promo != null && p.base_price_cents !== p.price_cents ? `<span class="promotag">${esc(p.promo || t("app.order.promo"))}</span>` : ""}
    <span class="pr">${p.promo != null && p.base_price_cents > p.price_cents ? `<s>${chf(p.base_price_cents)}</s> ` : ""}${p.by_weight ? th("app.weight.tile", { price: chf(p.price_cents) }) : chf(p.price_cents)}${configurable(p) ? `<i class="optico${needsOpts(p) || needsWhen(p) ? " req" : ""}" title="${th("app.order.opts_hint")}">${ICON.opts}</i>` : ""}</span>
    ${img ? `<img src="/media/${esc(p.image_id)}" alt="" loading="lazy" decoding="async">` : ""}
    <span class="q">${q}</span>
    <span class="minus" data-act="sub" data-id="${p.id}" role="button" aria-label="${th("app.order.one_less")}">${ICON.minus}</span>
  </button>`;
}

// ---------- «Letzte Runde nochmals» (Verwaltung › Kasse & App › Bestell-App): bei leerem Warenkorb die letzte Bestellung
// dieses Handhelds an diesem Tisch anbieten. Füllt nur den Warenkorb, gesendet wird wie immer – geht darum auch offline.
const ROUND_MAX = 4 * 3600 * 1000;                    // älter: wohl andere Gäste
function lastRound() {
  if (!S.boot?.last_round || S.tour || nbOn() || !S.table || isPick(S.table) || TK_TABLE.test(S.table)) return null;
  const tbl = String(S.table).toLowerCase(), now = Date.now();
  for (const h of history_) {                         // neueste zuerst
    if (String(h.table).toLowerCase() !== tbl || !!h.test !== !!S.test || h.nb || h.status === "rejected" || !h.round) continue;
    if (now - h.ts > ROUND_MAX) return null;
    if (h.srv === "gone" || h.srv === "storno") continue;
    // Tisch seither abgerechnet (offene Tische): die Gäste sind gegangen
    if (h.srv === "tab_done" || h.srv === "closed") return null;
    if (h.tabMode && tabsOn() && h.status === "sent" && (TABS.got || 0) > h.ts && !tabFor(S.table)?.order_ids.includes(h.order_id)) return null;
    const lines = h.round.map((l, i) => ({ ...l, name: h.items[i].name, q: h.items[i].qty - (h.cut?.[h.items[i].id] || 0) }))
      .filter((l) => l.q > 0);                        // Storniertes nicht nochmals
    if (lines.length) return { ts: h.ts, lines };
  }
  return null;
}
function againHTML() {
  const r = cartCount() ? null : lastRound();
  if (!r) return "";
  return `<div class="again" id="again"><div><small>${th("app.again.title", { time: I18n.fmtTime(r.ts) })}</small>
    <b>${r.lines.map((l) => `${l.q}× ${esc(l.name)}`).join(" · ")}</b></div>
    <button data-act="again">${th("app.again.button")}</button></div>`;
}
// Optionen von damals: gibt es sie noch, und ist gewählt, was heute Pflicht ist?
function roundFits(p, l) {
  if (!p || p.by_weight || l.w || needsWhen(p)) return false;   // Gewicht und Pflicht-Lieferzeit jedes Mal neu
  const o = optsOf(p), sets = o.groups.map((g, gi) => g.choices.map((c) => optLabel(o, gi, c)));
  return l.opts.every((x) => sets.some((s) => s.includes(x))) && (!l.note || o.free)
    && o.groups.every((g, gi) => !g.required || l.opts.some((x) => sets[gi].includes(x)))
    && o.groups.every((g, gi) => g.multi || l.opts.filter((x) => sets[gi].includes(x)).length <= 1);
}
function takeRound() {
  const r = lastRound();
  if (!r || cartCount()) return;
  let missing = 0;
  for (const l of r.lines) {
    const p = productById(l.pid);
    if (!roundFits(p, l)) { missing += l.q; continue; }
    const when = defaultWhenOf(p), key = lineKey(p.id, l.opts, l.note, when);
    const c = S.cart[key] || { pid: p.id, q: 0, opts: l.opts, note: l.note, when: isLater(when) ? when : null };
    c.q = Math.min(999, c.q + l.q);
    S.cart[key] = c;
  }
  S.check = null;
  const adjusted = autoAdjust();                      // Ausverkauftes weg, Mengen auf die Restmenge (speichert)
  S.check = adjusted ? { problems: [], adjusted } : null;
  buzz(20);
  render();
  const parts = [adjusted ? t("app.check.adjusted_toast", { text: adjusted }) : "", missing ? t("app.again.missing", { count: missing }) : ""].filter(Boolean);
  toast(parts.length ? parts.join(" ") : t("app.again.done"), !!parts.length);
}

function updateTile(id) {
  const el = app.querySelector(`.tile[data-id="${id}"]`);
  if (!el) return;
  const q = qtyOf(id);
  el.classList.toggle("on", q > 0);
  const qe = $(".q", el);
  qe.textContent = q;
  qe.classList.remove("bump"); void qe.offsetWidth; qe.classList.add("bump");
}
function updateBar() {
  const n = cartCount();
  const cnt = $("#cnt"), tot = $("#tot"), snd = $("#send");
  if (!cnt) return;
  cnt.textContent = n ? t("app.cart.show_n", { count: n }) : t("app.cart.nothing");
  tot.textContent = `${cur()} ${chf(cartTotal())}`;
  snd.disabled = n === 0;
  const ag = $("#again");                           // bleibt stehen (sonst springen die Kacheln unter dem Finger), aber gesperrt
  if (ag) { ag.classList.toggle("off", n > 0); $("button", ag).disabled = n > 0; }
}
// Menge einer Position ändern (key) – ohne key: Produkt ohne Optionen bzw. zuletzt hinzugefügte Position
function changeQty(pid, d, key = null) {
  if (d > 0 && stockRefused(productById(pid), d)) return;
  const when = defaultWhenOf(productById(pid));
  if (!key) {
    if (d > 0) key = lineKey(pid, [], "", when);
    else key = Object.keys(S.cart).filter((k) => S.cart[k].pid === pid).pop();
    if (!key) return;
  }
  const l = S.cart[key] || { pid, q: 0, opts: [], note: "", when: isLater(when) ? when : null };
  l.q = Math.max(0, Math.min(999, l.q + d));
  if (l.q) S.cart[key] = l; else delete S.cart[key];
  saveCart();
  updateTile(pid);
  updateBar();
  buzz(d > 0 ? 10 : 25);
}
// Wischen im Produktbereich: nächste (dir=+1) bzw. vorherige Kategorie
function switchCat(dir) {
  const ids = catOrder(), i = ids.indexOf(S.cat), next = i + dir;
  if (i < 0 || next < 0 || next >= ids.length) {              // am Rand: kurz anstossen
    buzz([20, 30, 20]);
    const g = $(".grid");
    if (g) { g.classList.remove("edge"); void g.offsetWidth; g.classList.add("edge"); }
    return;
  }
  S.cat = ids[next];
  S.slide = dir;
  buzz(15);
  render();
}

// ---------- T68: Verkauf nach Gewicht – Gewicht von der Waage in Gramm eintippen, jede Wägung eine Position
const W_QUICK = [100, 250, 500, 1000];
function openWeight(pid) {
  const p = productById(pid);
  if (!p || stockRefused(p)) return;
  S.wEdit = { pid, g: "", when: defaultWhenOf(p) };
  openSheet(`<h2>${esc(p.name)}</h2>${ageBoxHTML(p)}<p class="kgp">${th("app.weight.per_kg", { cur: cur(), price: chf(p.price_cents) })}</p>
    ${choiceOf(p) ? `<div class="optg when-g" id="wwhen"></div>` : ""}
    <div class="kgv" aria-live="polite"><b id="wg" aria-label="${th("app.weight.grams")}"></b><span id="wp" class="num"></span></div>
    <div class="kgq">${W_QUICK.map((g) => `<button class="alt" data-act="w-quick" data-g="${g}">${esc(weightText(g))}</button>`).join("")}</div>
    <div class="pad small">${[1, 2, 3, 4, 5, 6, 7, 8, 9].map((n) => `<button data-act="w-digit" data-d="${n}">${n}</button>`).join("")}
      <button class="k-fn" data-act="w-digit" data-d="C" aria-label="${th("app.table.clear")}">${ICON.clear}</button>
      <button data-act="w-digit" data-d="0">0</button>
      <button class="k-fn" data-act="w-digit" data-d="del" aria-label="${th("app.common.delete")}">${ICON.del}</button></div>
    <div class="actions"><button class="go" data-act="w-ok" id="wok"></button>
      <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button></div>
    ${infoHTML(p)}`);                                   // Allergene und Alter wie im Optionsblatt (T56/T57)
  refreshWeight();
}
function refreshWeight() {
  const E = S.wEdit, p = E && productById(E.pid);
  if (!p || !$("#wg")) return;
  const g = +E.g || 0, noWhen = needsWhen(p) && !E.when;   // Lieferzeit Pflicht: erst nach der Wahl hinzufügen
  $("#wg").textContent = g ? weightText(g) : "0 g";
  $("#wp").textContent = chf(weightPrice(p.price_cents, g));
  const w = $("#wwhen");
  if (w) {
    w.classList.toggle("todo", noWhen);
    w.innerHTML = `<div class="optg-h">${th("app.opts.delivery")}${needsWhen(p) ? ` <em>${th("app.opts.required")}</em>` : ""}</div>
      <div class="optg-c">${allowedOf(p).map((x) => `<button class="chip${isLater(x) ? " later" : ""}" data-act="w-when" data-v="${esc(x)}" aria-pressed="${E.when === x}">${esc(x)}</button>`).join("")}</div>`;
  }
  const ok = $("#wok");
  ok.disabled = !g || noWhen;
  ok.textContent = noWhen && g ? t("app.opts.please_choose", { list: t("app.opts.delivery") }) : g ? t("app.weight.add", { price: chf(weightPrice(p.price_cents, g)) }) : t("app.weight.enter");
}
function weightKey(d) {
  const E = S.wEdit;
  if (!E) return;
  if (d === "C") E.g = "";
  else if (d === "del") E.g = E.g.slice(0, -1);
  else if ((E.g + d).length <= 6 && +(E.g + d) <= 100000) E.g = String(+(E.g + d) || "");
  buzz(8);
  refreshWeight();
}
function weightSet(g) { if (S.wEdit) { S.wEdit.g = String(g); buzz(8); refreshWeight(); } }
function weightWhen(v) { if (S.wEdit) { S.wEdit.when = v; buzz(8); refreshWeight(); } }
function weightOk() {
  const E = S.wEdit, g = +E?.g || 0;
  if (!E || !g || (needsWhen(productById(E.pid)) && !E.when)) return;
  const when = isLater(E.when) ? E.when : null;
  const key = lineKey(E.pid, [], "", when, g);
  const l = S.cart[key] || { pid: E.pid, q: 0, opts: [], note: "", when, g };
  l.q = Math.min(999, l.q + 1);
  S.cart[key] = l;
  S.wEdit = null;
  saveCart();
  closeSheet();
  updateTile(E.pid);
  updateBar();
  buzz(15);
}

// ---------- Optionen wählen (Pflicht-Optionen, Vorgaben, Freitext)
// fromKey: bestehende Position anpassen – z.B. "1 von 3 Kaffee mit 2 Zucker"
function openOpts(pid, fromKey = null) {
  const p = productById(pid);
  if (!p || !(configurable(p) || hasInfo(p))) return;   // nur Infos: dasselbe Blatt mit Menge
  if (!fromKey && stockRefused(p)) return;
  const o = optsOf(p);
  const from = fromKey ? S.cart[fromKey] : null;
  S.optEdit = {
    pid, fromKey, max: from ? from.q : 999, q: 1,
    sel: o.groups.map((g, gi) => g.choices.filter((c) => from?.opts?.includes(optLabel(o, gi, c)))),
    note: from?.note || "",
    when: from ? (from.when || (allowedOf(p).length ? defWhen() : null)) : defaultWhenOf(p),
  };
  openSheet(optSheetHTML(), { outside: S.tour ? "close" : S.boot?.options_outside || "warn" });
  $("#optnote")?.addEventListener("input", (e) => { if (S.optEdit) S.optEdit.note = e.target.value; });
}
const optsOf = (p) => prodOpts(p) || { groups: [], free: false };
// Gleiche Auswahl in zwei Gruppen («ohne» bei Zucker und bei Milch): mit Gruppennamen senden und anzeigen,
// sonst weiss die Küche nicht, was gemeint ist
function optLabel(o, gi, c) {
  const g = o.groups[gi], lc = c.toLowerCase();
  const dup = g.name && o.groups.some((h, hi) => hi !== gi && h.choices.some((x) => x.toLowerCase() === lc));
  return dup ? `${g.name}: ${c}` : c;
}
function optMissing() {
  const p = productById(S.optEdit.pid), o = optsOf(p);
  const miss = o.groups.filter((g, i) => g.required && !S.optEdit.sel[i].length).map((g) => g.name || t("app.opts.choice"));
  if (needsWhen(p) && !S.optEdit.when) miss.unshift(t("app.opts.delivery"));
  return miss;
}
function optSheetHTML() {
  const E = S.optEdit, p = productById(E.pid), o = optsOf(p);
  const missing = optMissing();
  return `<h2>${esc(p.name)}</h2>
    ${ageBoxHTML(p)}
    ${choiceOf(p) ? `<div class="optg when-g${needsWhen(p) && !E.when ? " todo" : ""}">
      <div class="optg-h">${th("app.opts.delivery")}${needsWhen(p) ? ` <em>${th("app.opts.required")}</em>` : ""}</div>
      <div class="optg-c">${allowedOf(p).map((w) => `<button class="chip${isLater(w) ? " later" : ""}" data-act="opt-when" data-v="${esc(w)}" aria-pressed="${E.when === w}">${esc(w)}</button>`).join("")}</div>
    </div>` : (isLater(E.when) ? `<p class="when-forced">${th("app.opts.delivery_forced", { when: E.when })}</p>` : "")}
    ${o.groups.map((g, gi) => `<div class="optg${g.required && !E.sel[gi].length ? " todo" : ""}">
      <div class="optg-h">${esc(g.name || t("app.opts.choice"))}${g.required ? ` <em>${th("app.opts.required")}</em>` : ""}${g.multi ? ` <small>${th("app.opts.multi")}</small>` : ""}</div>
      <div class="optg-c">${g.choices.map((c, ci) => `<button class="chip" data-act="opt-pick" data-g="${gi}" data-c="${ci}" aria-pressed="${E.sel[gi].includes(c)}">${esc(c)}</button>`).join("")}</div>
    </div>`).join("")}
    ${o.free ? `<label class="field">${th("app.opts.note")}<input id="optnote" value="${esc(E.note)}" maxlength="60" placeholder="${th("app.opts.note_placeholder")}" autocomplete="off" enterkeyhint="done"></label>` : ""}
    <div class="qty optq"><span>${E.fromKey ? th("app.opts.how_many", { max: E.max }) : th("app.opts.quantity")}</span>
      <button data-act="opt-q" data-d="-1" aria-label="${th("app.common.less")}" ${E.q <= 1 ? "disabled" : ""}>${ICON.minus}</button>
      <output>${E.q}</output>
      <button data-act="opt-q" data-d="1" aria-label="${th("app.common.more")}" ${E.q >= E.max ? "disabled" : ""}>${ICON.plus}</button></div>
    ${infoHTML(p)}
    <div class="actions">
      <button class="go" data-act="opt-ok" ${missing.length ? "disabled" : ""}>${missing.length ? th("app.opts.please_choose", { list: missing.join(", ") })
        : th(E.fromKey ? "app.opts.apply" : "app.opts.add", { price: chf(E.q * p.price_cents) })}</button>
      <button class="alt" data-act="close-sheet">${th("app.common.cancel")}</button>
    </div>`;
}
// Bemerkungsfeld: Taste unten rechts auf der Tastatur ("Fertig") schliesst die Tastatur
document.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && ["optnote", "devname", "stornonote", "invname"].includes(e.target.id)) { e.preventDefault(); e.target.blur(); }
});
function refreshOpts() {
  const sh = document.querySelector(".sheet");
  if (!sh || !S.optEdit) return;
  sh.innerHTML = optSheetHTML();
  $("#optnote")?.addEventListener("input", (e) => { if (S.optEdit) S.optEdit.note = e.target.value; });
}
function optPick(gi, ci) {
  const E = S.optEdit, g = optsOf(productById(E.pid)).groups[gi], c = g.choices[ci];
  const sel = E.sel[gi];
  if (sel.includes(c)) E.sel[gi] = sel.filter((x) => x !== c);
  else E.sel[gi] = g.multi ? g.choices.filter((x) => x === c || sel.includes(x)) : [c];
  buzz(8);
  refreshOpts();
}
function optOk() {
  const E = S.optEdit;
  if (!E || optMissing().length) return;
  if (!E.fromKey && stockRefused(productById(E.pid), E.q)) return;
  const o = optsOf(productById(E.pid));
  const opts = E.sel.flatMap((sel, gi) => sel.map((c) => optLabel(o, gi, c))), note = (E.note || "").trim().slice(0, 60);
  if (E.fromKey && S.cart[E.fromKey]) {
    const src = S.cart[E.fromKey];
    src.q -= E.q;
    if (src.q <= 0) delete S.cart[E.fromKey];
  }
  const when = isLater(E.when) ? E.when : null;
  const key = lineKey(E.pid, opts, note, when);
  const l = S.cart[key] || { pid: E.pid, q: 0, opts, note, when };
  l.q = Math.min(999, l.q + E.q);
  S.cart[key] = l;
  saveCart();
  const reopenCart = !!E.fromKey;
  S.optEdit = null;
  closeSheet();
  updateTile(E.pid);
  updateBar();
  buzz(15);
  if (reopenCart) openCart();
}

// Nachbuchen ohne Bon (send.js): im Warenkorb ein- und wieder ausschalten; vom offenen Tisch aus nur «Abbrechen» oben
const cartNbLink = () => (!nbAllowed() ? ""
  : !S.nb ? `<button class="link" data-act="nb-on">${th("app.nb.link")}</button>`
  : !S.nb.tab ? `<button class="link" data-act="nb-off">${th("app.nb.with_bon")}</button>` : "");
function openCart() {
  const lines = cartLines(), probs = cartProblems();
  if (!lines.length) S.check = null;
  const bad = (l) => probs.find((x) => x.product_id === l.p.id);
  const nb = nbOn(), neg = lines.length && cartTotal() < 0;   // F2: mehr Depot zurück als die Bestellung
  openSheet(`<h2>${nb ? th("app.nb.cart_title", { word: W().title, table: tableName(S.table) }) : esc(tableTitle(S.table))}</h2>
    ${nb ? `<div class="nb-warn"><b>${th("app.nb.warn_title")}</b>${th("app.nb.warn_text")}</div>` : ""}
    ${checkBoxHTML(probs)}
    ${lines.length ? lines.map((l) => `<div class="row${bad(l) ? " rowbad" : ""}">
      <span class="nm">${esc(l.p.name)}${optText(l) ? `<small>${esc(optText(l))}</small>` : ""}
        ${bad(l) ? `<small class="bad">${bad(l).left === 0 ? th("app.stock.tag_soldout") : th("app.check.only", { count: bad(l).left })}</small>` : ""}
        ${configurable(l.p) ? `<button class="link sm" data-act="cart-edit" data-key="${esc(l.key)}">${th(l.q > 1 ? "app.cart.adjust_one" : "app.cart.adjust")}</button>` : ""}</span>
      <div class="qty">
        <button data-act="cart-sub" data-id="${l.p.id}" data-key="${esc(l.key)}" aria-label="${th("app.common.less")}">${ICON.minus}</button>
        <output>${l.q}</output>
        <button data-act="cart-add" data-id="${l.p.id}" data-key="${esc(l.key)}" aria-label="${th("app.common.more")}">${ICON.plus}</button>
      </div>
      <span class="sum">${chf(l.q * l.p.price_cents)}</span></div>`).join("") : `<p class="empty">${th("app.cart.nothing")}</p>`}
    ${depotCartHTML(lines)}${neg ? `<p class="err">${th("app.depot.too_much")}</p>` : ""}
    <div class="row" style="border:0"><span class="nm">${th("app.cart.total")}</span><span class="sum" style="font-size:30px">${chf(cartTotal())}</span></div>
    <div class="actions">
      <button class="go" data-act="send" ${lines.length && !probs.length && !neg ? "" : "disabled"}>${th(probs.length ? "app.check.fix_first" : nb ? "app.nb.send" : "app.order.send")}</button>
      <button class="alt" data-act="close-sheet">${th("app.cart.continue")}</button>
      ${lines.length ? `<div class="links2"><button class="link" data-act="cart-clear">${th("app.cart.clear")}</button>${cartNbLink()}</div>` : ""}
    </div>`);
}
