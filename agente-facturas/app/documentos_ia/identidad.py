"""Identificación de las partes y del tipo de documento.

Normaliza NIF y nombres, verifica evidencias y diferencia emisor de
destinatario. Conserva el nombre original al usar el nombre oficial de BU.
"""

from __future__ import annotations

import re
import unicodedata

from .configuracion import NIF_PROPIO, NOMBRE_PROPIO, TIPOS


def compacto(valor: str | None) -> str:
    """Normaliza para comprobar evidencias: mayúsculas sin acentos ni signos."""
    valor = unicodedata.normalize("NFKD", valor or "")
    return "".join(c for c in valor.upper() if c.isalnum())


def normalizar_nif(valor: str | None) -> str:
    """Normaliza un identificador fiscal; elimina ES solo en NIF españoles."""
    nif = compacto(valor)
    if re.fullmatch(r"ES(?:[A-Z]\d{7}[A-Z0-9]|\d{8}[A-Z])", nif):
        nif = nif[2:]
    return nif


def evidencia_valida(fragmento: str | None, texto: str) -> bool:
    """Comprueba que una cita literal (sin espacios/signos) existe en el PDF.

    Esta verificación reduce invenciones, pero por sí sola no prueba el papel
    empresarial; se combina con distintos NIF y señales de emisor/receptor.
    """
    cita = compacto(fragmento)
    return len(cita) >= 5 and cita in compacto(texto)


def documento_tipo(datos: dict, texto: str) -> str:
    """Acepta un tipo si es reconocido, tiene evidencia y una etiqueta compatible.

    Si el modelo propone factura/albarán sin un título reconocible, no se
    fuerza la clasificación: puede requerir una regla específica de proveedor.
    """
    tipo = datos.get("tipo_documento", "desconocido")
    cita = datos.get("evidencia_tipo")
    if tipo not in TIPOS or not evidencia_valida(cita, texto):
        return "desconocido"
    etiqueta = compacto(cita)
    indicadores = {
        "factura": ("FACTURA", "INVOICE", "RECHNUNG"),
        "factura_rectificativa": ("RECTIFICATIVA", "ABONO", "CREDITNOTE"),
        "albaran": ("ALBARAN", "NOTADEENTREGA", "NOTAENTREGA", "DELIVERYNOTE", "LIEFERSCHEIN"),
        "factura_proforma": ("PROFORMA",),
        "pedido": ("PEDIDO", "ORDER"),
        "presupuesto": ("PRESUPUESTO", "OFERTA", "QUOTATION"),
    }
    if tipo in indicadores and not any(x in etiqueta for x in indicadores[tipo]):
        return "desconocido"
    if tipo == "factura" and "PROFORMA" in etiqueta:
        return "desconocido"
    return tipo


def validar_parte(datos: dict, texto: str, parte: str) -> dict:
    """Valida nombre, NIF y evidencia de un emisor o destinatario.

    Devuelve nombre y NIF respaldados por el texto, indicador de empresa
    propia y si el papel tiene evidencia. No asigna un NIF ausente.
    Rechaza citas que contengan claramente solo la etiqueta del otro papel.
    """
    nombre = str(datos.get(f"{parte}_nombre") or "").strip()
    nif = normalizar_nif(datos.get(f"{parte}_nif"))
    cita = datos.get(f"evidencia_{parte}")
    if not evidencia_valida(cita, texto):
        return {"nombre": "", "nif": "", "propio": False, "confirmado": False}
    cita_compacta = compacto(cita)
    # El nombre ha de ser literal, sin imponer formato de razón social.
    if not nombre or len(compacto(nombre)) < 3 or compacto(nombre) not in cita_compacta:
        nombre = ""
    if not nif or len(nif) < 5 or nif not in cita_compacta:
        nif = ""
    etiquetas_emisor = ("EMISOR", "PROVEEDOR", "EXPEDIDOR", "SUPPLIER", "SELLER")
    etiquetas_cliente = ("DESTINATARIO", "RECEPTOR", "CLIENTE", "BILLTO", "COMPRADOR")
    tiene_emisor = any(x in cita_compacta for x in etiquetas_emisor)
    tiene_cliente = any(x in cita_compacta for x in etiquetas_cliente)
    contradiccion = (parte == "emisor" and tiene_cliente and not tiene_emisor
                    or parte == "destinatario" and tiene_emisor and not tiene_cliente)
    if contradiccion:
        return {"nombre": "", "nif": "", "propio": False, "confirmado": False}
    propio = nif == NIF_PROPIO or (not nif and "BERMUDEZULLOA" in compacto(nombre))
    return {"nombre": nombre, "nif": nif, "propio": propio,
            "confirmado": bool(nombre or nif)}


def validar_parte_visual(datos: dict, texto: str, parte: str) -> dict:
    """Contrasta las evidencias de cada campo sin exigir que sean contiguas.

    La relación emisor/cliente procede de la interpretación del PDF visual.
    Nombre e identificación fiscal se verifican independientemente contra el
    texto extraído. Las etiquetas que contradigan el papel invalidan la parte.
    No se trata un número fiscal visible como prueba suficiente de su papel.
    """
    nombre = str(datos.get(f"{parte}_nombre") or "").strip()
    nif = normalizar_nif(datos.get(f"{parte}_nif"))
    fuente = compacto(texto)
    cita_nombre = compacto(datos.get(f"evidencia_{parte}_nombre"))
    cita_nif = compacto(datos.get(f"evidencia_{parte}_nif"))
    contexto = compacto(datos.get(f"evidencia_{parte}"))
    nombre_confirmado = bool(nombre and len(compacto(nombre)) >= 3
                             and compacto(nombre) in fuente and compacto(nombre) in cita_nombre)
    nif_confirmado = bool(nif and len(nif) >= 5 and nif in fuente and nif in cita_nif)
    emisor = any(x in contexto for x in ("EMISOR", "PROVEEDOR", "EXPEDIDOR", "SUPPLIER", "SELLER"))
    cliente = any(x in contexto for x in ("NIFDELCLIENTE", "CIFDELCLIENTE", "DESTINATARIO", "RECEPTOR", "BILLTO", "COMPRADOR"))
    if (parte == "emisor" and cliente and not emisor) or (parte == "destinatario" and emisor and not cliente):
        return {"nombre": "", "nif": "", "propio": False, "confirmado": False}
    nombre = nombre if nombre_confirmado else ""
    nif = nif if nif_confirmado else ""
    # No exige que el nombre y NIF de la misma parte estuvieran en una cita.
    propio = nif == NIF_PROPIO or (not nif and "BERMUDEZULLOA" in compacto(nombre))
    return {"nombre": nombre, "nif": nif, "propio": propio, "confirmado": bool(nombre or nif)}


def sin_acentos(texto: str) -> str:
    """Normaliza acentos sin unir líneas ni alterar las posiciones de columnas."""
    return "".join(c for c in unicodedata.normalize("NFD", texto)
                   if not unicodedata.combining(c))


def normalizar_nombre_empresa(fila: dict) -> None:
    """Usa el nombre corporativo conocido únicamente con el NIF propio.

    Guarda el nombre devuelto por la extracción antes de normalizarlo. No
    cambia el NIF, los roles, los nombres de terceros ni el estado de revisión.
    No se necesita una llamada a OpenAI ni modificar la caché original.
    """
    for parte in ("emisor", "destinatario"):
        campo = f"{parte}_nombre"
        original = f"{campo}_extraido"
        if not fila.get(original):
            fila[original] = fila.get(campo) or ""
        if normalizar_nif(fila.get(f"{parte}_nif")) == NIF_PROPIO:
            fila[campo] = NOMBRE_PROPIO
