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


def _ingresar(page, usuario, contrasena):
    """Login en Efectores. Un solo intento: Efectores puede bloquear la cuenta."""
    from playwright.sync_api import TimeoutError as PWTimeout
    page.goto(LOGIN)
    page.fill("#c_usuario", usuario)
    page.fill("#password", contrasena)
    try:
        with page.expect_navigation():
            page.click("#ingresar")
        page.wait_for_load_state("networkidle")
    except PWTimeout:
        pass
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


def _consultar_importe(page, periodo):
    link = page.locator("a[href*='hb_prestadores.php']").first
    if not link.count():
        _describir(page)
        raise ValueError("No se encontró la opción Facturación en el menú de Efectores.")
    page.goto(link.evaluate("a => a.href"))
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
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = None
        try:
            ctx = browser.new_context(timezone_id="America/Argentina/Buenos_Aires", locale="es-AR")
            page = ctx.new_page(); page.set_default_timeout(30_000)
            page.on("dialog", lambda d: d.accept())
            _ingresar(page, usuario, contrasena)
            return _consultar_importe(page, periodo)
        except PWTimeout:
            if page: _describir(page)
            raise ValueError("Efectores no respondió a tiempo. Reintentá más tarde.")
        finally:
            browser.close()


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
