"use strict";
/* Tema (açık / koyu) sayfa çizilmeden önce seçilir; yoksa ilk anda yanlış renk yanıp söner.
   Seçim tarayıcıda saklanır; seçim yoksa işletim sisteminin ayarı izlenir. */
(function () {
  const KEY = "liman-tema";
  const root = document.documentElement;
  const media = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;
  const saved = () => { try { const v = localStorage.getItem(KEY); return v === "light" || v === "dark" ? v : null; } catch { return null; } };
  const system = () => (media && media.matches ? "light" : "dark");
  // Tema değişince "liman-tema" olayı yayınlanır; düğme ve benzerleri kendini günceller.
  const apply = t => { root.dataset.theme = t; root.style.colorScheme = t; window.dispatchEvent(new CustomEvent("liman-tema", {detail: t})); };
  apply(saved() || system());
  if (media && media.addEventListener) media.addEventListener("change", () => { if (!saved()) apply(system()); });
  window.LIMAN_THEME = {
    get: () => root.dataset.theme,
    set: t => { try { localStorage.setItem(KEY, t); } catch {} apply(t); },
  };
  // Bu dosya <body> başında yüklenir. Son ziyarette oturum açıksa yan menü ilk çizimde yerinde olur;
  // yoksa oturum doğrulanınca menü sonradan açılır ve sayfa yana kayar. Tahmin yanlışsa app.js düzeltir.
  try {
    const b = document.body;
    if (b && localStorage.getItem("liman-oturum") === "1" && location.hash !== "#/giris") {
      b.classList.add("has-side");
      if (window.matchMedia("(max-width:900px)").matches || localStorage.getItem("liman-menu") === "dar") b.classList.add("side-mini");
    }
  } catch {}
})();
