"""Consolida la razón social por NIF antes de almacenar cada ronda.

La identidad de un proveedor es el NIF corroborado, no una coincidencia
de nombres. Se prefiere siempre un nombre ya corroborado o corregido por
el usuario para ese mismo NIF. Si solo hay propuestas visuales, se puede
adoptar el nombre cuando coincida en al menos dos facturas/albaranes con
números distintos y no exista ninguna propuesta contradictoria.

Se registra de dónde procede el nombre y se elimina exclusivamente la
incidencia de nombre del proveedor. Los datos originales y cualquier
problema de fecha, pedido, importes o materiales permanecen intactos.
"""
from collections import defaultdict
from datetime import date
import re

from .configuracion import NIF_PROPIO
from .identidad import compacto, normalizar_nif

MOTIVO_NOMBRE = "Nombre del proveedor no corroborado; se agrupa por NIF"
TIPOS_PROVEEDOR = {"factura_proveedor", "albaran_proveedor"}


def nombre_visual(fila):
    """Recupera el nombre candidato que ya leyó la IA, sin inventar uno."""
    for campo in str(fila.get("observacion_visual") or "").split(" | "):
        if campo.startswith("emisor_nombre: "):
            nombre = campo.removeprefix("emisor_nombre: ").strip()
            if (3 <= len(compacto(nombre)) <= 250 and compacto(nombre) != normalizar_nif(fila.get("emisor_nif"))
                    and "BERMUDEZULLOA" not in compacto(nombre)):
                return nombre
    return ""


def nif_proveedor(fila):
    """Solo agrupa identidades fiscales de proveedores corroboradas en el PDF.

    Una propuesta visual de NIF rechazada no basta. Tampoco una fila de
    BU, una dirección no confirmada o una extracción fallida.
    """
    nif = normalizar_nif(fila.get("emisor_nif"))
    if (fila.get("estado") == "Duplicado contenido"
            or fila.get("clasificacion") not in TIPOS_PROVEEDOR
            or normalizar_nif(fila.get("destinatario_nif")) != NIF_PROPIO
            or nif == NIF_PROPIO
            or not re.fullmatch(r"[A-Z]\d{7}[A-Z0-9]|\d{8}[A-Z]", nif)
            or str(fila.get("origen_analisis") or "").startswith(("Error API", "Sin análisis"))):
        return ""
    return nif


def identidad_independiente(fila):
    """Dos archivos del mismo número de factura no son dos corroboraciones."""
    tipo = fila.get("tipo_documento")
    numero = str(fila.get("numero_documento") or "").strip().upper()
    if not tipo or not numero:
        return None
    try:
        date.fromisoformat(str(fila.get("fecha_documento") or ""))
    except ValueError:
        return None
    return tipo, numero


def sin_incidencia_nombre(fila):
    """Quita únicamente el aviso que queda resuelto por el nombre consolidado."""
    motivo = str(fila.get("motivo") or "").replace(MOTIVO_NOMBRE, "")
    fila["motivo"] = "; ".join(n.strip() for n in motivo.split(";") if n.strip())
    if (fila.get("estado") == "Clasificado - revisar" and not fila["motivo"]
            and identidad_independiente(fila)
            and fila.get("destinatario_nombre")
            and (fila.get("clasificacion") == "albaran_proveedor"
                 or str(fila.get("validacion_importes") or "").startswith("Cuadra"))):
        fila["estado"] = "Clasificado"


def consolidar_nombres(filas):
    """Enriquece las filas por NIF, antes de duplicados, exportación y publicación.

    Un nombre verificado prevalece sobre propuestas; nunca se reemplaza un
    nombre ya verificado. La concordancia visual requiere documentos
    independientes, y se conserva la procedencia en un campo separado.
    """
    grupos = defaultdict(list)
    for fila in filas:
        nif = nif_proveedor(fila)
        if nif:
            grupos[nif].append(fila)
    for nif, miembros in grupos.items():
        verificados, propuestas = {}, defaultdict(list)
        for fila in miembros:
            nombre = str(fila.get("emisor_nombre") or "").strip()
            if nombre and compacto(nombre) != nif and "BERMUDEZULLOA" not in compacto(nombre):
                verificados.setdefault(compacto(nombre), nombre)
            elif candidato := nombre_visual(fila):
                propuestas[compacto(candidato)].append((fila, candidato))
        if len(verificados) == 1:
            clave, nombre = next(iter(verificados.items()))
            origen = "Nombre corroborado en otro documento del mismo NIF"
        elif not verificados and len(propuestas) == 1:
            clave, candidatos = next(iter(propuestas.items()))
            distintos = {identidad_independiente(fila) for fila, _ in candidatos}
            distintos.discard(None)
            if len(distintos) < 2:
                continue
            nombre = candidatos[0][1]
            origen = f"Concordancia visual en {len(distintos)} documentos del mismo NIF"
        else:
            # Una discrepancia real de nombres requiere revisión, no mayoría.
            continue
        for fila in miembros:
            if fila.get("emisor_nombre"):
                continue
            candidato = nombre_visual(fila)
            if candidato and compacto(candidato) != clave:
                continue
            # Para una concordancia visual, no se asigna a un documento que
            # no tiene al menos su propio candidato coincidente.
            if not candidato and not verificados:
                continue
            fila["emisor_nombre"] = nombre
            fila["proveedor"] = nombre
            fila["cif_proveedor"] = nif
            fila["origen_nombre_proveedor"] = origen
            sin_incidencia_nombre(fila)
    return filas
