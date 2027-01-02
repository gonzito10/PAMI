"""Descarga el padrón de afiliados de un médico desde Efectores PAMI (sin ventana) y lo convierte en filas.
Mismos pasos que hacía la extensión de Chrome: login → Exportación → NUEVO → período anterior + Excel →
ACEPTAR → BUSCAR → descargar el primer archivo. Las credenciales se usan solo en memoria."""
import re
from decimal import Decimal
from html.parser import HTMLParser
from xml.etree import ElementTree as ET

BASE = "https://efectores.pami.org.ar"
LOGIN = BASE + "/pami_efectores/login.php"
MOSTRAR_FILE = BASE + "/pami_nc/MovimientosAfiliados/mostrarFile.php"


class Transitorio(ValueError):
    """Falla del momento (Efectores lento o que no deja entrar): el pedido puede repetirse tal cual."""


class AccesoDenegado(Transitorio):
    """Efectores rechazó la conexión ("Solicitud denegada") antes de pedir usuario y contraseña."""


class CredencialesInvalidas(ValueError):
    pass


class SinFacturacion(ValueError):
    """El período pedido todavía no tiene facturación en Efectores."""


def _describir(page):
    """Para el log (público): solo rutas y textos de menú, sin parámetros ni datos personales."""
    ruta = lambda u: re.sub(r"[?#].*$", "", u or "")
    print("  diag página:", ruta(page.url), "| título:", page.title())
    print("  diag frames:", [ruta(f.url) for f in page.frames])
    for f in page.frames:
        try:
            hrefs = f.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))")
            print("  diag links en", ruta(f.url) or "(principal)", ":", sorted({ruta(h) for h in hrefs})[:60])
            botones = f.eval_on_selector_all("input[type=submit],input[type=button],button", "els => els.map(e => e.id || e.name || '')")
            print("  diag botones:", botones[:30])
        except Exception as e:
            print("  diag error:", type(e).__name__)


def _click_exportacion(page):
    """Abre "Exportación Sistema Efectores". El link está en un menú desplegable oculto: se navega a su URL."""
    page.wait_for_timeout(1000)
    link = page.locator("a[href*='export_padron_panel.php']").first
    if not link.count():
        link = page.locator("a", has_text=re.compile("exportaci", re.I)).first
    if not link.count():
        _describir(page)
        raise ValueError("No se encontró 'Exportación Sistema Efectores' en Efectores.")
    url = link.evaluate("a => a.href")          # absoluta, con sus parámetros (from_menu)
    page.goto(url)
    page.wait_for_load_state("networkidle")
    return page.url


_denegado = False        # Efectores rechazó a esta máquina: el resto de la corrida no insiste


def _revisar_acceso(page):
    """Si la página es el rechazo del servidor de Efectores, lo dice como tal (no es la contraseña ni un problema del pedido)."""
    global _denegado
    try: _denegado = _denegado or bool(re.search(r"solicitud\s+denegada|request\s+rejected|access\s+denied", page.title(), re.I))
    except Exception: pass
    if _denegado:
        print("  Efectores rechazó la conexión de este servidor")
        raise AccesoDenegado("Efectores rechazó la conexión de nuestro servidor. No es la contraseña ni la factura. Probá de nuevo en unos minutos.")


def _ingresar(page, usuario, contrasena):
    """Login en Efectores. Un solo intento: Efectores puede bloquear la cuenta."""
    from playwright.sync_api import TimeoutError as PWTimeout
    _revisar_acceso(page)
    page.goto(LOGIN)
    _revisar_acceso(page)
    page.fill("#c_usuario", usuario)
    page.fill("#password", contrasena)
    try:
        with page.expect_navigation():
            page.click("#ingresar")
        page.wait_for_load_state("networkidle")
    except PWTimeout:
        pass
    _revisar_acceso(page)
    if "login.php" in page.url:
        # no reintentar: Efectores puede bloquear la cuenta
        raise CredencialesInvalidas("Usuario o contraseña de Efectores incorrectos. Verificalos antes de reintentar.")

    # Aviso intermedio de Efectores (error_formulario.php con botón "continuar")
    if "error_formulario" in page.url or page.locator("#continuar").count():
        texto = re.sub(r"\s+", " ", page.inner_text("body"))[:300]
        if page.locator("#continuar").count():
            print("  aviso de Efectores después del login: se toca 'continuar'")
            try:
                with page.expect_navigation():
                    page.click("#continuar")
                page.wait_for_load_state("networkidle")
            except PWTimeout:
                pass
        if "error_formulario" in page.url:
            raise ValueError("Efectores mostró un aviso después del login: " + texto)


def descargar(usuario, contrasena):
    """Devuelve (nombre_archivo, bytes) del padrón del período anterior."""
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        paso = ["login"]
        page = None
        try:
            # hora de Argentina: el login manda la fecha de la "PC" y Efectores la compara con la suya
            ctx = browser.new_context(timezone_id="America/Argentina/Buenos_Aires", locale="es-AR")
            page = ctx.new_page(); page.set_default_timeout(30_000)
            def _dialogo(d):
                print("  diálogo de Efectores:", re.sub(r"\s+", " ", d.message)[:200]); d.accept()
            page.on("dialog", _dialogo)

            _ingresar(page, usuario, contrasena)

            paso[0] = "exportacion"; print("  paso:", paso[0])
            # 2. Exportación → 3. NUEVO
            panel = _click_exportacion(page)
            with page.expect_navigation():
                page.click("#b_nuevo")

            paso[0] = "formulario"; print("  paso:", paso[0])
            # 4. Período anterior (2ª opción) + Excel + ACEPTAR
            sel = page.locator("#c_periodo")
            opciones = sel.locator("option")
            if opciones.count() < 2:
                raise ValueError("Efectores no ofrece el período anterior para exportar.")
            # igual que la extensión: valores por JavaScript (no depende de que el control sea visible)
            page.evaluate("""() => {
                const s = document.querySelector('#c_periodo');
                s.value = s.options[1].value; s.dispatchEvent(new Event('change', {bubbles: true}));
                const r = document.querySelector('#f_salida_xls');
                r.checked = true; r.dispatchEvent(new Event('change', {bubbles: true}));
            }""")
            page.wait_for_timeout(800)
            paso[0] = "aceptar"; print("  paso:", paso[0])
            try:
                with page.expect_navigation(timeout=45_000):
                    page.evaluate("() => document.querySelector('#b_aceptar').click()")
                page.wait_for_load_state("networkidle")
            except PWTimeout:
                print("  aceptar: la página no navegó, se sigue al panel")

            paso[0] = "buscar"; print("  paso:", paso[0])
            # 5. Volver al panel, esperar que se genere y BUSCAR (reintenta hasta ~2 minutos)
            ruta = None
            for intento in range(6):
                page.wait_for_timeout(10_000 if intento == 0 else 20_000)
                if "export_padron_panel.php" not in page.url:
                    page.goto(panel)
                page.click("#b_buscar")
                try:
                    link = page.wait_for_selector("a.underline[onclick*='descargarFile']", timeout=15_000)
                except PWTimeout:
                    continue
                m = re.search(r"descargarFile\(['\"]([^'\"]+)['\"]\)", link.get_attribute("onclick") or "")
                if m:
                    ruta = m.group(1); break
            if not ruta:
                raise ValueError("Efectores no generó el archivo del padrón. Reintentá más tarde.")

            paso[0] = "descarga"; print("  paso:", paso[0])
            # 6. Descargar (misma sesión)
            r = ctx.request.post(MOSTRAR_FILE, multipart={"fdf_path": ruta}, timeout=60_000)
            datos = r.body()
            if not r.ok or len(datos) < 50 or b'id="c_usuario"' in datos:
                raise ValueError("No se pudo descargar el archivo del padrón desde Efectores.")
            return ruta.split("/")[-1], datos
        except PWTimeout:
            if page: _describir(page)
            raise ValueError(f"Efectores no respondió a tiempo (paso: {paso[0]}). Reintentá más tarde.")
        finally:
            browser.close()


# ── Importe a facturar: Facturación (hb_prestadores.php) > tabla "Evolución de la liquidación" ──

_MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre"]

# Filas (textos de celdas) de las tablas que tienen la columna "Monto total liquidado". Ignora las tablas que solo contienen a otras.
_JS_FILAS = r"""() => [...document.querySelectorAll('table')]
  .filter(t => !t.querySelector('table') && /monto\s+total\s+liquidado/i.test(t.textContent) && /per[ií]odo/i.test(t.textContent))
  .flatMap(t => [...t.rows].map(r => [...r.cells].map(c => c.textContent.replace(/\s+/g, ' ').trim())))"""

_JS_SELECTS = r"""() => [...document.querySelectorAll('select')].map((s, i) => ({
  i, nombre: s.id || s.name || '', multiple: s.multiple,
  elegidas: [...s.selectedOptions].map(o => o.index),
  opciones: [...s.options].map(o => ({texto: o.textContent.replace(/\s+/g, ' ').trim(), valor: o.value}))}))"""

_JS_ELEGIR = """([i, indices]) => {
  const s = document.querySelectorAll('select')[i];
  [...s.options].forEach(o => { o.selected = indices.includes(o.index); });
  s.dispatchEvent(new Event('change', {bubbles: true}));
}"""


def _periodo(texto):
    """'12/2026', '202612', '2026-12' o 'Diciembre 2026' → '2026-12'. None si no es un período."""
    t = (texto or "").strip().lower().replace("setiembre", "septiembre")
    m = re.fullmatch(r"(\d{1,2})\s*[/-]\s*(20\d{2})", t)
    if m: mes, anio = int(m[1]), m[2]
    else:
        m = re.fullmatch(r"(20\d{2})\s*[/-]?\s*(\d{2})", t)
        if m: mes, anio = int(m[2]), m[1]
        else:
            m = re.fullmatch(r"([a-z]+)\s*(?:de |del |[/-])?\s*(20\d{2})", t)
            if not m or m[1] not in _MESES: return None
            mes, anio = _MESES.index(m[1]) + 1, m[2]
    return f"{anio}-{mes:02d}" if 1 <= mes <= 12 else None


def _monto(texto):
    """'$ 3.870.000,00' → Decimal('3870000.00'). None si no tiene exactamente ese formato (mejor fallar que facturar mal)."""
    t = re.sub(r"[\s$]", "", texto or "")
    if not re.fullmatch(r"(\d{1,3}(\.\d{3})+|\d+),\d{2}", t): return None
    return Decimal(t.replace(".", "").replace(",", "."))


def leer_liquidaciones(filas):
    """Filas de la tabla → {'2026-12': Decimal(...)}."""
    montos = {}
    for celdas in filas:
        per = _periodo(celdas[0]) if len(celdas) >= 2 else None
        if not per: continue
        monto = _monto("".join(celdas[1:]))
        if monto is None or montos.get(per, monto) != monto:
            raise ValueError("No se pudo leer con seguridad el monto liquidado en Efectores.")
        montos[per] = monto
    return montos


def _marco_facturacion(page):
    """El marco (o la página) que tiene el filtro de Facturación."""
    for _ in range(20):
        for f in page.frames:
            try:
                if f.evaluate("() => /concepto/i.test(document.body.innerText) && document.querySelectorAll('select').length > 0"):
                    return f
            except Exception:      # marco recargándose
                pass
        page.wait_for_timeout(500)
    return None


def _filas_liquidacion(page):
    filas = []
    for f in page.frames:
        try: filas += f.evaluate(_JS_FILAS)
        except Exception: pass
    return filas


def _url_facturacion(page):
    link = page.locator("a[href*='hb_prestadores.php']").first
    if not link.count():
        _describir(page)
        raise ValueError("No se encontró la opción Facturación en el menú de Efectores.")
    return link.evaluate("a => a.href")


def _filtrar_facturacion(page, periodo, url=None):
    """Abre Facturación, elige el período y todos los conceptos y toca BUSCAR. Devuelve si había control de período."""
    page.goto(url or _url_facturacion(page))
    page.wait_for_load_state("networkidle")

    marco = _marco_facturacion(page)
    if not marco:
        _describir(page)
        raise ValueError("No se pudo abrir la pantalla de Facturación de Efectores.")
    selects = marco.evaluate(_JS_SELECTS)
    print("  diag filtros:", [(s["nombre"], len(s["opciones"]), "multiple" if s["multiple"] else "") for s in selects])

    # Período: el control cuyas opciones son períodos
    sel_periodo = None
    for s in selects:
        pers = [_periodo(o["texto"]) or _periodo(o["valor"]) for o in s["opciones"]]
        if any(pers): sel_periodo = (s, pers); break
    if sel_periodo:
        s, pers = sel_periodo
        if periodo not in pers:
            raise SinFacturacion("El período todavía no tiene facturación en Efectores.")
        marco.evaluate(_JS_ELEGIR, [s["i"], [pers.index(periodo)]])
        page.wait_for_timeout(1000)              # por si al elegir el período se recarga el resto del filtro
        page.wait_for_load_state("networkidle")
        marco = _marco_facturacion(page) or marco
        selects = marco.evaluate(_JS_SELECTS)

    # Conceptos: "Todos" (o todas las opciones, si se pueden elegir varias)
    conceptos = [s for s in selects if any(re.fullmatch(r"-*\s*tod[oa]s.*", o["texto"], re.I) for o in s["opciones"])
                 and not any(_periodo(o["texto"]) for o in s["opciones"])]
    con_nombre = [s for s in conceptos if "concepto" in s["nombre"].lower()]
    conceptos = con_nombre or conceptos
    if not conceptos:
        _describir(page)
        raise ValueError("No se pudieron seleccionar todos los conceptos en Efectores.")
    for s in conceptos:
        todos = next(i for i, o in enumerate(s["opciones"]) if re.fullmatch(r"-*\s*tod[oa]s.*", o["texto"], re.I))
        if s["elegidas"] != [todos]:
            marco.evaluate(_JS_ELEGIR, [s["i"], [todos]])

    boton = marco.locator("input[type=button][value='BUSCAR' i], input[type=submit][value='BUSCAR' i]") \
        .or_(marco.locator("button, a").filter(has_text=re.compile(r"^\s*buscar\s*$", re.I))).first
    if not boton.count():
        _describir(page)
        raise ValueError("No se encontró el botón BUSCAR en Facturación de Efectores.")
    boton.evaluate("b => b.click()")
    page.wait_for_timeout(3000)
    page.wait_for_load_state("networkidle")
    return bool(sel_periodo)


def _consultar_importe(page, periodo):
    sel_periodo = _filtrar_facturacion(page, periodo)
    montos = {}
    for _ in range(15):          # la tabla puede tardar en dibujarse
        montos = leer_liquidaciones(_filas_liquidacion(page))
        if periodo in montos: break
        page.wait_for_timeout(1000)
    if montos.get(periodo):
        return montos[periodo]
    if periodo in montos or (montos and (sel_periodo or periodo > max(montos))):
        raise SinFacturacion("El período todavía no tiene facturación en Efectores.")
    _describir(page)
    raise ValueError("Efectores no mostró el total liquidado de ese período.")


def obtener_importe(usuario, contrasena, periodo):
    """Total liquidado del período ('AAAA-MM'), con todos los conceptos. Solo consulta: no modifica nada en Efectores.
    Lanza SinFacturacion si el período todavía no está liquidado."""
    return _con_sesion(usuario, contrasena, lambda page: _consultar_importe(page, periodo))


def _con_sesion(usuario, contrasena, accion):
    """Entra a Efectores con el usuario del médico y ejecuta accion(página)."""
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = None
        try:
            ctx = browser.new_context(timezone_id="America/Argentina/Buenos_Aires", locale="es-AR")
            page = ctx.new_page(); page.set_default_timeout(30_000)
            page.on("dialog", lambda d: d.accept())
            _ingresar(page, usuario, contrasena)
            return accion(page)
        except PWTimeout:
            if page: _revisar_acceso(page); _describir(page)
            raise Transitorio("Efectores no respondió a tiempo. Reintentá más tarde.")
        finally:
            browser.close()


# ── Presentar en Efectores una factura ya emitida: Facturación > Presentar Factura ──
# Según el instructivo de PAMI: elegir el comprobante pendiente, completar CAE, número, tipo y fecha, adjuntar y Confirmar.

class YaPresentada(ValueError):
    """Efectores ya tiene presentado un comprobante por ese importe."""


class FacturaNoAceptada(ValueError):
    """Se confirmó, pero Efectores la sigue mostrando pendiente de carga."""


_PENDIENTE = re.compile(r"pendiente\s+de\s+carga|refacturar", re.I)
_PRESENTADA = re.compile(r"\bpendiente\b(?!\s+de\s+carga)|\brecibid[oa]\b|\bcontabilizad[oa]\b|\bpagad[oa]\b", re.I)

# Filas visibles de la tabla de comprobantes (las del filtro de arriba tienen listas desplegables: no cuentan)
_JS_COMPROBANTES = r"""() => [...document.querySelectorAll('tr')].map((tr, i) => ({tr, i}))
  .filter(({tr}) => tr.cells.length >= 4 && tr.getClientRects().length && !tr.querySelector('table, select, th'))
  .map(({tr, i}) => { const celdas = [...tr.cells].map(c => c.innerText.replace(/\s+/g, ' ').trim()); return {i, celdas, texto: celdas.join(' | ')}; })"""

# Para el log (público): forma de las tablas, con todas las letras y números de los datos tapados. Solo se leen los encabezados.
_JS_FORMA_TABLAS = r"""() => [...document.querySelectorAll('table')].filter(t => t.getClientRects().length && !t.querySelector('table')).slice(0, 8).map(t =>
  [...t.rows].slice(0, 4).map(r => [...r.cells].slice(0, 12).map(c => c.tagName === 'TH' ? c.innerText.trim().slice(0, 30)
    : c.innerText.replace(/\s+/g, ' ').trim().slice(0, 30).replace(/\d/g, '9').replace(/\p{L}/gu, 'a') + (c.querySelector('a, img, i, svg, button') ? ' [control]' : ''))))"""


# Campos del recuadro "Cargar factura" (el que tiene el CAE y los archivos; el filtro de atrás tiene campos con los mismos nombres).
# Los archivos pueden ser <input type=file> o, como en Efectores, un texto gris (archivo_pdf…) con su botón "Examinar": clase "archivo".
# Cada uno con el texto que lo identifica: su etiqueta o el primer texto que tiene antes, id y name. Nunca devuelve valores.
_JS_CAMPOS = r"""() => {
  const todos = [...document.querySelectorAll('input, select')], limpio = t => (t || '').replace(/\s+/g, ' ').trim();
  const rotulo = e => {
    const lab = e.id && document.querySelector('label[for="' + CSS.escape(e.id) + '"]');
    if (lab && limpio(lab.innerText)) return limpio(lab.innerText);
    for (let n = e, k = 0; n && n !== document.body && k < 5; n = n.parentElement, k++)
      for (let h = n.previousElementSibling; h; h = h.previousElementSibling)
        if (!h.matches('input, select, button, a, script') && !h.querySelector('input, select, button, a') && limpio(h.innerText)) return limpio(h.innerText);
    return '';
  };
  const texto = e => limpio([rotulo(e), e.placeholder, e.title, e.id, e.name].filter(Boolean).join(' | ')).slice(0, 160);
  const visible = e => e.offsetParent !== null || e.getClientRects().length > 0;
  const gris = e => e.tagName === 'INPUT' && e.type === 'text' && visible(e) && /archivo[_ ]?(pdf|cabecera|detalle|ventas)/i.test(texto(e));
  todos.forEach(e => e.removeAttribute('data-campo'));
  const cae = todos.find(e => e.tagName === 'INPUT' && visible(e) && /\bcae\b|_cae\b|\bcae_/i.test(texto(e)));
  if (!cae) return [];
  let caja = cae.parentElement;
  const completa = c => c.querySelector('select') && [...c.querySelectorAll('input')].some(e => e.type === 'file' || gris(e));
  while (caja !== document.body && !completa(caja)) caja = caja.parentElement;
  return todos.map((e, i) => ({e, i})).filter(({e}) => caja.contains(e) && (e.type === 'file' ||
      (visible(e) && !['hidden', 'button', 'submit', 'reset', 'image', 'checkbox', 'radio'].includes(e.type))))
    .map(({e, i}) => (e.setAttribute('data-campo', i), {i, clase: e.tagName === 'SELECT' ? 'select' : gris(e) ? 'archivo' : e.type, max: e.maxLength > 0 ? e.maxLength : 0, texto: texto(e),
      opciones: e.tagName === 'SELECT' ? [...e.options].map(o => limpio(o.textContent)) : []}));
}"""

# Marca el botón "Examinar" que acompaña a un archivo: el único que hay en el contenedor más chico que tiene a los dos.
_JS_MARCAR_EXAMINAR = r"""e => {
  document.querySelectorAll('[data-examinar]').forEach(b => b.removeAttribute('data-examinar'));
  const dice = b => /^\s*(examinar|seleccionar|adjuntar)\b/i.test(b.value || b.innerText || '') && b.getClientRects().length;
  for (let c = e.parentElement; c && c !== document.body; c = c.parentElement) {
    const hay = [...c.querySelectorAll('button, a, label, span, div, input')].filter(dice).filter((b, _, t) => !t.some(x => x !== b && b.contains(x)));
    if (hay.length) { if (hay.length === 1) hay[0].setAttribute('data-examinar', '1'); return hay.length; }
  }
  return 0;
}"""

# Para el log (público): estructura de la parte de los archivos, sin valores ni números.
_JS_FORMA_ARCHIVO = r"""e => { let c = e; for (let k = 0; k < 4 && !/examinar/i.test(c.innerText || ''); k++) c = c.parentElement || c;
  return c.outerHTML.replace(/value="[^"]*"/g, '').replace(/\d{3,}/g, '#').replace(/\s+/g, ' ').slice(0, 1500); }"""

# Fecha: usa el calendario de la página si lo reconoce (el campo no se puede escribir a mano) y devuelve cómo quedó.
_JS_FECHA = r"""(e, [d, m, a]) => {
  const texto = [d, m, a].map(n => String(n).padStart(2, '0')).join('/'), jq = window.jQuery, bien = () => [a, d, m].every(n => e.value.includes(String(n)));
  e.removeAttribute('readonly'); e.value = '';
  if (jq && jq.fn.datepicker) for (const x of [e, e.parentElement]) { if (bien()) break; try { if (jq(x).data('datepicker')) jq(x).datepicker('setDate', new Date(a, m - 1, d)); } catch (_) {} }
  if (!bien()) e.value = texto;
  for (const t of ['input', 'change', 'blur']) e.dispatchEvent(new Event(t, {bubbles: true}));
  return bien();
}"""

# Marca el único control de la última celda ("Documento") de la fila: el ícono para subir la factura. Devuelve cuántos hay.
_JS_MARCAR_SUBIR = """tr => {
  const sel = 'a, button, input, img, i, svg, [onclick]', celda = tr.cells[tr.cells.length - 1];
  const c = [...celda.querySelectorAll(sel)].filter(e => e.getClientRects().length && !(e.parentElement.closest(sel) && celda.contains(e.parentElement.closest(sel))));
  if (c.length === 1) c[0].setAttribute('data-subir-factura', '1');
  return c.length;
}"""


def _numero(celda):
    """Importe de una celda: '$ 277863.85', '$ 3870000', '3.870.000,00' o '3,870,000.00'. None si no es un número."""
    t = re.sub(r"[\s$]", "", celda or "")
    if re.fullmatch(r"\d+(\.\d{1,2})?", t): return Decimal(t)
    if re.fullmatch(r"(\d{1,3}(\.\d{3})+|\d+),\d{1,2}|\d{1,3}(\.\d{3})+", t): return Decimal(t.replace(".", "").replace(",", "."))
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d{1,2})?", t): return Decimal(t.replace(",", ""))
    return None


def elegir_comprobante(filas, importe):
    """De las filas de "Detalle de facturación", el índice de la única pendiente de carga por ese importe exacto."""
    mismas = [f for f in filas if importe in [_numero(c) for c in f["celdas"]]]
    libres = [f for f in mismas if _PENDIENTE.search(f["texto"])]
    if len(libres) == 1:
        return libres[0]["i"]
    if len(libres) > 1:
        raise ValueError("Efectores tiene más de un comprobante pendiente por ese importe. Cargalo a mano.")
    if any(_PRESENTADA.search(f["texto"]) for f in mismas):
        raise YaPresentada("Efectores ya tiene presentado un comprobante por ese importe en el período.")
    raise ValueError("Efectores no tiene ningún comprobante pendiente de carga por el importe de esta factura.")


_CAMPOS = {"cae": r"\bcae\b|_cae\b|\bcae_", "tipo": r"tipo\W*(de\W*)?(comp|cbte)|tipo_?c", "fecha": r"fecha.*emisi|emisi.*fecha|f_?emision",
           "numero": r"(n[°ºo]|nro|n[uú]mero)\W*(de\W*)?(comp|cbte)|(comp|cbte)\w*\W*(n[°ºo]|nro|n[uú]mero)|nro_?c"}


def ubicar_campos(campos):
    """{'cae': campo, 'numero': campo, …, 'archivos': {'pdf': campo, 'Cabecera': campo…}}. Falla ante cualquier duda."""
    r, archivos = {}, {}
    for clave, patron in _CAMPOS.items():
        hay = [c for c in campos if c["clase"] not in ("file", "archivo") and re.search(patron, c["texto"], re.I)]
        if clave == "numero" and len(hay) == 2:       # [punto de venta] [número]
            r["punto_venta"] = hay.pop(0)
        if len(hay) > 1:
            raise ValueError("No se pudo reconocer con seguridad el campo %s en Efectores." % clave.replace("_", " "))
        if hay: r[clave] = hay[0]
    faltan = [k for k in ("cae", "numero", "tipo", "fecha") if k not in r]
    if faltan:
        raise ValueError("No se encontraron en Efectores los campos: " + ", ".join(faltan) + ".")
    files = [c for c in campos if c["clase"] in ("file", "archivo")]
    for c in files:
        nombre = next((n for n in ("Cabecera", "Detalle", "Ventas", "pdf") if re.search(n, c["texto"], re.I)), None)
        if not nombre and len(files) == 1: nombre = "pdf"
        if not nombre or nombre in archivos:
            raise ValueError("No se pudo reconocer con seguridad dónde se adjunta el PDF en Efectores.")
        archivos[nombre] = c
    if "pdf" not in archivos:
        raise ValueError("No se encontró en Efectores dónde se adjunta el PDF.")
    return {**r, "archivos": archivos}


def opcion_tipo(opciones, tipo):
    """Índice de la opción que corresponde al código de ARCA (11 → 'Factura C', '011 - FACTURA C', 'FC C')."""
    from factura_pdf import TIPOS
    clase, letra = TIPOS[tipo].split()
    patron = r"^\W*(0*%d\W+)?(%s)\W*%s\b" % (tipo, "factura|fact?|fc" if clase == "Factura" else "recibo|rec|rc", letra)
    hay = [i for i, o in enumerate(opciones) if re.search(patron, o, re.I)]
    if len(hay) != 1:
        raise ValueError("Efectores no ofrece el tipo de comprobante %s." % TIPOS[tipo])
    return hay[0]


def _marcos(page):
    return [f for p in page.context.pages for f in p.frames]


def _esperar_en_marcos(page, buscar, segundos=20):
    """Prueba buscar(marco) en todos los marcos y ventanas hasta que alguno devuelva algo."""
    for _ in range(segundos * 2):
        for f in _marcos(page):
            try:
                r = buscar(f)
                if r: return f, r
            except ValueError:
                raise
            except Exception:       # marco recargándose
                pass
        page.wait_for_timeout(500)
    return None, None


def _click_visible(marco, patron):
    rx = re.compile(patron, re.I)
    for loc in (marco.get_by_role("button", name=rx), marco.get_by_role("link", name=rx), marco.get_by_text(rx)):
        for i in range(min(loc.count(), 5)):
            if loc.nth(i).is_visible():
                loc.nth(i).click(); return True
    return False


def _abrir_comprobantes(page, url, periodo, importe):
    """Facturación → Presentar Factura. Devuelve (marco, índice de fila del comprobante pendiente por ese importe)."""
    for otra in page.context.pages:       # ventanas de una vuelta anterior: mostrarían datos viejos
        if otra != page: otra.close()
    _filtrar_facturacion(page, periodo, url)
    marco, _ = _esperar_en_marcos(page, lambda f: _click_visible(f, r"presentar\s+factura"))
    if not marco:
        _describir(page)
        raise ValueError("Efectores no muestra el botón Presentar Factura para ese período.")
    page.wait_for_timeout(3000)
    con_estado = lambda f: [x for x in f.evaluate(_JS_COMPROBANTES) if _PENDIENTE.search(x["texto"]) or _PRESENTADA.search(x["texto"])]
    marco, filas = _esperar_en_marcos(page, con_estado, 10)
    if not marco:            # la lista puede aparecer recién al tocar "Buscar" del propio detalle
        detalle = next((f for f in _marcos(page) if "detalle_facturacion" in f.url), None)
        if detalle and _click_visible(detalle, r"^\s*buscar\s*$"):
            print("  detalle: se toca Buscar")
            page.wait_for_timeout(2000)
            marco, filas = _esperar_en_marcos(page, con_estado, 20)
    if not marco:
        _describir(page)
        for f in _marcos(page):
            try: print("  diag tablas:", f.evaluate(_JS_FORMA_TABLAS))
            except Exception: pass
        raise ValueError("No se pudo leer el Detalle de facturación de Efectores.")
    print("  comprobantes en el detalle:", len(filas))
    return marco, elegir_comprobante(filas, importe)


ESPERA_ARCHIVO = 30       # segundos que se le da a Efectores para tomar cada archivo


def _adjuntar(marco, campo, archivo, avisos):
    """Sube un archivo. En Efectores: botón "Examinar" → elegir archivo → lo sube en el momento y escribe el nombre en el texto gris."""
    from playwright.sync_api import TimeoutError as PWTimeout
    el, page = marco.locator("[data-campo='%d']" % campo["i"]), marco.page
    if campo["clase"] == "file":
        el.set_input_files(archivo); return
    def falla(motivo):
        try: print("  diag archivo:", el.evaluate(_JS_FORMA_ARCHIVO))
        except Exception: pass
        return ValueError(motivo + (" Avisó: " + avisos[0] if avisos else ""))
    if el.evaluate(_JS_MARCAR_EXAMINAR) != 1:
        raise falla("No se pudo reconocer el botón Examinar en Efectores.")
    boton = marco.locator("[data-examinar]")
    boton.scroll_into_view_if_needed()
    try:
        with page.expect_file_chooser(timeout=10_000) as elegir:      # con el mouse: el sitio puede poner el selector encima del botón al pasar por arriba
            b = boton.bounding_box(); x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
            page.mouse.move(x - 2, y); page.mouse.move(x, y, steps=3); page.wait_for_timeout(300)
            page.mouse.click(x, y)
        el.evaluate("e => { e.value = ''; }")       # si quedaba el nombre de un intento anterior, no confundirlo con el nuevo
        elegir.value.set_files(archivo)
    except PWTimeout:
        raise falla("Efectores no abrió la ventana para elegir el archivo.")
    for _ in range(ESPERA_ARCHIVO * 2):
        if avisos: break
        if el.input_value().strip(): return
        page.wait_for_timeout(500)
    raise falla("Efectores no tomó el archivo %s." % archivo["name"])


def _completar(marco, factura, pdf, txt, avisos):
    from datetime import date
    # Efectores llena la lista de tipos un rato después de abrir el recuadro: se espera a que esté y deje de cambiar
    try: marco.page.wait_for_load_state("networkidle", timeout=15_000)
    except Exception: pass
    campos, antes = marco.evaluate(_JS_CAMPOS), None
    for _ in range(60):
        listas = [c["opciones"] for c in campos if c["clase"] == "select"]
        if listas and listas == antes and all(len([o for o in x if o]) > 1 for x in listas): break
        marco.page.wait_for_timeout(500)
        campos, antes = marco.evaluate(_JS_CAMPOS), listas
    else:
        raise Transitorio("Efectores no terminó de mostrar la lista de tipos de comprobante. Probá de nuevo.")
    print("  diag campos:", [(c["clase"], c["max"], re.sub(r"\d{3,}", "#", c["texto"])) for c in campos][:40])
    print("  diag tipos:", [c["opciones"][:15] for c in campos if c["clase"] == "select"][:3])
    u = ubicar_campos(campos)
    faltan = [n for n in u["archivos"] if n != "pdf" and n not in txt]
    el = lambda c: marco.locator("[data-campo='%d']" % c["i"])
    pto, nro = "%05d" % factura["punto_venta"], "%08d" % factura["numero"]
    fecha = date.fromisoformat(factura["fecha"])

    def escribir(c, valor):
        if c["clase"] == "date": el(c).fill(valor); return
        if c["max"] and len(valor) > c["max"]:
            raise ValueError("Un dato de la factura no entra en el campo de Efectores.")
        el(c).evaluate("""(e, v) => { e.removeAttribute('readonly'); e.value = v;
            for (const t of ['input', 'change', 'blur']) e.dispatchEvent(new Event(t, {bubbles: true})); }""", valor)

    escribir(u["cae"], factura["cae"])
    if u["tipo"]["clase"] != "select":
        raise ValueError("El tipo de comprobante de Efectores no es una lista.")
    el(u["tipo"]).select_option(index=opcion_tipo(u["tipo"]["opciones"], factura["tipo"]))
    if "punto_venta" in u:
        largo = u["punto_venta"]["max"]               # Efectores puede pedir 4 dígitos (0002) y ARCA usa 5 (00002)
        escribir(u["punto_venta"], str(factura["punto_venta"]).zfill(4) if largo == 4 else pto); escribir(u["numero"], nro)
    else:
        escribir(u["numero"], f"{pto}-{nro}" if not u["numero"]["max"] or u["numero"]["max"] >= 14 else pto + nro)
    if u["fecha"]["clase"] == "date": escribir(u["fecha"], fecha.isoformat())
    elif not el(u["fecha"]).evaluate(_JS_FECHA, [fecha.day, fecha.month, fecha.year]):
        raise ValueError("Efectores no aceptó la fecha de emisión.")
    marco.page.wait_for_timeout(500)
    if el(u["cae"]).input_value() != factura["cae"] or not el(u["numero"]).input_value().endswith(nro) or el(u["tipo"]).evaluate("e => e.selectedIndex") != opcion_tipo(u["tipo"]["opciones"], factura["tipo"]):
        raise ValueError("Efectores borró o cambió un dato de la factura al completarlo.")
    _adjuntar(marco, u["archivos"]["pdf"], {"name": factura.get("pdf_nombre") or "%s_%03d_%s_%s.pdf" % (factura["cuit"], factura["tipo"], pto, nro),
                                            "mimeType": "application/pdf", "buffer": pdf}, avisos)
    for n in ("Cabecera", "Detalle", "Ventas"):        # en el orden que pide PAMI y con el nombre original
        if n in u["archivos"] and n in txt:
            _adjuntar(marco, u["archivos"][n], {"name": txt[n][0], "mimeType": "text/plain", "buffer": txt[n][1]}, avisos)
    return faltan


def cargar_factura(usuario, contrasena, factura, pdf, txt=None, confirmar=False, antes_de_confirmar=lambda: None):
    """Presenta la factura en Efectores. Con confirmar=False completa todo pero NO toca Confirmar.
    txt: {"Cabecera": (nombre, bytes), "Detalle": …, "Ventas": …}. 
    Devuelve (los archivos que Efectores pide y no están, imagen jpg del recuadro completado); si falta alguno no confirma.
    Después de confirmar, vuelve a entrar al detalle y solo termina bien si Efectores muestra el comprobante como presentado."""
    def accion(page):
        avisos = []
        page.on("dialog", lambda d: avisos.append(re.sub(r"\s+", " ", d.message).strip()[:200]))
        page.context.on("page", lambda p: p.on("dialog", lambda d: (avisos.append(d.message.strip()[:200]), d.accept())))
        url = _url_facturacion(page)      # se guarda: después de confirmar puede no estar el menú
        marco, i = _abrir_comprobantes(page, url, factura["periodo"], factura["importe"])
        hay_cae = lambda f: any(re.search(_CAMPOS["cae"], c["texto"], re.I) for c in f.evaluate(_JS_CAMPOS))
        if not hay_cae(marco):
            fila = marco.locator("tr").nth(i)
            controles = fila.evaluate(_JS_MARCAR_SUBIR)
            if controles != 1:
                print("  diag controles en la fila:", controles); _describir(page)
                raise ValueError("No se pudo reconocer cómo abrir la carga del comprobante en Efectores.")
            fila.locator("[data-subir-factura]").click()
            marco, _ = _esperar_en_marcos(page, hay_cae)
            if not marco:
                _describir(page)
                raise ValueError("Efectores no abrió los campos para cargar la factura.")
        avisos.clear()
        faltan = _completar(marco, factura, pdf, txt or {}, avisos)
        page.wait_for_timeout(3000)            # Efectores puede subir los archivos apenas se eligen
        try: page.wait_for_load_state("networkidle", timeout=20_000)
        except Exception: pass
        if avisos:
            raise ValueError("Efectores avisó: " + avisos[0])
        imagen = marco.page.screenshot(type="jpeg", quality=75, full_page=True)
        if not confirmar:
            return faltan, imagen
        if faltan:
            raise ValueError("Faltan los archivos " + ", ".join(faltan) + " (.txt) que pide Efectores. Volvé a buscar la factura en ARCA.")
        antes_de_confirmar()
        if not _click_visible(marco, r"^\s*confirmar\s*$"):
            raise ValueError("No se encontró el botón Confirmar en Efectores.")
        page.wait_for_timeout(5000)
        try:
            _abrir_comprobantes(page, url, factura["periodo"], factura["importe"])
        except YaPresentada:
            return [], imagen
        raise FacturaNoAceptada("Efectores no aceptó la factura: sigue pendiente de carga." + (" Avisó: " + avisos[0] if avisos else ""))

    def con_imagen(page):
        """Si algo falla, la excepción lleva la imagen de la pantalla (e.imagen) para que el usuario vea dónde quedó."""
        from playwright.sync_api import TimeoutError as PWTimeout
        try:
            return accion(page)
        except Exception as e:
            error = Transitorio("Efectores no respondió a tiempo. Reintentá más tarde.") if isinstance(e, PWTimeout) else e
            try: _revisar_acceso(page.context.pages[-1])      # el rechazo también puede llegar con la sesión ya abierta
            except AccesoDenegado as rechazo: error = rechazo
            except Exception: pass
            try: error.imagen = page.context.pages[-1].screenshot(type="jpeg", quality=75, full_page=True)
            except Exception: pass
            raise error
    return _con_sesion(usuario, contrasena, con_imagen)


# ── Lectura del Excel (mismo criterio que padron_pami.html: sin encabezado, sin filas vacías) ──

class _Tabla(HTMLParser):
    def __init__(self):
        super().__init__(); self.filas = []; self._fila = None; self._celda = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr": self._fila = []
        elif tag in ("td", "th") and self._fila is not None: self._celda = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._celda is not None:
            self._fila.append(re.sub(r"\s+", " ", "".join(self._celda)).strip()); self._celda = None
        elif tag == "tr" and self._fila is not None:
            self.filas.append(self._fila); self._fila = None

    def handle_data(self, data):
        if self._celda is not None: self._celda.append(data)


def _xml_spreadsheet(texto):
    texto = re.sub(r"<\?xml[^>]*\?>", "", texto, count=1)       # ya decodificado: sacar la declaración
    raiz = ET.fromstring(texto)
    filas = []
    for row in raiz.iter():
        if not row.tag.endswith("}Row") and row.tag != "Row": continue
        celdas = []
        for c in row:
            if not (c.tag.endswith("}Cell") or c.tag == "Cell"): continue
            d = next((x for x in c if x.tag.endswith("}Data") or x.tag == "Data"), None)
            celdas.append("".join(d.itertext()).strip() if d is not None else "")
        filas.append(celdas)
    return filas


def _xls_binario(datos):
    import xlrd
    hoja = xlrd.open_workbook(file_contents=datos).sheet_by_index(0)
    filas = []
    for i in range(hoja.nrows):
        fila = []
        for c in hoja.row(i):
            v = c.value
            if c.ctype == xlrd.XL_CELL_NUMBER and float(v).is_integer(): v = int(v)
            elif c.ctype == xlrd.XL_CELL_DATE: v = xlrd.xldate_as_datetime(v, hoja.book.datemode).strftime("%d/%m/%Y")
            fila.append(str(v).strip())
        filas.append(fila)
    return filas


def leer_filas(datos: bytes):
    texto = datos.decode("iso-8859-1")
    if "<Workbook" in texto or ("<?xml" in texto and "<Row" in texto):
        filas = _xml_spreadsheet(texto)
    elif "<table" in texto.lower():
        t = _Tabla(); t.feed(texto); filas = t.filas
    else:
        filas = _xls_binario(datos)
    return [f for f in filas[1:] if any(c != "" for c in f)]


def obtener_padron(usuario, contrasena):
    """Devuelve (nombre_sin_extension, filas)."""
    nombre, datos = descargar(usuario, contrasena)
    filas = leer_filas(datos)
    if not filas:
        raise ValueError("El archivo del padrón vino vacío.")
    return re.sub(r"\.[^.]+$", "", nombre), filas
