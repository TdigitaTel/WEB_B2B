"""Recupera conceptos de minutas registrales a partir del OCR local.

Es una propuesta para revisión humana: no usa aranceles como códigos de
artículo ni deduce cantidades cuando el OCR no las lee con claridad.
"""
import re
from .identidad import compacto, sin_acentos


def es_registro(fila):
    return (fila.get('clasificacion') == 'factura_proveedor'
            and compacto(fila.get('emisor_nif') or '').removeprefix('ES') == 'E75660944')


def leer(texto, fila):
    if not es_registro(fila):
        return None
    paginas = re.split(r'(?m)^--- PÁGINA (\d+) ---\s*$', texto)
    paginas = list(zip(paginas[1::2], paginas[2::2])) if len(paginas)>1 else [('1',texto)]
    resultados = []
    encabezados = 0
    patron = re.compile(r'^\s*[0oO\d]+\s+[A-Za-z0-9]{1,6}\s+(.+?)\s+([A-Za-z0-9]+(?:[.,]\d+)?)\s+[-\d.,]+\s*€\s+[-\d.,]+\s*€(?:\s*\(\*\))?\s*$')
    for pagina, contenido in paginas:
        tabla = False
        for original in contenido.splitlines():
            linea = ' '.join(original.split())
            normal = sin_acentos(linea).upper()
            if all(palabra in normal for palabra in ('ARANCEL','DESCRIPCION','CANTIDAD','HONORARIOS','TOTAL')):
                tabla = True
                encabezados += 1
                continue
            if not tabla or not linea:
                continue
            if normal.startswith(('(*)','IMPORTE BASE','TOTAL FACTURA','IVA ', 'IRPF ')):
                break
            m = patron.match(linea)
            if m:
                descripcion, cantidad = m.groups()
                clara = bool(re.fullmatch(r'\d+(?:[.,]\d+)?', cantidad))
                resultados.append({'referencia_material':'', 'descripcion_material':descripcion,
                    'cantidad':cantidad.replace(',', '.') if clara else '',
                    'cantidad_original':cantidad, 'unidad':'', 'pagina':pagina,
                    'referencia_albaran':'', 'pedido_cliente_linea':''})
            elif resultados and not re.search(r'\d|€', linea) and len(linea)<80:
                resultados[-1]['descripcion_material'] += ' ' + linea
    if encabezados != 1 or len(resultados) < 2:
        return None
    return {'lineas':resultados, 'tabla_completa':False, 'pedidos_cliente':[],
            'motivo':'Conceptos recuperados mediante OCR; comprobar las líneas y sus cantidades con el PDF.',
            'revision_ocr':True}
