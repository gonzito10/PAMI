"""Descarga la ÚLTIMA factura emitida de un CUIT desde ARCA (Comprobantes en línea > Consultas) y la envía por mail.
"Mis Comprobantes" solo lista los comprobantes (no da el PDF); "Comprobantes en línea" permite reimprimir el original.
Las credenciales se usan solo en memoria; los archivos temporales se borran al terminar.
El log de Actions puede ser público: solo se imprimen rutas, títulos y textos de botones, nunca CUIT, claves ni nombres."""
import calendar, os, re, shutil, smtplib, subprocess, tempfile, zipfile
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

LOGIN = "https://auth.afip.gob.ar/contribuyente_/login.xhtml"
DIAS = 120        # se busca la última factura dentro de los últimos 120 días


class CredencialesInvalidas(ValueError):
    pass


def _ruta(u):
    return re.sub(r"[;?#].*$", "", u or "")


def _describir(page, cuit=""):
    """Para el log: ruta, título, frames y textos de links/botones (se tapa cualquier número largo)."""
    tapar = lambda s: re.sub(r"\d{6,}", "#", s or "")[:60]
    try:
        print("  diag página:", _ruta(page.url), "| título:", tapar(page.title()))
        print("  diag frames:", [_ruta(f.url) for f in page.frames][:8])
        for f in page.frames:
            textos = f.eval_on_selector_all(
                "a, button, input[type=submit], input[type=button]",
                "els => els.map(e => (e.id ? '#' + e.id + ' ' : '') + (e.value || e.innerText || e.title || '').trim())")
            print("  diag clickeables en", _ruta(f.url) or "(principal)", ":", [tapar(t) for t in textos if t][:50])
            inputs = f.eval_on_selector_all("input:not([type=hidden]), select",
                                            "els => els.map(e => (e.id || e.name || '?') + ':' + (e.type || e.tagName))")
            print("  diag campos:", inputs[:30])
    except Exception as e:
        print("  diag error:", type(e).__name__)


def _esperar(page, ms=15_000):
    """Espera a que la página cargue. El portal tiene videos embebidos y nunca queda "quieto": no fallar por eso."""
    try:
        page.wait_for_load_state("domcontentloaded", timeout=ms)
        page.wait_for_load_state("networkidle", timeout=ms)
    except Exception:
        pass


def _fecha(txt):
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", txt or "")
    return datetime(int(m[3]), int(m[2]), int(m[1])) if m else datetime.min


def _click_texto(page, patron, timeout=15_000):
    """Clickea el primer link/botón cuyo texto (o value, en los <input>) coincida con el patrón."""
    rx = re.compile(patron, re.I)
    for loc in (page.get_by_role("link", name=rx), page.get_by_role("button", name=rx)):
        if loc.count():
            loc.first.click(timeout=timeout); return True
    inputs = page.locator("input[type=button], input[type=submit]")
    for i in range(inputs.count()):
        if rx.search(inputs.nth(i).get_attribute("value") or ""):
            inputs.nth(i).click(timeout=timeout); return True
    return False


def _login(page, cuit, clave, paso):
    from playwright.sync_api import TimeoutError as PWTimeout
    paso[0] = "login"; print("  paso:", paso[0])
    page.goto(LOGIN)
    page.fill("#F1\\:username", cuit)
    page.click("#F1\\:btnSiguiente")
    try:
        page.wait_for_selector("#F1\\:password", timeout=20_000)
    except PWTimeout:
        raise CredencialesInvalidas("ARCA no aceptó el CUIT. Verificalo antes de reintentar.")
    page.fill("#F1\\:password", clave)
    page.click("#F1\\:btnIngresar")
    try:
        page.wait_for_url(lambda u: "auth.afip.gob.ar" not in u, timeout=40_000)   # sale del login (va al portal)
    except PWTimeout:
        # no reintentar: ARCA bloquea la clave fiscal después de varios intentos fallidos
        raise CredencialesInvalidas("ARCA rechazó la Clave AFIP (o pidió un paso extra). Verificala antes de reintentar.")
    _esperar(page)


def _abrir_rcel(ctx, page, paso):
    """Desde el portal, abre "Comprobantes en línea". Puede abrirse en otra pestaña o en la misma."""
    paso[0] = "portal"; print("  paso:", paso[0])
    page.wait_for_timeout(3000)
    rx = re.compile(r"comprobantes en l[ií]nea", re.I)
    es_rcel = lambda u: "fe.afip.gob.ar" in (u or "") or "rcel" in (u or "").lower()
    candidatos = [page.get_by_role("link", name=re.compile(r"^\s*comprobantes en l[ií]nea\s*$", re.I)),
                  page.get_by_role("link", name=rx),
                  page.locator("a, button, [role=button], [onclick]").filter(has_text=rx),
                  page.get_by_text(rx)]
    for loc in candidatos:
        for i in range(min(loc.count(), 3)):
            el = loc.nth(i)
            try:
                if not el.is_visible():
                    continue
                antes = set(ctx.pages)
                el.click(timeout=10_000)
                for _ in range(40):            # hasta ~20 s
                    page.wait_for_timeout(500)
                    for pg in ctx.pages:
                        if es_rcel(pg.url) or (pg not in antes and pg.url not in ("", "about:blank")):
                            pg.set_default_timeout(30_000)
                            try:
                                _esperar(pg)
                            except Exception:
                                pass
                            print("  abierto:", _ruta(pg.url))
                            return pg
                print("  aviso: el click", i, "no abrió Comprobantes en línea; se prueba otro")
            except Exception as e:
                print("  aviso: click falló:", type(e).__name__)
    _describir(page)
    raise ValueError("No se pudo abrir 'Comprobantes en línea' desde el portal de ARCA.")


def _elegir_persona(rcel, paso):
    """Pantalla "Seleccione la persona a representar": toma la primera (el propio médico)."""
    paso[0] = "persona"; print("  paso:", paso[0])
    botones = rcel.locator("input.btn_empresa, input[type=button][value]")
    if "index_bis" in rcel.url or rcel.get_by_text(re.compile("persona a representar", re.I)).count():
        if botones.count():
            botones.first.click()
            _esperar(rcel)


def _buscar(rcel, desde, hasta, paso):
    """Menú "Consultas" → busca entre dos fechas. Devuelve (filas, índices de las que tienen fecha); sin resultados, índices vacíos."""
    from playwright.sync_api import TimeoutError as PWTimeout
    paso[0] = "consultas"; print("  paso:", paso[0])
    link = rcel.locator("#btn_consultas, a:has-text('Consultas')").first
    if not link.count():
        _describir(rcel)
        raise ValueError("No apareció el menú 'Consultas' en Comprobantes en línea.")
    link.click(); _esperar(rcel)

    paso[0] = "filtro"; print("  paso:", paso[0])
    desde, hasta = desde.strftime("%d/%m/%Y"), hasta.strftime("%d/%m/%Y")
    # los campos de fecha suelen llamarse fed / feh; si no, el primer y segundo campo de texto con fecha
    campos = rcel.locator("#fed, #feh, input[name='fed'], input[name='feh']")
    if campos.count() >= 2:
        rcel.evaluate("""([d, h]) => {
            for (const [sel, v] of [['#fed, [name=fed]', d], ['#feh, [name=feh]', h]]) {
                const e = document.querySelector(sel); if (e) { e.removeAttribute('readonly'); e.value = v;
                e.dispatchEvent(new Event('change', {bubbles: true})); }
            }}""", [desde, hasta])
    else:
        print("  aviso: no se encontraron los campos de fecha esperados; se busca con los valores por defecto")
    if not _click_texto(rcel, r"^\s*buscar\s*$"):
        _describir(rcel)
        raise ValueError("No se encontró el botón 'Buscar' en Consultas.")
    _esperar(rcel)

    paso[0] = "resultados"; print("  paso:", paso[0])
    try:
        rcel.wait_for_selector("table tr:has(td)", timeout=30_000)
    except PWTimeout:
        return rcel.locator("table tr:has(td)"), []
    filas = rcel.locator("table tr:has(td)")
    return filas, [i for i in range(filas.count()) if _fecha(filas.nth(i).inner_text()) != datetime.min]


def _consultar_y_descargar(rcel, outdir: Path, paso):
    filas, con_fecha = _buscar(rcel, hoy() - timedelta(days=DIAS), hoy(), paso)
    if not con_fecha:
        _describir(rcel)
        raise ValueError("No hay facturas emitidas en Comprobantes en línea en los últimos %d días." % DIAS)
    # la de fecha más reciente; en empate, la de número más alto (aparece primero o último según el orden de ARCA)
    def clave_orden(i):
        t = filas.nth(i).inner_text()
        nums = [int(x) for x in re.findall(r"\b\d{1,8}\b", re.sub(r"\d{2}/\d{2}/\d{4}", "", t))]
        return (_fecha(t), max(nums) if nums else 0)
    fila = filas.nth(max(con_fecha, key=clave_orden))
    print("  filas encontradas:", len(con_fecha))

    paso[0] = "pdf"; print("  paso:", paso[0])
    return _pdf_de_fila(rcel, fila, outdir)


def _pdf_de_fila(rcel, fila, outdir: Path):
    pdf = _bajar_pdf(rcel, fila, outdir)
    if not pdf:
        # algunas versiones piden entrar al detalle ("Ver") y recién ahí "Imprimir"
        ver = fila.locator("input[value*='Ver' i], a:has-text('Ver'), button:has-text('Ver'), [title*='Ver' i]").first
        if ver.count():
            ver.click(); _esperar(rcel)
            pdf = _bajar_pdf(rcel, rcel.locator("body"), outdir)
    if not pdf:
        _describir(rcel)
        raise ValueError("Se encontró la factura pero ARCA no entregó el PDF.")
    return pdf


TXT = {"Cabecera": r"cabec", "Detalle": r"detalle", "Ventas": r"venta"}      # los que pide Efectores además del PDF


def _leer_txt(archivo: Path):
    """Los .txt de un comprimido de ARCA (.zip; a veces .rar, que abre el 7z de GitHub) → [(nombre, bytes)]."""
    if zipfile.is_zipfile(archivo):
        with zipfile.ZipFile(archivo) as z:
            infos = [i for i in z.infolist() if i.filename.lower().endswith(".txt") and i.file_size < 5_000_000]
            return [(re.split(r"[\\/]", i.filename)[-1], z.read(i)) for i in infos]
    if archivo.suffix.lower() == ".txt":
        return [(archivo.name, archivo.read_bytes())]
    destino = archivo.parent / (archivo.name + "_abierto"); destino.mkdir()
    try:
        subprocess.run(["7z", "e", "-y", "-o" + str(destino), str(archivo)], check=True, timeout=60, capture_output=True)
    except (OSError, subprocess.SubprocessError):
        print("  aviso: no se pudo abrir el comprimido de ARCA"); return []
    return [(f.name, f.read_bytes()) for f in destino.iterdir() if f.is_file() and not f.is_symlink() and f.suffix.lower() == ".txt"]


def _bajar_txt(page, fila, outdir: Path):
    """Botones "Exp." de la fila (columna "Exportar duplicado electrónico") → {"Cabecera": (nombre, bytes), …}, los que haya."""
    from playwright.sync_api import TimeoutError as PWTimeout
    botones = fila.locator("input[value*='Exp' i], a:has-text('Exp'), button:has-text('Exp'), [title*='Export' i], [onclick*='export' i]")
    r = {}
    print("  botones de exportar:", botones.count())
    for i in range(min(botones.count(), 4)):
        if len(r) == len(TXT):
            break
        try:
            with page.expect_download(timeout=30_000) as d:
                botones.nth(i).click()
        except PWTimeout:
            print("  aviso: un botón de exportar no entregó ningún archivo"); continue
        archivo = outdir / ("exp%d" % i + Path(d.value.suggested_filename or "").suffix)
        d.value.save_as(archivo)
        for nombre, datos in _leer_txt(archivo):
            clase = next((c for c, patron in TXT.items() if re.search(patron, nombre, re.I)), None)
            if clase: r.setdefault(clase, (nombre, datos))
    print("  archivos txt:", sorted(r))
    return r


def _nombre_original(descargado, f, txt):
    """Efectores solo acepta los archivos con el nombre que les pone ARCA. Si el PDF no vino como descarga (sin nombre),
    se toma el de los .txt (CUIT_tipo_punto_número_CABECERA.txt) o se arma con esa misma regla."""
    if descargado != "factura.pdf":
        return descargado
    for nombre, _ in txt.values():
        m = re.fullmatch(r"(\d{11}_\d{2,3}_\d{4,5}_\d{8})_\w+\.txt", nombre, re.I)
        if m: return m[1] + ".pdf"
    return "%s_%03d_%05d_%08d.pdf" % (f["emisor"], f["tipo"], f["punto_venta"], f["numero"])


MAX_FACTURAS = 25     # facturas que se abren por médico y período


def hoy():
    """Fecha de Argentina: GitHub usa UTC y después de las 21 ya está en el día siguiente."""
    return datetime.now(timezone(timedelta(hours=-3))).date()


def ventana(periodo, al=None):
    """Fechas de emisión en las que se busca la factura de un período: del último día del mes al 10 del mes siguiente, o hasta hoy."""
    anio, mes = map(int, periodo.split("-"))
    desde = date(anio, mes, calendar.monthrange(anio, mes)[1])
    al = al or hoy()
    if desde > al:
        raise ValueError("Ese período todavía no terminó: la factura se busca desde el %s." % desde.strftime("%d/%m/%Y"))
    return desde, min(al, desde + timedelta(days=10))


def _facturas_a_pami(rcel, periodo, outdir: Path, paso):
    """Baja las facturas hechas a PAMI que corresponden al período (ver ventana). Devuelve (facturas, cuántos comprobantes
    a otros clientes se vieron, si hay notas de crédito a PAMI). Cada factura trae en "periodo_pdf" el que dice impreso."""
    import factura_pdf
    desde, hasta = ventana(periodo)
    menu = rcel.url
    filas, idx = _buscar(rcel, desde, hasta, paso)
    # sin las filas que contienen otra tabla (diseño de la página): repetirían a las de adentro
    idx = [i for i in idx if not filas.nth(i).locator("table").count()] or idx
    # si la fila muestra el CUIT del receptor y no es el de PAMI, ni se abre
    def de_otro(i):
        cuits = re.findall(r"\b\d{11}\b", filas.nth(i).inner_text().replace("-", ""))
        return bool(cuits) and factura_pdf.CUIT_PAMI not in cuits
    vistos = len(idx)
    idx = [i for i in idx if not de_otro(i)]
    print("  comprobantes a revisar:", len(idx))
    if len(idx) > MAX_FACTURAS:
        raise ValueError("Hay más de %d facturas en esas fechas: buscala directamente en ARCA." % MAX_FACTURAS)
    del_periodo, ajenas, nota_credito = [], vistos - len(idx), False
    paso[0] = "pdf"; print("  paso:", paso[0])
    for n, i in enumerate(idx):
        carpeta = outdir / str(n); carpeta.mkdir()
        if n and not filas.nth(i).is_visible():      # para bajar la anterior hubo que entrar al detalle: volver a buscar
            rcel.goto(menu); _esperar(rcel)
            filas, _ = _buscar(rcel, desde, hasta, paso)
        archivo = _pdf_de_fila(rcel, filas.nth(i), carpeta)
        datos = archivo.read_bytes()
        if datos[:4] != b"%PDF":
            raise ValueError("El archivo que entregó ARCA no es un PDF.")
        f = factura_pdf.leer(datos)
        print("  comprobante: a PAMI =", f["es_pami"], "| tipo", f["tipo"], "| período impreso =", f["periodo"])
        if not f["es_pami"]:
            ajenas += 1
        elif f["tipo"] in factura_pdf.NOTAS_CREDITO:
            nota_credito = True
        elif f["tipo"] in factura_pdf.TIPOS:
            if not filas.nth(i).is_visible():
                rcel.goto(menu); _esperar(rcel)
                filas, _ = _buscar(rcel, desde, hasta, paso)
            txt = _bajar_txt(rcel, filas.nth(i), carpeta)
            nombre = _nombre_original(archivo.name, f, txt)
            print("  nombres (números tapados):", [re.sub(r"\d", "9", x) for x in [nombre, *(n for n, _ in txt.values())]],
                  "" if nombre == archivo.name else "| el PDF vino sin nombre")
            del_periodo.append({**f, "periodo": periodo, "periodo_pdf": f["periodo"], "txt": txt, "pdf": datos, "pdf_nombre": nombre})
    return del_periodo, ajenas, nota_credito


def _bajar_pdf(page, contenedor, outdir: Path):
    """Clickea "Imprimir" y captura el PDF, venga como descarga, como pestaña nueva o como respuesta."""
    from playwright.sync_api import TimeoutError as PWTimeout
    boton = contenedor.locator("input[value*='Imprimir' i], a:has-text('Imprimir'), button:has-text('Imprimir'), "
                               "[title*='Imprimir' i], [onclick*='imprimir' i]").first
    if not boton.count():
        return None
    ctx = page.context
    capturado = {}

    def respuesta(r):
        try:
            if "pdf" in (r.headers.get("content-type") or "").lower() and "datos" not in capturado:
                capturado["datos"] = r.body()
        except Exception:
            pass
    ctx.on("response", respuesta)
    try:
        try:
            with page.expect_download(timeout=30_000) as d:
                boton.click()
            destino = outdir / (d.value.suggested_filename or "factura.pdf")
            d.value.save_as(destino)
            return destino
        except PWTimeout:
            page.wait_for_timeout(3000)
        if capturado.get("datos", b"").startswith(b"%PDF"):
            destino = outdir / "factura.pdf"
            destino.write_bytes(capturado["datos"])
            return destino
        return None
    finally:
        ctx.remove_listener("response", respuesta)


def descargar_ultima(cuit, clave, outdir: Path):
    return _en_comprobantes(cuit, clave, lambda rcel, paso: _consultar_y_descargar(rcel, outdir, paso))


def traer_facturas_pami(cuit, clave, periodo):
    tmp = Path(tempfile.mkdtemp(prefix="arca_"))
    try:
        return _en_comprobantes(cuit, clave, lambda rcel, paso: _facturas_a_pami(rcel, periodo, tmp, paso))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _en_comprobantes(cuit, clave, accion):
    """Entra a ARCA > Comprobantes en línea y ejecuta accion(página, paso)."""
    from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        paso = ["inicio"]; page = None; rcel = None
        try:
            ctx = browser.new_context(accept_downloads=True, timezone_id="America/Argentina/Buenos_Aires", locale="es-AR")
            page = ctx.new_page(); page.set_default_timeout(30_000)
            page.on("dialog", lambda d: (print("  diálogo de ARCA:", re.sub(r"\d{6,}", "#", d.message)[:150]), d.accept()))
            _login(page, cuit, clave, paso)
            rcel = _abrir_rcel(ctx, page, paso)
            rcel.on("dialog", lambda d: (print("  diálogo de ARCA:", re.sub(r"\d{6,}", "#", d.message)[:150]), d.accept()))
            _elegir_persona(rcel, paso)
            return accion(rcel, paso)
        except PWTimeout:
            _describir(rcel or page) if (rcel or page) else None
            raise ValueError(f"ARCA no respondió a tiempo (paso: {paso[0]}). Reintentá más tarde.")
        finally:
            browser.close()


def enviar(pdf: Path, mail_to, nombre, smtp_conectar):
    msg = EmailMessage()
    msg["From"] = os.environ["SMTP_USER"].strip(); msg["To"] = mail_to
    msg["Subject"] = "Última factura emitida · " + (nombre or "")
    msg.set_content("Estimado/a %s,\n\nAdjunto la última factura emitida en ARCA.\n\nSaludos." % (nombre or ""))
    msg.add_attachment(pdf.read_bytes(), maintype="application", subtype="pdf", filename=pdf.name)
    with smtp_conectar() as s:
        s.send_message(msg)


def procesar(cuit, clave, mail_to, nombre, smtp_conectar):
    tmp = Path(tempfile.mkdtemp(prefix="arca_"))
    try:
        pdf = descargar_ultima(cuit, clave, tmp)
        if not pdf.read_bytes()[:4] == b"%PDF":
            raise ValueError("El archivo que entregó ARCA no es un PDF.")
        enviar(pdf, mail_to, nombre, smtp_conectar)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
