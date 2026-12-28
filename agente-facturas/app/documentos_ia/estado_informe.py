"""Estado único y motivos de atención para la presentación del informe.

La cabecera y el detalle se guardan por separado en el análisis documental.
Esta función los reúne en un estado visible coherente, sin modificar los
datos almacenados, la clasificación original ni los archivos de exportación.
"""

from .filtros_informe import categoria_visibilidad


INCIDENCIA = "Incidencia"

# Las claves técnicas de PostgreSQL y del inventario permanecen estables.
# En la interfaz se muestran los mismos nombres que en SharePoint.
ETIQUETAS_ESTADO = {
    "Clasificado": "Procesadas",
    INCIDENCIA: "Pendientes Revision",
    "No identificada": "No identificadas",
    "Duplicado": "Duplicadas",
}


def etiqueta_estado(estado):
    return ETIQUETAS_ESTADO.get(estado, estado)


def estado_operativo(estado):
    """Unifica la atención documental sin modificar los estados de extracción."""
    return INCIDENCIA if estado in ("Revisar", "Pendiente", "Clasificado - revisar") else estado


def incidencias_lineas(fila, limite=3):
    """Identifica las líneas concretas y el dato que la validación no confirmó.

    No inventa una discrepancia con el PDF: si la razón es falta de evidencia,
    se conserva esa razón y se muestra la referencia extraída. El detalle
    inline conserva la lista completa, aunque el resumen se limite a tres.
    """
    pendientes = [(i, l) for i, l in enumerate(fila.get("lineas_materiales") or [], 1)
                  if l.get("estado_linea") == "Revisar"]
    notas = []
    for i, linea in pendientes[:limite]:
        pagina = f", pág. {linea['pagina']}" if linea.get("pagina") else ""
        referencia = linea.get("referencia_material") or linea.get("descripcion_material") or "sin referencia"
        motivo = linea.get("motivo_linea") or "validación de línea sin confirmar"
        notas.append(f"Línea {linea.get('posicion') or i} ({referencia}{pagina}): {motivo}")
    if len(pendientes) > limite:
        notas.append(f"{len(pendientes)-limite} línea(s) más; desplegar detalle")
    return notas


def estado_documento_informe(fila: dict) -> tuple[str, str]:
    """Devuelve el estado de presentación y el motivo de atención.

    Prioriza un procesamiento pendiente frente a una revisión parcial.
    Un detalle que requiere revisión nunca aparece como Clasificado sin
    advertencias, aunque la cabecera haya superado sus validaciones.
    El mismo resultado alimenta el contador, la lista de incidencias,
    el estado de la tabla y los filtros.
    """
    estado = str(fila.get("estado") or "Pendiente")
    estado_detalle = str(fila.get("estado_detalle") or "")
    motivo = str(fila.get("motivo") or "").strip()
    motivo_detalle = str(fila.get("motivo_detalle") or "").strip()
    validacion = str(fila.get("validacion_importes") or "").strip()
    lineas = fila.get("lineas_materiales") or []
    pendientes = [l for l in lineas if l.get("estado_linea") == "Revisar"]
    estado_pedido = str(fila.get("estado_pedidos_bermudez") or "")
    pedido_no_comprobado = estado_pedido.startswith(("Pedido no comprobado", "Pedido localizado; revisar identidad"))

    if estado in ("Duplicado contenido", "Duplicado equivalente"):
        return "Duplicado", ""

    from .control_detalle import problema
    falta = problema(fila)
    motivos = [falta] if falta else []
    estado_versiones = fila.get("estado_versiones")
    revisar_versiones = estado_versiones in ("Versiones con diferencias", "Equivalencia por comprobar")
    if revisar_versiones:
        motivos.append(estado_versiones + ": " + str(fila.get("motivo_versiones") or "Comparar los PDF"))
    categoria = categoria_visibilidad(fila)
    if categoria == "pendiente":
        resultado = "Pendiente"
        if motivo:
            motivos.append(motivo)
        if estado_detalle.startswith(("Error ", "Detalle pendiente:")):
            motivos.append(estado_detalle)
        if motivo_detalle:
            motivos.append(motivo_detalle)
        if not motivos:
            motivos.append("Procesamiento incompleto o documento sin identificar")
    elif (falta or estado == "Clasificado - revisar" or estado_detalle in ("Revisar detalle", "Detalle no analizado")
          or pendientes or pedido_no_comprobado or revisar_versiones):
        resultado = "Revisar"
        if estado == "Clasificado - revisar":
            motivos.append(motivo or validacion or "Cabecera por verificar")
        if pedido_no_comprobado:
            motivos.append(estado_pedido)
        if estado_detalle == "Detalle no analizado":
            motivos.append("Falta extraer el detalle de materiales")
        if estado_detalle == "Revisar detalle" or pendientes:
            if pendientes:
                cantidad = len(pendientes)
                etiqueta = "1 línea por verificar" if cantidad == 1 else f"{cantidad} líneas por verificar"
                motivos.append(etiqueta + ": " + "; ".join(incidencias_lineas(fila)))
            elif fila.get("tabla_completa_detalle") is not True:
                motivos.append("No se ha podido confirmar que se hayan extraído todas las líneas de materiales")
            else:
                motivos.append("Validación del detalle pendiente; consultar las líneas extraídas")
            if motivo_detalle:
                motivos.append(motivo_detalle)
    else:
        return "Clasificado", ""

    # Eliminar motivos idénticos sin alterar el orden de importancia.
    return resultado, " · ".join(dict.fromkeys(motivos))
