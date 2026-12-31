"""Lee los datos de una factura electrónica desde su PDF. Número, importe, CAE y receptor salen del código QR
que ARCA obliga a imprimir (no de leer el texto); del texto solo se toma el período facturado."""
import base64, binascii, calendar, json, re
from datetime import date
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, unquote, urlparse

CUIT_PAMI = "30522763922"      # INSSJP (según el manual de facturación de PAMI para médicos de cabecera)
TIPOS = {1: "Factura A", 4: "Recibo A", 6: "Factura B", 9: "Recibo B", 11: "Factura C", 15: "Recibo C", 51: "Factura M"}
NOTAS_CREDITO = {3, 8, 13, 53}


def _datos_qr(texto):
    """'https://www.afip.gob.ar/fe/qr/?p=<base64>' → dict, o None si es otro QR."""
    p = (parse_qs(urlparse(texto).query).get("p") or [None])[0]
    if not p:
        return None
    p = unquote(p).replace(" ", "+").replace("-", "+").replace("_", "/")
    try:
        d = json.loads(base64.b64decode(p + "=" * (-len(p) % 4)))
    except (ValueError, binascii.Error):
        return None
    return d if isinstance(d, dict) and "nroCmp" in d else None


def periodo_facturado(texto):
    """'2026-11' si el comprobante factura un único mes; None si no lo dice o abarca varios."""
    fechas = lambda t: [date(int(a), int(m), int(d)) for d, m, a in re.findall(r"\b(\d{2})/(\d{2})/(20\d{2})\b", t)
                        if 1 <= int(m) <= 12 and 1 <= int(d) <= calendar.monthrange(int(a), int(m))[1]]
    m = re.search(r"Facturado\s+Desde:?\s*(\d{2}/\d{2}/\d{4})\s*Hasta:?\s*(\d{2}/\d{2}/\d{4})", texto, re.I)
    if m:
        fs = fechas(m[1] + " " + m[2])
        return f"{fs[0]:%Y-%m}" if len(fs) == 2 and (fs[0].year, fs[0].month) == (fs[1].year, fs[1].month) else None
    if not re.search(r"Facturado\s+Desde", texto, re.I):
        return None
    # el PDF puede traer las etiquetas y las fechas por separado: se busca un mes completo (día 1 y último día)
    fs = set(fechas(texto))
    meses = {f"{f:%Y-%m}" for f in fs if f.day == 1 and f.replace(day=calendar.monthrange(f.year, f.month)[1]) in fs}
    return meses.pop() if len(meses) == 1 else None


def leer(pdf: bytes):
    import pypdfium2 as pdfium, zxingcpp
    doc = pdfium.PdfDocument(pdf)
    try:
        pagina = doc[0]            # las otras hojas son el duplicado y el triplicado
        texto = pagina.get_textpage().get_text_bounded()
        qr = None
        for escala in (2, 3, 4):
            for c in zxingcpp.read_barcodes(pagina.render(scale=escala).to_pil()):
                qr = qr or _datos_qr(c.text)
            if qr: break
    finally:
        doc.close()
    if not qr:
        raise ValueError("No se pudo leer el código QR de la factura.")
    try:
        receptor = re.sub(r"\D", "", str(qr.get("nroDocRec") or ""))
        return {"tipo": int(qr["tipoCmp"]), "punto_venta": int(qr["ptoVta"]), "numero": int(qr["nroCmp"]),
                "fecha": date.fromisoformat(str(qr["fecha"])[:10]).isoformat(), "cae": str(int(qr["codAut"])),
                "importe": Decimal(str(qr["importe"])).quantize(Decimal("0.01")), "emisor": re.sub(r"\D", "", str(qr["cuit"])),
                "es_pami": receptor == CUIT_PAMI, "periodo": periodo_facturado(texto)}
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise ValueError("El código QR de la factura tiene datos incompletos.")
