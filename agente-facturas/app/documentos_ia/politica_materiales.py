"""Reglas de validación práctica para las líneas de materiales.

La referencia de material y su cantidad son los campos necesarios para
conciliar compras en EXIT. Una descripción extensa puede variar por
saltos de línea, OCR o formato sin representar un artículo distinto.
Si la ÚNICA advertencia es una descripción no corroborada y el código
y la cantidad sí fueron corroborados, no bloqueamos el documento.
No se confirma la descripción literalmente ni se altera la extracción
original; el aviso queda disponible en el detalle. Cualquier otra duda
(cantidad, referencia, unidad, pedido, tabla incompleta) se mantiene.
"""

from decimal import Decimal, InvalidOperation


def validar_descripciones(fila):
    """Aplica la política a una copia con todas las revisiones humanas."""
    lineas = fila.get("lineas_materiales") or []
    cambios = False
    for linea in lineas:
        if (linea.get("estado_linea") != "Revisar"
                or linea.get("motivo_linea") != "Descripción no corroborada"
                or not linea.get("referencia_material")):
            continue
        try:
            cantidad = Decimal(str(linea.get("cantidad") or ""))
        except InvalidOperation:
            continue
        if not cantidad.is_finite():
            continue
        linea["aviso_linea"] = "Referencia y cantidad corroboradas; descripción no verificada literalmente."
        linea["motivo_linea"] = ""
        linea["estado_linea"] = "Corroborada"
        cambios = True
    if not cambios:
        return
    fila["lineas_por_revisar"] = sum(l.get("estado_linea") == "Revisar" for l in lineas)
    if (fila.get("estado_detalle") == "Revisar detalle"
            and fila.get("tabla_completa_detalle") is True
            and all(l.get("estado_linea") == "Corroborada" for l in lineas)
            and not fila.get("motivo_detalle")):
        fila["estado_detalle"] = "Detalle corroborado"
