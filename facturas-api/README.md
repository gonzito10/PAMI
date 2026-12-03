# facturas-api

Servidor que baja la última factura emitida de un médico desde ARCA y se la manda por mail.

## 1. Base de datos (una vez, en el SQL editor de Supabase)
    alter table medicos add column if not exists cuit text;

## 2. Servidor (necesita Python + Chromium, no sirve hosting estático)
    pip install -r requirements.txt && playwright install chromium
    export SUPABASE_URL=https://roexnasadpjwworicqmo.supabase.co
    export SUPABASE_SERVICE_KEY=...   # Project Settings > API > service_role (NUNCA en el HTML)
    export ALLOWED_ORIGIN=https://TU-USUARIO.github.io   # el origen donde publicás la app
    export SMTP_HOST=smtp.gmail.com SMTP_PORT=587 SMTP_USER=... SMTP_PASS=...  # contraseña de aplicación
    uvicorn server:app --host 0.0.0.0 --port 8000
Debe estar detrás de HTTPS (Render, Railway, Fly.io o un VPS con Caddy/nginx).

## 3. App
Poné la URL del servidor en `FACTURA_API_URL` (supabase-config.js), cargá el CUIT de cada médico
(✏️ Editar) y usá el botón 🧾 Factura.
