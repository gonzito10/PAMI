// ==UserScript==
// @name         PAMI · Ingreso automático a ARCA
// @namespace    https://github.com/gonzito10/PAMI
// @version      1.0
// @description  Completa CUIT y clave fiscal en el login de ARCA cuando se llega desde el botón "Ingresar a ARCA" de la app PAMI.
// @match        https://auth.afip.gob.ar/*
// @match        https://auth.arca.gob.ar/*
// @match        https://gonzito10.github.io/PAMI/*
// @run-at       document-idle
// @grant        none
// ==/UserScript==
(function () {
  'use strict';
  // En la app: avisa que el script está instalado (así el botón no copia la clave al portapapeles).
  if (location.hostname.endsWith('github.io')) { document.documentElement.dataset.arcaAutologin = '1'; return; }

  // En ARCA: los datos llegan en el fragmento de la URL (#_u=CUIT&_p=CLAVE), que el navegador NO envía al servidor.
  const KEY = 'pami_arca_cred';
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get('_u')) {
    sessionStorage.setItem(KEY, JSON.stringify({ u: h.get('_u'), p: h.get('_p') || '' }));
    history.replaceState(null, '', location.pathname + location.search);   // borra la clave de la barra de direcciones
  }
  let c = null;
  try { c = JSON.parse(sessionStorage.getItem(KEY) || 'null'); } catch (e) {}
  if (!c) return;

  const $ = (s) => document.querySelector(s);
  const visible = (el) => el && el.offsetParent !== null;
  const setVal = (el, v) => {
    el.focus(); el.value = v;
    el.dispatchEvent(new Event('input', { bubbles: true }));
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };
  const t0 = Date.now();
  const timer = setInterval(() => {
    if (Date.now() - t0 > 20000) { clearInterval(timer); sessionStorage.removeItem(KEY); return; }
    const pass = $('#F1\\:password'), user = $('#F1\\:username');
    if (visible(pass)) {                                   // paso 2: clave
      clearInterval(timer); setVal(pass, c.p); sessionStorage.removeItem(KEY);
      const b = $('#F1\\:btnIngresar'); if (b) b.click();
    } else if (visible(user) && !c.hechoUsuario) {         // paso 1: CUIT
      c.hechoUsuario = true; sessionStorage.setItem(KEY, JSON.stringify(c));
      setVal(user, c.u);
      const b = $('#F1\\:btnSiguiente'); if (b) b.click();
    }
  }, 400);
})();
