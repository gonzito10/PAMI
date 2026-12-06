# Envío de facturas ARCA por mail (GitHub Actions + Supabase)

No hay servidor. El botón 🧾 de la app inserta un pedido en la tabla `facturas_cola` de Supabase.
Cada 5 minutos un workflow de GitHub (`.github/workflows/facturas.yml`) busca pedidos pendientes, entra a
ARCA con el CUIT y la clave del médico, baja su última factura emitida y se la envía por mail.
Si no hay pedidos, termina en segundos y no instala nada.

## Puesta en marcha (una sola vez)
1. **Supabase → SQL Editor:** pegar y ejecutar `facturas-api/setup.sql`.
2. **GitHub → Settings → Secrets and variables → Actions → New repository secret**, crear:
   - `SUPABASE_URL` → `https://roexnasadpjwworicqmo.supabase.co`
   - `SUPABASE_SERVICE_KEY` → Supabase > Project Settings > API > `service_role` (secreta, nunca en el HTML)
   - `SMTP_USER` → el Gmail desde el que se envía
   - `SMTP_PASS` → contraseña de aplicación de Gmail (Cuenta Google > Seguridad > Contraseñas de aplicaciones)
3. **GitHub → Actions:** habilitar los workflows si lo pide. Para probar sin esperar: *Enviar facturas ARCA → Run workflow*.
4. En la app: cargar el CUIT del médico (menú ⋯ → Editar) y tocar 🧾 Factura.

## Notas
- Demora típica: 5 a 10 minutos desde que se toca el botón.
- GitHub desactiva los workflows programados si el repo está 60 días sin actividad: hay que reactivarlos en Actions.
- Los logs del workflow son públicos si el repo es público: el script no imprime claves, CUITs ni mails.
- Un médico no puede recibir dos facturas en menos de 10 minutos (anti-abuso).

## Ingreso a ARCA desde la app (menú ⋯ → 🏛️ Ingresar a ARCA)
Abre el login de ARCA con el CUIT y la Clave AFIP del médico. Para que ingrese solo:
1. Instalar la extensión **Tampermonkey** en el navegador.
2. Abrir https://raw.githubusercontent.com/gonzito10/PAMI/main/herramientas/arca-autologin.user.js y tocar **Instalar**.
Sin el script, el botón abre ARCA y copia la Clave AFIP al portapapeles para pegarla.

## Seguridad: login del administrador (`setup_seguridad.sql`)
Sin login no se puede leer ni modificar nada de la base. Solo entran los mails cargados en la tabla `admins`.
1. **Supabase → Authentication → Users → Add user:** crear el usuario del administrador (mail + contraseña, tildar *Auto Confirm User*).
2. Editar `facturas-api/setup_seguridad.sql`: poner ese mail en el `insert into admins`.
3. **Supabase → SQL Editor:** ejecutar `setup_seguridad.sql`. Hacerlo justo antes o después de publicar esta versión de la app:
   la versión vieja deja de ver datos apenas se ejecuta el SQL.
4. Recomendado: **Authentication → Sign In / Providers →** desactivar *Allow new users to sign up*.
5. El portal del padrón (`portal_padron.html`) sigue entrando con el usuario UP, pero solo puede ver el nombre y el padrón de ese médico.
6. Como hasta ahora las claves de Efectores y AFIP eran legibles con la clave pública, conviene que los médicos las cambien.

## Actualizar padrón sin extensión (`setup_padron_cola.sql`)
El botón **🔄 Actualizar padrón** ya no usa la extensión de Chrome ni abre ninguna ventana. Crea un pedido en la
tabla `padron_cola` y el mismo workflow de GitHub Actions entra a Efectores sin ventana (headless), baja el padrón
del período anterior en Excel, lo lee y lo guarda en la tabla `padrones`. La página muestra el resultado sola.
1. **Supabase → SQL Editor:** ejecutar `facturas-api/setup_padron_cola.sql` (después de `setup_seguridad.sql`).
2. **Muy recomendado:** `facturas-api/setup_disparo_inmediato.sql` (las instrucciones están adentro). Hace que el workflow
   arranque apenas se toca el botón. Sin esto depende del cron de GitHub, que puede tardar horas.
3. Usa los mismos secrets que las facturas. La extensión "PAMI Padrón Downloader" se puede desinstalar.
- Demora típica con disparo inmediato: 2 a 3 minutos. Se puede cerrar la página; al volver a abrir el padrón sigue esperando el pedido.
- Si Efectores rechaza la contraseña, el pedido termina con error y **no reintenta** (para no bloquear la cuenta).
- La carga manual (📂 Importar Excel o arrastrar el archivo) sigue funcionando igual.
