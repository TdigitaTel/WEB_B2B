"""Recuperación local del detalle de facturas de ARIAS NADELA.

La plantilla agrupa cada material debajo de una cabecera de albarán y pedido.
No usa OpenAI, no infiere pedidos a partir de referencias del proveedor y solo
emite líneas cuando encuentra evidencia textual completa de referencia,
descripción, cantidad y bloque de albarán.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from .identidad import compacto, sin_acentos


def es_arias_nadela(fila: dict, texto: str = "") -> bool:
    """Reconoce el proveedor por su razón social visible, nunca por el cliente."""
    proveedor = compacto(fila.get("emisor_nombre") or fila.get("proveedor") or "")
    texto_norm = compacto(texto)
    receptor = compacto(fila.get("destinatario_nif") or "")
    return (receptor == "B15794092" and
            ("ARIASNADELA" in proveedor or "ARIASNADELA" in texto_norm))


def _decimal_es(valor: str) -> Decimal | None:
    try:
        texto = str(valor).strip()
        if "," in texto:
            texto = texto.replace(".", "").replace(",", ".")
        return Decimal(texto)
    except (InvalidOperation, AttributeError):
        return None


def detalle_arias_nadela(texto: str, fila: dict | None = None) -> dict | None:
    """Extrae líneas y referencias de albarán/pedido por bloque.

    Ejemplo de bloque:
      Albarán: P / 62006695 (...) Pedido P / 6222558
      Nº PEDIDO FE/6.001.277
      A344V04000 descripción 2,00 70,80 37,00 89,21

    "Pedido P / ..." es la referencia de pedido del proveedor. El pedido BU
    asociado se toma únicamente de la etiqueta explícita "Nº PEDIDO".
    """
    if fila is not None and not es_arias_nadela(fila, texto):
        return None
    normal = sin_acentos(texto).upper()
    if "ARIAS NADELA" not in normal and "ARIASNADELA" not in compacto(texto):
        return None
    if not re.search(r"(?i)\bFACTURA\s+DE\s+VENTA\b", texto):
        return None

    lineas: list[dict] = []
    importes: list[Decimal] = []
    albaran_actual = ""
    pedido_bu_actual = ""
    pagina_actual = "1"

    # Código de artículo + descripción + cantidad + precio + dto + importe.
    fila_material = re.compile(
        r"^\s*(?P<ref>[A-Z0-9]{6,14})\s+"
        r"(?P<desc>.+?)\s+"
        r"(?P<qty>-?\d{1,7}(?:,\d{1,6})?)\s+"
        r"(?P<price>-?\d{1,9}(?:\.\d{3})*(?:,\d{2})?)\s+"
        r"(?P<discount>\d{1,3}(?:,\d{1,2})?)\s+"
        r"(?P<amount>-?\d{1,10}(?:\.\d{3})*(?:,\d{2})?)\s*$",
        re.I,
    )
    for raw in texto.splitlines():
        linea = " ".join(raw.replace("\u00a0", " ").split())
        if not linea:
            continue
        alb = re.search(
            r"(?i)\bALBAR[ÁA]N\s*:\s*P\s*/\s*(\d{6,12})\s*"
            r"\([^)]*\)\s*PEDIDO\s+(?:P\s*/\s*)?(\d{4,12}|0)\b", linea
        )
        if alb:
            albaran_actual = f"P / {alb.group(1)}"
            pedido_bu_actual = ""
            continue
        pedido = re.search(r"(?i)^N[º°.]?\s*PEDIDO\s+((?:FE|SD)\s*/\s*\d{1,3}\.\d{3}\.\d{3})\s*$", linea)
        if pedido and albaran_actual:
            pedido_bu_actual = re.sub(r"\s+", "", pedido.group(1).upper())
            continue
        m = fila_material.fullmatch(linea)
        if not m:
            continue
        if not albaran_actual:
            # Una fila que parece material pero carece de bloque no se asigna.
            if re.match(r"^[A-Z0-9]{6,14}\s+", linea, re.I):
                return None
            continue
        cantidad = _decimal_es(m.group("qty"))
        importe = _decimal_es(m.group("amount"))
        if cantidad is None or importe is None or not m.group("desc").strip():
            return None
        if cantidad == 0:
            return None
        lineas.append({
            "referencia_material": m.group("ref").upper(),
            "descripcion_material": m.group("desc").strip(),
            "cantidad": format(cantidad, "f"),
            "cantidad_original": m.group("qty"),
            "unidad": "",
            "pagina": pagina_actual,
            "referencia_albaran": albaran_actual,
            "pedido_cliente_linea": pedido_bu_actual,
        })
        importes.append(importe)

    if not lineas:
        return None

    # Si la cabecera ya tiene base imponible, se comprueba la suma. No se
    # fuerza la conciliación: una discrepancia deja el detalle para revisión.
    base = _decimal_es(str((fila or {}).get("base_imponible") or ""))
    suma = sum(importes, Decimal("0"))
    conciliada = base is not None and suma == base

    return {
        "tabla_completa": conciliada,
        "motivo": ("" if conciliada else
                   "Detalle ARIAS NADELA recuperado, pero falta confirmar la base imponible contra la suma de líneas."),
        "pedidos_cliente": [],
        "lineas": lineas,
    }
