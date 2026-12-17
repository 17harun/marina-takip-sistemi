"use strict";
/* Marina Takip Sistemi arayüzü. Sunucu: backend/liman_api/app.py
   Ekranlar: #/giris, #/ (ana sayfa), #/kamera/<id>, #/sorular, #/etiketler, #/yonetim, #/bildirimler */

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const DIR = {entry: "Giriş", exit: "Çıkış"};
const STATUS = {soru: "Doğrulama bekliyor", dogrulandi: "Doğrulandı", otomatik: "Sistem saydı", arac_degil: "Araç değil · sayılmadı", elle: "Elle eklendi", sayim_disi: "Sayımdan çıkarıldı"};
const PALETTE = ["#22A6DD", "#F2994A", "#9B7BEA", "#3FC28A", "#EF5B6A", "#E9C46A", "#4DD4E3", "#A3B1BF"];
const TYPE_SURE = 0.5;   // canlı izlemede tür güveni bunun altındaysa tür "?" ile gösterilir
const pctOf = v => v == null ? "–" : `%${Math.round(v * 100)}`;
// Tür modelinin geçişe yazdığı öneri (system_type). Geçerli tür kullanıcı doğrulayınca kesinleşir.
// Şeritte işaret türün rengiyle dolu: doğrulanan, elle eklenen ve otomatik sayılan (türü belliyse) geçişler.
const typeKnown = p => !!p.type && p.type !== "bilinmiyor";
const hasSuggestion = p => p.system_type_conf != null && !!p.system_type && p.system_type !== "bilinmiyor";
// Öneri puanı yerine doğruluk oranı: o güven dilimindeki önerilerin sahada (kullanıcı kontrolünde) doğru çıkma oranı.
// Yalnızca saha verisi (son 30 gün, kullanıcı kontrolleri); dilimde yeterli kontrol yoksa (CAL_MIN) "–".
const CAL_MIN = 20;
let TYPE_CAL = {bands: [], at: 0};
async function loadTypeCal(force = false) {
  if (!force && Date.now() - TYPE_CAL.at < 300000) return;
  try { const a = await GET("/api/dogruluk?baslangic=2000-01-01T00:00:00"); TYPE_CAL = {bands: a.type_calibration || [], at: Date.now()}; }
  catch { /* oturum yoksa ya da sunucu yanıt vermezse eski değer kalır */ }
}
function accOf(conf) {
  if (conf == null) return null;
  const b = TYPE_CAL.bands.find(x => conf >= x.lo);
  return b && b.checked >= CAL_MIN ? {rate: b.correct / b.checked, n: b.checked} : null;
}
const accTxt = conf => { const a = accOf(conf); return a ? `doğruluk ${pctOf(a.rate)}` : "doğruluk –"; };
const accTip = conf => { const a = accOf(conf); return !a ? `Bu güvendeki öneriler için yeterli kontrol yok (en az ${CAL_MIN})`
  : `Bu güvendeki önerilerin son ${saklamaGun()} gündeki ${a.n} kontrolünde ${pctOf(a.rate)}'i doğru çıktı`; };

let ME = null, CLASSES = [], CAMS = [], VIEW = null;
const color = name => { const c = CLASSES.find(x => x.name === name && x.kind === "arac"); return c ? c.color : "var(--color-icon)"; };
const title = name => name === "bilinmiyor" || !name ? "Belirlenmedi" : (CLASSES.find(x => x.name === name) || {}).title || name;
// Yetki: sunucunun /api/ben ile verdiği, kullanıcıya tek tek verilmiş izinler (security.PERM_INFO). Ör. can("dogrulama")
const can = perm => !!ME && (ME.izinler || []).includes(perm);
const canAny = perms => perms.some(can);
const hms = ts => ts.slice(11, 19);
const pad2 = n => String(n).padStart(2, "0");
// Kayıt saatleri kameranın yerel saatidir; toISOString (UTC) kullanılmaz.
const isoLocal = ms => { const d = new Date(ms); return `${d.getFullYear()}-${pad2(d.getMonth()+1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}:${pad2(d.getSeconds())}`; };

// Sunucu işlem zamanlarını (oturum, denetim) UTC tutar; ekranda yerel saat gösterilir.
const localTime = iso => new Date(iso).toLocaleString("tr-TR", {dateStyle: "short", timeStyle: "medium"});

// Ekranda Türkçe tarih biçimi: 11.10.2026 11:51:25
const fmtDT = ts => { const [d, t = ""] = ts.split("T"); const [y, m, dd] = d.split("-"); return `${dd}.${m}.${y} ${t.slice(0, 8)}`.trim(); };
const fmtDay = d => { const [y, m, dd] = d.split("-"); return `${dd}.${m}.${y}`; };
// Güven: kullanıcının doğruladığı kayıt kesindir; değilse sistemin kendi eminliği gösterilir.
const confLevel = p => p.certain ? "Kesin" : p.confidence == null ? "–" : p.confidence >= 0.7 ? "Yüksek" : p.confidence >= 0.5 ? "Orta" : "Düşük";
const camName = id => (CAMS.find(c => c.id === id) || {}).name || id;
const copyLine = l => l.map(p => [...p]);
function askReason(p) {
  if (p.status === "otomatik")
    return `Otomatik sayım: sistem emin olduğu için sormadı${p.type && p.type !== "bilinmiyor" ? ` (${title(p.type)}${p.system_type === p.type ? ", " + accTxt(p.system_type_conf) : ""})` : ""}. Doğruysa Enter ile onaylayın, değilse doğrusunu seçin.`;
  if (p.status !== "soru") return "";
  if ((!p.type || p.type === "bilinmiyor") && hasSuggestion(p))
    return `Sistemin tür önerisi: ${title(p.system_type)} (${accTxt(p.system_type_conf)}). Doğruysa Enter ile onaylayın, değilse doğru türü seçin.`;
  if (!p.type || p.type === "bilinmiyor") return "Sistem tekneyi gördü ama türünü belirleyemedi. Türünü seçin.";
  if (p.stitched) return "İz iki parçadan birleştirildi; doğru tekne mi kontrol edin.";
  if (p.confidence == null || p.confidence < 0.6) return "Sistem bu kayıttan emin değil.";
  return "Rastgele kontrol: sistemin doğruluğunu ölçmek için seçildi.";
}
// Giriş yönünü düz Türkçe anlatır (çizgilerin konumundan).
function dirWords(lines) {
  const mid = s => [(s[0][0] + s[1][0]) / 2, (s[0][1] + s[1][1]) / 2];
  const [p, q] = lines.order === "AB" ? [mid(lines.a), mid(lines.b)] : [mid(lines.b), mid(lines.a)];
  const dx = q[0] - p[0], dy = q[1] - p[1];
  if (Math.abs(dx) >= Math.abs(dy)) return dx < 0 ? "sağdan sola" : "soldan sağa";
  return dy < 0 ? "görüntüde aşağıdan yukarı" : "görüntüde yukarıdan aşağı";
}
// A/B çizgileri ve giriş oku (SVG). editing: tutamaçlar ve sürükleme alanları da çizilir.
function linesSvg(lines, editing) {
  const L = (seg, name, col) => `
    <line x1="${seg[0][0]}" y1="${seg[0][1]}" x2="${seg[1][0]}" y2="${seg[1][1]}" stroke="${col}" stroke-width="${editing ? 6 : 5}"/>
    ${editing ? `<line class="seg-hit" data-l="${name}" x1="${seg[0][0]}" y1="${seg[0][1]}" x2="${seg[1][0]}" y2="${seg[1][1]}" stroke="transparent" stroke-width="44"/>
      <circle class="h" data-l="${name}" data-i="0" cx="${seg[0][0]}" cy="${seg[0][1]}" r="18" fill="${col}" stroke="#fff" stroke-width="4"/>
      <circle class="h" data-l="${name}" data-i="1" cx="${seg[1][0]}" cy="${seg[1][1]}" r="18" fill="${col}" stroke="#fff" stroke-width="4"/>` : ""}
    <text x="${seg[0][0] + 20}" y="${seg[0][1] - 18}" font-size="38" font-weight="700" fill="${col}" stroke="#0b1620" stroke-width="1.2">${name.toUpperCase()}</text>`;
  const mid = s => [(s[0][0] + s[1][0]) / 2, (s[0][1] + s[1][1]) / 2];
  const [p, q] = lines.order === "AB" ? [mid(lines.a), mid(lines.b)] : [mid(lines.b), mid(lines.a)];
  const ang = Math.atan2(q[1] - p[1], q[0] - p[0]), len = Math.hypot(q[0] - p[0], q[1] - p[1]);
  const s0 = [p[0] + Math.cos(ang) * len * .25, p[1] + Math.sin(ang) * len * .25], s1 = [p[0] + Math.cos(ang) * len * .75, p[1] + Math.sin(ang) * len * .75];
  const head = a => `${s1[0] + Math.cos(ang + a) * 28},${s1[1] + Math.sin(ang + a) * 28}`;
  const arrow = `<line x1="${s0[0]}" y1="${s0[1]}" x2="${s1[0]}" y2="${s1[1]}" stroke="#fff" stroke-width="5" stroke-dasharray="16 10" opacity=".9"/>
    <polygon points="${s1[0]},${s1[1]} ${head(Math.PI * .85)} ${head(-Math.PI * .85)}" fill="#fff" opacity=".9"/>
    <text x="${(s0[0] + s1[0]) / 2}" y="${(s0[1] + s1[1]) / 2 - 16}" font-size="30" font-weight="700" text-anchor="middle" fill="#fff" stroke="#0b1620" stroke-width="1.2">GİRİŞ</text>`;
  return arrow + L(lines.a, "a", "var(--line-a)") + L(lines.b, "b", "var(--line-b)");
}
// Kör bölgeler (SVG): taralı kırmızı alanlar. edit: köşe tutamaçları; sel: seçili bölge; draft: çizilmekte olan.
const copyZones = zs => (zs || []).map(z => z.map(p => [...p]));
function zonesSvg(zones, edit = false, sel = -1, draft = null) {
  const pts = z => z.map(p => p.join(",")).join(" ");
  const mid = z => [z.reduce((a, p) => a + p[0], 0) / z.length, z.reduce((a, p) => a + p[1], 0) / z.length];
  let out = `<defs><pattern id="hatch" width="22" height="22" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
    <rect width="22" height="22" fill="rgba(220,60,60,.16)"/><line x1="0" y1="0" x2="0" y2="22" stroke="rgba(255,95,95,.5)" stroke-width="6"/></pattern></defs>`;
  (zones || []).forEach((z, i) => {
    const on = edit && i === sel, [cx, cy] = mid(z);
    out += `<polygon class="${edit ? "zone-hit" : ""}" data-z="${i}" points="${pts(z)}" fill="url(#hatch)" stroke="${on ? "#FFD24A" : "#FF6B6B"}" stroke-width="${on ? 6 : 4}"${on ? "" : ' stroke-dasharray="14 8"'}/>
      <text x="${cx}" y="${cy}" font-size="30" font-weight="700" text-anchor="middle" fill="#fff" stroke="#3a0b0b" stroke-width="1.2" pointer-events="none">KÖR BÖLGE</text>`;
    if (edit) z.forEach((p, j) => { out += `<circle class="zh" data-z="${i}" data-j="${j}" cx="${p[0]}" cy="${p[1]}" r="${on ? 16 : 12}" fill="${on ? "#FFD24A" : "#FF6B6B"}" stroke="#fff" stroke-width="3"/>`; });
  });
  if (draft && draft.length) {
    out += `<polyline points="${pts(draft)}" fill="rgba(255,210,74,.15)" stroke="#FFD24A" stroke-width="5" stroke-dasharray="12 8"/>`;
    draft.forEach(p => { out += `<circle cx="${p[0]}" cy="${p[1]}" r="12" fill="#FFD24A" stroke="#fff" stroke-width="3"/>`; });
  }
  return out;
}
function linesCross(a, b) {
  const o = (p, q, r) => (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0]);
  return o(a[0], a[1], b[0]) * o(a[0], a[1], b[1]) < 0 && o(b[0], b[1], a[0]) * o(b[0], b[1], a[1]) < 0;
}
// Sürükleyerek düzenleme: uçlar tek tek, çizgi ortasından bütün olarak taşınır.
function attachLineEditor(svg, cam, state, onChange) {
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const toSvg = e => { const pt = svg.createSVGPoint(); pt.x = e.clientX; pt.y = e.clientY; return pt.matrixTransform(svg.getScreenCTM().inverse()); };
  let drag = null;
  svg.addEventListener("pointerdown", e => {
    const t = e.target, p = toSvg(e);
    if (t.classList.contains("h")) drag = {l: t.dataset.l, i: +t.dataset.i};
    else if (t.classList.contains("seg-hit")) drag = {l: t.dataset.l, i: -1, last: [p.x, p.y]};
    else return;
    svg.setPointerCapture(e.pointerId); e.preventDefault();
  });
  svg.addEventListener("pointermove", e => {
    if (!drag) return;
    const p = toSvg(e), seg = state[drag.l];
    if (drag.i >= 0) seg[drag.i] = [Math.round(clamp(p.x, 0, cam.width)), Math.round(clamp(p.y, 0, cam.height))];
    else {
      let dx = p.x - drag.last[0], dy = p.y - drag.last[1];
      dx = clamp(dx, -Math.min(seg[0][0], seg[1][0]), cam.width - Math.max(seg[0][0], seg[1][0]));
      dy = clamp(dy, -Math.min(seg[0][1], seg[1][1]), cam.height - Math.max(seg[0][1], seg[1][1]));
      seg.forEach(q => { q[0] = Math.round(q[0] + dx); q[1] = Math.round(q[1] + dy); }); drag.last = [p.x, p.y];
    }
    onChange();
  });
  const end = () => { drag = null; };
  svg.addEventListener("pointerup", end); svg.addEventListener("pointercancel", end);
}

// Sayfadan ayrılınca video kaldırılır; tarayıcı yine de birkaç olay gönderebilir (timeupdate, emptied).
// Bu olaylar artık var olmayan ekran öğelerine yazmasın diye yalnızca öğe sayfadayken işlenir.
const onLive = (el, ev, fn) => el.addEventListener(ev, e => { if (el.isConnected) fn(e); });

function toast(msg, bad = false) {
  const t = $("#toast"); t.textContent = msg; t.classList.toggle("bad", bad); t.classList.add("on");
  clearTimeout(t._h); t._h = setTimeout(() => t.classList.remove("on"), bad ? 3500 : 1600);
}

// ------------------------------------------------------------------ sunucu
class ApiError extends Error { constructor(status, msg) { super(msg); this.status = status; } }
async function api(method, url, body) {
  const opt = {method, credentials: "same-origin", headers: {}};
  if (method !== "GET") { opt.headers["X-Liman"] = "1"; }
  if (body !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body); }
  const r = await fetch(url, opt);
  if (r.status === 401 && !url.endsWith("/giris")) { ME = null; loginMark(false); location.hash = "#/giris"; throw new ApiError(401, "Oturum açın"); }
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : null;
  if (!r.ok) {
    let msg = data?.detail ?? r.statusText;
    if (Array.isArray(msg)) msg = msg.map(d => d.msg).join("; ");
    throw new ApiError(r.status, msg);
  }
  return data;
}
const GET = url => api("GET", url);
const POST = (url, body) => api("POST", url, body ?? {});
const DEL = url => api("DELETE", url);

// Geçiş görüntüsü yüklenemezse (kayıt cihazı ~32 gün tutar; saklı karesi olmayan eski geçişin görüntüsü
// silinmiştir ya da cihaza o an ulaşılamadı) siyah kutu yerine açıklama gösterilir. Tüm ekranlar için tek dinleyici.
document.addEventListener("error", e => {
  const i = e.target;
  if (!(i instanceof HTMLImageElement) || !i.src.includes("/api/gecisler/")) return;
  const why = "Kayıt cihazında bu saat artık yok (arşivden silinmiş) ya da cihaza ulaşılamadı";
  if (i.closest(".ltile, .fitem")) {
    const s = document.createElement("span"); s.className = "noimg"; s.title = why; s.textContent = "görüntü alınamadı";
    i.replaceWith(s);
  } else if (i.matches(".fdimg, .full")) i.remove();
  else if (i.matches(".fdcrop")) i.remove();
}, true);

// Geri alınamayan işlemler için onay penceresi: tek tıklamayla bir şey silinmez.
// Döner: Promise<bool> (Onayla → true; İptal, Esc ya da dışarı tıklama → false).
function confirmDlg(title, text, okLabel = "Onayla") {
  return new Promise(resolve => {
    const d = document.createElement("dialog");
    d.className = "cdlg";
    d.setAttribute("aria-labelledby", "cdlgT");
    d.innerHTML = `<form method="dialog"><b id="cdlgT">${esc(title)}</b><p>${esc(text)}</p>
      <div class="cdlg-acts"><button class="btn" value="cancel" autofocus>İptal</button><button class="btn danger" value="ok">${esc(okLabel)}</button></div></form>`;
    document.body.appendChild(d);
    d.addEventListener("click", e => { if (e.target === d) d.close("cancel"); });
    d.addEventListener("close", () => { resolve(d.returnValue === "ok"); d.remove(); });
    d.showModal();
  });
}

// ------------------------------------------------------------------ yönlendirme
const routes = [
  [/^#\/giris$/, viewLogin],
  [/^#\/parola$/, viewPassword],
  [/^#\/?$/, viewHome],
  [/^#\/kamera\/([\w-]+)(?:\?gecis=(\d+))?$/, viewCamera],
  [/^#\/sorular$/, viewQuestions],
  [/^#\/takip$/, viewTracking],
  [/^#\/etiketler$/, viewLabels],
  [/^#\/yonetim$/, viewAdmin],
  [/^#\/bildirimler$/, viewNotify],
];
// Bu tarayıcıda açık oturum var mı (yalnızca ipucu; asıl denetim sunucuda). Yoksa giriş ekranı /api/ben
// isteği atmadan açılır: konsola gereksiz 401 hatası düşmez.
function loginMark(on) {
  try { if (on) localStorage.setItem("liman-giris", "1"); else localStorage.removeItem("liman-giris"); } catch {}
}
function loginMarked() {
  try { return localStorage.getItem("liman-giris") === "1" || localStorage.getItem("liman-oturum") === "1"; } catch { return true; }
}
async function route() {
  if (VIEW?.cleanup) VIEW.cleanup();
  VIEW = null;
  let hash = location.hash || "#/";
  if (hash !== "#/giris" && !ME) {
    if (!loginMarked()) { location.hash = "#/giris"; return; }
    try { ME = await GET("/api/ben"); if (!ME.must_change_password) await loadMeta(); } catch { return; }
  }
  // Geçici parolayla girildiyse parola değişmeden başka ekran açılmaz (sunucu da izin vermez).
  if (ME?.must_change_password && hash !== "#/parola" && hash !== "#/giris") { location.hash = "#/parola"; return; }
  document.body.classList.toggle("authpage", hash === "#/giris" || !!ME?.must_change_password);
  renderTop(hash);
  for (const [re, fn] of routes) {
    const m = hash.match(re);
    if (m) { VIEW = (await fn(...m.slice(1))) || {}; return; }
  }
  location.hash = "#/";
}
async function loadMeta() {
  [CLASSES, CAMS] = await Promise.all([GET("/api/siniflar"), GET("/api/kameralar")]);
  await loadTypeCal();
  CLASSES.filter(c => c.kind === "arac").forEach((c, i) => c.color = PALETTE[i % PALETTE.length]);
}
// Menü simgeleri (çizgi simgeler; renk metinden gelir)
// Menü simgeleri (denizci çizgi simgeleri; renk metinden gelir)
const ICON = {
  home: '<path d="M10 3h4l1 4H9z"/><path d="M9 7L7.5 21h9L15 7"/><path d="M8.3 14h7.4"/><path d="M4 4.5l3 1.5M20 4.5l-3 1.5M4 9l3-.5M20 9l-3-.5"/>',   // fener
  cam: '<rect x="3" y="7" width="13" height="10" rx="2"/><path d="M16 11l5-3v8l-5-3"/>',
  tag: '<circle cx="12" cy="5" r="2"/><path d="M12 7v14"/><path d="M5 13a7 7 0 0 0 14 0"/><path d="M8.5 10.5h7"/>',          // çapa
  ask: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="4"/><path d="M5.6 5.6l3.6 3.6M14.8 14.8l3.6 3.6M18.4 5.6l-3.6 3.6M9.2 14.8l-3.6 3.6"/>',  // can simidi
  admin: '<circle cx="12" cy="12" r="5.5"/><circle cx="12" cy="12" r="1.5"/><path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4M5.3 5.3l2.8 2.8M15.9 15.9l2.8 2.8M18.7 5.3l-2.8 2.8M8.1 15.9l-2.8 2.8"/>',  // dümen
  bell: '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z"/><path d="M10 20.5a2 2 0 0 0 4 0"/><path d="M12 3v2"/>',   // çan
  compass: '<circle cx="12" cy="12" r="9"/><path d="M15.5 8.5l-2 5-5 2 2-5z"/><path d="M12 3v1.5M12 19.5V21M3 12h1.5M19.5 12H21"/>',
};
// Tekne türü simgeleri (sınıf adına göre); bilinmeyen tür için genel tekne
const VICON = {
  yelkenli: '<path d="M12 3v13"/><path d="M13 4l6 11h-6z"/><path d="M11 6.5L6 15h5z"/><path d="M3 17.5h18l-2.5 3h-13z"/>',
  motoryat: '<path d="M2 15.5h19.5L19 20H5z"/><path d="M5.5 15.5V12h9l3.5 3.5"/><path d="M8.5 12V9.5h4.5l2 2.5"/>',
  sisme_bot: '<path d="M5.5 12.5H16c3 0 5 1.2 6 3.2-1 2-3 3.3-6 3.3H5.5a3.25 3.25 0 0 1 0-6.5z"/><path d="M5 15.75h14"/><path d="M2.5 12.5v-2h2.5"/>',
  surat_teknesi: '<path d="M2 15h15.5l4.5-3.5-1.5 5.5H4z"/><path d="M8 15l2-3h4.5l1 3"/><path d="M1.5 19.5h4M3 21.5h5"/>',
  kurek_teknesi: '<path d="M1.5 15h21l-2 2.5h-17z"/><path d="M6.5 9l3.5 10.5M17.5 9L14 19.5"/><circle cx="12" cy="11.5" r="1.6"/>',
  kano_sup: '<path d="M2 15.5c4.5-2.4 15.5-2.4 20 0-4.5 2.4-15.5 2.4-20 0z"/><path d="M8.5 6.5l7.5 13"/><path d="M7 5l2.6 2.6M14.6 18.6L17 21"/>',
  jetski: '<path d="M2 17h15.5l4.5-4h-6l-2.5-3.5H10l-1.5 3.5H4z"/><path d="M12.5 9.5L14 6h2.5"/><path d="M2.5 20.5c2 .9 4 .9 6 0s4-.9 6 0 4 .9 6 0"/>',
  balikci_tur: '<path d="M2 15.5h20L19 20H5z"/><path d="M5 15.5v-4.5h6v4.5"/><path d="M14 15.5V5.5l6 3.5"/>',
  diger_tekne: '<path d="M3 14.5h18l-3 5H6z"/><path d="M8 14.5V11h8v3.5"/><path d="M12 11V7"/>',
  kus_hayvan: '<path d="M2 12c3-3.5 6.5-3.5 10 1 3.5-4.5 7-4.5 10-1"/>',
  yansima_dalga: '<path d="M2 9c2.5-2 5-2 7.5 0s5 2 7.5 0 3.5-1.5 5-.5M2 15c2.5-2 5-2 7.5 0s5 2 7.5 0 3.5-1.5 5-.5"/>',
  sabit_nesne: '<path d="M10 4h4v12h-4z"/><path d="M7 16h10l-1.5 4h-7z"/><path d="M12 4V2"/>',
  kisi: '<circle cx="12" cy="6" r="2.5"/><path d="M7.5 21v-6.5a4.5 4.5 0 0 1 9 0V21"/>',
};
// Tür simgesi: türün renginde; araç değil / belirlenmedi ise soluk
const vicon = (name, size = 16) => `<svg class="vic" viewBox="0 0 24 24" width="${size}" height="${size}" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" style="color:${VICON[name] && color(name) !== "var(--color-icon)" ? color(name) : "var(--color-icon)"}">${VICON[name] || VICON.diger_tekne}</svg>`;
const icon = k => `<svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICON[k]}</svg>`;

function renderTop(hash) {
  const show = hash !== "#/giris" && ME && !ME.must_change_password;
  if (!show) $("#warnbar").classList.add("hidden");
  $("#top").classList.toggle("hidden", !show);
  document.body.classList.toggle("has-side", !!show);
  // theme.js bir sonraki açılışta menüyü ilk çizimde yerine koysun diye (sayfa kaymasın)
  try { if (show) localStorage.setItem("liman-oturum", "1"); else localStorage.removeItem("liman-oturum"); } catch {}
  if (!show) return;
  const path = hash.split("?")[0];
  const active = h => path === h;
  const link = (h, t, ic) => `<a href="${h}" title="${esc(t)}" class="${active(h) ? "on" : ""}"${active(h) ? ' aria-current="page"' : ""}><i class="port">${icon(ic)}</i><span>${esc(t)}</span></a>`;
  let html = `<div class="group">Genel</div>${link("#/", "Ana sayfa", "home")}`;
  html += link("#/takip", "Geçiş takibi", "tag");
  html += `<div class="group">Kameralar</div>${CAMS.map(c => link(`#/kamera/${c.id}`, c.name, "cam")).join("")}`;
  const ops = [];
  if (can("dogrulama")) ops.push(link("#/sorular", "Sorular", "ask"));
  if (can("duzeltme")) ops.push(link("#/etiketler", "Etiketler", "tag"));
  if (canAny(["kamera", "kullanici", "veri", "sayim", "denetim"])) ops.push(link("#/yonetim", "Yönetim", "admin"));
  if (can("bildirim")) ops.push(link("#/bildirimler", "Bildirimler", "bell"));
  if (ops.length) html += `<div class="group">İşlemler</div>${ops.join("")}`;
  $("#nav").innerHTML = html;
  // Sağda/altta tek bir ad: kullanıcı adı. Rol yalnızca ipucunda.
  $("#who").innerHTML = `<i class="av" aria-hidden="true">${esc(ME.username.trim().charAt(0).toLocaleUpperCase("tr-TR"))}</i><span>${esc(ME.username)}</span>`;
  $("#who").title = `${ME.full_name ? ME.full_name + " · " : ""}${(ME.izinler || []).length} izin — parolayı değiştirmek için tıklayın`;
  $("#warnbar").classList.toggle("hidden", !ME.weak_password || hash === "#/parola");
}
// Tema düğmesi: basılı (gömülü, ay parlıyor) = koyu tema; yukarıda (alttan ışık) = açık tema.
function renderThemeSwitch() {
  const dark = (window.LIMAN_THEME?.get() || "dark") === "dark";
  $("#theme").setAttribute("aria-checked", String(dark));
  $("#theme").title = dark ? "Açık temaya geç" : "Koyu temaya geç";
  $("#themeLbl").textContent = dark ? "Koyu tema" : "Açık tema";
}
$("#theme").addEventListener("click", () => {
  window.LIMAN_THEME?.set(window.LIMAN_THEME.get() === "dark" ? "light" : "dark");
  renderThemeSwitch();
});
renderThemeSwitch();
window.addEventListener("liman-tema", renderThemeSwitch);   // sistem ayarı değişince de
// Menü daraltma: geniş ekranda tercih saklanır; dar ekranda menü daraltılmış başlar,
// açılınca içeriğin üstüne gelir ve bir sayfaya geçince ya da dışarı tıklanınca kapanır.
const SIDE_KEY = "liman-menu", narrowMQ = window.matchMedia("(max-width:900px)");
const sidePref = () => { try { return localStorage.getItem(SIDE_KEY); } catch { return null; } };
function setSideMini(mini, save) {
  document.body.classList.toggle("side-mini", mini);
  const b = $("#sideToggle");
  b.setAttribute("aria-expanded", String(!mini));
  b.title = mini ? "Menüyü aç" : "Menüyü daralt";
  b.setAttribute("aria-label", b.title);
  if (save) try { localStorage.setItem(SIDE_KEY, mini ? "dar" : "genis"); } catch {}
}
setSideMini(narrowMQ.matches || sidePref() === "dar", false);
$("#sideToggle").addEventListener("click", () => setSideMini(!document.body.classList.contains("side-mini"), !narrowMQ.matches));
$("#nav").addEventListener("click", e => { if (narrowMQ.matches && e.target.closest("a")) setSideMini(true, false); });
$(".layout").addEventListener("click", e => { if (narrowMQ.matches && e.target === e.currentTarget) setSideMini(true, false); });
narrowMQ.addEventListener("change", e => setSideMini(e.matches || sidePref() === "dar", false));
$("#logout").addEventListener("click", async () => { try { await POST("/api/cikis"); } catch {} ME = null; loginMark(false); location.hash = "#/giris"; });

window.addEventListener("hashchange", route);
document.addEventListener("keydown", e => {
  if (["INPUT", "SELECT", "TEXTAREA"].includes(document.activeElement?.tagName) || document.querySelector("dialog[open]") || FPOP) return;
  VIEW?.onKey?.(e);
});

// ===================================================================== giriş
// Giriş ekranı: solda yat limanı görseli, sağda form.
function authShell(formHtml) {
  return `<div class="auth">
    <section class="auth-visual">
      <img class="auth-photo" src="/static/img/giris.webp" srcset="/static/img/giris-640.webp 640w, /static/img/giris-960.webp 960w, /static/img/giris.webp 1280w" sizes="(max-width:900px) 100vw, max(50vw, 178vh)" width="1280" height="720" fetchpriority="high" alt="Yat limanının havadan görünümü">
    </section>
    <section class="auth-side">
      <div class="auth-wrap">
        <p class="auth-kicker">KAMERA GEÇİŞ TAKİP SİSTEMİ</p>
        <div class="auth-card">${formHtml}</div>
      </div>
      <p class="auth-proof">Bu sistem yalnızca yetkili personel içindir. Her giriş kayıt altına alınır.</p>
    </section>
  </div>`;
}

function viewLogin() {
  $("#view").innerHTML = authShell(`
    <h1>Giriş yap</h1>
    <p class="sub">Kullanıcı adınız ve parolanızla devam edin.</p>
    <form id="lf" autocomplete="on" novalidate>
      <label>Kullanıcı adı<input type="text" name="username" autocomplete="username" autocapitalize="none" spellcheck="false" required autofocus></label>
      <label>Parola<input type="password" name="password" autocomplete="current-password" required></label>
      <div class="err" id="lerr" role="alert"></div>
      <button class="btn pri" type="submit" id="lbtn">Devam et</button>
    </form>`);
  $("#lf").addEventListener("submit", async e => {
    e.preventDefault();
    const f = new FormData(e.target), btn = $("#lbtn");
    if (!f.get("username") || !f.get("password")) { $("#lerr").textContent = "Kullanıcı adı ve parola gerekli."; return; }
    btn.disabled = true;
    try {
      await POST("/api/giris", {username: f.get("username"), password: f.get("password")});
      loginMark(true);
      ME = await GET("/api/ben");   // yetki listesi (izinler) /api/ben'den gelir; giriş yanıtında yok
      if (ME.must_change_password) { location.hash = "#/parola"; return; }
      await loadMeta(); location.hash = "#/";
    } catch (err) { $("#lerr").textContent = err.message; e.target.password.value = ""; e.target.password.focus(); }
    finally { btn.disabled = false; }
  });
}

function viewPassword() {
  const forced = !!ME?.must_change_password;
  const html = `
    <h2>${forced ? "Yeni parola belirleyin" : "Parolayı değiştir"}</h2>
    <p class="sub">${forced ? "Devam etmeden önce kendi parolanızı belirleyin." : "Parola değişince diğer cihazlardaki oturumlarınız kapanır."}</p>
    <form id="pf" novalidate>
      <label>Mevcut parola<input type="password" name="current" autocomplete="current-password" required autofocus></label>
      <label>Yeni parola<input type="password" name="new" autocomplete="new-password" required></label>
      <label>Yeni parola (tekrar)<input type="password" name="again" autocomplete="new-password" required></label>
      <ul class="rules"><li>En az 10 karakter</li><li>Kullanıcı adınızı içermesin</li><li>"admin", "123456" gibi yaygın parolalar kabul edilmez</li></ul>
      <div class="err" id="perr" role="alert"></div>
      <button class="btn pri" type="submit">Parolayı kaydet</button>
      ${forced ? `<button class="btn" type="button" id="pout">Çıkış</button>` : ""}
    </form>`;
  if (forced) $("#view").innerHTML = authShell(html);
  else $("#view").innerHTML = `<div class="narrow"><div class="auth-card bordered">${html}</div></div>`;
  $("#pout")?.addEventListener("click", () => $("#logout").click());
  $("#pf").addEventListener("submit", async e => {
    e.preventDefault();
    const f = new FormData(e.target);
    if (f.get("new") !== f.get("again")) { $("#perr").textContent = "Yeni parolalar aynı değil."; return; }
    if (String(f.get("new")).length < 10) { $("#perr").textContent = "Yeni parola en az 10 karakter olmalı."; return; }
    try {
      await POST("/api/parola", {current: f.get("current"), new: f.get("new")});
      ME = await GET("/api/ben"); await loadMeta();
      toast("Parola değiştirildi"); location.hash = "#/";
    } catch (err) { $("#perr").textContent = err.message; }
  });
}

// ============================================================ canlı sayım
/* Canlı sayım servisi (liman-api canli-sayim) kamera başına durum yazar; panel okur ve yönetici açıp kapatır. */
const LC_TEXT = {"canlı": "Canlı sayım", "bağlanıyor": "Bağlanıyor", "hata": "Bağlantı sorunu", "kapalı": "Sayım kapalı", "servis_yok": "Sayım servisi çalışmıyor"};
function lcBadge(st, long = false) {
  if (!st) return "";
  const cls = st.status === "canlı" ? "on" : ["hata", "servis_yok"].includes(st.status) ? "bad" : st.status === "bağlanıyor" ? "wait" : "off";
  const extra = st.status === "canlı" ? ` · ${st.fps.toFixed(1)} kare/sn${long ? ` · bu çalışmada ${st.events} geçiş` : ""}`
    : st.detail && long ? ` · ${st.detail}` : "";
  return `<span class="lc ${cls}" title="${esc(st.detail || LC_TEXT[st.status] || st.status)}"><i></i>${esc(LC_TEXT[st.status] || st.status)}${esc(extra)}</span>`;
}
async function liveStates() { try { return await GET("/api/canli-sayim"); } catch { return []; } }

// ============================================================ kart süzgeçleri
/* Her kartın kendi süzgeci vardır (tarih aralığı, gün içi saat, kamera, tür, yön). Kart başlığındaki
   "Filtre" düğmesi tıklanınca seçenekler açılır panelde gösterilir; değişiklikler taslakta tutulur ve
   yalnızca "Uygula" ile sorgulanır. Seçim kart başına tarayıcıda hatırlanır.
   Süzme sunucuda yapılır (backend/liman_api/suzgec.py). */
// "Tümü" yok: kayıtlar 30 gün saklanır (saklama.py), en geniş seçim "Son 30 gün"dür.
const FLT_PRESETS = [["bugun", "Bugün"], ["dun", "Dün"], ["7", "Son 7 gün"], ["30", "Son 30 gün"]];
const typeOptions = () => [...CLASSES.filter(c => c.kind === "arac").map(c => [c.name, c.title, c.name]),
  ["bilinmiyor", "Belirlenmedi", "bilinmiyor"], ["arac_degil", "Araç değil", "kus_hayvan"]];
const ymd = d => `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
const addDays = (s, n) => { const d = new Date(s + "T00:00:00"); d.setDate(d.getDate() + n); return ymd(d); };
const fmtD = s => s ? fmtDay(s) : "";
// Saklama sınırı: sunucu /api/ben ile en eski günü bildirir; tarih seçicilerde daha eskisi seçilemez.
const saklamaGun = () => ME?.saklama_gun || 30;
const minDay = () => ME?.en_eski_gun || addDays(ymd(new Date()), -saklamaGun());

class Filter {
  /* key: tarayıcıda saklama anahtarı (kart başına); def: varsayılan seçim (ör. {preset: "bugun"}) */
  constructor(key, def = {}) {
    this.key = "liman-suzgec:" + key;
    this.def = {preset: "30", d1: "", d2: "", t1: "", t2: "", cams: [], types: [], dir: "", ...def};
    if (this.def.preset === "all") this.def.preset = "30";
    this.s = {...this.def};
    try { const v = JSON.parse(localStorage.getItem(this.key) || "null"); if (v && typeof v === "object") this.s = {...this.def, ...v}; } catch {}
    if (this.s.preset === "all") this.s.preset = "30";   // eski kayıtlı seçim
  }
  set(s) { this.s = JSON.parse(JSON.stringify(s)); try { localStorage.setItem(this.key, JSON.stringify(this.s)); } catch {} }
  static days(s) {
    const t = ymd(new Date());
    switch (s.preset) {
      case "bugun": return [t, t];
      case "dun": return [addDays(t, -1), addDays(t, -1)];
      case "7": return [addDays(t, -6), t];
      case "30": return [addDays(t, -29), t];
      case "custom": return [s.d1, s.d2];
      default: return ["", ""];
    }
  }
  // Sunucuya giden yerel saat aralığı [başlangıç, bitiş): "YYYY-AA-GGTSS:DD"
  range(s = this.s) { const [a, b] = Filter.days(s); return [a ? a + "T00:00" : "", b ? addDays(b, 1) + "T00:00" : ""]; }
  /* o.cam: kamerayı zorla (kamera ekranı); o.noType / o.noDir / o.noCam: o süzgeç bu kartta yok */
  qs(o = {}) {
    const s = this.s, p = new URLSearchParams();
    (o.cam !== undefined ? (o.cam ? [o.cam] : []) : o.noCam ? [] : s.cams).forEach(c => p.append("kamera", c));
    if (!o.noType) s.types.forEach(t => p.append("tur", t));
    if (!o.noDir && s.dir) p.append("yon", s.dir);
    const [a, b] = this.range();
    if (a) p.append("baslangic", a + ":00");
    if (b) p.append("bitis", b + ":00");
    if (s.t1) p.append("saat_bas", s.t1);
    if (s.t2) p.append("saat_bit", s.t2 === "00:00" ? "24:00" : s.t2);
    return p.toString();
  }
  static dateLabel(s) {
    if (s.preset !== "custom") return (FLT_PRESETS.find(p => p[0] === s.preset) || [, "Tümü"])[1];
    const [a, b] = Filter.days(s);
    return a && b && a === b ? fmtD(a) : `${a ? fmtD(a) : "…"} – ${b ? fmtD(b) : "…"}`;
  }
  static timeLabel(s) {
    if (!s.t1 && !s.t2) return "";
    return `${s.t1 || "00:00"}–${s.t2 || "24:00"}${s.t1 && s.t2 && s.t1 > s.t2 ? " (gece)" : ""}`;
  }
  // Bu kartta geçerli süzgeçlerin kısa etiketleri: [[anahtar, metin], ...]
  static active(s, o = {}) {
    const tOpts = typeOptions(), a = [];
    if (s.preset !== "all") a.push(["date", Filter.dateLabel(s)]);
    if (s.t1 || s.t2) a.push(["time", Filter.timeLabel(s)]);
    if (o.cam !== false && s.cams.length) a.push(["cams", s.cams.length === 1 ? camName(s.cams[0]) : `${s.cams.length} kamera`]);
    if (o.type !== false && s.types.length) a.push(["types", s.types.length === 1 ? (tOpts.find(t => t[0] === s.types[0]) || [, s.types[0]])[1] : `${s.types.length} tür`]);
    if (o.dir !== false && s.dir) a.push(["dir", s.dir === "entry" ? "Giriş" : "Çıkış"]);
    return a;
  }
  label(o = {}) { return Filter.active(this.s, o).map(x => x[1]).join(" · ") || "Tüm kayıtlar"; }
  static invalid(s) {
    if (s.preset === "custom") {
      if (!s.d1 && !s.d2) return "Özel aralık için en az bir tarih seçin.";
      if (s.d1 && s.d2 && s.d2 < s.d1) return "Bitiş tarihi başlangıçtan önce olamaz.";
      if (s.d1 && s.d1 > ymd(new Date())) return "Başlangıç tarihi bugünden sonra olamaz.";
    }
    if ((s.t1 || s.t2) && (s.t1 || "00:00") === (s.t2 || "24:00")) return "Saat aralığının başlangıcı ve bitişi aynı olamaz.";
    return "";
  }
}

const FP_ICON = {
  filter: '<path d="M4 6h16M7 12h10M10 18h4"/>',
  cal: '<rect x="3.5" y="5" width="17" height="15" rx="2"/><path d="M3.5 10h17M8 3v4M16 3v4"/>',
  clock: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>',
  cam: '<rect x="3" y="7" width="13" height="10" rx="2"/><path d="m16 11 5-3v8l-5-3"/>',
  boat: '<path d="M3 15h18l-2.5 4h-13zM12 4v11M12 5l6 8h-6"/>',
  dir: '<path d="M5 12h14M13 6l6 6-6 6"/>',
  x: '<path d="M6 6l12 12M18 6 6 18"/>',
  entry: '<path d="M17 7 7 17M7 9v8h8"/>',
  exit: '<path d="M7 17 17 7M9 7h8v8"/>',
  all: '<path d="M8 7h8M8 12h8M8 17h8"/>',
};
const fpi = (k, s = 16) => `<svg viewBox="0 0 24 24" width="${s}" height="${s}" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${FP_ICON[k]}</svg>`;

/* Kart başlığına "Filtre" düğmesi koyar. slot: düğmenin konacağı öğe (kart başlığında).
   opts: {cam: false → kamera seçeneği yok (ör. kamera ekranı), type: false, dir: false,
          onApply: async () => sonuç sayısı | undefined}. */
let FPOP = null;   // açık olan panel (aynı anda bir tane)
function filterButton(slot, flt, opts = {}) {
  const o = {cam: opts.cam !== false, type: opts.type !== false, dir: opts.dir !== false};
  slot.classList.add("fslot");
  slot.innerHTML = `<button type="button" class="fbtn" aria-haspopup="dialog" aria-expanded="false">${fpi("filter", 15)}<span>Filtre</span><b class="fbtn-n" hidden></b></button>
    ${opts.sum === false ? "" : `<span class="fbtn-sum"></span>`}`;
  const btn = slot.querySelector(".fbtn");
  function paintBtn() {
    const act = Filter.active(flt.s, o);
    const n = slot.querySelector(".fbtn-n"); n.hidden = !act.length; n.textContent = act.length;
    btn.classList.toggle("on", act.length > 0);
    const sum = slot.querySelector(".fbtn-sum");   // opts.sum === false: özet yazısı yok (ör. ana sayfa: tarih zaten seçicide)
    if (sum) { sum.textContent = act.map(a => a[1]).join(" · "); sum.title = sum.textContent; }
  }
  btn.addEventListener("click", e => { e.stopPropagation(); FPOP?.owner === btn ? closeFilterPop() : openFilterPop(btn, flt, o, opts, paintBtn); });
  paintBtn();
  return {refresh: paintBtn};
}
function closeFilterPop() {
  if (!FPOP) return;
  FPOP.owner.setAttribute("aria-expanded", "false");
  FPOP.el.remove();
  window.removeEventListener("resize", FPOP.place); window.removeEventListener("scroll", FPOP.place, true);
  const owner = FPOP.owner; FPOP = null;
  if (document.activeElement === document.body) owner.focus();
}
function openFilterPop(btn, flt, o, opts, paintBtn) {
  closeFilterPop();
  const tOpts = typeOptions();
  let D = JSON.parse(JSON.stringify(flt.s));
  const el = document.createElement("div");
  el.className = "fpop"; el.setAttribute("role", "dialog"); el.setAttribute("aria-label", "Filtre seçenekleri");
  el.innerHTML = `<div class="fpop-body">
      <div class="fp-f"><span class="fp-l">${fpi("cal", 14)}Tarih aralığı</span>
        <div class="fp-range"><input type="date" class="fp-d1" min="${minDay()}" max="${ymd(new Date())}" aria-label="Başlangıç tarihi"><span class="fp-sep" aria-hidden="true">→</span><input type="date" class="fp-d2" min="${minDay()}" max="${ymd(new Date())}" aria-label="Bitiş tarihi"></div>
        <div class="fp-quick">${FLT_PRESETS.map(([k, t]) => `<button type="button" data-p="${k}">${t}</button>`).join("")}</div></div>
      <div class="fp-f"><span class="fp-l">${fpi("clock", 14)}Saat aralığı</span>
        <div class="fp-range"><input type="time" class="fp-t1" step="900" aria-label="Başlangıç saati"><span class="fp-sep" aria-hidden="true">→</span><input type="time" class="fp-t2" step="900" aria-label="Bitiş saati"></div>
        <div class="fp-quick"><button type="button" data-h="">Tüm gün</button><button type="button" data-h="07:00-19:00">Gündüz 07–19</button><button type="button" data-h="19:00-07:00">Gece 19–07</button></div></div>
      ${o.cam ? `<div class="fp-f"><span class="fp-l">${fpi("cam", 14)}Kamera <em>birden çok seçilebilir</em></span>
        <div class="fp-chips"><button type="button" class="fp-chip" data-c="">Tüm kameralar</button>
          ${CAMS.map(c => `<button type="button" class="fp-chip cam" data-c="${esc(c.id)}"><span><b>${esc(c.name)}</b><small>${esc(c.location || "")}</small></span></button>`).join("")}</div></div>` : ""}
      ${o.dir ? `<div class="fp-f"><span class="fp-l">${fpi("dir", 14)}Yön</span>
        <div class="fp-seg" role="radiogroup" aria-label="Yön">
          <button type="button" role="radio" data-d="">${fpi("all", 14)}Tümü</button>
          <button type="button" role="radio" data-d="entry" class="dir-entry">${fpi("entry", 14)}Giriş</button>
          <button type="button" role="radio" data-d="exit" class="dir-exit">${fpi("exit", 14)}Çıkış</button></div></div>` : ""}
      ${o.type ? `<div class="fp-f fp-wide"><span class="fp-l">${fpi("boat", 14)}Tür <em>birden çok seçilebilir</em></span>
        <div class="fp-chips"><button type="button" class="fp-chip" data-t="">Tüm türler</button>
          ${tOpts.map(([v, t, ic]) => `<button type="button" class="fp-chip" data-t="${esc(v)}">${vicon(ic, 15)}${esc(t)}</button>`).join("")}</div></div>` : ""}
    </div>
    <div class="fpop-foot"><span class="fp-msg" role="status"></span>
      <button type="button" class="fp-btn fp-clear">Temizle</button><button type="button" class="fp-btn fp-apply">Uygula</button></div>`;
  document.body.appendChild(el);
  const q = s => el.querySelector(s), qa = s => [...el.querySelectorAll(s)];
  function paint() {
    const [d1, d2] = Filter.days(D);
    q(".fp-d1").value = d1; q(".fp-d2").value = d2; q(".fp-d2").min = d1 || ""; q(".fp-d1").max = d2 || ymd(new Date());
    qa("[data-p]").forEach(b => b.classList.toggle("on", b.dataset.p === D.preset));
    q(".fp-t1").value = D.t1; q(".fp-t2").value = D.t2;
    const hk = D.t1 || D.t2 ? `${D.t1}-${D.t2}` : "";
    qa("[data-h]").forEach(b => b.classList.toggle("on", b.dataset.h === hk));
    qa("[data-c]").forEach(b => { const on = b.dataset.c ? D.cams.includes(b.dataset.c) : !D.cams.length; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
    qa("[data-t]").forEach(b => { const on = b.dataset.t ? D.types.includes(b.dataset.t) : !D.types.length; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
    qa("[data-d]").forEach(b => { const on = b.dataset.d === D.dir; b.classList.toggle("on", on); b.setAttribute("aria-checked", on); });
    const err = Filter.invalid(D), msg = q(".fp-msg");
    msg.className = "fp-msg" + (err ? " bad" : "");
    if (err) msg.textContent = err;
    else if (!msg.dataset.keep) msg.textContent = Filter.active(D, o).length ? `${Filter.active(D, o).length} süzgeç seçili` : "Süzgeç yok · tüm kayıtlar";
    q(".fp-apply").disabled = !!err || el.classList.contains("loading");
  }
  async function apply() {
    if (Filter.invalid(D) || el.classList.contains("loading")) return;
    flt.set(D); paintBtn();
    const b = q(".fp-apply");
    el.classList.add("loading"); b.disabled = true; b.innerHTML = `<span class="fp-spin" aria-hidden="true"></span>Yükleniyor`;
    let n;
    try { n = await opts.onApply?.(); }
    catch (e) { const m = q(".fp-msg"); m.className = "fp-msg bad"; m.textContent = e.message || "Sonuçlar yüklenemedi"; m.dataset.keep = 1; el.classList.remove("loading"); b.textContent = "Uygula"; paint(); return; }
    if (n === 0) {   // sonuç yok: panel açık kalır, kullanıcı aralığı genişletebilir
      el.classList.remove("loading"); b.textContent = "Uygula";
      const m = q(".fp-msg"); m.className = "fp-msg info"; m.textContent = "Bu süzgeçlerle sonuç bulunamadı."; m.dataset.keep = 1; paint();
      return;
    }
    closeFilterPop();
  }
  el.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    delete q(".fp-msg").dataset.keep;
    if (b.dataset.p !== undefined) { D.preset = b.dataset.p; if (D.preset !== "custom") { D.d1 = ""; D.d2 = ""; } }
    else if (b.dataset.h !== undefined) { const [a = "", z = ""] = b.dataset.h.split("-"); D.t1 = a; D.t2 = z; }
    else if (b.dataset.c !== undefined) { const c = b.dataset.c; D.cams = !c ? [] : D.cams.includes(c) ? D.cams.filter(x => x !== c) : [...D.cams, c]; if (D.cams.length === CAMS.length) D.cams = []; }
    else if (b.dataset.t !== undefined) { const t = b.dataset.t; D.types = !t ? [] : D.types.includes(t) ? D.types.filter(x => x !== t) : [...D.types, t]; }
    else if (b.dataset.d !== undefined) D.dir = b.dataset.d;
    else if (b.classList.contains("fp-clear")) { D = JSON.parse(JSON.stringify(flt.def)); if (!o.cam) D.cams = flt.s.cams; }
    else if (b.classList.contains("fp-apply")) { apply(); return; }
    paint();
  });
  el.addEventListener("change", e => {
    const t = e.target; delete q(".fp-msg").dataset.keep;
    if (t.matches(".fp-d1, .fp-d2")) { const [d1, d2] = Filter.days(D); D.preset = "custom"; D.d1 = t.matches(".fp-d1") ? t.value : d1; D.d2 = t.matches(".fp-d2") ? t.value : d2; }
    else if (t.matches(".fp-t1, .fp-t2")) { D.t1 = q(".fp-t1").value; D.t2 = q(".fp-t2").value; }
    paint();
  });
  el.addEventListener("keydown", e => {
    if (e.key === "Escape") { e.stopPropagation(); closeFilterPop(); }
    else if (e.key === "Enter" && e.target.matches("input")) { e.preventDefault(); apply(); }
  });
  // Konum: düğmenin altında, sol kenarı düğmeyle hizalı; sığmazsa sağ kenarla hizalanır. Dar ekranda tam genişlik.
  const place = () => {
    if (!btn.isConnected) { closeFilterPop(); return; }
    const r = btn.getBoundingClientRect(), vw = document.documentElement.clientWidth, vh = window.innerHeight, m = 12;
    const w = Math.min(720, vw - 2 * m);
    el.style.width = w + "px";
    const left = r.left + w <= vw - m ? r.left : r.right - w;
    el.style.left = Math.max(m, Math.min(left, vw - w - m)) + "px";
    const below = vh - r.bottom - m;
    el.style.top = (below >= 320 || below >= r.top ? r.bottom + 6 : Math.max(m, r.top - 6 - Math.min(el.scrollHeight, r.top - m))) + "px";
    el.style.maxHeight = Math.max(240, below >= 320 || below >= r.top ? below - 6 : r.top - m - 6) + "px";
  };
  FPOP = {el, owner: btn, place};
  btn.setAttribute("aria-expanded", "true");
  place(); paint();
  window.addEventListener("resize", place); window.addEventListener("scroll", place, true);
  el.querySelector("button.on, button")?.focus({preventScroll: true});
}
document.addEventListener("click", e => { if (FPOP && !FPOP.el.contains(e.target) && !FPOP.owner.contains(e.target)) closeFilterPop(); });
window.addEventListener("hashchange", closeFilterPop);

// ================================================================= ana sayfa
/* Genel bakış: bugünün özeti, kameralar ve canlı sayım, doğrulama ve veri durumu. Ayrıntılı inceleme
   (saat × tür, kamera bazında giriş/çıkış, geçiş listesi) "Geçiş takibi" sayfasındadır. */
async function viewHome() {
  const v = $("#view");
  v.innerHTML = `<div class="empty">Yükleniyor…</div>`;
  // Sayfanın süzgeci (tarih, saat, kamera, tür, yön) başlıktadır ve sayfadaki tüm sayıları, şeridi ve grafikleri
  // etkiler. Gün düğmeleri süzgecin tarihini o güne ayarlar (önceki güne gidince tüm sayfa o günü gösterir).
  const hF = new Filter("ana-serit", {preset: "bugun"});
  const lcs = await liveStates();
  const lcOf = id => lcs.find(x => x.camera === id);
  // Kamera karesi "Canlı izleme" izni ister; izni olmayana boş (koyu) kutu gösterilir.
  const thumbOf = id => can("canli") ? `/api/kameralar/${encodeURIComponent(id)}/kare` : "data:image/gif;base64,R0lGODlhAQABAIAAAAAAAP///yH5BAEAAAAALAAAAAABAAEAAAIBRAA7";
  const wm = n => icon(n).replace('width="18" height="18"', 'width="60" height="60"');
  v.innerHTML = `
  <div class="pagehead homehead"><h2><span class="hic">${icon("compass")}</span>Genel bakış</h2>
    <div class="daynav"><span id="hflt"></span><button class="btn sm" id="hPrev" type="button" title="Önceki gün">◀</button>
      <input type="date" id="hPick" aria-label="Gün" min="${minDay()}" max="${ymd(new Date())}"><button class="btn sm" id="hNext" type="button" title="Sonraki gün">▶</button>
      <button class="btn sm" id="hToday" type="button">Bugün</button></div>
    </div>
  <div class="kpis">
    <div class="kpi sea in"><span>Giriş · <i class="rl"></i></span><b class="dir-entry" id="kIn">…</b><i class="wm">${vicon("motoryat", 64)}</i></div>
    <div class="kpi sea out"><span>Çıkış · <i class="rl"></i></span><b class="dir-exit" id="kOut">…</b><i class="wm">${vicon("yelkenli", 64)}</i></div>
    <div class="kpi sea wait"><span>Doğrulama bekleyen · <i class="rl"></i></span><b id="kWait">…</b><i class="wm">${wm("ask")}</i></div>
    <div class="kpi sea ok"><span>Doğrulanmış kayıt · <i class="rl"></i></span><b id="kOk">…</b><i class="wm">${wm("tag")}</i></div>
  </div>
  <div class="home">
    <div class="col">
      <div class="cams">${CAMS.map(c => `
        <a class="card camcard" href="#/kamera/${esc(c.id)}">
          <img class="thumb" data-cam="${esc(c.id)}" src="${esc(thumbOf(c.id))}" data-still="${esc(thumbOf(c.id))}" data-live="${esc(homeLiveUrl(c.id))}" width="1920" height="1080" fetchpriority="high" alt="${esc(c.name)} canlı görüntü">
          <div class="b"><div class="t">${esc(c.name)}<span class="id">${esc(c.location || c.id)}</span></div>
            <div class="lcrow" data-lc="${esc(c.id)}">${lcBadge(lcOf(c.id))}</div>
            <div class="stats3" data-cs="${esc(c.id)}"><div><b class="dir-entry" data-k="entry">…</b><span>Giriş · <i class="rl"></i></span></div>
              <div><b class="dir-exit" data-k="exit">…</b><span>Çıkış · <i class="rl"></i></span></div><div><b data-k="pending">…</b><span>Bekleyen soru · <i class="rl"></i></span></div></div>
            <div class="last" data-cl="${esc(c.id)}">Son geçiş: …</div></div>
        </a>`).join("")}</div>
      <div class="card hstrip"><h2>Geçiş şeridi <span class="r" id="hInfo"></span></h2>
        <div class="strip"><svg id="hstrip" aria-label="Seçili günün geçişleri, tüm kameralar"></svg></div>
        <div class="legend">${CLASSES.filter(c => c.kind === "arac").map(c => `<span>${vicon(c.name, 14)}${esc(c.title)}</span>`).join("")}
          <span>tür belirlenmedi</span><span>doğrulama bekliyor</span><span>× araç değil</span>
          ${CAMS.map((c, i) => `<span><svg width="12" height="12" viewBox="-7 -7 14 14" aria-hidden="true">${camMark(i, 0, 0, 5, "none", "var(--color-text-2)")}</svg> ${esc(c.name)}</span>`).join("")}</div></div>
      <div class="card chart"><h2>Saatlik geçişler <span class="r" id="chartSub" title="Geçiş şeridinin süzgecini ve gününü izler"></span></h2><div class="pad"><svg id="chart"></svg></div>
        <div class="legend" id="chartLegend"></div></div>
    </div>
    <div class="col">
      <div class="card hero"><h2>Doğrulama <span class="r rl"></span></h2><div class="pad">
        <p class="bigcount"><b id="kWait2">…</b><span class="muted">kayıt cevap bekliyor</span></p>
        ${can("dogrulama") ? `<a class="btn pri" href="#/sorular">Soruları cevapla</a>` : `<span class="muted">Soruları doğrulama yetkisi olanlar cevaplar.</span>`}
      </div></div>
      <div class="card"><h2>Veri doğruluğu <span class="r rl"></span></h2><div id="hAcc"><div class="empty">Yükleniyor…</div></div></div>
    </div>
  </div>
  <div class="card feed homefeed" id="hfeed"></div>`;
  let feed = null;   // en altta son geçişler (Geçiş takibi'ndeki listenin kopyası; sayfanın süzgecini izler)
  // Veri doğruluğu: her oran tek satır (etiket, çubuk, yüzde, pay/payda). Ölçülecek kayıt yoksa "—".
  // Altında yalnızca oranlarda görünmeyen sayılar; aynı sayı kartta iki kez yazmaz.
  const accHtml = acc => {
    const rows = [
      accRow("Kontrol edilen kayıt", acc.answered, acc.total, "Sistemin saydığı geçişlerden kullanıcının baktığı", false),
      accRow("Gerçek tekne", acc.vessel, acc.answered, "Kontrol edilenlerden gerçekten tekne çıkan"),
      accRow("Doğru yön", acc.vessel - acc.direction_fixed, acc.vessel, "Yönü düzeltilmesi gerekmeyen"),
      accRow("Tür önerisi", acc.type_correct, acc.type_checked, "Kontrol edilen tür önerilerinden doğru çıkan; araç değil çıkan da yanlış sayılır")];
    return `<div class="accm">${rows.join("")}</div>
      <div class="pad kv acckv">
        <span>Sistemin saydığı geçiş</span><b>${acc.total.toLocaleString("tr-TR")}</b>
        <span>Araç değil çıkan (yanlış kayıt)</span><b>${acc.not_vessel.toLocaleString("tr-TR")}</b>
        <span>Sistemin kaçırdığı (elle eklenen)</span><b>${acc.manual_added.toLocaleString("tr-TR")}</b>
      </div><div class="note">Oranlar kullanıcının kontrol ettiği kayıtlardan hesaplanır. Kaçırılan geçiş ancak elle eklenince sayılır.</div>`;
  };
  // Seçili aralığın kısa adı (kartlardaki "· bugün" yerine): bugün, dün, tek gün ya da aralık.
  function rangeLabel() {
    const [a, b] = Filter.days(hF.s), t = ymd(new Date());
    if (a && a === b) return a === t ? "bugün" : a === addDays(t, -1) ? "dün" : fmtD(a);
    return a || b ? `${a ? fmtD(a) : "…"} – ${b ? fmtD(b) : "…"}` : "tüm günler";
  }
  // Sayfadaki tüm sayılar (üst kutular, kamera kartları, saatlik grafik, doğrulama, veri doğruluğu)
  // başlıktaki süzgeçle alınır. Sayfa yenilenmeden güncellenir.
  const setTxt = (el, val) => { if (el && el.textContent !== String(val)) el.textContent = val; };
  const setHtml = (el, html) => { if (el && el.dataset.h !== html) { el.innerHTML = html; el.dataset.h = html; } };
  async function homeCounts() {
    const qs = hF.qs();
    const [s, a] = await Promise.all([GET(`/api/ozet?${qs}`), GET(`/api/dogruluk?${qs}`)]);
    const lbl = rangeLabel();
    document.querySelectorAll("#view .rl").forEach(el => setTxt(el, lbl));
    setTxt($("#kIn"), s.cameras.reduce((n, c) => n + c.entry, 0));
    setTxt($("#kOut"), s.cameras.reduce((n, c) => n + c.exit, 0));
    setTxt($("#kWait"), s.pending_total); setTxt($("#kWait2"), s.pending_total); setTxt($("#kOk"), a.answered);
    for (const cam of CAMS) {   // süzgeçte seçilmeyen kamera: sayılar 0
      const c = s.cameras.find(x => x.id === cam.id) || {entry: 0, exit: 0, pending: 0, last: null};
      const box = document.querySelector(`.stats3[data-cs="${CSS.escape(cam.id)}"]`); if (!box) continue;
      for (const k of ["entry", "exit", "pending"]) setTxt(box.querySelector(`[data-k="${k}"]`), c[k]);
      setTxt(document.querySelector(`.last[data-cl="${CSS.escape(cam.id)}"]`), `Son geçiş: ${c.last ? fmtDT(c.last) : "yok"}`);
    }
    setHtml($("#hAcc"), accHtml(a));
    // Saatlik geçişler aynı süzgeç ve gün
    drawHourly($("#chart"), s.cameras);
    const nCam = s.cameras.length;
    setTxt($("#chartSub"), `${lbl} · ${nCam === CAMS.length ? "tüm kameralar" : s.cameras.map(c => c.name).join(", ") || "kamera seçilmedi"}`);
  }
  // Kamera kartları canlı akar (MJPEG, <img>). Sekme 30 sn arka planda kalırsa ya da sayfadan çıkılırsa akış
  // kapanır (src anlık kareye döner, bağlantı kesilir); akış koparsa kart anlık kareyi gösterir.
  const camImgs = [...document.querySelectorAll(".camcard img.thumb[data-live]")].filter(i => i.dataset.live);
  const liveOn = () => camImgs.forEach(i => { if (!i.src.endsWith(i.dataset.live)) i.src = i.dataset.live; });
  const liveOff = () => camImgs.forEach(i => { i.src = `${i.dataset.still}?t=${Date.now()}`; });
  camImgs.forEach(i => i.addEventListener("error", () => { if (i.src.endsWith(i.dataset.live)) i.src = i.dataset.still; }));
  let homeHide = 0;
  const onHomeVis = () => {
    clearTimeout(homeHide);
    if (document.hidden) homeHide = setTimeout(liveOff, 30000); else { liveOn(); viewHome.tick?.(); }   // dönünce hemen tazele
  };
  document.addEventListener("visibilitychange", onHomeVis);
  // Akış, anlık kare çizildikten sonra başlar: sayfa önce kareyle hızlıca dolar, ardından canlıya geçer.
  camImgs.forEach(i => {
    const go = () => { if (!document.hidden && document.body.contains(i) && !i.src.endsWith(i.dataset.live)) i.src = i.dataset.live; };
    if (i.complete) go(); else { i.addEventListener("load", go, {once: true}); i.addEventListener("error", go, {once: true}); }
  });
  // Görüntü gelmezse (kayıt cihazı tanımlı değil ya da ulaşılamıyor) kırık resim yerine açıklama gösterilir.
  const noThumb = i => {
    if (i.dataset.live && i.src.endsWith(i.dataset.live)) return;   // akış koptu: yukarıdaki işleyici anlık kareye döner
    const cam = CAMS.find(c => c.id === i.dataset.cam) || {};
    let n = i.nextElementSibling;
    if (!n || !n.classList.contains("thumbnone")) { n = document.createElement("div"); n.className = "thumbnone"; i.after(n); }
    n.innerHTML = cam.has_live || cam.has_archive
      ? `<b>Görüntü alınamadı</b><span>Kayıt cihazına şu anda ulaşılamıyor.</span>`
      : `<b>Görüntü kaynağı bağlı değil</b><span>Kayıt cihazını <code>backend/.env</code> dosyasında tanımlayın, ardından Yönetim › Kameralar'dan bu kameraya kanal seçin.</span>`;
    i.style.display = "none";
  };
  document.querySelectorAll(".camcard img.thumb").forEach(i => {
    i.addEventListener("error", () => noThumb(i));
    i.addEventListener("load", () => {
      i.style.display = "";
      if (i.nextElementSibling && i.nextElementSibling.classList.contains("thumbnone")) i.nextElementSibling.remove();
    });
    if (i.complete && !i.naturalWidth) noThumb(i);
  });

  // Geçiş şeridi: tüm kameraların geçişleri tek şeritte (kamera = işaret şekli, renk = tür). Kendi süzgeci
  // vardır (tarih, saat, kamera, tür, yön). Tek gün seçiliyse o gün; birden çok gün seçiliyse günler 24 saatlik
  // şeritte üst üste gösterilir (geçişlerin gün içi dağılımı). Gün düğmeleri süzgecin tarihini o güne ayarlar.
  const camIdx = Object.fromEntries(CAMS.map((c, i) => [c.id, i]));
  let hItems = [], hDay = null;   // hDay: tek gün seçiliyse o gün, değilse null
  const secOfDay = ts => { const [h, m, s] = ts.slice(11, 19).split(":").map(Number); return h * 3600 + m * 60 + (s || 0); };
  function mountHF() { filterButton($("#hflt"), hF, {sum: false, onApply: async () => { await hLoad(); return hItems.length; }}); }
  async function hLoad(d) {
    const today = ymd(new Date());
    if (d) { if (d > today) d = today; hF.set({...hF.s, preset: d === today ? "bugun" : "custom", d1: d, d2: d}); mountHF(); }
    const [a, b] = Filter.days(hF.s);
    hDay = a && a === b ? a : null;
    hItems = await GET(`/api/gecisler?limit=5000&${hF.qs()}`);
    const ref = b || today;
    $("#hPick").value = hDay || ""; $("#hNext").disabled = ref >= today; $("#hPrev").disabled = !!hDay && hDay <= minDay();
    const n = c => hItems.filter(p => p.camera === c.id && p.status !== "arac_degil").length;
    const span = hDay ? "" : ` · ${a || b ? `${a ? fmtD(a) : "…"} – ${b ? fmtD(b) : "…"}` : "tüm günler"} üst üste`;
    $("#hInfo").textContent = `${hItems.length}${hItems.length >= 5000 ? "+ (ilk 5000)" : ""} geçiş${span} · ${CAMS.map(c => `${c.name} ${n(c)}`).join(" · ")}`;
    hRender();
    await Promise.all([homeCounts().catch(() => {}),   // sayfadaki tüm sayılar ve saatlik grafik aynı süzgeçle
      feed?.reload(!d).catch(() => {})]);            // gün değiştiyse "Yükleniyor", tazelemede sessiz
  }
  function hRender() {
    const svg = $("#hstrip"); if (!svg) return;
    const W = Math.max(300, svg.clientWidth), H = 96, mid = 40, day = 86400;
    const X = s => s / day * W;
    const step = [3600, 7200, 10800, 21600].find(st => W * st / day >= 64) || 21600;
    let out = `<rect x="0" y="0" width="${W}" height="${H}" fill="transparent"/>`;
    if (hF.s.t1 || hF.s.t2) {   // saat süzgeci: aralık dışındaki saatler soluk
      const hm = v => { const [h, m] = v.split(":").map(Number); return h * 3600 + m * 60; };
      const a = hm(hF.s.t1 || "00:00"), b = hF.s.t2 && hF.s.t2 !== "00:00" ? hm(hF.s.t2) : day;
      const dim = (x1, x2) => x2 > x1 ? `<rect x="${X(x1)}" y="0" width="${X(x2) - X(x1)}" height="${mid * 2}" fill="var(--line)" opacity=".35"/>` : "";
      out += a < b ? dim(0, a) + dim(b, day) : dim(b, a);   // a > b: gece aralığı (ör. 19–07)
    }
    for (let t = step; t < day; t += step) {
      out += `<line x1="${X(t)}" x2="${X(t)}" y1="6" y2="${mid * 2 - 6}" stroke="var(--line)"/>`;
      out += `<text x="${X(t)}" y="${H - 8}" font-size="11" text-anchor="middle" fill="var(--muted)">${String(t / 3600).padStart(2, "0")}:00</text>`;
    }
    out += `<line x1="0" x2="${W}" y1="${mid}" y2="${mid}" stroke="var(--color-icon)"/><text x="2" y="12" font-size="11" fill="var(--entry)">giriş</text><text x="2" y="${mid * 2 - 2}" font-size="11" fill="var(--exit)">çıkış</text>`;
    for (const p of hItems) {
      const s = secOfDay(p.ts);
      const x = X(s), y = p.direction === "entry" ? mid - 18 : mid + 18;
      if (p.status === "arac_degil") { out += `<g data-id="${p.id}"><path d="M${x - 4},${y - 4}L${x + 4},${y + 4}M${x + 4},${y - 4}L${x - 4},${y + 4}" stroke="var(--color-icon)" stroke-width="2"/><circle cx="${x}" cy="${y}" r="7" fill="transparent"/></g>`; continue; }
      const filled = ["dogrulandi", "elle", "otomatik"].includes(p.status) && typeKnown(p), col = color(p.type);
      const stroke = p.status === "soru" ? "var(--warn)" : filled ? col : "var(--color-icon)";
      out += `<g data-id="${p.id}">${camMark(camIdx[p.camera] ?? 0, x, y, 6, filled ? col : "var(--panel)", stroke)}</g>`;
    }
    if (hDay === ymd(new Date())) {   // şimdi çizgisi; ilerisi soluk
      const xn = X((Date.now() - new Date(`${hDay}T00:00:00`).getTime()) / 1000);
      out += `<rect x="${xn}" y="0" width="${Math.max(0, W - xn)}" height="${mid * 2}" fill="var(--line)" opacity=".25"/><line x1="${xn}" x2="${xn}" y1="0" y2="${mid * 2}" stroke="var(--brand)" stroke-width="2"/>`;
    }
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.innerHTML = out;
  }
  const hsvg = $("#hstrip"), htip = $("#tip");
  hsvg.addEventListener("click", e => {
    const m = e.target.closest("[data-id]"); if (!m) return;
    const p = hItems.find(i => i.id === +m.dataset.id); if (p) location.hash = `#/kamera/${encodeURIComponent(p.camera)}?gecis=${p.id}`;
  });
  hsvg.addEventListener("mousemove", e => {
    const m = e.target.closest("[data-id]"), p = m && hItems.find(i => i.id === +m.dataset.id);
    if (!p) { htip.style.display = "none"; return; }
    const sug = hasSuggestion(p) && (!p.type || p.type === "bilinmiyor") ? ` (öneri: ${title(p.system_type)}, ${accTxt(p.system_type_conf)})` : "";
    htip.textContent = `${camName(p.camera)} · ${hDay ? "" : fmtD(p.ts.slice(0, 10)) + " "}${hms(p.ts)} · ${DIR[p.direction]} · ${p.status === "arac_degil" ? "araç değil" : title(p.type) + sug}`;
    htip.style.display = "block"; htip.style.left = (e.clientX + 12) + "px"; htip.style.top = (e.clientY + 12) + "px";
  });
  hsvg.addEventListener("mouseleave", () => htip.style.display = "none");
  // Gün düğmeleri: tek gün seçiliyse bir gün ileri/geri; aralık seçiliyse aralığın son gününden başlar.
  const hRef = () => hDay || Filter.days(hF.s)[1] || ymd(new Date());
  $("#hPrev").addEventListener("click", () => hLoad(addDays(hRef(), hDay ? -1 : 0)));
  $("#hNext").addEventListener("click", () => hLoad(addDays(hRef(), 1)));
  $("#hToday").addEventListener("click", () => hLoad(ymd(new Date())));
  $("#hPick").addEventListener("change", e => { if (e.target.value) hLoad(e.target.value); });
  const onHomeResize = () => hRender(); window.addEventListener("resize", onHomeResize);
  mountHF();
  await hLoad();
  feed = await mountFeed($("#hfeed"), hF, {title: "Son geçişler", counts: [25, 50, 100], countKey: "ana", noFilter: true, untilEnd: true}).catch(() => null);
  clearInterval(viewHome.timer);
  // 10 sn'de bir tazeleme; sekme arka plandayken yapılmaz (gereksiz istek olmasın), dönünce hemen yapılır.
  let ticking = false;
  viewHome.tick = async () => {
    if (ticking || document.hidden) return;
    ticking = true;
    try { await homeTick(); } finally { ticking = false; }
  };
  viewHome.timer = setInterval(() => viewHome.tick(), 10000);
  async function homeTick() {   // canlı sayım rozetleri
    const l = await liveStates();
    l.forEach(st => { const el = document.querySelector(`.lcrow[data-lc="${CSS.escape(st.camera)}"]`); if (el) el.innerHTML = lcBadge(st); });
    // Süzgeç bugünü kapsıyorsa yeni geçişleri al (şerit + tüm sayılar); değilse yalnızca sayıları tazele
    // (geçmiş günün soruları cevaplandıkça bekleyen/doğrulanmış sayıları değişir).
    const [, hb] = Filter.days(hF.s);
    if (!hb || hb >= ymd(new Date())) await hLoad().catch(() => {}); else await homeCounts().catch(() => {});
  }
  return {cleanup: () => {
    clearInterval(viewHome.timer); viewHome.tick = null; clearTimeout(homeHide);
    document.removeEventListener("visibilitychange", onHomeVis); window.removeEventListener("resize", onHomeResize);
    $("#tip").style.display = "none";
    camImgs.forEach(i => { i.removeAttribute("src"); });   // MJPEG bağlantısını kapat
  }};
}
// Ortak geçiş şeridinde kameranın işareti: 0 daire, 1 kare, 2 baklava, 3 üçgen (renk türü gösterir).
function camMark(i, x, y, r, fill, stroke) {
  const a = `fill="${fill}" stroke="${stroke}" stroke-width="2"`;
  switch (i % 4) {
    case 1: return `<rect x="${x - r}" y="${y - r}" width="${2 * r}" height="${2 * r}" rx="1.5" ${a}/>`;
    case 2: return `<path d="M${x},${y - r - 1}L${x + r + 1},${y}L${x},${y + r + 1}L${x - r - 1},${y}Z" ${a}/>`;
    case 3: return `<path d="M${x},${y - r - 1}L${x + r + 1},${y + r}L${x - r - 1},${y + r}Z" ${a}/>`;
    default: return `<circle cx="${x}" cy="${y}" r="${r}" ${a}/>`;
  }
}
// Ana sayfa kamera kartının canlı akışı: yetki varsa ve kaynak canlıysa /canli/<id>, yoksa "" (anlık kare kalır).
// Kaynak türünün kısa adı (izleme ekranı köşesi).
const SRC_SHORT = {luxriot: "Luxriot", hikvision: "Hikvision", dahua: "Dahua", onvif: "ONVIF", rtsp: "RTSP"};
const homeLiveUrl = id => can("canli") ? ((CAMS.find(x => x.id === id) || {}).live_url || "") : "";

// ============================================================ geçiş takibi
/* Geçişlerin ayrıntılı incelenmesi. Her kartın kendi süzgeci vardır:
   - Saat ve tür dağılımı: hangi saatlerde hangi türler geçti (giriş/çıkış ayrımıyla)
   - Kameralara göre: hangi kameradan hangi türde kaç giriş/çıkış
   - Geçiş listesi: tek tek geçişler, görselleriyle */
async function viewTracking() {
  $("#view").innerHTML = `
  <div class="pagehead"><h2><span class="hic">${icon("tag")}</span>Geçiş takibi</h2>
    <div class="daynav"><span id="tflt"></span><button class="btn sm" id="tPrev" type="button" title="Önceki gün">◀</button>
      <input type="date" id="tPick" aria-label="Gün" min="${minDay()}" max="${ymd(new Date())}"><button class="btn sm" id="tNext" type="button" title="Sonraki gün">▶</button>
      <button class="btn sm" id="tToday" type="button">Bugün</button></div></div>
  <div class="track">
    <div class="card twide" id="heat"><h2>Saat ve tür dağılımı <span class="r" id="hsub"></span></h2><div id="hbody"><div class="empty">Yükleniyor…</div></div></div>
    <div class="card twide hidden" id="bycam"><h2>Kameralara göre giriş ve çıkış <span class="r" id="csub"></span></h2><div id="cbody"><div class="empty">Yükleniyor…</div></div></div>
    <div class="card feed twide hidden" id="feed"></div>
  </div>`;
  // Tek süzgeç: sayfanın başındadır, üç kartı da (saat-tür, kameralar, geçiş listesi) etkiler.
  const hF = new Filter("takip", {preset: "7"}), cF = hF;
  let feed = null;
  const order = [...CLASSES.filter(c => c.kind === "arac").map(c => c.name), "bilinmiyor"];

  async function heat() {
    const s = await GET(`/api/ozet?${hF.qs()}`);
    const cell = {}, types = new Set();   // saat -> tür -> [giriş, çıkış]
    s.cameras.forEach(c => (c.hourly_type || []).forEach((m, h) => Object.entries(m).forEach(([t, [e, x]]) => {
      types.add(t); cell[h] = cell[h] || {}; const v = cell[h][t] = cell[h][t] || [0, 0]; v[0] += e; v[1] += x;
    })));
    const cols = [...order.filter(t => types.has(t)), ...[...types].filter(t => !order.includes(t))];
    const tot = (h, t) => { const v = (cell[h] || {})[t]; return v ? v[0] + v[1] : 0; };
    const hours = Object.keys(cell).map(Number);
    const total = hours.reduce((a, h) => a + cols.reduce((b, t) => b + tot(h, t), 0), 0);
    $("#hsub").textContent = `${total} geçiş`;
    if (!total) { $("#hbody").innerHTML = `<div class="empty">Bu süzgeçlerle geçiş yok. Filtreden tarih ya da saat aralığını genişletin.</div>`; return 0; }
    // Gösterilen saatler: seçilen gün içi aralık; yoksa ilk ve son geçiş saati (±1).
    let hs;
    if (hF.s.t1 || hF.s.t2) {
      const a = +(hF.s.t1 || "00:00").slice(0, 2), b = hF.s.t2 ? Math.ceil((+hF.s.t2.slice(0, 2) * 60 + +hF.s.t2.slice(3)) / 60) : 24;
      hs = a < b ? Array.from({length: b - a}, (_, i) => a + i) : [...Array.from({length: 24 - a}, (_, i) => a + i), ...Array.from({length: b}, (_, i) => i)];
    } else { const lo = Math.max(0, Math.min(...hours) - 1), hi = Math.min(23, Math.max(...hours) + 1); hs = Array.from({length: hi - lo + 1}, (_, i) => lo + i); }
    const max = Math.max(1, ...hs.flatMap(h => cols.map(t => tot(h, t))));
    const colTot = t => hs.reduce((a, h) => a + tot(h, t), 0);
    const rowTot = h => cols.reduce((a, t) => { const v = (cell[h] || {})[t] || [0, 0]; return [a[0] + v[0], a[1] + v[1]]; }, [0, 0]);
    const td = (h, t) => {
      const v = (cell[h] || {})[t]; if (!v || !(v[0] + v[1])) return `<td class="hz">·</td>`;
      const k = (v[0] + v[1]) / max;
      return `<td style="--k:${(0.12 + 0.88 * k).toFixed(2)}" title="${pad2(h)}:00–${pad2((h + 1) % 24)}:00 · ${esc(title(t))}: ${v[0]} giriş, ${v[1]} çıkış">
        <b>${v[0] + v[1]}</b><small><span class="dir-entry">↙${v[0]}</span> <span class="dir-exit">↗${v[1]}</span></small></td>`;
    };
    $("#hbody").innerHTML = `<div class="heatwrap"><table class="heat"><thead><tr><th>Saat</th>
      ${cols.map(t => `<th>${vicon(t, 15)}<span>${esc(title(t))}</span></th>`).join("")}<th>Toplam</th></tr></thead><tbody>
      ${hs.map(h => { const [e, x] = rowTot(h); return `<tr><th>${pad2(h)}:00</th>${cols.map(t => td(h, t)).join("")}
        <td class="tot"><b>${e + x}</b><small><span class="dir-entry">↙${e}</span> <span class="dir-exit">↗${x}</span></small></td></tr>`; }).join("")}
      </tbody><tfoot><tr><th>Toplam</th>${cols.map(t => `<td class="tot"><b>${colTot(t)}</b></td>`).join("")}<td class="tot"><b>${total}</b></td></tr></tfoot></table></div>
      <div class="note">Her hücrede toplam geçiş ve altında <span class="dir-entry">↙ giriş</span> / <span class="dir-exit">↗ çıkış</span>. Renk koyulaştıkça yoğunluk artar.
        Araç olmadığı doğrulanan ve cevap bekleyen kayıtlar sayılmaz.</div>`;
    return total;
  }

  async function byCam() {
    const s = await GET(`/api/ozet?${cF.qs()}`);
    const total = s.cameras.reduce((a, c) => a + c.entry + c.exit, 0);
    $("#csub").textContent = `${total} geçiş`;
    if (!s.cameras.length) { $("#cbody").innerHTML = `<div class="empty">Kamera seçilmedi.</div>`; return 0; }
    const max = Math.max(1, ...s.cameras.flatMap(c => Object.values(c.by_type || {}).flatMap(v => v)));
    const typesOf = c => [...order.filter(t => (c.by_type || {})[t]), ...Object.keys(c.by_type || {}).filter(t => !order.includes(t))];
    $("#cbody").innerHTML = `<div class="camsplit">${s.cameras.map(c => `
      <section class="cs"><header><b>${esc(c.name)}</b><span class="muted">${esc((CAMS.find(x => x.id === c.id) || {}).location || "")}</span>
        <a class="btn sm ter" href="#/kamera/${esc(c.id)}">Kamera ekranı</a></header>
        <div class="cs-k"><div><span>Giriş</span><b class="dir-entry">${c.entry}</b></div><div><span>Çıkış</span><b class="dir-exit">${c.exit}</b></div>
          <div><span>Net</span><b>${c.entry - c.exit > 0 ? "+" : ""}${c.entry - c.exit}</b></div></div>
        ${typesOf(c).length ? `<div class="cs-t">${typesOf(c).map(t => { const [e, x] = c.by_type[t]; return `<div class="cs-r">
          <span class="cs-n">${vicon(t, 15)}${esc(title(t))}</span>
          <span class="cs-b"><i class="in" style="width:${(e / max * 100).toFixed(1)}%"></i><em class="dir-entry">${e}</em></span>
          <span class="cs-b"><i class="out" style="width:${(x / max * 100).toFixed(1)}%"></i><em class="dir-exit">${x}</em></span></div>`; }).join("")}
          <div class="cs-r cs-h"><span></span><span>↙ Giriş</span><span>↗ Çıkış</span></div></div>`
          : `<div class="empty sm">Bu süzgeçlerle geçiş yok.</div>`}
      </section>`).join("")}</div>`;
    return total;
  }

  // Gün düğmeleri (ana sayfadaki gibi): süzgecin tarihini o güne ayarlar; aralık seçiliyse aralığın son gününden başlar.
  const paintDay = () => {
    const [a, b] = Filter.days(hF.s), today = ymd(new Date());
    $("#tPick").value = a && a === b ? a : ""; $("#tNext").disabled = (b || today) >= today; $("#tPrev").disabled = !!a && a === b && a <= minDay();
  };
  const reloadAll = async () => { paintDay(); const [n] = await Promise.all([heat(), byCam(), feed?.reload()]); return n; };
  const fb = filterButton($("#tflt"), hF, {sum: false, onApply: reloadAll});
  const goDay = d => {
    const today = ymd(new Date()); if (d > today) d = today;
    hF.set({...hF.s, preset: d === today ? "bugun" : "custom", d1: d, d2: d}); fb.refresh(); return reloadAll();
  };
  const tRef = () => { const [a, b] = Filter.days(hF.s); return {one: a && a === b, ref: b || ymd(new Date())}; };
  $("#tPrev").addEventListener("click", () => { const {one, ref} = tRef(); goDay(addDays(ref, one ? -1 : 0)); });
  $("#tNext").addEventListener("click", () => goDay(addDays(tRef().ref, 1)));
  $("#tToday").addEventListener("click", () => goDay(ymd(new Date())));
  $("#tPick").addEventListener("change", e => { if (e.target.value) goDay(e.target.value); });
  paintDay();
  [, , feed] = await Promise.all([heat(), byCam(), mountFeed($("#feed"), hF, {noFilter: true})]);
  // Alttaki kartlar üstteki tablo dolduktan sonra birlikte görünür; böylece yüklenirken aşağı kaymazlar.
  $("#bycam")?.classList.remove("hidden"); $("#feed")?.classList.remove("hidden");
}

// ============================================================ geçiş listesi
/* Tek tek geçişler: görsel, saat-tarih, tür, yön, kamera. Kart kendi süzgecini taşır. Tıklayınca görsel açılır. */
/* o.counts: "son N geçiş" seçimi (ör. [25, 50, 100]; seçim o.countKey ile tarayıcıda saklanır).
   o.noFilter: kartın kendi süzgeç düğmesi yok (ana sayfada süzgeç sayfanındır). o.title: kart başlığı.
   o.untilEnd: aralığın başlangıcı yok sayılır; seçili aralığın sonuna kadarki en son geçişler gelir
   (ana sayfa: bugün henüz geçiş yoksa dünün son geçişleri görünür). */
async function mountFeed(box, flt, o = {}) {
  const LS = o.countKey ? "liman-liste-adet:" + o.countKey : "";
  let count = 0;
  if (o.counts) { count = o.counts[0]; try { const v = +localStorage.getItem(LS); if (o.counts.includes(v)) count = v; } catch {} }
  box.innerHTML = `<h2>${esc(o.title || "Geçiş listesi")} <span id="ffs"></span>
      ${o.counts ? `<span class="seg sm" id="fcount" role="group" aria-label="Gösterilen geçiş sayısı">${o.counts.map(n =>
        `<button type="button" data-n="${n}">Son ${n}</button>`).join("")}</span>` : ""}<span class="r" id="fsub"></span></h2>
    <div class="flist" id="flist"><div class="empty">Yükleniyor…</div></div>
    <dialog id="fdlg" class="fdlg"></dialog>`;
  let rows = [], sig = "";
  const limit = () => count || 2000;
  const typeKey = p => p.status === "arac_degil" ? "arac_degil" : (p.type || "bilinmiyor");
  // quiet: arka plan tazelemesi; "Yükleniyor" gösterilmez, liste değişmediyse yeniden çizilmez (görseller titremez).
  async function load(quiet) {
    if (quiet !== true) { $("#flist").innerHTML = `<div class="empty">Yükleniyor…</div>`; sig = ""; }
    const p = new URLSearchParams(flt.qs());
    if (o.untilEnd) p.delete("baslangic");
    rows = await GET(`/api/gecisler?yeni=1&limit=${limit()}&${p}`);
    const s = rows.map(p => `${p.id}:${p.status}:${p.type}:${p.direction}:${p.ts}`).join("|");
    if (s !== sig) { sig = s; render(); }
    return rows.length;
  }
  if (o.counts) {
    const paint = () => box.querySelectorAll("#fcount button").forEach(b => b.classList.toggle("on", +b.dataset.n === count));
    paint();
    $("#fcount").addEventListener("click", e => {
      const b = e.target.closest("button[data-n]"); if (!b || +b.dataset.n === count) return;
      count = +b.dataset.n; try { localStorage.setItem(LS, count); } catch {}
      paint(); load();
    });
  }
  function render() {
    $("#fsub").textContent = count ? `son ${rows.length} geçiş` : `${rows.length}${rows.length >= 2000 ? "+" : ""} geçiş`;
    if (!rows.length) { $("#flist").innerHTML = `<div class="empty">${o.untilEnd ? "Seçili günün sonuna kadar kayıtlı geçiş yok." : "Bu süzgeçlerle geçiş yok."}</div>`; return; }
    let day = "";
    $("#flist").innerHTML = rows.map(p => {
      const d = p.ts.slice(0, 10), head = d !== day ? `<div class="fday">${esc(fmtDay(d))}</div>` : ""; day = d;
      const tk = typeKey(p);
      return `${head}<button type="button" class="fitem" data-id="${p.id}">
        ${p.crop ? `<img src="${esc(p.crop)}" alt="" loading="lazy">` : `<span class="noimg">${p.img_denied ? "yetki yok" : "görüntü yok"}</span>`}
        <span class="ft"><b>${hms(p.ts)}</b><small>${esc(fmtDay(d))}</small></span>
        <span class="fty">${vicon(tk === "arac_degil" ? "kus_hayvan" : tk, 18)}<span>${esc(tk === "arac_degil" ? "Araç değil" : title(p.type))}</span></span>
        <span class="fdir dir-${p.direction}">${p.direction === "entry" ? "↙" : "↗"} ${DIR[p.direction]}</span>
        <span class="fcam"><span class="hic">${icon("cam")}</span>${esc(camName(p.camera))}</span>
        <span class="st ${p.status}">${STATUS[p.status] || esc(p.status)}</span>
      </button>`;
    }).join("");
  }
  function open(id) {
    const p = rows.find(x => x.id === id); if (!p) return;
    const tk = typeKey(p), dlg = $("#fdlg");
    dlg.innerHTML = `<div class="fdbox">
      <div class="fdhead"><b>${vicon(tk === "arac_degil" ? "kus_hayvan" : tk, 20)}${esc(tk === "arac_degil" ? "Araç değil" : title(p.type))}</b>
        <button type="button" class="btn sm" id="fdclose" aria-label="Kapat">Kapat</button></div>
      ${p.img ? `<img class="fdimg" src="${esc(p.img)}" alt="Geçiş anının tam karesi">` : `<div class="empty">${p.img_denied ? "Görüntüyü görmek için \"Kayıt izleme\" yetkisi gerekir" : "Görüntü yok (elle eklenmiş)"}</div>`}
      <div class="fdmeta">
        <span><small>Saat</small><b>${esc(fmtDT(p.ts))}</b></span>
        <span><small>Yön</small><b class="dir-${p.direction}">${DIR[p.direction]}</b></span>
        <span><small>Kamera</small><b>${esc(camName(p.camera))}</b></span>
        <span><small>Durum</small><b>${STATUS[p.status] || esc(p.status)}</b></span>
        ${p.crop ? `<img class="fdcrop" src="${esc(p.crop)}" alt="Teknenin yakın görüntüsü">` : ""}
      </div>
      <div class="fdacts"><a class="btn pri" href="#/kamera/${esc(p.camera)}?gecis=${p.id}">Kamera ekranında aç</a></div>
    </div>`;
    dlg.showModal();
    $("#fdclose").addEventListener("click", () => dlg.close());
    dlg.addEventListener("click", e => { if (e.target === dlg) dlg.close(); }, {once: true});
    dlg.querySelector(".fdacts a").addEventListener("click", () => dlg.close());
  }
  $("#flist").addEventListener("click", e => { const b = e.target.closest(".fitem"); if (b) open(+b.dataset.id); });
  if (!o.noFilter) filterButton($("#ffs"), flt, {onApply: load});
  await load();
  return {reload: load};
}

// Türe göre giriş/çıkış: her kamera ayrı sütun, en sağda toplam.
function typeTable(cams, span) {
  const order = [...CLASSES.filter(c => c.kind === "arac").map(c => c.name), "bilinmiyor"];
  const seen = new Set(cams.flatMap(c => Object.keys(c.by_type || {})));
  const types = [...order.filter(t => seen.has(t)), ...[...seen].filter(t => !order.includes(t)).sort()];
  const get = (c, t) => (c.by_type || {})[t] || [0, 0];
  const tot = t => cams.reduce((a, c) => [a[0] + get(c, t)[0], a[1] + get(c, t)[1]], [0, 0]);
  const n = v => v ? v : `<span class="z">0</span>`;
  const camSum = c => types.reduce((a, t) => [a[0] + get(c, t)[0], a[1] + get(c, t)[1]], [0, 0]);
  const all = types.reduce((a, t) => [a[0] + tot(t)[0], a[1] + tot(t)[1]], [0, 0]);
  const row = (label, cells, total, cls = "") => `<tr class="${cls}"><th scope="row">${label}</th>${cells.map(([e, x]) =>
    `<td class="dir-entry">${n(e)}</td><td class="dir-exit">${n(x)}</td>`).join("")}
    <td class="dir-entry tot">${n(total[0])}</td><td class="dir-exit">${n(total[1])}</td><td class="sum">${n(total[0] + total[1])}</td></tr>`;
  const body = types.length ? types.map(t => row(`${vicon(t)}${esc(title(t))}`,
    cams.map(c => get(c, t)), tot(t), t === "bilinmiyor" ? "muted" : "")).join("")
    : `<tr><td colspan="${cams.length * 2 + 4}" class="muted">Kayıt yok.</td></tr>`;
  return `<div class="card"><h2>Türe göre giriş / çıkış <span class="r">${esc(span)}</span></h2>
    <div class="tbl"><table class="ttable"><thead>
      <tr><th rowspan="2">Tür</th>${cams.map(c => `<th colspan="2" class="grp">${esc(c.name)}</th>`).join("")}<th colspan="3" class="grp tot">Toplam</th></tr>
      <tr>${cams.map(() => `<th>Giriş</th><th>Çıkış</th>`).join("")}<th class="tot">Giriş</th><th>Çıkış</th><th>Toplam</th></tr></thead>
    <tbody>${body}</tbody>
    ${types.length ? `<tfoot>${row("Toplam", cams.map(camSum), all)}</tfoot>` : ""}</table></div>
    <div class="note">Doğrulanmamış kayıtlar sistemin belirlediği türle sayılır; türü belirlenemeyenler "${esc(title("bilinmiyor"))}" satırındadır.</div></div>`;
}
// Saatlik grafik: her saatte yan yana iki çubuk (sol giriş, sağ çıkış), türlere göre yığılmış.
function drawHourly(svg, cams) {
  const order = [...CLASSES.filter(c => c.kind === "arac").map(c => c.name), "bilinmiyor"];
  const hours = Array.from({length: 24}, (_, i) => {
    const m = {};
    for (const c of cams) for (const [t, [e, x]] of Object.entries((c.hourly_type || [])[i] || {})) {
      m[t] = m[t] || [0, 0]; m[t][0] += e; m[t][1] += x;
    }
    return m;
  });
  const tot = m => Object.values(m).reduce((a, [e, x]) => [a[0] + e, a[1] + x], [0, 0]);
  const used = hours.map((m, i) => { const [e, x] = tot(m); return e + x ? i : -1; }).filter(i => i >= 0);
  const lo = used.length ? Math.max(0, used[0] - 1) : 6, hi = used.length ? Math.min(23, used[used.length - 1] + 1) : 20;
  const seen = new Set(hours.flatMap(m => Object.keys(m)));
  const types = [...order.filter(t => seen.has(t)), ...[...seen].filter(t => !order.includes(t))];
  const W = Math.max(300, svg.clientWidth), H = 220, top = 18, base = 186, left = 28;
  const max = Math.max(1, ...hours.map(m => Math.max(...tot(m))));
  const step = max <= 5 ? 1 : max <= 10 ? 2 : max <= 25 ? 5 : 10, ymax = Math.ceil(max / step) * step;
  const Y = v => base - v / ymax * (base - top);
  const n = hi - lo + 1, bw = (W - left) / n, w = Math.max(6, Math.min(22, bw * .3));
  let out = "";
  for (let v = 0; v <= ymax; v += step) out += `<line x1="${left}" x2="${W}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--color-border)"${v ? ' stroke-dasharray="3 4"' : ""}/>
    <text x="${left - 6}" y="${Y(v) + 4}" font-size="10" text-anchor="end" fill="var(--muted)">${v}</text>`;
  for (let i = lo; i <= hi; i++) {
    const cx = left + (i - lo) * bw + bw / 2, m = hours[i];
    [[0, cx - w - 1, "giriş"], [1, cx + 1, "çıkış"]].forEach(([k, x, word]) => {
      let y = base, sumk = 0;
      for (const t of types) {
        const v = (m[t] || [0, 0])[k]; if (!v) continue;
        const h = v / ymax * (base - top); y -= h; sumk += v;
        out += `<rect x="${x}" y="${y}" width="${w}" height="${h}" fill="${color(t)}"${k ? ' fill-opacity=".5"' : ""}><title>${pad2(i)}:00 ${word} · ${esc(title(t))}: ${v}</title></rect>`;
      }
      if (sumk) out += `<text x="${x + w / 2}" y="${y - 4}" font-size="10" font-weight="700" text-anchor="middle" fill="${k ? "var(--exit)" : "var(--entry)"}">${sumk}</text>`;
    });
    out += `<text x="${cx}" y="${H - 6}" font-size="11" text-anchor="middle" fill="var(--muted)">${pad2(i)}:00</text>`;
  }
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.innerHTML = out;
  const lg = document.getElementById("chartLegend");
  if (lg) lg.innerHTML = types.map(t => `<span><i style="background:${color(t)}"></i>${esc(title(t))}</span>`).join("") +
    `<span class="sp">Her saatte sol çubuk <b class="dir-entry">giriş</b>, sağdaki açık çubuk <b class="dir-exit">çıkış</b></span>`;
}
// Halka gösterge (referanstaki istatistik halkaları gibi).
function accRow(label, n, of, help, grade = true) {
  // grade: oran bir kalite ölçüsüyse çubuk rengi düşük değerde sarı/kırmızıya döner (kapsama oranı için kapalı)
  const has = of > 0, f = has ? Math.max(0, Math.min(1, n / of)) : 0, pct = Math.round(f * 100);
  const lvl = !has ? "acc-none" : !grade || f >= 0.95 ? "" : f >= 0.8 ? "acc-mid" : "acc-low";
  return `<div class="accr ${lvl}" title="${esc(help)}"><span class="accl">${esc(label)}</span>
    <b>${has ? `%${pct}` : "—"}</b>
    <i class="accbar" role="img" aria-label="${esc(label)}: ${has ? `yüzde ${pct}` : "veri yok"}"><i style="width:${pct}%"></i></i>
    <small>${has ? `${n.toLocaleString("tr-TR")} / ${of.toLocaleString("tr-TR")}` : "kontrol edilen kayıt yok"}</small></div>`;
}
function rowHtml(p, withCam, withDate) {
  const sw = p.type === "bilinmiyor" ? "" : vicon(p.type);
  return `<tr data-id="${p.id}" data-cam="${esc(p.camera)}"><td>${withDate ? esc(fmtDT(p.ts)) : hms(p.ts)}</td>${withCam ? `<td>${esc(camName(p.camera))}</td>` : ""}
    <td class="dir-${p.direction}">${DIR[p.direction]}</td><td class="${p.type === "bilinmiyor" ? "muted" : ""}">${sw}${esc(title(p.type))}</td>
    ${withCam ? "" : `<td title="${p.certain ? "Kullanıcı doğruladı" : "Sistemin güveni " + (p.confidence ?? "–")}">${confLevel(p)}</td>`}<td><span class="st ${p.status}">${STATUS[p.status] || esc(p.status)}</span></td></tr>`;
}

// ============================================================== soru kartı
/* Ortak soru/düzeltme kartı. opts.onDone(p) cevap sonrası, opts.onSkip() atla. */
function questionCard(box, p, opts = {}) {
  if (!p) { box.innerHTML = `<div class="empty">${opts.emptyText || "Bekleyen soru yok."}</div>`; return {}; }
  const cam = CAMS.find(c => c.id === p.camera) || {};
  const vessel = CLASSES.filter(c => c.kind === "arac"), neg = CLASSES.filter(c => c.kind === "arac_degil");
  const editable = p.status === "soru" ? can("dogrulama") : can("duzeltme");
  // Enter ile onaylanacak tür: soru bekleyende sistemin önerisi, otomatik sayımda sistemin saydığı tür.
  const S = p.status === "soru" && hasSuggestion(p) ? {name: p.system_type, conf: p.system_type_conf}
    : p.status === "otomatik" && p.type && p.type !== "bilinmiyor"
      ? {name: p.type, conf: p.system_type === p.type ? p.system_type_conf : null} : null;
  // Geniş alanda görüntü solda, cevaplar sağda (aşağı-yukarı kaydırmadan cevaplanır); dar alanda alt alta.
  box.innerHTML = `<div class="q${editable ? "" : " ro"}"><div class="qmedia">
    ${p.crop ? `<img class="crop" src="${esc(p.crop)}" alt="Geçen aracın yakın görüntüsü">`
      : `<div class="crop empty">${p.image_deleted ? "Görüntü silindi (bozuk)" : p.img_denied ? "Görüntüyü görmek için \"Kayıt izleme\" yetkisi gerekir" : p.bbox ? "Görüntü yok" : "Görüntü yok (elle eklenmiş)"}</div>`}
    ${editable && can("goruntu_silme") && p.crop ? `<button class="btn imgdel" type="button" data-x="imgdel" title="Bozuk görüntüyü sil (onay ister)">Görüntüyü sil</button>` : ""}
    ${askReason(p) ? `<p class="reason">${esc(askReason(p))}</p>` : ""}
    <div class="info"><div class="meta"><span><b>${esc(cam.name || p.camera)}</b></span><span>${esc(fmtDT(p.ts))}</span>
      <span class="dir-${p.direction}"><b>${DIR[p.direction]}</b>${p.direction !== p.system_direction ? " (düzeltildi)" : ""}</span>
      <span>${p.certain ? `Güven: <b>Kesin</b> (kullanıcı doğruladı)` : `Sistemin güveni: ${confLevel(p)}`}</span>
      <span>${STATUS[p.status] || ""}${p.verified_by ? " · " + esc(p.verified_by) : ""}${p.box_wrong ? " · çerçeve yanlış" : ""}</span></div>
      ${p.img ? `<img class="full" src="${esc(p.img)}" alt="Geçiş anının tam karesi">` : "<span></span>"}</div></div>
    ${editable ? `<div class="qans"><h3>Bu ne? Araç türü</h3>
    <div class="grid">${vessel.map(c => {
      const sug = S && S.name === c.name;
      return `<button class="ans ${p.type === c.name && p.status === "dogrulandi" ? "on" : ""}${sug ? " sug" : ""}" data-a="${esc(c.name)}"${sug ? ` title="${p.status === "otomatik" ? "Sistemin saydığı tür" : "Sistemin önerisi"} (Enter). ${esc(accTip(S.conf))}"` : ""}><kbd>${esc(c.key)}</kbd>${vicon(c.name)}${esc(c.title)}${sug ? `<em class="sugp">${accTxt(S.conf)}</em>` : ""}</button>`;
    }).join("")}</div>
    <h3>Araç değil</h3>
    <div class="grid">${neg.map(c => `<button class="ans ${p.type === c.name ? "on" : ""}" data-a="${esc(c.name)}"><kbd>${esc(c.key.toUpperCase())}</kbd>${vicon(c.name)}${esc(c.title)}</button>`).join("")}</div>
    <div class="acts"><button class="ans" data-a="yon_yanlis"><kbd>Y</kbd>Yön yanlış</button><button class="ans" data-a="kutu_yanlis" title="Çerçeve tekneyi tam içine almıyor"><kbd>K</kbd>Çerçeve yanlış</button>
      <button class="ans" data-x="skip"><kbd>␣</kbd>Atla</button><button class="ans" data-x="undo"><kbd>Z</kbd>Geri al</button></div></div>` : ""}
  </div>`;
  // Görüntü gelmezse (kayıt cihazında artık yok ya da cihaza ulaşılamadı) siyah kutu yerine açıklama.
  box.querySelector("img.crop")?.addEventListener("error", e => {
    e.target.outerHTML = `<div class="crop empty">Görüntü alınamadı: kayıt cihazında bu saat yok (arşivden silinmiş) ya da cihaza ulaşılamadı.</div>`;
  });
  box.querySelector("img.full")?.addEventListener("error", e => e.target.remove());
  let busy = false;
  async function send(answer) {
    if (busy || !editable) return; busy = true;
    try {
      const r = await POST(`/api/gecisler/${p.id}/cevap`, {answer});
      toast(answer === "yon_yanlis" ? "Yön düzeltildi" : answer === "kutu_yanlis" ? "Çerçeve yanlış olarak işaretlendi"
        : r.status === "arac_degil" ? `${title(answer)}: sayımdan düşüldü` : title(answer));
      if (r.image_skipped === "kapali") {}   // eğitim verisi toplanmıyor (14.12.2026): kare beklenmez
      else if (r.image_skipped)   // kota: bilerek saklanmadı (hata değil)
        toast(r.image_skipped === "disk_siniri" ? "Etiket kaydedildi; eğitim kareleri üst sınırda, kare saklanmadı"
          : "Etiket kaydedildi; bu tür için bu ayın eğitim kotası dolu, kare saklanmadı");
      else if (r.image_saved === false && !["yon_yanlis", "kutu_yanlis"].includes(answer))
        toast("Etiket kaydedildi; kayıt cihazından kare alınamadığı için eğitim görüntüsü saklanamadı", true);
      opts.onDone?.(r, answer);
    }
    catch (e) { toast(e.message, true); } finally { busy = false; }
  }
  async function undo() {
    try { const r = await POST(`/api/gecisler/${p.id}/geri-al`); toast("Geri alındı"); opts.onDone?.(r, "undo"); }
    catch (e) { toast(e.message, true); }
  }
  async function delImage() {
    if (busy || !editable) return;
    const ok = await confirmDlg("Görüntü silinsin mi?",
      `${cam.name || p.camera} · ${fmtDT(p.ts)} geçişinin görüntüsü silinecek ve geçiş sayımdan çıkarılacak (${DIR[p.direction].toLowerCase()} sayısından düşer). `
      + `Kayıtlı eğitim karesi de silinir; görüntü geri alınamaz. Kayıt bir daha sorulmaz.`,
      "Sil");
    if (!ok) return;
    busy = true;
    try {
      const r = await DEL(`/api/gecisler/${p.id}/goruntu`);
      toast("Görüntü silindi; geçiş sayımdan çıkarıldı");
      opts.onDone?.(r, "imgdel");
    }
    catch (e) { toast(e.message, true); } finally { busy = false; }
  }
  box.querySelector(".q").addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.a) send(b.dataset.a); else if (b.dataset.x === "skip") opts.onSkip?.(); else if (b.dataset.x === "undo") undo();
    else if (b.dataset.x === "imgdel") delImage();
  });
  return {
    onKey(e) {
      if (!editable) return false;
      const k = e.key.toLowerCase(), c = CLASSES.find(x => x.key === k);
      if (c) { send(c.name); return true; }
      if (k === "enter" && S) { send(S.name); return true; }
      if (k === "y") { send("yon_yanlis"); return true; }
      if (k === "k") { send("kutu_yanlis"); return true; }
      if (k === "z") { undo(); return true; }
      if (k === " ") { opts.onSkip?.(); return true; }
      return false;
    }
  };
}

// ================================================================== sorular
async function viewQuestions() {
  const qF = new Filter("sorular");
  // Kuyruk: soru bekleyenler (varsayılan) ya da isteğe bağlı olarak sistemin sormadan saydıkları.
  let mode = "soru";
  try { if (localStorage.getItem("liman-sorular-kuyruk") === "otomatik" && can("duzeltme")) mode = "otomatik"; } catch {}
  $("#view").innerHTML = `<div class="qpage card"><h2>Doğrulama <span id="qflt"></span>
      ${can("duzeltme") ? `<span class="seg" id="qmode" role="group" aria-label="Gösterilen kayıtlar"><button type="button" data-m="soru">Soru bekleyenler</button><button type="button" data-m="otomatik" title="Sistemin emin olduğu için sormadan saydığı geçişler">Otomatik sayımlar</button></span>` : ""}
      <span class="r" id="qrem"></span></h2><div id="qbox"></div>
    <div class="note">Kısayollar: 1–8 tür · Q W E R araç değil · Y yön yanlış · K çerçeve yanlış · Enter önerilen türü onayla · Boşluk atla · Z geri al<br>
      Tür süzgeci, soru bekleyen kayıtlarda sistemin tahminine uygulanır (çoğu "Belirlenmedi"). Otomatik sayımlar isteğe bağlı kontroldür; cevaplanan kayıt doğrulanmış olur.</div></div>`;
  const skipped = [];
  let card = {}, last = null;
  async function next() {
    const r = await GET(`/api/sorular/sonraki?durum=${mode}&${qF.qs({noDir: true})}&${skipped.map(i => "atla=" + i).join("&")}`);
    $("#qrem").textContent = (mode === "otomatik" ? `${r.remaining} otomatik sayım` : `${r.remaining} soru`);
    $("#qrem").title = r.expired ? `${r.expired} kayıt, görüntüsü kayıt cihazının arşivinden silindiği için gösterilmiyor` : "";
    if (r.expired) $("#qrem").textContent += ` · ${r.expired} kaydın görüntüsü arşivden silinmiş`;
    show(r.passage);
    return r.remaining;
  }
  const paintMode = () => $$("#qmode button").forEach(b => b.classList.toggle("on", b.dataset.m === mode));
  $("#qmode")?.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b || b.dataset.m === mode) return;
    mode = b.dataset.m; skipped.length = 0; paintMode();
    try { localStorage.setItem("liman-sorular-kuyruk", mode); } catch {}
    next();
  });
  paintMode();
  function show(p) {
    last = p;
    card = questionCard($("#qbox"), p, {
      emptyText: mode === "otomatik" ? "Kontrol edilecek otomatik sayım yok." : "Bekleyen soru yok. Teşekkürler.",
      onDone: (r, a) => { if (a === "undo" || ["yon_yanlis", "kutu_yanlis"].includes(a)) show(r); else next(); },
      onSkip: () => { if (last) skipped.push(last.id); next(); },
    });
  }
  if (!can("dogrulama")) { $("#qbox").innerHTML = `<div class="empty">Bu sayfa için "Soruları cevaplama" izni gerekir.</div>`; return; }
  filterButton($("#qflt"), qF, {dir: false, onApply: () => { skipped.length = 0; return next(); }});
  await loadTypeCal();
  await next();
  return { onKey: e => { if (card.onKey?.(e)) e.preventDefault(); } };
}

// ================================================================ etiketler
/* Verilmiş etiketlerin gözden geçirilmesi: küçük resimler türe göre süzülür; seçilen kayıt
   sağdaki kartta düzeltilir (aynı cevap uç noktası; eğitim etiketi de güncellenir). */
async function viewLabels() {
  if (!can("duzeltme")) { $("#view").innerHTML = `<div class="empty">Bu sayfa için "Onaylı kaydı düzeltme" izni gerekir.</div>`; return; }
  const lF = new Filter("etiketler");
  let order = "yeni", kind = "hepsi";
  try { order = localStorage.getItem("liman-etiket-sira") === "eski" ? "eski" : "yeni"; } catch {}
  try { kind = ["dogrulanan", "otomatik"].includes(localStorage.getItem("liman-etiket-tur")) ? localStorage.getItem("liman-etiket-tur") : "hepsi"; } catch {}
  $("#view").innerHTML = `<div class="pagehead"><h2>Etiketler</h2><span id="lflt"></span>
    <div class="seg" id="lkind" role="group" aria-label="Kayıt türü"><button type="button" data-k="hepsi">Hepsi</button><button type="button" data-k="dogrulanan">Doğrulanan</button><button type="button" data-k="otomatik" title="Sistemin sormadan saydığı geçişler">Otomatik</button></div>
    <div class="seg" id="lsort" role="group" aria-label="Sıralama"><button type="button" data-o="yeni">En yeni önce</button><button type="button" data-o="eski">En eski önce</button></div>
    <span class="muted" id="lcount"></span></div>
    <div class="labels"><div class="ltiles" id="ltiles"><div class="empty">Yükleniyor…</div></div>
      <div class="lcol"><div class="card lside"><div id="qbox"><div class="empty">Düzeltmek için soldan bir kayıt seçin.</div></div>
      <div class="note">Seçili kayıtta: 1–8 tür · Q W E R araç değil · Y yön · K çerçeve yanlış · Z geri al · ← → önceki/sonraki</div></div>
      <div class="card linfo"><h2>Eldeki veriler <span class="r" id="linfosub"></span></h2><div id="linfo"><div class="empty">Yükleniyor…</div></div></div></div></div>`;
  let all = [], shown = [], sel = null, card = {};
  // Sağdaki bilgi kartı: süzgeçteki kayıtların dökümü (durum, yön, tür, kamera, eksikler) ve eğitim seti.
  function info() {
    const box = $("#linfo"); if (!box) return;
    const lbl = Filter.dateLabel(lF.s);
    $("#linfosub").textContent = lbl;
    if (!all.length) { box.innerHTML = `<div class="empty">Bu süzgeçte kayıt yok.</div>`; return; }
    const n = f => all.filter(f).length;
    const boats = all.filter(p => p.status !== "arac_degil");
    const ver = n(p => p.status === "dogrulandi"), auto = n(p => p.status === "otomatik"), nv = n(p => p.status === "arac_degil");
    const ent = boats.filter(p => p.direction === "entry").length, ex = boats.length - ent;
    const byType = {};
    boats.forEach(p => { const t = p.type || "bilinmiyor"; byType[t] = (byType[t] || 0) + 1; });
    const typeOrder = [...CLASSES.filter(c => c.kind === "arac").map(c => c.name), "bilinmiyor"];
    const types = [...typeOrder.filter(t => byType[t]), ...Object.keys(byType).filter(t => !typeOrder.includes(t))];
    const max = Math.max(1, ...Object.values(byType));
    const pct = (a, b) => b ? `%${Math.round(a / b * 100)}` : "–";
    const noImg = n(p => !p.crop), boxWrong = n(p => p.box_wrong), unknown = byType.bilinmiyor || 0;
    const [first, last] = [all[0].ts, all[all.length - 1].ts];
    box.innerHTML = `<div class="pad kv">
        <span>Toplam kayıt</span><b>${all.length}</b>
        <span class="sub">doğrulanmış tekne</span><b>${ver}</b>
        <span class="sub">otomatik sayılmış</span><b>${auto}</b>
        <span class="sub">araç değil</span><b>${nv}</b>
        <span>Tekne geçişi</span><b>${boats.length}</b>
        <span class="sub"><span class="dir-entry">↙ giriş</span></span><b class="dir-entry">${ent}</b>
        <span class="sub"><span class="dir-exit">↗ çıkış</span></span><b class="dir-exit">${ex}</b>
        ${CAMS.map(c => `<span class="sub">${esc(c.name)}</span><b>${boats.filter(p => p.camera === c.id).length}</b>`).join("")}
      </div>
      <div class="ltypes">${types.map(t => `<div class="ltype"><span>${vicon(t, 15)}${esc(title(t))}</span>
        <i><b style="width:${(byType[t] / max * 100).toFixed(1)}%"></b></i><em>${byType[t]}</em><small>${pct(byType[t], boats.length)}</small></div>`).join("")}</div>
      <div class="pad kv">
        <span>Türü belirlenmemiş</span><b>${unknown}</b>
        <span>Çerçevesi yanlış işaretli</span><b>${boxWrong}</b>
        <span>Görüntüsü olmayan</span><b>${noImg}</b>
        <span>İlk kayıt</span><b>${esc(fmtDT(first))}</b>
        <span>Son kayıt</span><b>${esc(fmtDT(last))}</b>
      </div>
      <div class="note">Sayılar soldaki süzgece göredir (${esc(lbl)}). Kayıtlar son ${saklamaGun()} gün saklanır.</div>`;
  }
  async function load() {
    $("#ltiles").innerHTML = `<div class="empty">Yükleniyor…</div>`;
    const qs = lF.qs();
    const [a, b, c] = await Promise.all(["dogrulandi", "arac_degil", "otomatik"].map(d => GET(`/api/gecisler?durum=${d}&limit=5000&${qs}`)));
    all = [...a, ...b, ...c].sort((x, y) => x.ts < y.ts ? -1 : 1);
    render();
    return all.length;
  }
  const tile = (p, i) => `<button class="ltile ${sel === p.id ? "on" : ""}" data-id="${p.id}" type="button">
    ${p.crop ? `<img src="${esc(p.crop)}" alt="" width="180" height="101"${i < 12 ? "" : ' loading="lazy"'}>` : `<span class="noimg">${p.image_deleted ? "görüntü silindi" : p.img_denied ? "yetki yok" : "görüntü yok"}</span>`}
    <span class="lb">${vicon(p.type)}${esc(title(p.type))}${p.status === "otomatik" ? ` <em class="auto">otomatik</em>` : ""}${p.box_wrong ? ` <em>çerçeve</em>` : ""}</span>
    <span class="lt"><i style="background:${p.direction === "entry" ? "var(--entry)" : "var(--exit)"}"></i>${DIR[p.direction]} · ${esc(camName(p.camera))}</span>
    <span class="lt">${esc(fmtDT(p.ts))}</span></button>`;
  // Kutular parça parça çizilir: önce ilk 60'ı, liste sonuna yaklaşıldıkça (kaydırınca) sonraki 60'ı.
  // Binlerce kayıtta sayfa hızlı açılır. Klavyeyle ilerlerken sıradaki kutu gerekirse hemen çizilir.
  let drawn = 0, moreIO = null;
  function drawMore(n = 60) {
    const end = $("#ltiles .lmore"); if (!end || drawn >= shown.length) return;
    end.insertAdjacentHTML("beforebegin", shown.slice(drawn, drawn + n).map((p, k) => tile(p, drawn + k)).join(""));
    drawn += n;
    if (drawn >= shown.length) { moreIO?.disconnect(); end.hidden = true; }
  }
  const drawUpTo = i => { while (drawn <= i && drawn < shown.length) drawMore(); };
  function render() {
    const pick = all.filter(p => kind === "hepsi" || (kind === "otomatik") === (p.status === "otomatik"));
    shown = order === "yeni" ? [...pick].reverse() : pick;
    $$("#lsort button").forEach(b => b.classList.toggle("on", b.dataset.o === order));
    $$("#lkind button").forEach(b => b.classList.toggle("on", b.dataset.k === kind));
    const nAuto = all.filter(p => p.status === "otomatik").length;
    $("#lcount").textContent = kind === "hepsi" ? `${shown.length} kayıt (${shown.length - nAuto} doğrulanan, ${nAuto} otomatik)` : `${shown.length} kayıt`;
    const box = $("#ltiles");
    moreIO?.disconnect(); drawn = 0;
    if (!shown.length) { box.innerHTML = `<div class="empty">Bu süzgeçte kayıt yok.</div>`; info(); return; }
    box.innerHTML = `<div class="lmore" aria-hidden="true"></div>`;
    drawMore();
    const end = $("#ltiles .lmore");
    if (end && !end.hidden) {
      // Görünürlük her eklemeden sonra yeniden sorulur: işaret hâlâ ekrana yakınsa bir parça daha eklenir.
      moreIO = new IntersectionObserver(es => {
        if (!es.some(e => e.isIntersecting)) return;
        drawMore();
        if (!end.hidden) requestAnimationFrame(() => { moreIO.unobserve(end); moreIO.observe(end); });
      }, {rootMargin: "800px 0px"});
      moreIO.observe(end);
    }
    info();
  }
  $("#lkind").addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b || b.dataset.k === kind) return;
    kind = b.dataset.k; sel = null;
    try { localStorage.setItem("liman-etiket-tur", kind); } catch {}
    render();
  });
  $("#lsort").addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b || b.dataset.o === order) return;
    order = b.dataset.o;
    try { localStorage.setItem("liman-etiket-sira", order); } catch {}
    render();
  });
  function select(id) {
    sel = id;
    const p = all.find(x => x.id === id);
    $$(".ltile").forEach(t => t.classList.toggle("on", +t.dataset.id === id));
    card = questionCard($("#qbox"), p, {
      onDone: r => {
        const i = all.findIndex(x => x.id === r.id);
        if (r.status === "sayim_disi") {   // görüntüsü silinip sayımdan çıkarıldı: listeden kalkar, sıradakine geçilir
          const j = shown.findIndex(x => x.id === r.id), nx = shown[j + 1] || shown[j - 1];
          if (i >= 0) all.splice(i, 1);
          sel = null; render();
          if (nx) select(nx.id); else $("#qbox").innerHTML = `<div class="empty">Düzeltmek için soldan bir kayıt seçin.</div>`;
          return;
        }
        if (i >= 0) all[i] = r;
        const t = $(`.ltile[data-id="${r.id}"]`);
        if (t) t.outerHTML = tile(r);
        info();   // düzeltme sayıları değiştirir
        select(r.id);
      },
      onSkip: () => step(1),
    });
  }
  function step(d) {
    const i = shown.findIndex(x => x.id === sel), n = shown[Math.min(shown.length - 1, Math.max(0, i + d))];
    if (n) { drawUpTo(shown.indexOf(n)); select(n.id); $(`.ltile[data-id="${n.id}"]`)?.scrollIntoView({block: "nearest"}); }
  }
  filterButton($("#lflt"), lF, {onApply: () => { sel = null; return load(); }});
  $("#ltiles").addEventListener("click", e => { const t = e.target.closest(".ltile"); if (t) select(+t.dataset.id); });
  await load();
  return { onKey: e => {
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") { step(e.key === "ArrowRight" ? 1 : -1); e.preventDefault(); return; }
    if (sel && card.onKey?.(e)) e.preventDefault();
  } };
}

// ================================================================== kamera
async function viewCamera(camId, focusId) {
  const cam = CAMS.find(c => c.id === camId);
  if (!cam) { location.hash = "#/"; return; }
  const v = $("#view");
  v.innerHTML = `<div class="camview">
    <section style="display:grid;gap:14px;align-content:start">
      <div class="card">
        <h2>${esc(cam.name)} <span class="r">${cam.live ? "canlı" : esc(cam.source_title || "kayıtlı video")} · giriş yönü: ${dirWords({a: cam.line_a, b: cam.line_b, order: cam.entry_order})}</span>
</h2>
        <div class="lcbar"><span id="lcbadge"></span>
          ${can("sayim") ? `<label class="switch" title="Bu kameranın canlı sayımını aç/kapat"><input type="checkbox" id="lcsw"><span></span>Canlı sayım</label>` : ""}</div>
        <div class="player">
          <video id="vid" muted playsinline preload="metadata"></video>
          <svg id="ov" viewBox="0 0 ${cam.width} ${cam.height}" preserveAspectRatio="xMidYMid meet"></svg>
          <span class="src">${cam.live ? "Canlı" : SRC_SHORT[cam.source_kind] || "Kayıt"}</span><span class="clock" id="clock">--:--:--</span>
        </div>
        <div class="ctl">
          ${!cam.playback && cam.has_live ? `<button class="btn" id="liveBtn" type="button" title="Canlı görüntüye dön ( L )">● Canlı</button>` : ""}<button class="btn" id="play">Oynat</button>
          <button class="btn" data-skip="-30">−30 sn</button><button class="btn" data-skip="30">+30 sn</button>
          <button class="btn" id="prevEv" title="Önceki geçiş ( [ )">◀ Geçiş</button><button class="btn" id="nextEv" title="Sonraki geçiş ( ] )">Geçiş ▶</button>
          <span class="t" id="tInfo"></span>
          <div class="seg sp" id="speed"><button data-r="1" class="on">1×</button><button data-r="4">4×</button><button data-r="16">16×</button></div>
          <button class="btn on" id="boxes" aria-pressed="true" title="Tekneleri takip eden çerçeveler ( B )">Kutular</button>
          <div class="seg" id="zoom"><button data-z="0" class="on">Tümü</button><button data-z="3600">1 sa</button><button data-z="900">15 dk</button></div>
        </div>
        <div class="strip"><svg id="strip"></svg></div>
        <div class="legend">${CLASSES.filter(c => c.kind === "arac").map(c => `<span><i style="background:${c.color}"></i>${vicon(c.name, 14)}${esc(c.title)}</span>`).join("")}
          <span><i class="h"></i>tür belirlenmedi</span><span><i class="lq"></i>doğrulama bekliyor</span><span>× araç değil</span></div>
      </div>
      <div class="card">
        <div class="tools"><span id="cflt"></span><div class="seg" id="filter"><button data-f="all" class="on">Tümü</button><button data-f="entry">Giriş</button><button data-f="exit">Çıkış</button><button data-f="soru">Doğrulama bekleyen</button></div>
          <span class="sp"></span>${can("elle_ekleme") ? `<button class="btn" id="addBtn">Listede olmayan geçiş ekle</button>` : ""}</div>
        <div class="tbl"><table><thead><tr><th>Saat</th><th>Yön</th><th>Tür</th><th>Güven</th><th>Durum</th></tr></thead><tbody id="rows"></tbody></table></div>
      </div>
    </section>
    <section class="card" style="align-self:start"><h2 id="qTitle">Doğrulama <span class="r" id="qCount"></span></h2><div id="qbox"></div>
      <div class="note">Kısayollar: 1–8 tür · Q W E R araç değil · Y yön yanlış · K çerçeve yanlış · Boşluk atla · Z geri al<br>Video: P oynat/durdur · [ ] önceki/sonraki geçiş · B kutular</div></section>
  </div>
  <dialog id="addDlg"><form method="dialog" id="addForm"><b>Listede olmayan geçiş</b>
    <label>Saat<input type="datetime-local" step="1" name="ts" required></label>
    <label>Yön<select name="direction"><option value="entry">Giriş</option><option value="exit">Çıkış</option></select></label>
    <label>Tür<select name="type">${CLASSES.filter(c => c.kind === "arac").map(c => `<option value="${esc(c.name)}">${esc(c.title)}</option>`).join("")}</select></label>
    <div style="display:flex;gap:6px;justify-content:flex-end"><button class="btn" value="cancel" formnovalidate>Vazgeç</button><button class="btn pri" value="ok">Ekle</button></div>
  </form></dialog>`;

  // Kayıt cihazı (Luxriot): tarayıcıda oynatma yok. Şerit günün 00:00–24:00 aralığını, liste günün kayıtlarını gösterir.
  const stillMode = !cam.playback && cam.has_live;   // kayıt cihazı: canlı akış + (varsa) arşiv oynatma
  const dayStart = () => { const d = new Date(); d.setHours(0, 0, 0, 0); return d.getTime(); };
  const cF = stillMode ? new Filter("kamera-gun-" + camId, {preset: "bugun"}) : new Filter("kamera-" + camId);
  let items = await GET(`/api/gecisler?limit=5000&${cF.qs({cam: camId, noDir: true})}`);
  let selected = focusId ? +focusId : null, filter = "all", zoomS = 0, view = [0, 1], card = {}, skipped = [];
  const vid = $("#vid");
  let startMs = stillMode ? dayStart() : cam.recording_start ? Date.parse(cam.recording_start) : Date.now();
  // Şeritteki "şimdi": canlıda gerçek saat, kayıtta videonun konumu.
  let W = null;   // kayıt cihazı izleyicisi (aşağıda kurulur)
  const curT = () => stillMode ? ((W && W.st.mode === "arsiv" && W.st.lastMs ? W.st.lastMs : Date.now()) - startMs) / 1000 : (vid.currentTime || 0);
  // Etiket saati bizim saatimiz; videodaki konum = etiket saati + kayıt cihazı saat farkı.
  const off = cam.clock_offset_s || 0;
  const secOf = p => (Date.parse(p.ts) - startMs) / 1000 + off;
  const clockAt = s => isoLocal(startMs + (s - off) * 1000).slice(11);
  const duration = () => stillMode ? 86400 : isFinite(vid.duration) && vid.duration ? vid.duration : Math.max(60, ...items.map(secOf)) + 60;
  // Kayıt cihazı: canlı ya da arşiv, sunucudan kare + kutu akışı (makeWatcher). Geçiş seçilince o andan oynatılır.
  if (cam.playback) vid.src = cam.video;
  else if (stillMode) {
    vid.hidden = true;
    vid.insertAdjacentHTML("afterend", `<canvas class="still" id="still" aria-label="Kameranın görüntüsü"></canvas>`);
    // "● Canlı" düğmesi sayfa iskeletinde baştan yer alır (sonradan eklenince düğmeler kayıyordu)
    $("#speed").innerHTML = `<button data-r="1" class="on">1×</button><button data-r="2">2×</button><button data-r="4">4×</button>`;
  }
  else { $("#clock").textContent = "görüntü kaynağı bağlı değil";
    vid.insertAdjacentHTML("afterend", `<div class="nosrc">Bu kameranın görüntü kaynağı (${esc(cam.source_kind)}) henüz bağlı değil.<br>Etiketler ve geçişler aşağıda listelenir; görüntü bağlantı kurulunca gelir.</div>`); }
  // Kutu etiketindeki yüzde: o güvendeki tür önerilerinin sahada (son 30 gün) doğru çıkma oranı.
  loadTypeCal().then(() => {
    const lg = $(".legend"); if (!lg) return;
    const n = TYPE_CAL.bands.reduce((a, b) => a + b.checked, 0), ok = TYPE_CAL.bands.reduce((a, b) => a + b.correct, 0);
    lg.insertAdjacentHTML("beforeend", n
      ? `<span>Tür önerisi doğruluğu <b>${pctOf(ok / n)}</b> (son ${saklamaGun()} günde ${n} kontrol) · kutudaki % = bu güvendeki önerilerin doğru çıkma oranı</span>`
      : `<span>Tür önerisi henüz kontrol edilmedi · kutudaki % yeterli kontrol olunca görünür</span>`);
  }).catch(() => {});

  // ---------------------------------------------- çizgiler (yalnızca gösterim; ayar ayrı sayfada)
  const ov = $("#ov");
  ov.innerHTML = zonesSvg(cam.blind_zones) + linesSvg({a: cam.line_a, b: cam.line_b, order: cam.entry_order}, false) + `<g id="trk"></g>`;
  ov.style.pointerEvents = "none";

  // ---------------------------------------------- iz kutuları (video üzerinde tekneyi takip eden çerçeve)
  // Kutular veritabanından 2 dakikalık parçalar halinde gelir (saniyede ~5); aradaki kareler için
  // iki nokta arasında doğrusal ara değer alınır. Video kayıt cihazında kalır; burada yalnızca etiket çizilir.
  const CH = 120, chunks = new Map();
  let showBoxes = true, raf = 0;
  const labelMs = t => startMs + (t - off) * 1000;   // video konumu -> etiket saati (ms)
  function loadChunk(k) {
    if (chunks.has(k)) return chunks.get(k);
    const p = GET(`/api/kameralar/${encodeURIComponent(camId)}/izler?baslangic=${encodeURIComponent(isoLocal(k * CH * 1000))}&sure=${CH}`)
      .then(r => {
        const base = Date.parse(r.start), byId = new Map();
        for (const [dt, id, x1, y1, x2, y2] of r.points) {
          if (!byId.has(id)) byId.set(id, []);
          byId.get(id).push([base + dt * 1000, x1, y1, x2, y2]);
        }
        const c = {byId, passages: r.passages}; chunks.set(k, c); if (vid.paused) drawBoxes(); return c;
      })
      .catch(() => { chunks.delete(k); return null; });
    chunks.set(k, p);
    return p;
  }
  function boxAt(pts, ms) {
    // pts zamana göre sıralı; ms'yi çevreleyen iki nokta (en fazla 1 sn arayla) varsa ara değer.
    let lo = 0, hi = pts.length - 1;
    if (!pts.length || ms < pts[0][0] - 250 || ms > pts[hi][0] + 250) return null;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (pts[m][0] <= ms) lo = m; else hi = m; }
    const a = pts[lo], b = pts[hi];
    if (ms <= a[0]) return a.slice(1);
    if (ms >= b[0]) return ms - b[0] <= 250 ? b.slice(1) : null;
    if (b[0] - a[0] > 1000) return ms - a[0] <= 250 ? a.slice(1) : null;
    const f = (ms - a[0]) / (b[0] - a[0]);
    return [1, 2, 3, 4].map(i => a[i] + (b[i] - a[i]) * f);
  }
  function drawBoxes() {
    const g = $("#trk"); if (!g) return;
    if (stillMode) return;   // kayıt cihazında kutuları izleyici çizer (makeWatcher)
    if (!showBoxes || !cam.playback) { g.innerHTML = ""; return; }
    const ms = labelMs(vid.currentTime || 0), k = Math.floor(ms / 1000 / CH);
    [k - 1, k, k + 1].forEach(loadChunk);   // yakındakileri önceden getir
    const seen = new Map(), passages = {};
    for (const kk of [k - 1, k, k + 1]) {
      const c = chunks.get(kk); if (!c || c instanceof Promise) continue;
      Object.assign(passages, c.passages);
      for (const [id, pts] of c.byId) seen.set(id, (seen.get(id) || []).concat(pts));
    }
    const fs = Math.round(cam.width / 70);
    let out = "";
    for (const [id, pts] of seen) {
      const b = boxAt(pts, ms); if (!b) continue;
      const [x1, y1, x2, y2] = b, p = passages[id];
      const col = p ? (p.status === "arac_degil" ? "#9AA9B8" : p.type && p.type !== "bilinmiyor" ? color(p.type) : "#FFD24A") : "#FFFFFF";
      const label = `#${id}${p ? " · " + title(p.type) + " · " + DIR[p.direction] : ""}`;
      // Etiket: koyu zemin, beyaz yazı, solda kutu renginde işaret (her renkte okunur).
      const w = label.length * fs * 0.56 + fs * 1.4, ty = y1 > fs * 1.6 ? y1 - fs * 1.5 : y2 + 4;
      out += `<g class="tb${p ? " ps" : ""}"><rect x="${x1}" y="${y1}" width="${x2 - x1}" height="${y2 - y1}" fill="none" stroke="${col}" stroke-width="${p ? 6 : 3}"${p ? "" : ' stroke-dasharray="14 8"'}/>
        <rect x="${x1}" y="${ty}" width="${w}" height="${fs * 1.4}" rx="4" fill="rgba(13,34,52,.85)"/>
        <rect x="${x1 + fs * 0.3}" y="${ty + fs * 0.35}" width="${fs * 0.7}" height="${fs * 0.7}" rx="2" fill="${col}"/>
        <text x="${x1 + fs * 1.25}" y="${ty + fs * 1.05}" font-size="${fs}" font-weight="700" fill="#FFFFFF">${esc(label)}</text></g>`;
    }
    g.innerHTML = out;
  }
  function boxLoop() { drawBoxes(); raf = vid.paused ? 0 : requestAnimationFrame(boxLoop); }
  function setBoxes(on) {
    showBoxes = on; const b = $("#boxes"); b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on));
    try { localStorage.setItem("liman-kutular", on ? "1" : "0"); } catch {}
    drawBoxes(); W?.boxesChanged();
  }
  try { if (localStorage.getItem("liman-kutular") === "0") showBoxes = false; } catch {}
  $("#boxes").addEventListener("click", () => setBoxes(!showBoxes));
  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

  // ---------------------------------------------- izleme (kayıt cihazı): kare + tekne kutuları
  // Sunucu kareleri ve o karelerde bulduğu tekneleri (takip numarasıyla) gönderir (/izle). Kareler bir
  // tampondan kendi zaman damgalarına göre oynatılır (ağ/işlemci dalgalansa da akış düzgün kalır);
  // böylece her karenin önünde ve arkasında bir tespit bulunur ve kutu iki tespit arasında kaydırılarak
  // tekneyi kameraya girdiği andan çıkana kadar izler. Tampon kendini ayarlar: kare biterse büyür,
  // 30 sn sorunsuz akarsa küçülür (canlıda gecikme gereğinden uzun kalmaz).
  function makeWatcher() {
    const cv = $("#still"), ctx = cv.getContext("2d");
    const BUF_MIN = 400, BUF_MAX = 3000;
    let stop = null, frames = [], dets = [], raf2 = 0, shown = null;
    let buffer = 600, clk = null, lastUnder = performance.now();
    const st = {mode: "canli", playing: true, speed: 1, lastMs: 0};
    const find2 = b => { for (let i = 0; i + 3 < b.length; i++) if (b[i] === 13 && b[i + 1] === 10 && b[i + 2] === 13 && b[i + 3] === 10) return i; return -1; };
    function open(url) {
      close(); frames.forEach(f => f.bmp.close()); frames = []; dets = []; clk = null;
      const ctl = new AbortController(); stop = () => ctl.abort();
      // Bu açılışta kare geldi mi / hata oldu mu: kayıt açılamadıysa sessizce canlıya geçilmez
      // (kullanıcı tıkladığı geçiş yerine canlı görüntüyü izlediğini fark etmeden kalmasın).
      let got = false, failed = false;
      (async () => {
        const r = await fetch(url, {signal: ctl.signal, credentials: "same-origin"});
        if (!r.ok) throw new Error(r.status === 404 ? "kayıt cihazında görüntü yok" : `bağlantı hatası (${r.status})`);
        const rd = r.body.getReader(), dec = new TextDecoder();
        let buf = new Uint8Array(0);
        for (;;) {
          const {value, done} = await rd.read(); if (done) break;
          const nb = new Uint8Array(buf.length + value.length); nb.set(buf); nb.set(value, buf.length); buf = nb;
          for (;;) {
            const h = find2(buf); if (h < 0) break;
            const head = dec.decode(buf.subarray(0, h)), m = /Content-Length:\s*(\d+)/i.exec(head);
            if (!m) { buf = buf.slice(h + 4); continue; }
            const len = +m[1]; if (buf.length < h + 4 + len) break;
            const body = buf.slice(h + 4, h + 4 + len); buf = buf.slice(h + 4 + len);
            if (ctl.signal.aborted) return;
            if (/image\/jpeg/i.test(head)) {
              const t = +((/X-Zaman:\s*(\d+)/i.exec(head) || [])[1] || 0);
              got = true;
              createImageBitmap(new Blob([body], {type: "image/jpeg"})).then(bmp => {
                if (ctl.signal.aborted) return bmp.close();
                let i = frames.length; while (i && frames[i - 1].t > t) i--;   // zamana göre sıralı tut
                frames.splice(i, 0, {t, bmp});
              }, () => {});
            } else {
              const msg = JSON.parse(dec.decode(body));
              if (msg.kutular) { dets.push(msg); if (dets.length > 80) dets.splice(0, dets.length - 80); }
              if (msg.hata) { failed = true; $("#clock").textContent = "görüntü alınamadı: " + msg.hata; }
              if (msg.son) {
                // Gerçekten kaydın sonuna (şimdiye) gelindiyse canlıya geç; değilse olduğu yerde dur ve nedenini yaz.
                if (st.mode === "arsiv" && got && !failed && st.lastMs > Date.now() - 90000) {
                  toast("Kaydın sonuna gelindi; canlı görüntüye geçiliyor"); live(); return;
                }
                close(); st.playing = false; setLabels();
                const why = failed ? $("#clock").textContent : got ? "kayıt burada bitiyor (sonrası kayıt cihazında yok)"
                  : "bu anın kaydı kayıt cihazında bulunamadı";
                $("#clock").textContent = why; if (!got) toast("Seçilen anın kaydı açılamadı: " + why.replace(/^görüntü alınamadı: /, ""), true);
                return;
              }
            }
          }
        }
      })().catch(e => { if (e.name !== "AbortError") $("#clock").textContent = "görüntü alınamadı: " + e.message; });
      if (!raf2) raf2 = requestAnimationFrame(loop);
    }
    function close() { if (stop) { stop(); stop = null; } }
    function boxesAt(t) {
      // t'den önceki son tespitte görülen izler; sonraki tespitte de varsa ara değer, yoksa yerinde tut.
      let i = -1;
      for (let k = 0; k < dets.length; k++) if (dets[k].t <= t) i = k;
      if (i < 0) return [];
      const d0 = dets[i], d1 = dets[i + 1];
      if (!d1 && t - d0.t > 1500 * st.speed) return [];
      return d0.kutular.map(k => {
        const n = d1 && d1.kutular.find(x => x.id === k.id);
        if (!n) return k;
        const f = (t - d0.t) / Math.max(1, d1.t - d0.t);
        return {...k, kutu: k.kutu.map((v, j) => v + (n.kutu[j] - v) * f)};
      });
    }
    function paint(fr) {
      if (cv.width !== fr.bmp.width) { cv.width = fr.bmp.width; cv.height = fr.bmp.height; }
      ctx.drawImage(fr.bmp, 0, 0);
      st.lastMs = fr.t;
      const d = new Date(fr.t);
      $("#clock").textContent = (st.mode === "canli" ? "canlı · " : d.toLocaleDateString("tr-TR") + " ") + d.toLocaleTimeString("tr-TR");
      const g = $("#trk"); if (!g) return;
      if (!showBoxes) { g.innerHTML = ""; return; }
      const fs = Math.round(cam.width / 70);
      g.innerHTML = boxesAt(fr.t).map(k => {
        // Tür modeli varsa: tür + tür güveni (iz boyunca oylama). %50 altı "?" ile sarı gösterilir.
        // Tür yoksa: "Tekne" + tespit güveni.
        const [x1, y1, x2, y2] = k.kutu, known = k.tur && k.tur !== "bilinmiyor";
        const tg = k.tur_guven, sure = known && (tg == null || tg >= TYPE_SURE), col = sure ? color(k.tur) : "#FFD24A";
        // Yüzde: bu güvendeki tür önerilerinin sahada doğru çıkma oranı (öneri puanı değil).
        const acc = known ? accOf(tg) : null;
        const label = known ? `#${k.id} · ${title(k.tur)}${sure ? "" : "?"}${acc ? " " + pctOf(acc.rate) : ""}` : `#${k.id} · Tekne`;
        const w = label.length * fs * 0.56 + fs * 1.4, ty = y1 > fs * 1.6 ? y1 - fs * 1.5 : y2 + 4;
        return `<g class="tb ps"><rect x="${x1}" y="${y1}" width="${x2 - x1}" height="${y2 - y1}" fill="none" stroke="${col}" stroke-width="5"/>
          <rect x="${x1}" y="${ty}" width="${w}" height="${fs * 1.4}" rx="4" fill="rgba(13,34,52,.85)"/>
          <rect x="${x1 + fs * 0.3}" y="${ty + fs * 0.35}" width="${fs * 0.7}" height="${fs * 0.7}" rx="2" fill="${col}"/>
          <text x="${x1 + fs * 1.25}" y="${ty + fs * 1.05}" font-size="${fs}" font-weight="700" fill="#FFFFFF">${esc(label)}</text></g>`;
      }).join("");
    }
    function loop() {
      raf2 = 0;
      if (!document.body.contains(cv)) return;
      const now = performance.now();
      if (!clk && frames.length) clk = {t: frames[0].t, w: now + buffer};   // oynatma saati
      if (clk) {
        const T = clk.t + (now - clk.w) * st.speed;   // şu an gösterilmesi gereken karenin zamanı
        let fr = null;
        while (frames.length && frames[0].t <= T) { if (fr) fr.bmp.close(); fr = frames.shift(); }
        if (fr) { if (shown) shown.bmp.close(); shown = fr; paint(fr); }
        if (stop && !frames.length && shown && T - shown.t > 400 * st.speed) {
          // tampon boşaldı: saati durdur, tamponu büyüt, kareler gelince yeniden başlat
          buffer = Math.min(BUF_MAX, buffer + 400); clk = null; lastUnder = now;
        } else if (now - lastUnder > 10000 && buffer > BUF_MIN) {
          buffer = Math.max(BUF_MIN, buffer - 200); lastUnder = now;
          if (st.mode === "canli") clk.w -= 200 / st.speed;   // canlıda gecikmeyi de kısalt
        }
      }
      raf2 = requestAnimationFrame(loop);
    }
    const qs = () => showBoxes ? "" : "kutular=false";
    function setLabels() {
      $(".player .src").textContent = st.mode === "canli" ? "Canlı" : st.playing ? `Kayıt · ${st.speed}×` : "Kayıt · duraklatıldı";
      $("#liveBtn")?.classList.toggle("on", st.mode === "canli");
      $("#play").textContent = st.mode === "canli" || st.playing ? "Durdur" : "Oynat";
    }
    function live() {
      if (!can("canli")) { close(); $("#clock").textContent = "canlı izleme yetkiniz yok"; return; }
      st.mode = "canli"; st.playing = true; $("#clock").textContent = "canlı · bağlanıyor…";
      open(`/izle/${encodeURIComponent(camId)}${qs() ? "?" + qs() : ""}`); setLabels();
    }
    function archive(ms) {
      // Kayıt cihazı arşivi ~20 sn geriden gelir: daha yakın bir an istenirse canlıya geç.
      if (!can("kayit")) { toast("Kayıt izleme yetkiniz yok", true); return; }
      if (ms > Date.now() - 25000) return live();
      st.mode = "arsiv"; st.playing = true; st.lastMs = ms; $("#clock").textContent = "kayıt açılıyor…";
      open(`/izle/${encodeURIComponent(camId)}?bas=${encodeURIComponent(isoLocal(ms))}&hiz=${st.speed}${qs() ? "&" + qs() : ""}`);
      setLabels();
    }
    function pause() { close(); frames.forEach(f => f.bmp.close()); frames = []; st.mode = "arsiv"; st.playing = false; setLabels(); }
    // Sekme 30 sn arka planda kalırsa akış durur (unutulan sekme gece boyu işlemci/ağ harcamasın);
    // sekmeye dönülünce kaldığı yerden (canlıysa canlıdan) sürer.
    let hideTimer = 0, resume = null;
    const onVis = () => {
      clearTimeout(hideTimer);
      if (document.hidden) {
        hideTimer = setTimeout(() => {
          if (!stop) return;
          resume = st.mode === "canli" ? "canli" : "arsiv";
          close(); frames.forEach(f => f.bmp.close()); frames = []; clk = null;
          $(".player .src").textContent = "Arka planda: duraklatıldı";
        }, 30000);
      } else if (resume) {
        const r = resume; resume = null;
        if (r === "canli") live(); else archive(st.lastMs);
      }
    };
    document.addEventListener("visibilitychange", onVis);
    return {
      st, live, archive,
      close() {
        close(); cancelAnimationFrame(raf2); raf2 = 0; frames.forEach(f => f.bmp.close()); frames = [];
        clearTimeout(hideTimer); document.removeEventListener("visibilitychange", onVis);
      },
      toggle() { if (st.mode === "canli" || st.playing) pause(); else archive(st.lastMs || Date.now() - 60000); },
      skip(sec) { archive((st.lastMs || Date.now()) + sec * 1000); },
      setSpeed(r) { st.speed = r; if (st.mode === "arsiv" && st.playing) archive(st.lastMs); else setLabels(); },
      boxesChanged() {
        if (st.mode === "canli") live(); else if (st.playing) archive(st.lastMs);
        else if (shown) paint(shown);
      },
    };
  }
  // Akış hemen açılmaz: bir geçiş seçilerek gelindiyse o geçişin kaydı, değilse canlı açılır (aşağıda).
  if (stillMode) { W = makeWatcher(); $("#liveBtn").addEventListener("click", () => W.live()); }

  // ---------------------------------------------- zaman şeridi
  function setView() {
    const d = duration(), t = curT();
    if (!zoomS || zoomS >= d) view = [0, d]; else { let a = Math.max(0, t - zoomS / 2); a = Math.min(a, d - zoomS); view = [a, a + zoomS]; }
    renderStrip();
  }
  // Etiketler arasında en az ~64 px kalacak en küçük adım (dar ekranda 24 saat iç içe geçmesin).
  const tickStep = (span, W) => [60, 300, 900, 1800, 3600, 7200, 10800, 21600].find(st => W * st / span >= 64) || 21600;
  function renderStrip() {
    const svg = $("#strip"), W = Math.max(300, svg.clientWidth), H = 96, mid = 40, [v0, v1] = view;
    const X = s => (s - v0) / (v1 - v0) * W;
    let out = `<rect x="0" y="0" width="${W}" height="${H}" fill="transparent"/>`;
    // Saat çizgileri gerçek saate hizalı (tam saat, yarım saat...): abs = kayıt başlangıcı + t.
    const st = tickStep(v1 - v0, W), abs0 = startMs / 1000;
    for (let t = Math.ceil((abs0 + v0) / st) * st - abs0; t <= v1; t += st) {
      const x = X(t);
      out += `<line x1="${x}" x2="${x}" y1="6" y2="${mid * 2 - 6}" stroke="var(--line)"/>`;
      if (x > 16 && x < W - 16) out += `<text x="${x}" y="${H - 8}" font-size="11" text-anchor="middle" fill="var(--muted)">${clockAt(t).slice(0, 5)}</text>`;
    }
    out += `<line x1="0" x2="${W}" y1="${mid}" y2="${mid}" stroke="var(--color-icon)"/><text x="2" y="12" font-size="11" fill="var(--entry)">giriş</text><text x="2" y="${mid * 2 - 2}" font-size="11" fill="var(--exit)">çıkış</text>`;
    for (const p of items) {
      const t = secOf(p); if (t < v0 || t > v1) continue;
      const x = X(t), y = p.direction === "entry" ? mid - 18 : mid + 18;
      if (selected === p.id) out += `<circle cx="${x}" cy="${y}" r="10" fill="none" stroke="var(--brand)" stroke-width="2"/>`;
      if (p.status === "arac_degil") { out += `<g data-id="${p.id}"><path d="M${x - 4},${y - 4}L${x + 4},${y + 4}M${x + 4},${y - 4}L${x - 4},${y + 4}" stroke="var(--color-icon)" stroke-width="2"/><circle cx="${x}" cy="${y}" r="7" fill="transparent"/></g>`; continue; }
      const filled = ["dogrulandi", "elle", "otomatik"].includes(p.status) && typeKnown(p), col = color(p.type);
      const stroke = p.status === "soru" ? "var(--warn)" : filled ? col : "var(--color-icon)";
      out += `<circle data-id="${p.id}" cx="${x}" cy="${y}" r="6" fill="${filled ? col : "var(--panel)"}" stroke="${stroke}" stroke-width="2"/>`;
    }
    out += `<line id="ph" x1="${X(curT())}" x2="${X(curT())}" y1="0" y2="${mid * 2}" stroke="var(--brand)" stroke-width="2"/>`;
    if (stillMode) out += `<rect x="${X(curT())}" y="0" width="${Math.max(0, W - X(curT()))}" height="${mid * 2}" fill="var(--line)" opacity=".25"/>`;
    svg.setAttribute("viewBox", `0 0 ${W} ${H}`); svg.innerHTML = out;
  }
  function updatePlayhead() {
    const t = curT(), [v0, v1] = view;
    if (stillMode) $("#tInfo").textContent = `${ymd(new Date(startMs)) === ymd(new Date()) ? "Bugün" : new Date(startMs).toLocaleDateString("tr-TR", {weekday: "long"})} · ${new Date(startMs).toLocaleDateString("tr-TR")} · ${items.length} geçiş`;
    else { $("#clock").textContent = clockAt(t); $("#tInfo").textContent = cam.recording_start ? new Date(startMs).toLocaleDateString("tr-TR") : ""; }
    if (zoomS && (t < v0 || t > v1)) return setView();
    const ph = $("#ph"); if (!ph) return;
    const x = (t - v0) / (v1 - v0) * $("#strip").clientWidth; ph.setAttribute("x1", x); ph.setAttribute("x2", x);
  }
  function seekStrip(clientX) { if (stillMode) { const r = $("#strip").getBoundingClientRect(), [v0, v1] = view; W.archive(startMs + (v0 + (clientX - r.left) / r.width * (v1 - v0)) * 1000); return; } const r = $("#strip").getBoundingClientRect(), [v0, v1] = view; vid.currentTime = clamp(v0 + (clientX - r.left) / r.width * (v1 - v0), 0, duration()); }
  let dragging = false;
  $("#strip").addEventListener("mousedown", e => {
    const m = e.target.closest("[data-id]");
    if (m) { focus(+m.dataset.id); return; }
    if (stillMode) { seekStrip(e.clientX); return; }
    dragging = true; seekStrip(e.clientX);
  });
  const onMove = e => { if (dragging) seekStrip(e.clientX); }, onUp = () => { dragging = false; };
  window.addEventListener("mousemove", onMove); window.addEventListener("mouseup", onUp);
  const tip = $("#tip");
  $("#strip").addEventListener("mousemove", e => {
    const m = e.target.closest("[data-id]"); if (!m) { tip.style.display = "none"; return; }
    const p = items.find(i => i.id === +m.dataset.id);
    tip.textContent = `${hms(p.ts)} · ${DIR[p.direction]} · ${title(p.type)}`; tip.style.display = "block";
    tip.style.left = (e.clientX + 12) + "px"; tip.style.top = (e.clientY + 12) + "px";
  });
  $("#strip").addEventListener("mouseleave", () => tip.style.display = "none");

  // ---------------------------------------------- oynatma
  const setPlay = () => { if (!stillMode) $("#play").textContent = vid.paused ? "Oynat" : "Durdur"; };
  const toggle = () => { if (W) return W.toggle(); vid.paused ? vid.play() : vid.pause(); };
  let lastT = 0, lastRows = 0;
  onLive(vid, "loadedmetadata", () => { const f = items.find(i => i.id === selected); vid.currentTime = f ? Math.max(0, secOf(f) - 8) : 0; setView(); });
  onLive(vid, "timeupdate", () => {
    updatePlayhead();
    const t = vid.currentTime;
    if (!vid.paused && t > lastT && t - lastT < 30) for (const p of items) { const s = secOf(p); if (s > lastT && s <= t) toast(`${hms(p.ts)} · ${DIR[p.direction]} · ${title(p.type)}`); }
    lastT = t;
    if (Date.now() - lastRows > 1000) { lastRows = Date.now(); markRows(); }
  });
  onLive(vid, "seeked", () => { lastT = vid.currentTime; updatePlayhead(); markRows(); drawBoxes(); });
  onLive(vid, "play", () => { setPlay(); if (!raf) raf = requestAnimationFrame(boxLoop); });
  onLive(vid, "pause", () => { setPlay(); drawBoxes(); });
  onLive(vid, "error", () => { $("#clock").textContent = "video açılamadı"; });
  $("#play").addEventListener("click", toggle);
  v.querySelectorAll("[data-skip]").forEach(b => b.addEventListener("click", () => { if (W) return W.skip(+b.dataset.skip); vid.currentTime = Math.max(0, vid.currentTime + +b.dataset.skip); }));
  function jump(dir) {
    const t = curT(), evs = items.map(p => [secOf(p), p]).sort((a, b) => a[0] - b[0]);
    const hit = dir > 0 ? evs.find(([s]) => s > t + 9) : [...evs].reverse().find(([s]) => s < t - 9);
    if (hit) focus(hit[1].id);
  }
  $("#prevEv").addEventListener("click", () => jump(-1)); $("#nextEv").addEventListener("click", () => jump(1));
  $("#speed").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; if (W) W.setSpeed(+b.dataset.r); else vid.playbackRate = +b.dataset.r; [...$("#speed").children].forEach(x => x.classList.toggle("on", x === b)); });
  $("#zoom").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; zoomS = +b.dataset.z; [...$("#zoom").children].forEach(x => x.classList.toggle("on", x === b)); setView(); });

  // ---------------------------------------------- liste ve soru kartı
  function renderRows() {
    const rows = items.filter(p => filter === "all" || (filter === "soru" ? p.status === "soru" : p.direction === filter));
    $("#rows").innerHTML = rows.map(p => rowHtml(p, false).replace(`<tr data-id="${p.id}"`, `<tr data-id="${p.id}" class="${selected === p.id ? "sel" : ""}"`)).join("");
    markRows();
  }
  function markRows() {
    const now = isoLocal(startMs + curT() * 1000); let last = null;
    document.querySelectorAll("#rows tr").forEach(tr => {
      const p = items.find(i => i.id === +tr.dataset.id); if (!p) return;
      const fut = p.ts > now; tr.classList.toggle("fut", fut); tr.classList.remove("now"); if (!fut) last = tr;
    });
    last?.classList.add("now");
  }
  $("#rows").addEventListener("click", e => { const tr = e.target.closest("tr"); if (tr) focus(+tr.dataset.id); });
  $("#filter").addEventListener("click", e => { const b = e.target.closest("button"); if (!b) return; filter = b.dataset.f; [...$("#filter").children].forEach(x => x.classList.toggle("on", x === b)); renderRows(); });

  function upsert(p) { const i = items.findIndex(x => x.id === p.id); if (i >= 0) items[i] = p; else { items.push(p); items.sort((a, b) => a.ts.localeCompare(b.ts)); } }
  function focus(id) {
    selected = id; const p = items.find(i => i.id === id);
    if (p && stillMode) W.archive(Date.parse(p.ts) - 8000);
    else if (p) { vid.currentTime = Math.max(0, secOf(p) - 8); }
    showCard(p); renderStrip(); renderRows();
  }
  async function nextQuestion() {
    selected = null;
    const r = can("dogrulama") ? await GET(`/api/sorular/sonraki?${cF.qs({cam: camId, noDir: true})}&${skipped.map(i => "atla=" + i).join("&")}`) : {remaining: 0, passage: null};
    $("#qCount").textContent = r.remaining ? `${r.remaining} soru` : "";
    showCard(r.passage, true);
    renderStrip(); renderRows();
  }
  function showCard(p, isQueue = false) {
    $("#qTitle").firstChild.textContent = p && p.status === "soru" ? "Bu ne? " : p ? "Kaydı düzelt " : "Doğrulama ";
    if (p && isQueue) selected = p.id;
    card = questionCard($("#qbox"), p, {
      emptyText: "Bu kamerada bekleyen soru yok.<br>Bir kaydı incelemek için şeritte ya da listede üzerine tıklayın.",
      onDone: (r, a) => {
        upsert(r);
        if (a === "undo" || ["yon_yanlis", "kutu_yanlis"].includes(a) || !isQueue) { showCard(r, isQueue); renderStrip(); renderRows(); }
        else nextQuestion();
      },
      onSkip: () => { if (p) skipped.push(p.id); nextQuestion(); },
    });
  }

  // ---------------------------------------------- elle geçiş
  $("#addBtn")?.addEventListener("click", () => {
    $("#addForm").ts.value = isoLocal(startMs + curT() * 1000); $("#addDlg").showModal();
  });
  $("#addDlg").addEventListener("close", async () => {
    if ($("#addDlg").returnValue !== "ok") return;
    const f = new FormData($("#addForm"));
    try { const p = await POST("/api/gecisler", {camera: camId, ts: f.get("ts"), direction: f.get("direction"), type: f.get("type")}); upsert(p); renderStrip(); renderRows(); toast("Geçiş eklendi"); }
    catch (e) { toast(e.message, true); }
  });

  renderRows();
  // Şeridin günü: süzgeç tek güne ayarlıysa o gün, değilse aralığın son günü (kayıt cihazı kameraları).
  const dayOfFilter = () => { const [a, b] = Filter.days(cF.s); return b || a || ymd(new Date()); };
  // Kullanıcının seçtiği gün bugünse true: gece yarısı ekran kendiliğinden yeni güne geçer; geçmiş gün seçiliyse dokunulmaz.
  let watchingToday = true;
  async function showDay(d, reload = true) {
    if (!stillMode) return;
    const today = ymd(new Date());
    if (d > today) d = today;
    startMs = Date.parse(d + "T00:00:00");
    watchingToday = d === today;
    if (reload) {
      cF.set({...cF.s, preset: d === today ? "bugun" : "custom", d1: d, d2: d});
      mountFilter();
      items = await GET(`/api/gecisler?limit=5000&${cF.qs({cam: camId, noDir: true})}`);
    }
    $("#dPick").value = d; $("#dNext").disabled = d >= today;
    if ($("#dPrev")) $("#dPrev").disabled = d <= minDay();
    setView(); renderRows(); updatePlayhead();
  }
  function mountFilter() {
    filterButton($("#cflt"), cF, {cam: false, dir: false, onApply: async () => {
      items = await GET(`/api/gecisler?limit=5000&${cF.qs({cam: camId, noDir: true})}`);
      if (stillMode) await showDay(dayOfFilter(), false); else { renderStrip(); renderRows(); }
      return items.length;
    }});
  }
  mountFilter();
  if (stillMode) {
    $(".strip").insertAdjacentHTML("beforebegin", `<div class="daynav"><button class="btn sm" id="dPrev" type="button" title="Önceki gün">◀</button>
      <input type="date" id="dPick" aria-label="Gün" min="${minDay()}" max="${ymd(new Date())}"><button class="btn sm" id="dNext" type="button" title="Sonraki gün">▶</button>
      <button class="btn sm" id="dToday" type="button">Bugün</button></div>`);
    $("#dPrev").addEventListener("click", () => showDay(addDays(ymd(new Date(startMs)), -1)));
    $("#dNext").addEventListener("click", () => showDay(addDays(ymd(new Date(startMs)), 1)));
    $("#dToday").addEventListener("click", () => showDay(ymd(new Date())));
    $("#dPick").addEventListener("change", e => { if (e.target.value) showDay(e.target.value); });
    await showDay(dayOfFilter(), false);
  }
  if (focusId && !items.some(i => i.id === +focusId)) {   // süzgeç dışında kalan kayıt açılmak isteniyorsa listeye ekle
    try { const [p] = await GET(`/api/gecisler?kamera=${encodeURIComponent(camId)}&limit=5000`).then(r => r.filter(x => x.id === +focusId)); if (p) upsert(p); } catch {}
  }
  const fp = focusId ? items.find(i => i.id === +focusId) : null;
  if (fp) {
    if (stillMode && fp.ts.slice(0, 10) !== ymd(new Date(startMs))) await showDay(fp.ts.slice(0, 10));   // geçişin günü
    if (!items.some(i => i.id === fp.id)) upsert(fp);   // gün yeniden yüklendiyse süzgeç dışında kalmış olabilir
    focus(fp.id);   // kartı aç, şeritte işaretle ve kaydı geçişten 8 sn önceden oynat
  } else {
    if (stillMode) W.live();
    await nextQuestion();
  }
  const onResize = () => renderStrip(); window.addEventListener("resize", onResize);

  // ---------------------------------------------- canlı sayım: durum, anahtar, yeni geçişler
  let lcOn = false;
  async function pollLive() {
    const st = (await liveStates()).find(x => x.camera === camId);
    if (!$("#lcbadge")) return;
    $("#lcbadge").innerHTML = lcBadge(st, true);
    const sw = $("#lcsw"); if (sw && st) sw.checked = st.enabled;
    lcOn = !!(st && st.enabled);
    if (!lcOn) return;
    // Süzgeç aralığı şimdiyi kapsıyorsa yeni geçişleri ekle (yalnızca son kayıttan sonrakiler).
    const [, b] = cF.range();
    if (b && new Date(b) < new Date()) return;
    const last = items.reduce((m, p) => p.ts > m ? p.ts : m, "");
    const since = last ? `&baslangic=${encodeURIComponent(last)}` : "";
    const fresh = (await GET(`/api/gecisler?limit=200&${cF.qs({cam: camId, noDir: true}).replace(/(^|&)baslangic=[^&]*/, "")}${since}`))
      .filter(p => !items.some(i => i.id === p.id));
    if (fresh.length) {
      fresh.forEach(upsert); renderStrip(); renderRows();
      toast(fresh.length === 1 ? `Yeni geçiş: ${DIR[fresh[0].direction]} · ${hms(fresh[0].ts)}` : `${fresh.length} yeni geçiş`);
    }
  }
  $("#lcsw")?.addEventListener("change", async e => {
    try { await api("PUT", `/api/canli-sayim/${encodeURIComponent(camId)}`, {enabled: e.target.checked});
      toast(e.target.checked ? "Canlı sayım açıldı" : "Canlı sayım kapatıldı"); pollLive(); }
    catch (err) { e.target.checked = !e.target.checked; toast(err.message, true); }
  });
  pollLive();
  const lcTimer = setInterval(() => { if (!document.hidden) pollLive().catch(() => {}); }, 10000);
  // Canlı: "şimdi" çizgisi ilerler; gün değişince şerit ve liste yeni güne geçer.
  const dayTimer = stillMode ? setInterval(async () => {
    // Bugün izleniyorsa gece yarısı yeni güne geç; geçmiş bir gün seçiliyse olduğu gibi kalsın.
    // Yalnızca bugünü izlerken gün değiştiyse (gece yarısı) yeni güne geç.
    if (watchingToday && dayStart() !== startMs) await showDay(ymd(new Date())).catch(() => {});
    setView(); updatePlayhead(); markRows();
  }, 5000) : 0;
  if (stillMode) { setView(); updatePlayhead(); }
  return {
    onKey(e) {
      if (card.onKey?.(e)) { e.preventDefault(); return; }
      if (e.key.toLowerCase() === "p") { toggle(); e.preventDefault(); }
      if (e.key.toLowerCase() === "b") { setBoxes(!showBoxes); e.preventDefault(); }
      if (e.key.toLowerCase() === "l" && W) { W.live(); e.preventDefault(); }
      if (e.key === "[") jump(-1); if (e.key === "]") jump(1);
    },
    cleanup() { W?.close();   // izleme akışını kapat
      clearInterval(lcTimer); clearInterval(dayTimer);
      cancelAnimationFrame(raf); raf = 0; vid.pause(); vid.removeAttribute("src"); vid.load(); window.removeEventListener("mousemove", onMove); window.removeEventListener("mouseup", onUp); window.removeEventListener("resize", onResize); tip.style.display = "none"; },
  };
}

// ================================================================== yönetim
// İzin seçici: izinler gruplar halinde alt alta, her birinin ne açtığı yazılı. "Panel görüntüleme" her
// kullanıcıda açıktır. Bir izin başka bir izni gerektiriyorsa (ör. düzeltme -> soruları cevaplama) o da seçilir;
// gerekli izin kaldırılırsa ona bağlı olanlar da kalkar. Sunucu aynı kuralı ayrıca uygular.
function permPicker(selected) {
  const info = ME.izin_bilgisi || [], sel = new Set(selected || []);
  const groups = [...new Set(info.map(p => p.grup))];
  const adOf = k => (info.find(x => x.kod === k) || {}).ad || k;
  return `<div class="permpick">${groups.map(g => `<fieldset><legend>${esc(g)}</legend>
    ${info.filter(p => p.grup === g).map(p => `<label class="permrow${p.sabit ? " fixed" : ""}">
      <input type="checkbox" value="${esc(p.kod)}" ${p.sabit || sel.has(p.kod) ? "checked" : ""} ${p.sabit ? "disabled" : ""}
        data-req="${esc(p.gerektirir.join(" "))}">
      <span><b>${esc(p.ad)}</b><small>${esc(p.aciklama)}${p.gerektirir.length ? ` Gerektirir: ${esc(p.gerektirir.map(adOf).join(", "))}.` : ""}</small></span>
    </label>`).join("")}</fieldset>`).join("")}</div>`;
}
function wirePermPicker(box, onChange) {
  box.addEventListener("change", e => {
    const cb = e.target.closest("input[type=checkbox]"); if (!cb) return;
    const all = [...box.querySelectorAll("input[type=checkbox]")], by = k => all.find(x => x.value === k);
    if (cb.checked) (cb.dataset.req || "").split(" ").filter(Boolean).forEach(r => { const x = by(r); if (x) x.checked = true; });
    else all.filter(x => (x.dataset.req || "").split(" ").includes(cb.value)).forEach(x => { x.checked = false; });
    onChange?.();
  });
}
const pickedPerms = box => [...box.querySelectorAll("input[type=checkbox]:checked")].map(x => x.value);
function permSummary(perms) {
  const info = ME.izin_bilgisi || [], free = info.filter(p => !p.sabit);
  const ex = free.filter(p => perms.includes(p.kod));
  if (ex.length === free.length) return "Tüm izinler";
  return ex.length ? ex.map(p => p.ad).join(", ") : "Yalnızca panel görüntüleme";
}

// Parola güncelleme penceresi: yönetici geçici parola belirler, kullanıcı ilk girişte kendi parolasını seçer.
// Parola sunucuda argon2id özeti olarak saklanır; kullanıcının açık oturumları kapanır.
function passwordDlg(username) {
  const d = document.createElement("dialog");
  d.className = "cdlg";
  d.innerHTML = `<form class="pwform" novalidate><b>${esc(username)} için yeni parola</b>
    <p>Bu parola geçicidir: kullanıcı ilk girişte kendi parolasını belirler. Kullanıcının açık oturumları kapanır.</p>
    <label>Yeni parola<input type="password" name="p1" maxlength="256" autocomplete="new-password"></label>
    <label>Yeni parola (tekrar)<input type="password" name="p2" maxlength="256" autocomplete="new-password"></label>
    <div class="err" role="alert"></div>
    <div class="cdlg-acts"><button class="btn" type="button" data-x="cancel">İptal</button><button class="btn pri" type="submit">Parolayı güncelle</button></div></form>`;
  document.body.appendChild(d);
  const f = d.querySelector("form"), err = d.querySelector(".err");
  d.querySelector("[data-x=cancel]").addEventListener("click", () => d.close());
  d.addEventListener("close", () => d.remove());
  f.addEventListener("submit", async e => {
    e.preventDefault();
    const p1 = f.elements.p1.value, p2 = f.elements.p2.value;
    if (p1.length < 10) { err.textContent = "Parola en az 10 karakter olmalı."; return; }
    if (p1 !== p2) { err.textContent = "Parolalar aynı değil."; return; }
    try {
      await api("PATCH", `/api/kullanicilar/${encodeURIComponent(username)}`, {password: p1});
      toast(`${username} parolası güncellendi; ilk girişte değiştirmesi istenecek`);
      d.close();
    } catch (x) { err.textContent = x.message; }
  });
  d.showModal(); f.elements.p1.focus();
}

// Kamera ekleme (cam yok) ya da çizgi / kör bölge düzenleme (cam var) penceresi. mode: "lines" | "zones".
// Görüntü kayıt cihazının en yeni karesidir. Çizgiler uçlarından ya da ortasından sürüklenir; kör bölge
// köşelere tek tek tıklanarak çizilir, köşeleri ya da tamamı sürüklenir. Kaydedince döner: Promise<kamera | null>.
function cameraDlg(cam, startMode = "lines") {
  const adding = !cam;
  return new Promise(resolve => {
    const d = document.createElement("dialog");
    d.className = "cdlg camdlg";
    d.setAttribute("aria-labelledby", "camdlgT");
    d.innerHTML = `<form novalidate><b id="camdlgT">${adding ? "Kamera ekle" : `${esc(cam.name)}: çizgiler ve kör bölgeler`}</b>
      ${adding ? `<div class="camdlg-f">
        <label data-cihaz hidden>Kayıt cihazı<select name="cihaz"></select></label>
        <label>Kayıt cihazı kanalı<select name="kanal"><option value="">Kanallar yükleniyor…</option></select></label>
        <label>Kamera adı<input type="text" name="name" maxlength="60" autocomplete="off"></label>
        <label>Konum (isteğe bağlı)<input type="text" name="location" maxlength="128" autocomplete="off" placeholder="ör. Mendirek yat girişi"></label></div>` : ""}
      <div class="seg sm camdlg-mode" role="tablist" aria-label="Düzenlenecek">
        <button type="button" role="tab" data-m="lines">Sayım çizgileri</button><button type="button" role="tab" data-m="zones">Kör bölgeler <span data-zc></span></button></div>
      <div class="camdlg-stage"><div class="camdlg-ph muted">${adding ? "Görüntü için kanal seçin" : "Görüntü yükleniyor…"}</div>
        <img alt="" hidden><svg hidden></svg></div>
      <div data-p="lines" class="camdlg-tools">
        <div class="camdlg-help"><span class="muted">Sarı A ve mavi B çizgilerini uçlarından ya da ortasından sürükleyin. Tekne önce birini, sonra diğerini geçince sayılır.</span>
          <span class="camdlg-dir">Giriş yönü: <b data-dir>–</b> <button class="btn sm" type="button" data-flip>Yönü çevir</button></span></div>
        <p class="camdlg-warn" role="note">⚠ Yanlış çizgi geçişleri kaçırır ya da çift sayar. Kaydedince sayım yeni çizgilerle yeniden başlar.</p></div>
      <div data-p="zones" class="camdlg-tools" hidden>
        <div class="camdlg-help"><span class="muted">Kör bölge, sistemin hiç bakmadığı alandır (iskele, bağlı tekneler, ön plan). <b>Yeni kör bölge</b>ye basıp köşelere tıklayın, en az 3 köşede <b>Bitir</b> (Enter). Seçili bölgenin köşelerini ya da tamamını sürükleyin; köşeye çift tıklama köşeyi siler.</span></div>
        <div class="camdlg-zbtns"><button class="btn sm pri" type="button" data-znew>Yeni kör bölge</button><button class="btn sm" type="button" data-zdone disabled>Bitir</button>
          <button class="btn sm" type="button" data-zcancel disabled>Vazgeç</button><button class="btn sm camrm" type="button" data-zdel disabled>Seçili bölgeyi sil</button></div>
        <p class="camdlg-warn" role="note">⚠ Kör bölgedeki tekneler görülmez ve sayılmaz. Teknelerin geçtiği yola kör bölge çizmeyin.</p></div>
      <div class="err" role="alert"></div>
      <div class="cdlg-acts"><button class="btn" type="button" data-x>İptal</button>
        <button class="btn pri" type="submit">${adding ? "Kamerayı ekle" : "Kaydet"}</button></div></form>`;
    document.body.appendChild(d);
    const f = d.querySelector("form"), err = d.querySelector(".err"), img = d.querySelector("img"),
      svg = d.querySelector("svg"), ph = d.querySelector(".camdlg-ph"), q = sel => d.querySelector(sel);
    const size = adding ? {width: 0, height: 0} : {width: cam.width, height: cam.height};
    let state = adding ? null : {a: copyLine(cam.line_a), b: copyLine(cam.line_b), order: cam.entry_order};
    let zones = adding ? [] : copyZones(cam.blind_zones), mode = startMode, zsel = -1, draft = null;
    let wired = false, result = null, seq = 0;
    const paint = () => {
      const z = mode === "zones";
      svg.innerHTML = zonesSvg(zones, z, zsel, draft) + (state ? linesSvg(state, !z) : "");
      svg.classList.toggle("drawing", !!draft);
      if (state) q("[data-dir]").textContent = dirWords(state);
      q("[data-zc]").textContent = zones.length ? `(${zones.length})` : "";
      d.querySelectorAll("[data-m]").forEach(b => { b.classList.toggle("on", b.dataset.m === mode); b.setAttribute("aria-selected", String(b.dataset.m === mode)); });
      d.querySelectorAll("[data-p]").forEach(p => { p.hidden = p.dataset.p !== mode; });
      q("[data-znew]").disabled = !!draft; q("[data-zdone]").disabled = !draft || draft.length < 3;
      q("[data-zcancel]").disabled = !draft; q("[data-zdel]").disabled = zsel < 0 || !!draft;
    };
    // ---- kör bölge düzenleme (yalnızca "Kör bölgeler" sekmesinde; çizgi tutamaçları o sırada çizilmez)
    const toPt = e => { const pt = svg.createSVGPoint(); pt.x = e.clientX; pt.y = e.clientY; const r = pt.matrixTransform(svg.getScreenCTM().inverse());
      return [Math.round(Math.max(0, Math.min(size.width, r.x))), Math.round(Math.max(0, Math.min(size.height, r.y)))]; };
    let zdrag = null;
    const wireZones = () => {
      svg.addEventListener("pointerdown", e => {
        if (mode !== "zones") return;
        const t = e.target, p = toPt(e);
        if (draft) { draft.push(p); paint(); e.preventDefault(); return; }
        if (t.classList.contains("zh")) { zsel = +t.dataset.z; zdrag = {z: zsel, j: +t.dataset.j}; }
        else if (t.classList.contains("zone-hit")) { zsel = +t.dataset.z; zdrag = {z: zsel, j: -1, last: p}; }
        else { zsel = -1; paint(); return; }
        e.preventDefault(); paint();
        try { svg.setPointerCapture(e.pointerId); } catch {}   // sürükleme görüntü dışına taşsa da sürsün
      });
      svg.addEventListener("pointermove", e => {
        if (!zdrag) return;
        const p = toPt(e), zone = zones[zdrag.z];
        if (zdrag.j >= 0) zone[zdrag.j] = p;
        else {
          let dx = p[0] - zdrag.last[0], dy = p[1] - zdrag.last[1];
          dx = Math.max(-Math.min(...zone.map(v => v[0])), Math.min(size.width - Math.max(...zone.map(v => v[0])), dx));
          dy = Math.max(-Math.min(...zone.map(v => v[1])), Math.min(size.height - Math.max(...zone.map(v => v[1])), dy));
          zone.forEach(v => { v[0] += dx; v[1] += dy; }); zdrag.last = p;
        }
        paint();
      });
      const zend = () => { zdrag = null; };
      svg.addEventListener("pointerup", zend); svg.addEventListener("pointercancel", zend);
      svg.addEventListener("dblclick", e => {
        if (mode !== "zones" || draft || !e.target.classList.contains("zh")) return;
        const z = zones[+e.target.dataset.z];
        if (z.length > 3) { z.splice(+e.target.dataset.j, 1); paint(); } else toast("Bir kör bölgede en az 3 köşe olmalı", true);
      });
    };
    const finishDraft = () => { if (draft && draft.length >= 3) { zones.push(draft); zsel = zones.length - 1; draft = null; paint(); } };
    const cancelDraft = () => { draft = null; paint(); };
    q("[data-znew]").addEventListener("click", () => { if (svg.hidden) return; draft = []; zsel = -1; paint(); });
    q("[data-zdone]").addEventListener("click", finishDraft);
    q("[data-zcancel]").addEventListener("click", cancelDraft);
    q("[data-zdel]").addEventListener("click", () => { if (zsel >= 0) { zones.splice(zsel, 1); zsel = -1; paint(); } });
    q(".camdlg-mode").addEventListener("click", e => {
      const b = e.target.closest("[data-m]"); if (!b) return;
      if (draft) { err.textContent = "Önce çizdiğiniz kör bölgeyi bitirin ya da vazgeçin."; return; }
      err.textContent = ""; mode = b.dataset.m; zsel = -1; paint();
    });
    d.addEventListener("keydown", e => {
      if (!draft) return;
      if (e.key === "Enter") { e.preventDefault(); finishDraft(); }
    });
    d.addEventListener("cancel", e => { if (draft) { e.preventDefault(); cancelDraft(); } });   // Esc: önce çizimi bırak
    const showLines = () => {
      svg.setAttribute("viewBox", `0 0 ${size.width} ${size.height}`);
      svg.hidden = false;
      if (!wired) { wired = true; attachLineEditor(svg, size, {get a() { return state.a; }, get b() { return state.b; }}, paint); wireZones(); }
      paint();
    };
    // Görüntüyü getirir; başarılıysa true. Başlıklardaki tam kare boyutu çizgi koordinatlarının ölçeğidir.
    const load = async url => {
      const my = ++seq;
      ph.hidden = false; ph.textContent = "Görüntü yükleniyor…"; img.hidden = svg.hidden = true;
      try {
        const r = await fetch(url, {credentials: "same-origin"});
        if (my !== seq) return false;
        if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch {} throw new Error(m); }
        const w = +r.headers.get("X-Kare-Genislik") || size.width || 1920, h = +r.headers.get("X-Kare-Yukseklik") || size.height || 1080;
        // Güvenlik ilkesi (CSP) blob: görüntülere izin vermez; data: adresi kullanılır.
        const blob = await r.blob();
        const dataUrl = await new Promise((ok, bad) => { const fr = new FileReader(); fr.onload = () => ok(fr.result); fr.onerror = bad; fr.readAsDataURL(blob); });
        if (my !== seq) return false;
        if (adding && (w !== size.width || h !== size.height || !state)) {   // yeni kanal: iki dikey çizgi, sağdan sola giriş
          const X = v => Math.round(w * v), Y = v => Math.round(h * v);
          state = {a: [[X(.65), Y(.2)], [X(.65), Y(.7)]], b: [[X(.35), Y(.2)], [X(.35), Y(.7)]], order: state?.order || "AB"};
          zones = []; zsel = -1; draft = null;   // başka boyutta kanal: eski kör bölgeler geçersiz
        }
        size.width = w; size.height = h;
        img.src = dataUrl; img.hidden = false; ph.hidden = true;
        showLines();
        return true;
      } catch (x) { if (my === seq) ph.textContent = `Görüntü alınamadı: ${x.message}`; return false; }
    };
    if (adding) {
      const sel = f.elements.kanal, nm = f.elements.name, dev = f.elements.cihaz;
      const cihaz = () => dev.value || "luxriot";
      const loadChannels = () => {
        sel.innerHTML = `<option value="">Kanallar yükleniyor…</option>`; err.textContent = "";
        const c0 = cihaz();
        GET(`/api/kameralar/kaynaklar?cihaz=${encodeURIComponent(c0)}`).then(list => {
          if (c0 !== cihaz()) return;   // bu arada başka cihaz seçildi
          const free = list.filter(c => !c.camera_active);
          sel.innerHTML = `<option value="">${free.length ? "Kanal seçin" : "Boşta kanal yok"}</option>` + list.map(c =>
            `<option value="${esc(String(c.id))}" data-title="${esc(c.title)}" ${c.camera_active ? "disabled" : ""}>${esc(c.title)} (kanal ${esc(String(c.id))})${
              c.camera_active ? ` · ${esc(c.camera_name)} kamerasında` : c.camera ? ` · kaldırılan ${esc(c.camera_name)}` : ""}</option>`).join("");
        }).catch(x => { sel.innerHTML = `<option value="">Kanal listesi alınamadı</option>`; err.textContent = x.message; });
      };
      // Birden çok kayıt cihazı tanımlıysa (backend/.env) cihaz seçilir; yalnızca Luxriot varsa seçim gizli kalır.
      GET("/api/kameralar/cihazlar").then(list => {
        const ok = list.filter(c => !c.hata);
        dev.innerHTML = ok.map(c => `<option value="${esc(c.ad)}">${esc(c.ad)} · ${esc(c.baslik)}${c.arsiv_var ? "" : " (arşivsiz: geçiş karesi saklanır)"}</option>`).join("");
        q("[data-cihaz]").hidden = ok.length <= 1 && (!ok.length || ok[0].ad === "luxriot");
        loadChannels();
      }).catch(() => loadChannels());
      dev.addEventListener("change", () => { seq++; loadChannels(); });
      sel.addEventListener("change", () => {
        if (!sel.value) return;
        if (!nm.value.trim() || nm.dataset.auto === "1") {   // ad boşsa kanal adından öner
          // Kayıt cihazındaki adlar Türkçe karaktersiz büyük harf (YONETIM): Türkçe küçültme "ı" üretirdi.
          nm.value = (sel.selectedOptions[0].dataset.title || "").toLowerCase()
            .replace(/(^|\s)\S/g, m => m.toUpperCase()).slice(0, 60);
          nm.dataset.auto = "1";
        }
        load(`/api/kameralar/kaynaklar/${encodeURIComponent(sel.value)}/kare?genislik=1280&cihaz=${encodeURIComponent(cihaz())}`);
      });
      nm.addEventListener("input", () => { nm.dataset.auto = "0"; });
    } else {
      (async () => {
        const base = `/api/kameralar/${encodeURIComponent(cam.id)}/kare?genislik=1280`;
        if (await load(base + "&an=simdi") || await load(base)) return;
        ph.textContent += " Çizgiler ve kör bölgeler görüntüsüz de düzenlenebilir.";
        showLines();
      })();
    }
    q("[data-flip]").addEventListener("click", () => { if (state) { state.order = state.order === "AB" ? "BA" : "AB"; paint(); } });
    q("[data-x]").addEventListener("click", () => d.close());
    d.addEventListener("close", () => { seq++; d.remove(); resolve(result); });
    f.addEventListener("submit", async e => {
      e.preventDefault(); err.textContent = "";
      if (draft) { err.textContent = "Önce çizdiğiniz kör bölgeyi bitirin ya da vazgeçin."; return; }
      if (adding && !f.elements.kanal.value) { err.textContent = "Kayıt cihazı kanalını seçin."; return; }
      if (adding && !f.elements.name.value.trim()) { err.textContent = "Kamera adını yazın."; return; }
      if (!state || svg.hidden) { err.textContent = "Görüntünün yüklenmesini bekleyin."; return; }
      if (linesCross(state.a, state.b)) { err.textContent = "A ve B çizgileri kesişmemeli."; return; }
      const btn = f.querySelector("[type=submit]"); btn.disabled = true;
      const lines = {line_a: state.a, line_b: state.b, entry_order: state.order};
      try {
        if (adding) {
          result = await POST("/api/kameralar", {...lines, blind_zones: zones,
                                                 kanal: /^\d+$/.test(f.elements.kanal.value) ? +f.elements.kanal.value : f.elements.kanal.value,
                                                 cihaz: f.elements.cihaz.value || "luxriot",
                                                 name: f.elements.name.value.trim(), location: f.elements.location.value.trim()});
        } else {   // yalnızca değişen kısım gönderilir
          const same = (x, y) => JSON.stringify(x) === JSON.stringify(y);
          result = cam;
          if (!same(lines, {line_a: cam.line_a, line_b: cam.line_b, entry_order: cam.entry_order}))
            result = await api("PUT", `/api/kameralar/${encodeURIComponent(cam.id)}/cizgiler`, lines);
          if (!same(zones, cam.blind_zones || []))
            result = await api("PUT", `/api/kameralar/${encodeURIComponent(cam.id)}/kor-bolgeler`, {zones});
          if (result === cam) result = null;   // değişiklik yok
        }
        d.close();
      } catch (x) { err.textContent = x.message; } finally { btn.disabled = false; }
    });
    paint();
    d.showModal();
  });
}

async function viewAdmin() {
  if (!canAny(["kamera", "kullanici", "veri", "sayim", "denetim"])) { location.hash = "#/"; return; }
  const none = Promise.resolve(null);
  const [users, gone] = await Promise.all([can("kullanici") ? GET("/api/kullanicilar") : none,
    can("kamera") ? GET("/api/kameralar/kaldirilan").catch(() => []) : none]);
  // Kamera adı ve canlı sayım tek kartta: her kameranın satırında adı, giriş yönü ve sayım anahtarı.
  const camCard = can("kamera") || can("sayim");
  $("#view").innerHTML = `<div class="admin">
    ${camCard ? `<div class="card" style="grid-column:1/-1"><h2>Kameralar ve canlı sayım <span class="r">${can("kamera")
        ? `<button class="btn pri sm" type="button" id="camadd">+ Kamera ekle</button>` : `sayım servisi: <code>liman-api canli-sayim</code>`}</span></h2>
      ${CAMS.length ? "" : `<div class="empty">Kamera yok. ${can("kamera") ? "“Kamera ekle” ile kayıt cihazındaki bir kanalı ekleyin." : ""}</div>`}
      <div class="camlines">${CAMS.map(c => `<div class="camline">
        <div class="mini"><img src="/api/kameralar/${esc(c.id)}/kare" alt="" width="${c.width}" height="${c.height}">
          <svg viewBox="0 0 ${c.width} ${c.height}" preserveAspectRatio="xMidYMid slice">${zonesSvg(c.blind_zones)}${linesSvg({a: c.line_a, b: c.line_b, order: c.entry_order}, false)}</svg></div>
        <div>${can("kamera") ? `<form class="camname" data-cam="${esc(c.id)}"><label class="muted" for="cn-${esc(c.id)}">Kamera adı</label>
            <input id="cn-${esc(c.id)}" name="name" value="${esc(c.name)}" maxlength="60" required autocomplete="off">
            <button class="btn sm" type="submit">Kaydet</button></form>` : `<b>${esc(c.name)}</b>`}
          ${c.location ? `<div class="muted">${esc(c.location)}</div>` : ""}
          <div class="muted">Giriş yönü: ${dirWords({a: c.line_a, b: c.line_b, order: c.entry_order})}</div>
          <div class="muted" style="font-size:12px">Son değişiklik: ${c.updated_by ? esc(c.updated_by) + " · " + esc(localTime(c.updated_at)) : "–"}</div>
          ${can("kamera") ? `<div class="camacts"><button class="btn sm" type="button" data-camlines="${esc(c.id)}">Sayım çizgileri</button>
            <button class="btn sm" type="button" data-camzones="${esc(c.id)}">Kör bölgeler${c.blind_zones?.length ? ` (${c.blind_zones.length})` : ""}</button>
            <button class="btn sm camrm" type="button" data-camrm="${esc(c.id)}">Kamerayı kaldır</button></div>` : ""}
          ${can("sayim") ? `<div class="camlc" data-lcbox="${esc(c.id)}"><span class="muted">Canlı sayım yükleniyor…</span></div>` : ""}
        </div></div>`).join("")}</div>
      ${gone?.length ? `<div class="camgone"><b>Kaldırılan kameralar</b> <span class="muted">geçişleri raporlarda duruyor</span>
        ${gone.map(g => `<div class="camgone-row"><span>${esc(g.name)} <span class="muted">· ${g.kanal ? `kanal ${g.kanal} · ` : ""}${esc(g.updated_by || "")} ${g.updated_at ? esc(localTime(g.updated_at)) : ""}</span></span>
          <button class="btn sm" type="button" data-camback="${esc(g.id)}">Geri al</button></div>`).join("")}</div>` : ""}
      ${can("sayim") ? `<p class="muted camnote">Anahtarı açık kameraları sayım servisi sayar. Servis çalışmıyorsa durum "Sayım servisi çalışmıyor" görünür.</p>` : ""}</div>` : ""}
    ${can("kullanici") ? `<div class="card" style="grid-column:1/-1"><h2>Kullanıcılar <span class="r">parolalar yalnızca argon2id özeti olarak saklanır</span></h2>
      <div class="tbl"><table class="users"><thead><tr><th>Kullanıcı</th><th>İzinler</th><th>Durum</th><th>Son giriş</th><th><span class="sr">İşlemler</span></th></tr></thead><tbody>
      ${users.map(u => `<tr><td>${esc(u.username)}${u.username === ME.username ? ` <span class="muted">(siz)</span>` : ""}<div class="muted" style="font-size:12px">${esc(u.full_name)}</div></td>
        <td class="psum" data-sum="${esc(u.username)}">${esc(permSummary(u.izinler))}</td>
        <td><select data-u="${esc(u.username)}" data-k="active" aria-label="${esc(u.username)} durumu"><option value="1" ${u.active ? "selected" : ""}>etkin</option><option value="0" ${u.active ? "" : "selected"}>kapalı</option></select></td>
        <td class="muted">${u.last_login ? esc(localTime(u.last_login)) : "–"}</td>
        <td class="acts"><button class="btn sm" type="button" data-perm="${esc(u.username)}" aria-expanded="false">İzinler</button>
          <button class="btn sm" type="button" data-pw="${esc(u.username)}">Parola güncelle</button>
          ${u.username === ME.username ? "" : `<button class="btn sm danger" type="button" data-del="${esc(u.username)}">Sil</button>`}</td></tr>
        <tr class="permedit" data-edit="${esc(u.username)}" hidden><td colspan="5"><div class="permbox">${permPicker(u.izinler)}
          <div class="permacts"><button class="btn pri sm" type="button" data-save="${esc(u.username)}">İzinleri kaydet</button>
          <button class="btn sm" type="button" data-perm="${esc(u.username)}">Kapat</button></div></div></td></tr>`).join("")}</tbody></table></div>
      <form class="form" id="uf" autocomplete="off" novalidate><b class="full">Yeni kullanıcı</b>
        <label>Kullanıcı adı<input type="text" name="username" maxlength="64" autocomplete="off"></label>
        <label>Ad soyad<input type="text" name="full_name" maxlength="128" autocomplete="off"></label>
        <label>Geçici parola<input type="password" name="password" maxlength="256" autocomplete="new-password"></label>
        <label>Geçici parola (tekrar)<input type="password" name="password2" maxlength="256" autocomplete="new-password"></label>
        <div class="full"><button class="btn" type="button" id="ufperm" aria-expanded="false" aria-controls="ufbox">İzinler</button>
          <span class="muted" id="ufsum">Yalnızca panel görüntüleme</span></div>
        <div class="full permbox" id="ufbox" hidden>${permPicker([])}</div>
        <div class="err full" id="uferr" role="alert"></div>
        <p class="muted full" style="margin:0">Kullanıcı ilk girişte kendi parolasını belirler.</p>
        <button class="btn pri full" type="submit">Kullanıcıyı ekle</button></form></div>` : ""}
    ${can("denetim") ? `<div class="card" style="grid-column:1/-1"><h2>Denetim kaydı <span id="audflt"></span><span class="r" id="audsub"></span></h2>
      <div class="tbl" id="audtbl"></div></div>` : ""}
  </div>`;
  const audRows = rows => rows.length ? `<table><thead><tr><th>Zaman</th><th>Kullanıcı</th><th>İşlem</th><th>Kayıt</th><th>IP</th></tr></thead><tbody>
    ${rows.map(a => `<tr><td>${esc(localTime(a.ts))}</td><td>${esc(a.user)}</td><td>${esc(a.action)}</td><td>${esc(a.entity)} ${esc(a.entity_id)}</td><td class="muted">${esc(a.ip)}</td></tr>`).join("")}</tbody></table>`
    : `<div class="empty">Bu süzgeçle denetim kaydı yok.</div>`;
  const dF = new Filter("denetim");
  async function loadAudit(rows) {
    if (!rows) {
      const [a, b] = dF.range(), p = new URLSearchParams({limit: "300"});
      if (a) p.append("baslangic", a + ":00"); if (b) p.append("bitis", b + ":00");
      dF.s.cams.forEach(c => p.append("kamera", c));
      rows = await GET(`/api/denetim?${p}`);
    }
    $("#audsub").textContent = `${rows.length} kayıt`;
    $("#audtbl").innerHTML = audRows(rows);
    return rows.length;
  }
  // Canlı sayım: her kameranın satırında durum rozeti ve aç/kapa anahtarı
  async function loadLive() {
    const l = await liveStates();
    for (const st of l) {
      const box = document.querySelector(`[data-lcbox="${CSS.escape(st.camera)}"]`); if (!box) continue;
      if (box.contains(document.activeElement)) continue;   // kullanıcı anahtarla uğraşırken yeniden çizme
      box.innerHTML = `<span class="lclabel">Canlı sayım</span>${lcBadge(st, true)}<label class="switch"><input type="checkbox" data-lc="${esc(st.camera)}" ${st.enabled ? "checked" : ""}><span></span>${st.enabled ? "Açık" : "Kapalı"}</label>`;
    }
  }
  $("#view .admin").addEventListener("change", async e => {
    const cb = e.target.closest("input[data-lc]"); if (!cb) return;
    try { await api("PUT", `/api/canli-sayim/${encodeURIComponent(cb.dataset.lc)}`, {enabled: cb.checked}); toast(cb.checked ? "Canlı sayım açıldı" : "Canlı sayım kapatıldı"); }
    catch (err) { toast(err.message, true); }
    cb.blur(); loadLive();
  });
  clearInterval(viewAdmin.timer);
  if (can("sayim")) { loadLive(); viewAdmin.timer = setInterval(() => { if (!$("[data-lcbox]")) clearInterval(viewAdmin.timer); else if (!document.hidden) loadLive(); }, 10000); }
  if (can("denetim")) {
    filterButton($("#audflt"), dF, {type: false, dir: false, onApply: () => loadAudit()});
    loadAudit(null);
  }
  $("#view").querySelectorAll("select[data-u]").forEach(s => s.addEventListener("change", async () => {
    try { await api("PATCH", `/api/kullanicilar/${encodeURIComponent(s.dataset.u)}`, {active: s.value === "1"}); toast("Kaydedildi"); }
    catch (e) { toast(e.message, true); viewAdmin(); }
  }));
  // Kullanıcı satırları: İzinler düğmesi izin listesini satırın altında açar; Parola güncelle pencere açar.
  $("#view").querySelectorAll(".permedit .permbox").forEach(b => wirePermPicker(b));
  $("table.users")?.addEventListener("click", async e => {
    const pb = e.target.closest("[data-perm]"), pw = e.target.closest("[data-pw]"), sv = e.target.closest("[data-save]");
    const del = e.target.closest("[data-del]");
    if (del) {
      const u = del.dataset.del;
      if (!await confirmDlg("Kullanıcı silinsin mi?", `"${u}" kullanıcısı silinecek ve açık oturumları kapanacak. Bu işlem geri alınamaz. `
        + `Verdiği cevaplar ve denetim kaydındaki geçmişi kullanıcı adıyla kalır.`, "Sil")) return;
      try { await DEL(`/api/kullanicilar/${encodeURIComponent(u)}`); toast(`${u} silindi`); viewAdmin(); }
      catch (err) { toast(err.message, true); }
    } else if (pb) {
      const u = pb.dataset.perm, row = document.querySelector(`tr[data-edit="${CSS.escape(u)}"]`);
      row.hidden = !row.hidden;
      document.querySelector(`button[data-perm="${CSS.escape(u)}"][aria-expanded]`)?.setAttribute("aria-expanded", String(!row.hidden));
    } else if (pw) passwordDlg(pw.dataset.pw);
    else if (sv) {
      const u = sv.dataset.save, row = document.querySelector(`tr[data-edit="${CSS.escape(u)}"]`);
      sv.disabled = true;
      try {
        await api("PATCH", `/api/kullanicilar/${encodeURIComponent(u)}`, {permissions: pickedPerms(row)});
        const fresh = (await GET("/api/kullanicilar")).find(x => x.username === u);
        if (fresh) document.querySelector(`[data-sum="${CSS.escape(u)}"]`).textContent = permSummary(fresh.izinler);
        row.hidden = true;
        toast(`${u} izinleri kaydedildi`);
        if (u === ME.username) { ME = await GET("/api/ben"); renderTop(location.hash); }
      } catch (err) { toast(err.message, true); } finally { sv.disabled = false; }
    }
  });
  // Kamera ekle / çizgileri düzenle / kaldır / geri al: kamera listesi değişince menü ve ana sayfa da güncellenir.
  const camsChanged = async msg => { CAMS = await GET("/api/kameralar"); renderTop(location.hash); toast(msg); viewAdmin(); };
  $("#camadd")?.addEventListener("click", async () => {
    const c = await cameraDlg(null);
    if (c) camsChanged(`"${c.name}" eklendi. Saymaya başlaması için canlı sayım anahtarını açın.`);
  });
  $("#view .admin").addEventListener("click", async e => {
    const ln = e.target.closest("[data-camlines], [data-camzones]"), rm = e.target.closest("[data-camrm]"), back = e.target.closest("[data-camback]");
    if (ln) {
      const zonesTab = "camzones" in ln.dataset;
      const c = await cameraDlg(CAMS.find(x => x.id === (ln.dataset.camlines || ln.dataset.camzones)), zonesTab ? "zones" : "lines");
      if (c) camsChanged(`${c.name}: ayarlar kaydedildi; canlı sayım yeni ayarlarla yeniden başlıyor`);
    } else if (rm) {
      const c = CAMS.find(x => x.id === rm.dataset.camrm);
      if (!await confirmDlg(`"${c.name}" kaldırılsın mı?`, "Kamera listelerden ve canlı sayımdan çıkar. Geçmiş geçişleri raporlarda "
        + "ve dışa aktarımda kalır. Kaldırılan kamera bu sayfadan geri alınabilir.", "Kaldır")) return;
      try { await DEL(`/api/kameralar/${encodeURIComponent(c.id)}`); camsChanged(`"${c.name}" kaldırıldı`); }
      catch (err) { toast(err.message, true); }
    } else if (back) {
      try { const c = await POST(`/api/kameralar/${encodeURIComponent(back.dataset.camback)}/geri-al`);
        camsChanged(`"${c.name}" geri alındı. Canlı sayım anahtarı kapalı.`); }
      catch (err) { toast(err.message, true); }
    }
  });
  $$("form.camname").forEach(f => f.addEventListener("submit", async e => {
    e.preventDefault();
    const name = f.elements.name.value.trim();
    if (!name) { toast("Kamera adı boş olamaz", true); return; }
    try {
      const r = await api("PUT", `/api/kameralar/${encodeURIComponent(f.dataset.cam)}/ad`, {name});
      Object.assign(CAMS.find(c => c.id === r.id) || {}, r);
      f.elements.name.value = r.name;
      renderTop(location.hash);   // sol menüdeki adlar da güncellensin
      toast(`Kamera adı "${r.name}" olarak kaydedildi`);
    } catch (err) { toast(err.message, true); }
  }));
  const ufbox = $("#ufbox");
  if (ufbox) {
    wirePermPicker(ufbox, () => { $("#ufsum").textContent = permSummary(pickedPerms(ufbox)); });
    $("#ufperm").addEventListener("click", () => { ufbox.hidden = !ufbox.hidden; $("#ufperm").setAttribute("aria-expanded", String(!ufbox.hidden)); });
  }
  $("#uf")?.addEventListener("submit", async e => {
    e.preventDefault();
    const f = e.target, err = $("#uferr"), v = n => f.elements[n].value;
    err.textContent = "";
    if (!/^[a-zA-Z0-9_.-]{3,64}$/.test(v("username").trim())) { err.textContent = "Kullanıcı adı 3-64 karakter olmalı: harf, rakam, _ . -"; return; }
    if (v("password").length < 10) { err.textContent = "Geçici parola en az 10 karakter olmalı."; return; }
    if (v("password") !== v("password2")) { err.textContent = "Parolalar aynı değil."; return; }
    try {
      await POST("/api/kullanicilar", {username: v("username").trim(), full_name: v("full_name").trim(), password: v("password"),
                                      permissions: pickedPerms(ufbox)});
      toast(`Kullanıcı eklendi: ${v("username").trim()}`); viewAdmin();
    } catch (x) { err.textContent = x.message; }
  });
}

route();

// Arka plan denizi: gerçek su gibi gölgelenen yüzey. Yedi yönlü dalganın toplamından her
// noktanın eğimi hesaplanır; su, eğime göre gökyüzünü yansıtır (Fresnel), derinde kendi rengini
// gösterir, güneş/ay ışığı dalgalarda parıldayan bir yol çizer, uzak su sise karışır.
// Düşük çözünürlükte hesaplanıp yumuşatılarak büyütülür; 25 kare/sn ile sınırlı, ağır gelirse
// çözünürlüğü kendiliğinden düşürür. Sekme gizliyken durur, hareket azaltma açıksa tek kare.
(function seaBackground() {
  const host = document.querySelector(".seabg");
  if (!host) return;
  const cv = document.createElement("canvas");
  host.replaceChildren(cv);
  const ctx = cv.getContext("2d");
  const off = document.createElement("canvas"), octx = off.getContext("2d");
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  const CAM_H = 5, FOV = 0.34, FOG = 170, SPEED = 0.55;
  // hızlı sinüs: tablo (cos = çeyrek tur ileri)
  const N = 4096, MASK = N - 1, Q = N / 4, TO_I = N / (2 * Math.PI);
  const SIN = new Float32Array(N + Q);
  for (let i = 0; i < N + Q; i++) SIN[i] = Math.sin(i / TO_I);
  // [dalga boyu (m), yön (rad, kameraya doğru 0), göreli genlik]
  const WAVES = [[15, 0.35, 1], [9.5, -0.45, 0.8], [6.2, 0.95, 0.62], [3.9, -1.15, 0.5],
                 [2.5, 0.2, 0.42], [1.6, -0.75, 0.32], [0.95, 1.3, 0.25]].map(([L, a, r], i) => {
    const k = 2 * Math.PI / L;
    return { L, kx: k * Math.sin(a), kz: -k * Math.cos(a), w: Math.sqrt(9.8 * k) * SPEED, A: L * 0.017 * r, ph: i * 1.91 };
  });
  let W = 0, H = 0, Hs = 0, Hw = 0, dpr = 1, sc = 3, w = 0, h = 0, boat = null, img = null, col = null, raf = 0, last = 0, cost = 0;
  const hex = s => { s = (s || "#000000").trim().replace("#", ""); return [0, 2, 4].map(i => parseInt(s.slice(i, i + 2), 16)); };
  const rgb = (c, a = 1) => `rgba(${c[0]},${c[1]},${c[2]},${a})`;
  const shade = (c, f) => c.map(v => Math.round(v * f));
  function colors() {
    const cs = getComputedStyle(document.documentElement), g = n => hex(cs.getPropertyValue(n));
    col = { deep: g("--water-deep"), scatter: g("--water-scatter"), zenith: g("--water-sky-top"),
            horizon: g("--water-sky-low"), sun: g("--water-sun"), haze: g("--water-haze"),
            sunI: parseFloat(cs.getPropertyValue("--water-sun-power")) || 1 };
    boat = { hull: g("--boat-hull"), sail: g("--boat-sail"), trim: g("--boat-trim"), mast: g("--boat-mast"),
             light: parseFloat(cs.getPropertyValue("--boat-light")) || 0 };
  }
  function size() {
    const r = host.getBoundingClientRect();
    dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    W = Math.max(1, Math.round(r.width)); H = Math.max(1, Math.round(r.height));
    cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
    Hs = Math.round(H * 0.42); Hw = H - Hs;              // üstte gökyüzü (şeffaf), altta su
    w = Math.max(40, Math.ceil(W / sc)); h = Math.max(20, Math.ceil(Hw / sc));
    off.width = w; off.height = h;
    img = octx.createImageData(w, h);
  }
  // Güneş/ay: alçakta, tam karşıda; yansıması suda parıltılı bir yol olur
  const SUN = (() => { const v = [0.12, 0.13, 1], l = Math.hypot(...v); return v.map(x => x / l); })();
  // Gökteki ışık: koyu temada hilal (suya düşen ışık yolunun tam üstünde), açık temada güneş.
  let moon = null;
  function makeMoon(r) {                                 // hilal bir kez çizilip saklanır
    const S = Math.ceil(r * 7), m = S / 2, px = Math.ceil(S * dpr);
    const c = document.createElement("canvas"); c.width = c.height = px;
    const g = c.getContext("2d"); g.scale(dpr, dpr);
    const glow = g.createRadialGradient(m, m, r * 0.8, m, m, m);
    glow.addColorStop(0, "rgba(195,218,240,0.24)"); glow.addColorStop(0.35, "rgba(160,190,225,0.08)"); glow.addColorStop(1, "rgba(160,190,225,0)");
    g.fillStyle = glow; g.fillRect(0, 0, S, S);
    g.fillStyle = "rgba(120,140,165,0.18)";              // karanlık kısım: dünya ışığıyla belli belirsiz
    g.beginPath(); g.arc(m, m, r, 0, Math.PI * 2); g.fill();
    const lit = document.createElement("canvas"); lit.width = lit.height = px;
    const l = lit.getContext("2d"); l.scale(dpr, dpr);
    const dg = l.createRadialGradient(m + r * 0.35, m + r * 0.3, r * 0.1, m, m, r);
    dg.addColorStop(0, "#FCF7E6"); dg.addColorStop(1, "#E0D8BE");
    l.fillStyle = dg; l.beginPath(); l.arc(m, m, r, 0, Math.PI * 2); l.fill();
    l.fillStyle = "rgba(140,132,112,0.2)";               // ay denizleri
    for (const [dx, dy, rr] of [[0.42, 0.12, 0.2], [0.6, -0.22, 0.13], [0.2, 0.52, 0.15], [0.66, 0.38, 0.09]]) {
      l.beginPath(); l.arc(m + dx * r, m + dy * r, rr * r, 0, Math.PI * 2); l.fill();
    }
    l.globalCompositeOperation = "destination-out";     // gölge: aydınlık kenar sağ altta, güneşe bakar
    const sx = m - r * 0.52, sy = m - r * 0.36, eg = l.createRadialGradient(sx, sy, r * 0.9, sx, sy, r * 1.06);
    eg.addColorStop(0, "rgba(0,0,0,1)"); eg.addColorStop(1, "rgba(0,0,0,0)");   // yumuşak gölge sınırı
    l.fillStyle = eg; l.beginPath(); l.arc(sx, sy, r * 1.06, 0, Math.PI * 2); l.fill();
    g.drawImage(lit, 0, 0, S, S);
    return { c, S, r };
  }
  function drawSky(Hs, Hw) {
    const aspect = W / Hw;
    const cx = (0.5 + SUN[0] / SUN[2] / (aspect * FOV)) * W;
    const cy = Hs - (SUN[1] / SUN[2] / FOV + 0.012) * Hw;
    if (boat.light > 0) {
      const r = Math.max(9, Math.round(Hw * 0.075));
      if (!moon || moon.r !== r || moon.dpr !== dpr) { moon = makeMoon(r); moon.dpr = dpr; }
      ctx.drawImage(moon.c, cx - moon.S / 2, cy - moon.S / 2, moon.S, moon.S);
    } else {
      const r = Math.max(8, Hw * 0.07);
      const glow = ctx.createRadialGradient(cx, cy, 0, cx, cy, r * 9);
      glow.addColorStop(0, "rgba(255,236,190,0.95)"); glow.addColorStop(0.13, "rgba(255,222,160,0.5)");
      glow.addColorStop(0.4, "rgba(255,226,175,0.16)"); glow.addColorStop(1, "rgba(255,230,185,0)");
      ctx.fillStyle = glow; ctx.fillRect(cx - r * 9, cy - r * 9, r * 18, r * 18);
      const disc = ctx.createRadialGradient(cx - r * 0.2, cy - r * 0.2, 0, cx, cy, r);
      disc.addColorStop(0, "#FFFDF4"); disc.addColorStop(0.7, "#FFF1C8"); disc.addColorStop(1, "#FFDD94");
      ctx.fillStyle = disc; ctx.beginPath(); ctx.arc(cx, cy, r, 0, Math.PI * 2); ctx.fill();
    }
  }
  function draw(ms) {
    const t0 = performance.now(), t = ms / 1000, d8 = img.data, aspect = W / Hw;
    const { deep, scatter, zenith, horizon, sun, haze, sunI } = col;
    const att = new Float32Array(WAVES.length);
    let p = 0;
    for (let j = 0; j < h; j++) {
      const sy = (j + 0.5) / h + 0.012;                 // 0 = ufuk
      const vy = -sy * FOV, d = CAM_H / (sy * FOV);       // bu satırın sudaki uzaklığı
      // piksel ayak izinden küçük dalgalar uzakta söndürülür (titreşim/kırılma olmasın)
      const foot = Math.max(d * aspect * FOV / w, d * d * FOV / (CAM_H * h)) * 2.2;
      for (let q = 0; q < WAVES.length; q++) att[q] = Math.min(1, Math.max(0, (WAVES[q].L / foot - 1) * 0.7));
      const fog = 1 - Math.exp(-d / FOG);
      for (let i = 0; i < w; i++, p += 4) {
        const vx = ((i + 0.5) / w - 0.5) * aspect * FOV;
        const X = vx * d, Z = d;
        let hh = 0, hx = 0, hz = 0;
        for (let q = 0; q < WAVES.length; q++) {
          const a = att[q]; if (!a) continue;
          const wv = WAVES[q], ph = wv.kx * X + wv.kz * Z - wv.w * t + wv.ph;
          const ix = (ph * TO_I | 0) & MASK, s = SIN[ix], c = SIN[ix + Q], A = wv.A * a;
          hh += A * s; hx += A * wv.kx * c; hz += A * wv.kz * c;
        }
        // yüzey normali ve bakış yönü
        let nx = -hx, ny = 1, nz = -hz; const nl = 1 / Math.hypot(nx, ny, nz); nx *= nl; ny *= nl; nz *= nl;
        const vl = 1 / Math.hypot(vx, vy, 1), Vx = vx * vl, Vy = vy * vl, Vz = vl;
        const dn = Vx * nx + Vy * ny + Vz * nz;           // < 0
        const Rx = Vx - 2 * dn * nx, Ry = Vy - 2 * dn * ny, Rz = Vz - 2 * dn * nz;
        const cosI = Math.min(1, Math.max(0, -dn));
        const F = 0.02 + 0.98 * Math.pow(1 - cosI, 5);    // Fresnel: yatık bakışta ayna gibi
        const e = Math.sqrt(Math.min(1, Math.max(0, Ry * 2.2)));
        const rs = Rx * SUN[0] + Ry * SUN[1] + Rz * SUN[2];
        const spec = rs > 0 ? (Math.pow(rs, 420) * 2.6 + Math.pow(rs, 24) * 0.08) * sunI : 0;
        const sct = Math.min(1, Math.max(0, 0.3 + hh * 1.6)) * 0.55;   // dalga sırtında ışık geçer
        for (let ch = 0; ch < 3; ch++) {
          const water = deep[ch] + (scatter[ch] - deep[ch]) * sct;
          const sky = horizon[ch] + (zenith[ch] - horizon[ch]) * e;
          let v = water + (sky - water) * F + sun[ch] * spec;
          v += (haze[ch] - v) * fog * 0.92;
          d8[p + ch] = v;
        }
        d8[p + 3] = 255;
      }
    }
    octx.putImageData(img, 0, 0);
    ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = "high";
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, cv.width, cv.height);
    ctx.drawImage(off, 0, Math.round(Hs * dpr), cv.width, cv.height - Math.round(Hs * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    drawSky(Hs, Hw);
    // ufuk çizgisi sert kalmasın: su, üstteki gökyüzüne sisle karışır
    const hz = ctx.createLinearGradient(0, Hs - 26, 0, Hs + 6);
    hz.addColorStop(0, rgb(col.haze, 0)); hz.addColorStop(1, rgb(col.haze, 1));
    ctx.fillStyle = hz; ctx.fillRect(0, Hs - 26, W, 32);
    drawBoat(t, Hs, Hw);
    cost = cost * 0.9 + (performance.now() - t0) * 0.1;
    if (cost > 14 && sc < 7) { sc++; cost = 0; size(); }  // yavaş makinede kendini hafifletir
  }
  // ---- Yelkenli: dalganın o noktadaki yüksekliğiyle iner kalkar, eğimiyle baş-kıç yapar.
  // Su hattı küçük dalgalarla gövdede dalgalanır, batan kısım suyun altından belli belirsiz
  // görünür; gövde suya gölge düşürür, baş ve kıçta köpük, çevresinde halkalar oluşur,
  // yansıması dalgalarla kırık kırık titrer. Ölçüler metre cinsinden (10 m'lik bir slup).
  const sprite = document.createElement("canvas"), sctx = sprite.getContext("2d");
  const BOAT_Z = 50, BOAT_FX = 0.25, TOP = 14.4, BELOW = 0.9;
  // Türk bayrağı (oranlar: ay merkezi 0.53G, r 0.25G; iç daire 0.59G, r 0.2G; yıldız 0.73G, R 0.125G)
  const FLAG = (() => {
    const c = document.createElement("canvas"), G = 160; c.width = 240; c.height = G;
    const g = c.getContext("2d");
    g.fillStyle = "#E30A17"; g.fillRect(0, 0, c.width, G);
    g.fillStyle = "#fff"; g.beginPath(); g.arc(0.531 * G, G / 2, 0.25 * G, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#E30A17"; g.beginPath(); g.arc(0.594 * G, G / 2, 0.2 * G, 0, Math.PI * 2); g.fill();
    g.fillStyle = "#fff"; g.beginPath();
    for (let k = 0; k < 10; k++) {                       // bir ucu aya bakan beş köşeli yıldız
      const r = k % 2 ? 0.125 * G * 0.382 : 0.125 * G, a = Math.PI + k * Math.PI / 5;
      g.lineTo(0.729 * G + r * Math.cos(a), G / 2 + r * Math.sin(a));
    }
    g.closePath(); g.fill();
    return c;
  })();
  function surface(X, Z, t, minL) {                     // suyun o noktadaki yüksekliği ve eğimi
    let hh = 0, hx = 0;
    for (const wv of WAVES) {
      if (wv.L < minL) continue;
      const ph = wv.kx * X + wv.kz * Z - wv.w * t + wv.ph;
      hh += wv.A * Math.sin(ph); hx += wv.A * wv.kx * Math.cos(ph);
    }
    return [hh, hx];
  }
  const qb = (a, c, b, u) => (1 - u) * (1 - u) * a + 2 * (1 - u) * u * c + u * u * b;   // ikinci derece eğri
  const sheerY = x => qb(-1.05, -0.95, -1.45, (x + 4.6) / 9.6);
  function paintBoat(b, t, light) {
    const { hull, sail, trim, mast } = boat;
    const lw = w => { b.lineWidth = w; };
    // ---- gövde
    b.beginPath();
    b.moveTo(-4.6, -1.05);
    b.quadraticCurveTo(0, -0.95, 5.0, -1.45);            // borda hattı (baş biraz yüksek)
    b.quadraticCurveTo(4.72, -0.5, 4.08, 0.05);          // baş bodoslaması
    b.quadraticCurveTo(3.4, 0.55, 1.5, 0.6);
    b.lineTo(-3.6, 0.5);
    b.quadraticCurveTo(-4.2, 0.4, -4.3, 0.05);
    b.lineTo(-4.6, -1.05);                               // ayna
    b.closePath();
    const hg = b.createLinearGradient(0, -1.45, 0, 0.3);
    hg.addColorStop(0, rgb(hull)); hg.addColorStop(0.25, rgb(hull));
    hg.addColorStop(0.75, rgb(shade(hull, 0.84))); hg.addColorStop(1, rgb(shade(hull, 0.74)));
    b.fillStyle = hg; b.fill();
    b.save(); b.clip();
    b.fillStyle = rgb(shade(trim, 1.1)); b.fillRect(-6, -0.2, 12, 1);         // su hattı boyası (zehirli boya)
    b.fillStyle = rgb(trim); b.fillRect(-6, -0.27, 12, 0.07);
    b.strokeStyle = rgb(trim); lw(0.06);                                      // borda şeridi
    b.beginPath(); b.moveTo(-4.7, -0.8); b.quadraticCurveTo(0, -0.72, 5, -1.17); b.stroke();
    b.fillStyle = rgb([12, 22, 32], 0.88);                                    // gövde pencereleri
    b.beginPath(); b.moveTo(-0.9, -0.93); b.lineTo(1.8, -1.03); b.lineTo(1.72, -0.94); b.lineTo(-0.85, -0.86); b.closePath(); b.fill();
    b.beginPath(); b.moveTo(-2.2, -0.9); b.lineTo(-1.3, -0.92); b.lineTo(-1.32, -0.86); b.lineTo(-2.2, -0.85); b.closePath(); b.fill();
    const sh = b.createLinearGradient(-4.6, 0, 5, 0);                         // ay/güneş sağdan: sol taraf gölgede
    sh.addColorStop(0, "rgba(0,0,0,0.18)"); sh.addColorStop(0.6, "rgba(0,0,0,0)");
    b.fillStyle = sh; b.fillRect(-5, -2, 10.5, 3);
    b.restore();
    b.strokeStyle = "rgba(255,255,255,0.55)"; lw(0.045);                      // bordada ışık
    b.beginPath(); b.moveTo(-4.55, -1.03); b.quadraticCurveTo(0, -0.93, 4.95, -1.43); b.stroke();
    b.strokeStyle = rgb(trim, 0.7); lw(0.035);                                // küpeşte
    b.beginPath(); b.moveTo(-4.6, -1.09); b.quadraticCurveTo(0, -0.99, 5.0, -1.49); b.stroke();
    // ---- kamara, sprayhood
    b.beginPath();
    b.moveTo(-2.5, -1.0); b.lineTo(-2.25, -1.66); b.lineTo(0.95, -1.74); b.quadraticCurveTo(1.7, -1.6, 2.15, -1.15); b.lineTo(2.2, -1.08); b.closePath();
    const cg = b.createLinearGradient(0, -1.74, 0, -1.0);
    cg.addColorStop(0, rgb(hull)); cg.addColorStop(1, rgb(shade(hull, 0.86)));
    b.fillStyle = cg; b.fill();
    b.fillStyle = light > 0 ? "rgba(255,196,110,0.85)" : rgb([18, 30, 42], 0.85);  // gece içeride ışık yanar
    b.beginPath(); b.moveTo(-1.95, -1.38); b.lineTo(1.25, -1.45); b.quadraticCurveTo(1.55, -1.4, 1.6, -1.3); b.lineTo(-1.95, -1.27); b.closePath(); b.fill();
    b.fillStyle = rgb(shade(trim, 1.35));
    b.beginPath(); b.moveTo(-2.75, -1.62); b.quadraticCurveTo(-2.6, -2.22, -1.95, -2.22); b.lineTo(-1.45, -2.18); b.lineTo(-1.25, -1.68); b.closePath(); b.fill();
    b.fillStyle = rgb([20, 32, 44], 0.7);
    b.beginPath(); b.moveTo(-2.2, -2.05); b.lineTo(-1.6, -2.05); b.lineTo(-1.5, -1.8); b.lineTo(-2.35, -1.8); b.closePath(); b.fill();
    // ---- direk (incelerek yükselir), gurcatalar, bumba
    b.fillStyle = rgb(mast);
    b.beginPath(); b.moveTo(0.6, -1.7); b.lineTo(0.79, -1.7); b.lineTo(0.75, -13.3); b.lineTo(0.66, -13.3); b.closePath(); b.fill();
    b.fillStyle = "rgba(255,255,255,0.35)"; b.fillRect(0.74, -13.2, 0.03, 11.4);
    b.strokeStyle = rgb(mast); lw(0.05);
    b.beginPath(); b.moveTo(0.45, -6.6); b.lineTo(0.95, -6.6); b.moveTo(0.5, -10.1); b.lineTo(0.9, -10.1); b.stroke();
    b.fillStyle = rgb(mast);
    b.beginPath(); b.moveTo(0.72, -2.68); b.lineTo(-3.95, -2.5); b.lineTo(-3.95, -2.35); b.lineTo(0.72, -2.5); b.closePath(); b.fill();
    // ---- ana yelken: hafif dolgun, arka kenarı rüzgârla titrer; panel dikişleri ve balenler
    const fl = 0.14 * Math.sin(t * 2.9) + 0.05 * Math.sin(t * 7.1 + 1);
    const head = [0.68, -13.0], tack = [0.68, -2.75], clew = [-3.8, -2.56], roach = [-2.75 - fl, -8.1];
    b.save();
    b.beginPath();
    b.moveTo(...head); b.lineTo(...tack); b.lineTo(...clew);
    b.quadraticCurveTo(roach[0], roach[1], head[0], head[1]);
    b.closePath();
    const mg = b.createLinearGradient(0.7, 0, -3.8, 0);
    mg.addColorStop(0, rgb(shade(sail, 0.86))); mg.addColorStop(0.12, rgb(sail));
    mg.addColorStop(0.5, rgb(shade(sail, 0.95))); mg.addColorStop(1, rgb(shade(sail, 0.8)));
    b.fillStyle = mg; b.fill();
    b.clip();
    const vg = b.createLinearGradient(0, -13, 0, -2.6);                      // tepeye doğru hafif gölge
    vg.addColorStop(0, "rgba(0,0,0,0.10)"); vg.addColorStop(0.4, "rgba(0,0,0,0)"); vg.addColorStop(1, "rgba(0,0,0,0.06)");
    b.fillStyle = vg; b.fillRect(-4.5, -13.5, 6, 11.5);
    b.strokeStyle = rgb(shade(sail, 0.72), 0.35); lw(0.022);
    for (let y = -3.7; y > -12.6; y -= 0.95) {                               // panel dikişleri
      b.beginPath(); b.moveTo(0.7, y); b.lineTo(-4.2, y + 0.55 + (y + 3) * 0.04); b.stroke();
    }
    b.restore();
    b.strokeStyle = rgb(shade(sail, 0.66), 0.6); lw(0.05);
    for (const u of [0.2, 0.42, 0.64, 0.84]) {                               // balenler (arka kenardan içe)
      const lx = qb(clew[0], roach[0], head[0], u), ly = qb(clew[1], roach[1], head[1], u);
      b.beginPath(); b.moveTo(lx, ly); b.lineTo(lx + 1.25 * (1 - u * 0.5), ly + 0.06); b.stroke();
    }
    // ---- cenova (ön yelken): ana yelkenin önünde, arka kenarında gölge
    b.beginPath();
    b.moveTo(0.76, -11.7); b.lineTo(4.88, -1.55);
    b.quadraticCurveTo(3.0, -1.45, 1.15, -2.0);
    b.quadraticCurveTo(0.95 - fl * 0.6, -6.8, 0.76, -11.7);
    b.closePath();
    const jg = b.createLinearGradient(4.8, 0, 0.9, 0);
    jg.addColorStop(0, rgb(sail)); jg.addColorStop(0.7, rgb(shade(sail, 0.92))); jg.addColorStop(1, rgb(shade(sail, 0.78)));
    b.fillStyle = jg; b.fill();
    b.strokeStyle = rgb(shade(sail, 0.7), 0.5); lw(0.03); b.stroke();
    // ---- donanım halatları, baş/kıç babaları, vardavela
    b.strokeStyle = rgb(mast, 0.85); lw(0.025);
    b.beginPath();
    b.moveTo(0.7, -13.25); b.lineTo(4.95, -1.5);          // ön istralya
    b.moveTo(0.7, -13.25); b.lineTo(-4.5, -1.1);          // kıç istralya
    b.moveTo(1.15, -2.0); b.lineTo(-0.7, -1.12);          // cenova iskotası
    b.moveTo(-3.6, -2.45); b.lineTo(-3.4, -1.05);         // ana iskota
    b.stroke();
    b.strokeStyle = rgb(mast, 0.8); lw(0.035);
    b.beginPath();
    b.moveTo(4.65, -1.47); b.lineTo(4.55, -2.05); b.lineTo(3.65, -1.98); b.lineTo(3.65, -1.36);   // baş babası
    b.moveTo(-4.5, -1.06); b.lineTo(-4.45, -1.72); b.lineTo(-3.75, -1.7); b.lineTo(-3.75, -1.03); // kıç babası
    b.stroke();
    lw(0.022);
    b.beginPath();
    for (const off of [0.62, 0.34]) {                      // iki sıra vardavela teli
      b.moveTo(-3.75, sheerY(-3.75) - off);
      for (let x = -3.3; x <= 3.65; x += 0.45) b.lineTo(x, sheerY(x) - off);
    }
    for (let x = -2.4; x < 3.6; x += 1.35) { b.moveTo(x, sheerY(x) - 0.04); b.lineTo(x, sheerY(x) - 0.64); }  // puntel
    b.stroke();
    // ---- kıçta gönderde Türk bayrağı: şeritler hâlinde dalgalanır, kıvrımlarda gölgelenir.
    // Rüzgâr baştan estiği için bayrak kıça doğru uçar; bu yüzden arka yüzü (ayna görüntüsü) görünür.
    b.strokeStyle = rgb(mast); lw(0.055);
    b.beginPath(); b.moveTo(-4.42, -1.7); b.lineTo(-4.8, -3.42); b.stroke();
    const FL = 1.65, FH = 1.1, hx0 = -4.78, fy = -3.36, N = 16;
    b.save();
    b.translate(hx0, fy); b.scale(-1, 1);                 // gönderden kıça (sola) doğru
    for (let i = 0; i < N; i++) {
      const u = i / N, ph = t * 6.5 - i * 0.75;
      const dy = Math.sin(ph) * 0.07 * (0.25 + u) + u * u * 0.12;   // uca doğru daha çok dalgalanır, hafif sarkar
      const x = u * FL, sw0 = FL / N + 0.01;
      b.drawImage(FLAG, i * FLAG.width / N, 0, FLAG.width / N, FLAG.height, x, dy, sw0, FH);
      const sh = Math.cos(ph);                             // kıvrımın ışığa dönük/ters yüzü
      b.fillStyle = sh > 0 ? `rgba(0,0,0,${0.16 * sh})` : `rgba(255,255,255,${0.1 * -sh})`;
      b.fillRect(x, dy, sw0, FH);
    }
    if (light > 0) { b.fillStyle = "rgba(8,16,26,0.32)"; b.fillRect(0, -0.1, FL + 0.05, FH + 0.4); }
    b.restore();
    // ---- gece: direk tepesinde demir feneri
    if (light > 0) {
      const g = b.createRadialGradient(0.7, -13.55, 0, 0.7, -13.55, 0.95);
      g.addColorStop(0, `rgba(255,250,232,${light})`); g.addColorStop(0.22, `rgba(255,240,205,${0.5 * light})`); g.addColorStop(1, "rgba(255,240,200,0)");
      b.fillStyle = g; b.fillRect(-0.4, -14.6, 2.2, 2.2);
    }
  }
  function drawBoat(t, Hs, Hw) {
    const aspect = W / Hw, X = (BOAT_FX - 0.5) * aspect * FOV * BOAT_Z;
    const [heave, slope] = surface(X, BOAT_Z, t, 2.4);  // tekne küçük dalgaları hissetmez
    const roll = Math.atan(slope) * 1.3 + 0.03 * Math.sin(t * 0.83);
    const pxm = Hw / (BOAT_Z * FOV);                    // bu uzaklıkta 1 m kaç piksel
    const toY = h => Hs + ((CAM_H - h) / (BOAT_Z * FOV) - 0.012) * Hw;
    const toX = x => (x / (aspect * FOV * BOAT_Z) + 0.5) * W;
    const sx = toX(X) + Math.sin(t * 0.21) * 0.3 * pxm, wy = toY(heave);
    const ox = 6.9 * pxm, wl = TOP * pxm, bw = 12.7 * pxm, bh = (TOP + BELOW) * pxm;
    const sw = Math.ceil(bw * dpr), sh = Math.ceil(bh * dpr);
    if (sprite.width !== sw || sprite.height !== sh) { sprite.width = sw; sprite.height = sh; }
    const b = sctx;
    b.setTransform(1, 0, 0, 1, 0, 0); b.clearRect(0, 0, sw, sh);
    b.setTransform(dpr * pxm, 0, 0, dpr * pxm, dpr * ox, dpr * wl);
    b.rotate(-roll);
    paintBoat(b, t, boat.light);
    b.setTransform(1, 0, 0, 1, 0, 0);
    b.globalCompositeOperation = "source-atop";          // uzaklık sisi teknenin renklerini de örter
    b.fillStyle = rgb(col.haze, (1 - Math.exp(-BOAT_Z / FOG)) * 0.3);
    b.fillRect(0, 0, sw, sh);
    b.globalCompositeOperation = "source-over";
    const x0 = sx - ox, top = wy - wl;
    // su yüzeyinin gövde boyunca gerçek çizgisi (küçük dalgalar dahil)
    const line = [];
    for (let x = x0 - 2; x <= x0 + bw + 2; x += 3) {
      const Xw = ((x / W) - 0.5) * aspect * FOV * BOAT_Z;
      line.push([x, toY(surface(Xw, BOAT_Z, t, 0)[0])]);
    }
    // gövdenin suya düşen gölgesi
    const sg = ctx.createRadialGradient(sx, wy + 0.25 * pxm, 0, sx, wy + 0.25 * pxm, 5.5 * pxm);
    sg.addColorStop(0, rgb(col.deep, 0.45)); sg.addColorStop(1, rgb(col.deep, 0));
    ctx.save(); ctx.translate(sx, wy + 0.25 * pxm); ctx.scale(1, 0.16); ctx.translate(-sx, -(wy + 0.25 * pxm));
    ctx.fillStyle = sg; ctx.fillRect(sx - 6 * pxm, wy - 6 * pxm, 12 * pxm, 12 * pxm);
    ctx.restore();
    // çevresine yayılan halkalar (tekne iner kalktıkça)
    for (let r = 0; r < 2; r++) {
      const ph = ((t * 0.33 + r * 0.5) % 1);
      ctx.strokeStyle = rgb(col.horizon, 0.18 * (1 - ph)); ctx.lineWidth = 1;
      ctx.beginPath(); ctx.ellipse(sx, wy + 0.2 * pxm, (4.8 + ph * 4) * pxm, (0.35 + ph * 0.5) * pxm, 0, 0, Math.PI * 2); ctx.stroke();
    }
    // yansıma: ters çevrilmiş ince şeritler, dalgayla yana kayar, kırılır ve solar
    const step = 2, len = wl * 0.85;
    for (let k = 0; k < len; k += step) {
      const srcY = Math.max(0, Math.round((wl - k - step) * dpr));
      const dx = Math.sin(t * 1.6 + k * 0.29) * (0.5 + k * 0.07) + Math.sin(t * 2.7 + k * 0.71) * 0.6;
      const broken = 0.55 + 0.45 * Math.sin(k * 0.83 + t * 2.2);
      ctx.globalAlpha = 0.34 * broken * Math.pow(1 - k / len, 1.3);
      ctx.drawImage(sprite, 0, srcY, sw, Math.max(1, Math.round(step * dpr)), x0 + dx, wy + k + 0.3 * pxm, bw, step);
    }
    ctx.globalAlpha = 1;
    // suyun altında kalan kısım belli belirsiz görünür
    ctx.save();
    ctx.beginPath(); ctx.moveTo(line[0][0], line[0][1]);
    for (const [x, y] of line) ctx.lineTo(x, y);
    ctx.lineTo(x0 + bw + 2, wy + BELOW * pxm + 4); ctx.lineTo(x0 - 2, wy + BELOW * pxm + 4); ctx.closePath();
    ctx.clip(); ctx.globalAlpha = 0.14;
    ctx.drawImage(sprite, x0, top, bw, bh);
    ctx.restore();
    // suyun üstü: dalgalı su hattına kadar
    ctx.save();
    ctx.beginPath(); ctx.moveTo(x0 - 2, top - 4);
    ctx.lineTo(line[0][0], line[0][1]);
    for (const [x, y] of line) ctx.lineTo(x, y);
    ctx.lineTo(x0 + bw + 2, top - 4); ctx.closePath();
    ctx.clip();
    ctx.drawImage(sprite, x0, top, bw, bh);
    ctx.restore();
    // baş ve kıçta, gövdenin suya değdiği yerde köpük
    const foamAt = (mx, n, spread) => {
      for (let i = 0; i < n; i++) {
        const fxp = sx + (mx + (i / n - 0.5) * spread) * pxm;
        const yy = line[Math.max(0, Math.min(line.length - 1, Math.round((fxp - x0 + 2) / 3)))][1];
        const a = 0.25 + 0.25 * Math.sin(t * 3.3 + i * 2.1);
        ctx.fillStyle = rgb(col.horizon, a);
        ctx.beginPath(); ctx.ellipse(fxp, yy + 0.04 * pxm, (0.12 + 0.1 * ((i * 7) % 3)) * pxm, 0.05 * pxm + 0.5, 0, 0, Math.PI * 2); ctx.fill();
      }
    };
    foamAt(4.15, 7, 1.0); foamAt(-4.25, 6, 0.9); foamAt(0, 12, 7.5);
  }
  function loop(ms) {
    raf = requestAnimationFrame(loop);
    if (ms - last < 40) return;
    last = ms;
    draw(ms);
  }
  function start() {
    cancelAnimationFrame(raf);
    if (!W || !col) return;
    if (still.matches) draw(20000); else raf = requestAnimationFrame(loop);
  }
  colors(); size(); start();
  new ResizeObserver(() => { size(); if (still.matches) draw(20000); }).observe(host);
  window.addEventListener("liman-tema", () => { colors(); if (still.matches) draw(20000); });
  still.addEventListener("change", start);
})();

// ------------------------------------------------------------------ bildirimler (Telegram)
// Sekmeler: Kurallar · Alıcılar · Şablonlar · Cihaz Uyarıları · Geçmiş. Sunucu: /api/bildirim/... ("bildirim" izni).
const NTABS = [["kurallar", "Kurallar"], ["alicilar", "Alıcılar"], ["sablonlar", "Şablonlar"], ["cihaz", "Cihaz Uyarıları"], ["test", "Test Mesajı"], ["gecmis", "Geçmiş"]];
const NDIR = {entry: "Giriş", exit: "Çıkış", both: "Giriş ve çıkış"};
const NKIND = {gecis: "Geçiş bildirimi", cihaz_kopma: "Cihaz koptu", cihaz_geri: "Cihaz geri geldi"};
const NSTATUS = {bekliyor: ["Bekliyor", "warn"], gonderiliyor: ["Gönderiliyor", "info"], gonderildi: ["Gönderildi", "ok"], basarisiz: ["Başarısız", "err"]};
const NMSGKIND = {gecis: "Geçiş", cihaz: "Cihaz", test: "Test"};
const nbadge = (text, cls) => `<span class="nb ${cls}">${esc(text)}</span>`;
const nfieldRe = /\{([^{}]*)\}/g;
// Sunucudaki template_errors ile aynı kurallar (kaydederken sunucu da denetler).
function nmsgHtml(text, logo, small) {
  return `<div class="nmsg${logo ? " logo" : ""}"><div class="npre${small ? " sm" : ""}">${esc(text)}</div></div>`;
}
function ntplCheck(body, kind, N) {
  const ok = N.alanlar[kind] || [], errs = [];
  if (!body.trim()) errs.push("Şablon boş olamaz");
  if (body.length > 1000) errs.push("Şablon en fazla 1000 karakter olabilir");
  for (const m of body.matchAll(nfieldRe)) if (!ok.includes(m[1])) errs.push(`Bilinmeyen alan: {${m[1]}}`);
  if ((body.match(/\{/g) || []).length !== (body.match(/\}/g) || []).length) errs.push("Süslü parantezler eşleşmiyor");
  return [...new Set(errs)];
}
const ntplRender = (body, N) => body.replace(nfieldRe, (m, k) => k in N.ornek ? N.ornek[k] : m);
function ndays(days, N) {
  const d = [...(days || [])].sort();
  if (d.length === 7) return "Her gün";
  if (!d.length) return "Gün seçilmedi";
  if (d.join() === "0,1,2,3,4") return "Hafta içi";
  if (d.join() === "5,6") return "Hafta sonu";
  return d.map(i => N.gunler[i]).join(", ");
}
const nranges = r => r && r.length ? r.map(([a, b]) => `${a}–${b}`).join(", ") : "Bütün gün";

async function viewNotify() {
  if (!can("bildirim")) { location.hash = "#/"; return; }
  let tab = "kurallar";
  try { const t = localStorage.getItem("liman-bildirim-sekme"); if (NTABS.some(x => x[0] === t)) tab = t; } catch {}
  $("#view").innerHTML = `<div class="notify">
    <div class="card"><h2>Telegram bildirimleri <span class="r nstate" id="nstate"></span></h2>
      <div class="ntabs" role="tablist" aria-label="Bildirim bölümleri">${NTABS.map(([k, t]) => `<button type="button" role="tab" data-tab="${k}" aria-selected="${k === tab}" class="${k === tab ? "on" : ""}">${esc(t)}</button>`).join("")}</div>
      <div id="ntab" class="ntab" role="tabpanel"><div class="empty">Yükleniyor…</div></div></div></div>`;
  let N = null, R = [], RC = [], T = [], timer = null;
  async function meta() {
    [N, RC, T] = await Promise.all([GET("/api/bildirim/durum"), GET("/api/bildirim/alicilar"), GET("/api/bildirim/sablonlar")]);
    const w = N.isci || {};
    $("#nstate").innerHTML = [N.token ? nbadge("Bot bağlı", "ok") : nbadge("Bot token tanımlı değil", "err"),
      w.calisiyor ? nbadge("Gönderici çalışıyor", "ok") : nbadge("Gönderici çalışmıyor", "err"),
      N.dis_izleme ? nbadge(w.dis_izleme_son === false ? "Dış izleme: sinyal gitmedi" : "Dış izleme açık", w.dis_izleme_son === false ? "warn" : "ok") : nbadge("Dış izleme yok", "mute"),
      (N.sayilar.basarisiz ? nbadge(`${N.sayilar.basarisiz} başarısız`, "err") : "")].join(" ");
  }
  const recipName = id => (RC.find(r => r.id === id) || {}).name || `#${id}`;
  const tplOpts = (kind, sel) => T.filter(t => t.kind === kind).map(t => `<option value="${t.id}" ${t.id === sel ? "selected" : ""}>${esc(t.name)}</option>`).join("");
  const recipPick = (sel, name) => RC.length ? `<div class="npick">${RC.map(r => `<label class="chk"><input type="checkbox" name="${name}" value="${r.id}" ${sel.includes(r.id) ? "checked" : ""}> ${esc(r.name)}${r.active ? "" : ` <span class="muted">(pasif)</span>`}</label>`).join("")}</div>`
    : `<div class="muted">Önce <a href="#" data-goto="alicilar">Alıcılar</a> sekmesinden alıcı ekleyin.</div>`;
  const tabEl = () => $("#ntab");
  async function show(k) {
    tab = k; clearInterval(timer); timer = null;
    try { localStorage.setItem("liman-bildirim-sekme", k); } catch {}
    document.querySelectorAll(".ntabs button").forEach(b => { b.classList.toggle("on", b.dataset.tab === k); b.setAttribute("aria-selected", String(b.dataset.tab === k)); });
    tabEl().innerHTML = `<div class="empty">Yükleniyor…</div>`;
    try {
      await meta();
      await ({kurallar: showRules, alicilar: showRecipients, sablonlar: showTemplates, cihaz: showDevice, test: showTest, gecmis: showHistory}[k])();
    } catch (e) { tabEl().innerHTML = `<div class="empty err">Yüklenemedi: ${esc(e.message)}</div>`; }
  }

  // ---------------- kurallar
  async function showRules() {
    R = await GET("/api/bildirim/kurallar");
    tabEl().innerHTML = `<div class="nbar"><p class="muted">Canlı sayımda kaydedilen geçiş, uyan her kural için seçili alıcılara gider. Saatler İstanbul saatidir; gece yarısını aşan aralıkta (ör. 22:00–06:00) gün, aralığın başladığı gündür.</p>
      <button class="btn pri" type="button" id="nrNew">Yeni kural</button></div>
      <div id="nrEdit"></div>
      ${R.length ? `<div class="nlist">${R.map(r => `<div class="nitem">
        <div class="nmain"><div class="nhead"><b>${esc(r.name)}</b>${r.active ? nbadge("Aktif", "ok") : nbadge("Pasif", "mute")}${r.photo ? nbadge("Fotoğraflı", "info") : ""}</div>
          <div class="muted">${esc(NDIR[r.direction])} · ${esc(ndays(r.days, N))} · ${esc(nranges(r.ranges))}</div>
          <div class="muted">${r.cameras.length ? esc(r.cameras.map(c => camName(c)).join(", ")) : "Bütün kameralar"} · ${r.recipients.length ? esc(r.recipients.map(recipName).join(", ")) : `<span class="err">alıcı yok</span>`}</div></div>
        <div class="nacts"><button class="btn sm" type="button" data-redit="${r.id}">Düzenle</button><button class="btn sm danger" type="button" data-rdel="${r.id}">Sil</button></div></div>`).join("")}</div>`
      : `<div class="empty">Henüz kural yok. “Yeni kural” ile ilk kuralı ekleyin.</div>`}`;
  }
  function ruleForm(r) {
    r = r || {name: "", active: true, direction: "both", days: [0, 1, 2, 3, 4, 5, 6], ranges: [], cameras: [], recipients: [], template_id: (T.find(t => t.kind === "gecis") || {}).id, photo: false, cooldown_s: 30};
    const rangeRow = ([a, b] = ["22:00", "06:00"]) => `<div class="nrange"><input type="time" value="${esc(a)}" aria-label="Başlangıç" required><span>–</span><input type="time" value="${esc(b)}" aria-label="Bitiş" required><button class="btn sm" type="button" data-rrm aria-label="Aralığı kaldır">×</button></div>`;
    $("#nrEdit").innerHTML = `<form class="nform card" id="nrf" novalidate data-id="${r.id || ""}"><h2>${r.id ? "Kuralı düzenle" : "Yeni kural"}</h2><div class="nfgrid">
      <label class="full">Kural adı<input type="text" name="name" maxlength="64" value="${esc(r.name)}" required></label>
      <div><span class="nl">Durum</span><label class="switch"><input type="checkbox" name="active" ${r.active ? "checked" : ""}><span></span>Aktif</label></div>
      <div><span class="nl">Yön</span><div class="seg" id="nrDir">${["entry", "exit", "both"].map(d => `<button type="button" data-dir="${d}" class="${r.direction === d ? "on" : ""}">${d === "both" ? "İkisi" : NDIR[d]}</button>`).join("")}</div></div>
      <div class="full"><span class="nl">Günler</span><div class="ndays" id="nrDays">${N.gunler.map((g, i) => `<button type="button" data-day="${i}" aria-pressed="${r.days.includes(i)}" class="${r.days.includes(i) ? "on" : ""}">${g}</button>`).join("")}
        <span class="ndq"><button type="button" class="lnk" data-dq="all">Her gün</button><button type="button" class="lnk" data-dq="wd">Hafta içi</button><button type="button" class="lnk" data-dq="we">Hafta sonu</button></span></div></div>
      <div class="full"><span class="nl">Saat aralıkları <span class="muted">(boş bırakılırsa bütün gün)</span></span><div id="nrRanges">${r.ranges.map(rangeRow).join("")}</div>
        <button class="btn sm" type="button" id="nrAddRange">Aralık ekle</button></div>
      <div class="full"><span class="nl">Kameralar <span class="muted">(hiçbiri seçilmezse hepsi)</span></span><div class="npick">${CAMS.map(c => `<label class="chk"><input type="checkbox" name="cam" value="${esc(c.id)}" ${r.cameras.includes(c.id) ? "checked" : ""}> ${esc(c.name)}</label>`).join("")}</div></div>
      <div class="full"><span class="nl">Alıcılar</span>${recipPick(r.recipients, "rc")}</div>
      <label>Şablon<select name="template">${tplOpts("gecis", r.template_id)}</select></label>
      <label>Tekrar engeli (sn)<input type="number" name="cooldown" min="0" max="3600" value="${r.cooldown_s}"><small class="muted">Aynı kamera, yön ve türde bu süre içindeki ikinci geçiş için mesaj gitmez</small></label>
      <div class="full"><label class="switch"><input type="checkbox" name="photo" ${r.photo ? "checked" : ""}><span></span>Fotoğraf ekle</label> <span class="muted">Geçiş anının kırpılmış görüntüsü; alınamazsa mesaj metin olarak gider.</span></div>
      <div class="err full" id="nrErr" role="alert"></div>
      <div class="full nfacts"><button class="btn pri" type="submit">Kaydet</button><button class="btn" type="button" id="nrCancel">Vazgeç</button></div></div></form>`;
    const f = $("#nrf");
    f.scrollIntoView({behavior: "smooth", block: "start"});
    f.addEventListener("click", e => {
      const b = e.target.closest("button"); if (!b) return;
      if (b.dataset.dir) f.querySelectorAll("[data-dir]").forEach(x => x.classList.toggle("on", x === b));
      else if (b.dataset.day !== undefined) { const on = !b.classList.contains("on"); b.classList.toggle("on", on); b.setAttribute("aria-pressed", String(on)); }
      else if (b.dataset.dq) { const want = {all: [0, 1, 2, 3, 4, 5, 6], wd: [0, 1, 2, 3, 4], we: [5, 6]}[b.dataset.dq];
        f.querySelectorAll("[data-day]").forEach(x => { const on = want.includes(+x.dataset.day); x.classList.toggle("on", on); x.setAttribute("aria-pressed", String(on)); }); }
      else if (b.id === "nrAddRange") $("#nrRanges").insertAdjacentHTML("beforeend", rangeRow());
      else if (b.hasAttribute("data-rrm")) b.closest(".nrange").remove();
      else if (b.id === "nrCancel") $("#nrEdit").innerHTML = "";
    });
    f.addEventListener("submit", async e => {
      e.preventDefault();
      const body = {name: f.elements.name.value.trim(), active: f.elements.active.checked,
        direction: f.querySelector("[data-dir].on")?.dataset.dir || "both",
        days: [...f.querySelectorAll("[data-day].on")].map(x => +x.dataset.day),
        ranges: [...f.querySelectorAll(".nrange")].map(x => [...x.querySelectorAll("input")].map(i => i.value)),
        cameras: [...f.querySelectorAll("input[name=cam]:checked")].map(x => x.value),
        recipients: [...f.querySelectorAll("input[name=rc]:checked")].map(x => +x.value),
        template_id: f.elements.template.value ? +f.elements.template.value : null, photo: f.elements.photo.checked, cooldown_s: +f.elements.cooldown.value || 0};
      const err = !body.name ? "Kural adı yazın" : !body.days.length ? "En az bir gün seçin"
        : body.ranges.some(([a, b]) => !a || !b) ? "Saat aralıklarının iki ucunu da girin" : !body.recipients.length ? "En az bir alıcı seçin" : "";
      $("#nrErr").textContent = err; if (err) return;
      try { await api(f.dataset.id ? "PUT" : "POST", `/api/bildirim/kurallar${f.dataset.id ? "/" + f.dataset.id : ""}`, body); toast("Kural kaydedildi"); showRules(); }
      catch (x) { $("#nrErr").textContent = x.message; }
    });
  }

  // ---------------- alıcılar
  async function showRecipients() {
    tabEl().innerHTML = `<div class="nbar"><p class="muted">Kişi ya da grup. Chat ID'yi öğrenmek için alıcı bota bir mesaj yazar (grupta bot gruba eklenir); ID, <code>@userinfobot</code> ya da botun <code>getUpdates</code> yanıtından alınır. Grup ID'leri <code>-</code> ile başlar.</p></div>
      ${RC.length ? `<div class="tbl"><table class="ntable"><thead><tr><th>Ad</th><th>Chat ID</th><th>Durum</th><th></th></tr></thead><tbody>
        ${RC.map(r => `<tr><td>${esc(r.name)}</td><td><code>${esc(r.chat_id)}</code></td><td>${r.active ? nbadge("Aktif", "ok") : nbadge("Pasif", "mute")}</td>
          <td class="nacts"><button class="btn sm" type="button" data-rtest="${r.id}">Test mesajı</button><button class="btn sm" type="button" data-rcedit="${r.id}">Düzenle</button>
          <button class="btn sm" type="button" data-rctog="${r.id}">${r.active ? "Pasifleştir" : "Etkinleştir"}</button><button class="btn sm danger" type="button" data-rcdel="${r.id}">Sil</button></td></tr>`).join("")}</tbody></table></div>`
      : `<div class="empty">Henüz alıcı yok. Aşağıdan kişi ya da grup ekleyin.</div>`}
      <form class="form" id="nrcf" novalidate data-id=""><b class="full" id="nrcfT">Yeni alıcı</b>
        <label>Ad<input type="text" name="name" maxlength="64" placeholder="ör. Liman ofisi" required></label>
        <label>Chat ID<input type="text" name="chat" maxlength="32" placeholder="ör. 123456789 ya da -100…" required autocomplete="off"></label>
        <div class="err full" id="nrcErr" role="alert"></div>
        <div class="full nfacts"><button class="btn pri" type="submit">Kaydet</button><button class="btn" type="button" id="nrcCancel" hidden>Vazgeç</button></div></form>`;
    const f = $("#nrcf");
    f.addEventListener("submit", async e => {
      e.preventDefault();
      const name = f.elements.name.value.trim(), chat = f.elements.chat.value.trim();
      const err = !name ? "Ad yazın" : !/^(-?\d{1,20}|@[A-Za-z0-9_]{5,32})$/.test(chat) ? "Chat ID sayı olmalı (grup için başında - olur) ya da @kanal_adi" : "";
      $("#nrcErr").textContent = err; if (err) return;
      const id = f.dataset.id, cur = RC.find(r => r.id === +id);
      try { await api(id ? "PUT" : "POST", `/api/bildirim/alicilar${id ? "/" + id : ""}`, {name, chat_id: chat, active: cur ? cur.active : true});
        toast("Alıcı kaydedildi"); show("alicilar"); }
      catch (x) { $("#nrcErr").textContent = x.message; }
    });
    $("#nrcCancel").addEventListener("click", () => show("alicilar"));
  }

  // ---------------- şablonlar
  async function showTemplates() {
    tabEl().innerHTML = `<div class="nbar"><p class="muted">Alanlar mesaj gönderilirken gerçek değerlerle doldurulur. Mesaj düz metin gider.</p><button class="btn pri" type="button" id="ntNew">Yeni şablon</button></div>
      <div id="ntEdit"></div>
      <div class="nlist">${T.map(t => `<div class="nitem"><div class="nmain"><div class="nhead"><b>${esc(t.name)}</b>${nbadge(NKIND[t.kind], t.kind === "gecis" ? "info" : t.kind === "cihaz_kopma" ? "warn" : "ok")}${t.logo ? nbadge("Amblem", "mute") : ""}</div>
        ${nmsgHtml(ntplRender(t.body, N), t.logo, true)}</div>
        <div class="nacts"><button class="btn sm" type="button" data-tedit="${t.id}">Düzenle</button><button class="btn sm danger" type="button" data-tdel="${t.id}">Sil</button></div></div>`).join("")}</div>`;
  }
  function tplForm(t) {
    t = t || {name: "", kind: "gecis", body: "🕒 {tarih} · {saat}\n⚓ {yon} – {tekne_turu}\n📍 {kamera} kamerası", logo: false};
    $("#ntEdit").innerHTML = `<form class="nform card" id="ntf" novalidate data-id="${t.id || ""}"><h2>${t.id ? "Şablonu düzenle" : "Yeni şablon"}</h2><div class="nfgrid">
      <label>Ad<input type="text" name="name" maxlength="64" value="${esc(t.name)}" required></label>
      <label>Tür<select name="kind">${Object.entries(NKIND).map(([k, v]) => `<option value="${k}" ${k === t.kind ? "selected" : ""}>${v}</option>`).join("")}</select></label>
      <div class="full"><span class="nl">Alanlar <span class="muted">(tıklayınca imlecin olduğu yere eklenir)</span></span><div class="nfields" id="ntFields"></div></div>
      <label class="full">Mesaj<textarea name="body" rows="5" maxlength="1000">${esc(t.body)}</textarea></label>
      <div class="full"><label class="switch"><input type="checkbox" name="logo" ${t.logo ? "checked" : ""}><span></span>Mesajın başında amblem</label>
        <p class="muted">Açıkken mesaj, üstünde ince bir amblem şeridi olan görsel olarak gider; metin görselin altında yazar. Kuralda fotoğraf açıksa amblem fotoğrafın üstüne eklenir.</p></div>
      <div class="full"><span class="nl">Önizleme <span class="muted">(örnek değerlerle)</span></span><div id="ntPre" aria-live="polite"></div></div>
      <div class="err full" id="ntErr" role="alert"></div>
      <div class="full nfacts"><button class="btn pri" type="submit">Kaydet</button><button class="btn" type="button" id="ntCancel">Vazgeç</button></div></div></form>`;
    const f = $("#ntf"), ta = f.elements.body, kind = f.elements.kind;
    const fields = () => { $("#ntFields").innerHTML = (N.alanlar[kind.value] || []).map(k => { const help = (N.alan_aciklama || {})[k]; return `<button type="button" class="nchip" data-field="${k}" title="${esc(help || N.alan_adlari[k] || k)}">${esc(N.alan_adlari[k] || k)} <code>{${k}}</code></button>`; }).join(""); };
    const preview = () => { const errs = ntplCheck(ta.value, kind.value, N); $("#ntPre").innerHTML = nmsgHtml(ntplRender(ta.value, N) || " ", f.elements.logo.checked); $("#ntErr").textContent = errs.join(" · "); ta.setAttribute("aria-invalid", String(!!errs.length)); };
    fields(); preview();
    f.scrollIntoView({behavior: "smooth", block: "start"});
    kind.addEventListener("change", () => { fields(); preview(); });
    ta.addEventListener("input", preview);
    f.elements.logo.addEventListener("change", preview);
    $("#ntFields").addEventListener("click", e => {
      const b = e.target.closest("[data-field]"); if (!b) return;
      const ins = `{${b.dataset.field}}`, a = ta.selectionStart ?? ta.value.length, z = ta.selectionEnd ?? a;
      ta.value = ta.value.slice(0, a) + ins + ta.value.slice(z); ta.focus(); ta.setSelectionRange(a + ins.length, a + ins.length); preview();
    });
    $("#ntCancel").addEventListener("click", () => { $("#ntEdit").innerHTML = ""; });
    f.addEventListener("submit", async e => {
      e.preventDefault();
      const errs = ntplCheck(ta.value, kind.value, N); if (!f.elements.name.value.trim()) errs.unshift("Şablon adı yazın");
      if (errs.length) { $("#ntErr").textContent = errs.join(" · "); return; }
      try { await api(f.dataset.id ? "PUT" : "POST", `/api/bildirim/sablonlar${f.dataset.id ? "/" + f.dataset.id : ""}`, {name: f.elements.name.value.trim(), kind: kind.value, body: ta.value, logo: f.elements.logo.checked});
        toast("Şablon kaydedildi"); show("sablonlar"); }
      catch (x) { $("#ntErr").textContent = x.message; }
    });
  }

  // ---------------- cihaz uyarıları
  async function showDevice() {
    const D = await GET("/api/bildirim/cihaz");
    const dur = (a, b) => { const s = Math.max(0, ((b ? new Date(b) : new Date()) - new Date(a)) / 1000);
      return s >= 3600 ? `${Math.floor(s / 3600)} sa ${Math.floor(s % 3600 / 60)} dk` : s >= 60 ? `${Math.floor(s / 60)} dk ${Math.round(s % 60)} sn` : `${Math.round(s)} sn`; };
    const human = s => !(s >= 10) ? "" : s % 3600 === 0 ? `${s / 3600} saat` : s % 60 === 0 ? `${s / 60} dakika` : s > 60 ? `${Math.floor(s / 60)} dk ${s % 60} sn` : "";
    tabEl().innerHTML = `<div class="ndev">
      <form class="ndsec${D.device_enabled ? "" : " off"}" id="ndf" novalidate>
        <div class="ndhead"><div><h3>Kesinti uyarısı</h3>
          <p class="muted">Bir kameradan ya da sayım servisinden bir süre veri gelmezse Telegram'a uyarı gider; cihaz geri gelince kesinti süresiyle ikinci bir mesaj gelir. Geçiş kurallarının saatlerinden bağımsız, 7/24 çalışır.</p></div>
          <label class="switch"><input type="checkbox" name="on" ${D.device_enabled ? "checked" : ""}><span></span><i id="ndOnTxt">${D.device_enabled ? "Açık" : "Kapalı"}</i></label></div>
        <div class="nfgrid ndbody">
          <label>Uyarı için bekleme süresi<span class="ndunit"><input type="number" name="thr" min="10" max="86400" value="${D.device_threshold_s}"><span>saniye</span><span class="muted" id="ndHuman">${human(D.device_threshold_s)}</span></span>
            <small class="muted">Bu süre boyunca veri gelmezse uyarı gönderilir.</small></label>
          <div><span class="nl">Alıcılar</span>${recipPick(D.device_recipients, "drc")}</div>
          <label>Kesinti başlayınca gidecek mesaj<select name="down">${tplOpts("cihaz_kopma", D.down_template_id)}</select></label>
          <label>Cihaz geri gelince gidecek mesaj<select name="up">${tplOpts("cihaz_geri", D.up_template_id)}</select></label>
        </div>
        <div class="ndfoot"><div class="err" id="ndErr" role="alert"></div><button class="btn pri" type="submit">Kaydet</button></div>
      </form>
      <section class="ndplain"><h3 class="nh3">Son kesintiler <span class="muted">· son ${saklamaGun()} gün</span></h3>
      ${D.kesintiler.length ? `<div class="tbl"><table class="ntable"><thead><tr><th>Cihaz</th><th>Neden</th><th>Başlangıç</th><th>Süre</th><th>Durum</th></tr></thead><tbody>
        ${D.kesintiler.map(o => `<tr><td>${esc(camName(o.device))}</td><td>${esc(o.reason)}</td><td>${esc(localTime(o.started_at))}</td><td>${dur(o.started_at, o.ended_at)}</td>
          <td>${o.ended_at ? nbadge("Bitti", "mute") : nbadge("Sürüyor", "err")}${o.notified_at ? " " + nbadge("Uyarıldı", "info") : ""}</td></tr>`).join("")}</tbody></table></div>`
      : `<div class="empty">Kayıtlı kesinti yok.</div>`}</section>
      <details class="ndsec ndext"><summary><span><b>Dış izleme</b> <span class="muted">· bilgisayar kapanırsa ya da internet giderse</span></span>${N.dis_izleme ? nbadge("Tanımlı", "ok") : nbadge("Tanımlı değil", "mute")}</summary>
        <p>Bilgisayar kapanırsa ya da internet kesilirse bu sistem mesaj gönderemez. Bunun için dışarıdan izleme kullanın:</p>
        <ol><li>Healthchecks.io gibi bir serviste "kalp atışı" (heartbeat) denetimi açın.</li>
          <li>Verdiği adresi <code>backend/.env</code> dosyasına <code>LIMAN_DIS_IZLEME_URL=…</code> satırı olarak yazın.</li>
          <li>Sistem her dakika bu adrese sinyal gönderir; sinyal kesilirse servis sizi Telegram'dan uyarır.</li></ol></details>
    </div>`;
    const f = $("#ndf"), el = f.elements;
    el.on.addEventListener("change", () => { f.classList.toggle("off", !el.on.checked); $("#ndOnTxt").textContent = el.on.checked ? "Açık" : "Kapalı"; });
    el.thr.addEventListener("input", () => { $("#ndHuman").textContent = human(+el.thr.value); });
    f.addEventListener("submit", async e => {
      e.preventDefault();
      const thr = +el.thr.value, rcs = [...f.querySelectorAll("input[name=drc]:checked")].map(x => +x.value);
      const err = !(thr >= 10 && thr <= 86400) ? "Eşik 10 ile 86400 sn arasında olmalı" : el.on.checked && !rcs.length ? "Uyarı açıkken en az bir alıcı seçin" : "";
      $("#ndErr").textContent = err; if (err) return;
      try { await api("PUT", "/api/bildirim/cihaz", {device_enabled: el.on.checked, device_threshold_s: thr, device_recipients: rcs,
          down_template_id: el.down.value ? +el.down.value : null, up_template_id: el.up.value ? +el.up.value : null}); toast("Cihaz uyarısı ayarları kaydedildi"); }
      catch (x) { $("#ndErr").textContent = x.message; }
    });
  }

  // ---------------- geçmiş
  const H = {durum: "", tur: "", alici: "", baslangic: "", bitis: ""};
  // ---------------- serbest test mesajı
  async function showTest() {
    const active = RC.filter(r => r.active).map(r => r.id);
    tabEl().innerHTML = `<form class="nform" id="nxf" novalidate><div class="nfgrid">
      <div class="full"><p class="muted">Yazdığınız metin seçilen alıcılara hemen gönderilir ve Geçmiş'e "test" olarak kaydedilir. Mesaj düz metin gider.</p></div>
      <div class="full"><span class="nl">Alıcılar</span>${recipPick(active, "xrc")}</div>
      <label class="full">Şablondan doldur <span class="muted">(isteğe bağlı, örnek değerlerle)</span><select name="tpl"><option value="">Seçin…</option>${T.map(t => `<option value="${t.id}">${esc(t.name)} · ${esc(NKIND[t.kind])}</option>`).join("")}</select></label>
      <label class="full">Mesaj<textarea name="text" rows="6" maxlength="4000" placeholder="Göndermek istediğiniz metni yazın"></textarea></label>
      <div class="full"><label class="switch"><input type="checkbox" name="logo"><span></span>Mesajın başında amblem</label></div>
      <div class="full"><span class="nl">Önizleme <span class="muted" id="nxCount"></span></span><div id="nxPre" aria-live="polite"></div></div>
      <div class="err full" id="nxErr" role="alert"></div>
      <div class="full nfacts"><button class="btn pri" type="submit" id="nxSend">Test mesajı gönder</button></div>
      <div class="full" id="nxRes"></div></div></form>`;
    const f = $("#nxf"), ta = f.elements.text, logo = f.elements.logo;
    const limit = () => logo.checked ? 1024 : 4000;
    const preview = () => {
      $("#nxPre").innerHTML = nmsgHtml(ta.value || " ", logo.checked);
      const n = ta.value.length, over = n > limit();
      $("#nxCount").textContent = `(${n} / ${limit()} karakter)`;
      $("#nxCount").classList.toggle("err", over);
      ta.setAttribute("aria-invalid", String(over));
    };
    preview();
    ta.addEventListener("input", preview);
    logo.addEventListener("change", preview);
    f.elements.tpl.addEventListener("change", () => {
      const t = T.find(x => x.id === +f.elements.tpl.value); if (!t) return;
      ta.value = ntplRender(t.body, N); logo.checked = !!t.logo; preview(); ta.focus();
    });
    f.addEventListener("submit", async e => {
      e.preventDefault();
      const ids = [...f.querySelectorAll('input[name="xrc"]:checked')].map(x => +x.value), text = ta.value;
      const err = !ids.length ? "En az bir alıcı seçin" : !text.trim() ? "Mesaj yazın"
        : text.length > limit() ? (logo.checked ? "Amblemli mesaj en fazla 1024 karakter olabilir" : "Mesaj en fazla 4000 karakter olabilir") : "";
      $("#nxErr").textContent = err; if (err) return;
      const btn = $("#nxSend"); btn.disabled = true; btn.textContent = "Gönderiliyor…"; $("#nxRes").innerHTML = "";
      try {
        const r = await POST("/api/bildirim/test-mesaji", {recipients: ids, text, logo: logo.checked});
        const bad = r.results.filter(x => !x.ok);
        toast(bad.length ? `${r.sent} alıcıya gitti, ${bad.length} alıcıya gidemedi` : `Test mesajı gönderildi (${r.sent} alıcı)`, !!bad.length);
        $("#nxRes").innerHTML = `<div class="nlist">${r.results.map(x => `<div class="nitem"><div class="nmain"><div class="nhead"><b>${esc(x.name)}</b>${x.ok ? nbadge("Gönderildi", "ok") : nbadge("Gönderilemedi", "err")}</div>${x.ok ? "" : `<div class="muted">${esc(x.error)}</div>`}</div></div>`).join("")}</div>`;
      } catch (x) { $("#nxErr").textContent = x.message; }
      finally { btn.disabled = false; btn.textContent = "Test mesajı gönder"; }
    });
  }

  async function showHistory() {
    tabEl().innerHTML = `<div class="nfilters">
      <div class="seg" id="nhSt">${[["", "Tümü"], ["gonderildi", "Gönderildi"], ["bekliyor", "Bekliyor"], ["basarisiz", "Başarısız"]].map(([k, t]) => `<button type="button" data-st="${k}" class="${H.durum === k ? "on" : ""}">${t}</button>`).join("")}</div>
      <select id="nhKind" aria-label="Tür"><option value="">Bütün türler</option>${Object.entries(NMSGKIND).map(([k, v]) => `<option value="${k}" ${H.tur === k ? "selected" : ""}>${v}</option>`).join("")}</select>
      <select id="nhRc" aria-label="Alıcı"><option value="">Bütün alıcılar</option>${RC.map(r => `<option value="${r.id}" ${String(H.alici) === String(r.id) ? "selected" : ""}>${esc(r.name)}</option>`).join("")}</select>
      <input type="date" id="nhA" value="${H.baslangic}" min="${minDay()}" max="${ymd(new Date())}" aria-label="Başlangıç günü"><input type="date" id="nhB" value="${H.bitis}" min="${minDay()}" max="${ymd(new Date())}" aria-label="Bitiş günü">
      <span class="muted">Son ${saklamaGun()} günün mesajları</span></div>
      <div id="nhList"><div class="empty">Yükleniyor…</div></div>`;
    $("#nhSt").addEventListener("click", e => { const b = e.target.closest("[data-st]"); if (!b) return; H.durum = b.dataset.st; $("#nhSt").querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b)); load(); });
    for (const [id, k] of [["#nhKind", "tur"], ["#nhRc", "alici"], ["#nhA", "baslangic"], ["#nhB", "bitis"]]) $(id).addEventListener("change", e => { H[k] = e.target.value; load(); });
    async function load() {
      const p = new URLSearchParams({limit: "300"}); for (const [k, v] of Object.entries(H)) if (v) p.set(k, v);
      let rows; try { rows = await GET(`/api/bildirim/gecmis?${p}`); } catch (x) { if ($("#nhList")) $("#nhList").innerHTML = `<div class="empty err">Yüklenemedi: ${esc(x.message)}</div>`; return; }
      if (!$("#nhList")) return;
      $("#nhList").innerHTML = rows.length ? `<div class="tbl"><table class="ntable nhist"><thead><tr><th>Zaman</th><th>Tür</th><th>Alıcı</th><th>Mesaj</th><th>Durum</th><th></th></tr></thead><tbody>
        ${rows.map(m => { const [t, c] = NSTATUS[m.status] || [m.status, "mute"];
          return `<tr><td>${esc(localTime(m.created_at))}</td><td>${esc(NMSGKIND[m.kind] || m.kind)}${m.photo ? ' <span class="muted">· fotoğraflı</span>' : ""}</td><td>${esc(m.recipient)}</td>
          <td class="nmsg"><div>${esc(m.text)}</div>${m.error ? `<div class="err">${esc(m.error)}</div>` : ""}</td>
          <td>${nbadge(t, c)}${m.attempts > 1 ? `<div class="muted">${m.attempts} deneme</div>` : ""}${m.status === "bekliyor" && m.attempts ? `<div class="muted">sonraki: ${esc(localTime(m.next_try_at))}</div>` : ""}</td>
          <td>${m.status === "basarisiz" || (m.status === "bekliyor" && m.attempts) ? `<button class="btn sm" type="button" data-resend="${m.id}">${m.status === "basarisiz" ? "Yeniden gönder" : "Şimdi dene"}</button>` : ""}</td></tr>`; }).join("")}</tbody></table></div>`
        : `<div class="empty">Bu süzgeçle mesaj yok.</div>`;
    }
    await load();
    timer = setInterval(() => { if (!document.hidden && tab === "gecmis") load(); }, 10000);
  }

  // ---------------- olaylar (tek dinleyici; satır içi işleyici yok — CSP)
  $("#view").addEventListener("click", async e => {
    const b = e.target.closest("button, a[data-goto]"); if (!b || !b.closest(".notify")) return;
    const d = b.dataset;
    if (d.tab) return show(d.tab);
    if (d.goto) { e.preventDefault(); return show(d.goto); }
    if (b.id === "nrNew") return ruleForm();
    if (d.redit) return ruleForm(R.find(r => r.id === +d.redit));
    if (d.rdel) { const r = R.find(x => x.id === +d.rdel);
      if (await confirmDlg("Kural silinsin mi?", `“${r.name}” kuralı silinecek. Bu kurala göre yeni mesaj gitmez; geçmiş mesajlar kalır.`, "Sil")) {
        try { await DEL(`/api/bildirim/kurallar/${r.id}`); toast("Kural silindi"); showRules(); } catch (x) { toast(x.message, true); } } return; }
    if (b.id === "ntNew") return tplForm();
    if (d.tedit) return tplForm(T.find(t => t.id === +d.tedit));
    if (d.tdel) { const t = T.find(x => x.id === +d.tdel);
      if (await confirmDlg("Şablon silinsin mi?", `“${t.name}” şablonu silinecek.`, "Sil")) {
        try { await DEL(`/api/bildirim/sablonlar/${t.id}`); toast("Şablon silindi"); show("sablonlar"); } catch (x) { toast(x.message, true); } } return; }
    if (d.rtest) { b.disabled = true; const old = b.textContent; b.textContent = "Gönderiliyor…";
      try { await POST(`/api/bildirim/alicilar/${d.rtest}/test`); toast("Test mesajı gönderildi"); } catch (x) { toast(`Gönderilemedi: ${x.message}`, true); }
      b.disabled = false; b.textContent = old; return; }
    if (d.rcedit) { const r = RC.find(x => x.id === +d.rcedit), f = $("#nrcf");
      f.dataset.id = r.id; f.elements.name.value = r.name; f.elements.chat.value = r.chat_id; $("#nrcfT").textContent = `Alıcıyı düzenle: ${r.name}`; $("#nrcCancel").hidden = false;
      f.scrollIntoView({behavior: "smooth", block: "center"}); f.elements.name.focus(); return; }
    if (d.rctog) { const r = RC.find(x => x.id === +d.rctog);
      try { await api("PUT", `/api/bildirim/alicilar/${r.id}`, {name: r.name, chat_id: r.chat_id, active: !r.active}); toast(r.active ? "Alıcı pasifleştirildi" : "Alıcı etkinleştirildi"); show("alicilar"); }
      catch (x) { toast(x.message, true); } return; }
    if (d.rcdel) { const r = RC.find(x => x.id === +d.rcdel);
      if (await confirmDlg("Alıcı silinsin mi?", `“${r.name}” silinecek ve bütün kurallardan çıkarılacak. Geçmiş mesajlar kalır.`, "Sil")) {
        try { await DEL(`/api/bildirim/alicilar/${r.id}`); toast("Alıcı silindi"); show("alicilar"); } catch (x) { toast(x.message, true); } } return; }
    if (d.resend) { try { await POST(`/api/bildirim/gecmis/${d.resend}/yeniden`); toast("Yeniden gönderim sıraya alındı"); setTimeout(() => tab === "gecmis" && show("gecmis"), 2500); }
      catch (x) { toast(x.message, true); } }
  });
  await show(tab);
  return {cleanup: () => clearInterval(timer)};
}
