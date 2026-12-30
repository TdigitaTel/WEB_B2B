"""Verifica el fin de las tablas de materiales a partir del texto PDF.

Recupera casos en los que la IA no confirmó la extracción completa.
Un espacio vacío es una señal de cierre, no una prueba por sí sola:
se recorren todas las páginas y todas las filas entre la cabecera y
el pie. Cada fila debe corresponder a una línea extraída, incluyendo
repeticiones. No se inventan materiales ni se cambia la equivalencia.
"""
from collections import defaultdict
from decimal import Decimal, InvalidOperation
import re

from .identidad import sin_acentos
from .lectura_pdf import pagina_texto
from .validacion import etiqueta_presente

VERSION_INTEGRIDAD = "2026-12-22-fin-tabla-v1"
ETIQUETA_REF = re.compile(r"\b(?:articulo|referencia|codigo|ref\.?)\b", re.I)
ETIQUETA_DESC = re.compile(r"\b(?:descripcion|concepto|designacion)\b", re.I)
ETIQUETA_CANTIDAD = re.compile(r"\b(?:cantidad|cant\.?|qty)\b", re.I)
ETIQUETA_SIGUIENTE = re.compile(r"\b(?:ud\.?|unidad(?:es)?|precio|dto\.?|desc\.?|iva|importe|total)\b", re.I)
PIE = re.compile(r"^\s*(?:base\s+imponible|b\.?\s*imponible|subtotal|total(?:\s+(?:factura|documento|neto|iva|a\s+pagar))?|resumen\s+(?:iva|impuestos)|cuota\s+iva)\b", re.I)
BLOQUE_ALBARAN = re.compile(r"^\s*(?:albaran|(?:ns\.?\s*)?alb\.)\s+\S.*\d", re.I)
AVISO_ILEGIBLE = re.compile(r"ilegible|cortad[ao]|truncad[ao]|(?:faltan?|sin)\s+(?:\w+\s+)?paginas?|ocult[ao]|recortad[ao]", re.I)


def columnas_materiales(linea):
    """Reconoce posiciones de artículo, descripción, cantidad y columna siguiente."""
    normal = sin_acentos(linea)
    ref = ETIQUETA_REF.search(normal)
    desc = ETIQUETA_DESC.search(normal)
    cantidad = ETIQUETA_CANTIDAD.search(normal)
    if not ref or not desc or not cantidad or not ref.start() < desc.start() < cantidad.start():
        return None
    siguiente = ETIQUETA_SIGUIENTE.search(normal, cantidad.end())
    # Necesitamos columnas diferenciadas; no aceptar una frase narrativa.
    if not re.search(r"\s{2,}", linea[ref.end():desc.start()]) or not re.search(r"\s{2,}", linea[desc.end():cantidad.start()]):
        return None
    return desc.start(), cantidad.start(), siguiente.start() if siguiente else None


def cantidad_en_fila(linea, columnas):
    """Lee la celda de cantidad, no cualquier cifra de la descripción o precio."""
    from .materiales import decimal_cantidad
    _, inicio, fin = columnas
    # Los encabezados pueden estar centrados; admitir pequeñas diferencias
    # de alineación sin absorber una columna adyacente.
    inicio = max(0, inicio - 2)
    if inicio > 0 and linea[inicio-1:inicio].isdigit() and linea[inicio:inicio+1].isdigit():
        return None
    if fin is not None and linea[fin-1:fin].isdigit() and linea[fin:fin+1].isdigit():
        return None
    celda = linea[inicio:fin].strip()
    return decimal_cantidad(celda)


def coincide_fila(linea, material, columnas):
    """Verifica referencia y cantidad en la MISMA fila física del PDF."""
    desc, _, _ = columnas
    ref = str(material.get("referencia_material") or "")
    identidad = (etiqueta_presente(ref, linea[:desc+2]) if ref else
                 etiqueta_presente(material.get("descripcion_material") or "", linea[:columnas[1]]))
    cantidad = cantidad_en_fila(linea, columnas)
    try:
        extraida = Decimal(str(material.get("cantidad") or ""))
    except (InvalidOperation, ValueError):
        return False
    return bool(identidad and cantidad is not None and extraida.is_finite() and cantidad == extraida)


def verificar_pagina(texto, esperadas):
    """Confirma filas consecutivas, huecos, repeticiones y cierre de página.

    Si hay otra fila tras un hueco, se sigue contando. No se acepta un
    texto desconocido dentro de tabla ni una segunda tabla no analizada.
    Exigimos pie de totales o espacio en blanco al final de las filas.
    """
    lineas = texto.splitlines()
    encabezados = [(i, c) for i, l in enumerate(lineas) if (c := columnas_materiales(l))]
    if len(encabezados) != 1 or not esperadas:
        return False
    inicio, columnas = encabezados[0]
    posicion, vacio, pie = 0, False, False
    for linea in lineas[inicio+1:]:
        if not linea.strip(" \t\r\f|_=-"):
            # Líneas dibujadas como guiones no son espacios en blanco.
            if not linea.strip():
                vacio = True
            continue
        normal = sin_acentos(linea)
        if pie:
            # A pesar del pie, una fila de artículo con cantidad podría
            # ser una continuación; no certificar en ese caso.
            izquierda = linea[:columnas[0]].strip()
            if izquierda and cantidad_en_fila(linea, columnas) is not None and not PIE.match(normal):
                return False
            continue
        if posicion < len(esperadas) and coincide_fila(linea, esperadas[posicion], columnas):
            posicion += 1
            vacio = False
            continue
        if PIE.match(normal):
            if posicion != len(esperadas):
                return False
            pie = True
            continue
        if BLOQUE_ALBARAN.match(normal) and cantidad_en_fila(linea, columnas) is None:
            continue
        # Una descripción envuelta se permite únicamente si forma parte
        # de la última descripción extraída, sin cifra en la celda cantidad.
        if posicion and not linea[:columnas[0]].strip() and cantidad_en_fila(linea, columnas) is None:
            fragmento = linea[columnas[0]:columnas[1]].strip()
            if fragmento and etiqueta_presente(fragmento, esperadas[posicion-1].get("descripcion_material") or ""):
                vacio = False
                continue
        return False
    return posicion == len(esperadas) and (pie or vacio)


def confirmar_integridad_local(resultado, texto):
    """Corrobora el final de tabla sin repetir la llamada IA.

    Las cantidades deben estar ya corroboradas. No se cambia el resultado
    si una página no tiene tabla reconocida, quedan líneas sin correspondencia
    o el análisis advertía páginas truncadas/ilegibles. El motivo original
    se conserva en caché como evidencia histórica.
    """
    resultado["version_integridad"] = VERSION_INTEGRIDAD
    if resultado.get("tabla_completa") is True or not resultado.get("lineas"):
        return False
    motivo = str(resultado.get("motivo_detalle") or "")
    if AVISO_ILEGIBLE.search(sin_acentos(motivo)):
        return False
    grupos = defaultdict(list)
    for linea in resultado["lineas"]:
        notas = str(linea.get("motivo_linea") or "")
        if (linea.get("estado_linea") != "Corroborada" and notas != "Descripción no corroborada") or not linea.get("cantidad"):
            return False
        grupos[str(linea.get("pagina") or "")].append(linea)
    paginas = re.findall(r"(?m)^--- PÁGINA (\d+) ---\s*$", texto) or ["1"]
    if set(paginas) != set(grupos):
        return False
    if not all(verificar_pagina(pagina_texto(texto, p), grupos[p]) for p in paginas):
        return False
    resultado["tabla_completa"] = True
    resultado["motivo_detalle_anterior"] = motivo
    resultado["motivo_detalle"] = ""
    resultado["origen_integridad_detalle"] = (
        f"Comprobación local: {len(resultado['lineas'])} línea(s) con referencia y cantidad, "
        f"{len(paginas)} página(s), final de tabla verificado")
    if all(l.get("estado_linea") == "Corroborada" for l in resultado["lineas"]):
        resultado["estado_detalle"] = "Detalle corroborado"
    return True
