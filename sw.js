// Service worker mínimo: hace instalable la app y muestra un aviso cuando no hay internet.
// A propósito no guarda páginas ni respuestas de Supabase: siempre se usa la última versión publicada
// y no quedan claves ni padrones guardados en el celular.
const CACHE = 'pami-sin-conexion-v1';
self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.add('sin_conexion.html')).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k.startsWith('pami-') && k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  if (e.request.mode !== 'navigate') return;
  e.respondWith(fetch(e.request).catch(() => caches.match('sin_conexion.html')));
});
