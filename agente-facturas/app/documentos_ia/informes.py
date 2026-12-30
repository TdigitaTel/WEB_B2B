"""Generación del informe HTML de cada procesamiento.

Muestra resultados, importes, incidencias, pedidos BU, consumo y materiales.
El detalle se despliega debajo de su cabecera en la misma hoja; los PDF se enlazan mediante
rutas privadas relativas. No requiere un servidor ni conexión a Internet.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from decimal import Decimal
from decimal import InvalidOperation
from pathlib import Path
from string import Template
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import html
import json
import os
from urllib.parse import quote
from .tiempos import fecha_proceso
from .enlaces_sharepoint import enlace_sharepoint, carpeta_estado_enlace

from .configuracion import CARPETAS
from .pedidos import referencia_visible
from .lineas_manuales import editable, version as version_materiales
from .edicion_informe import accion_material
from .estado_informe import estado_documento_informe, estado_operativo, INCIDENCIA, etiqueta_estado
from .proveedores_informe import agrupar_documentos, contar_documentos
from .corroborar_bu import control, candidatos as candidatos_bu, rojo
from .revisiones import CAMPOS_CABECERA, CAMPOS_LINEA, clave_linea, propuesta
from .edicion_informe import permite_modificar, boton_modificar, html_editor_modificacion
from .versiones_documento import EQUIVALENTES, DUPLICADO
from .pedidos import identidad_destinatario_pedido
from .filtros_informe import (
    categoria_visibilidad,
    html_filtros_documentos,
    visible_por_defecto,
)


def importe_para_informe(valor: object, moneda: object = "") -> str:
    """Presenta decimales en formato español, sin inferir moneda si falta."""
    if valor is None or valor == "":
        return "—"
    try:
        numero = Decimal(str(valor))
        if not numero.is_finite():
            return "—"
        cifra = f"{numero:,.2f}".translate(str.maketrans(",.", ".,"))
        simbolo = "€" if moneda == "EUR" else str(moneda or "")
        return f"{cifra} {simbolo}".strip()
    except (InvalidOperation, ValueError):
        return "—"


def pedido_sin_confirmar(fila):
    """Una ausencia solo se cierra cuando alguien confirma el campo vacío."""
    clase = str(fila.get("clasificacion") or "")
    if clase in ("otro", "factura_propia", "albaran_propio"):
        return False
    if not (clase.endswith("_proveedor") or identidad_destinatario_pedido(fila)):
        return False
    revisados = {c.strip() for c in str(fila.get("campos_revisados_manualmente") or "").split("|")}
    return ("pedido_bermudez_impreso" not in revisados and
            not any(str(fila.get(c) or "").strip() for c in
                    ("pedido_bermudez_impreso", "pedidos_bermudez_candidatos", "pedido_propuesto")))
def enlace_pdf_informe(salida: Path, ruta: object) -> str:
    """Construye únicamente enlaces relativos a PDF archivados en el piloto.

    Un texto de factura no puede crear enlaces a sitios externos, rutas de
    sistema ni archivos fuera de las carpetas permitidas por el clasificador.
    """
    if not ruta:
        return ""
    relativa = Path(str(ruta))
    if (relativa.is_absolute() or ".." in relativa.parts or not relativa.parts
            or relativa.parts[0] not in CARPETAS.values()
            or relativa.suffix.lower() != ".pdf"):
        return ""
    destino = (salida / relativa).resolve()
    if not destino.is_relative_to(salida.resolve()) or not destino.is_file():
        return ""
    return "./" + quote(relativa.as_posix(), safe="/")



def estado_visible(fila):
    """Usa la misma política documental que la sincronización remota."""
    from .destinos_sharepoint import estado_y_carpeta, plan_proveedor, PROCESADAS
    if not (fila.get("repositorio_consolidado") or os.getenv("BU_BUZON") == "consolidado" or fila.get("estado_sharepoint") or fila.get("sharepoint_url")):
        estado, motivo = estado_documento_informe(fila)
        plan = plan_proveedor(fila)
        if plan and plan.estado == PROCESADAS:
            return "Clasificado", motivo
        return estado_operativo(estado), motivo
    estado, motivo, carpeta = estado_y_carpeta(fila)
    return estado, motivo


def categoria_visible(fila):
    """Las no identificadas siempre quedan disponibles en incidencias."""
    if estado_visible(fila)[0] == "No identificada":
        return "pendiente"
    return categoria_visibilidad(fila)


def html_enlaces_pdf(salida, fila):
    """Ofrece cada versión como enlace independiente, con nombre y buzón."""
    versiones = fila.get("versiones_pdf") or [fila]
    enlaces = []
    for i, pdf in enumerate(versiones, 1):
        href = enlace_sharepoint(pdf.get("sharepoint_url")) or enlace_pdf_informe(salida, pdf.get("ruta_destino"))
        archivo = Path(str(pdf.get("archivo_original") or "Sin nombre")).name
        cuenta = str(pdf.get("buzones_documento") or pdf.get("buzon_origen") or "")
        etiqueta = f"Ver PDF {i}" if len(versiones) > 1 else "Ver PDF"
        ayuda = html.escape(archivo + (" · " + cuenta if cuenta else ""), quote=True)
        if href:
            enlaces.append(f'<a class="pdf" href="{html.escape(href, quote=True)}" title="{ayuda}" target="_blank" rel="noopener">{etiqueta} ↗</a>')
        else:
            enlaces.append(f'<small class="pdf-no-disponible" title="{ayuda}">{etiqueta.replace("Ver ", "")} sin enlace</small>')
    return " ".join(enlaces)


def html_detalle_materiales(fila: dict, indice: int | str, tipo: str, numero: str, editores: list, cerrar: bool = True) -> str:
    """Construye el detalle inline y añade su editor modal fuera de la tabla."""
    lineas = fila.get("lineas_materiales", [])
    gestionar = editable(fila) and permite_modificar(fila)
    if not lineas and not gestionar:
        return ""
    firma = version_materiales(fila) if gestionar else ""
    alta = accion_material(fila,indice,"alta",editores,firma=firma) if gestionar else ""
    bajas = ""
    if gestionar and fila.get("lineas_retiradas"):
        bajas = '<details><summary>Líneas eliminadas ('+str(len(fila["lineas_retiradas"]))+')</summary>'
        for l in fila["lineas_retiradas"]:
            bajas += "<p>"+html.escape(str(l.get("descripcion_material") or l.get("referencia_material") or ""))+" "+accion_material(fila,indice,"restaurar",editores,l,firma)+"</p>"
        bajas += "</details>"

    def h(v):
        return html.escape(str(v if v is not None else ""), quote=True)

    def celda(etiqueta, contenido, clase=""):
        """Añade etiquetas visibles en la vista estrecha de materiales."""
        return f'<td data-etiqueta="{h(etiqueta)}" class="{clase}">{contenido}</td>'

    cuerpo = []
    for posicion, linea in enumerate(lineas, 1):
        cantidad = str(linea.get("cantidad") or "").replace(".", ",")
        if not cantidad:
            candidata = str(linea.get("cantidad_propuesta") or "").replace(".", ",")
            cantidad = candidata + " (propuesta)" if candidata else "—"
        por_confirmar=candidatos_bu(linea,True)
        estado = str(linea.get("estado_linea") or "")
        clase = "ok" if estado == "Corroborada" else "avisar"
        id_editor = f"editar-linea-{indice}-{posicion}"
        modificar = boton_modificar(id_editor, f"Modificar línea {posicion}",
                                    estado != "Corroborada") if permite_modificar(fila) else ""
        if gestionar:
            modificar += accion_material(fila,indice,"eliminar",editores,dict(linea,clave_revision=linea.get("clave_revision") or clave_linea(linea)),firma)
        validacion = (f'<span class="estado {clase}">{h("Por revisar" if estado == "Revisar" else estado)}</span>'
                      f'<small>{h(linea.get("motivo_linea") or linea.get("aviso_linea") or "")}</small>{modificar}')
        cuerpo.append(
            '<tr class="linea-material">' + celda("Línea", h(linea.get("posicion") or posicion))
            + celda("Referencia", rojo(por_confirmar,"referencia_material",f'<strong>{h(linea.get("referencia_material") or "—")}</strong>'))
            + celda("Descripción", rojo(por_confirmar,"descripcion_material",h(linea.get("descripcion_material") or "—")), "descripcion-material")
            + celda("Cantidad", rojo(por_confirmar,"cantidad",h(cantidad)), "numero total")
            + celda("Unidad", rojo(por_confirmar,"unidad",h(linea.get("unidad") or "—")))
            + celda("Pág.", h(linea.get("pagina") or "—"))
            + celda("Albarán asociado", rojo(por_confirmar,"referencia_albaran",h(linea.get("referencia_albaran") or "—")))
            + celda("Pedido asociado", rojo(por_confirmar,"pedido_cliente_linea",h(referencia_visible(fila, linea.get("pedido_cliente_linea") or "—"))))
            + celda("Validación", validacion, "validacion-linea") + "</tr>")
        if modificar:
            editores.append(html_editor_modificacion(
                id_editor, fila, linea, CAMPOS_LINEA, f"Modificar línea {posicion}",
                f"{numero} · {linea.get('referencia_material') or linea.get('descripcion_material') or 'Material'}",
                estado, linea.get("motivo_linea") or "",
                linea.get("clave_revision") or clave_linea(linea)))
    cantidad_lineas = "1 línea" if len(lineas) == 1 else f"{len(lineas)} líneas"
    boton_cerrar = (f'<button type="button" class="cerrar-detalle" data-documento="documento-{indice}">Cerrar detalle</button>'
                    if cerrar else "")
    return (
        f'<section class="materiales" aria-labelledby="titulo-detalle-{indice}">'
        f'<div class="detalle-titulo"><div>'
        f'<strong id="titulo-detalle-{indice}">Detalle de {h(tipo.lower())} {h(numero)}</strong>'
        f'<span>{h(fila.get("emisor_nombre") or "Emisor sin identificar")} · {cantidad_lineas}</span></div>'
        f'{alta}{boton_cerrar}</div>{bajas}'
        '<table class="tabla-materiales">'
        '<colgroup><col style="width:5%"><col style="width:12%"><col style="width:22%">'
        '<col style="width:11%"><col style="width:5%"><col style="width:4%">'
        '<col style="width:12%"><col style="width:12%"><col style="width:17%"></colgroup>'
        '<thead><tr><th>Línea</th><th>Referencia material</th><th>Descripción</th><th class="numero">Cantidad</th>'
        '<th>Unidad</th><th>Pág.</th><th>Albarán asociado</th><th>Pedido asociado</th><th>Validación</th>'
        '</tr></thead><tbody>' + "".join(cuerpo) + '</tbody></table></section>')


def html_comparar_versiones(salida, principal, versiones, indice, tipo, numero, editores):
    """Expone las extracciones alternativas sin generar otra factura.

    El bloque se abre en la misma hoja. Cada PDF conserva su editor por SHA
    y sus líneas originales; los importes de esta comparación no son totales
    contables. Así se puede modificar un dato alternativo sin afectar al PDF
    principal hasta que se recalcule la equivalencia.
    """
    if len(versiones) < 2:
        return ""
    def h(v):
        return html.escape(str(v if v is not None else "—"), quote=True)

    campos = (("Emisor", "emisor_nombre"), ("NIF emisor", "emisor_nif"),
              ("Destinatario", "destinatario_nombre"), ("NIF destinatario", "destinatario_nif"),
              ("Fecha", "fecha_documento"), ("Pedido BU", "pedido_bermudez_impreso"),
              ("Base", "base_imponible"), ("IVA", "iva"), ("Total", "importe_total"),
              ("Vencimiento", "fecha_vencimiento"), ("Importe vencimiento", "importe_vencimiento"),
              ("Albaranes asociados", "numeros_albaran"))
    bloques = []
    equivalentes = principal.get("estado_versiones") == EQUIVALENTES
    for n, fila in enumerate(versiones, 1):
        id_version = f"{indice}-pdf-{n}"
        archivo = Path(str(fila.get("archivo_original") or "Sin nombre")).name
        estado, motivo = estado_visible(fila)
        enlace = html_enlaces_pdf(salida, dict(fila, versiones_pdf=[]))
        controles = ""
        if permite_modificar(fila):
            campos_editor = dict(CAMPOS_CABECERA)
            if not identidad_destinatario_pedido(fila):
                campos_editor.pop("pedido_bermudez_impreso", None)
            id_editor = f"editar-cabecera-{id_version}"
            controles = boton_modificar(id_editor, f"Modificar PDF {n}") + control(fila)
            if fila.get("reprocesar"):
                controles += '<strong class="estado avisar">Reproceso solicitado</strong>'
            editores.append(html_editor_modificacion(
                id_editor, fila, fila, campos_editor, f"Modificar PDF {n}", archivo, estado, motivo))
            from .versiones_documento import firma_grupo
            firma = firma_grupo(v["sha256"] for v in versiones)
            ident = f"elegir-{id_version}"
            controles += boton_modificar(ident,f"Usar PDF {n} como principal").replace(">Modificar</button>",">Usar como principal</button>")
            editores.append(f"""<template id="plantilla-{ident}"><dialog class="editor-modificacion" id="{ident}">
            <div class="cabecera-editor"><h2>Usar PDF {n} como principal</h2>
            <button type="button" class="cerrar-editor" aria-label="Cerrar">×</button></div>
            <form method="post" class="form-modificacion" action="/guardar">
            <input type="hidden" name="token" value="__BU_TOKEN_REVISION__">
            <input type="hidden" name="campo" value="elegir_pdf">
            <input type="hidden" name="sha" value="{h(fila['sha256'])}">
            <input type="hidden" name="version" value="{firma}">
            <p><strong>{h(archivo)}</strong> · {h(numero)} · {h(fila.get('importe_total'))} {h(fila.get('moneda'))}</p>
            <p>Confirma que este es el documento válido. Los demás PDF pasarán a Duplicadas al sincronizar. Se conservarán los originales.</p>
            <p class="error-modificacion" role="alert" hidden></p>
            <div class="acciones-modificacion"><button type="button" class="cancelar-modificacion">Cancelar</button>
            <button class="guardar-modificacion" type="submit">Confirmar versión</button></div></form></dialog></template>""")
        datos = []
        for etiqueta, clave in campos:
            valor = fila.get(clave)
            if clave in ("base_imponible", "iva", "importe_total", "importe_vencimiento"):
                valor = importe_para_informe(valor, fila.get("moneda"))
            datos.append(f'<div><dt>{h(etiqueta)}</dt><dd>{h(valor if valor not in (None, "") else "—")}</dd></div>')
        cuentas = fila.get("buzon_origen") or fila.get("buzones_documento") or ""
        tabla = ("Tabla completa corroborada" if fila.get("tabla_completa_detalle") is True
                 else "No se ha podido confirmar que se hayan extraído todas las líneas de materiales")
        etiqueta = " · Principal" if fila.get("sha256") == principal.get("sha256") else ""
        if equivalentes:
            # La factura ya muestra una sola cabecera y un solo detalle.
            # Se mantienen todos los originales y su editor de cabecera.
            bloques.append(f'<section class="version-pdf"><h4>PDF {n}{etiqueta} · {h(archivo)}</h4>'
                           f'<div class="acciones-documento">{enlace}{controles}</div>'
                           f'<small>{h(cuentas)} · {h(etiqueta_estado(estado))}</small></section>')
            continue
        materiales = html_detalle_materiales(fila, id_version, tipo, str(numero), editores, cerrar=False)
        bloques.append(f'<section class="version-pdf"><h4>PDF {n}{etiqueta} · {h(archivo)}</h4>'
                       f'<div class="acciones-documento">{enlace}{controles}</div>'
                       f'<small>{h(cuentas)} · {h(etiqueta_estado(estado))} · {h(tabla)}</small>'
                       f'<dl class="datos-version">{"".join(datos)}</dl>'
                       f'{materiales}</section>')
    titulo = "Archivos PDF originales" if equivalentes else "Comparar versiones PDF"
    return (f'<details class="comparacion-versiones"><summary>{titulo} '
            f'({len(versiones)})</summary><p>{h(principal.get("motivo_versiones") or "Los datos estructurados coinciden.")}</p>'
            + "".join(bloques) + "</details>")


def dia_procesamiento(valor):
    """Día civil en España; nunca toma la fecha de factura como sustituto."""
    try:
        dt = datetime.fromisoformat(str(valor))
        return (dt.astimezone(ZoneInfo("Europe/Madrid")) if dt.tzinfo else dt).date().isoformat()
    except (ValueError, TypeError):
        return ""


def generar_informe_html(salida: Path, filas: list[dict], resumen: dict) -> Path:
    """Genera un informe para administración, automáticamente en cada ejecución.

    Incluye totales de archivos y estados, distribución por categoría, gasto
    real reportado de esta ronda y tabla de documentos con enlaces a sus PDF.
    El usuario puede buscar por contraparte, número o nombre de archivo y
    filtrar por estado y las casillas de tipos. Los documentos propios y
    otros documentos están ocultos inicialmente, excepto incidencias de
    procesamiento. No duplica PDF, no envía correo, no carga recursos
    externos ni usa una API. Los datos no confiables se escapan para HTML;
    solo se enlazan PDF existentes dentro de las carpetas de clasificación.
    La última ejecución reemplaza el informe anterior de forma atómica.
    """
    from .procedencia import documentos_unicos
    equivalentes = sum(f.get("estado") == DUPLICADO for f in filas)
    por_sha = {f["sha256"]: f for f in filas if f.get("sha256") and f.get("estado") != "Duplicado contenido"}
    filas = documentos_unicos(filas)
    def h(valor: object) -> str:
        return html.escape(str(valor if valor is not None else ""), quote=True)

    # Las etiquetas de tipo son breves y aparecen en su propia columna.
    nombres = {
        "factura_proveedor": "Factura",
        "factura_propia": "Factura",
        "albaran_proveedor": "Albarán",
        "albaran_propio": "Albarán",
        "otro": "Otro",
        "pendiente": "Sin identificar",
    }
    # Un estado de presentación por documento, incluidos fallos del detalle.
    # El resumen cuenta PDF reales por SHA, no filas comerciales colapsadas.
    # Dos versiones distintas son dos archivos; los adjuntos idénticos no.
    consolidadas = bool(resumen.get("sincronizacion_sharepoint") or
                         os.getenv("BU_BUZON") == "consolidado" or
                         any(f.get("repositorio_consolidado") for f in filas))
    estados = Counter(estado_visible(f)[0] for f in (por_sha.values() if consolidadas else filas))
    total_pdf = sum(estados.values())
    sync = resumen.get("sincronizacion_sharepoint") or {}
    pendientes_sync = int(resumen.get("cambios_sharepoint_pendientes") or 0)
    huellas_sync = set(resumen.get("huellas_sharepoint_pendientes") or [])
    actuales = sync.get("fisicos")
    # Compatibilidad visual con un recuento previo a la migración. No se
    # declara sincronizado hasta verificar la nueva distribución física.
    if actuales is not None:
        agrupados = Counter()
        for estado_anterior, cantidad in actuales.items():
            agrupados[estado_operativo(estado_anterior)] += cantidad
        actuales = agrupados
    def numero_sharepoint(estado):
        if actuales is None:
            return "SharePoint: sin verificar"
        n = int(actuales.get(estado, 0))
        return f"SharePoint: {n} PDF" + (" · diferencia" if n != estados[estado] else "")
    if consolidadas:
        marca = str(sync.get("fecha") or "")
        try:
            marca = datetime.fromisoformat(marca).strftime("%d/%m/%Y %H:%M:%S")
        except ValueError:
            pass
        coincide = bool(sync.get("coincide")) and not pendientes_sync and Counter(sync.get("deseados", {})) == estados
        mensaje_sync = ("Carpetas verificadas: coinciden con PostgreSQL." if coincide else
                        "Sincronización pendiente o con diferencias. Consulta el recuento físico y sincroniza.")
        if sync.get("parcial"):
            mensaje_sync = (f"Último lote de cambios · {sync.get('procesados',0)} documentos sincronizados · "
                            f"{sync.get('movidos',0)} movidos. Recuentos según la última ubicación conocida.")
            if sync.get("errores"):
                mensaje_sync += " Hay errores. Consulta el historial."
        if pendientes_sync:
            mensaje_sync = (f"Hay {pendientes_sync} documentos sin actualizar en SharePoint. "
                            "Pulsa Sincronizar SharePoint para aplicar los cambios pendientes.")
        if marca:
            mensaje_sync += (" · Última sincronización de cambios: " if sync.get("parcial") else " · Última comprobación física de SharePoint: ") + marca
        if sync.get("ultimo_intento"):
            mensaje_sync += " · Último intento fallido: " + str(sync["ultimo_intento"])
        if sync:
            mensaje_sync += f" · PDF sin analizar en respaldo: {sync.get('sin_analizar', 0)} · Otros adjuntos en respaldo: {sync.get('adjuntos_no_pdf_respaldo', 0)}"
            if sync.get("sin_registro") or sync.get("descuadres") or sync.get("errores"):
                mensaje_sync += f" · Sin registro: {sync.get('sin_registro', 0)} · Descuadres: {sync.get('descuadres', 0)} · Errores: {sync.get('errores', 0)}"
        detalles_sync = sync.get("detalles") or []
        lista_sync = ("<details><summary>Incidencias de sincronización</summary><ul>" +
                      "".join(f"<li>{h(m)}</li>" for m in detalles_sync[:100]) + "</ul></details>") if detalles_sync else ""
        clase_sync = " panel-sync-pendiente" if pendientes_sync else ""
        rol_alerta = ' role="alert"' if pendientes_sync else ""
        panel_sync = (f'<section class="panel panel-sync{clase_sync}"{rol_alerta}><p id="estado-sync" role="status">{h(mensaje_sync)}</p>'
                      + '<a id="actualizar-informe-sync" class="boton" href="/" hidden>Actualizar informe</a>'
                      + lista_sync + "</section>")
        boton_sync = ('<form id="form-sync" method="post" action="/sincronizar">'
                      '<input type="hidden" name="token" value="__BU_TOKEN_REVISION__">'
                      '<button class="boton" type="submit" id="boton-sync" title="Solo cambios pendientes y versiones afectadas">Sincronizar SharePoint</button></form>')
    else:
        panel_sync = boton_sync = ""
    clasificados = estados["Clasificado"]
    incidencias_total = estados[INCIDENCIA]
    duplicados = estados["Duplicado"] if consolidadas else estados["Duplicado"] + equivalentes
    no_identificadas = estados["No identificada"]
    conciliadas = sum(f.get("validacion_importes") == "Cuadra (base conciliada)"
                      and f.get("estado") != "Duplicado contenido" for f in filas)
    estado_clase = {
        "Clasificado": "ok", INCIDENCIA: "avisar",
        "Duplicado": "neutro", "No identificada": "pendiente",
    }
    # Coloca las incidencias al principio, aunque la cabecera fuera correcta.
    orden = {"No identificada": 0, INCIDENCIA: 1, "Clasificado": 2, "Duplicado": 3}
    incidencias = []
    revisiones_por_tipo = defaultdict(list)
    documentos_por_estado = Counter()
    pdf_en_lista_atencion = Counter()
    tabla = []
    editores = []
    visibles_iniciales = 0
    proveedores = {}
    # Una cabecera por proveedor, seguida por sus documentos (plegados).
    # Las casillas conservan su significado; los totales del grupo son únicos.
    ordenados = []
    for posicion, grupo in enumerate(agrupar_documentos(filas), 1):
        grupo_id = f"grupo-{posicion}"
        clave = grupo["clave"]
        proveedor_id = clave.removeprefix("proveedor:") if clave.startswith("proveedor:") else ""
        if proveedor_id:
            proveedores[proveedor_id] = (grupo["nombre"] + (f' · {grupo["nif"]}' if grupo["nif"] else "")
                                         + (" (por verificar)" if grupo["nombre_propuesto"] else ""))
        miembros = sorted(grupo["filas"], key=lambda f: (
            orden[estado_visible(f)[0]], str(f.get("numero_documento") or "")))
        visibles = [f for f in miembros if visible_por_defecto(categoria_visible(f))]
        total = contar_documentos(miembros)
        coincidencias = contar_documentos(visibles)
        cantidad = f"{coincidencias} de {total}" if coincidencias != total else str(total)
        etiqueta = "documento" if total == 1 else "documentos"
        oculto = "" if visibles else " hidden"
        clase_nombre = ' class="dato-propuesto"' if grupo["nombre_propuesto"] else ""
        nota_nombre = " · Nombre por verificar" if grupo["nombre_propuesto"] else ""
        cabecera = (
            f'<tr class="grupo-proveedor" id="{grupo_id}" data-grupo="{grupo_id}" data-total="{total}"{oculto}>'
            '<td colspan="11"><div class="ancho-visible">'
            f'<button type="button" class="abrir-proveedor" aria-expanded="false">'
            '<span class="flecha-grupo" aria-hidden="true">▸</span>'
            f'<span class="nombre-grupo"><strong{clase_nombre}>{h(grupo["nombre"])}</strong><small>{h(grupo["nif"] + nota_nombre)}</small></span>'
            f'<span class="contador-grupo">{cantidad} {etiqueta}</span></button></div></td></tr>')
        for i, fila in enumerate(miembros):
            ordenados.append((fila, grupo_id, proveedor_id, cabecera if i == 0 else ""))
    # Las copias repetidas pueden abrir el editor del documento original.
    # No se crea una revisión independiente para el mismo contenido.
    originales_editables = {fila["sha256"]: i for i, (fila, _, _, _) in enumerate(ordenados, 1)
                            if permite_modificar(fila)}
    for indice, (fila, grupo_id, proveedor_id, cabecera) in enumerate(ordenados, 1):
        if cabecera:
            tabla.append(cabecera)
        clase = str(fila.get("clasificacion") or "pendiente")
        estado, motivo_atencion = estado_visible(fila)
        etiqueta_fila = etiqueta_estado(estado)
        tipo = nombres.get(clase, "Sin identificar")
        from .partes_bu import ETIQUETA
        if clase=="otro" and fila.get("tipo_documento")=="factura_terceros":
            tipo=ETIQUETA
        if fila.get("clasificacion_manual") in ("factura", "albaran"):
            tipo = "Factura" if fila["clasificacion_manual"] == "factura" else "Albarán"
        categoria = categoria_visible(fila)
        if visible_por_defecto(categoria):
            visibles_iniciales += 1
        atributo_oculto = " hidden"
        archivo = Path(str(fila.get("archivo_original") or "Sin nombre")).name
        numero = fila.get("numero_documento") or archivo
        pendientes_bu = candidatos_bu(fila)
        numero_visual = (rojo(pendientes_bu, "numero_documento", f'<strong>{h(numero)}</strong>')
                         if fila.get("numero_documento") else f'<strong>{h(numero)}</strong>')
        pdf = html_enlaces_pdf(salida, fila)
        versiones = [por_sha[sha] for sha in dict.fromkeys(
            p.get("sha256") for p in fila.get("versiones_pdf", [])) if sha in por_sha]
        # La fila comercial representa todos sus PDF originales. Los filtros
        # de estado consultan también los del resto de versiones, sin duplicar
        # facturas ni sus importes en la tabla.
        estados_pdf = Counter(estado_visible(v)[0] for v in (versiones or [fila]))
        # Contadores comerciales: una fila por documento, incluso cuando
        # existen varios PDF pendientes en esa misma identidad.
        documentos_por_estado.update(estados_pdf.keys())
        atencion_pdf = {e: estados_pdf[e] for e in (INCIDENCIA, "No identificada")
                        if estados_pdf[e]}
        requiere_atencion = bool(atencion_pdf)
        if requiere_atencion and estado not in atencion_pdf:
            motivos_versiones = [f'{Path(str(v.get("archivo_original") or "PDF")).name}: {motivo or etiqueta_estado(e)}'
                                for v in versiones
                                for e, motivo in [estado_visible(v)]
                                if e in atencion_pdf]
            motivo_atencion = " · ".join(motivos_versiones)
        pdf_en_lista_atencion.update(atencion_pdf)
        estado_atencion = (INCIDENCIA if INCIDENCIA in atencion_pdf else "No identificada")
        estados_pdf_attr = h(json.dumps(dict(estados_pdf), ensure_ascii=False))
        nota_estados = ""
        if len(versiones) > 1:
            nota_estados = '<small>' + h(" · ".join(
                f"{etiqueta_estado(e)}: {n} PDF" for e, n in estados_pdf.items())) + '</small>'
            nota = "misma información" if fila.get("estado_versiones") == EQUIVALENTES else "comparación pendiente"
            if fila.get("estado_versiones")=="Principal elegida manualmente":
                nota = "principal elegida manualmente"
            pdf += f'<small class="versiones-nota">{len(versiones)} PDF · {nota}</small>'
        moneda = fila.get("moneda") or ""
        fecha = fila.get("fecha_documento") or "—"
        try:
            fecha = datetime.strptime(str(fecha), "%Y-%m-%d").strftime("%d/%m/%Y")
        except ValueError:
            pass
        procesado = fila.get("fecha_procesamiento") or "—"
        try:
            procesado = datetime.fromisoformat(procesado).strftime("%d/%m/%Y %H:%M:%S")
        except ValueError:
            pass
        # Los datos de auditoría se conservan como información contextual
        # del estado, no se repiten como texto en cada cabecera.
        contexto_estado = " · ".join(dict.fromkeys(
            str(fila.get(c) or "").strip()
            for c in ("validacion_importes", "origen_base_imponible", "estado_detalle")
            if fila.get(c)
        ))
        lineas = fila.get("lineas_materiales", [])
        if requiere_atencion:
            nota_pdf_atencion = (
                '<small class="versiones-nota">' + h(" · ".join(
                    f"{n} PDF en {etiqueta_estado(e)}" for e, n in atencion_pdf.items())) + '</small>'
                if consolidadas else "")
            incidencias.append(
                '<li class="incidencia-item">'
                f'<a class="ir-incidencia" href="#documento-{indice}" data-documento="documento-{indice}" data-estado-atencion="{h(estado_atencion)}">'
                f'<strong>{h(tipo)} {h(numero)}</strong></a>'
                f'<span class="incidencia-emisor">{h(fila.get("emisor_nombre") or "Emisor sin identificar")}</span>'
                f'<span class="incidencia-motivo">{h(motivo_atencion)}</span><span>{pdf}{nota_pdf_atencion}</span></li>'
            )
        # La consulta por pedido usa únicamente los campos estructurados de
        # pedido BU. Se conserva la referencia literal y sus candidatos sin
        # inventar referencias intermedias de una expresión compuesta.
        pedido_bu = str(fila.get("pedido_bermudez_impreso") or "")
        candidatos = str(fila.get("pedidos_bermudez_candidatos") or "")
        # Buscar también los pedidos extraídos en las versiones alternativas.
        referencias_consulta = " | ".join(dict.fromkeys(
            str(v) for f in (versiones or [fila])
            for v in (f.get("pedido_bermudez_impreso"), f.get("pedidos_bermudez_candidatos"),
                      *(l.get("pedido_cliente_linea") for l in (f.get("lineas_materiales") or []))) if v))
        estado_pedido = str(fila.get("estado_pedidos_bermudez") or "")
        if estado_pedido.startswith("Pedido no comprobado"):
            pedido_ausente = "No comprobado"
        elif estado_pedido == "Sin pedido":
            pedido_ausente = "Sin pedido"
        else:
            pedido_ausente = "—"
        pedido_visible = referencia_visible(fila, pedido_bu) or candidatos or pedido_ausente
        referencias_impresas = list(dict.fromkeys(r.strip() for r in pedido_bu.split("|") if r.strip()))
        numeros_pedido = list(dict.fromkeys(n.strip() for n in candidatos.split("|") if n.strip()))
        if len(referencias_impresas) > 1:
            elementos = [referencia_visible(fila, r) for r in referencias_impresas]
            lista = "".join(f"<li>{h(r)}</li>" for r in elementos)
            cantidad = len(numeros_pedido) or len(elementos)
            pedido_html = (f'<details class="lista-pedidos" title="{h(estado_pedido)}">'
                           f'<summary>{cantidad} pedidos</summary><ul>{lista}</ul></details>')
        else:
            pedido_html = f'<strong title="{h(estado_pedido)}">{h(pedido_visible)}</strong>'
        if lineas or len(versiones) > 1 or (editable(fila) and permite_modificar(fila)):
            numero_html = (f'<button type="button" class="abrir-detalle" aria-expanded="false" '
                           f'aria-controls="materiales-{indice}" title="Abrir detalle de {h(numero)}">'
                           f'<span class="flecha" aria-hidden="true">▸</span> {numero_visual}</button>')
            atributo_detalle = f' class="documento-expandible" data-detalle="materiales-{indice}"'
        else:
            numero_html = numero_visual
            atributo_detalle = ""

        if tipo!=ETIQUETA and (lineas or str(tipo).casefold().startswith(("factura","albar")) or editable(fila)):
            n_bu=len(lineas or [])
            aviso_bu="1 línea" if n_bu==1 else f"{n_bu} líneas"
            color_bu="#175e6b"
            if not n_bu:
                aviso_bu+=" · Revisar"
                color_bu="#a32b22"
            elif not fila.get("tabla_completa_detalle") or fila.get("lineas_por_revisar"):
                aviso_bu+=" · Verificar"
                color_bu="#875000"
            numero_html+=f'<small class="bu-conteo-lineas" style="display:inline-block;margin-left:.5em;color:{color_bu};font-weight:600">{aviso_bu}</small>'
        emisor_extraido = " · ".join(v for v in (fila.get("emisor_nombre_extraido"),
                                                   fila.get("origen_nombre_proveedor")) if v)
        destinatario_extraido = fila.get("destinatario_nombre_extraido") or ""
        huella = str(fila.get("sha256") or "")
        revision_manual = ""
        if permite_modificar(fila):
            revision_manual = boton_modificar(f"editar-cabecera-{indice}", "Modificar datos del documento", requiere_atencion)
        elif huella in originales_editables:
            revision_manual = boton_modificar(f"editar-cabecera-{originales_editables[huella]}", "Modificar documento original")
        sin_pedido = pedido_sin_confirmar(fila)
        tipos_revision = set()
        if sin_pedido or "pedido_bermudez_impreso" in pendientes_bu:
            tipos_revision.add("Pedido sin localizar o por comprobar")
        if any(c in pendientes_bu for c in ("emisor_nif", "destinatario_nif", "emisor_nombre", "destinatario_nombre")):
            tipos_revision.add("Proveedor o destinatario")
        if any(c in pendientes_bu for c in ("base_imponible", "iva", "importe_total")) or (fila.get("validacion_importes") or "").startswith(("Revisar", "Importes incompletos")):
            tipos_revision.add("Importes e impuestos")
        if any(l.get("estado_linea") == "Revisar" or candidatos_bu(l, True) for l in (fila.get("lineas_materiales") or [])) or fila.get("estado_detalle") == "Revisar detalle":
            tipos_revision.add("Detalle de materiales")
        if any(estado_visible(v)[0] == "Clasificado" and (candidatos_bu(v) or pedido_sin_confirmar(v) or
               any(candidatos_bu(l, True) for l in (v.get("lineas_materiales") or []))) for v in versiones):
            if not tipos_revision:
                tipos_revision.add("Datos por corroborar en otra versión")
        if (requiere_atencion or pendientes_bu) and not tipos_revision:
            tipos_revision.add("Otros datos por revisar")
        por_corroborar = estado == "Clasificado" and bool(tipos_revision)
        for categoria_revision in sorted(tipos_revision if por_corroborar else ()):
            revisiones_por_tipo[categoria_revision].append(
                f'<li><a class="ir-incidencia" href="#documento-{indice}" data-documento="documento-{indice}" '
                f'data-estado-atencion="{h(estado)}">{h(tipo)} {h(numero)} · {h(fila.get("emisor_nombre") or "Proveedor sin identificar")}</a></li>'
            )
        if permite_modificar(fila):
            revision_manual+=control(fila)
            if fila.get("tipo_sugerido_bu"):
                revision_manual+='<small>IA sugiere '+h(fila["tipo_sugerido_bu"])+'. Revisa el tipo en Modificar.</small>'
        aviso_revision = ""
        if fila.get("fecha_revision_manual"):
            aviso_revision = f'<small title="{h(fila.get("fecha_revision_manual"))}">Revisión humana guardada</small>'
        if consolidadas:
            if any(v.get("sha256") in huellas_sync for v in (versiones or [fila])):
                aviso_revision += '<small class="sync-pendiente">Cambios pendientes de sincronizar</small>'
            from .destinos_sharepoint import estado_y_carpeta
            esperado = estado_y_carpeta(fila)[2]
            real = fila.get("estado_sharepoint")
            if real and real != esperado:
                aviso_revision += f'<small>SharePoint: {h(real)} · traslado pendiente</small>'
        if any(v.get("reprocesar") for v in (versiones or [fila])):
            numero_html += '<small class="estado avisar" style="display:block">Reproceso solicitado</small>'
        cuentas = str(fila.get("buzones_documento") or "")
        buzones_html = " · ".join(c.split("@")[0] for c in cuentas.split(" | ") if c) or "—"
        # El dato propuesto es visible pero no se presenta como validado.
        emisor_propuesto = propuesta(fila, "emisor_nombre") if not fila.get("emisor_nombre") else ""
        emisor_html = (h(fila.get("emisor_nombre")) if fila.get("emisor_nombre") else
                       f'<span class="dato-propuesto" title="Nombre pendiente de confirmar">{h(emisor_propuesto)}<small>Propuesto · revisar</small></span>'
                       if emisor_propuesto else "—")
        emisor_html=rojo(pendientes_bu,"emisor_nombre",emisor_html)
        pedido_html=rojo(pendientes_bu,"pedido_bermudez_impreso",pedido_html)
        if sin_pedido:
            pedido_html = ('<span class="dato-propuesto" style="color:#ad1824">Pedido no localizado · revisar</span>'
                           '<small>En Modificar, indica el número o confirma que no aparece dejando el campo vacío.</small>')
        if "numero_documento" in pendientes_bu and not fila.get("numero_documento"):
            numero_html+=rojo(pendientes_bu,"numero_documento","")
        fechas_pdf = [{"procesado": dia_procesamiento(v.get("fecha_procesamiento")),
                       "correo": v.get("fechas_correo", [])}
                      for v in (versiones or [fila])]
        dias_correo = sorted({d for v in fechas_pdf for d in v["correo"]})
        correo_html = (" · ".join(datetime.fromisoformat(d).strftime("%d/%m/%Y")
                                  for d in dias_correo) if dias_correo else "Sin fecha de correo")
        rutas = "".join(f"<small>Respaldo PDF {i} · {h(v['ruta_respaldo_verificada'])}</small>"
                        for i,v in enumerate(versiones or [fila],1) if v.get("ruta_respaldo_verificada"))
        if rutas:
            pdf += "<details><summary>Ver respaldo</summary>"+rutas+"</details>"
        tabla.append(
            f'<tr id="documento-{indice}" data-estado="{h(estado)}" data-tipo="{h(clase)}" '
            f'data-corroborar="{str(por_corroborar).lower()}" '
            f'data-fechas-pdf="{h(json.dumps(fechas_pdf))}" data-estados-pdf="{estados_pdf_attr}" data-atencion="{str(requiere_atencion).lower()}" data-archivo="{h(archivo)}" data-sha="{h(huella)}" '
            f'data-versiones="{h(" ".join(v["sha256"] for v in versiones))}" data-grupo="{grupo_id}" data-numero="{h(fila.get("numero_documento") or "")}" data-categoria="{h(categoria)}" data-proveedor="{h(proveedor_id)}" data-pedidos="{h(referencias_consulta)}"{atributo_detalle}{atributo_oculto}>'
            f'<td class="numero-documento" title="{h(archivo)}">{numero_html}'
            f'<div class="acciones-documento">{pdf}{revision_manual}</div><small title="{h(cuentas)}">{h(buzones_html)}</small><small title="Fecha de recepción del correo">{h(correo_html)}</small></td>'
            f'<td class="tipo-breve">{h(tipo)}</td>'
            f'<td class="pedido-bu">{pedido_html}</td>'
            f'<td title="{h(emisor_extraido)}">{emisor_html}<small title="{h(fila.get("origen_nif_emisor") or "")}">{rojo(pendientes_bu,"emisor_nif",h(fila.get("emisor_nif") or ""))}</small></td>'
            f'<td title="{h(destinatario_extraido)}">{rojo(pendientes_bu,"destinatario_nombre",h(fila.get("destinatario_nombre") or "—"))}<small title="{h(fila.get("origen_nif_destinatario") or "")}">{rojo(pendientes_bu,"destinatario_nif",h(fila.get("destinatario_nif") or ""))}</small></td>'
            f'<td class="fecha">{rojo(pendientes_bu,"fecha_documento",h(fecha))}</td>'
            f'<td class="fecha">{h(procesado)}</td>'
            f'<td class="numero">{rojo(pendientes_bu,"base_imponible",h(importe_para_informe(fila.get("base_imponible"), moneda)))}</td>'
            f'<td class="numero">{rojo(pendientes_bu,"iva",h(importe_para_informe(fila.get("iva"), moneda)))}</td>'
            f'<td class="numero total">{rojo(pendientes_bu,"importe_total",h(importe_para_informe(fila.get("importe_total"), moneda)))}</td>'
            f'<td class="estado-documento"><span class="estado {estado_clase[estado]}" '
            f'title="{h(contexto_estado)}">{h(etiqueta_fila)}</span>{nota_estados}'
            f'{f"<small>{h(motivo_atencion)}</small>" if requiere_atencion else ""}{aviso_revision}</td></tr>')
        # El detalle sigue desplegándose bajo su documento; los editores
        # aparecen fuera de la tabla mediante dialog.showModal().
        if permite_modificar(fila):
            campos = dict(CAMPOS_CABECERA)
            if not lineas:
                campos.pop("tabla_completa_detalle", None)
            if not identidad_destinatario_pedido(fila):
                campos.pop("pedido_bermudez_impreso", None)
            editores.append(html_editor_modificacion(
                f"editar-cabecera-{indice}", fila, fila, campos, "Modificar documento",
                f"{numero} · {fila.get('emisor_nombre') or 'Emisor sin identificar'}",
                estado, motivo_atencion if requiere_atencion else ""))
        if lineas or len(versiones) > 1 or (editable(fila) and permite_modificar(fila)):
            comparacion = html_comparar_versiones(salida, fila, versiones, indice, tipo, numero, editores)
            tabla.append(f'<tr id="materiales-{indice}" class="detalle-inline" hidden>'
                         f'<td colspan="11"><div class="ancho-visible">{html_detalle_materiales(fila, indice, tipo, str(numero), editores)}'
                         f'{comparacion}</div></td></tr>')
    # Usa la misma categoría que controla la visibilidad de las filas.
    filtros_documentos = html_filtros_documentos(filas, categoria_visible)
    opciones_proveedor = "".join(f'<option value="{h(clave)}">{h(nombre)}</option>'
                                 for clave, nombre in sorted(proveedores.items(), key=lambda p: p[1].casefold()))
    fecha, zona = str(resumen.get("fecha_procesamiento", "")), str(resumen.get("zona_horaria", ""))
    try:
        fecha = datetime.fromisoformat(fecha).strftime("%d/%m/%Y · %H:%M:%S")
    except ValueError:
        pass
    # El mismo estado que se muestra en la fila gobierna el contador
    # y la lista de incidencias; no quedan avisos sin documento asociado.
    documentos_atencion = len(incidencias)
    aviso = ("No hay documentos pendientes de revisión."
             if documentos_atencion == 0 and filas else
             "1 documento requiere atención."
             if documentos_atencion == 1 else
             f"{documentos_atencion} documentos requieren atención."
             if filas else "No se encontraron archivos PDF en la entrada.")
    resumen_atencion = str(documentos_atencion)
    if consolidadas and documentos_atencion:
        pdf_atencion = sum(pdf_en_lista_atencion.values())
        desglose = " · ".join(f"{pdf_en_lista_atencion[e]} PDF en {etiqueta_estado(e)}"
                              for e in (INCIDENCIA, "No identificada") if pdf_en_lista_atencion[e])
        aviso = aviso.rstrip(".") + f" ({desglose})."
        resumen_atencion = f"{documentos_atencion} documentos · {pdf_atencion} PDF"
    lista_incidencias = (
        '<details class="panel-incidencias" id="panel-incidencias">'
        f'<summary>Desplegar documentos que requieren atención ({h(resumen_atencion)})</summary>'
        '<ul class="incidencias-lista">' + "".join(incidencias) + '</ul></details>'
        if incidencias else ""
    )
    if revisiones_por_tipo:
        grupos = "".join(
            f'<details><summary>{h(tipo)} ({len(items)})</summary><ul class="incidencias-lista">{"".join(items)}</ul></details>'
            for tipo, items in sorted(revisiones_por_tipo.items())
        )
        lista_incidencias += ('<details class="panel-incidencias" id="revisiones-tipificadas">'
                              '<summary>Documentos por revisar, agrupados por motivo</summary>'
                              '<p>Abre cada documento y acepta o corrige sus datos. Para confirmar que no aparece pedido, deja vacío el campo Pedido BU y guarda.</p>'
                              '<p>Tras confirmar un NIF en dos facturas distintas del proveedor, se reutiliza solo si coincide con la propuesta. Cada documento conserva sus propios importes y números.</p>'
                              + grupos + '</details>')
    boton_incidencias = (
        '<button type="button" id="ver-incidencias" class="boton-incidencias">Ver Pendientes Revision</button>'
        if incidencias_total else ""
    )
    errores = int(resumen.get("errores_api", 0))
    llamadas = int(resumen.get("llamadas_api_intentadas", 0))
    costo = str(resumen.get("coste_estimado_usd") or ("No disponible" if llamadas else "0"))
    if errores:
        aviso += f" Se registraron {errores} errores de API."
    reutilizados = int(resumen.get("analisis_reutilizados", 0))
    modo = "Validación local · sin conexión a la API" if resumen.get("solo_local") else "Análisis documental"
    filas_html = "".join(tabla)

    total_lineas = sum(len(f.get("lineas_materiales", [])) for f in filas)
    revisar_lineas = sum(int(f.get("lineas_por_revisar") or 0) for f in filas)
    # La vista HTML, los estilos y la interacción son archivos separados.
    # Se incorporan en el HTML final para que pueda abrirse sin servidor.
    plantillas = Path(__file__).with_name("plantillas")
    plantilla = Template((plantillas / "informe.html").read_text(encoding="utf-8"))
    hoy = datetime.fromisoformat(fecha_proceso()[0]).date()
    def nota_documentos_unicos(e):
        if not consolidadas:
            return ""
        n = documentos_por_estado[e]
        return f'<small class="documentos-unicos">{n} ' + (
            "documento único" if n == 1 else "documentos únicos") + "</small>"
    contenido = plantilla.substitute(
        fecha_desde=(hoy - timedelta(days=7)).isoformat(), fecha_hasta=hoy.isoformat(),
        estilos=(plantillas / "informe.css").read_text(encoding="utf-8"),
        interaccion=(plantillas / "informe.js").read_text(encoding="utf-8") + "\n" + (plantillas / "editor.js").read_text(encoding="utf-8") + "\n" + (plantillas / "corroborar_bu.js").read_text(encoding="utf-8"),
        editores_html="".join(editores),
        fecha=h(fecha), zona=h(zona), modo=h(modo),
        total_documentos=len(filas), total_pdf=total_pdf,
        panel_sync=panel_sync, boton_sync=boton_sync,
        sp_clasificados=h(numero_sharepoint("Clasificado")) if consolidadas else "",
        sp_incidencias=h(numero_sharepoint(INCIDENCIA)) if consolidadas else "",
        sp_no_identificadas=h(numero_sharepoint("No identificada")) if consolidadas else "",
        sp_duplicados=h(numero_sharepoint("Duplicado")) if consolidadas else "",
        sp_total=h("SharePoint: " + str(sum(actuales.values())) + " PDF") if consolidadas and actuales is not None else "",
        clasificados=clasificados, incidencias_total=incidencias_total, no_identificadas=no_identificadas,
        documentos_pendientes=nota_documentos_unicos(INCIDENCIA),
        documentos_no_identificados=nota_documentos_unicos("No identificada"),
        etiqueta_procesadas=h(etiqueta_estado("Clasificado")),
        etiqueta_pendientes=h(etiqueta_estado(INCIDENCIA)),
        etiqueta_duplicadas=h(etiqueta_estado("Duplicado")),
        etiqueta_no_identificadas=h(etiqueta_estado("No identificada")),
        clase_aviso=" alerta" if documentos_atencion or errores else "",
        aviso=h(aviso), lista_incidencias=lista_incidencias,
        boton_incidencias=boton_incidencias, filtros_documentos=filtros_documentos,
        opciones_proveedor=opciones_proveedor,
        visibles_iniciales=visibles_iniciales,
        sin_resultados_oculto=" hidden" if visibles_iniciales else "",
        reutilizados=reutilizados,
        duplicados=duplicados, conciliadas=conciliadas, llamadas=llamadas,
        errores=errores, costo=h(costo), total_lineas=total_lineas,
        revisar_lineas=revisar_lineas, filas_html=filas_html,
    )
    ruta = salida / "informe_procesamiento.html"
    temporal = ruta.with_suffix(".tmp")
    temporal.write_text(contenido, encoding="utf-8")
    temporal.replace(ruta)
    return ruta

# BU referencias por linea v1

# BU marca individual 1

# BU corroborar 1
