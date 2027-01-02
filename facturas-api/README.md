# Envío de facturas ARCA por mail (GitHub Actions + Supabase)

No hay servidor. El botón 🧾 de la app inserta un pedido en la tabla `facturas_cola` de Supabase.
Apenas se crea el pedido, Supabase lanza un workflow de GitHub (`.github/workflows/facturas.yml`) que busca pedidos pendientes, entra a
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

## Última factura de ARCA: prueba y activación
El robot entra a ARCA con el CUIT y la Clave AFIP del médico, abre **Comprobantes en línea > Consultas**, busca la factura
más reciente de los últimos 120 días y baja el PDF original ("Imprimir"). Está **apagado** hasta que se active.
1. **Probar (sin molestar al médico):** en la app tocar 🧾 Factura en un médico. Después, en GitHub → Actions →
   *Enviar facturas ARCA…* → **Run workflow** → tildar **Probar factura** → Run. El PDF llega al Gmail del sistema
   (`SMTP_USER`), no al médico. El resultado queda en el log y bajo el nombre del médico.
2. **Está prendido.** Para pausarlo: GitHub → Settings → Secrets and variables → Actions → pestaña **Variables** →
   *New repository variable*: nombre `FACTURAS_ACTIVAS`, valor `false`.
- Los pedidos 🧾 que lleven más de 1 hora pendientes se marcan como vencidos (no se mandan de golpe).
- Si ARCA rechaza la clave, el pedido termina con error y no reintenta (ARCA bloquea la clave fiscal tras varios intentos).

## Facturación: importe a facturar a PAMI (menú ⋯ → 💲 Facturación, o varios médicos → 💲 Facturación)
El usuario elige el período; el robot entra a Efectores → Facturación con el usuario del médico, busca con todos los conceptos y
lee el total liquidado de ese período en la tabla "Evolución de la liquidación". Solo informa el monto: no emite ninguna factura.
Si el período todavía no está liquidado, lo avisa.
- **Activación (una sola vez):** Supabase → SQL Editor → pegar y ejecutar `facturas-api/setup_importes.sql`.
- **Varios médicos:** tildarlos en la lista → 💲 Facturación → elegir el período → *Consultar importe*. Se consultan de a uno.
  *Descargar importes (PDF)* arma la lista de los médicos elegidos con el importe de cada uno. Los importes quedan guardados por período.
- El importe queda en la tabla `importes_cola` y nunca se escribe en el log de GitHub (es público).

## Facturación: facturas de ARCA a Efectores (en el mismo recuadro 💲 Facturación)
1. **Descargar archivos desde ARCA:** el usuario elige Factura, Detalle, Ventas y Cabecera (todos marcados); los guardados se bajan enseguida.
   Si falta la factura, el robot baja de Comprobantes en línea las facturas hechas a PAMI emitidas desde el último día
   del período hasta el 10 del mes siguiente (o hasta hoy). Si el *Período facturado* impreso es otro, las trae igual y lo avisa.
   Número, importe, CAE y receptor salen del código QR del PDF. Quedan en la tabla `facturas_arca`, con el PDF para descargar.
   También baja los .txt Cabecera, Detalle y Ventas (botón "Exp." de cada factura, columna "Exportar duplicado electrónico").
2. **Cargar en Efectores:** el robot entra a Facturación → Presentar Factura, busca el comprobante *pendiente de carga* por ese importe
   exacto, completa CAE, número, tipo y fecha y adjunta el PDF y los .txt. **No confirma:** guarda la imagen de la pantalla completada.
3. **Ver y confirmar:** el usuario mira la imagen en la app y toca *Confirmar y presentar*. El robot vuelve a entrar, completa lo mismo y
   toca *Confirmar*. Después controla que Efectores la muestre como presentada. Si algo no coincide, no presenta nada.
- **Entre cargar y confirmar puede pasar cualquier tiempo:** no queda ninguna sesión abierta, al confirmar se entra de nuevo.
- **"Efectores rechazó la conexión de nuestro servidor":** a veces Efectores responde *Solicitud denegada* a la máquina de GitHub que tocó en esa
  corrida, antes de pedir la contraseña. Los demás pedidos de esa corrida no insisten. La carga revisada no se pierde: se confirma más tarde.
- **Activación (una sola vez):** Supabase → SQL Editor → ejecutar `setup_arca_efectores.sql` (quien ya lo tenía: `setup_arca_confirmar.sql`).
- **Para pausar las presentaciones:** GitHub → Settings → Secrets and variables → Actions → **Variables** → `CARGA_EFECTORES` = `pausa`.

## Notas
- El aviso de contraseña incorrecta se borra solo cuando el sistema vuelve a entrar bien con ese médico (por cualquier pedido) o cuando
  se cambia esa contraseña en *Editar*. Los ingresos hechos a mano en Efectores o ARCA no se pueden detectar.
- Demora típica: 3 a 5 minutos desde que se toca el botón.
- GitHub desactiva los workflows programados si el repo está 60 días sin actividad: hay que reactivarlos en Actions.
- Los logs del workflow son públicos si el repo es público: el script no imprime claves, CUITs ni mails.
- Un médico no puede recibir dos facturas en menos de 10 minutos (anti-abuso).

## Ingreso automático a Efectores y ARCA (menú ⋯ → 🔐 Ingresar a Efectores / 🏛️ Ingresar a ARCA)
Hay que instalarlo una vez en cada computadora, usuario de Windows y perfil del navegador (Chrome o Edge):
1. Instalar la extensión **Tampermonkey** desde https://www.tampermonkey.net
2. Clic derecho en el ícono de Tampermonkey → **Administrar extensión** → activar **Permitir secuencias de comandos del usuario**
   (si no aparece, activar **Modo de desarrollador** en `chrome://extensions` o `edge://extensions`).
3. Abrir https://raw.githubusercontent.com/gonzito10/PAMI/main/herramientas/arca-autologin.user.js y tocar **Instalar**.
4. Abrir https://gonzito10.github.io/PAMI/usuarios_pami.html (o recargarla), entrar con el mail y la contraseña del administrador y probar los dos botones.

No hay que copiar claves ni la extensión vieja "PAMI Padrón Downloader": las claves de los médicos salen de la base.
Sin el script, el botón de ARCA copia la Clave AFIP al portapapeles para pegarla, y el de Efectores depende de la extensión vieja.
La computadora tiene que tener la fecha y hora de Argentina, porque Efectores las controla al ingresar.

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
2. **Obligatorio:** `facturas-api/setup_disparo_inmediato.sql` (las instrucciones están adentro). Hace que el workflow
   arranque apenas se toca el botón (el workflow ya no tiene cron).
3. Usa los mismos secrets que las facturas. La extensión "PAMI Padrón Downloader" se puede desinstalar.
- Demora típica con disparo inmediato: 2 a 3 minutos. Se puede cerrar la página; al volver a abrir el padrón sigue esperando el pedido.
- Si Efectores rechaza la contraseña, el pedido termina con error y **no reintenta** (para no bloquear la cuenta).
- La carga manual (📂 Importar Excel o arrastrar el archivo) sigue funcionando igual.

## Padrones en lote (`setup_lote.sql`)
En **Gestión de Usuarios**, al tildar médicos aparecen en la barra de abajo **🔄 Actualizar padrones** y **✉ Enviar padrones**.
- *Actualizar padrones*: un pedido por médico en `padron_cola`. El worker entra a Efectores de a uno (≈1 min por médico,
  con una pausa entre cada uno). Opcional: "Enviar por mail a cada médico al terminar" (Excel y/o PDF).
- *Enviar padrones*: un pedido por médico en `mails_cola` con `tipo = 'padron_servidor'`. El worker arma el Excel/PDF con
  el padrón guardado en `padrones` (`padron_archivos.py`) y lo manda al mail del médico. No hace falta dejar la página abierta.
- El avance queda debajo de cada nombre y se refresca solo cada 20 s. Hay filtros "Padrón sin actualizar este mes" y
  "Padrón sin enviar este mes" para elegir rápido a quién mandar.
- El worker sigue dando vueltas hasta vaciar las colas (antes procesaba 10 y el resto quedaba esperando). El workflow corta a los 120 min.
1. **Supabase → SQL Editor:** ejecutar `facturas-api/setup_lote.sql` (agrega 3 columnas y hace que cada tanda mande un solo aviso a GitHub).
