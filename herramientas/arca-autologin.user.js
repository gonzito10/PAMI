// ==UserScript==
// @name         PAMI · Ingreso automático a ARCA
// @namespace    https://github.com/gonzito10/PAMI
// @version      2.0
// @description  Ingresa solo a PAMI Efectores y a ARCA cuando se llega desde los botones "Ingresar a…" de la app PAMI.
// @match        https://auth.afip.gob.ar/*
// @match        https://auth.arca.gob.ar/*
// @match        https://efectores.pami.org.ar/pami_efectores/login.php*
// @match        https://gonzito10.github.io/PAMI/*
// @run-at       document-idle
// @updateURL    https://raw.githubusercontent.com/gonzito10/PAMI/main/herramientas/arca-autologin.user.js
// @downloadURL  https://raw.githubusercontent.com/gonzito10/PAMI/main/herramientas/arca-autologin.user.js
// @grant        none
// ==/UserScript==
// No cambiar @name ni @namespace: Tampermonkey los usa para reconocer el script y actualizarlo en cada PC.
(function () {
  'use strict';
  // En la app: avisa que el script está instalado y qué sitios sabe abrir.
  if (location.hostname.endsWith('github.io')) {
    document.documentElement.dataset.arcaAutologin = '1';
    document.documentElement.dataset.efectoresAutologin = '1';
    return;
  }

  // Los datos llegan en el fragmento de la URL (#_u=USUARIO&_p=CLAVE), que el navegador NO envía al servidor.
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

  // PAMI Efectores: usuario y clave están en la misma pantalla. Se intenta una sola vez, porque
  // Efectores puede bloquear la cuenta si se reintenta con una clave incorrecta.
  if (location.hostname === 'efectores.pami.org.ar') {
    sessionStorage.removeItem(KEY);
    const inicio = Date.now();
    const espera = setInterval(() => {
      if (Date.now() - inicio > 20000) { clearInterval(espera); return; }
      const u = $('#c_usuario'), p = $('#password'), b = $('#ingresar');
      if (!visible(u) || !visible(p) || !b) return;
      clearInterval(espera);
      setVal(u, c.u); setVal(p, c.p);
      setTimeout(() => b.click(), 300);
    }, 300);
    return;
  }

  // ARCA: primero pide el CUIT y después la clave.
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
