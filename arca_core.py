"""Descarga la ÚLTIMA factura emitida de un CUIT en ARCA (Mis Comprobantes) y la envía por mail.
Las credenciales se usan solo en memoria; los archivos temporales se borran al terminar."""
import os, re, shutil, smtplib, tempfile
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout


def _fecha(txt):
    m = re.search(r"(\d{2})/(\d{2})/(\d{4})", txt or "")
    return datetime(int(m[3]), int(m[2]), int(m[1])) if m else datetime.min


def descargar_ultima(cuit, clave, outdir: Path, dias=120):
    desde = (date.today() - timedelta(days=dias)).strftime("%d/%m/%Y")
    hasta = date.today().strftime("%d/%m/%Y")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        ctx = browser.new_context(accept_downloads=True)
        page = ctx.new_page(); page.set_default_timeout(30_000)

        page.goto("https://auth.afip.gob.ar/contribuyente_/login.xhtml")
        page.fill("#F1\\:username", cuit); page.click("#F1\\:btnSiguiente")
        page.fill("#F1\\:password", clave); page.click("#F1\\:btnIngresar")
        page.wait_for_load_state("networkidle")
        if "login" in page.url:
            raise ValueError("CUIT o clave fiscal incorrectos")

        with ctx.expect_page() as nueva:
            page.get_by_placeholder("Buscador").fill("Mis Comprobantes")
            page.get_by_text("Mis Comprobantes", exact=False).first.click()
        mc = nueva.value; mc.wait_for_load_state("networkidle")

        mc.get_by_text("Emitidos", exact=False).first.click(); mc.wait_for_load_state("networkidle")
        mc.fill("#fechaEmision", f"{desde} - {hasta}"); mc.click("#buscarComprobantes")
        mc.wait_for_selector("table tbody tr")

        filas = mc.locator("table tbody tr"); n = filas.count()
        if n == 0:
            raise ValueError("No hay facturas emitidas en los últimos %d días" % dias)
        # fila con la fecha de emisión más reciente (en empate, la última del listado)
        mejor = max(range(n), key=lambda i: (_fecha(filas.nth(i).inner_text()), i))
        with mc.expect_download(timeout=30_000) as d:
            filas.nth(mejor).locator("[title*='Ver'], a:has-text('Ver'), button:has-text('Ver')").first.click()
        pdf = outdir / d.value.suggested_filename
        d.value.save_as(pdf)
        browser.close()
    return pdf


def enviar(pdf: Path, mail_to, nombre):
    msg = EmailMessage()
    msg["From"] = os.environ["SMTP_USER"]; msg["To"] = mail_to
    msg["Subject"] = "Factura PAMI - " + (nombre or "")
    msg.set_content(f"Hola {nombre or ''}, te adjunto tu última factura.")
    msg.add_attachment(pdf.read_bytes(), maintype="application", subtype="pdf", filename=pdf.name)
    with smtplib.SMTP(os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", 587))) as s:
        s.starttls(); s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"]); s.send_message(msg)


def procesar(cuit, clave, mail_to, nombre):
    tmp = Path(tempfile.mkdtemp(prefix="arca_"))
    try:
        enviar(descargar_ultima(cuit, clave, tmp), mail_to, nombre)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
