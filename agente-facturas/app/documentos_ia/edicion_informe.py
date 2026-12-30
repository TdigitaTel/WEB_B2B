"""Formularios de modificación del informe, independientes de la tabla.

Cada diálogo está fuera de la tabla y tiene un único campo editable para
evitar confirmar otros valores accidentalmente. Los motivos de revisión
se conservan; cuando identifican un campo concreto se muestra primero.
Los datos de los PDF se escapan para impedir que se ejecuten como HTML.
"""
import html
import re

from .revisiones import propuesta, IMPORTES, TIPOS_MANUALES
from .estado_informe import etiqueta_estado


def h(valor):
    """Escapa tanto el texto visible como los atributos HTML."""
    return html.escape(str(valor if valor is not None else ""), quote=True)


def permite_modificar(fila):
    """Solo se editan contenidos identificados; los duplicados remiten al original."""
    return bool(re.fullmatch(r"[a-f0-9]{64}", str(fila.get("sha256") or ""))) and fila.get("estado") != "Duplicado contenido"


def campos_por_revisar(datos, campos, linea=False):
    """Relaciona avisos conocidos con campos, sin inferir otros datos pendientes."""
    if linea:
        motivo = str(datos.get("motivo_linea") or "").lower()
        reglas = {
            "cantidad": ("cantidad no corroborada",),
            "referencia_material": ("referencia no corroborada", "material no corroborado"),
            "descripcion_material": ("descripción no corroborada", "material no corroborado"),
            "unidad": ("unidad no corroborada",),
            "referencia_albaran": ("referencia de albarán no corroborada",),
            "pedido_cliente_linea": ("pedido asociado no corroborado",),
        }
    else:
        motivo = " ".join(str(datos.get(c) or "").lower() for c in
                          ("motivo", "validacion_importes", "estado_pedidos_bermudez"))
        if datos.get("estado") == "Clasificado":
            motivo = str(datos.get("estado_pedidos_bermudez") or "").lower()
        reglas = {
            "clasificacion_manual": ("tipo documental sin evidencia", "tipo de documento"),
            "numero_documento": ("número o fecha sin evidencia", "el número coincide"),
            "fecha_documento": ("número o fecha sin evidencia",),
            "emisor_nombre": ("nombre del proveedor no corroborado",),
            "destinatario_nombre": ("nombre del destinatario no corroborado",),
            "emisor_nif": ("falta nif impreso", "revisar identidad"),
            "destinatario_nif": ("falta nif impreso", "revisar identidad"),
            "base_imponible": ("importes incompletos", "base conciliada; confirmar", "descuadre"),
            "iva": ("importes incompletos", "descuadre"),
            "importe_total": ("importes incompletos", "descuadre"),
            "pedido_bermudez_impreso": ("pedido no comprobado",),
        }
    pendientes = {campo for campo in campos if any(texto in motivo for texto in reglas.get(campo, ()))}
    if linea:
        pendientes |= {c.strip() for c in str(datos.get("campos_provisionales_linea") or "").split("|") if c.strip() in campos}
    else:
        pendientes |= {c.strip() for c in str(datos.get("campos_provisionales") or "").split("|") if c.strip() in campos}
        pendientes -= {c.strip() for c in str(datos.get("campos_confirmados_memoria") or "").split("|")}
    if not linea and "tabla_completa_detalle" in campos and datos.get("lineas_materiales") and datos.get("tabla_completa_detalle") is not True:
        pendientes.add("tabla_completa_detalle")
    return pendientes


def boton_modificar(id_editor, etiqueta, revisar=False):
    """El mismo botón está disponible en estados correctos y por revisar."""
    clase = " requiere-revision" if revisar else ""
    return (f'<button type="button" class="boton-modificar{clase}" data-editor="{h(id_editor)}" '
            f'aria-haspopup="dialog" aria-controls="{h(id_editor)}" aria-label="{h(etiqueta)}">Modificar</button>')


def html_editor_modificacion(id_editor, fila, datos, campos, titulo, contexto,
                             estado, motivo="", linea_id=""):
    """Crea un diálogo modal accesible con los valores actuales de un registro.

    El usuario modifica solo el campo escogido; si un valor propuesto necesita
    confirmación se precarga para que pueda contrastarse con el PDF. La petición
    usa la huella original y el identificador estable de la línea.
    """
    pendientes = campos_por_revisar(datos, campos, bool(linea_id))
    ordenados = sorted(campos, key=lambda campo: (campo not in pendientes, bool(datos.get(campo)) if campo in pendientes else False))
    opciones = []
    def modo_campo(campo):
        return ("tipo" if campo == "clasificacion_manual" else "booleano" if campo in ("tabla_completa_detalle","reprocesar")
                else "decimal" if campo in IMPORTES else "text")
    for campo in ordenados:
        etiqueta = campos[campo] + (" (por revisar)" if campo in pendientes else "")
        valor = propuesta(datos, campo)
        modo = modo_campo(campo)
        opciones.append(f'<option value="{h(campo)}" data-valor="{h(valor)}" data-modo="{modo}">{h(etiqueta)}</option>')
    primer_valor = propuesta(datos, ordenados[0])
    modo = modo_campo(ordenados[0])
    decision = modo == "booleano"
    tipo_manual = modo == "tipo"
    selector_tipo = (
        f'<select name="valor" class="valor-tipo" required{" hidden disabled" if not tipo_manual else ""}>'
        + '<option value="" disabled hidden>Selecciona el tipo</option>'
        + "".join(f'<option value="{h(c)}"{" selected" if primer_valor == c else ""}>{h(etiqueta)}</option>'
                  for c, etiqueta in TIPOS_MANUALES.items())
        + '</select>'
        if "clasificacion_manual" in campos else "")
    restaurar = ('<label class="restaurar-tipo" hidden><input type="checkbox"> Restaurar clasificación automática</label>'
                 '<input class="valor-restaurar" name="valor" type="hidden" value="automatica" disabled>'
                 if selector_tipo and datos.get("clasificacion_manual") in TIPOS_MANUALES else "")
    revisar = estado in ("Revisar", "Pendiente", "Incidencia", "No identificada")
    estado_visible = ("Por revisar" if estado == "Revisar" else estado) if linea_id else etiqueta_estado(estado)
    aviso = f'<p class="motivo-editor">{h(motivo)}</p>' if motivo else ""
    return (
        f'<template id="plantilla-{h(id_editor)}"><dialog id="{h(id_editor)}" class="editor-modificacion" aria-labelledby="{h(id_editor)}-titulo">'
        '<div class="cabecera-editor"><div>'
        f'<h2 id="{h(id_editor)}-titulo">{h(titulo)}</h2><p>{h(contexto)}</p>'
        '</div><button class="cerrar-editor" type="button" aria-label="Cerrar ventana">×</button></div>'
        '<div class="estado-editor">'
        f'<span class="estado {"avisar" if revisar else "ok"}">{h(estado_visible)}</span>{aviso}</div>'
        '<form class="form-modificacion" method="post" action="/guardar">'
        '<input type="hidden" name="token" value="__BU_TOKEN_REVISION__">'
        f'<input type="hidden" name="sha" value="{h(fila["sha256"])}">'
        f'<input type="hidden" name="linea" value="{h(linea_id)}">'
        '<label>Dato a modificar<select name="campo">' + "".join(opciones) + '</select></label>'
        f'<label>Nuevo valor<input name="valor" value="{h(primer_valor) if not (decision or tipo_manual) else ""}" inputmode="{modo if not (decision or tipo_manual) else "text"}" maxlength="500" autocomplete="off"{" hidden disabled" if decision or tipo_manual else ""}>'
        f'<select name="valor" class="valor-decision"{" hidden disabled" if not decision else ""}>'
        f'<option value="no"{" selected" if primer_valor != "sí" else ""}>No</option><option value="sí"{" selected" if primer_valor == "sí" else ""}>Sí</option></select>'
        + selector_tipo + '</label>' + restaurar +
        f'<small class="ayuda-tipo"{" hidden" if not tipo_manual else ""}>Elige Otro para conservar el PDF sin procesarlo como factura ni albarán.</small>'
        f'<small class="ayuda-valor"{" hidden" if modo != "decimal" else ""}>Usa coma o punto decimal, sin separadores de miles: 40,00 o 40.00.</small>'
        '<p class="error-modificacion" role="alert" hidden></p>'
        '<div class="acciones-modificacion"><button class="cancelar-modificacion" type="button">Cancelar</button>'
        '<button class="guardar-modificacion" type="submit">Guardar cambios</button></div></form></dialog></template>')


def accion_material(fila, indice, accion, editores, linea=None, firma=""):
    """Diálogo independiente por acción, con confirmación antes de la baja."""
    from .revisiones import CAMPOS_LINEA
    titulo = {"alta":"Añadir línea","eliminar":"Eliminar","restaurar":"Restaurar"}[accion]
    clave = linea["clave_revision"] if linea else "nueva"
    ident = f"{accion}-{indice}-{clave}"
    total = len(fila.get("lineas_materiales",[]))
    if accion=="alta":
        cuerpo = (f'<label>Posición<input name="posicion" type="number" value="{total+1}" min="1" max="{total+1}" required></label>'
                  '<label>Página<input name="pagina" type="number" min="1" value="1" required></label>'
                  '<small>Indica la referencia o la descripción. La cantidad es obligatoria.</small>')
        for k,etiqueta in CAMPOS_LINEA.items():
            extra = 'required inputmode="decimal" placeholder="Ej. 2,50"' if k=="cantidad" else ""
            cuerpo += f'<label>{h(etiqueta)}<input name="{k}" maxlength="500" {extra}></label>'
    else:
        cuerpo = (f'<p><strong>{h(linea.get("referencia_material"))}</strong> {h(linea.get("descripcion_material"))}</p>'
                  f'<p>Cantidad {h(linea.get("cantidad"))} · Página {h(linea.get("pagina"))}</p>')
        if accion=="eliminar":
            cuerpo += '<p>Se quitará del detalle y de las exportaciones. Podrás restaurarla. El PDF se conserva.</p>'
    editores.append(f"""<template id="plantilla-{ident}"><dialog class="editor-modificacion" id="{ident}" aria-label="{titulo}">
    <div class="cabecera-editor"><div><h2>{titulo}</h2><p>{h(fila.get("numero_documento"))}</p></div>
    <button class="cerrar-editor" type="button" aria-label="Cerrar">×</button></div>
    <form class="form-modificacion" method="post" action="/guardar">
    <input type="hidden" name="token" value="__BU_TOKEN_REVISION__">
    <input type="hidden" name="sha" value="{h(fila['sha256'])}">
    <input type="hidden" name="version" value="{firma}">
    <input type="hidden" name="campo" value="{accion}">
    <input type="hidden" name="linea" value="{h(clave)}">{cuerpo}
    <p class="error-modificacion" role="alert" hidden></p>
    <div class="acciones-modificacion"><button type="button" class="cancelar-modificacion">Cancelar</button>
    <button type="submit" class="guardar-modificacion">{titulo}</button></div></form></dialog></template>""")
    return boton_modificar(ident,titulo).replace(">Modificar</button>",f">{titulo}</button>")

# BU marca individual 1
