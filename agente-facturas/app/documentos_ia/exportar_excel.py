"""Generación del archivo Excel.

Crea hojas de documentos y materiales únicos, y auditoría de versiones si existen. Guarda números y fechas como
celdas tipadas, con filtros y cabecera fija. No necesita instalar Excel
ni bibliotecas adicionales dentro del contenedor.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from datetime import datetime
import html
import re


# Exportación Excel Open XML sin dependencias externas: las tres piezas
# (libro, estilos y hojas) se escriben directamente con zipfile.
COLUMNAS_EXCEL_CABECERA = [
    ("numero_documento", "N.º documento", 23, "texto"),
    ("clasificacion", "Clasificación", 24, "texto"),
    ("fecha_documento", "Fecha", 14, "fecha"),
    ("origen_fecha_documento", "Origen fecha", 48, "texto"),
    ("fecha_procesamiento", "Procesado (zona ISO)", 29, "texto"),
    ("fecha_revision_manual", "Revisión manual", 29, "texto"),
    ("emisor_nombre", "Emisor", 38, "texto"),
    ("emisor_nif", "NIF emisor", 16, "texto"),
    ("destinatario_nombre", "Destinatario", 38, "texto"),
    ("destinatario_nif", "NIF destinatario", 16, "texto"),
    ("origen_nif_destinatario", "Origen NIF destinatario", 65, "texto"),
    ("pedido_bermudez_impreso", "Pedido BU impreso", 27, "texto"),
    ("pedidos_bermudez_candidatos", "Pedidos candidatos EXIT", 28, "texto"),
    ("estado_pedidos_bermudez", "Estado pedido", 43, "texto"),
    ("base_imponible", "Base imponible", 17, "importe"),
    ("iva", "IVA", 15, "importe"),
    ("importe_total", "Total", 17, "importe"),
    ("moneda", "Moneda", 12, "texto"),
    ("estado", "Estado cabecera", 24, "texto"),
    ("validacion_importes", "Validación importes", 36, "texto"),
    ("estado_detalle", "Estado materiales", 34, "texto"),
    ("origen_integridad_detalle", "Origen validación tabla", 65, "texto"),
    ("cantidad_lineas", "N.º líneas", 14, "entero"),
    ("lineas_por_revisar", "Líneas por revisar", 19, "entero"),
    ("motivo", "Motivo revisión", 45, "texto"),
    ("campos_revisados_manualmente", "Campos revisados manualmente", 45, "texto"),
    ("emisor_nombre_extraido", "Emisor leído", 36, "texto"),
    ("origen_nombre_proveedor", "Origen del nombre", 48, "texto"),
    ("origen_nif_emisor", "Origen del NIF emisor", 52, "texto"),
    ("destinatario_nombre_extraido", "Destinatario leído", 36, "texto"),
    ("buzones_documento", "Buzones de origen", 58, "texto"),
    ("archivo_original", "Archivo original", 38, "texto"),
    ("sharepoint_url", "PDF en SharePoint", 58, "texto"),
    ("estado_sharepoint", "Carpeta SharePoint", 30, "texto"),
    ("estado_versiones", "Versiones PDF", 32, "texto"),
    ("otros_pdf", "Enlaces de otros PDF", 60, "texto"),
    ("ruta_destino", "Ruta PDF", 48, "texto"),
    ("sha256", "SHA-256", 34, "texto"),
]


COLUMNAS_EXCEL_MATERIALES = [
    ("numero_documento", "N.º documento", 23, "texto"),
    ("fecha_documento", "Fecha", 14, "fecha"),
    ("emisor_nombre", "Emisor", 38, "texto"),
    ("emisor_nif", "NIF emisor", 16, "texto"),
    ("destinatario_nombre", "Destinatario", 38, "texto"),
    ("clasificacion", "Clasificación", 24, "texto"),
    ("posicion", "Línea", 10, "entero"),
    ("referencia_material", "Referencia material", 23, "texto"),
    ("descripcion_material", "Descripción", 54, "texto"),
    ("cantidad", "Cantidad corroborada", 23, "cantidad"),
    ("unidad", "Unidad", 12, "texto"),
    ("cantidad_propuesta", "Cantidad IA", 18, "cantidad"),
    ("cantidad_original", "Cantidad impresa", 19, "texto"),
    ("pagina", "Página PDF", 12, "entero"),
    ("referencia_albaran", "Albarán asociado", 24, "texto"),
    ("pedido_cliente_linea", "Pedido asociado a línea", 26, "texto"),
    ("pedido_bermudez_impreso", "Pedido BU impreso", 27, "texto"),
    ("pedidos_bermudez_candidatos", "Pedidos candidatos EXIT", 28, "texto"),
    ("estado_linea", "Estado línea", 18, "texto"),
    ("motivo_linea", "Motivo revisión", 48, "texto"),
    ("fecha_revision_manual_linea", "Revisión manual", 29, "texto"),
    ("campos_revisados_manualmente_linea", "Campos revisados manualmente", 45, "texto"),
    ("archivo_original", "Archivo original", 34, "texto"),
    ("sha256", "SHA-256", 34, "texto"),
]


XML_DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'


NS_XLSX = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def columna_excel(indice: int) -> str:
    """Convierte una posición empezando en 1 a la letra Excel (A, AA...)."""
    letras = ""
    while indice:
        indice, resto = divmod(indice - 1, 26)
        letras = chr(65 + resto) + letras
    return letras


def texto_xml_excel(valor: object) -> str:
    """Escapa valores de terceros y elimina caracteres inválidos en XML 1.0."""
    texto = str(valor if valor is not None else "")
    texto = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "", texto)
    return html.escape(texto[:32767], quote=True)


def celda_excel(ref: str, valor: object, tipo: str, cabecera: bool = False) -> str:
    """Emite celdas tipadas: referencias como texto, cantidades como números.

    Las cadenas se almacenan como inlineStr, nunca como fórmulas. Se preservan
    ceros iniciales y los importes vacíos se distinguen de los importes cero.
    Las cifras que excedan la precisión segura de Excel quedan como texto.
    """
    if valor is None or valor == "":
        return f'<c r="{ref}"/>'
    if tipo == "fecha" and not cabecera:
        try:
            fecha = datetime.strptime(str(valor), "%Y-%m-%d").date()
            if fecha.year >= 1901:
                dias = (fecha - datetime(1899, 12, 30).date()).days
                return f'<c r="{ref}" s="4" t="n"><v>{dias}</v></c>'
        except ValueError:
            pass
    if tipo in ("entero", "importe", "cantidad") and not cabecera:
        s = str(valor)
        if re.fullmatch(r"-?\d+(?:\.\d+)?", s):
            d = Decimal(s)
            if d.is_finite() and len(d.normalize().as_tuple().digits) <= 15:
                estilo = {"entero": 0, "importe": 2, "cantidad": 3}[tipo]
                return f'<c r="{ref}" s="{estilo}" t="n"><v>{format(d, "f")}</v></c>'
    estilo = 1 if cabecera else 0
    return f'<c r="{ref}" s="{estilo}" t="inlineStr"><is><t xml:space="preserve">{texto_xml_excel(valor)}</t></is></c>'


def construir_hoja_excel(columnas: list[tuple], filas: list[dict]) -> str:
    """Genera una tabla de datos Excel con filtros, paneo fijo y anchos útiles."""
    ultima = columna_excel(len(columnas))
    limite = len(filas) + 1
    if limite > 1048576:
        raise ValueError("Demasiadas líneas para una hoja Excel")
    cols = "".join(f'<col min="{i}" max="{i}" width="{ancho}" customWidth="1"/>'
                   for i, (_, _, ancho, _) in enumerate(columnas, 1))
    encabezado = "".join(celda_excel(f"{columna_excel(i)}1", etiqueta, "texto", True)
                          for i, (_, etiqueta, _, _) in enumerate(columnas, 1))
    cuerpo = [f'<row r="1" ht="22" customHeight="1">{encabezado}</row>']
    for n, fila in enumerate(filas, 2):
        celdas = "".join(celda_excel(f"{columna_excel(i)}{n}", fila.get(clave), tipo)
                         for i, (clave, _, _, tipo) in enumerate(columnas, 1))
        cuerpo.append(f'<row r="{n}">{celdas}</row>')
    return (XML_DECL + f'<worksheet xmlns="{NS_XLSX}"><dimension ref="A1:{ultima}{limite}"/>'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
            '<selection pane="bottomLeft" activeCell="A2" sqref="A2"/></sheetView></sheetViews>'
            '<sheetFormatPr defaultRowHeight="15"/><cols>' + cols + '</cols><sheetData>'
            + "".join(cuerpo) + f'</sheetData><autoFilter ref="A1:{ultima}{limite}"/></worksheet>')


def exportar_excel(salida: Path, filas: list[dict]) -> Path:
    """Exporta un único XLSX con cabeceras y materiales de la ejecución.

    Cabeceras y Materiales contienen una sola identidad comercial. Las
    versiones adicionales se exportan solo en hojas de auditoría, separadas
    de los datos principales, con el SHA de la factura representativa. El
    workbook no incluye macros, conexiones externas ni credenciales.
    """
    from zipfile import ZipFile, ZIP_DEFLATED
    from .procedencia import documentos_unicos
    versiones = [f for f in filas if f.get("sha256_documento_principal")
                 and f.get("estado") != "Duplicado contenido"]
    filas = [dict(f, otros_pdf=" | ".join(p["sharepoint_url"] for p in f.get("versiones_pdf", [])
                                          if p.get("sharepoint_url") and p.get("sha256") != f.get("sha256")))
             for f in documentos_unicos(filas)]
    materiales = [{**{c: v for c, v in fila.items() if c != "lineas_materiales"}, **linea}
                  for fila in filas for linea in fila.get("lineas_materiales", [])]
    hojas = [("Cabeceras", COLUMNAS_EXCEL_CABECERA, filas),
             ("Materiales", COLUMNAS_EXCEL_MATERIALES, materiales)]
    if versiones:
        campos_version = [("sha256_documento_principal", "SHA factura principal", 34, "texto"),
                          ("motivo_versiones", "Motivo comparación", 52, "texto")]
        lineas_version = [{**{c: v for c, v in fila.items() if c != "lineas_materiales"}, **linea}
                          for fila in versiones for linea in fila.get("lineas_materiales", [])]
        hojas.extend([("Auditoria PDF", COLUMNAS_EXCEL_CABECERA + campos_version, versiones),
                      ("Auditoria materiales", COLUMNAS_EXCEL_MATERIALES + campos_version, lineas_version)])
    tipos = (XML_DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
             '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
             + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
                       for i in range(1, len(hojas)+1)) + '</Types>')
    ns_rels = "http://schemas.openxmlformats.org/package/2006/relationships"
    ns_docs = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    raiz_rels = (XML_DECL + f'<Relationships xmlns="{ns_rels}"><Relationship Id="rId1" Type="{ns_docs}/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    workbook = (XML_DECL + f'<workbook xmlns="{NS_XLSX}" xmlns:r="{ns_docs}"><bookViews><workbookView activeTab="0"/></bookViews><sheets>'
                + "".join(f'<sheet name="{nombre}" sheetId="{i}" r:id="rId{i}"/>' for i, (nombre, _, _) in enumerate(hojas, 1))
                + '</sheets><calcPr calcMode="auto"/></workbook>')
    libro_rels = (XML_DECL + f'<Relationships xmlns="{ns_rels}">'
                  + "".join(f'<Relationship Id="rId{i}" Type="{ns_docs}/worksheet" Target="worksheets/sheet{i}.xml"/>'
                            for i in range(1, len(hojas)+1))
                  + f'<Relationship Id="rId{len(hojas)+1}" Type="{ns_docs}/styles" Target="styles.xml"/></Relationships>')
    estilos = XML_DECL + f'''<styleSheet xmlns="{NS_XLSX}">
    <numFmts count="3"><numFmt numFmtId="164" formatCode="#,##0.00"/><numFmt numFmtId="165" formatCode="0.######"/><numFmt numFmtId="166" formatCode="dd/mm/yyyy"/></numFmts>
    <fonts count="2"><font><sz val="10"/><name val="Helvetica Neue"/></font><font><b/><sz val="10"/><name val="Helvetica Neue"/><color rgb="FFFFFFFF"/></font></fonts>
    <fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF16334C"/><bgColor indexed="64"/></patternFill></fill></fills>
    <borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>
    <cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>
    <cellXfs count="5">
    <xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment vertical="center"/></xf>
    <xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyFont="1" applyFill="1" applyAlignment="1"><alignment vertical="center"/></xf>
    <xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
    <xf numFmtId="165" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
    <xf numFmtId="166" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/>
    </cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>
    </styleSheet>'''
    destino = salida / "registro_documentos.xlsx"
    temporal = destino.with_suffix(".tmp")
    with ZipFile(temporal, "w", ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", tipos)
        z.writestr("_rels/.rels", raiz_rels)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", libro_rels)
        z.writestr("xl/styles.xml", estilos)
        for i, (_, columnas, registros) in enumerate(hojas, 1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", construir_hoja_excel(columnas, registros))
    temporal.replace(destino)
    return destino
