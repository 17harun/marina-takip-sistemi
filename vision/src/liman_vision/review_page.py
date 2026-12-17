"""Referans liste inceleme sayfasının HTML şablonu (tek dosya, internet gerektirmez)."""

TEMPLATE = r"""<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Referans Liste</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--fg:#1d2330;--mut:#667085;--line:#e3e6eb;--acc:#2563eb;
--in:#15803d;--in-bg:#dcfce7;--out:#b45309;--out-bg:#fef3c7;--no:#b91c1c;--no-bg:#fee2e2;--un:#6b21a8;--un-bg:#f3e8ff}
@media (prefers-color-scheme:dark){:root{--bg:#0f1218;--card:#171b23;--fg:#e6e9ef;--mut:#98a2b3;--line:#2a303c;--acc:#60a5fa;
--in:#4ade80;--in-bg:#14321f;--out:#fbbf24;--out-bg:#3a2a0b;--no:#f87171;--no-bg:#3b1414;--un:#c084fc;--un-bg:#2a1840}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);font:14px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif}
header{position:sticky;top:0;z-index:5;background:var(--card);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;flex-wrap:wrap;gap:10px;align-items:center}
h1{font-size:16px;margin:0 12px 0 0}
.prog{flex:1;min-width:160px;display:flex;align-items:center;gap:8px;color:var(--mut)}
.bar{flex:1;height:6px;background:var(--line);border-radius:3px;overflow:hidden}.bar i{display:block;height:100%;background:var(--acc)}
button,select,input{font:inherit;color:inherit}
button{border:1px solid var(--line);background:var(--card);border-radius:6px;padding:6px 10px;cursor:pointer}
button:hover{border-color:var(--acc)}
button.pri{background:var(--acc);border-color:var(--acc);color:#fff}
select,input{border:1px solid var(--line);background:var(--card);border-radius:6px;padding:5px 8px}
main{max-width:1180px;margin:0 auto;padding:16px}
.help{color:var(--mut);margin:0 0 14px}
.help kbd{border:1px solid var(--line);border-radius:4px;padding:0 5px;font-size:12px;background:var(--card)}
.card{display:grid;grid-template-columns:minmax(0,640px) minmax(240px,1fr);gap:14px;background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px;margin-bottom:14px;scroll-margin-top:70px}
.card.active{outline:2px solid var(--acc)}
@media (max-width:860px){.card{grid-template-columns:1fr}}
.view img{width:100%;aspect-ratio:16/9;object-fit:contain;background:#000;border-radius:6px;display:block}
.ctl{display:flex;gap:6px;align-items:center;margin-top:6px}.ctl input[type=range]{flex:1}
.ts{font-variant-numeric:tabular-nums;color:var(--mut);min-width:64px;text-align:right}
.meta{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:8px}
.badge{border-radius:999px;padding:1px 9px;font-size:12px;border:1px solid var(--line)}
.badge.aday{background:var(--un-bg);color:var(--un);border-color:transparent}
.sys{color:var(--mut)}
.note{color:var(--mut);font-size:13px;margin:0 0 8px}
.dec{display:grid;grid-template-columns:1fr 1fr;gap:6px;margin:8px 0}
.dec button.on[data-d=entry]{background:var(--in-bg);color:var(--in);border-color:var(--in)}
.dec button.on[data-d=exit]{background:var(--out-bg);color:var(--out);border-color:var(--out)}
.dec button.on[data-d=none]{background:var(--no-bg);color:var(--no);border-color:var(--no)}
.dec button.on[data-d=unsure]{background:var(--un-bg);color:var(--un);border-color:var(--un)}
.row{display:flex;gap:6px;align-items:center;margin-top:6px;flex-wrap:wrap}.row label{color:var(--mut);min-width:52px}
.row select,.row input[type=text]{flex:1;min-width:0}
.manual{background:var(--card);border:1px dashed var(--line);border-radius:10px;padding:12px;margin-bottom:14px}
.manual h2{font-size:14px;margin:0 0 8px}
.manual table{width:100%;border-collapse:collapse;margin-top:8px}.manual td{border-top:1px solid var(--line);padding:4px}
.hidden{display:none}
</style>
</head>
<body>
<header>
  <h1 id="title"></h1>
  <div class="prog"><span id="progtxt"></span><div class="bar"><i id="progbar"></i></div></div>
  <select id="filter" aria-label="Filtre">
    <option value="all">Tümü</option><option value="todo">İncelenmemiş</option>
    <option value="olay">Sistem kayıtları</option><option value="aday">Kaçırılmış olabilir</option>
  </select>
  <button id="backup">Yedek indir</button>
  <label><button id="restorebtn" type="button">Yedek yükle</button><input id="restore" type="file" accept=".json" class="hidden"></label>
  <button id="export" class="pri">Referans CSV indir</button>
</header>
<main>
  <p class="help">Her öğede kareleri oynatın ve kararı verin. <b>Sistem kayıtları</b> sistemin bulduğu geçişler; <b>kaçırılmış olabilir</b> öğeleri bir izin çizgiyi geçtiği ama kayıt oluşmadığı anlar.
  Kısayollar (seçili öğede): <kbd>1</kbd> giriş · <kbd>2</kbd> çıkış · <kbd>3</kbd> geçiş değil · <kbd>4</kbd> emin değilim · <kbd>Boşluk</kbd> oynat · <kbd>←</kbd><kbd>→</kbd> kare · <kbd>J</kbd><kbd>K</kbd> sonraki/önceki öğe.
  Kararlar bu tarayıcıda otomatik saklanır; yine de arada <b>Yedek indir</b> ile dosyaya alın.
  Tam doğruluk için bir saatlik bölümü baştan sona izleyip burada olmayan geçişleri aşağıdan elle ekleyin.</p>
  <section class="manual">
    <h2>Listede olmayan geçişi elle ekle</h2>
    <div class="row">
      <select id="m_cam" aria-label="Kamera"></select>
      <input id="m_ts" type="text" placeholder="Saat, örn. 2026-10-11T12:05:30" aria-label="Saat">
      <select id="m_dir" aria-label="Yön"><option value="entry">Giriş</option><option value="exit">Çıkış</option></select>
      <select id="m_cls" aria-label="Tür"></select>
      <input id="m_note" type="text" placeholder="Not" aria-label="Not">
      <button id="m_add">Ekle</button>
    </div>
    <table id="m_list"></table>
  </section>
  <div id="items"></div>
</main>
<script>
const DATA = __DATA__;
const KEY = "liman-review:" + DATA.title;
let state = {decisions:{}, manual:[]};
try { const s = JSON.parse(localStorage.getItem(KEY) || "null"); if (s) state = Object.assign(state, s); } catch(e) {}
function save(){ try { localStorage.setItem(KEY, JSON.stringify(state)); } catch(e) {} render_progress(); }
const DIR_TR = {entry:"Giriş", exit:"Çıkış", none:"Geçiş değil", unsure:"Emin değilim"};
const clsOpts = '<option value="">— tür —</option>' + DATA.classes.map(c=>`<option>${c}</option>`).join("");
document.getElementById("title").textContent = DATA.title;
document.title = DATA.title;
const cams = [...new Set(DATA.items.map(i=>i.camera))];
document.getElementById("m_cam").innerHTML = cams.map(c=>`<option>${c}</option>`).join("");
document.getElementById("m_cls").innerHTML = clsOpts;

const wrap = document.getElementById("items");
let active = null;
const players = {};

function nearestFrame(it){
  let best = 0, bd = Infinity; const r = Date.parse(it.ref_ts);
  it.frames.forEach((f,i)=>{ const d = Math.abs(Date.parse(f.ts) - r); if (d < bd){bd=d;best=i;} });
  return best;
}
function hms(ts){ return ts ? ts.slice(11,19) : ""; }

DATA.items.forEach(it=>{
  const d = state.decisions[it.id] || {};
  const el = document.createElement("article");
  el.className = "card"; el.id = it.id; el.dataset.kind = it.kind;
  const sys = it.kind === "olay"
    ? `<span class="sys">Sistem: <b>${DIR_TR[it.direction]}</b> · güven ${it.confidence.toFixed(2)}</span>`
    : `<span class="badge aday">Kaçırılmış olabilir</span>`;
  el.innerHTML = `
    <div class="view">
      <img alt="${it.id} karesi" loading="lazy">
      <div class="ctl">
        <button data-a="prev" aria-label="Önceki kare">◀</button>
        <button data-a="play">Oynat</button>
        <button data-a="next" aria-label="Sonraki kare">▶</button>
        <input type="range" min="0" max="${Math.max(0,it.frames.length-1)}" aria-label="Kare">
        <span class="ts"></span>
      </div>
    </div>
    <div>
      <div class="meta"><span class="badge">${it.camera}</span><b>${hms(it.ref_ts)}</b>${sys}</div>
      ${it.note ? `<p class="note">${it.note}</p>` : ""}
      <div class="dec">
        <button data-d="entry">1 · Giriş</button><button data-d="exit">2 · Çıkış</button>
        <button data-d="none">3 · Geçiş değil</button><button data-d="unsure">4 · Emin değilim</button>
      </div>
      <div class="row"><label>Saat</label><span class="chosen ts" style="text-align:left"></span><button data-a="setts">Bu kareyi geçiş anı yap</button></div>
      <div class="row"><label>Tür</label><select class="cls" aria-label="Tür">${clsOpts}</select></div>
      <div class="row"><label>Not</label><input class="nt" type="text" aria-label="Not"></div>
    </div>`;
  wrap.appendChild(el);
  const img = el.querySelector("img"), rng = el.querySelector("input[type=range]"), tsEl = el.querySelector(".ctl .ts");
  const p = {idx: nearestFrame(it), timer: null};
  players[it.id] = p;
  function show(i){
    if (!it.frames.length) return;
    p.idx = Math.max(0, Math.min(it.frames.length-1, i));
    img.src = it.frames[p.idx].src; rng.value = p.idx; tsEl.textContent = hms(it.frames[p.idx].ts);
  }
  p.show = show;
  p.toggle = ()=>{
    const b = el.querySelector("[data-a=play]");
    if (p.timer){ clearInterval(p.timer); p.timer=null; b.textContent="Oynat"; return; }
    if (p.idx >= it.frames.length-1) show(0);
    b.textContent = "Durdur";
    p.timer = setInterval(()=>{ if (p.idx >= it.frames.length-1){ p.toggle(); return; } show(p.idx+1); }, 300);
  };
  show(p.idx);
  const chosen = el.querySelector(".chosen");
  function paint(){
    const dd = state.decisions[it.id] || {};
    el.querySelectorAll(".dec button").forEach(b=>b.classList.toggle("on", b.dataset.d === dd.decision));
    chosen.textContent = hms(dd.ts || it.ref_ts) + (dd.ts ? " (seçildi)" : "");
    el.querySelector(".cls").value = dd.cls || "";
    el.querySelector(".nt").value = dd.note || "";
  }
  function upd(patch){ state.decisions[it.id] = Object.assign({}, state.decisions[it.id], patch); save(); paint(); applyFilter(); }
  p.decide = (v)=>upd({decision:v});
  el.addEventListener("click", e=>{
    setActive(el, false);
    const a = e.target.dataset.a, dv = e.target.dataset.d;
    if (a === "prev") show(p.idx-1);
    if (a === "next") show(p.idx+1);
    if (a === "play") p.toggle();
    if (a === "setts") upd({ts: it.frames[p.idx].ts});
    if (dv) upd({decision: dv});
  });
  rng.addEventListener("input", ()=>show(+rng.value));
  el.querySelector(".cls").addEventListener("change", e=>upd({cls:e.target.value}));
  el.querySelector(".nt").addEventListener("change", e=>upd({note:e.target.value}));
  paint();
});

function setActive(el, scroll=true){
  if (active === el) return;
  if (active) active.classList.remove("active");
  active = el; el.classList.add("active");
  if (scroll) el.scrollIntoView({block:"start", behavior:"smooth"});
}
function visibleCards(){ return [...wrap.children].filter(c=>!c.classList.contains("hidden")); }
function applyFilter(){
  const f = document.getElementById("filter").value;
  [...wrap.children].forEach(c=>{
    const dd = state.decisions[c.id] || {};
    const show = f === "all" || (f === "todo" && !dd.decision) || c.dataset.kind === f;
    c.classList.toggle("hidden", !show);
  });
}
document.getElementById("filter").addEventListener("change", applyFilter);

document.addEventListener("keydown", e=>{
  if (["INPUT","SELECT","TEXTAREA"].includes(document.activeElement.tagName)) return;
  const vis = visibleCards();
  if (!vis.length) return;
  if (!active || active.classList.contains("hidden")) { setActive(vis[0]); if (!"jk".includes(e.key)) return; }
  const p = players[active.id], i = vis.indexOf(active);
  const map = {"1":"entry","2":"exit","3":"none","4":"unsure"};
  if (map[e.key]) {
    e.preventDefault();
    const next = vis[i+1];
    p.decide(map[e.key]);
    if (p.timer) p.toggle();
    if (next) setActive(next);
  }
  else if (e.key === " ") { p.toggle(); e.preventDefault(); }
  else if (e.key === "ArrowLeft") { p.show(p.idx-1); e.preventDefault(); }
  else if (e.key === "ArrowRight") { p.show(p.idx+1); e.preventDefault(); }
  else if (e.key === "j" && i < vis.length-1) setActive(vis[i+1]);
  else if (e.key === "k" && i > 0) setActive(vis[i-1]);
});

function render_progress(){
  const n = DATA.items.length, done = DATA.items.filter(i=>(state.decisions[i.id]||{}).decision).length;
  document.getElementById("progtxt").textContent = `${done} / ${n} incelendi` + (state.manual.length ? ` · ${state.manual.length} elle eklendi` : "");
  document.getElementById("progbar").style.width = (n ? done/n*100 : 0) + "%";
}
function render_manual(){
  const t = document.getElementById("m_list");
  t.innerHTML = state.manual.map((m,i)=>`<tr><td>${m.camera}</td><td>${m.ts}</td><td>${DIR_TR[m.dir]}</td><td>${m.cls||""}</td><td>${m.note||""}</td><td><button data-del="${i}">Sil</button></td></tr>`).join("");
}
document.getElementById("m_list").addEventListener("click", e=>{
  const i = e.target.dataset.del; if (i === undefined) return;
  state.manual.splice(+i,1); save(); render_manual();
});
document.getElementById("m_add").addEventListener("click", ()=>{
  const ts = document.getElementById("m_ts").value.trim();
  if (!/^\d{4}-\d\d-\d\dT\d\d:\d\d(:\d\d)?$/.test(ts)) { alert("Saati 2026-10-11T12:05:30 biçiminde yazın."); return; }
  state.manual.push({camera:document.getElementById("m_cam").value, ts, dir:document.getElementById("m_dir").value,
    cls:document.getElementById("m_cls").value, note:document.getElementById("m_note").value});
  document.getElementById("m_ts").value = ""; document.getElementById("m_note").value = "";
  save(); render_manual();
});

function download(name, text, type){
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([text], {type}));
  a.download = name; a.click(); setTimeout(()=>URL.revokeObjectURL(a.href), 1000);
}
function csvCell(v){ v = String(v ?? ""); return /[",\n]/.test(v) ? '"' + v.replace(/"/g,'""') + '"' : v; }
document.getElementById("export").addEventListener("click", ()=>{
  const rows = [["camera_id","timestamp","direction","vessel_class","note"]];
  let unsure = 0, todo = 0;
  DATA.items.forEach(it=>{
    const d = state.decisions[it.id] || {};
    if (!d.decision) { todo++; return; }
    if (d.decision === "unsure") { unsure++; return; }
    if (d.decision === "none") return;
    rows.push([it.camera, d.ts || it.ref_ts, d.decision, d.cls || "", [it.id, d.note].filter(Boolean).join(" · ")]);
  });
  state.manual.forEach(m=>rows.push([m.camera, m.ts.length === 16 ? m.ts + ":00" : m.ts, m.dir, m.cls || "", ["elle", m.note].filter(Boolean).join(" · ")]));
  const head = rows.shift();
  rows.sort((a,b)=>(a[0]+a[1]).localeCompare(b[0]+b[1]));
  rows.unshift(head);
  download("ground_truth.csv", "\ufeff" + rows.map(r=>r.map(csvCell).join(",")).join("\r\n") + "\r\n", "text/csv");
  if (todo || unsure) alert(`CSV indirildi. Dikkat: ${todo} öğe incelenmedi, ${unsure} öğe "emin değilim" olarak işaretli; bunlar CSV'de yok.`);
});
document.getElementById("backup").addEventListener("click", ()=>download("inceleme_yedek.json", JSON.stringify(state, null, 1), "application/json"));
document.getElementById("restorebtn").addEventListener("click", ()=>document.getElementById("restore").click());
document.getElementById("restore").addEventListener("change", async e=>{
  const f = e.target.files[0]; if (!f) return;
  try { const s = JSON.parse(await f.text()); if (!s.decisions) throw 0; state = {decisions:s.decisions, manual:s.manual||[]}; save(); location.reload(); }
  catch(err) { alert("Yedek dosyası okunamadı."); }
});
render_progress(); render_manual();
</script>
</body>
</html>
"""
