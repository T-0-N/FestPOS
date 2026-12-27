/* FestPOS – Verwaltung › Seite «Tagesabschluss»: Kassensturz, PDF/CSV, Prüfung, Protokoll. */
import { $, api, can, chf, download, esc, fmtTime, guard, localDay, parsePrice, toast } from "./core.js";
import { watchForm } from "./savebar.js";
import { PAY_OPTS, payName, pct, vatName, whoName } from "./ledger.js";
import { page, RENDER, show } from "./shell.js";
import { loadSeason } from "./season.js";
import { bindInvoices, invoiceCard } from "./invoices.js";
import { bindSettle, settleBox } from "./settlement.js";

// ------------------------------------------------------------------ Tagesabschluss (Kassensturz, PDF/CSV, Prüfung, Protokoll)
let AUDIT_Q = "", AUDIT_SEC = false, auditTimer = null;
// S2: Auffälligkeiten (app/anomalies.py) – Hinweise, kein Vorwurf
const ANOM = { late_storno: "ledger.anom.late_storno", storno_share: "ledger.anom.storno_share", no_print: "ledger.anom.no_print",
  payment_changed: "ledger.anom.payment_changed", admin_storno: "ledger.anom.admin_storno", test_orders: "ledger.anom.test_orders" };
export function anomText(a, cur) {
  const nums = (a.orders || []).map((n) => `#${n}`).join(", ");
  const head = ANOM[a.code] ? t(ANOM[a.code], { count: a.count, who: a.who || "?", pct: a.pct || 0 }) : String(a.code);
  return `${head} (${cur} ${chf(a.cents || 0)})${nums ? ` – ${nums}` : ""}`;
}
const anomBox = (list, cur) => list?.length ? `<div class="warnbox" id="anomalies"><p><b>${th("admin.closing.anom_title", { count: list.length })}</b></p>
  <ul>${list.map((a) => `<li>${esc(anomText(a, cur))}</li>`).join("")}</ul><p class="hint">${th("admin.closing.anom_hint")}</p></div>` : "";
// S3: Drucker für den Abschluss-Bon (zuletzt gewählt)
const BON_KEY = "festpos.closing.printer";
function bonPrinter(printers) {
  let want = null;
  try { want = Number(localStorage.getItem(BON_KEY)); } catch { /* ohne Speicher: erster Drucker */ }
  return (printers.find((p) => p.id === want && p.enabled) || printers.find((p) => p.enabled) || printers[0])?.id;
}
RENDER.closing = async () => {
  const [o, list, printers] = await Promise.all([guard(() => api("GET", "/closings/open")), guard(() => api("GET", "/closings")),
    api("GET", "/printers").catch(() => [])]);
  if (!o || !list || page !== "closing") return;
  const pSel = bonPrinter(printers || []);
  const printerOpts = (printers || []).map((p) => `<option value="${p.id}" ${p.id === pSel ? "selected" : ""}>${esc(p.name)}</option>`).join("");
  const s = o.summary, bp = s.by_payment || {};
  const cr = s.corrections || { count: 0 }, lp = s.late_payments || { count: 0 };
  // T45: auch nur Korrekturen früherer Tage; F2: auch nur bar ausbezahltes Depot
  const hasOpen = s.orders > 0 || s.stornos > 0 || cr.count > 0 || lp.count > 0 || (s.depot?.paid || 0) > 0;
  const pw = s.payrexx_waiting || [], pl = s.payrexx_late || [];
  const chk = s.check || {};
  // Trinkgeld (app/tips.py): Karte, TWINT und Andere stehen MIT Trinkgeld auf deren Abrechnung -> so vorausfüllen
  const tp = s.tips || { total: 0, by_payment: {}, by_device: [] }, tbp = tp.by_payment || {};
  const tipsShown = !!tp.total || !!s.tips_enabled;
  const tipCash = (tbp.cash || 0) + (tbp.none || 0);
  const tipOf = (dev) => (tp.by_device || []).find((d) => d.device === dev)?.amount || 0;
  // Persönliche Anmeldung (app/staff.py): wer wie viel kassiert hat – Bargeld abgeben pro Person, Trinkgeld getrennt
  const staffTable = (x) => (x.by_staff?.length ? `<div><h4>${th("ledger.pdf.by_staff")}</h4><table class="tbl"><thead><tr>
      <th>${th("ledger.pdf.staff")}</th><th class="num">${th("ledger.pdf.staff_cash")}</th><th class="num">${th("ledger.pdf.staff_other")}</th>
      <th class="num">${th("ledger.pdf.staff_tips")}</th></tr></thead><tbody>
      ${x.by_staff.map((d) => { const b = d.by_payment || {}, cash = (b.cash || 0) + (b.none || 0), all = Object.values(b).reduce((a, v) => a + v, 0);
        return `<tr><td>${esc(d.staff)}</td><td class="num"><b>${chf(cash)}</b></td><td class="num">${chf(all - cash)}</td>
          <td class="num">${d.tips ? chf(d.tips) : ""}</td></tr>`; }).join("")}
    </tbody></table><p class="hint">${th("ledger.pdf.by_staff_hint")}</p></div>` : "");
  const prefill = (k) => { const v = (bp[k] || 0) + (tbp[k] || 0); return v ? chf(v).replace(/'/g, "") : ""; };
  $("#main").innerHTML = `<h2>${th("admin.nav.closing")}</h2>
    <p class="hint">${th("admin.notice.short")}</p>
    ${s.open_tabs ? `<div class="warnbox"><p>${th("admin.closing.open_tabs", { count: s.open_tabs })}</p>
      <button class="btn sm" id="goopentabs">${th("admin.nav.opentabs")}</button></div>` : ""}
    ${pw.length ? `<div class="warnbox" id="prxwaiting"><p>${th("admin.closing.payrexx_waiting", { count: pw.length })}</p>
      <ul>${pw.map((p) => `<li>${th("admin.closing.pw_line", { table: p.table_label || "–", amount: chf(p.amount_cents),
        device: p.device || "?", time: fmtTime(p.created_at) })}
        <button class="btn sm" data-prxcancel="${p.id}">${th("admin.closing.pw_cancel")}</button></li>`).join("")}</ul></div>` : ""}
    ${pl.length ? `<div class="warnbox" id="prxlate"><p>${th("admin.closing.late_title", { count: pl.length })}</p>
      <p class="hint">${th("admin.closing.late_hint")}</p>
      <ul>${pl.map((p) => `<li>${th("admin.closing.late_line", { order: p.order_id, table: p.table_label || "–",
        amount: chf(p.amount_cents), closing: p.closing_id, time: fmtTime(p.paid_at) })}
        <button class="btn sm" data-late="refund" data-id="${p.id}">${th("admin.closing.late_refund")}</button>
        <button class="btn sm" data-late="book" data-id="${p.id}">${th("admin.closing.late_book")}</button></li>`).join("")}</ul></div>` : ""}
    <div class="card"><h3>${th("admin.closing.open_title")}</h3>
      ${hasOpen ? `<p class="hint">${th("admin.closing.open_hint", { from: fmtTime(s.period_from), to: fmtTime(s.period_to) })}</p>
      <div class="cols kpis">
        <div class="kpi"><b>${s.orders}</b><span>${th("admin.closing.orders", { first: s.first_order ?? "–", last: s.last_order ?? "–" })}</span></div>
        <div class="kpi"><b>${chf(s.gross)}</b><span>${th("admin.closing.gross")}</span></div>
        <div class="kpi"><b class="${s.storno ? "neg" : ""}">${s.storno ? "−" : ""}${chf(s.storno)}</b><span>${th("admin.closing.storno", { count: s.stornos })}</span></div>
        <div class="kpi"><b>${chf(s.net)}</b><span>${th("admin.closing.net", { cur: o.currency })}</span></div>
      </div>
      <div class="cols closecols">
        <div><h4>${th("ledger.pdf.by_payment")}</h4><table class="tbl"><tbody>
          ${[...PAY_OPTS.map(([k]) => k), "invoice", "none"].filter((k) => bp[k] != null).map((k) =>   // Anzeige: auch Rechnung
            `<tr><td>${esc(payName(k))}</td><td class="num">${chf(bp[k])}</td></tr>`).join("")}
        </tbody></table>
        ${o.payment_mode === "off" ? `<p class="hint">${th("admin.closing.no_payment_mode")}</p>` : ""}</div>
        <div><h4>${th("ledger.pdf.by_device")}</h4><table class="tbl"><thead><tr><th>${th("ledger.pdf.device")}</th>
          <th class="num">${th("ledger.pdf.count")}</th><th class="num">${th("ledger.pdf.storno")}</th><th class="num">${th("ledger.pdf.net")}</th>
          ${tp.total ? `<th class="num">${th("admin.closing.tip_col")}</th>` : ""}</tr></thead><tbody>
          ${s.by_device.map((d) => `<tr><td>${esc(d.device)}</td><td class="num">${d.orders}</td>
            <td class="num">${d.storno ? `−${chf(d.storno)}` : ""}</td><td class="num">${chf(d.net)}</td>
            ${tp.total ? `<td class="num">${tipOf(d.device) ? chf(tipOf(d.device)) : ""}</td>` : ""}</tr>`).join("")}
        </tbody></table></div>
        ${staffTable(s)}
        ${o.vat_enabled && s.by_vat.length ? `<div><h4>${th("ledger.pdf.vat")}</h4><table class="tbl"><thead><tr><th>${th("ledger.pdf.vat_rate")}</th>
          <th class="num">${th("ledger.pdf.vat_gross")}</th><th class="num">${th("ledger.pdf.vat_amount")}</th></tr></thead><tbody>
          ${s.by_vat.map((v) => `<tr><td>${esc(vatName(v.code))} ${esc(pct(v.bp))}</td><td class="num">${chf(v.gross)}</td><td class="num">${chf(v.vat)}</td></tr>`).join("")}
        </tbody></table></div>` : ""}
      </div>
      ${s.receipts?.count || s.receipts?.copies ? `<p class="hint">${th("ledger.pdf.receipts_line", { count: s.receipts.count,
        first: s.receipts.first ?? "–", last: s.receipts.last ?? "–", amount: chf(s.receipts.amount), copies: s.receipts.copies,
        gaps: (s.receipts.gaps || []).join(", ") || "–" })}</p>` : ""}
      ${chk.bad?.length ? `<p class="err">${th("admin.closing.check_bad", { list: chk.bad.join(", ") })}</p>` : ""}
      ${chk.other_key ? `<p class="hint">${th("admin.closing.check_other_key", { count: chk.other_key })}</p>` : ""}
      ${chk.gaps?.length ? `<p class="hint">${th("ledger.pdf.check_gaps", { list: chk.gaps.join(", ") })}</p>` : ""}
      ${s.selfuse?.count ? `<p class="hint" id="selfuseline">${th(s.selfuse.vat ? "admin.closing.selfuse_vat" : "admin.closing.selfuse_novat", { count: s.selfuse.count, amount: chf(s.selfuse.cents) })}
        ${esc(s.selfuse.list.map((x) => `${x.name || t("admin.closing.selfuse_noname")} ${chf(x.cents)}`).join(" · "))}</p>` : ""}
      ${s.depot ? `<p class="hint" id="depotline">${th("admin.closing.depot", { out: chf(s.depot.out), back: chf(s.depot.back + s.depot.paid), saldo: chf(s.depot.saldo) })}
        ${esc(s.depot.kinds.map((x) => t("admin.closing.depot_kind", { name: x.name, out: x.out, back: x.back + x.paid })).join(" · "))}</p>` : ""}
      ${anomBox(s.anomalies, o.currency)}`
      : `<p class="hint">${th("admin.closing.nothing_open")}</p>`}
    </div>
    ${hasOpen && tipsShown ? `<div class="card" id="tipcard"><h3>${th("ledger.pdf.tips")}</h3>
      ${tp.total ? `<table class="tbl" style="max-width:640px"><tbody>
        ${[...PAY_OPTS.map(([k]) => k), "none"].filter((k) => tbp[k]).map((k) => `<tr><td>${esc(t("admin.closing.tip_kind", { kind: payName(k) }))}</td>
          <td class="num">${chf(tbp[k])}</td><td class="hint">${th(k === "cash" || k === "none" ? "admin.closing.tip_in_cash"
            : k === "payrexx" ? "admin.closing.tip_payrexx" : "admin.closing.tip_statement")}</td></tr>`).join("")}
        <tr><td><b>${th("admin.closing.tip_total")}</b></td><td class="num"><b>${chf(tp.total)}</b></td><td class="hint">${th("admin.closing.tip_no_vat")}</td></tr>
      </tbody></table>` : `<p class="hint">${th("admin.closing.tip_none")}</p>`}
      <p class="hint">${th("admin.closing.tip_formula")}</p></div>` : ""}
    ${hasOpen ? `<form class="card" id="cashform"><h3>${th("admin.closing.cash_title")}</h3>
      <p class="hint">${th("admin.closing.cash_hint")}</p>
      <div class="form">
        <label>${th("ledger.pdf.float")}<input name="float" inputmode="decimal" placeholder="0.00" style="width:130px"></label>
        <label>${th("ledger.pdf.counted")}<input name="counted" inputmode="decimal" placeholder="0.00" style="width:130px"></label>
        <label>${th("ledger.pdf.card")}<input name="card" inputmode="decimal" value="${prefill("card")}" placeholder="0.00" style="width:130px"></label>
        <label>${th("ledger.pdf.twint")}<input name="twint" inputmode="decimal" value="${prefill("twint")}" placeholder="0.00" style="width:130px"></label>
        <label>${th("ledger.pdf.other")}<input name="other" inputmode="decimal" value="${prefill("other")}" placeholder="0.00" style="width:130px"></label>
        ${tipsShown ? `<label>${th("ledger.pdf.tip_out")}<input name="tipout" inputmode="decimal" placeholder="0.00" style="width:130px"></label>` : ""}
      </div>
      ${settleBox()}
      ${s.payrexx?.count || cr.count || lp.count ? `<p class="hint" id="prxline">${th("ledger.pdf.payrexx", { count: s.payrexx.count })}: <b>${chf(s.payrexx.cents)}</b></p>` : ""}
      ${s.payrexx?.manual?.count ? `<div class="warnbox" id="prxmanual"><p>${th("ledger.pdf.payrexx_manual", { count: s.payrexx.manual.count })}: <b>${chf(s.payrexx.manual.cents)}</b></p></div>` : ""}
      ${s.price_diff?.count ? `<div class="warnbox" id="pricediff"><p>${th("ledger.pdf.price_diff", { count: s.price_diff.count })}: <b>${chf(s.price_diff.cents)}</b></p>
        <p class="hint">${th("admin.closing.price_diff_hint", { orders: s.price_diff.list.map((x) => `#${x.order}`).join(", ") })}</p></div>` : ""}
      ${lp.count ? `<p class="hint" id="lateline">${th("ledger.pdf.late_payments", { count: lp.count, tip: chf(lp.tip) })}: <b>+${chf(lp.cents)}</b></p>` : ""}
      ${cr.count ? `<p class="hint" id="corrline">${th("ledger.pdf.corrections", { count: cr.count, tip: chf(cr.tip) })}: <b>−${chf(cr.cents)}</b></p>` : ""}
      <div class="form" style="margin-top:10px"><label class="grow">${th("admin.closing.note")}<input name="note" maxlength="300"></label></div>
      <div class="cashres" id="cashres"></div>
      ${printerOpts ? `<div class="form" style="margin-top:10px"><label class="check"><input type="checkbox" name="bon" checked>
        ${th("admin.closing.bon_after")}</label><label>${th("admin.closing.bon_printer")}<select name="bonp">${printerOpts}</select></label></div>` : ""}
      <div class="form" style="margin-top:12px"><button class="btn pri">${th("admin.closing.create")}</button></div>
    </form>` : ""}
    <div class="card"><h3>${th("admin.closing.list_title")}</h3>
      ${list.closings.length ? `<div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.closing.no")}</th><th>${th("ledger.pdf.created")}</th>
        <th>${th("admin.closing.by")}</th><th>${th("ledger.pdf.period")}</th><th class="num">${th("ledger.pdf.count")}</th>
        <th class="num">${th("ledger.pdf.net")}</th><th class="num">${th("admin.closing.difference")}</th><th>${th("admin.closing.paper_code")}</th><th></th></tr></thead><tbody>
        ${list.closings.map((c) => `<tr data-closing="${c.id}"><td><b>${c.id}</b></td><td class="nowrap">${esc(fmtTime(c.created_at))}</td>
          <td>${esc(whoName(c.by_user))}</td><td class="nowrap">${esc(fmtTime(c.period_from))} – ${esc(fmtTime(c.period_to))}</td>
          <td class="num">${c.orders}</td><td class="num">${chf(c.net_cents)}</td>
          <td class="num">${c.difference_cents == null ? "–" : `<span class="${c.difference_cents ? "neg" : ""}">${c.difference_cents > 0 ? "+" : ""}${chf(c.difference_cents)}</span>`}</td>
          <td class="nowrap mono">${esc(c.paper_code || "–")}</td>
          <td class="acts"><button class="btn sm" data-dl="/closings/${c.id}/pdf" data-name="abschluss-${String(c.id).padStart(4, "0")}.pdf">${th("admin.closing.pdf")}</button>
            <button class="btn sm" data-dl="/closings/${c.id}/csv" data-name="abschluss-${String(c.id).padStart(4, "0")}.csv">${th("admin.closing.csv")}</button>
            ${printerOpts ? `<button class="btn sm" data-bon="${c.id}">${th("admin.closing.bon")}</button>` : ""}
            <button class="btn sm" data-verify="${c.id}">${th("admin.closing.verify")}</button>
            <button class="btn sm" data-paper="${c.id}">${th("admin.closing.paper")}</button><div class="vres"></div></td></tr>`).join("")}
      </tbody></table></div>
      ${printerOpts ? `<div class="form"><label>${th("admin.closing.bon_printer")}<select id="cl-bonp">${printerOpts}</select></label></div>` : ""}
      <p class="hint">${th("admin.closing.list_hint")} ${th("admin.closing.paper_hint")}</p>` : `<p class="hint">${th("admin.closing.none")}</p>`}
    </div>
    ${list.closings.length ? acctCard(list.closings) : ""}
    ${invoiceCard()}
    ${mwstCard()}
    ${can("admin") ? pruefCard() : ""}
    ${can("admin") ? `<div id="season-slot"></div>` : ""}`;
  bindAcct();
  bindPruef();
  bindMwst();
  bindInvoices();
  if ($("#season-slot")) loadSeason($("#season-slot"));    // Saison abschliessen (#12, nur Admin)
  const f = $("#cashform");
  if (f) {
    const cents = (name) => { const v = f[name]?.value.trim(); return v ? parsePrice(v) : null; };
    const calc = () => {
      const bad = ["float", "counted", "card", "twint", "other", "tipout"].filter((k) => f[k]?.value.trim() && cents(k) == null);
      const expected = (cents("float") || 0) + s.net + (tp.total || 0) - (cents("card") || 0) - (cents("twint") || 0) - (cents("other") || 0)
        - (s.payrexx?.cents || 0) - (cents("tipout") || 0) - (s.no_cash || 0) + (s.depot?.saldo || 0);   // F2: Depot-Saldo; T13: Payrexx genau bekannt; Trinkgeld: app/tips.py; F1: Eigenverbrauch/Gutscheine
      const counted = cents("counted");
      const diff = counted == null ? null : counted - expected;
      $("#cashres").innerHTML = bad.length ? `<p class="err">${th("admin.closing.amount_unreadable")}</p>`
        : `<div><span>${th("ledger.pdf.expected")}</span><b>${chf(expected)}</b></div>
          ${diff == null ? `<div><span>${th("ledger.pdf.difference")}</span><b class="muted">${th("admin.closing.enter_counted")}</b></div>`
            : `<div><span>${th("ledger.pdf.difference")}</span><b class="${diff === 0 ? "pos" : "neg"}">${diff > 0 ? "+" : ""}${chf(diff)}</b></div>`}
          ${tipCash ? `<div><span>${th("admin.closing.tip_cash_in")}</span><b>${chf(tipCash - (cents("tipout") || 0))}</b></div>` : ""}`;
      return !bad.length;
    };
    f.addEventListener("input", calc); calc();
    bindSettle(f);                                                          // T61: Abrechnung Karte/TWINT einlesen
    f.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!calc()) return toast(t("admin.closing.amount_unreadable"), true);
      if (cents("counted") == null && !confirm(t("admin.closing.confirm_no_count"))) return;
      if (!confirm(t("admin.closing.confirm", { count: s.orders, amount: chf(s.net) }))) return;
      const btn = f.querySelector("button.pri"); btn.disabled = true;
      const r = await guard(() => api("POST", "/closings", { float_cents: cents("float"), counted_cents: cents("counted"),
        card_cents: cents("card"), twint_cents: cents("twint"), other_cents: cents("other"), tip_out_cents: cents("tipout"),
        note: f.note.value.trim() }));
      if (!r) { btn.disabled = false; return; }
      toast(t("admin.closing.created", { no: r.id }));
      if (f.bon?.checked && f.bonp?.value) await printBon(r.id, Number(f.bonp.value));   // S3: Kontrollcode auf Papier
      await RENDER.closing();
    });
  }
  $("#goopentabs")?.addEventListener("click", () => show("opentabs"));      // offene Tische zuerst abrechnen
  $("#prxwaiting")?.addEventListener("click", async (e) => {                // T45: offene Kartenzahlung abbrechen
    const b = e.target.closest("[data-prxcancel]");
    if (!b || !confirm(t("admin.closing.pw_cancel_q"))) return;
    b.disabled = true;
    if (await guard(() => api("POST", `/payrexx/payments/${b.dataset.prxcancel}/cancel`, {}))) RENDER.closing();
    else b.disabled = false;
  });
  $("#prxlate")?.addEventListener("click", async (e) => {                   // T46: Gast bar bezahlt oder nicht?
    const b = e.target.closest("[data-late]");
    if (!b || !confirm(t(b.dataset.late === "refund" ? "admin.closing.late_refund_q" : "admin.closing.late_book_q"))) return;
    b.disabled = true;
    if (await guard(() => api("POST", `/payrexx/payments/${b.dataset.id}/late/${b.dataset.late}`, {}))) RENDER.closing();
    else b.disabled = false;
  });
};

// T20: Protokoll als eigene Seite (Betrieb › Protokoll, ab Festleitung) – betrifft Geräte, Einstellungen, Uhrzeit,
// Sicherung, Testmodus …, nicht nur das Kassenbuch. Früher Reiter von Tagesabschluss (#closing/audit führt hierher).
RENDER.audit = async () => {
  $("#main").innerHTML = `<h2>${th("admin.nav.audit")}</h2>
    <div class="card"><p class="hint">${th("admin.audit.hint")}</p>
      <div class="form"><label>${th("admin.audit.search")}<input id="auditq" type="search" value="${esc(AUDIT_Q)}" maxlength="60" autocomplete="off"></label>
        <label class="check"><input type="checkbox" id="auditsec" ${AUDIT_SEC ? "checked" : ""}> ${th("admin.audit.only_sec")}</label></div>
      <div id="auditlist"><p class="hint">${th("admin.common.loading")}</p></div>
    </div>`;
  $("#auditq").addEventListener("input", (e) => { AUDIT_Q = e.target.value; clearTimeout(auditTimer); auditTimer = setTimeout(loadAudit, 300); });
  $("#auditsec").addEventListener("change", (e) => { AUDIT_SEC = e.target.checked; loadAudit(); });   // nur Sicherheit (#11)
  loadAudit();
};

// Buchhaltungs-Export: Buchungsjournal der Abschlüsse (Banana oder CSV), Konten (nur Admin)
const ACCT_FIELDS = ["cash", "card", "twint", "other", "payrexx", "clearing", "revenue", "revenue_reduced", "revenue_lodging", "tips", "difference",
  "selfuse", "voucher", "depot", "invoice"];
const ACCT_LABEL = { cash: "admin.acct.f_cash", card: "admin.acct.f_card", twint: "admin.acct.f_twint", other: "admin.acct.f_other",
  payrexx: "admin.acct.f_payrexx", clearing: "admin.acct.f_clearing", revenue: "admin.acct.f_revenue", revenue_reduced: "admin.acct.f_revenue_reduced",
  revenue_lodging: "admin.acct.f_revenue_lodging", tips: "admin.acct.f_tips", difference: "admin.acct.f_difference",
  selfuse: "admin.acct.f_selfuse", voucher: "admin.acct.f_voucher", depot: "admin.acct.f_depot", invoice: "admin.acct.f_invoice" };
function acctCard(closings) {
  const ids = closings.map((c) => c.id), lo = Math.min(...ids), hi = Math.max(...ids);
  return `<div class="card" id="acctcard"><h3>${th("admin.acct.title")}</h3>
    <p class="hint">${th("admin.acct.hint")}</p>
    <div class="form"><label>${th("admin.acct.from")}<input name="first" type="number" min="${lo}" max="${hi}" value="${hi}" style="width:90px"></label>
      <label>${th("admin.acct.to")}<input name="last" type="number" min="${lo}" max="${hi}" value="${hi}" style="width:90px"></label>
      <label>${th("admin.acct.format")}<select name="fmt"><option value="banana">${th("admin.acct.fmt_banana")}</option>
        <option value="csv">${th("admin.acct.fmt_csv")}</option></select></label>
      <button type="button" class="btn pri" id="acct-dl">${th("admin.acct.download")}</button></div>
    ${can("admin") ? `<details id="acct-acc"><summary>${th("admin.acct.accounts")}</summary><div class="form" id="acct-fields">${th("admin.common.loading")}</div></details>` : ""}</div>`;
}
// T53: Hilfe für die MWST-Abrechnung – Umsatz und MWST einer Periode aus den Tagesabschlüssen
const VAT_CODES = ["normal", "reduced", "lodging"];
const MWST_PERIODS = { q1: "admin.mwst.p_q1", q2: "admin.mwst.p_q2", q3: "admin.mwst.p_q3", q4: "admin.mwst.p_q4",
  h1: "admin.mwst.p_h1", h2: "admin.mwst.p_h2", y: "admin.mwst.p_y" };
function mwstPeriod(v) {                             // "q1".."q4", "h1", "h2", "y" des laufenden Jahres
  const y = new Date().getFullYear(), m = { q1: [1, 3], q2: [4, 6], q3: [7, 9], q4: [10, 12], h1: [1, 6], h2: [7, 12], y: [1, 12] }[v];
  const last = new Date(y, m[1], 0).getDate();
  return [`${y}-${String(m[0]).padStart(2, "0")}-01`, `${y}-${String(m[1]).padStart(2, "0")}-${last}`];
}
function mwstCard() {
  const q = `q${Math.floor(new Date().getMonth() / 3) + 1}`, [a, b] = mwstPeriod(q);
  const opts = Object.entries(MWST_PERIODS).map(([k, key]) => `<option value="${k}" ${k === q ? "selected" : ""}>${th(key)}</option>`).join("");
  return `<div class="card" id="mwstcard"><h3>${th("admin.mwst.title")}</h3>
    <p class="hint">${th("admin.mwst.hint")}</p>
    <div class="form"><label>${th("admin.mwst.period")}<select name="preset">${opts}</select></label>
      <label>${th("admin.pruefung.from")}<input name="von" type="date" value="${a}"></label>
      <label>${th("admin.pruefung.to")}<input name="bis" type="date" value="${b}"></label>
      <label>${th("admin.mwst.method")}<select name="method"><option value="">${th("admin.mwst.m_default")}</option>
        <option value="effective">${th("admin.mwst.m_effective")}</option><option value="saldo">${th("admin.mwst.m_saldo")}</option></select></label>
      <button type="button" class="btn" id="mwst-go">${th("admin.mwst.calc")}</button>
      <button type="button" class="btn" id="mwst-csv">${th("admin.mwst.csv")}</button></div>
    <details id="mwst-extra"><summary>${th("admin.mwst.extra")}</summary><div class="form">
      ${VAT_CODES.map((k) => `<label>${th("admin.mwst.extra_for", { code: vatName(k) })}<input name="x_${k}" inputmode="decimal" placeholder="0.00" style="width:110px"></label>`).join("")}
      <label>${th("admin.mwst.vorsteuer")}<input name="vorsteuer" inputmode="decimal" placeholder="0.00" style="width:110px"></label></div>
      <p class="hint">${th("admin.mwst.extra_hint")}</p></details>
    <div id="mwst-out"></div>
    ${can("admin") ? `<details id="mwst-cfg"><summary>${th("admin.mwst.cfg")}</summary><div class="form" id="mwst-cfg-f">${th("admin.common.loading")}</div></details>` : ""}
    <p class="hint">${th("admin.notice.short")}</p></div>`;
}
function mwstTable(r) {
  const saldo = r.method === "saldo";
  const warn = [r.open_orders ? t("admin.mwst.w_open", { count: r.open_orders }) : "",
    r.spanning.length ? t("admin.mwst.w_span", { ids: r.spanning.join(", ") }) : "",
    saldo && r.saldo_missing.length ? t("admin.mwst.w_saldo", { codes: r.saldo_missing.map(vatName).join(", ") }) : "",
    !r.vat_enabled && r.closings.length ? t("admin.mwst.w_off") : ""].filter(Boolean);
  const warns = warn.map((w) => `<div class="warnbox">${esc(w)}</div>`).join("");
  // ohne Abschluss leer melden – ausser es wurden Beträge ausserhalb FestPOS oder Vorsteuer eingegeben
  if (!r.closings.length && !r.extra_total && !r.vorsteuer) return `${warns}<p class="hint">${th("admin.mwst.none")}</p>`;
  return `${warns}
    <p class="hint">${th("admin.mwst.closings", { count: r.closings.length, ids: r.closings.join(", ") })}</p>
    <div class="scroll"><table class="tbl" style="max-width:760px"><thead><tr><th>${th("admin.vat.code")}</th>
      ${saldo ? "" : `<th>${th("admin.mwst.ziffer")}</th>`}<th class="num">${th("admin.mwst.gross")}</th>
      ${saldo ? `<th class="num">${th("admin.mwst.saldo_rate")}</th><th class="num">${th("admin.mwst.tax")}</th>`
        : `<th class="num">${th("admin.mwst.tax")}</th><th class="num">${th("admin.mwst.net")}</th>`}</tr></thead><tbody>
      ${r.rows.map((x) => `<tr><td>${esc(vatName(x.code))} ${esc(pct(x.bp))}</td>${saldo ? "" : `<td>${esc(x.ziffer || "–")}</td>`}
        <td class="num">${chf(x.gross)}${x.extra ? `<br><small>${th("admin.mwst.extra_part", { amount: chf(x.extra) })}</small>` : ""}</td>${saldo ? `<td class="num">${x.saldo_bp == null ? "–" : esc(pct(x.saldo_bp))}</td>
        <td class="num">${x.saldo_tax == null ? "–" : chf(x.saldo_tax)}</td>` : `<td class="num">${chf(x.vat)}</td><td class="num">${chf(x.net)}</td>`}</tr>`).join("")}
      <tr><td>${th("admin.mwst.without")}</td>${saldo ? "" : "<td></td>"}<td class="num">${chf(r.without_vat)}</td><td></td><td></td></tr>
      <tr><th>${th("admin.mwst.total")}</th>${saldo ? "" : "<th>200</th>"}<th class="num">${chf(r.total)}</th>
        ${saldo ? `<th></th><th class="num">${r.tax_saldo == null ? "–" : chf(r.tax_saldo)}</th>` : `<th class="num">${chf(r.tax_effective)}</th><th></th>`}</tr>
      ${!saldo && r.vorsteuer ? `<tr data-mwst-vst><td>${th("admin.mwst.vorsteuer")}</td><td></td><td></td><td class="num">−${chf(r.vorsteuer)}</td><td></td></tr>
        <tr><th>${th("admin.mwst.due")}</th><th></th><th></th><th class="num">${chf(r.tax_due)}</th><th></th></tr>` : ""}
    </tbody></table></div>
    ${r.extra_total ? `<p class="hint">${th("admin.mwst.extra_used", { amount: chf(r.extra_total) })}</p>` : ""}
    <p class="hint">${th(saldo ? "admin.mwst.foot_saldo" : "admin.mwst.foot_effective")}</p>`;
}
function bindMwst() {
  const card = $("#mwstcard");
  if (!card) return;
  const q = (n) => card.querySelector(`[name=${n}]`).value;
  card.querySelector("[name=preset]").addEventListener("change", (e) => {
    const [a, b] = mwstPeriod(e.target.value);
    card.querySelector("[name=von]").value = a;
    card.querySelector("[name=bis]").value = b;
  });
  // Ergänzungen (T53): Beträge in CHF -> Rappen; leer = 0; nichts wird gespeichert
  const cents = (n) => { const v = q(n).trim().replace(",", ".").replace(/'/g, ""); return /^\d+(\.\d{1,2})?$/.test(v) ? Math.round(+v * 100) : v ? NaN : 0; };
  const extras = () => {
    const x = VAT_CODES.map((k) => [k, cents(`x_${k}`)]), v = cents("vorsteuer");
    if ([...x.map((e) => e[1]), v].some(Number.isNaN)) return null;
    return `&extra=${x.filter((e) => e[1]).map((e) => `${e[0]}:${e[1]}`).join(",")}&vorsteuer=${v}`;
  };
  const url = (fmt) => `/vat/report?von=${q("von")}&bis=${q("bis")}${q("method") ? `&method=${q("method")}` : ""}${extras() || ""}&fmt=${fmt}`;
  $("#mwst-go").addEventListener("click", async () => {
    if (extras() == null) { toast(t("admin.mwst.extra_bad"), true); return; }
    const r = await guard(() => api("GET", url("json")));
    if (r) $("#mwst-out").innerHTML = mwstTable(r);
  });
  $("#mwst-csv").addEventListener("click", () => {
    if (extras() == null) { toast(t("admin.mwst.extra_bad"), true); return; }      // nicht still ohne Ergänzungen
    download(url("csv"), `festpos-mwst-${q("von")}_${q("bis")}.csv`);
  });
  $("#mwst-cfg")?.addEventListener("toggle", async (e) => {
    if (!e.target.open || $("#mwst-save")) return;
    const r = await guard(() => api("GET", url("json")));
    if (!r) return;
    const c = r.config;
    $("#mwst-cfg-f").innerHTML = `<label>${th("admin.mwst.method")}<select name="cm">
        <option value="effective" ${c.method === "effective" ? "selected" : ""}>${th("admin.mwst.m_effective")}</option>
        <option value="saldo" ${c.method === "saldo" ? "selected" : ""}>${th("admin.mwst.m_saldo")}</option></select></label>
      ${VAT_CODES.map((k) => `<label>${th("admin.mwst.saldo_for", { code: vatName(k) })}<input name="s_${k}" inputmode="decimal"
        value="${c.saldo[k] == null ? "" : (c.saldo[k] / 100).toFixed(2)}" placeholder="5.10" style="width:80px"></label>`).join("")}
      <button type="button" class="btn" id="mwst-save">${th("admin.common.save")}</button>
      <p class="hint">${th("admin.mwst.cfg_hint")}</p>`;
    const w = watchForm($("#mwst-cfg-f"), $("#mwst-save"));
    $("#mwst-save").addEventListener("click", async (e) => {
      const saldo = {};
      for (const k of VAT_CODES) {
        const raw = $(`#mwst-cfg-f [name=s_${k}]`).value.trim().replace(",", ".").replace("%", "");
        if (!raw) continue;
        if (!/^\d{1,2}(\.\d{1,2})?$/.test(raw)) return toast(t("admin.vat.rate_bad"), true);
        saldo[k] = Math.round(parseFloat(raw) * 100);
      }
      if (await guard(() => api("PUT", "/vat/report", { method: $("#mwst-cfg-f [name=cm]").value, saldo }), t("admin.common.saved"))) w?.saved([], e);
    });
  });
}
// T48: Paket für die Steuerprüfung – alle Aufzeichnungen eines Zeitraums als ZIP (nur Admin)
function pruefCard() {
  const today = localDay(), jan = `${today.slice(0, 4)}-01-01`;
  return `<div class="card" id="pruefcard"><h3>${th("admin.pruefung.title")}</h3>
    <p class="hint">${th("admin.pruefung.hint")}</p>
    <div class="form"><label>${th("admin.pruefung.from")}<input name="von" type="date" value="${jan}"></label>
      <label>${th("admin.pruefung.to")}<input name="bis" type="date" value="${today}"></label>
      <button type="button" class="btn pri" id="pruef-dl">${th("admin.pruefung.download")}</button></div>
    <p class="hint">${th("admin.verfahren.hint")}</p>
    <details id="sigkey"><summary>${th("admin.sig.title")}</summary><div id="sigkey-body" class="hint">${th("admin.common.loading")}</div></details>
    <div class="form"><button type="button" class="btn" id="verfahren-dl">${th("admin.verfahren.download")}</button>
      <button type="button" class="btn" id="pruefliste-dl">${th("admin.pruefliste.download")}</button></div>
    <p class="hint">${th("admin.pruefliste.hint")}</p>
    <p class="hint">${th("admin.notice.short")}</p></div>`;
}
function bindPruef() {
  const card = $("#pruefcard");
  if (!card) return;
  $("#pruef-dl").addEventListener("click", async () => {
    const q = (n) => card.querySelector(`[name=${n}]`).value;
    if (!q("von") || !q("bis") || q("bis") < q("von")) return toast(t("err.pruefung.dates"), true);
    await download(`/export/pruefung?von=${q("von")}&bis=${q("bis")}`, `festpos-pruefung-${q("von")}_${q("bis")}.zip`);
  });
  $("#sigkey").addEventListener("toggle", async (e) => {
    if (!e.target.open || $("#sigkey-dl")) return;
    const k = await guard(() => api("GET", "/closings/signing-key"));
    if (!k) return;
    $("#sigkey-body").innerHTML = `<p>${th("admin.sig.hint")}</p><p>${th("admin.sig.fingerprint")} <b class="mono">${esc(k.fingerprint)}</b></p>
      <p class="mono" style="word-break:break-all">${esc(k.public_key)}</p>
      <button type="button" class="btn sm" id="sigkey-dl">${th("admin.sig.download")}</button>`;
    $("#sigkey-dl").addEventListener("click", () => download("/closings/signing-key?fmt=pem", "festpos-pruefschluessel.pem"));
  });
  $("#pruefliste-dl").addEventListener("click", () =>
    download("/export/pruefliste.pdf", `festpos-pruefliste-${localDay()}.pdf`));
  $("#verfahren-dl").addEventListener("click", () =>
    download("/export/verfahren.pdf", `festpos-verfahren-${localDay()}.pdf`));
}
function bindAcct() {
  const card = $("#acctcard");
  if (!card) return;
  $("#acct-dl").addEventListener("click", async () => {
    const q = (n) => card.querySelector(`[name=${n}]`).value;
    const first = Number(q("first")), last = Number(q("last"));
    if (!first || !last || last < first) return toast(t("err.acct.range"), true);
    const ext = q("fmt") === "banana" ? "txt" : "csv";
    await download(`/accounting/journal?first=${first}&last=${last}&fmt=${q("fmt")}`,
      `festpos-buchungen-${String(first).padStart(4, "0")}-${String(last).padStart(4, "0")}.${ext}`);
  });
  $("#acct-acc")?.addEventListener("toggle", async (e) => {
    if (!e.target.open || $("#acct-save")) return;
    const d = await guard(() => api("GET", "/accounting"));
    if (!d) return;
    $("#acct-fields").innerHTML = ACCT_FIELDS.map((k) => `<label>${th(ACCT_LABEL[k])}<input name="${k}" value="${esc(d.accounts[k])}"
      placeholder="${esc(d.defaults[k])}" maxlength="20" style="width:110px"></label>`).join("")
      + `<button type="button" class="btn" id="acct-save">${th("admin.common.save")}</button>`;
    const w = watchForm($("#acct-fields"), $("#acct-save"));
    $("#acct-save").addEventListener("click", async (e) => {
      const accounts = Object.fromEntries(ACCT_FIELDS.map((k) => [k, $(`#acct-fields [name=${k}]`).value.trim()]));
      if (await guard(() => api("PUT", "/accounting", { accounts }), t("admin.common.saved"))) w?.saved([], e);
    });
  });
}
async function printBon(id, printer) {
  try { localStorage.setItem(BON_KEY, String(printer)); } catch { /* nur Bequemlichkeit */ }
  return guard(() => api("POST", `/closings/${id}/bon`, { printer_id: printer }), t("admin.closing.bon_sent", { no: id }));
}
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-bon]");
  if (b && $("#cl-bonp")) { b.disabled = true; await printBon(Number(b.dataset.bon), Number($("#cl-bonp").value)); b.disabled = false; return; }
  const pp = e.target.closest("[data-paper]");
  if (pp) {                                            // S3: Kontrollcode vom Bon oder PDF eingeben
    const code = prompt(t("admin.closing.paper_q", { no: pp.dataset.paper }));
    if (!code?.trim()) return;
    const r = await guard(() => api("POST", `/closings/${pp.dataset.paper}/paper`, { code: code.trim() }));
    if (!r) return;
    const out = pp.parentElement.querySelector(".vres");
    out.className = `vres status ${r.match && r.chain_ok ? "ok" : "bad"}`;
    out.textContent = r.match && r.chain_ok ? t("admin.closing.paper_ok", { count: r.closings })
      : !r.match ? t("admin.closing.paper_mismatch") : t("admin.closing.paper_chain_bad", { list: r.bad.join(", ") });
    return;
  }
  const v = e.target.closest("[data-verify]");
  if (!v) return;
  v.disabled = true;
  const r = await guard(() => api("GET", `/closings/${v.dataset.verify}/verify`));
  v.disabled = false;
  if (!r) return;
  const out = v.parentElement.querySelector(".vres");
  // mit einem früheren Schlüssel: nicht falsch, nur nicht prüfbar; ältere Art ohne Schlüssel: stimmt, sichert aber weniger
  const other = r.state === "other_key";
  out.className = `vres status ${r.ok && r.state !== "legacy" ? "ok" : other || r.ok ? "pending" : "bad"}`;
  out.textContent = t(other ? "admin.closing.verify_other_key" : !r.hash_ok ? "admin.closing.verify_bad"
    : !r.chain_ok ? "admin.closing.verify_chain" : r.sig === "bad" ? "admin.closing.verify_sig_bad"
      : r.state === "legacy" ? "admin.closing.verify_legacy" : "admin.closing.verify_ok")
    + (r.ok && r.sig === "ok" ? ` · ${t("admin.closing.verify_signed")}` : "");
});

// Protokoll: wer hat wann was geändert (Preise, Einstellungen, Stornos, Abschlüsse …)
const AUDIT_ACTIONS = {
  settings: "admin.audit.a_settings", storno: "admin.audit.a_storno", payment: "admin.audit.a_payment", closing: "admin.audit.a_closing",
  closing_paper: "admin.audit.a_closing_paper", price_rule: "admin.audit.a_price_rule",
  order_options: "admin.audit.a_order_options", price_diff: "admin.audit.a_price_diff", order_part_pay: "admin.audit.a_order_part_pay",
  order_part_undo: "admin.audit.a_order_part_undo", order_part_payrexx_unconfirmed: "admin.audit.a_order_part_payrexx_unconfirmed",
  product_create: "admin.audit.a_product_create", product_update: "admin.audit.a_product_update", product_delete: "admin.audit.a_product_delete",
  product_vat: "admin.audit.a_product_vat", category_create: "admin.audit.a_category_create", category_update: "admin.audit.a_category_update",
  category_delete: "admin.audit.a_category_delete", import: "admin.audit.a_import", restore: "admin.audit.a_restore",
  reset_orders: "admin.audit.a_reset_orders", test_orders_delete: "admin.audit.a_test_orders_delete", vat: "admin.audit.a_vat",
  products_order: "admin.audit.a_products_order", catalog_sort_az: "admin.audit.a_catalog_sort_az", categories_order: "admin.audit.a_categories_order",
  vat_rate: "admin.audit.a_vat_rate", vat_rate_delete: "admin.audit.a_vat_rate_delete", device_role: "admin.audit.a_device_role",
  device_cert: "admin.audit.a_device_cert", device_revoke: "admin.audit.a_device_revoke", device_unrevoke: "admin.audit.a_device_unrevoke",
  device_phone: "admin.audit.a_device_phone", device_rollout: "admin.audit.a_device_rollout", device_remove: "admin.audit.a_device_remove",
  device_cert_auto_failed: "admin.audit.a_device_cert_auto_failed", device_mac_change: "admin.audit.a_device_mac_change",
  device_mac_conflict: "admin.audit.a_device_mac_conflict", device_mac_keep: "admin.audit.a_device_mac_keep",
  backup_download: "admin.audit.a_backup_download", backup_password_show: "admin.audit.a_backup_password_show",
  backup_password_printed: "admin.audit.a_backup_password_printed", backup_password_new: "admin.audit.a_backup_password_new",
  backup_password_bon: "admin.audit.a_backup_password_bon", receipt_gap: "admin.audit.a_receipt_gap",
  restore_keys: "admin.audit.a_restore_keys", restore_check_done: "admin.audit.a_restore_check_done",
  kartenpaket: "admin.audit.a_kartenpaket", cluster_expand: "admin.audit.a_cluster_expand",
  krypt_umstellen: "admin.audit.a_krypt_umstellen", krypt_bestaetigt: "admin.audit.a_krypt_bestaetigt",
  net_move_start: "admin.audit.a_net_move_start", net_move_switch: "admin.audit.a_net_move_switch",
  net_move_aborted: "admin.audit.a_net_move_aborted", net_move_back: "admin.audit.a_net_move_back",
  net_move_back_requested: "admin.audit.a_net_move_back_requested", net_move_done: "admin.audit.a_net_move_done",
  net_move_ca_key: "admin.audit.a_net_move_ca_key", net_move_ca_key_dropped: "admin.audit.a_net_move_ca_key_dropped", net_restore_moved: "admin.audit.a_net_restore_moved",
  net_gateway: "admin.audit.a_net_gateway",
  system_power: "admin.audit.a_system_power", system_power_cancel: "admin.audit.a_system_power_cancel",
  leader_handover: "admin.audit.a_leader_handover",
  leader_handover_failed: "admin.audit.a_leader_handover_failed",
  fully_command: "admin.audit.a_fully_command", fully_kiosk_pin: "admin.audit.a_fully_kiosk_pin",
  fully_template: "admin.audit.a_fully_template", fully_provision: "admin.audit.a_fully_provision",
  card_write: "admin.audit.a_card_write", card_written: "admin.audit.a_card_written", card_failed: "admin.audit.a_card_failed",
  card_cancelled: "admin.audit.a_card_cancelled", device_pin: "admin.audit.a_device_pin",
  staff_add: "admin.audit.a_staff_add", staff_enrol: "admin.audit.a_staff_enrol", staff_approve: "admin.audit.a_staff_approve",
  staff_reject: "admin.audit.a_staff_reject", staff_login: "admin.audit.a_staff_login", staff_logout: "admin.audit.a_staff_logout",
  staff_pin: "admin.audit.a_staff_pin", staff_code: "admin.audit.a_staff_code", staff_block: "admin.audit.a_staff_block", staff_blocked: "admin.audit.a_staff_blocked",
  staff_role: "admin.audit.a_staff_role", staff_edit: "admin.audit.a_staff_edit", staff_delete: "admin.audit.a_staff_delete",
  staff_delete_all: "admin.audit.a_staff_delete_all", staff_login_off: "admin.audit.a_staff_login_off",
  payrexx_paid: "admin.audit.a_payrexx_paid", payrexx_settings: "admin.audit.a_payrexx_settings",
  payrexx_mismatch: "admin.audit.a_payrexx_mismatch", payrexx_tap_apk: "admin.audit.a_payrexx_tap_apk",
  payrexx_overpaid: "admin.audit.a_payrexx_overpaid", payrexx_invoice_open: "admin.audit.a_payrexx_invoice_open",
  payrexx_overpaid_late: "admin.audit.a_payrexx_overpaid_late",
  payrexx_late_open: "admin.audit.a_payrexx_late_open", payrexx_late_refund: "admin.audit.a_payrexx_late_refund",
  payrexx_late_book: "admin.audit.a_payrexx_late_book",
  payrexx_unclear: "admin.audit.a_payrexx_unclear",
  payrexx_double: "admin.audit.a_payrexx_double", payrexx_tx_reused: "admin.audit.a_payrexx_tx_reused",
  payrexx_tap_install: "admin.audit.a_payrexx_tap_install",
  gast_paid: "admin.audit.a_gast_paid", gast_refund: "admin.audit.a_gast_refund",
  gast_refund_failed: "admin.audit.a_gast_refund_failed", gast_settings: "admin.audit.a_gast_settings",
  gast_refund_unclear: "admin.audit.a_gast_refund_unclear", gast_refund_retry: "admin.audit.a_gast_refund_retry",
  gast_refund_done: "admin.audit.a_gast_refund_done", gast_paid_late: "admin.audit.a_gast_paid_late",
  payrexx_cancel_admin: "admin.audit.a_payrexx_cancel_admin",
  gast_unresolved: "admin.audit.a_gast_unresolved", gast_refunded_ext: "admin.audit.a_gast_refunded_ext", order_rejected: "admin.audit.a_order_rejected",
  apk_from_stick: "admin.audit.a_apk_from_stick", fully_apk_upload: "admin.audit.a_fully_apk_upload",
  fully_apk_push: "admin.audit.a_fully_apk_push", fully_apk_push_one: "admin.audit.a_fully_apk_push_one",
  fully_apk_ok: "admin.audit.a_fully_apk_ok",
  product_stock: "admin.audit.a_product_stock", product_soldout: "admin.audit.a_product_soldout",
  pool_set: "admin.audit.a_pool_set", pool_fill: "admin.audit.a_pool_fill", pool_delete: "admin.audit.a_pool_delete",
  test_on: "admin.audit.a_test_on", test_off: "admin.audit.a_test_off", test_exit: "admin.audit.a_test_exit",
  user_create: "admin.audit.a_user_create", user_update: "admin.audit.a_user_update", user_delete: "admin.audit.a_user_delete",
  own_password: "admin.audit.a_own_password", uplink: "admin.audit.a_uplink", uplink_trust: "admin.audit.a_uplink_trust",
  uplink_active: "admin.audit.a_uplink_active", receipt: "admin.audit.a_receipt", receipt_copy: "admin.audit.a_receipt_copy",
  update_upload: "admin.audit.a_update_upload", update_start: "admin.audit.a_update_start", update_cancel: "admin.audit.a_update_cancel",
  update_retry: "admin.audit.a_update_retry", update_rollback: "admin.audit.a_update_rollback", update_usb: "admin.audit.a_update_usb",
  update_pi: "admin.audit.a_update_pi", update_net: "admin.audit.a_update_net", update_net_config: "admin.audit.a_update_net_config",
  time_set: "admin.audit.a_time_set", time_confirmed: "admin.audit.a_time_confirmed", rtc_start: "admin.audit.a_rtc_start",
  phone_ntp: "admin.audit.a_phone_ntp", printer_net: "admin.audit.a_printer_net",
  emergency_login: "admin.audit.a_emergency_login", critical: "admin.audit.a_critical", confirm: "admin.audit.a_confirm",
  totp_on: "admin.audit.a_totp_on", totp_off: "admin.audit.a_totp_off", totp_later: "admin.audit.a_totp_later",
  passkey_add: "admin.audit.a_passkey_add", passkey_delete: "admin.audit.a_passkey_delete",
  message: "admin.audit.a_message", message_end: "admin.audit.a_message_end", acct_accounts: "admin.audit.a_acct_accounts", helper: "admin.audit.a_helper", voucher_create: "admin.audit.a_voucher_create",
  voucher_void: "admin.audit.a_voucher_void", voucher_redeem: "admin.audit.a_voucher_redeem",
  depot_kind: "admin.audit.a_depot_kind", depot_kind_delete: "admin.audit.a_depot_kind_delete", depot_payout: "admin.audit.a_depot_payout",
  menu: "admin.audit.a_menu", voucher_print: "admin.audit.a_voucher_print", menu_missing: "admin.audit.a_menu_missing",
  totp_codes_new: "admin.audit.a_totp_codes_new", totp_recovery_used: "admin.audit.a_totp_recovery_used",
  sec_ssh: "admin.sec.k_ssh", sec_sudo: "admin.sec.k_sudo", sec_sudo_failed: "admin.sec.k_sudo_failed",
  sec_reboot: "admin.sec.k_reboot", sec_boot_changed: "admin.sec.k_boot_changed", sec_update_foreign: "admin.sec.k_update_foreign",
  sec_lockout: "admin.sec.k_lockout", firewall: "admin.audit.a_firewall",
  // R99: Tickets, Freibillette, offene Tische, Gerätefunktionen u.a. – jede Aktion des Servers hat einen Text
  bon_design: "admin.audit.a_bon_design", customer_display: "admin.audit.a_customer_display",
  device_functions: "admin.audit.a_device_functions", free_block: "admin.audit.a_free_block", free_unblock: "admin.audit.a_free_unblock",
  free_check: "admin.audit.a_free_check", free_create: "admin.audit.a_free_create", free_design: "admin.audit.a_free_design",
  gast_tunnel_off: "admin.audit.a_gast_tunnel_off", invoice_reminder: "admin.audit.a_invoice_reminder",
  logout_all: "admin.audit.a_logout_all", pickup: "admin.audit.a_pickup", tab_close: "admin.audit.a_tab_close",
  tab_pay: "admin.audit.a_tab_pay", tab_pay_undo: "admin.audit.a_tab_pay_undo", tab_transfer: "admin.audit.a_tab_transfer",
  tab_move: "admin.audit.a_tab_move", tab_merge: "admin.audit.a_tab_merge",
  tab_unpaid: "admin.audit.a_tab_unpaid", ticket_check: "admin.audit.a_ticket_check", ticket_cleanup: "admin.audit.a_ticket_cleanup",
  ticket_import: "admin.audit.a_ticket_import", ticket_lock_auto: "admin.audit.a_ticket_lock_auto",
  ticket_lock_note_ack: "admin.audit.a_ticket_lock_note_ack", ticket_release: "admin.audit.a_ticket_release",
  ticket_res: "admin.audit.a_ticket_res", ticket_res_add: "admin.audit.a_ticket_res_add",
  ticket_res_delete: "admin.audit.a_ticket_res_delete", ticket_show: "admin.audit.a_ticket_show",
  ticket_show_add: "admin.audit.a_ticket_show_add", ticket_show_delete: "admin.audit.a_ticket_show_delete",
  ticket_switch: "admin.audit.a_ticket_switch", ticket_template: "admin.audit.a_ticket_template", tickets: "admin.audit.a_tickets",
  web_settings: "admin.audit.a_web_settings",
  season_archive: "admin.audit.a_season_archive", season_close: "admin.audit.a_season_close",
  kds_config: "admin.audit.a_kds_config", notice_ack: "admin.audit.a_notice_ack", pruefung_export: "admin.audit.a_pruefung_export",
  verfahren_pdf: "admin.audit.a_verfahren_pdf", vat_report: "admin.audit.a_vat_report",
  pruefliste_pdf: "admin.audit.a_pruefliste_pdf", product_info: "admin.audit.a_product_info", season_check: "admin.audit.a_season_check",
  invoice_config: "admin.audit.a_invoice_config", invoice_create: "admin.audit.a_invoice_create", invoice_paid: "admin.audit.a_invoice_paid",
  handover: "admin.audit.a_handover", invoice_reopen: "admin.audit.a_invoice_reopen", invoice_cancel: "admin.audit.a_invoice_cancel", invoice_camt: "admin.audit.a_invoice_camt",
  settlement_import: "admin.audit.a_settlement_import", first_steps_hide: "admin.audit.a_first_steps_hide",
};
const MONEY_KEYS = /^(amount|net|difference|price_cents|total|gross)$/;
function auditDetails(d) {
  const cut = (x) => (x.length > 90 ? `${x.slice(0, 89)}…` : x);
  const val = (k, v, deep = 0) => {
    if (v == null || v === "") return "–";
    if (typeof v === "number" && MONEY_KEYS.test(k)) return chf(v);
    if (Array.isArray(v)) return v.every((x) => typeof x !== "object") ? cut(v.join(", ")) : `${v.length} ×`;
    if (typeof v === "object") return deep ? "…" : cut(Object.entries(v).map(([a, b]) => `${a}: ${val(a, b, 1)}`).join(", "));
    return cut(String(v));
  };
  return Object.entries(d || {}).map(([k, v]) => `<span class="kv"><i>${esc(k)}</i> ${esc(val(k, v))}</span>`).join(" ");
}
async function loadAudit() {
  const r = await guard(() => api("GET", `/audit?q=${encodeURIComponent(AUDIT_Q.trim())}&limit=300${AUDIT_SEC ? "&sec=true" : ""}`));
  const el = $("#auditlist");
  if (!r || !el || page !== "audit") return;
  el.innerHTML = r.entries.length ? `<div class="scroll"><table class="tbl audit"><thead><tr><th>${th("admin.audit.at")}</th>
      <th>${th("admin.audit.who")}</th><th>${th("admin.audit.action")}</th><th>${th("admin.audit.details")}</th></tr></thead><tbody>
    ${r.entries.map((x) => `<tr><td class="nowrap">${esc(fmtTime(x.at))}</td><td>${esc(whoName(x.actor))}</td>
      <td class="nowrap">${esc(AUDIT_ACTIONS[x.action] ? t(AUDIT_ACTIONS[x.action]) : x.action)}</td><td class="det" translate="no">${auditDetails(x.details)}</td></tr>`).join("")}
  </tbody></table></div>` : `<p class="hint">${th("admin.audit.none")}</p>`;
}
