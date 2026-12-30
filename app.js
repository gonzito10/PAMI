// ─── APP EN EL CELULAR ───────────────────────────────────────────────────────
// Instalación (PWA), detección de celular y botón "atrás" de Android. Lo cargan todas las páginas.

// Misma condición que el @media de movil.css
const MOVIL = matchMedia('(max-width: 700px), (max-height: 500px) and (pointer: coarse)');
const TACTIL = matchMedia('(hover: none) and (pointer: coarse)');
const esMovil = () => MOVIL.matches;

// sw.js solo muestra "Sin conexión" si no hay internet: no guarda páginas ni datos de afiliados.
if ('serviceWorker' in navigator && location.protocol.startsWith('http')) {
  navigator.serviceWorker.register('sw.js').catch(() => {});
}

// ─── INSTALAR ────────────────────────────────────────────────────────────────
let pedidoInstalar = null;
window.addEventListener('beforeinstallprompt', e => { e.preventDefault(); pedidoInstalar = e; });
window.addEventListener('appinstalled', () => { pedidoInstalar = null; });
const estaInstalada = () => matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;

async function instalarApp() {
  if (pedidoInstalar) { const p = pedidoInstalar; pedidoInstalar = null; p.prompt(); return; }
  const ios = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  alert(ios
    ? 'Para instalarla en el iPhone:\n\n1. Abrí esta página en Safari.\n2. Tocá el botón Compartir.\n3. Elegí "Agregar a inicio".'
    : 'Para instalarla:\n\n1. Abrí el menú ⋮ de Chrome.\n2. Elegí "Agregar a la pantalla principal" o "Instalar app".');
}

// ─── BOTÓN "ATRÁS" DE ANDROID ────────────────────────────────────────────────
// Con un recuadro o menú abierto, "atrás" lo cierra en lugar de salir de la página.
if ('CloseWatcher' in window) {
  const abierto = el => el.classList.contains('active') || el.classList.contains('open');
  const vigias = new Map();
  const vigilar = el => {
    const w = new CloseWatcher();
    vigias.set(el, w);
    w.onclose = () => {
      if (vigias.get(el) !== w) return;
      vigias.delete(el);
      if (!abierto(el)) return;
      if (el.id === 'editModal' && !confirm('¿Cerrar sin guardar los cambios?')) { vigilar(el); return; }
      el.classList.remove('active', 'open');
    };
  };
  new MutationObserver(ms => {
    for (const { target: el } of ms) {
      if (!el.matches?.('.modal-overlay, .row-menu, .export-menu')) continue;
      if (abierto(el) && esMovil() && !vigias.has(el)) vigilar(el);
      else if (!abierto(el) && vigias.has(el)) { const w = vigias.get(el); vigias.delete(el); w.destroy(); }
    }
  }).observe(document.documentElement, { subtree: true, attributes: true, attributeFilter: ['class'] });
}
