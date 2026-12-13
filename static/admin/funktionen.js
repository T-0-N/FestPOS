/* FestPOS – Verwaltung › Gerätefunktionen (T80, Server: app/funktionen.py): was ein Handheld kann – Bestellen am
   Tisch, an der Theke oder nicht, Ticketkasse, Ticketkontrolle, Gästeanzeige, Mitteilungen senden. In der Geräteliste
   als Marken mit «ändern» (Fenster); Kasse › Theke, Gästeanzeige und Ticketing zeigen, wer die Funktion hat. */
import { $, $$, api, can, esc, guard, toast } from "./core.js";
import { editDialog } from "./dlg.js";

export let FN = null;                                   // GET /devices/functions; { failed: true }: Laden misslungen
// Laden ohne FN zu setzen – die Seite übernimmt den Stand erst, wenn ihr Ladevorgang noch der neuste ist (setFn)
export const loadFn = () => api("GET", "/devices/functions").catch(() => ({ failed: true }));
export function setFn(fn) { FN = fn; }
export const fnFailed = () => `<p class="err">${th("admin.fn.load_failed")}</p>`;

// Funktionen eines Geräts, die gerade wirken (Ticketing aus: keine Ticket-Marken; mit persönlicher Anmeldung
// entscheidet bei Mitteilungen die Rolle)
export function fnNames(f, fn = FN) {
  if (!f) return [];
  const out = [];
  if (f.order === "table") out.push("admin.fn.table");
  if (f.order === "counter") out.push("admin.fn.counter");
  if (fn?.tickets && f.ticket_sell) out.push("admin.fn.ticket_sell");
  if (fn?.tickets && f.ticket_check) out.push("admin.fn.ticket_check");
  if (f.guest) out.push("admin.fn.guest");
  if (!fn?.staff_login && f.messages) out.push("admin.fn.messages");
  return out;
}
export const chips = (keys) => (keys.length ? keys.map((k) => `<span class="fn-chip">${th(k)}</span>`).join("")
  : `<span class="fn-chip none">${th("admin.fn.none")}</span>`);

// Zelle in der Geräteliste: Marken und «ändern» (nur Geräte mit Zertifikat – die Funktionen hängen an der Geräte-ID;
// ändern nur mit Recht «admin», wie die Einstellungen zu Tickets, Theke und Gästeanzeige)
export function fnCell(x) {
  const f = x.dev && FN?.devices?.[x.dev];
  if (!f || x.role === "status") return `<td class="d-fn none">–</td>`;
  const edit = can("admin") ? `<button type="button" class="linklike fn-edit" data-fn="${esc(x.dev)}"
    aria-label="${esc(t("admin.fn.edit_aria", { name: x.name }))}">${th("admin.fn.edit")}</button>` : "";
  return `<td class="d-fn"><div class="fn-chips">${chips(fnNames(f))}${edit}</div></td>`;
}

// Wer hat diese Funktion? (für Kasse › Theke, Gästeanzeige, Ticketing) – Marken mit Link zur Geräteliste
export function whoHTML(label, list) {
  const names = list.map((d) => d.name).sort((a, b) => a.localeCompare(b, I18n.locale, { numeric: true }));
  return `<div class="fn-who"><b>${th(label)}</b><br>${names.length ? names.map((n) => `<span class="fn-chip">${esc(n)}</span>`).join("")
    : `<span class="fn-chip none">${th("admin.fn.none")}</span>`}</div>`;
}
export const whereHint = () => `<p class="hint">${th("admin.fn.where")} <a href="#devices/list" data-page="devices/list">${th("admin.fn.where_link")}</a></p>`;

const row = (k, on, label, sub, off = false) => `<div class="fn-row${off ? " off" : ""}"><b>${th(label)}</b>
  <label class="sw"><input type="checkbox" name="${k}" ${on ? "checked" : ""} ${off ? "disabled" : ""}><i aria-hidden="true"></i>
    <span class="sr">${th(label)}</span></label><small>${sub}</small></div>`;

// Fenster «Funktionen – <Name>»; onDone nach dem Speichern (Liste neu zeichnen)
export function openFn(id, onDone) {
  const f = FN?.devices?.[id];
  if (!f) return;
  const radio = (v, label) => `<label class="check"><input type="radio" name="order" value="${v}" ${f.order === v ? "checked" : ""}> ${th(label)}</label>`;
  const tkOff = !FN.tickets;
  editDialog({
    title: esc(t("admin.fn.title", { name: f.name })),
    body: `<p class="hint" style="margin-top:0">${th("admin.fn.dlg_hint")}</p>
      <div class="fn-mode"><b>${th("admin.fn.order")}</b>
        ${radio("table", "admin.fn.order_table")}${radio("counter", "admin.fn.order_counter")}${radio("none", "admin.fn.order_none")}</div>
      <div class="fn-list">
        ${row("ticket_sell", f.ticket_sell, "admin.fn.ticket_sell", th(tkOff ? "admin.fn.tickets_off" : "admin.fn.ticket_sell_sub"), tkOff)}
        ${row("ticket_check", f.ticket_check, "admin.fn.ticket_check",
          th(tkOff ? "admin.fn.tickets_off" : FN.qr ? "admin.fn.ticket_check_sub" : "admin.fn.ticket_check_qr"), tkOff)}
        ${row("guest", f.guest, "admin.fn.guest", th("admin.fn.guest_sub"))}
        ${row("messages", f.messages, "admin.fn.messages_send", th(FN.staff_login ? "admin.fn.messages_roles" : "admin.fn.messages_sub"), FN.staff_login)}
      </div>`,
    onOpen: (dlg) => {
      dlg.classList.add("fn-dlg");
      // «Nicht bestellen» nur mit Ticketkasse oder -kontrolle; Gästeanzeige nur mit Bestellen
      const sync = () => {
        const form = $("form", dlg), none = $('[value="none"]', form), guest = form.guest;
        const tk = !tkOff && (form.ticket_sell.checked || form.ticket_check.checked);
        none.disabled = !tk;
        if (!tk && none.checked) $('[value="table"]', form).checked = true;
        guest.disabled = none.checked;
        if (none.checked) guest.checked = false;
        guest.closest(".fn-row").classList.toggle("off", guest.disabled);
      };
      $$("input", dlg).forEach((el) => el.addEventListener("change", sync));
      sync();
    },
    onSave: async (form) => {
      const body = { order: $('[name="order"]:checked', form)?.value || "table", ticket_sell: form.ticket_sell.checked,
        ticket_check: form.ticket_check.checked, guest: form.guest.checked, messages: form.messages.checked };
      const res = await guard(() => api("PUT", `/devices/functions/${encodeURIComponent(id)}`, body));
      if (!res) return false;
      FN = res;
      toast(t("admin.fn.saved", { name: f.name }));
      onDone?.();
      return true;
    },
  });
}
