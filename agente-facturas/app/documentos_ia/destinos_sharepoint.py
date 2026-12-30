"""Política de clasificación del archivo remoto de facturas de proveedores.

Las cuatro carpetas de estado ya existen en SharePoint. No se crean con
nombres alternativos. Los PDF propios, otros documentos y duplicados no
se publican. La carpeta 04 incluye cualquier PDF sin tipo identificado.
"""
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from decimal import Decimal, InvalidOperation
import re

from .almacenamiento import nombre_seguro, sha256
from .configuracion import CARPETAS, NIF_PROPIO
from .estado_informe import estado_documento_informe, estado_operativo
from .identidad import normalizar_nif, compacto

PROCESADAS = "01. Procesadas"
REVISION = "02. Pendientes Revision"
DUPLICADAS = "03. Duplicadas"
NO_IDENTIFICADAS = "04. No identificadas"
CARPETAS_ESTADO = (PROCESADAS, REVISION, DUPLICADAS, NO_IDENTIFICADAS)
RESPALDO = "05. Respaldo por fecha"
CARPETAS_REPOSITORIO = (*CARPETAS_ESTADO, RESPALDO)
# Una ronda menos completa de otro buzón nunca degrada un archivo resuelto.
PRIORIDAD = {NO_IDENTIFICADAS: 0, REVISION: 1, PROCESADAS: 2}

TIPOS_PROVEEDOR = {"factura_proveedor": "01. Facturas", "albaran_proveedor": "02. Albaranes"}
TIPOS_DOCUMENTO = {"factura": "01. Facturas", "factura_rectificativa": "01. Facturas",
                   "albaran": "02. Albaranes"}


@dataclass(frozen=True)
class DestinoDocumento:
    """Datos necesarios para localizar el mismo PDF y su carpeta de estado."""
    huella: str
    archivo: Path
    estado: str
    nif: str
    proveedor: str
    tipo: str
    anio: str
    fichero: str
    buzon: str = ""


def candidatos_visuales(fila):
    """Recupera únicamente candidatos explícitos conservados por el análisis."""
    candidatos = {}
    for dato in str(fila.get("observacion_visual") or "").split(" | "):
        campo, separador, valor = dato.partition(": ")
        if separador and campo in ("tipo_documento", "emisor_nif", "destinatario_nif",
                                   "emisor_nombre", "destinatario_nombre"):
            candidatos[campo] = valor.strip()
    return candidatos


def nombre_bu(valor):
    """Reconoce el identificador de BU sin interpretar coincidencias genéricas."""
    return "BERMUDEZULLOA" in compacto(str(valor or ""))


def pdf_archivado(fila, salida):
    """Comprueba que el PDF local pertenece al archivo generado y no cambió."""
    huella = fila.get("sha256") or ""
    if not re.fullmatch(r"[a-f0-9]{64}", huella):
        raise ValueError("Documento sin SHA-256 válido.")
    relativa = Path(fila.get("ruta_destino") or "")
    archivo = (salida / relativa).resolve()
    if (relativa.is_absolute() or ".." in relativa.parts or not relativa.parts
            or relativa.parts[0] not in CARPETAS.values()
            or archivo.suffix.lower() != ".pdf"
            or not archivo.is_relative_to(salida.resolve())
            or not archivo.is_file() or sha256(archivo) != huella):
        raise ValueError("El PDF archivado no coincide con el registro.")
    return huella, archivo


def vista_provisional(fila):
    """Usa propuestas para operar sin registrarlas como revisión humana."""
    original = fila
    clase = fila.get("clasificacion")
    candidatos = candidatos_visuales(fila)
    # Las propuestas se usan solo como datos provisionales de archivo. No se
    # escriben en la extracción ni se registran como revisión humana.
    if not str(fila.get("origen_analisis") or "").startswith(("Error API", "Sin análisis")):
        vista = dict(fila)
        from .revisiones import propuesta, normalizar_cambio
        for campo in ("emisor_nif", "destinatario_nif", "emisor_nombre", "destinatario_nombre",
                      "numero_documento", "fecha_documento", "base_imponible", "iva", "importe_total"):
            if vista.get(campo) in (None, "") and propuesta(fila, campo):
                try:
                    vista[campo] = normalizar_cambio(campo, propuesta(fila, campo))
                except ValueError:
                    pass
        lineas = []
        for original_linea in fila.get("lineas_materiales") or []:
            linea = dict(original_linea)
            for campo in ("referencia_material", "descripcion_material", "cantidad", "unidad", "referencia_albaran", "pedido_cliente_linea"):
                if linea.get(campo) in (None, "") and propuesta(original_linea, campo):
                    try:
                        linea[campo] = normalizar_cambio(campo, propuesta(original_linea, campo))
                    except ValueError:
                        pass
            lineas.append(linea)
        if lineas != (fila.get("lineas_materiales") or []):
            vista["lineas_materiales"] = lineas
        if vista.get("tipo_documento") not in TIPOS_DOCUMENTO and candidatos.get("tipo_documento") in TIPOS_DOCUMENTO:
            vista["tipo_documento"] = candidatos["tipo_documento"]
        if (clase in (None, "", "pendiente") and vista.get("tipo_documento") in ("factura", "factura_rectificativa", "albaran")
                and normalizar_nif(vista.get("destinatario_nif")) == NIF_PROPIO
                and normalizar_nif(vista.get("emisor_nif")) not in ("", NIF_PROPIO)):
            vista["clasificacion"] = "albaran_proveedor" if vista["tipo_documento"] == "albaran" else "factura_proveedor"
            vista["estado"] = "Clasificado - revisar"
        if vista != original:
            if vista.get("estado") == "Pendiente" and vista.get("clasificacion") in TIPOS_PROVEEDOR:
                vista["estado"] = "Clasificado - revisar"
            if vista.get("clasificacion") == "factura_proveedor" and not str(vista.get("validacion_importes") or "").startswith("Cuadra"):
                try:
                    base, iva, total = (Decimal(str(vista.get(c) or "").replace(",", ".")) for c in ("base_imponible", "iva", "importe_total"))
                    if all(n.is_finite() for n in (base, iva, total)) and abs(base + iva - total) <= Decimal(".02"):
                        vista["validacion_importes"] = "Cuadra (provisional)"
                except InvalidOperation:
                    pass
            return vista
    return original


def plan_proveedor(fila):
    """Selecciona la carpeta de estado del PDF sin cambiar la extracción."""
    clase = fila.get("clasificacion")
    estado = estado_documento_informe(fila)[0]
    if estado == "Duplicado" or clase in ("factura_propia", "albaran_propio", "otro"):
        return None
    candidatos = candidatos_visuales(fila)
    fila = vista_provisional(fila)
    clase = fila.get("clasificacion")
    estado = estado_documento_informe(fila)[0]
    tipo = (TIPOS_PROVEEDOR.get(clase) or TIPOS_DOCUMENTO.get(fila.get("tipo_documento"))
            or TIPOS_DOCUMENTO.get(candidatos.get("tipo_documento")))
    if not tipo:
        return None
    nif = normalizar_nif(fila.get("emisor_nif"))
    receptor = normalizar_nif(fila.get("destinatario_nif"))
    # Si hay evidencia de emisión por BU o de un receptor diferente, se excluye.
    if (nif == NIF_PROPIO or (not nif and normalizar_nif(candidatos.get("emisor_nif")) == NIF_PROPIO)
            or nombre_bu(fila.get("emisor_nombre")) or (not fila.get("emisor_nombre") and nombre_bu(candidatos.get("emisor_nombre")))
            or (receptor and receptor != NIF_PROPIO)):
        return None

    # No basta con que el nombre del archivo diga «Factura». Debe existir
    # evidencia de BU como destinatario o clasificación de proveedor.
    recibido = (clase in TIPOS_PROVEEDOR or receptor == NIF_PROPIO
                or nombre_bu(fila.get("destinatario_nombre"))
                or normalizar_nif(candidatos.get("destinatario_nif")) == NIF_PROPIO
                or nombre_bu(candidatos.get("destinatario_nombre")))
    if not recibido:
        return None

    huella = fila.get("sha256") or ""
    archivo = Path(".")  # Solo metadatos: no se lee ni se mueve ningún PDF.
    numero = str(fila.get("numero_documento") or "").strip()
    try:
        fecha = date.fromisoformat(str(fila.get("fecha_documento") or ""))
    except ValueError:
        fecha = None

    # El nombre temporal contiene una huella para no colisionar con otro PDF
    # cuando todavía no tenemos un número/fecha verificados.
    temporal = "Documento_" + huella + ".pdf"
    if not nif or receptor != NIF_PROPIO:
        return DestinoDocumento(huella, archivo, NO_IDENTIFICADAS, "", "", "", "", temporal)

    proveedor = nombre_seguro(fila.get("emisor_nombre") or nif)[:75] + " - " + nif
    if (procesable_con_avisos(fila, estado) and fila.get("estado_detalle") != "Detalle no analizado"
            and clase in TIPOS_PROVEEDOR and numero and fecha):
        fichero = nombre_seguro(numero) + "_" + fecha.isoformat() + ".pdf"
        return DestinoDocumento(huella, archivo, PROCESADAS, nif, proveedor, tipo, str(fecha.year), fichero)

    # La revisión tiene nombre determinista por hash. Evita colisiones incluso
    # si varios PDFs contienen el mismo número provisional.
    return DestinoDocumento(huella, archivo, REVISION, nif, proveedor, tipo,
                            str(fecha.year) if fecha else "Sin fecha", temporal)


def procesable_con_avisos(fila, estado):
    """Permite archivar dudas sin dar por válidos datos incompletos."""
    if estado not in ("Revisar", "Clasificado") or fila.get("estado_detalle") == "Detalle no analizado":
        return False
    if any(not str(fila.get(campo) or "").strip() for campo in
           ("emisor_nombre", "emisor_nif", "destinatario_nombre", "destinatario_nif",
            "numero_documento", "fecha_documento")):
        return False
    if fila.get("estado_versiones") in ("Versiones con diferencias", "Equivalencia por comprobar"):
        return False
    if fila.get("clasificacion") == "factura_proveedor" and not str(fila.get("validacion_importes") or "").startswith("Cuadra"):
        return False
    if fila.get("clasificacion") == "factura_proveedor" and any(
        fila.get(campo) in (None, "") for campo in ("base_imponible", "iva", "importe_total")
    ):
        return False
    lineas = fila.get("lineas_materiales") or []
    if not lineas or fila.get("tabla_completa_detalle") is not True:
        return False
    for linea in lineas:
        if not any(str(linea.get(k) or "").strip() for k in ("referencia_material", "descripcion_material")):
            return False
        try:
            if not Decimal(str(linea.get("cantidad")).replace(",", ".")).is_finite():
                return False
        except (InvalidOperation, ValueError):
            return False
    return True


def datos_publicables(fila, salida, archivo_verificado=None):
    """Envuelve el plan documental con verificación real de los bytes."""
    from dataclasses import replace
    datos = plan_proveedor(fila)
    if datos is None:
        return None
    if archivo_verificado is None:
        huella, archivo = pdf_archivado(fila, salida)
    else:
        archivo = Path(archivo_verificado)
        huella = fila.get("sha256") or ""
        if not re.fullmatch(r"[a-f0-9]{64}", huella) or sha256(archivo) != huella:
            raise ValueError("El contenido de SharePoint no coincide con la huella registrada.")
    return replace(datos, archivo=archivo, huella=huella)


def estado_y_carpeta(fila):
    """Única política usada por el HTML, sincronización y auditoría.
    El estado físico observado jamás sustituye el estado documental deseado.
    """
    estado, motivo = estado_documento_informe(fila)
    if estado == "Duplicado":
        return estado, motivo, DUPLICADAS
    datos = plan_proveedor(fila)
    if datos and datos.estado == PROCESADAS and estado in ("Pendiente", "Revisar"):
        return "Clasificado", motivo, PROCESADAS
    if (fila.get("clasificacion") not in ("factura_proveedor","factura_propia","albaran_proveedor","albaran_propio","otro")
            and fila.get("clasificacion_manual") not in ("factura","albaran","otro")):
        return "No identificada", motivo or "Falta identificar el tipo de documento", NO_IDENTIFICADAS
    if datos and datos.estado == NO_IDENTIFICADAS:
        return "No identificada", motivo or "Falta identificar fiscalmente al proveedor o destinatario", NO_IDENTIFICADAS
    if estado == "Revisar" and datos and datos.estado == PROCESADAS:
        return "Clasificado", motivo, PROCESADAS
    if estado == "Clasificado":
        if datos_completos(fila, datos):
            return estado, motivo, PROCESADAS
        estado, motivo = "Revisar", motivo or "Faltan datos necesarios para archivar"
    return estado_operativo(estado), motivo, REVISION


def datos_completos(fila, datos):
    return bool((datos and datos.estado == PROCESADAS)
                or fila.get("clasificacion") in ("factura_propia", "albaran_propio", "otro"))
