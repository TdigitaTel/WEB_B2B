"""Validación fiscal de albaranes valorados mediante lectura local.

Algunas facturas y albaranes imprimen los conceptos en una fila y todos los
importes en la siguiente. El OCR puede leer cada número, pero perder la
alineación de las columnas. Este módulo recupera base e IVA únicamente
cuando el resumen fiscal es reconocible y los valores impresos cuadran.

No asigna impuestos a albaranes sin precios. No utiliza OpenAI.
"""

import json
import re
import subprocess
from pathlib import Path
from .base_datos import ConexionDocumental, SQL_GUARDAR_ANALISIS
from decimal import Decimal, InvalidOperation

from .identidad import compacto
from .lectura_pdf import leer_pdf
from .validacion import PATRON_IMPORTE, decimal_impreso

VERSION_ALBARAN = "2026-12-21-albaran-fiscal-v1"


def buscar_importes_albaran(texto: str) -> dict:
    """Busca un resumen fiscal con base, cuota de IVA e importe total.

    Exige los tres encabezados en el orden de lectura, seguidos de una
    línea de importes. La última cifra es el total; la base y la cuota
    deben aparecer antes, formar una suma exacta y ser una solución única.
    No estima importes a partir del tipo impositivo ni usa datos de materiales.

    Devuelve un diccionario con tres importes decimales como texto, o un
    diccionario vacío si no hay evidencia suficiente o hay ambigüedad.
    """
    soluciones = set()
    lineas = texto.splitlines()
    for indice, encabezado in enumerate(lineas[:-1]):
        etiqueta = compacto(encabezado)
        base = re.search(r"(?:BASE|B)IMPONIBLE", etiqueta)
        cuota = re.search(r"(?:IMPORTEIVA|TOTALIVA|CUOTAIVA)", etiqueta)
        total = re.search(r"(?:IMPORTETOTAL|TOTALAPAGAR|TOTALALBARAN)", etiqueta)
        if not (base and cuota and total and base.end() <= cuota.start() < total.start()):
            continue

        # Se permite una línea vacía entre encabezado y valores, no saltar
        # a otra tabla ni a otra página del PDF.
        valores = next((l.strip() for l in lineas[indice + 1:indice + 4] if l.strip()), "")
        if not re.fullmatch(r"[\d\s.,+\-€%|]+", valores):
            continue
        importes = [
            decimal_impreso(m.group())
            for m in PATRON_IMPORTE.finditer(valores)
            if re.search(r"[.,]\d{2}$", m.group())
        ]
        if len(importes) < 3 or any(n is None for n in importes):
            continue
        importe_total = importes[-1]
        # Los gastos o recargos pueden ocupar otras columnas. Si dos parejas
        # distintas son compatibles, no es posible establecer la base.
        for posicion, posible_base in enumerate(importes[:-2]):
            for posible_iva in importes[posicion + 1:-1]:
                if posible_base + posible_iva == importe_total:
                    soluciones.add((posible_base, posible_iva, importe_total))

    if len(soluciones) != 1:
        return {}
    base, iva, total = soluciones.pop()
    return dict(base_imponible=format(base, ".2f"), iva=format(iva, ".2f"),
                importe_total=format(total, ".2f"))


def aplicar_importes_albaran(fila: dict, importes: dict) -> bool:
    """Completa importes ausentes sin contradecir los ya confirmados.

    Devuelve True si completó la tabla. Conserva los demás estados y
    motivos de revisión, ya que el importe correcto no verifica identidades
    ni las cantidades de los materiales.
    """
    if not importes:
        return False

    for campo, valor in importes.items():
        existente = fila.get(campo)
        if existente not in ("", None):
            try:
                if Decimal(str(existente)) != Decimal(valor):
                    return False
            except InvalidOperation:
                return False
    fila.update(importes)
    fila["validacion_importes"] = "Cuadra (albarán valorado)"
    fila["origen_base_imponible"] = "Resumen fiscal impreso; base + IVA = total"
    return True


def completar_albaran_valorado(fila: dict, archivo: Path, db: ConexionDocumental,
                              modelo: str, ocr_total: bool) -> None:
    """Recupera importes en albaranes clasificados con algún importe ausente.

    Usa el mismo hash y la misma base PostgreSQL del piloto, con una versión
    propia. El resultado de OCR se reutiliza sin cambiar las extracciones IA.
    Un fallo de lectura nunca elimina los datos que ya estaban confirmados.
    """
    if fila.get("tipo_documento") != "albaran" or fila.get("clasificacion") not in (
            "albaran_propio", "albaran_proveedor"):
        return
    campos = ("base_imponible", "iva", "importe_total")
    if all(fila.get(campo) not in ("", None) for campo in campos):
        return
    if fila.get("importe_total") not in ("", None):
        fila["validacion_importes"] = "Albarán con importe; base/IVA no corroborados"

    clave = (fila["sha256"], modelo, VERSION_ALBARAN + ("-ocr" if ocr_total else ""))
    consulta = "SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?"
    guardado = db.execute(consulta, clave).fetchone()
    if guardado:
        importes = json.loads(guardado[0])
    else:
        try:
            texto, _ = leer_pdf(archivo, ocr_total=ocr_total)
        except (ValueError, OSError, subprocess.SubprocessError):
            return
        importes = buscar_importes_albaran(texto)
        db.execute(SQL_GUARDAR_ANALISIS,
                   (*clave, json.dumps(importes), "{}"))
        db.commit()

    aplicar_importes_albaran(fila, importes)
