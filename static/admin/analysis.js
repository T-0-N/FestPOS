/* FestPOS – Verwaltung › Auswertung (F3, app/analysis.py): Saison aus den Tagesabschlüssen – pro Festtag und Stunde,
   Renner und Ladenhüter, Vergleich zum Vorjahr, Mengenvorschlag für den Einkauf im nächsten Jahr (als CSV). */
import { $, api, chf, download, esc, fmtDate, guard } from "./core.js";
import { page, RENDER } from "./shell.js";

const Q = { year: null, days: null, reserve: 10 };
let latest = 0;                                        // Nummer der zuletzt gestarteten Abfrage (ältere Antworten verwerfen)
const qs = () => new URLSearchParams(Object.entries(Q).filter(([, v]) => v != null && v !== "")).toString();
// Balken (nur CSS-Breite, keine Bibliothek): Anteil am grössten Wert
const bar = (v, max) => `<span class="ana-bar" style="width:${max ? Math.max(2, Math.round((v / max) * 100)) : 0}%"></span>`;

RENDER.analysis = async () => {
  const req = ++latest;
  const d = await guard(() => api("GET", "/analysis?" + qs()));
  if (!d || req !== latest || page !== "analysis") return;
  if (!d.years.length) {
    $("#main").innerHTML = `<h2>${th("admin.nav.analysis")}</h2><div class="card"><p class="hint">${th("admin.ana.none")}</p></div>`;
    return;
  }
  Q.year = d.year;
  const tot = d.totals, maxDay = Math.max(...d.days.map((x) => x.net), 0);
  const hours = Object.entries(d.hours), maxH = Math.max(...hours.map(([, v]) => v.orders), 0);
  const prevTxt = tot.prev_net != null ? th("admin.ana.prev_net", { year: d.prev_year, net: chf(tot.prev_net), days: tot.prev_days }) : "";
  const prodRow = (p) => `<tr><td>${esc(p.name)}</td><td class="num">${p.qty}</td><td class="num">${p.per_day.toLocaleString(I18n.locale)}</td>
    <td class="num">${p.prev_qty == null ? "–" : p.prev_qty}</td><td class="num">${chf(p.amount)}</td><td class="num"><b>${p.suggest}</b></td></tr>`;
  $("#main").innerHTML = `<h2>${th("admin.nav.analysis")}</h2>
    <div class="card"><div class="form">
      <label>${th("admin.ana.year")}<select id="ana-year">${d.years.map((y) => `<option ${y === d.year ? "selected" : ""}>${y}</option>`).join("")}</select></label>
      <label>${th("admin.ana.plan_days")}<input id="ana-days" type="number" min="1" max="60" value="${d.plan_days}" style="width:90px"></label>
      <label>${th("admin.ana.reserve")}<input id="ana-res" type="number" min="0" max="100" value="${d.reserve}" style="width:90px"></label>
      <button type="button" class="btn" id="ana-go">${th("admin.ana.calc")}</button>
      <button type="button" class="btn" id="ana-csv">${th("admin.ana.csv")}</button></div>
      <p class="hint">${th("admin.ana.hint")}</p></div>
    <div class="cols kpis">
      <div class="card kpi"><b>${tot.days}</b><span>${th("admin.ana.days", { year: d.year })}</span></div>
      <div class="card kpi"><b>${tot.orders}</b><span>${th("admin.overview.orders")}</span></div>
      <div class="card kpi"><b>${chf(tot.net)}</b><span>${th("admin.ana.net")}${prevTxt ? `<br>${prevTxt}` : ""}</span></div>
    </div>
    <div class="cols">
      <div class="card"><h3>${th("admin.ana.top")}</h3><ol class="ana-list">${d.top.map((p) => `<li>${esc(p.name)} <span class="hint">${chf(p.amount)} · ${p.qty}</span></li>`).join("")}</ol></div>
      <div class="card"><h3>${th("admin.ana.flop")}</h3><ol class="ana-list">${d.flop.map((p) => `<li>${esc(p.name)} <span class="hint">${p.qty}</span></li>`).join("")}</ol></div>
    </div>
    <div class="card"><h3>${th("admin.ana.by_day")}</h3><div class="scroll"><table class="tbl ana-tbl"><thead><tr><th>${th("admin.ana.day")}</th>
      <th class="num">${th("admin.overview.orders")}</th><th class="num">${th("admin.ana.net")}</th><th></th></tr></thead><tbody>
      ${d.days.map((x) => `<tr><td class="nowrap">${esc(fmtDate(x.day))}</td><td class="num">${x.orders}</td><td class="num">${chf(x.net)}</td>
        <td class="ana-cell">${bar(x.net, maxDay)}</td></tr>`).join("")}</tbody></table></div></div>
    ${hours.length ? `<div class="card"><h3>${th("admin.ana.by_hour")}</h3><div class="scroll"><table class="tbl ana-tbl"><thead><tr><th>${th("admin.ana.hour")}</th>
      <th class="num">${th("admin.overview.orders")}</th><th></th></tr></thead><tbody>
      ${hours.map(([h, v]) => `<tr><td>${esc(h)}:00</td><td class="num">${v.orders}</td><td class="ana-cell">${bar(v.orders, maxH)}</td></tr>`).join("")}</tbody></table></div></div>` : ""}
    <div class="card"><h3>${th("admin.ana.products")}</h3><div class="scroll"><table class="tbl"><thead><tr><th>${th("admin.ana.c_product")}</th>
      <th class="num">${th("admin.ana.c_qty", { year: d.year })}</th><th class="num">${th("admin.ana.c_per_day")}</th>
      <th class="num">${th("admin.ana.c_prev")}</th><th class="num">${th("admin.ana.amount")}</th>
      <th class="num">${th("admin.ana.c_suggest", { days: d.plan_days, reserve: d.reserve })}</th></tr></thead>
      <tbody>${d.products.map(prodRow).join("")}</tbody></table></div></div>`;
  const read = () => {
    Q.year = Number($("#ana-year").value);
    Q.days = Number($("#ana-days").value) || null;
    Q.reserve = Number($("#ana-res").value) || 0;
  };
  $("#ana-year").addEventListener("change", () => { read(); Q.days = null; RENDER.analysis(); });
  $("#ana-go").addEventListener("click", () => { read(); RENDER.analysis(); });
  $("#ana-csv").addEventListener("click", () => { read(); download("/analysis/suggest.csv?" + qs(), `festpos-einkauf-${Q.year + 1}.csv`); });
};
