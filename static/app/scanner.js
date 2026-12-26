/* FestPOS – Bestell-App › QR-Scanner (BarcodeDetector, sonst jsQR aus vendor/). */
"use strict";

// ------------------------------------------------------------------ QR-Scanner
let scan = null;
function parseTableCode(raw) {
  const s = String(raw || "").trim();
  let m = s.match(/^(?:table|tisch)\s*[:=]\s*(.+)$/i);
  if (m) return m[1].trim();
  // auch der QR-Code der Gäste (QR-Bestellung am Tisch: …/?t=7&s=…) – ein Code pro Tisch für Gäste und Personal
  try { const u = new URL(s); const v = u.searchParams.get("table") || u.searchParams.get("tisch") || u.searchParams.get("t"); if (v) return v.trim(); } catch { /* keine URL */ }
  m = s.match(/[?&](?:table|tisch|t)=([^&]+)/i);
  if (m) return decodeURIComponent(m[1]).trim();
  if (/^[\w ./-]{1,20}$/.test(s)) return s;                 // reine Tischnummer
  return null;
}

// T67: Strichcodes der Produkte (EAN-13, EAN-8, UPC). Nur mit der Erkennung von Chrome (BarcodeDetector) – jsQR liest
// nur QR-Codes; ohne BarcodeDetector erscheint der Knopf nicht.
const EAN_FORMATS = ["ean_13", "ean_8", "upc_a", "upc_e"];
const eanOn = () => "BarcodeDetector" in window && products().some((p) => p.ean);

async function startScan(mode = "qr") {
  if (scan) return;                                // Doppeltipp: kein zweiter Scanner, keine zweite Kamera
  if (!navigator.mediaDevices?.getUserMedia) {
    toast(t(location.protocol === "https:" ? "app.scan.no_camera" : "app.scan.needs_https"), true);
    return;
  }
  const ean = mode === "ean", ticket = mode === "ticket";    // ticket: Einlass (T69), Kamera bleibt offen
  let formats = ["qr_code"];
  if (ean) {
    try { formats = (await BarcodeDetector.getSupportedFormats()).filter((f) => EAN_FORMATS.includes(f)); } catch { formats = []; }
    if (!formats.length) { toast(t("app.ean.unsupported"), true); return; }
    if (scan) return;
  }
  const el = document.createElement("div");
  el.className = ean ? "scan ean" : "scan";
  el.innerHTML = `<video playsinline muted></video><div class="frame"></div>${ean || ticket ? `<div class="ean-res" id="ean-res" hidden></div>` : ""}
    <div class="msg">${ean ? th("app.ean.hint") : ticket ? th("app.tk.chk_hint") : th("app.scan.hint", { word: W().one })}</div>
    <div class="zoom">${[1, 2, 3, 4].map((z) => `<button data-act="zoom" data-z="${z}">${z}×</button>`).join("")}</div>
    <div class="ctl"><button class="alt" data-act="torch" aria-pressed="false">${th("app.scan.light")}</button>
    ${ean || ticket ? `<button class="go" data-act="scan-stop" id="ean-done">${th(ticket ? "app.tk.chk_done" : "app.ean.done", { count: 0 })}</button>`
      : `<button class="alt" data-act="scan-stop">${th("app.common.cancel")}</button>`}</div>`;
  document.body.appendChild(el);
  history.pushState({ view: S.view, overlay: "scan" }, "");
  const me = scan = { el, stream: null, stop: false, torch: false, zoom: 1, digital: 1, ean, ticket, n: 0, last: "", lastAt: 0 };   // sofort: «Zurück» schliesst
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" }, width: { ideal: 1920 }, height: { ideal: 1080 } }, audio: false });
  } catch (e) {
    if (scan === me) { stopScan(); history.back(); }
    toast(t(e.name === "NotAllowedError" ? "app.scan.denied" : "app.scan.no_camera"), true);
    return;
  }
  if (scan !== me || me.stop) { stream.getTracks().forEach((x) => x.stop()); return; }   // inzwischen abgebrochen
  me.stream = stream;
  const video = $("video", el);
  video.srcObject = stream;
  await video.play().catch(() => {});
  await setZoom(store.get("scanZoom", 2));                    // QR in der Tischmitte: standardmässig 2× zoomen

  let detect;
  if ("BarcodeDetector" in window) {
    try {
      const supported = await BarcodeDetector.getSupportedFormats();
      if (formats.every((f) => supported.includes(f))) {
        const bd = new BarcodeDetector({ formats });
        const c = document.createElement("canvas"), ctx = c.getContext("2d");
        detect = async () => {
          if (scan.digital <= 1) return (await bd.detect(video))[0]?.rawValue;
          const w = video.videoWidth, h = video.videoHeight;          // Digitalzoom: nur die Bildmitte prüfen
          if (!w) return null;
          const cw = w / scan.digital, ch = h / scan.digital, k = Math.min(2, 1280 / cw);   // vergrössert prüfen
          c.width = cw * k; c.height = ch * k;
          ctx.drawImage(video, (w - cw) / 2, (h - ch) / 2, cw, ch, 0, 0, cw * k, ch * k);
          return (await bd.detect(c))[0]?.rawValue;
        };
      }
    } catch { /* Fallback unten */ }
  }
  if (!detect && ean) { stopScan(); history.back(); toast(t("app.ean.unsupported"), true); return; }
  if (!detect) {                                              // Fallback: jsQR (lokal, kein Internet nötig)
    try { await loadScript("/vendor/jsQR.js"); } catch { /* unten gemeldet */ }
    if (scan !== me || me.stop) return;                      // inzwischen geschlossen (oder ein neuer Scanner offen)
    if (typeof window.jsQR !== "function") {                 // R14: offline nicht im Cache – nicht stumm offen bleiben
      stopScan(); history.back(); toast(t("app.scan.no_reader"), true); return;
    }
    const c = document.createElement("canvas"), ctx = c.getContext("2d", { willReadFrequently: true });
    detect = async () => {
      const w = video.videoWidth, h = video.videoHeight;
      if (!w) return null;
      const src = Math.min(w, h) / scan.digital, sx = (w - src) / 2, sy = (h - src) / 2;
      const s = scan.digital > 1 ? 720 : Math.min(src, 720);    // Ausschnitt vergrössert prüfen
      c.width = c.height = s;
      ctx.drawImage(video, sx, sy, src, src, 0, 0, s, s);
      return window.jsQR(ctx.getImageData(0, 0, s, s).data, s, s, { inversionAttempts: "dontInvert" })?.data;
    };
  }
  const loop = async () => {
    if (!scan || scan.stop) return;
    try {
      const raw = await detect();
      if (scan !== me || me.stop) return;                    // während des Erkennens geschlossen: nichts mehr tun
      if (me.ticket) {
        if (raw && !me.busy) tkCheckHit(me, raw);
      } else if (raw && me.ean) {
        if (eanHit(me, raw) === "close") return;
      } else if (raw && scanFor) {                           // F1: Gutschein statt Tisch
        if (scanFor(raw)) { buzz(60); scanFor = null; stopScan(); history.back(); return; }
        $(".msg", el).textContent = t("app.voucher.not_voucher");
      } else if (raw) {
        const code = parseTableCode(raw);
        if (code) { buzz(60); stopScan(); history.back(); setTimeout(() => setTable(code), 50); return; }
        $(".msg", el).textContent = t("app.scan.not_table", { word: W().one });
      }
    } catch { /* nächstes Bild */ }
    setTimeout(loop, 120);
  };
  loop();
}
// Strichcode erkannt: Produkt in die Bestellung, Kamera bleibt offen. Mit Optionen, Lieferzeit oder Gewicht schliesst
// der Scanner und das Blatt des Produkts öffnet sich. Derselbe Code zählt erst nach 1,5 Sekunden wieder.
function eanCandidates(raw) {
  const c = String(raw || "").replace(/\D/g, "");
  return [c, c.length === 12 ? `0${c}` : null, c.length === 13 && c[0] === "0" ? c.slice(1) : null].filter(Boolean);
}
function eanHit(me, raw) {
  const now = Date.now();
  if (raw === me.last && now - me.lastAt < 1500) return "same";
  me.last = raw; me.lastAt = now;
  const codes = eanCandidates(raw);
  const list = products();                               // genau dieser Code zuerst, dann UPC-A/EAN-13 mit führender 0
  const p = codes.map((c) => list.find((x) => x.ean === c)).find(Boolean);
  const res = $("#ean-res", me.el);
  if (!p) {
    buzz([40, 60, 40]);
    res.className = "ean-res bad"; res.hidden = false;
    res.innerHTML = `<b>✕ ${th("app.ean.unknown")}</b><span>${th("app.ean.unknown_hint", { code: codes[0] || raw })}</span>`;
    return "unknown";
  }
  buzz(60);
  if (p.by_weight || needsOpts(p) || needsWhen(p)) {
    stopScan(); history.back();
    setTimeout(() => (p.by_weight ? openWeight(p.id) : openOpts(p.id)), 50);
    return "close";
  }
  const qtyOf = () => Object.values(S.cart).filter((l) => l.pid === p.id).reduce((a, l) => a + l.q, 0);
  const before = qtyOf();
  changeQty(p.id, +1);
  const n = qtyOf();
  if (n <= before) { res.hidden = true; return "refused"; }     // Bestand oder Höchstmenge: nichts dazugekommen
  me.n += 1;
  res.className = "ean-res ok"; res.hidden = false;
  res.innerHTML = `<b>✓ ${esc(p.name)}</b><span>${th("app.ean.added", { count: n })}</span>`;
  $("#ean-done", me.el).textContent = t("app.ean.done", { count: me.n });
  return "added";
}
let scanFor = null;                                   // gesetzt: der Scanner sucht etwas anderes (Gutschein, F1)
function stopScan() {
  scanFor = null;
  if (!scan) return;
  scan.stop = true;
  scan.stream?.getTracks().forEach((x) => x.stop());
  scan.el.remove();
  scan = null;
}
// Zoom: Kamera-Zoom des Handys, wenn vorhanden (scharf), sonst Digitalzoom (Bildmitte vergrössern)
async function setZoom(z) {
  if (!scan?.stream) return;                       // Kamera noch nicht freigegeben
  const track = scan.stream.getVideoTracks()[0];
  const cap = track.getCapabilities ? track.getCapabilities() : {};
  scan.zoom = z;
  scan.digital = z;
  if (cap.zoom) {
    try {
      const v = Math.max(cap.zoom.min || 1, Math.min(cap.zoom.max || z, z));
      await track.applyConstraints({ advanced: [{ zoom: v }] });
      scan.digital = z / v;                                      // Rest (falls Kamera weniger kann) digital
    } catch { /* digital */ }
  }
  const video = $("video", scan.el);
  if (video) video.style.transform = scan.digital > 1 ? `scale(${scan.digital})` : "";
  scan.el.querySelectorAll('[data-act="zoom"]').forEach((b) => b.setAttribute("aria-pressed", +b.dataset.z === z));
  store.set("scanZoom", z);
}
async function toggleTorch(btn) {
  if (!scan?.stream) return;
  const track = scan.stream.getVideoTracks()[0];
  try {
    scan.torch = !scan.torch;
    await track.applyConstraints({ advanced: [{ torch: scan.torch }] });
    btn.setAttribute("aria-pressed", scan.torch);
  } catch { toast(t("app.scan.no_light")); }
}
// Ein Laden pro Datei: ein zweiter Aufruf wartet auf dasselbe Laden (R14: vorher «fertig», bevor das Skript da war);
// scheitert es, wird das Skript entfernt, damit ein späterer Versuch es nochmals holt
const SCRIPTS = {};
function loadScript(src) {
  if (!SCRIPTS[src]) {
    SCRIPTS[src] = new Promise((ok, fail) => {
      const s = document.createElement("script"); s.src = src; s.onload = ok;
      s.onerror = () => { s.remove(); delete SCRIPTS[src]; fail(new Error(src)); };
      document.head.appendChild(s);
    });
  }
  return SCRIPTS[src];
}
