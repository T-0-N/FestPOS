/* FestPOS – Verwaltung › Speichern-Balken (T28, Plan Abschnitt 4): Felder mit data-k (Schlüssel), data-type
   (str | int | bool | secret | pin | set) und data-label werden gesammelt; ändert sich etwas, erscheint unten
   «Geändert – Verwerfen · Speichern». Gespeichert wird alles zusammen mit PUT /settings; Rückfrage beim Verlassen
   der Seite (shell.setDirty). Die Seite «Kasse» hat ihren eigenen Balken (kassepage.js, mehrere Ziele).
   T78: Karten mit eigenem «Speichern» (eigene API) zeigen denselben Balken über watchForm(). */
import { $, $$, api, guard, toast } from "./core.js";
import { isDirty, rerender, setDirty } from "./shell.js";

const barHTML = () => `<div class="savebar" data-savebar hidden><span><b>${th("admin.save.unsaved")}</b>
      <small data-savebar-what></small></span>
    <span class="savebar-btns"><button type="button" class="btn" data-savebar-discard>${th("admin.save.discard")}</button>
      <button type="button" class="btn pri" data-savebar-go>${th("admin.common.save")}</button></span></div>`;

function value(el) {
  const ty = el.dataset.type;
  if (ty === "set") return $$("input:checked", el).map((x) => x.value);   // Gruppe von Häkchen -> Liste (T91)
  if (el.type === "radio") return el.checked ? el.value : null;
  if (ty === "bool") return el.checked;
  const v = el.value.trim();
  if (ty === "int") return Number(v || 0);
  return v;
}
function collect(root) {
  const out = {};
  $$("[data-k]", root).forEach((el) => {
    const v = value(el);
    if (el.type === "radio") { if (v !== null) out[el.dataset.k] = v; return; }
    out[el.dataset.k] = v;
  });
  return out;
}

// root: Element mit den Feldern; onSaved(body): nach dem Speichern (z.B. Seite neu zeichnen)
export function attachSaveBar(root, { onSaved, okMsg } = {}) {
  let base = collect(root);
  root.insertAdjacentHTML("beforeend", barHTML());
  const bar = $("[data-savebar]", root);
  const changed = () => {
    const now = collect(root);
    return Object.keys(now).filter((k) => {
      const el = $(`[data-k="${k}"]`, root);
      if (el && ["secret", "pin"].includes(el.dataset.type)) return now[k] !== "";      // geheim: nur wenn eingetippt
      return JSON.stringify(now[k]) !== JSON.stringify(base[k]);
    });
  };
  const sync = () => {
    const keys = changed();
    $$("[data-k]", root).forEach((el) => el.closest("label")?.classList.toggle("k-changed", keys.includes(el.dataset.k)));
    bar.hidden = !keys.length;
    $("[data-savebar-what]", root).textContent = [...new Set(keys.map((k) => $(`[data-k="${k}"]`, root)?.dataset.label)
      .filter(Boolean))].map((l) => t(l)).join(", ");
    setDirty(keys.length > 0);
  };
  root.addEventListener("input", sync);
  root.addEventListener("change", sync);
  $("[data-savebar-discard]", root).addEventListener("click", () => { setDirty(false); onSaved?.(null); });
  $("[data-savebar-go]", root).addEventListener("click", async () => {
    const now = collect(root), body = {};
    for (const k of changed()) {
      const el = $(`[data-k="${k}"]`, root);
      if (el?.dataset.type === "pin" && !/^\d{4,8}$/.test(now[k])) { toast(t("admin.pin.digits"), true); el.focus(); return; }
      body[k] = now[k];
    }
    if (!Object.keys(body).length) return;
    if (!await guard(() => api("PUT", "/settings", body), okMsg || t("admin.common.saved"))) return;
    base = collect(root);
    setDirty(false);
    onSaved?.(body);
  });
  return { sync };
}

// ---------------------------------------------------------------- T78: Karten mit eigenem «Speichern»-Knopf
// Ist ein Feld anders als beim Zeichnen, erscheint unten «Geändert – Verwerfen · Speichern» (der eigene Knopf weicht
// solange); «Speichern» löst den Knopf der Karte aus, «Verwerfen» stellt die Felder zurück. Felder in [data-nowatch]
// (speichern sofort) zählen nicht. Gespeichert wird weiter von der Karte selbst; nach dem Erfolg ruft sie saved() auf
// (vor dem Neuzeichnen): gespeichert gilt, was beim Absenden in den Feldern stand – was danach noch geändert wurde,
// bleibt geändert. Schreibt die Karte nach dem Speichern selbst Felder um (Geheimnis leeren), nennt sie diese:
// saved(["pin"]) – für sie gilt der jetzige Stand. Schlägt das Speichern fehl, bleibt die Karte geändert. Zeichnet
// das Speichern einer anderen Karte die Seite neu, bleiben die Eingaben hier stehen (Übernahme über die id der Karte
// bzw. opts.key).
const SKIP = new Set(["file", "button", "submit", "reset", "hidden", "image"]);
const LIVE = new Map();                                 // key → letzter Wächter dieser Karte
const SENT = new WeakMap();                             // Ereignis (submit/Klick) → damals gesendeter Stand
const isBox = (el) => el.type === "checkbox" || el.type === "radio";
const val = (el) => (isBox(el) ? el.checked : el.value);
function dflt(el) {
  if (isBox(el)) return el.defaultChecked;
  if (el.tagName === "SELECT") return ([...el.options].find((o) => o.defaultSelected) || el.options[0])?.value ?? "";
  return el.defaultValue;
}
const put = (el, v) => { if (isBox(el)) el.checked = v; else el.value = v; };
// erst alle Werte setzen, dann melden: ein «change» kann die Karte neu zeichnen (z.B. Gateway), die übrigen Felder wären
// dann schon ersetzt. Gemeldet wird nur, was noch da ist – abhängige Anzeige (Felder ein-/ausblenden) nachführen
const notify = (els) => els.forEach((el) => { if (el.isConnected) el.dispatchEvent(new Event("change", { bubbles: true })); });
// Felder mit einem Schlüssel, der ein Neuzeichnen übersteht (Name, id oder Beschriftung; gleiche zählen hoch)
function keyed(root) {
  const seen = {}, out = new Map();
  for (const el of $$("input, select, textarea", root)) {
    if (SKIP.has(el.type) || el.closest("[data-nowatch], [data-savebar]")) continue;
    const k = (el.name || el.id || el.getAttribute("aria-label") || el.className || el.tagName) + (el.type === "radio" ? `=${el.value}` : "");
    seen[k] = (seen[k] || 0) + 1;
    out.set(seen[k] > 1 ? `${k}#${seen[k]}` : k, el);
  }
  return out;
}
const snapshot = (root) => new Map([...keyed(root)].map(([k, el]) => [k, val(el)]));
function labelOf(el) {
  const l = el.closest("label");
  const own = l ? [...l.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(" ")
    .replace(/\s+/g, " ").replace(/[\s*:]+$/, "").trim() : "";
  return el.getAttribute("aria-label") || own || l?.querySelector(".sw-txt")?.textContent.trim() || el.placeholder || "";
}

// root: Karte oder Formular mit den Feldern; btn: dessen «Speichern»-Knopf (oder eine Funktion, die ihn liefert –
// für Karten, die sich selbst neu zeichnen); opts.key: Schlüssel, falls root keine id hat; opts.after: Balken nach
// root statt darin; opts.discard: statt die Felder zurückzustellen (z.B. Karte neu laden); opts.carry(alt, neu): beim
// Neuzeichnen den Inhalt der alten Karte selbst übernehmen (Listen mit Zeilen)
export function watchForm(root, btn, opts = {}) {
  const own = typeof btn === "function" ? btn : () => btn;
  if (!root || !own()) return null;
  const key = opts.key || root.id || null, owner = {};
  let base = snapshot(root);
  const me = { root, owner, sent: null, edits: null, took: false };   // took: Eingaben einer früheren Karte übernommen
  const tmp = document.createElement("div");
  tmp.innerHTML = barHTML();
  const box = tmp.firstElementChild;
  if (opts.after || root.matches(".form")) root.after(box); else root.append(box);   // nicht mitten in eine Zeile Felder
  const diff = () => {
    const now = keyed(root), out = [];
    for (const [k, el] of now) if (val(el) !== (base.has(k) ? base.get(k) : dflt(el))) out.push([k, el]);
    const gone = [...base].some(([k, v]) => !now.has(k) && v !== "" && v !== false);   // z.B. Zeile entfernt
    return { now, out, gone };
  };
  me.edits = () => diff().out.map(([k, el]) => [k, val(el)]);
  const sync = () => {
    if (!root.isConnected) return;
    const { now, out, gone } = diff(), on = gone || out.length > 0, hit = new Set(out.map(([, el]) => el));
    now.forEach((el) => el.closest("label")?.classList.toggle("k-changed", hit.has(el)));
    box.hidden = !on;
    own()?.classList.toggle("sb-hide", on);
    const names = [...new Set(out.map(([, el]) => labelOf(el)).filter(Boolean))];
    $("[data-savebar-what]", box).textContent = names.slice(0, 3).join(", ") + (names.length > 3 ? ", …" : "");
    setDirty(on, owner, root);
  };
  root.addEventListener("input", sync);
  root.addEventListener("change", sync);
  // abgesendet: diesen Stand merken – nach dem Erfolg gilt er als gespeichert (saved). Pro Anfrage (am Ereignis),
  // damit ein zweites Speichern, bevor das erste fertig ist, dessen Stand nicht als gespeichert ausgibt
  const mark = (e) => { me.sent = snapshot(root); if (e) SENT.set(e, me.sent); };
  root.addEventListener("submit", mark, true);
  root.addEventListener("click", (e) => { if (e.target.closest("button") === own()) mark(e); });
  $("[data-savebar-go]", box).addEventListener("click", () => {
    const b = own();
    if (b?.form && b.type === "submit") b.form.requestSubmit(b); else b?.click();
  });
  $("[data-savebar-discard]", box).addEventListener("click", () => {
    const { out, gone } = diff();
    if (gone || opts.discard) { setDirty(false, owner); (opts.discard || rerender)(); return; }
    out.forEach(([k, el]) => put(el, base.has(k) ? base.get(k) : dflt(el)));
    notify(out.map(([, el]) => el));
    sync();
  });
  // Übernahme: dieselbe Karte war eben noch da, geändert und nicht gespeichert
  const prev = key && LIVE.get(key);
  if (key) LIVE.set(key, me);
  // hatte schon die vorige Karte Eingaben übernommen (inzwischen evtl. zurückgesetzt), gilt das auch für diese: ein noch
  // laufendes Speichern landet dann hier (saved), auch nach mehrmaligem Neuzeichnen
  if (prev && !prev.root.isConnected && prev.took) me.took = true;
  if (prev && !prev.root.isConnected && isDirty(prev.owner)) {
    setDirty(false, prev.owner);
    me.took = true;
    // Karten mit Zeilen (hinzufügen/entfernen) übernehmen zuerst ihre Zeilen, wie sie dastanden (opts.carry) – die
    // Felder einzeln zuzuordnen geht nicht, wenn Zeilen dazukommen, wegfallen oder umbenannt werden
    const edits = opts.carry ? [] : prev.edits();
    opts.carry?.(prev.root, root);
    const now = keyed(root);
    const set = edits.map(([k, v]) => now.get(k) && val(now.get(k)) !== v && [now.get(k), v]).filter(Boolean);
    set.forEach(([el, v]) => put(el, v));
    notify(set.map(([el]) => el));
    const det = root.closest("details");                // zugeklappte Karte: die Änderung soll sichtbar bleiben
    if (det) det.open = true;
  }
  sync();
  me.api = {
    sync,
    // speichert ein anderer Knopf mit (z.B. «Suchen» speichert zuerst): den Stand für dieses Ereignis merken
    mark,
    // own: Felder, die der Aufrufer nach dem Speichern selbst umschreibt (gilt der Stand jetzt); ev: das Ereignis, das
    // gespeichert hat (submit oder Klick) – dann gilt genau der damals gesendete Stand. snap: nur intern (Weiterleitung)
    saved(own = [], ev = null, snap = null) {
      const sent = snap || (ev && SENT.get(ev)) || me.sent;
      const live = key && !root.isConnected && LIVE.get(key);
      // inzwischen neu gezeichnet und die Eingaben übernommen: die Karte, die jetzt da ist, übernimmt den gesendeten Stand
      // – auch wenn dort inzwischen wieder der alte Wert steht (ohne Übernahme zeigt sie den Stand vom Server – dann nichts
      // als geändert melden, was niemand eingetippt hat)
      if (live && live !== me && live.root.isConnected && (live.took || isDirty(live.owner))) {
        if (me.sent === sent) me.sent = null;
        return live.api.saved(own, null, sent || snapshot(root));
      }
      const now = snapshot(root), mine = (k) => own.some((n) => k === n || k.startsWith(`${n}=`) || k.startsWith(`${n}#`));
      base = new Map(sent || now);
      for (const k of new Set([...base.keys(), ...now.keys()])) {
        if (!mine(k)) continue;
        if (now.has(k)) base.set(k, now.get(k)); else base.delete(k);
      }
      if (me.sent === sent) me.sent = null;               // ein späteres Speichern läuft noch: dessen Stand bleibt
      sync();
    },
  };
  return me.api;
}
