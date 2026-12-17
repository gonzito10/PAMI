// ─── SUPABASE CONFIG ──────────────────────────────────────────────────────────
// La clave "anon" es pública por diseño: lo que protege los datos son las reglas RLS
// de facturas-api/setup_seguridad.sql (sin login de administrador no se lee nada).
const SUPABASE_URL  = 'https://roexnasadpjwworicqmo.supabase.co';
const SUPABASE_ANON = 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InJvZXhuYXNhZHBqd3dvcmljcW1vIiwicm9sZSI6ImFub24iLCJpYXQiOjE3ODI3NjEyNjQsImV4cCI6MjA5ODMzNzI2NH0.QWQu8g3uyicvi-V_bGu39HtjlzEjY_rlpmDO-yeTjHU';

// ─── CLIENTE ─────────────────────────────────────────────────────────────────
// Leer el "#..." del enlace del mail ANTES de crear el cliente, porque el cliente
// lo procesa y lo borra de la barra de direcciones.
const _hashAuth = new URLSearchParams(location.hash.replace(/^#/, ''));
const ES_RECUPERACION = _hashAuth.get('type') === 'recovery';
const ERROR_ENLACE = _hashAuth.get('error_description') || _hashAuth.get('error') || '';
if (ERROR_ENLACE) history.replaceState(null, '', location.pathname + location.search);

const { createClient } = supabase;
const db = createClient(SUPABASE_URL, SUPABASE_ANON);

// ─── LOGIN DEL ADMINISTRADOR ─────────────────────────────────────────────────
// Cuentas: Supabase > Authentication > Users > Add user (mail + contraseña),
// y después agregar ese mail a la tabla "admins" (ver setup_seguridad.sql).
// La sesión se guarda en el navegador y se comparte entre las pestañas de la app.
async function esAdmin() {
  const { data, error } = await db.rpc('es_admin');
  return !error && data === true;
}

function requireLogin() {
  return new Promise(async (resolve) => {
    let { data: { session } } = await db.auth.getSession();
    // La sesión guardada en el navegador puede ser de un usuario que ya se borró o cambió:
    // confirmarla con el servidor antes de dejar pasar.
    if (session) {
      const { data: u, error: eu } = await db.auth.getUser();
      if (eu || !u?.user) { await db.auth.signOut({ scope: 'local' }); session = null; }
    }
    if (session && ES_RECUPERACION) return pedirNuevaContrasena(resolve);
    if (session && await esAdmin()) { agregarBotonSalir(); return resolve(session); }
    if (session) await db.auth.signOut();

    const ov = document.createElement('div');
    ov.id = 'pami-login';
    ov.innerHTML = `
      <style>
        #pami-login{position:fixed;inset:0;z-index:99999;display:flex;align-items:center;justify-content:center;
          background:rgba(10,12,18,.92);font-family:system-ui,-apple-system,'Segoe UI',sans-serif}
        #pami-login form{background:#1a1d27;color:#e8eaf0;border:1px solid #2e3245;border-radius:14px;padding:28px;
          width:min(340px,90vw);display:flex;flex-direction:column;gap:12px;box-shadow:0 20px 60px rgba(0,0,0,.5)}
        #pami-login h2{margin:0 0 4px;font-size:18px}
        #pami-login p{margin:0;font-size:13px;color:#8b90a7}
        #pami-login input{padding:10px 12px;border-radius:8px;border:1px solid #2e3245;background:#0f1117;color:#e8eaf0;font-size:14px}
        #pami-login button{padding:10px;border:0;border-radius:8px;background:#4f8ef7;color:#fff;font-weight:600;font-size:14px;cursor:pointer}
        #pami-login button:disabled{opacity:.6;cursor:wait}
        #pami-login .err{color:#ff6b6b;font-size:13px;min-height:16px}
        #pami-login .ok{color:#4ade80;font-size:13px}
        #pami-login a{color:#8b90a7;font-size:12px;text-align:center;cursor:pointer;text-decoration:underline}
      </style>
      <form autocomplete="on">
        <h2>🔐 PAMI · Ingreso</h2>
        <p>Acceso solo para la administración.</p>
        <input type="email" name="email" placeholder="Mail" required autocomplete="username">
        <input type="password" name="password" placeholder="Contraseña" required autocomplete="current-password">
        <div class="err"></div>
        <button type="submit">Ingresar</button>
        <a class="olvide">¿Olvidaste tu contraseña?</a>
      </form>`;
    document.body.appendChild(ov);
    const form = ov.querySelector('form'), err = ov.querySelector('.err'), btn = ov.querySelector('button');
    form.email.focus();
    if (ERROR_ENLACE) {
      err.textContent = /expired|invalid/i.test(ERROR_ENLACE)
        ? 'El enlace del mail venció o ya se usó. Pedí uno nuevo con "¿Olvidaste tu contraseña?".'
        : 'Error del enlace: ' + ERROR_ENLACE;
    }
    ov.querySelector('.olvide').onclick = async () => {
      const email = form.email.value.trim();
      err.className = 'err';
      if (!email) { err.textContent = 'Escribí tu mail y volvé a tocar "¿Olvidaste tu contraseña?".'; form.email.focus(); return; }
      err.textContent = 'Enviando...';
      // El enlace del mail vuelve a esta misma página (debe estar en Supabase > Authentication > URL Configuration > Redirect URLs).
      const { error } = await db.auth.resetPasswordForEmail(email, { redirectTo: location.origin + location.pathname });
      if (error) { err.textContent = 'No se pudo enviar: ' + error.message; return; }
      err.className = 'ok';
      err.textContent = 'Listo. Revisá tu mail y abrí el enlace para elegir una contraseña nueva.';
    };
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      err.textContent = ''; btn.disabled = true; btn.textContent = 'Verificando...';
      const { data, error } = await db.auth.signInWithPassword({ email: form.email.value.trim(), password: form.password.value });
      if (error) {
        err.textContent = 'Mail o contraseña incorrectos.';
      } else if (!(await esAdmin())) {
        await db.auth.signOut();
        err.textContent = 'Esta cuenta no tiene permiso de administrador.';
      } else {
        ov.remove(); agregarBotonSalir(); return resolve(data.session);
      }
      btn.disabled = false; btn.textContent = 'Ingresar';
    });
  });
}

// Pantalla para elegir contraseña nueva cuando se entra con el enlace de reseteo del mail.
function pedirNuevaContrasena(resolve) {
  const ov = document.createElement('div');
  ov.id = 'pami-login';
  ov.innerHTML = `
    <style>
      #pami-login{position:fixed;inset:0;z-index:99999;display:flex;align-items:center;justify-content:center;
        background:rgba(10,12,18,.92);font-family:system-ui,-apple-system,'Segoe UI',sans-serif}
      #pami-login form{background:#1a1d27;color:#e8eaf0;border:1px solid #2e3245;border-radius:14px;padding:28px;
        width:min(340px,90vw);display:flex;flex-direction:column;gap:12px;box-shadow:0 20px 60px rgba(0,0,0,.5)}
      #pami-login h2{margin:0 0 4px;font-size:18px}
      #pami-login p{margin:0;font-size:13px;color:#8b90a7}
      #pami-login input{padding:10px 12px;border-radius:8px;border:1px solid #2e3245;background:#0f1117;color:#e8eaf0;font-size:14px}
      #pami-login button{padding:10px;border:0;border-radius:8px;background:#4f8ef7;color:#fff;font-weight:600;font-size:14px;cursor:pointer}
      #pami-login button:disabled{opacity:.6;cursor:wait}
      #pami-login .err{color:#ff6b6b;font-size:13px;min-height:16px}
    </style>
    <form autocomplete="off">
      <h2>🔑 Nueva contraseña</h2>
      <p>Elegí una contraseña nueva (mínimo 6 caracteres).</p>
      <input type="password" name="p1" placeholder="Contraseña nueva" required minlength="6" autocomplete="new-password">
      <input type="password" name="p2" placeholder="Repetir contraseña" required minlength="6" autocomplete="new-password">
      <div class="err"></div>
      <button type="submit">Guardar</button>
    </form>`;
  document.body.appendChild(ov);
  const form = ov.querySelector('form'), err = ov.querySelector('.err'), btn = ov.querySelector('button');
  form.p1.focus();
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    err.textContent = '';
    if (form.p1.value !== form.p2.value) { err.textContent = 'Las contraseñas no coinciden.'; return; }
    btn.disabled = true; btn.textContent = 'Guardando...';
    const { data, error } = await db.auth.updateUser({ password: form.p1.value });
    if (error) {
      err.textContent = 'No se pudo guardar: ' + error.message;
      btn.disabled = false; btn.textContent = 'Guardar';
      return;
    }
    history.replaceState(null, '', location.pathname + location.search);
    ov.remove();
    if (await esAdmin()) { agregarBotonSalir(); return resolve((await db.auth.getSession()).data.session); }
    await db.auth.signOut();
    alert('Contraseña cambiada. Esta cuenta no tiene permiso de administrador.');
    location.reload();
  });
}

function agregarBotonSalir() {
  if (document.getElementById('pami-logout')) return;
  const b = document.createElement('button');
  b.id = 'pami-logout'; b.textContent = '⎋ Salir'; b.title = 'Cerrar sesión';
  b.style.cssText = 'position:fixed;bottom:14px;left:14px;z-index:9999;padding:6px 12px;border-radius:8px;border:1px solid #2e3245;background:#1a1d27;color:#8b90a7;font-size:12px;cursor:pointer';
  b.onclick = async () => { await db.auth.signOut(); location.reload(); };
  document.body.appendChild(b);
}
