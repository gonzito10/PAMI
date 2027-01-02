"""Procesa los pedidos pendientes de facturas_cola, padron_cola, importes_cola, arca_efectores_cola y mails_cola (lo lanza Supabase al crear un pedido).
Por cada pedido: lee CUIT/clave/mail del médico en Supabase, baja su última factura emitida de ARCA
y se la envía por mail. NO imprime datos sensibles (los logs de Actions son públicos si el repo es público).

  python worker.py --check     -> escribe has_work y has_browser (true|false) en $GITHUB_OUTPUT
  python worker.py             -> procesa hasta MAX_POR_CORRIDA pedidos"""
import base64, os, re, smtplib, sys, time
from email.message import EmailMessage
from datetime import datetime, timedelta, timezone
import requests

_crudo = os.environ["SUPABASE_URL"].strip()
_base = re.match(r"https?://[^/\s]+", _crudo)
URL = (_base.group(0) if _base else _crudo.rstrip("/")) + "/rest/v1"   # tolera que el secret traiga /rest/v1 u otra ruta
if _base and _crudo.rstrip("/") != _base.group(0):
    print("aviso: el secret SUPABASE_URL tiene texto de más después de .supabase.co (se ignora)")
KEY = os.environ["SUPABASE_SERVICE_KEY"]
H = {"apikey": KEY, "Authorization": "Bearer " + KEY, "Content-Type": "application/json", "Prefer": "return=representation"}
MAX_POR_CORRIDA = 10            # pedidos por vuelta; el worker sigue dando vueltas hasta vaciar las colas
PRESUPUESTO_SEG = 100 * 60      # deja de tomar pedidos nuevos a los 100 min (el workflow corta a los 120)
_inicio = time.monotonic()
hay_tiempo = lambda: time.monotonic() - _inicio < PRESUPUESTO_SEG
ahora = lambda: datetime.now(timezone.utc)
iso = lambda d: d.isoformat().replace("+00:00", "Z")


def get(tabla, **params):
    r = requests.get(f"{URL}/{tabla}", headers=H, params=params, timeout=30); r.raise_for_status(); return r.json()


def patch(tabla, filtros, cambios):
    r = requests.patch(f"{URL}/{tabla}", headers=H, params=filtros, json=cambios, timeout=30); r.raise_for_status(); return r.json()


# Facturas: apagadas salvo que la variable del repo FACTURAS_ACTIVAS sea "true".
# Modo prueba (Run workflow > "Probar factura"): toma solo el último pedido y manda el PDF al Gmail del sistema (SMTP_USER).
FACTURAS_ACTIVAS = os.environ.get("FACTURAS_ACTIVAS", "").strip().lower() == "true"
PROBAR_FACTURA = os.environ.get("PROBAR_FACTURA", "").lower() == "true"


def pendientes():
    if not (FACTURAS_ACTIVAS or PROBAR_FACTURA):
        return []
    try:
        if PROBAR_FACTURA:
            return get("facturas_cola", select="id,medico_id", estado="eq.pendiente", order="creado.desc", limit=1)
        return get("facturas_cola", select="id,medico_id", estado="eq.pendiente", order="creado.asc", limit=MAX_POR_CORRIDA)
    except requests.HTTPError:        # la tabla todavía no existe (falta setup.sql): no frenar padrones ni mails
        print("aviso: no se pudo leer facturas_cola (¿falta ejecutar setup.sql?)")
        return []


def mails_pendientes(campos="id"):
    try:
        return get("mails_cola", select=campos, estado="eq.pendiente", order="creado.asc", limit=MAX_POR_CORRIDA)
    except requests.HTTPError:        # la tabla todavía no existe
        return []


def padrones_pendientes():
    for campos in ("id,medico_id,enviar_mail,formatos", "id,medico_id"):   # sin setup_lote.sql no existen las columnas nuevas
        try:
            return get("padron_cola", select=campos, estado="eq.pendiente", order="creado.asc", limit=MAX_POR_CORRIDA)
        except requests.HTTPError:        # columna o tabla que todavía no existe
            continue
    return []


def importes_pendientes():
    try:
        return get("importes_cola", select="id,medico_id,periodo", estado="eq.pendiente", order="creado.asc", limit=MAX_POR_CORRIDA)
    except requests.HTTPError:        # la tabla todavía no existe (falta setup_importes.sql)
        return []


def procesar_importes():
    """Importe a facturar: entra a Efectores > Facturación y guarda el total liquidado del período pedido.
    No factura nada. El importe nunca se imprime (log público). Devuelve cuántos pedidos tomó."""
    lote = importes_pendientes()
    if not lote or os.environ.get("HAY_NAVEGADOR", "true") != "true":
        return 0
    import efectores_core  # necesita Playwright

    hechos = 0
    for i, p in enumerate(lote):
        if not hay_tiempo():
            break
        if not patch("importes_cola", {"id": "eq." + p["id"], "estado": "eq.pendiente"}, {"estado": "procesando"}):
            continue
        hechos += 1
        if i:
            time.sleep(3)   # de a uno y con una pausa: no saturar Efectores

        def cerrar(estado, detalle, importe=None):
            patch("importes_cola", {"id": "eq." + p["id"]},
                  {"estado": estado, "detalle": detalle, "importe": importe, "procesado": iso(ahora())})

        try:
            m = (get("medicos", select="id,usuario,contrasena", id="eq." + p["medico_id"]) or [None])[0]
            if not m: cerrar("error", "Médico no encontrado."); continue
            if not (m.get("usuario") or "").strip(): cerrar("error", "El médico no tiene usuario de Efectores."); continue
            if not m.get("contrasena"): cerrar("error", "El médico no tiene contraseña de Efectores."); continue

            importe = efectores_core.obtener_importe(m["usuario"].strip(), m["contrasena"], p["periodo"])
            cerrar("ok", None, str(importe)); print("importe", p["id"], "ok")
        except efectores_core.SinFacturacion as e:
            cerrar("sin_facturacion", str(e)); print("importe", p["id"], "sin facturación en el período")
        except ValueError as e:                      # errores esperados; el texto puede venir de Efectores: no imprimirlo
            cerrar("error", str(e)); print("importe", p["id"], "error controlado:", type(e).__name__)
        except Exception as e:
            cerrar("error", "Error inesperado. Reintentá más tarde."); print("importe", p["id"], "error:", type(e).__name__)
    return hechos


# Presentar facturas en Efectores: solo con el pedido "confirmar" del usuario. Con CARGA_EFECTORES distinto de "real" queda en pausa.
CARGA_REAL = os.environ.get("CARGA_EFECTORES", "prueba").strip().lower() == "real"


def arca_efectores_pendientes():
    try:
        return get("arca_efectores_cola", select="id,medico_id,periodo,accion,factura_id", estado="eq.pendiente",
                   order="creado.asc", limit=MAX_POR_CORRIDA)
    except requests.HTTPError:        # la tabla todavía no existe (falta setup_arca_efectores.sql)
        return []


def cuit_de(m):
    cuit = re.sub(r"\D", "", m.get("cuit") or "")
    if len(cuit) != 11:   # si no hay CUIT cargado: los 11 números que siguen a "UP" en el usuario
        cuit = re.sub(r"\D", "", re.sub(r"^\s*up", "", m.get("usuario") or "", flags=re.I))[:11]
    return cuit if len(cuit) == 11 else None


def nombre_periodo(p):
    return "/".join(reversed(p.split("-")))


def traer_de_arca(p, m, cerrar):
    """Baja de ARCA las facturas hechas a PAMI por el período y las guarda en facturas_arca."""
    import arca_core
    cuit = cuit_de(m)
    if not cuit: cerrar("error", "CUIT del médico inválido o vacío."); return
    if not m.get("clave_afip"): cerrar("error", "El médico no tiene Clave AFIP."); return
    desde, hasta = arca_core.ventana(p["periodo"])      # avisa si el período no terminó, sin gastar un ingreso a ARCA
    facturas, ajenas, nota_credito = arca_core.traer_facturas_pami(cuit, m["clave_afip"], p["periodo"])
    if any(f["emisor"] != cuit for f in facturas):
        raise ValueError("ARCA abrió los comprobantes de otro CUIT. Revisalo a mano.")
    for f in facturas:
        r = requests.post(f"{URL}/facturas_arca", params={"on_conflict": "medico_id,tipo,punto_venta,numero"}, timeout=60,
                          headers={**H, "Prefer": "resolution=merge-duplicates,return=minimal"},
                          json={"medico_id": p["medico_id"], "periodo": f["periodo"], "tipo": f["tipo"], "punto_venta": f["punto_venta"],
                                "numero": f["numero"], "fecha": f["fecha"], "cae": f["cae"], "importe": str(f["importe"]),
                                "pdf": base64.b64encode(f["pdf"]).decode(), "pdf_nombre": f["pdf_nombre"],
                                "txt": {k: {"nombre": n, "b64": base64.b64encode(d).decode()} for k, (n, d) in f["txt"].items()}, "traida": iso(ahora())})
        r.raise_for_status()
    if not facturas:
        cerrar("sin_facturas", f"No hay facturas a PAMI emitidas entre el {desde:%d/%m/%Y} y el {hasta:%d/%m/%Y}."
                               + (f" Comprobantes a otros clientes: {ajenas}." if ajenas else ""))
    else:
        avisos = ["Ojo: también hay una nota de crédito a PAMI en ese período."] if nota_credito else []
        for f in facturas:
            if f["periodo_pdf"] != p["periodo"]:
                dice = "dice período facturado " + nombre_periodo(f["periodo_pdf"]) if f["periodo_pdf"] else "no indica un único mes facturado"
                avisos.append("Ojo: la factura %08d %s. Revisala antes de cargarla." % (f["numero"], dice))
        faltan = sorted({c for f in facturas for c in arca_core.TXT if c not in f["txt"]})
        if faltan: avisos.append("ARCA no entregó los archivos " + ", ".join(faltan) + " (.txt).")
        cerrar("ok", " ".join(avisos) or None)


def cargar_en_efectores(p, m, cerrar):
    """Pedido "cargar": completa la factura en Efectores SIN confirmar y guarda la imagen para que el usuario la revise.
    Pedido "confirmar": la presenta. Nunca presenta dos veces: exige que Efectores la tenga pendiente de carga."""
    import efectores_core
    from decimal import Decimal
    if not (m.get("usuario") or "").strip(): cerrar("error", "El médico no tiene usuario de Efectores."); return
    if not m.get("contrasena"): cerrar("error", "El médico no tiene contraseña de Efectores."); return
    f = (get("facturas_arca", select="*", id="eq." + p["factura_id"], medico_id="eq." + p["medico_id"]) or [None])[0]
    if not f: cerrar("error", "Factura no encontrada."); return
    if f["efectores_estado"] == "cargada": cerrar("error", "Esta factura ya está cargada en Efectores."); return
    if "preparada_at" not in f: cerrar("error", "Falta ejecutar facturas-api/setup_arca_confirmar.sql en Supabase."); return
    confirmar = p["accion"] == "confirmar"
    if confirmar and not CARGA_REAL: cerrar("error", "La presentación en Efectores está en pausa (variable CARGA_EFECTORES)."); return
    if confirmar and not f["preparada_at"]: cerrar("error", "Primero hay que cargarla y revisar la imagen."); return
    txt = {k: (x["nombre"], base64.b64decode(x["b64"])) for k, x in (f.get("txt") or {}).items()}
    for nombre, _ in txt.values():          # los nombres de ARCA traen el número: que no sean de otra factura
        nros = re.findall(r"(?<!\d)\d{8}(?!\d)", nombre)
        if nros and "%08d" % f["numero"] not in nros:
            cerrar("error", "Los archivos .txt que entregó ARCA son de otra factura. Volvé a buscarla."); return
    marcar = lambda estado, **mas: patch("facturas_arca", {"id": "eq." + f["id"]}, {"efectores_estado": estado, **mas})
    confirmo = [False]

    def antes_de_confirmar():
        marcar("confirmando"); confirmo[0] = True

    try:
        faltan, imagen = efectores_core.cargar_factura(
            m["usuario"].strip(), m["contrasena"], {**f, "importe": Decimal(str(f["importe"])).quantize(Decimal("0.01")), "cuit": cuit_de(m) or ""},
            base64.b64decode(f["pdf"]),
            txt, confirmar=confirmar, antes_de_confirmar=antes_de_confirmar)
    except efectores_core.YaPresentada as e:
        marcar("cargada"); cerrar("ok", str(e)); return
    except efectores_core.FacturaNoAceptada:
        marcar(None); raise
    except Exception as e:
        if not confirmo[0]:
            if confirmar and isinstance(e, efectores_core.Transitorio):      # no perder la carga ya revisada: se confirma de nuevo y listo
                cerrar("error", str(e) + ' No se presentó: la carga que revisaste sigue guardada, volvé a tocar "Ver y confirmar".'); return
            # la pantalla donde se trabó queda a la vista en la app, sin habilitar la confirmación
            if getattr(e, "imagen", None):
                patch("facturas_arca", {"id": "eq." + f["id"]}, {"captura": base64.b64encode(e.imagen).decode(), "preparada_at": None})
            raise
        cerrar("error", "Se tocó Confirmar pero no se pudo comprobar el resultado. Miralo en Efectores."); return
    if confirmar:
        marcar("cargada", cargada_at=iso(ahora())); cerrar("ok", "Factura presentada en Efectores.")
    else:
        patch("facturas_arca", {"id": "eq." + f["id"]}, {"captura": base64.b64encode(imagen).decode(), "preparada_at": iso(ahora())})
        cerrar("ok", "Lista para revisar y confirmar."
                     + (" Faltaron los archivos " + ", ".join(faltan) + " (.txt)." if faltan else ""))


def procesar_arca_efectores():
    """Pedidos de facturas de la pantalla Facturación. Devuelve cuántos tomó."""
    lote = arca_efectores_pendientes()
    if not lote or os.environ.get("HAY_NAVEGADOR", "true") != "true":
        return 0
    hechos = 0
    for i, p in enumerate(lote):
        if not hay_tiempo():
            break
        if not patch("arca_efectores_cola", {"id": "eq." + p["id"], "estado": "eq.pendiente"}, {"estado": "procesando"}):
            continue
        hechos += 1
        if i:
            time.sleep(5)   # de a uno y con una pausa: no saturar ARCA ni Efectores

        def cerrar(estado, detalle=None):
            patch("arca_efectores_cola", {"id": "eq." + p["id"]}, {"estado": estado, "detalle": detalle, "procesado": iso(ahora())})

        try:
            m = (get("medicos", select="id,cuit,usuario,contrasena,clave_afip", id="eq." + p["medico_id"]) or [None])[0]
            if not m: cerrar("error", "Médico no encontrado."); continue
            (traer_de_arca if p["accion"] == "traer" else cargar_en_efectores)(p, m, cerrar)
            print(p["accion"], p["id"], "terminado")
        except ValueError as e:                      # errores esperados; el texto puede venir de Efectores: no imprimirlo
            cerrar("error", str(e)); print(p["accion"], p["id"], "error controlado:", type(e).__name__)
        except Exception as e:
            cerrar("error", "Error inesperado. Reintentá más tarde."); print(p["accion"], p["id"], "error:", type(e).__name__)
    return hechos


def encolar_mail_padron(medico_id, formatos):
    """Después de actualizar: deja el mail del padrón en cola (los archivos los arma procesar_mails)."""
    r = requests.post(f"{URL}/mails_cola", headers={**H, "Prefer": "return=minimal"}, timeout=30,
                      json={"medico_id": medico_id, "tipo": "padron_servidor", "formatos": formatos or "xls,pdf", "estado": "pendiente"})
    r.raise_for_status()


def procesar_padrones():
    """Actualizar padrón: entra a Efectores sin ventana, baja el Excel, lo convierte en filas y lo guarda en `padrones`.
    Devuelve cuántos pedidos tomó."""
    lote = padrones_pendientes()
    if not lote:
        return 0
    if os.environ.get("HAY_NAVEGADOR", "true") != "true":
        return 0        # esta corrida arrancó sin navegador; el aviso del pedido nuevo ya lanzó otra que sí lo instala
    import efectores_core  # necesita Playwright

    hechos = 0
    for i, p in enumerate(lote):
        if not hay_tiempo():
            break
        if not patch("padron_cola", {"id": "eq." + p["id"], "estado": "eq.pendiente"}, {"estado": "procesando"}):
            continue
        hechos += 1
        if i:
            time.sleep(3)   # de a uno y con una pausa: no saturar Efectores

        def cerrar(estado, detalle):
            patch("padron_cola", {"id": "eq." + p["id"]}, {"estado": estado, "detalle": detalle, "procesado": iso(ahora())})

        try:
            m = (get("medicos", select="id,usuario,contrasena", id="eq." + p["medico_id"]) or [None])[0]
            if not m: cerrar("error", "Médico no encontrado."); continue
            if not (m.get("usuario") or "").strip(): cerrar("error", "El médico no tiene usuario de Efectores."); continue
            if not m.get("contrasena"): cerrar("error", "El médico no tiene contraseña de Efectores."); continue

            nombre, filas = efectores_core.obtener_padron(m["usuario"].strip(), m["contrasena"])
            r = requests.post(f"{URL}/padrones", params={"on_conflict": "medico_id"}, timeout=60,
                              headers={**H, "Prefer": "resolution=merge-duplicates,return=minimal"},
                              json={"medico_id": m["id"], "filename": nombre, "filas": filas, "updated_at": iso(ahora())})
            r.raise_for_status()
            detalle = "Padrón actualizado: %d afiliados." % len(filas)
            if p.get("enviar_mail"):
                try:
                    encolar_mail_padron(m["id"], p.get("formatos")); detalle += " Mail en cola."
                except requests.HTTPError:
                    detalle += " No se pudo poner el mail en cola."
            cerrar("ok", detalle)
            print("padron", p["id"], "ok")
        except ValueError as e:                      # errores esperados (clave incorrecta, sin archivo…)
            cerrar("error", str(e)); print("padron", p["id"], "error controlado:", e)
        except Exception as e:                       # no imprimir el detalle: puede contener datos sensibles
            cerrar("error", "Error inesperado. Reintentá más tarde."); print("padron", p["id"], "error:", type(e).__name__)
    return hechos


def adjuntos_del_servidor(medico_id, nombre, formatos):
    """Arma el Excel y/o PDF con el padrón guardado del médico (envíos en lote: el navegador no manda archivos)."""
    import padron_archivos
    pad = (get("padrones", select="filas", medico_id="eq." + str(medico_id), order="updated_at.desc", limit=1) or [None])[0]
    filas = (pad or {}).get("filas") or []
    if not filas:
        raise ValueError("El médico no tiene padrón cargado. Actualizalo primero.")
    base = "PADRON " + (nombre or "").strip().upper()
    fmt = {x.strip() for x in (formatos or "xls,pdf").split(",")}
    adj = []
    if "xls" in fmt: adj.append((base + ".xls", padron_archivos.excel(filas)))
    if "pdf" in fmt: adj.append((base + ".pdf", padron_archivos.pdf(filas, nombre)))
    return adj


MAX_ADJUNTOS_BYTES = 20 * 1024 * 1024


def procesar_mails():
    """Padrón por mail: el destinatario, el asunto y el texto los define el servidor (no la app),
    así nadie puede usar la cola para mandar mails a cualquier dirección. Los adjuntos se borran al terminar."""
    lote = []
    for campos in ("id,medico_id,tipo,formatos,adjuntos", "id,medico_id,adjuntos"):   # sin setup_lote.sql no existe "formatos"
        try:
            lote = get("mails_cola", select=campos, estado="eq.pendiente", order="creado.asc", limit=MAX_POR_CORRIDA); break
        except requests.HTTPError:
            continue
    hechos = 0
    for i, p in enumerate(lote):
        if not hay_tiempo():
            break
        if not patch("mails_cola", {"id": "eq." + p["id"], "estado": "eq.pendiente"}, {"estado": "procesando"}):
            continue
        hechos += 1
        if i:
            time.sleep(2)   # Gmail desconfía de muchos mails seguidos

        def cerrar(estado, detalle):
            patch("mails_cola", {"id": "eq." + p["id"]}, {"estado": estado, "detalle": detalle, "procesado": iso(ahora()), "adjuntos": None})

        try:
            m = (get("medicos", select="nombre,mail", id="eq." + p["medico_id"]) or [None])[0]
            if not m: cerrar("error", "Médico no encontrado."); continue
            if "@" not in (m.get("mail") or ""): cerrar("error", "El médico no tiene mail válido."); continue
            if p.get("tipo") == "padron_servidor":
                adj = [{"nombre": n, "b64": base64.b64encode(d).decode()} for n, d in adjuntos_del_servidor(p["medico_id"], m["nombre"], p.get("formatos"))]
            else:
                adj = p.get("adjuntos") or []
            if not adj: cerrar("error", "No hay archivos adjuntos."); continue

            msg = EmailMessage()
            msg["From"] = os.environ["SMTP_USER"].strip(); msg["To"] = m["mail"].strip()
            msg["Subject"] = "Padrón de Afiliados PAMI · %s · %s" % (m["nombre"], ahora().astimezone(timezone(timedelta(hours=-3))).strftime("%d/%m/%Y"))
            msg.set_content("Estimado/a %s,\n\nAdjunto el padrón de afiliados PAMI actualizado.\n\nSaludos." % m["nombre"])
            total = 0
            for a in adj:
                nombre = os.path.basename(str(a.get("nombre", ""))).strip()
                if not re.search(r"\.(xls|pdf)$", nombre, re.I): continue
                datos = base64.b64decode(a.get("b64", ""))
                total += len(datos)
                if total > MAX_ADJUNTOS_BYTES: raise ValueError("Los adjuntos superan los 20 MB.")
                sub = "pdf" if nombre.lower().endswith(".pdf") else "vnd.ms-excel"
                msg.add_attachment(datos, maintype="application", subtype=sub, filename=nombre)
            if not total: cerrar("error", "Sin adjuntos válidos (.xls o .pdf)."); continue

            with smtp_conectar() as s:
                s.send_message(msg)
            cerrar("ok", "Padrón enviado a " + m["mail"].strip()); print("mail", p["id"], "ok")
        except smtplib.SMTPAuthenticationError:
            cerrar("error", "Gmail rechazó el usuario o la contraseña de aplicación (secrets SMTP_USER / SMTP_PASS).")
            print("mail", p["id"], "error: Gmail rechazó el login")
        except (smtplib.SMTPException, OSError) as e:
            cerrar("error", "No se pudo conectar con Gmail (%s). Reintentá más tarde." % type(e).__name__)
            print("mail", p["id"], "error SMTP:", type(e).__name__, str(e)[:150])
        except ValueError as e:
            cerrar("error", str(e)); print("mail", p["id"], "error controlado")
        except Exception as e:
            cerrar("error", "Error inesperado. Reintentá más tarde."); print("mail", p["id"], "error:", type(e).__name__)
    return hechos


def smtp_conectar():
    host, port = os.environ.get("SMTP_HOST", ""), int(os.environ.get("SMTP_PORT") or 587)
    user, pw = os.environ.get("SMTP_USER", "").strip(), os.environ.get("SMTP_PASS", "").replace(" ", "").strip()
    s = smtplib.SMTP(host, port, timeout=30)
    s.starttls(); s.login(user, pw)
    return s


def diagnostico_smtp():
    user, pw = os.environ.get("SMTP_USER", "").strip(), os.environ.get("SMTP_PASS", "").strip()
    print("  SMTP_USER cargado:", bool(user), "| tiene @:", "@" in user, "| SMTP_PASS cargado:", bool(pw), "| largo sin espacios:", len(pw.replace(" ", "")))
    try:
        smtp_conectar().quit(); print("  SMTP: login en Gmail OK")
    except Exception as e:
        print("  SMTP: falló", type(e).__name__, str(e)[:150])


def diagnostico():
    """Solo para el log: a qué proyecto de Supabase apunta y qué tablas encuentra (sin datos de nadie)."""
    print("Supabase:", re.sub(r"^https?://([^.]+)\..*$", r"\1", os.environ["SUPABASE_URL"].strip()))
    for t in ("padron_cola", "facturas_cola", "mails_cola", "importes_cola", "arca_efectores_cola", "facturas_arca", "padrones", "medicos"):
        r = requests.get(f"{URL}/{t}", headers={**H, "Prefer": "count=exact"}, params={"select": "*", "limit": 0}, timeout=30)
        total = (r.headers.get("Content-Range") or "").split("/")[-1]
        print(f"  {t}: " + (f"ok ({total} filas)" if r.ok else f"ERROR {r.status_code}"))
    try:
        estados = get("padron_cola", select="estado,detalle,creado", order="creado.desc", limit=5)
        print("  padron_cola últimos:", [(e["estado"], e["creado"][:16], e["detalle"]) for e in estados])
    except requests.HTTPError:
        pass


def reintentar_ultimo_padron():
    """Opción "reintentar_padron" del Run workflow manual: vuelve a poner en cola el último pedido que falló."""
    if os.environ.get("REINTENTAR_PADRON") != "true" or "--check" not in sys.argv:
        return
    ult = get("padron_cola", select="id,estado", order="creado.desc", limit=1)
    if ult and ult[0]["estado"] == "error":
        patch("padron_cola", {"id": "eq." + ult[0]["id"]}, {"estado": "pendiente", "detalle": None})
        print("reintentando el último pedido de padrón")


def reintentar_ultima_factura():
    """Modo prueba sin pedidos pendientes: vuelve a poner en cola el último pedido de factura que falló
    (salvo que ARCA haya rechazado el CUIT o la clave: reintentar puede bloquear la clave fiscal)."""
    if not PROBAR_FACTURA or "--check" not in sys.argv:
        return
    try:
        if get("facturas_cola", select="id", estado="eq.pendiente", limit=1):
            return
        ult = get("facturas_cola", select="id,estado,detalle", order="creado.desc", limit=1)
    except requests.HTTPError:
        return
    if ult and ult[0]["estado"] == "error" and not re.search(r"rechaz|no acept", ult[0].get("detalle") or "", re.I):
        patch("facturas_cola", {"id": "eq." + ult[0]["id"]}, {"estado": "pendiente", "detalle": None, "creado": iso(ahora())})
        print("prueba: se reintenta el último pedido de factura")


def main():
    reintentar_ultimo_padron()
    reintentar_ultima_factura()
    if "--check" in sys.argv:
        diagnostico()
        if os.environ.get("PROBAR_MAIL") == "true":
            diagnostico_smtp()
        fac, pad, mails = bool(pendientes()), bool(padrones_pendientes()), bool(mails_pendientes())
        imp = bool(importes_pendientes())
        arca = bool(arca_efectores_pendientes())
        nav = fac or pad or imp or arca
        work = nav or mails
        with open(os.environ.get("GITHUB_OUTPUT", os.devnull), "a") as f:
            f.write(f"has_browser={'true' if nav else 'false'}\nhas_work={'true' if work else 'false'}\n")
        print("pedidos pendientes: facturas =", fac, "| padrones =", pad, "| importes =", imp, "| arca a efectores =", arca, "| mails =", mails); return

    # pedidos de factura viejos (por ejemplo, de cuando estaba en pausa): no mandarlos de golpe.
    # Con el disparo inmediato un pedido se procesa en minutos; si lleva más de 1 hora esperando, se vence.
    try:
        patch("facturas_cola", {"estado": "eq.pendiente", "creado": "lt." + iso(ahora() - timedelta(hours=1))},
              {"estado": "error", "detalle": "Pedido vencido (más de 1 hora esperando). Volvé a tocar 🧾.", "procesado": iso(ahora())})
    except requests.HTTPError:
        pass

    # pedidos que quedaron "procesando" hace más de 1 hora (corrida interrumpida)
    for cola in ("facturas_cola", "padron_cola", "mails_cola", "importes_cola", "arca_efectores_cola"):
        try:
            patch(cola, {"estado": "eq.procesando", "creado": "lt." + iso(ahora() - timedelta(hours=1))},
                  {"estado": "error", "detalle": "Interrumpido. Reintentá.", "procesado": iso(ahora())})
        except requests.HTTPError:    # tabla todavía no creada
            pass

    # vueltas hasta vaciar las colas (antes quedaban trabados los pedidos después del 10°)
    while hay_tiempo():
        hechos = procesar_mails()       # no necesita navegador
        hechos += procesar_importes()   # antes que los padrones: hay alguien mirando la pantalla
        hechos += procesar_arca_efectores()
        hechos += procesar_padrones()   # al terminar cada padrón puede encolar su mail: lo toma la vuelta siguiente
        if not hechos:
            break
    if not pendientes():
        return

    import arca_core  # recién acá (necesita Playwright)

    if os.environ.get("HAY_NAVEGADOR", "true") != "true":
        return
    for i, p in enumerate(pendientes()):
        if not hay_tiempo():
            break
        if i:
            time.sleep(5)   # de a uno y con una pausa: no saturar ARCA
        # tomar el pedido (si otro proceso ya lo tomó, no devuelve filas)
        if not patch("facturas_cola", {"id": "eq." + p["id"], "estado": "eq.pendiente"}, {"estado": "procesando"}):
            continue

        def cerrar(estado, detalle):
            patch("facturas_cola", {"id": "eq." + p["id"]}, {"estado": estado, "detalle": detalle, "procesado": iso(ahora())})

        try:
            # anti-abuso: no repetir si ya se envió hace menos de 10 minutos
            reciente = get("facturas_cola", select="id", medico_id="eq." + p["medico_id"], estado="eq.ok",
                           procesado="gt." + iso(ahora() - timedelta(minutes=10)), limit=1)
            if reciente:
                cerrar("error", "Ya se envió hace menos de 10 minutos."); continue

            m = (get("medicos", select="nombre,cuit,usuario,clave_afip,mail", id="eq." + p["medico_id"]) or [None])[0]
            if not m: cerrar("error", "Médico no encontrado."); continue
            cuit = cuit_de(m)
            if not cuit: cerrar("error", "CUIT del médico inválido o vacío."); continue
            if not m.get("clave_afip"): cerrar("error", "El médico no tiene Clave AFIP."); continue
            if PROBAR_FACTURA:
                destino = os.environ["SMTP_USER"].strip()
            elif "@" not in (m.get("mail") or ""):
                cerrar("error", "El médico no tiene mail válido."); continue
            else:
                destino = m["mail"].strip()

            arca_core.procesar(cuit, m["clave_afip"], destino, m["nombre"], smtp_conectar)
            if PROBAR_FACTURA:
                cerrar("ok", "Prueba: factura enviada al Gmail del sistema (no al médico).")
            else:
                patch("medicos", {"id": "eq." + p["medico_id"]}, {"factura_enviada_at": iso(ahora())})
                cerrar("ok", "Factura enviada a " + destino)
            print("pedido", p["id"], "ok")
        except smtplib.SMTPAuthenticationError:
            cerrar("error", "Gmail rechazó el usuario o la contraseña de aplicación (secrets SMTP_USER / SMTP_PASS).")
            print("pedido", p["id"], "error: Gmail rechazó el login")
        except ValueError as e:                      # errores esperados (clave incorrecta, sin facturas…)
            cerrar("error", str(e)); print("pedido", p["id"], "error controlado:", re.sub(r"\d{6,}", "#", str(e)))
        except Exception as e:                       # no imprimir el detalle: puede contener datos sensibles
            cerrar("error", "Error inesperado. Reintentá más tarde."); print("pedido", p["id"], "error:", type(e).__name__, re.sub(r"\d{6,}", "#", str(e).splitlines()[0] if str(e) else "")[:150])


if __name__ == "__main__":
    main()
