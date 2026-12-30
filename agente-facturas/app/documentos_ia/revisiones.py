"""Revisión humana persistente, independiente del análisis de IA.

Cada aceptación/corrección guarda el valor anterior, el nuevo y la hora,
identificados por SHA-256 del PDF. Las líneas usan además una huella de su
identidad original para no trasladar una cantidad a otro material si cambia
la extracción. Las decisiones se reaplican a cada informe, sin tocar el PDF
ni sobrescribir la evidencia original de IA. PostgreSQL es el único almacén de producción.
"""

from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation
import hashlib
import json
import re

from .configuracion import NIF_PROPIO
from .identidad import normalizar_nif, normalizar_nombre_empresa
from .pedidos import referencia_valida, pedidos_para_exit, identidad_destinatario_pedido
from .tiempos import fecha_proceso
from .versiones_documento import quitar_colision_archivo, relacionar_versiones
from .nombres_proveedores import consolidar_nombres
from .politica_materiales import validar_descripciones
from .catalogo_proveedores import completar_nif_proveedor, completar_nombre_proveedor, corregir_roles_nombre
from .fecha_documento_local import precisar_incidencia_fecha

CAMPOS_CABECERA = {
    "reprocesar": "Reprocesar en la próxima ejecución",
    "clasificacion_manual": "Tipo de documento",
    "numero_documento": "Número de documento", "fecha_documento": "Fecha documento (AAAA-MM-DD)",
    "emisor_nombre": "Nombre emisor", "emisor_nif": "NIF emisor",
    "destinatario_nombre": "Nombre destinatario", "destinatario_nif": "NIF destinatario",
    "base_imponible": "Base imponible", "iva": "IVA (importe)", "importe_total": "Total",
    "numeros_albaran": "Albaranes asociados (separados por |)",
    "importe_vencimiento": "Importe del vencimiento", "moneda": "Moneda", "pedido_bermudez_impreso": "Pedido BU (vacío = Sin pedido)",
    "tabla_completa_detalle": "He verificado todas las líneas de la tabla (sí/no)",
}
CAMPOS_LINEA = {
    "referencia_material": "Referencia material", "descripcion_material": "Descripción",
    "cantidad": "Cantidad", "unidad": "Unidad", "referencia_albaran": "Albarán asociado",
    "pedido_cliente_linea": "Pedido asociado",
}
IMPORTES = {"importe_vencimiento", "base_imponible", "iva", "importe_total", "cantidad"}
TIPOS_MANUALES = {
    "factura": "Factura", "albaran": "Albarán",
    "otro": "Otro",
}


def preparar_revisiones(db):
    """Crea las tablas de auditoría y de última ronda, sin cambiar la caché IA."""
    id_sql = "BIGSERIAL PRIMARY KEY" if db.es_postgres else "INTEGER PRIMARY KEY"
    db.execute(f"""CREATE TABLE IF NOT EXISTS revisiones_manuales (
        id {id_sql}, sha256 TEXT NOT NULL, linea TEXT NOT NULL,
        campo TEXT NOT NULL, anterior TEXT NOT NULL, nuevo TEXT NOT NULL,
        fecha TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS ultima_ronda (
        repositorio TEXT PRIMARY KEY, filas TEXT NOT NULL, resumen TEXT NOT NULL)""")
    db.commit()
    from .memoria_proveedores import preparar_memoria
    preparar_memoria(db)


def guardar_ronda(db, filas, resumen):
    """Conserva el resultado automático antes de aplicar cambios humanos."""
    db.execute("""INSERT INTO ultima_ronda (repositorio,filas,resumen) VALUES (?,?,?)
               ON CONFLICT (repositorio) DO UPDATE SET filas=excluded.filas,resumen=excluded.resumen""",
               (db.repositorio, json.dumps(filas, ensure_ascii=False), json.dumps(resumen, ensure_ascii=False)))
    db.commit()


def cargar_ronda(db):
    """Recupera la última ronda para editarla sin leer el correo ni llamar a IA."""
    dato = db.execute("SELECT filas,resumen FROM ultima_ronda WHERE repositorio=?", (db.repositorio,)).fetchone()
    if not dato:
        raise ValueError("Ejecuta primero el procesamiento documental.")
    return json.loads(dato[0]), json.loads(dato[1])


def clave_linea(linea):
    """Identifica una línea por posición, página y material original."""
    identidad = [str(linea.get(c) or "") for c in ("posicion", "pagina", "referencia_material", "descripcion_material")]
    return hashlib.sha256(json.dumps(identidad, ensure_ascii=False).encode()).hexdigest()


def propuesta(fila, campo):
    """Presenta datos candidatos rechazados por OCR, sin confirmarlos por sí solos."""
    if campo in ("reprocesar","tabla_completa_detalle"):
        return "sí" if fila.get(campo) is True else "no"
    if campo == "clasificacion_manual":
        tipo = fila.get("tipo_documento")
        if tipo == "factura_rectificativa":
            return "factura"
        return tipo if tipo in TIPOS_MANUALES else ""
    if fila.get(campo) not in ("", None):
        return str(fila[campo])
    if campo == "cantidad":
        valor = fila.get("cantidad_propuesta")
        return "" if valor is None else str(valor)
    if campo == "pedido_bermudez_impreso":
        return str(fila.get("pedido_propuesto") or "")
    for candidato in str(fila.get("observacion_visual") or "").split(" | "):
        prefijo = campo + ": "
        if candidato.startswith(prefijo):
            return candidato[len(prefijo):]
    return ""


def normalizar_cambio(campo, valor):
    """Valida entradas manuales y conserva precisión numérica, sin inferir cifras."""
    valor = str(valor).strip()
    if len(valor) > 500 or any(ord(c) < 32 for c in valor):
        raise ValueError("El valor contiene caracteres no permitidos o es demasiado largo.")
    if campo in ("reprocesar","tabla_completa_detalle"):
        if valor.lower() not in ("sí", "si", "no"):
            raise ValueError("Indica sí o no para confirmar la tabla completa.")
        return "sí" if valor.lower() != "no" else "no"
    if campo == "clasificacion_manual":
        if valor not in TIPOS_MANUALES and valor != "automatica":
            raise ValueError("Selecciona Factura, Albarán u Otro.")
        return valor
    if campo in IMPORTES:
        if not valor:
            return ""
        if not re.fullmatch(r"[+-]?\d+(?:[.,]\d{1,6})?", valor):
            raise ValueError("Usa números sin separador de miles, por ejemplo 1234,56.")
        n = Decimal(valor.replace(",", "."))
        if abs(n) >= Decimal("1000000000000"):
            raise ValueError("Importe o cantidad fuera de rango.")
        if campo != "cantidad" and n != n.quantize(Decimal(".01")):
            raise ValueError("Los importes deben tener como máximo dos decimales.")
        return format(n, "f")
    if campo == "fecha_documento" and valor:
        try:
            return date.fromisoformat(valor).isoformat()
        except ValueError:
            raise ValueError("Introduce la fecha en formato AAAA-MM-DD.") from None
    if campo.endswith("_nif"):
        return normalizar_nif(valor)
    if campo == "moneda" and valor:
        if not re.fullmatch("[A-Za-z]{3}", valor):
            raise ValueError("Introduce el código de moneda, por ejemplo EUR.")
        return valor.upper()
    if campo in ("pedido_bermudez_impreso", "pedido_cliente_linea") and valor:
        if not all(referencia_valida(x.strip()) for x in valor.split("|")):
            raise ValueError("Introduce una referencia de pedido válida o déjala vacía.")
        return " | ".join(x.strip() for x in valor.split("|"))
    return valor


def aplicar_cabecera(fila, cambios):
    """Actualiza los campos aprobados, manteniendo las alertas no resueltas."""
    if not cambios:
        return
    campos = set(cambios)
    for campo, valor in cambios.items():
        fila[campo] = (valor == "sí") if campo == "tabla_completa_detalle" else valor
    if "tabla_completa_detalle" in campos:
        fila["origen_integridad_detalle"] = "Integridad verificada manualmente" if fila["tabla_completa_detalle"] else "Integridad pendiente según revisión manual"
        if not fila["tabla_completa_detalle"]:
            fila["estado_detalle"] = "Revisar detalle"
    if campos == {"tabla_completa_detalle"}:
        return
    if campos & {"emisor_nif", "destinatario_nif", "emisor_nombre", "destinatario_nombre"}:
        normalizar_nombre_empresa(fila)
        if str(fila.get("clasificacion")).endswith("_proveedor"):
            fila["proveedor"], fila["cif_proveedor"] = fila.get("emisor_nombre", ""), fila.get("emisor_nif", "")
    if "pedido_bermudez_impreso" in campos:
        ref = fila["pedido_bermudez_impreso"]
        pedidos_para_exit(fila, [{"referencia": r.strip(), "corroborado": True} for r in ref.split("|") if r.strip()])
        if ref and fila.get("pedido_bermudez_impreso") and identidad_destinatario_pedido(fila) == "fiscal":
            fila["estado_pedidos_bermudez"] = "Pedido confirmado manualmente; cotejar en EXIT"
    motivo = str(fila.get("motivo") or "")
    if campos & (IMPORTES - {"importe_vencimiento"}):
        try:
            base, iva, total = (Decimal(str(fila.get(c) or ""))
                                for c in ("base_imponible", "iva", "importe_total"))
            cuadra = abs(base + iva - total) <= Decimal(".02")
        except (InvalidOperation, ValueError):
            cuadra = False
        if cuadra:
            fila["validacion_importes"] = "Cuadra (revisión manual)"
            if "base_imponible" in campos:
                fila["origen_base_imponible"] = "Revisión manual"
            # Una revisión fiscal conciliada resuelve el aviso OCR de la extracción original.
            motivo = motivo.replace("Importes de la factura sin conciliación: lectura OCR del resumen fiscal", "")
            motivo = re.sub(r"Importes incompletos|Revisar: posible retención/ajuste|Base conciliada; confirmar su concepto", "", motivo)
        else:
            fila["validacion_importes"] = "Revisar: importes incompletos o descuadre"
            if str(fila.get("tipo_documento")).startswith("factura"):
                motivo += "; Importes incompletos o descuadre"
    if fila.get("numero_documento") and fila.get("fecha_documento") and campos & {"numero_documento", "fecha_documento"}:
        motivo = motivo.replace("Número o fecha sin evidencia", "").replace("Fecha del documento no corroborada", "").replace("Número del documento no corroborado", "")
        if "numero_documento" in campos:
            motivo = motivo.replace("El número coincide con una referencia, no se confirma", "")
    if fila.get("emisor_nombre") and "emisor_nombre" in campos:
        motivo = motivo.replace("Nombre del proveedor no corroborado; se agrupa por NIF", "")
    if fila.get("destinatario_nombre") and "destinatario_nombre" in campos:
        motivo = motivo.replace("Nombre del destinatario no corroborado", "")
    if fila.get("emisor_nif") and fila.get("destinatario_nif") and campos & {"emisor_nif", "destinatario_nif"}:
        motivo = motivo.replace("Identificación por nombre; falta NIF impreso en alguna parte", "")
    notas = [n.strip() for n in motivo.split(";") if n.strip()]
    fila["motivo"] = "; ".join(dict.fromkeys(notas))
    categoria = fila.get("clasificacion")
    # Si un PDF inicialmente sin identificar ya tiene tipo conocido y los
    # roles fiscales quedan confirmados tras una modificación humana, no
    # mantener artificialmente la clasificación "pendiente".
    if categoria == "pendiente" and campos & {"emisor_nif", "destinatario_nif"}:
        emisor = normalizar_nif(fila.get("emisor_nif"))
        receptor = normalizar_nif(fila.get("destinatario_nif"))
        tipo = fila.get("tipo_documento")
        if emisor and receptor and emisor != receptor and tipo in ("factura", "factura_rectificativa", "albaran"):
            prefijo = "albaran" if tipo == "albaran" else "factura"
            if receptor == NIF_PROPIO:
                categoria = prefijo + "_proveedor"
                fila["proveedor"], fila["cif_proveedor"] = fila.get("emisor_nombre", ""), emisor
            elif emisor == NIF_PROPIO:
                categoria = "albaran_propio" if prefijo == "albaran" else "factura_propia"
            if categoria != "pendiente":
                fila["clasificacion"] = categoria
                fila["motivo"] = "; ".join(n for n in notas if n not in (
                    "No se pudo confirmar emisor/destinatario de Bermúdez Ulloa",
                    "Conflicto de identidad: mismo NIF en emisor y destinatario"))
    es_proveedor = categoria in ("factura_proveedor", "albaran_proveedor")
    es_propio = categoria in ("factura_propia", "albaran_propio")
    if es_proveedor or es_propio:
        roles_ok = ((fila.get("destinatario_nif") == NIF_PROPIO and fila.get("emisor_nif") != NIF_PROPIO)
                    if es_proveedor else
                    (fila.get("emisor_nif") == NIF_PROPIO and fila.get("destinatario_nif") != NIF_PROPIO))
        completos = all(fila.get(c) for c in ("numero_documento", "fecha_documento", "emisor_nombre", "destinatario_nombre"))
        factura = str(categoria).startswith("factura")
        if factura:
            completos = completos and bool(fila.get("emisor_nif") and fila.get("destinatario_nif")) and str(fila.get("validacion_importes", "")).startswith("Cuadra")
        if not roles_ok:
            fila["motivo"] = (fila["motivo"] + "; Revisar identidad emisor/destinatario").strip("; ")
        if roles_ok and completos and not fila["motivo"] and fila.get("estado") in ("Clasificado - revisar", "Pendiente"):
            fila["estado"] = "Clasificado"
        elif not roles_ok or not completos or fila["motivo"]:
            if fila.get("estado") != "Pendiente":
                fila["estado"] = "Clasificado - revisar"


def aplicar_linea(linea, cambios):
    """Resuelve únicamente los motivos correspondientes a campos aceptados."""
    equivalencias = {
        "Material no corroborado en la página": {"referencia_material", "descripcion_material"},
        "Referencia no corroborada": {"referencia_material"},
        "Descripción no corroborada": {"descripcion_material"},
        "Cantidad no corroborada": {"cantidad"},
        "Unidad no corroborada": {"unidad"},
        "Referencia de albarán no corroborada": {"referencia_albaran"},
        "Pedido asociado no corroborado": {"pedido_cliente_linea"},
    }
    linea.update(cambios)
    notas = []
    # Una edición vacía de un dato obligatorio no confirma su lectura.
    # Albarán/pedido/unidad pueden quedar vacíos si no constan en el PDF.
    confirmados = {campo for campo, valor in cambios.items()
                   if valor not in ("", None) or campo in
                   ("referencia_albaran", "pedido_cliente_linea", "unidad")}
    for nota in str(linea.get("motivo_linea") or "").split(";"):
        nota = nota.strip()
        if nota and not (equivalencias.get(nota, set()) & confirmados):
            notas.append(nota)
    if linea.get("cantidad") in ("", None):
        notas.append("Cantidad no corroborada")
    if not linea.get("referencia_material") and not linea.get("descripcion_material"):
        notas.append("Material no corroborado en la página")
    linea["motivo_linea"] = "; ".join(dict.fromkeys(notas))
    linea["estado_linea"] = "Revisar" if notas else "Corroborada"


def ultima_revision(db):
    """Marca de auditoría durable, independiente de archivos y navegador."""
    return int(db.execute("SELECT COALESCE(MAX(id),0) FROM revisiones_manuales").fetchone()[0])


def otros_manuales(db):
    """SHA excluidos expresamente del análisis de facturas, incluso sin caché."""
    revisiones_tipo = db.execute(
        "SELECT sha256,nuevo FROM revisiones_manuales WHERE linea='' AND campo='clasificacion_manual' ORDER BY id"
    ).fetchall()
    return {h for h, tipo in dict(revisiones_tipo).items() if tipo == "otro"}


def clasificar_otro_manual(fila):
    """Aplica la decisión solo a la vista efectiva; la extracción original se conserva."""
    fila.update(clasificacion_manual="otro", clasificacion="otro", tipo_documento="otro",
                estado="Clasificado", motivo="", estado_detalle="No aplica",
                origen_analisis="Clasificación manual: Otros documentos",
                validacion_importes="No aplica", lineas_materiales=[], cantidad_lineas=0,
                lineas_por_revisar=0, tabla_completa_detalle=None)
    for campo in ("base_imponible", "iva", "importe_total", "moneda", "importe_vencimiento",
                  "fecha_vencimiento", "pedido_bermudez_impreso", "pedidos_bermudez_candidatos",
                  "pedido_propuesto", "referencia_pedido", "numeros_albaran",
                  "proveedor", "cif_proveedor", "motivo_detalle", "origen_integridad_detalle",
                  "diagnostico_importes", "origen_base_imponible", "estado_versiones",
                  "motivo_versiones", "sha256_documento_principal"):
        fila[campo] = ""
    fila["estado_pedidos_bermudez"] = "No aplica"
    fila.pop("versiones_pdf", None)


def huellas_pendientes_sync(db, filas, resumen, hasta_id=None):
    """Revisiones de esta ronda posteriores a la última conciliación integral.

    La cola se deriva del registro persistente: no se pierde al cerrar Docker
    y múltiples cambios del mismo PDF cuentan una sola vez.
    """
    marca = int((resumen.get("sincronizacion_sharepoint") or {}).get("revision_confirmada_hasta") or 0)
    huellas = {f.get("sha256") for f in filas if f.get("sha256")}
    sql = "SELECT DISTINCT sha256 FROM revisiones_manuales WHERE id>?"
    parametros = (marca,)
    if hasta_id is not None:
        sql += " AND id<=?"
        parametros = (marca, hasta_id)
    pendientes = {h for (h,) in db.execute(sql, parametros).fetchall() if h in huellas}
    # Una nueva regla puede cambiar el destino sin una edición humana. También
    # debe trasladarse el PDF cuya última ubicación conocida ya no coincide.
    from .destinos_sharepoint import CARPETAS_ESTADO, estado_y_carpeta
    for fila in aplicar_revisiones(db, filas, hasta_id=hasta_id):
        ubicacion = fila.get("estado_sharepoint")
        if fila.get("sha256") and ubicacion in CARPETAS_ESTADO and ubicacion != estado_y_carpeta(fila)[2]:
            pendientes.add(fila["sha256"])
    return pendientes


def aplicar_tipo_comercial(fila, tipo):
    """El usuario confirma el tipo. Los NIF determinan la dirección."""
    emisor = normalizar_nif(fila.get("emisor_nif"))
    receptor = normalizar_nif(fila.get("destinatario_nif"))
    fila["clasificacion_manual"] = tipo
    if not (tipo == "factura" and fila.get("tipo_documento") == "factura_rectificativa"):
        fila["tipo_documento"] = tipo
    motivos = [m.strip() for m in str(fila.get("motivo") or "").split(";")
               if m.strip() and m.strip() != "Tipo documental sin evidencia suficiente"]
    fila.update(proveedor="", cif_proveedor="")
    if receptor == NIF_PROPIO and emisor != NIF_PROPIO:
        fila.update(clasificacion=tipo + "_proveedor", proveedor=fila.get("emisor_nombre") or "",
                    cif_proveedor=emisor)
    elif emisor == NIF_PROPIO and receptor != NIF_PROPIO:
        fila["clasificacion"] = "factura_propia" if tipo == "factura" else "albaran_propio"
    else:
        fila["clasificacion"] = "pendiente"
        motivos.append("Revisar NIF de emisor y destinatario para identificar a BU")
    for campo, etiqueta in (("numero_documento","número"), ("fecha_documento","fecha"),
                            ("emisor_nif","NIF del emisor"), ("destinatario_nif","NIF del destinatario"),
                            ("emisor_nombre","nombre del emisor"), ("destinatario_nombre","nombre del destinatario")):
        if not fila.get(campo):
            motivos.append("Falta " + etiqueta)
    if tipo == "factura" and not str(fila.get("validacion_importes")).startswith("Cuadra"):
        motivos.append("Revisar base, IVA y total de la factura")
    if not fila.get("lineas_materiales") and fila.get("estado_detalle") in (None, "", "No aplica", "Detalle corroborado"):
        fila["estado_detalle"] = "Detalle no analizado"
    fila["motivo"] = "; ".join(dict.fromkeys(motivos))
    fila["estado"] = ("Pendiente" if fila["clasificacion"] == "pendiente" else
                      "Clasificado - revisar" if motivos else "Clasificado")


def aplicar_revisiones(db, filas, hasta_id=None):
    """Devuelve una copia con la última decisión por campo y sus fechas."""
    consulta = "SELECT sha256,linea,campo,nuevo,fecha FROM revisiones_manuales"
    if hasta_id is None:
        registros = db.execute(consulta + " ORDER BY id").fetchall()
    else:
        registros = db.execute(consulta + " WHERE id<=? ORDER BY id", (hasta_id,)).fetchall()
    por_documento = {}
    for huella, linea, campo, nuevo, fecha in registros:
        por_documento.setdefault(huella, {}).setdefault(linea, {})[campo] = (nuevo, fecha)
    resultado = deepcopy(filas)
    from .marcas_reproceso import marcas
    solicitudes=marcas(db)
    for documento in resultado:
        documento["reprocesar"]=documento.get("sha256") in solicitudes
    from .memoria_proveedores import (nombres_confirmados_memoria, completar_nombre_memoria,
                                     nifs_confirmados_memoria, nifs_aplicables_memoria)
    nombres_memoria = None
    nifs_memoria = None
    for fila in resultado:
        if fila.get("estado") == "Duplicado contenido":
            continue
        quitar_colision_archivo(fila)
        por_linea = por_documento.get(fila.get("sha256"), {})
        cab = por_linea.get("", {})
        if "eleccion_pdf" in cab:
            fila["eleccion_pdf"] = cab["eleccion_pdf"][0]
        # La decisión manual sobre el NIF siempre prevalece sobre el catálogo.
        if "emisor_nif" not in cab:
            completar_nif_proveedor(fila)
        if "emisor_nombre" not in cab and "emisor_nif" not in cab:
            completar_nombre_proveedor(fila)
            if not fila.get("emisor_nombre") and fila.get("emisor_nif") and fila.get("clasificacion") in ("factura_proveedor", "albaran_proveedor"):
                if nombres_memoria is None:
                    nombres_memoria = nombres_confirmados_memoria(db)
                completar_nombre_memoria(fila, nombres_memoria)
        aplicar_cabecera(fila, {c: v[0] for c, v in cab.items() if c not in ("clasificacion_manual","eleccion_pdf")})
        normalizar_nombre_empresa(fila)
        corregir_roles_nombre(fila)
        if "emisor_nif" in cab:
            fila["origen_nif_emisor"] = "Revisión manual"
        if "destinatario_nif" in cab:
            fila["origen_nif_destinatario"] = "Revisión manual"
        fechas = [v[1] for v in cab.values()]
        fila["campos_revisados_manualmente"] = " | ".join(cab)
        if hasta_id is None and (fila.get("observacion_visual") or "nif" in str(fila.get("motivo") or "").lower()):
            if nifs_memoria is None:
                nifs_memoria = nifs_confirmados_memoria(db)
            cambios_memoria = nifs_aplicables_memoria(fila, nifs_memoria)
            if cambios_memoria:
                aplicar_cabecera(fila, cambios_memoria)
                fila["campos_confirmados_memoria"] = " | ".join(cambios_memoria)
                if "emisor_nif" in cambios_memoria:
                    fila["origen_nif_emisor"] = "Memoria: confirmado en dos documentos"
                if "destinatario_nif" in cambios_memoria:
                    fila["origen_nif_destinatario"] = "Memoria: confirmado en dos documentos"
        for linea in fila.get("lineas_materiales", []):
            # Conserva la identidad original aunque se corrija el código o
            # la descripción del material: la próxima edición usa el mismo ID.
            identidad_original = clave_linea(linea)
            linea["clave_revision"] = identidad_original
            cambios = por_linea.get(identidad_original, {})
            if cambios:
                aplicar_linea(linea, {c: v[0] for c, v in cambios.items()})
                linea["fecha_revision_manual_linea"] = max(v[1] for v in cambios.values())
                linea["campos_revisados_manualmente_linea"] = " | ".join(cambios)
                fechas.extend(v[1] for v in cambios.values())
        from .lineas_manuales import aplicar
        aplicar(fila, por_linea, fechas)
        from .reglas_locales import completar_lineas_exit
        completar_lineas_exit(fila)
        if fechas:
            fila["fecha_revision_manual"] = max(fechas)
            lineas = fila.get("lineas_materiales", [])
            fila["lineas_por_revisar"] = sum(l.get("estado_linea") == "Revisar" for l in lineas)
            # La revisión de líneas no certifica que una tabla incompleta esté completa.
            if (fila.get("estado_detalle") == "Revisar detalle" and lineas
                    and not fila["lineas_por_revisar"] and fila.get("tabla_completa_detalle") is True
                    and (not fila.get("motivo_detalle") or "tabla_completa_detalle" in cab)):
                fila["estado_detalle"] = "Detalle corroborado"
                if "tabla_completa_detalle" in cab:
                    fila["motivo_detalle"] = ""
        precisar_incidencia_fecha(fila)
        validar_descripciones(fila)
        if fila.get("otro_cerrado_bu") and fila.get("clasificacion")=="otro" and not cab.get("clasificacion_manual"):
            fila.update(estado="Clasificado",origen_analisis="Otros documentos conservado",estado_detalle="No aplica",motivo="",motivo_detalle="",estado_pedidos_bermudez="No aplica")
        if cab.get("clasificacion_manual", ("", ""))[0] == "otro":
            if fila.get("tipo_documento") in ("factura","factura_rectificativa","albaran") and fila.get("ia_reproceso_bu"):
                fila["tipo_sugerido_bu"]=fila["tipo_documento"]
            clasificar_otro_manual(fila)
        elif cab.get("clasificacion_manual", ("", ""))[0] in ("factura", "albaran"):
            aplicar_tipo_comercial(fila, cab["clasificacion_manual"][0])
        elif "clasificacion_manual" in cab:
            fila["clasificacion_manual"] = "automatica"
        # La vista operativa usa los valores propuestos sin registrarlos como
        # aceptación humana. Los avisos se conservan campo por campo.
        if hasta_id is None:
            from .destinos_sharepoint import plan_proveedor, vista_provisional, PROCESADAS
            from .corroborar_bu import candidatos
            destino = plan_proveedor(fila)
            if destino and destino.estado == PROCESADAS:
                avisos = set(candidatos(fila))
                vista = vista_provisional(fila)
                for campo in ("emisor_nif", "destinatario_nif", "emisor_nombre", "destinatario_nombre",
                              "numero_documento", "fecha_documento", "base_imponible", "iva", "importe_total"):
                    if fila.get(campo) in (None, "") and vista.get(campo) not in (None, ""):
                        fila[campo] = normalizar_cambio(campo, vista[campo])
                        avisos.add(campo)
                for linea, linea_vista in zip(fila.get("lineas_materiales") or [], vista.get("lineas_materiales") or [], strict=True):
                    avisos_linea = set(candidatos(linea, True))
                    for campo in ("referencia_material", "descripcion_material", "cantidad", "unidad", "referencia_albaran", "pedido_cliente_linea"):
                        if linea.get(campo) in (None, "") and linea_vista.get(campo) not in (None, ""):
                            linea[campo] = linea_vista[campo]
                            avisos_linea.add(campo)
                    linea["campos_provisionales_linea"] = " | ".join(sorted(avisos_linea))
                if fila.get("clasificacion") in (None, "", "pendiente") and vista.get("clasificacion"):
                    fila["clasificacion"] = vista["clasificacion"]
                    fila["tipo_documento"] = vista.get("tipo_documento", fila.get("tipo_documento"))
                    avisos.add("clasificacion_manual")
                if vista.get("validacion_importes") == "Cuadra (provisional)":
                    fila["validacion_importes"] = vista["validacion_importes"]
                fila["estado"] = "Clasificado"
                fila["campos_provisionales"] = " | ".join(sorted(avisos))
    return relacionar_versiones(consolidar_nombres(resultado))


def registrar_cambios(db, fila, linea_id, cambios, en_lote=False):
    """Registra exclusivamente los campos elegidos por el usuario.

    No modifica los datos de extracción automática. Se guarda incluso cuando
    el valor anterior y el nuevo coinciden: esto documenta una aceptación.
    """
    objetivo = fila if not linea_id else next((l for l in fila.get("lineas_materiales", [])
                                             if clave_linea(l) == linea_id), None)
    if linea_id.startswith("manual-"):
        objetivo = next((l for l in aplicar_revisiones(db,[fila])[0].get("lineas_materiales", [])
                         if l.get("clave_revision")==linea_id),None)
    if objetivo is None or fila.get("estado") == "Duplicado contenido":
        raise ValueError("Documento o línea no disponible para revisión.")
    permitidos = CAMPOS_LINEA if linea_id else CAMPOS_CABECERA
    if not cambios or not set(cambios) <= set(permitidos):
        raise ValueError("Selecciona al menos un campo válido.")
    datos = {c: normalizar_cambio(c, v) for c, v in cambios.items()}
    if "reprocesar" in datos:
        if len(datos)!=1: raise ValueError("Guarda la marca por separado.")
        from .marcas_reproceso import marcar
        return marcar(db,fila["sha256"],datos["reprocesar"])
    if not linea_id and "pedido_bermudez_impreso" in datos:
        if not identidad_destinatario_pedido(fila):
            raise ValueError("El pedido BU solo aplica a documentos recibidos por Bermúdez Ulloa.")
        ref = datos["pedido_bermudez_impreso"]
        if fila.get("codigo_cliente") and ref and any(normalizar_nif(r) == normalizar_nif(fila["codigo_cliente"]) for r in ref.split("|")):
            raise ValueError("El código de cliente no es un pedido BU.")
    fecha = fecha_proceso()[0]
    from contextlib import nullcontext
    with (nullcontext() if en_lote else db):
        for campo, valor in datos.items():
            previo = db.execute("SELECT nuevo FROM revisiones_manuales WHERE sha256=? AND linea=? AND campo=? ORDER BY id DESC LIMIT 1",
                                (fila["sha256"], linea_id, campo)).fetchone()
            anterior = previo[0] if previo else str(objetivo.get(campo) or "")
            db.execute("INSERT INTO revisiones_manuales(sha256,linea,campo,anterior,nuevo,fecha) VALUES (?,?,?,?,?,?)",
                       (fila["sha256"], linea_id, campo, anterior, valor, fecha))

# BU marca individual 1

# BU corroborar 1
