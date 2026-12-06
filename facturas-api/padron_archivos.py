"""Arma el Excel (.xls) y el PDF del padrón a partir de las filas guardadas en la tabla `padrones`,
con el mismo formato que generan los botones de padron_pami.html. Se usa para los envíos en lote."""
from xml.sax.saxutils import escape

COLS = ["N° Beneficio", "Grado", "Apellido y Nombre", "Tipo Doc", "N° Documento", "Fecha Nacimiento", "Módulos"]


def _fila(f):
    return [str(f[i] if i < len(f) and f[i] is not None else "") for i in range(len(COLS))]


def excel(filas) -> bytes:
    """Hoja XML de Excel (abre con doble click en Excel), igual que exportToExcel() de la página."""
    todas = [COLS] + [_fila(f) for f in filas]
    anchos = [max(60, min(max(len(r[i]) for r in todas) * 7, 300)) for i in range(len(COLS))]
    cols = "".join('<Column ss:AutoFitWidth="1" ss:Width="%d"/>' % w for w in anchos)
    rows = "\n".join("<Row>" + "".join(
        '<Cell%s><Data ss:Type="String">%s</Data></Cell>' % (' ss:StyleID="hdr"' if ri == 0 else "", escape(c)) for c in r) + "</Row>"
        for ri, r in enumerate(todas))
    xml = ('<?xml version="1.0" encoding="UTF-8"?><?mso-application progid="Excel.Sheet"?>'
           '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">'
           '<Styles><Style ss:ID="hdr"><Font ss:Bold="1" ss:Color="#FFFFFF"/><Interior ss:Color="#003D94" ss:Pattern="Solid"/></Style></Styles>'
           '<Worksheet ss:Name="Padron"><Table>' + cols + rows + '</Table></Worksheet></Workbook>')
    return xml.encode("utf-8")


def _latin1(s):
    return str(s).encode("latin-1", "replace").decode("latin-1")   # las fuentes básicas del PDF solo traen latin-1


def pdf(filas, nombre_medico) -> bytes:
    """PDF horizontal A4 con la tabla del padrón (como el PDF del botón ✉ de la página)."""
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    class Doc(FPDF):
        def footer(self):
            self.set_y(-8); self.set_font("helvetica", size=7); self.set_text_color(150)
            self.cell(0, 4, "Página %d de {nb}" % self.page_no(), align="R")

    doc = Doc(orientation="L", unit="mm", format="A4")
    doc.set_margins(10, 10, 10); doc.set_auto_page_break(True, 12)
    doc.add_page()
    doc.set_fill_color(0, 61, 148); doc.rect(0, 0, 297, 18, "F")
    doc.set_text_color(255); doc.set_font("helvetica", "B", 11)
    doc.set_xy(14, 6); doc.cell(0, 6, _latin1("PAMI · Padrón · " + (nombre_medico or "")))
    doc.set_y(21); doc.set_text_color(0); doc.set_font("helvetica", size=8); doc.set_fill_color(240, 242, 245)
    with doc.table(col_widths=(34, 14, 80, 18, 32, 34, 18), line_height=5, text_align="LEFT",
                   headings_style=FontFace(emphasis="BOLD", color=255, fill_color=(0, 87, 168)),
                   cell_fill_color=(240, 242, 245), cell_fill_mode="ROWS", borders_layout="NONE") as t:
        for r in [COLS] + [_fila(f) for f in filas]:
            fila = t.row()
            for c in r:
                fila.cell(_latin1(c.strip()))
    return bytes(doc.output())
