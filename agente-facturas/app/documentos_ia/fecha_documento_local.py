"""Recuperación local de la fecha de emisión cuando falta en la caché.

Exige una etiqueta inequívoca de fecha de documento/factura/emisión en
la primera página, no la fecha de vencimiento, de pedido ni de albarán.
También contempla «Fecha» en la propia cabecera de la factura, próxima
a su número ya corroborado. No utiliza fecha del correo, del archivo
ni del procesamiento. Si hay candidatos distintos, conserva la revisión.
"""

import re
from .lectura_pdf import pagina_texto
from .identidad import compacto, normalizar_nif, sin_acentos
from .configuracion import NIF_PROPIO

MOTIVO_GENERICO = "Número o fecha sin evidencia"
MOTIVO_FECHA = "Fecha del documento no corroborada"
MOTIVO_NUMERO = "Número del documento no corroborado"

FECHA_LITERAL = r"(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-](?:\d{4}|\d{2}))(?!\d)"
ETIQUETA_EMISION = re.compile(
    r"(?<!\w)(?:fecha\s+(?:(?:de[l]?\s+)?(?:factura|emision|documento))|invoice\s+date)(?!\w)", re.I)
ETIQUETA_FECHA = re.compile(r"(?<!\w)fecha(?!\w)\s*:", re.I)
NO_EMISION = re.compile(r"vencimiento|albaran|pedido|entrega|pago|expedicion", re.I)


def precisar_incidencia_fecha(fila):
    """Especifica cuál de los dos campos está realmente sin confirmar."""
    motivo = str(fila.get("motivo") or "")
    if MOTIVO_GENERICO not in motivo:
        return
    faltan = []
    if not fila.get("numero_documento"):
        faltan.append(MOTIVO_NUMERO)
    if not fila.get("fecha_documento"):
        faltan.append(MOTIVO_FECHA)
    fila["motivo"] = "; ".join(n.strip() for n in motivo.replace(
        MOTIVO_GENERICO, "; ".join(faltan)).split(";") if n.strip())


def fecha_candidata(fila, literal):
    """Normaliza fecha impresa; el siglo de año abreviado exige propuesta coincidente."""
    from .validacion import fecha_normalizada
    fecha = fecha_normalizada(literal)
    if fecha:
        return fecha
    match = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{2})", literal)
    if match:
        for dato in str(fila.get("observacion_visual") or "").split(" | "):
            if dato.startswith("fecha_documento: "):
                propuesta = fecha_normalizada(dato.split(": ", 1)[1])
                if propuesta:
                    anio, mes, dia = propuesta.split("-")
                    if (int(dia), int(mes), anio[-2:]) == (int(match[1]), int(match[2]), match[3]):
                        return propuesta
    return ""


def fechas_etiquetadas(fila, lineas, patron, cerca_numero=False):
    """Busca un valor en la misma celda o una fila inferior de una sola columna."""
    fechas = set()
    for i, original in enumerate(lineas):
        linea = sin_acentos(original)
        if cerca_numero:
            # La etiqueta genérica «Fecha» sólo se admite dentro de la
            # cabecera inmediata al número de factura, sin otro contexto.
            numero = compacto(fila.get("numero_documento"))
            indices = [j for j in range(max(0, i-4), min(len(lineas), i+5))
                       if numero and numero in compacto(lineas[j])]
            if not indices:
                continue
            j = min(indices, key=lambda candidato: abs(candidato-i))
            cabecera = " ".join(lineas[max(0, j-1):j+2])
            contexto = " ".join(lineas[min(i, j):max(i, j)+1])
            if not re.search(r"factura", cabecera, re.I) or NO_EMISION.search(sin_acentos(contexto)):
                continue
        for etiqueta in patron.finditer(linea):
            cola = linea[etiqueta.end():].lstrip(" :\t|")
            dato = re.match(FECHA_LITERAL, cola)
            if not dato and not linea[:etiqueta.start()].strip(" \t|") and not cola:
                siguiente = next((l.strip(" \t|") for l in lineas[i+1:i+4]
                                  if l.strip(" \t|_=-")), "")
                dato = re.fullmatch(FECHA_LITERAL, siguiente)
            if dato:
                fecha = fecha_candidata(fila, dato.group())
                if fecha:
                    fechas.add(fecha)
    return fechas


def recuperar_fecha_emision(fila, texto):
    """Completa una fecha ausente si existe un único candidato bien asociado.

    No modifica los datos financieros ni elimina otras incidencias. Una
    cabecera incompleta pasa a clasificada únicamente cuando se recupera
    el dato que faltaba y el resto de datos ya estaban corroborados.
    """
    if (fila.get("fecha_documento") or not fila.get("numero_documento")
            or fila.get("clasificacion") != "factura_proveedor"
            or normalizar_nif(fila.get("destinatario_nif")) != NIF_PROPIO
            or not normalizar_nif(fila.get("emisor_nif"))):
        return False
    pagina = pagina_texto(texto, "1")
    if not pagina:
        return False
    lineas = pagina.splitlines()
    fechas = fechas_etiquetadas(fila, lineas, ETIQUETA_EMISION)
    if not fechas:
        fechas = fechas_etiquetadas(fila, lineas[:60], ETIQUETA_FECHA, cerca_numero=True)
    if len(fechas) != 1:
        return False
    fila["fecha_documento"] = next(iter(fechas))
    fila["origen_fecha_documento"] = "Fecha de emisión corroborada localmente en primera página"
    motivo = str(fila.get("motivo") or "").replace(MOTIVO_GENERICO, "").replace(MOTIVO_FECHA, "")
    fila["motivo"] = "; ".join(n.strip() for n in motivo.split(";") if n.strip())
    if fila.get("estado") in ("Pendiente", "Clasificado - revisar"):
        completa = (bool(fila.get("emisor_nombre") and fila.get("destinatario_nombre"))
                    and str(fila.get("validacion_importes") or "").startswith("Cuadra")
                    and not fila["motivo"])
        fila["estado"] = "Clasificado" if completa else "Clasificado - revisar"
    return True
