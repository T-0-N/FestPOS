/* FestPOS – Verwaltung: Abrechnung von Karte, TWINT und Payrexx einlesen (T61, Payrexx: Review 2026-12, R2). Im Kassensturz: CSV-Datei des Anbieters wählen,
   der Server erkennt die Spalten und vergleicht den offenen Zeitraum mit der Kasse; «Übernehmen» trägt den Betrag ins
   Feld Karte bzw. TWINT ein. Gespeichert wird nichts ausser dem Protokolleintrag. */
import { $, api, chf, esc, fmtDate, fmtTime, guard } from "./core.js";

const KIND = { card: "ledger.pdf.card", twint: "ledger.pdf.twint", payrexx: "ledger.pay.payrexx" };
const COLS = { date: "admin.settle.c_date", amount: "admin.settle.c_amount", status: "admin.settle.c_status",
  type: "admin.settle.c_type", tip: "admin.settle.c_tip", currency: "admin.settle.c_currency", ref: "admin.settle.c_ref",
  tx: "admin.settle.c_tx" };
const SKIP = { unreadable: "admin.settle.s_unreadable", status: "admin.settle.s_status", currency: "admin.settle.s_currency",
  zero: "admin.settle.s_zero" };

export function settleBox() {
  return `<div class="form" id="stl" style="margin-top:10px">
      <label>${th("admin.settle.kind")}<select id="stl-kind">${Object.entries(KIND).map(([k, l]) =>
        `<option value="${k}">${th(l)}</option>`).join("")}</select></label>
      <label class="btn" for="stl-file">${th("admin.settle.btn")}</label>
      <input type="file" id="stl-file" accept=".csv,.txt,text/csv,text/plain" hidden></div>
    <div id="stl-out"></div>
    <p class="hint">${th("admin.settle.hint")}</p>`;
}

function kindBox(k, x, from) {
  const p = x.period;
  const diff = x.diff == null ? "" : `<div><span>${th("admin.settle.diff")}</span><b class="${x.diff === 0 ? "pos" : "neg"}">${x.diff > 0 ? "+" : ""}${chf(x.diff)}</b></div>`;
  return `<div class="${x.diff ? "warnbox" : "hint"}" data-stl-kind="${k}">
    <p><b>${th(KIND[k])}</b>: ${th("admin.settle.summary", { count: x.count, first: fmtTime(x.first), last: fmtTime(x.last), amount: chf(x.cents) })}
      ${x.refunds ? th("admin.settle.refunds", { count: x.refunds }) : ""}
      ${x.tip ? th("admin.settle.tip", { amount: chf(x.tip) }) : ""}</p>
    <div class="scroll"><table class="tbl" style="max-width:420px"><thead><tr><th>${th("admin.settle.day")}</th>
      <th class="num">${th("admin.settle.count")}</th><th class="num">${th("admin.settle.amount")}</th></tr></thead><tbody>
      ${x.days.map((d) => `<tr><td>${esc(fmtDate(d.day))}</td><td class="num">${d.count}</td><td class="num">${chf(d.cents)}</td></tr>`).join("")}
    </tbody></table></div>
    ${from ? `<div class="cashres">
        <div><span>${th("admin.settle.period", { from: fmtTime(from), count: p.count })}</span><b>${chf(p.cents + p.tip)}</b></div>
        <div><span>${th("admin.settle.kasse")}</span><b>${chf(x.kasse || 0)}</b></div>${diff}</div>
      ${p.before ? `<p class="hint">${th("admin.settle.before", { count: p.before })}</p>` : ""}
      ${x.diff ? `<p class="hint">${th("admin.settle.diff_hint")}</p>` : ""}
      ${x.match ? matchBox(x.match) : ""}
      ${k === "payrexx" ? `<p class="hint">${th("admin.settle.payrexx_hint")}</p>` /* kein Feld im Kassensturz */
        : `<div class="form">${p.tip ? `<label class="check"><input type="checkbox" data-stl-tip="${k}"> ${th("admin.settle.add_tip", { amount: chf(p.tip) })}</label>` : ""}
        <button type="button" class="btn sm" data-stl-use="${k}" data-cents="${p.cents}" data-tip="${p.tip}">${th("admin.settle.use")}</button></div>`}`
      : `<p class="hint">${th("admin.settle.no_period")}</p>`}
  </div>`;
}

/* Abgleich pro Zahlung: was nur auf einer Seite steht (T61) */
function matchList(list, n, key, title) {
  if (!n) return "";
  const rows = list.map((p) => `<tr><td>${esc(fmtTime(p.at))}</td><td class="num">${chf(p.cents)}</td>
    <td>${p.ref ? esc(p.ref) : p.refund ? th("admin.settle.refund") : ""}${p.tx ? ` · ${esc(p.tx)}` : ""}${p.manual ? ` <b class="bad">${th("admin.settle.manual")}</b>` : ""}</td></tr>`).join("");
  return `<details data-stl-only="${key}"><summary>${title}</summary>
    <div class="scroll"><table class="tbl" style="max-width:420px"><tbody>${rows}</tbody></table></div>
    ${n > list.length ? `<p class="hint">${th("admin.settle.more", { count: n - list.length })}</p>` : ""}</details>`;
}

function matchBox(m) {
  return `<p class="hint" data-stl-match>${th("admin.settle.match", { count: m.matched, min: m.min })}${m.keyed ? ` ${th("admin.settle.keyed", { count: m.keyed })}` : ""}</p>
    ${matchList(m.only_file, m.only_file_n, "file", th("admin.settle.only_file", { count: m.only_file_n }))}
    ${matchList(m.only_kasse, m.only_kasse_n, "kasse", th("admin.settle.only_kasse", { count: m.only_kasse_n }))}
    ${m.only_file_n || m.only_kasse_n ? `<p class="hint">${th("admin.settle.match_hint")}</p>` : ""}`;
}

export function bindSettle(form) {
  const file = $("#stl-file");
  if (!file) return;
  let seq = 0;                                         // nur die Antwort zur letzten gewählten Datei zeigen
  file.addEventListener("change", async () => {
    const mine = ++seq;
    const f = file.files[0];
    file.value = "";
    if (!f) return;
    const fd = new FormData();
    fd.append("file", f);
    fd.append("kind", $("#stl-kind").value);
    const r = await guard(() => api("POST", "/settlement", fd));
    if (!r || mine !== seq) return;
    const cols = Object.entries(COLS).filter(([c]) => r.columns[c]).map(([c, l]) => `${t(l)} «${r.columns[c]}»`).join(" · ");
    const skip = Object.entries(SKIP).filter(([c]) => r.skipped[c]).map(([c, l]) => t(l, { count: r.skipped[c] })).join(" · ");
    $("#stl-out").innerHTML = `<p class="hint">${th("admin.settle.columns", { list: cols })}${skip ? `<br>${th("admin.settle.skipped", { list: skip })}` : ""}</p>
      ${Object.entries(r.kinds).map(([k, x]) => kindBox(k, x, r.from)).join("")}`;
  });
  $("#stl-out").addEventListener("click", (e) => {
    const b = e.target.closest("[data-stl-use]");
    if (!b) return;
    const k = b.dataset.stlUse;
    const cents = Math.max(0, +b.dataset.cents + ($(`[data-stl-tip="${k}"]`)?.checked ? +b.dataset.tip : 0));
    form[k].value = chf(cents).replace(/'/g, "");
    form[k].dispatchEvent(new Event("input", { bubbles: true }));     // Kassensturz neu rechnen
    form[k].focus();
  });
}
