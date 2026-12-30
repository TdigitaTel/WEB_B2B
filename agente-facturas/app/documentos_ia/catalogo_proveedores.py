"""Datos maestros fiscales confirmados expresamente por Administración.

Un NIF de catálogo sirve para completar la identificación del emisor
cuando el nombre legal ya ha sido corroborado y BU es el destinatario
fiscal confirmado. No asigna un NIF a una simple propuesta de la IA,
a una factura emitida por BU ni a un nombre parecido. Nunca sustituye
un NIF leído distinto o uno corregido manualmente. El origen se conserva
en las exportaciones y en la memoria del proveedor.
"""

from datetime import date

from .configuracion import NIF_PROPIO
from .identidad import compacto, normalizar_nif

# Validado por el usuario a partir del pie de página de la factura.
PROVEEDORES_CONFIRMADOS = {
    "GEBOIBERICASAU": ("A58426255", "GEBO Ibérica, S.A.U."),
    "IBIDEFITTINGPLASTICSL": ("B54982723", "Ibide Fitting Plastic S.L."),
    "SUCESORESDEJUANEIZAGUIRRESA": ("A20062188", "Sucesores de Juan Eizaguirre, S.A."),
    "ETOOS": ("A20062188", "Sucesores de Juan Eizaguirre, S.A."),
    "POTERMICSA": ("A58868035", "Potermic, S.A."),
    "TEGASCASL": ("B36175727", "Tegasca, S.L."),
}
ALIAS_CONFIRMADOS = {"A20062188": {"ETOOS", "ETOOSTOILETSEATSOLUTIONS"}}
INCIDENCIA_NIF = "Identificación por nombre; falta NIF impreso en alguna parte"


def completar_nif_proveedor(fila):
    """Completa exclusivamente NIF ausente desde un nombre fiscal confirmado.

    No modifica los datos de extracción originales; se aplica sobre la
    copia que alimenta la interfaz, las exportaciones y SharePoint.
    Devuelve True si completó un identificador.
    """
    if (fila.get("estado") == "Duplicado contenido"
            or fila.get("clasificacion") not in ("factura_proveedor", "albaran_proveedor")
            or normalizar_nif(fila.get("destinatario_nif")) != NIF_PROPIO
            or fila.get("emisor_nif")
            or str(fila.get("origen_analisis") or "").startswith(("Error API", "Sin análisis"))):
        return False
    proveedor = PROVEEDORES_CONFIRMADOS.get(compacto(fila.get("emisor_nombre")))
    if not proveedor:
        return False
    nif, _ = proveedor
    # Si el análisis visual propuso otro NIF, debe decidirlo el usuario.
    for observacion in str(fila.get("observacion_visual") or "").split(" | "):
        if observacion.startswith("emisor_nif: "):
            if normalizar_nif(observacion.split(": ", 1)[1]) != nif:
                return False
    fila["emisor_nif"] = fila["cif_proveedor"] = nif
    fila["origen_nif_emisor"] = "Catálogo fiscal confirmado por el usuario (" + proveedor[1] + ")"
    motivo = str(fila.get("motivo") or "").replace(INCIDENCIA_NIF, "")
    fila["motivo"] = "; ".join(n.strip() for n in motivo.split(";") if n.strip())
    try:
        fecha = date.fromisoformat(str(fila.get("fecha_documento") or ""))
    except ValueError:
        fecha = None
    if (fila.get("estado") == "Clasificado - revisar" and not fila["motivo"]
            and fecha and fila.get("numero_documento") and fila.get("destinatario_nombre")
            and (fila.get("clasificacion") == "albaran_proveedor"
                 or str(fila.get("validacion_importes") or "").startswith("Cuadra"))):
        fila["estado"] = "Clasificado"
    return True


def completar_nombre_proveedor(fila):
    """Completa nombre fiscal ausente por NIF corroborado y dato maestro.

    El usuario ha confirmado la razón social que corresponde a ese NIF.
    Una propuesta visual compatible no requiere una segunda factura para
    validarla. No se sustituye un nombre corroborado ni un NIF dudoso.
    Solo elimina la incidencia de nombre; la fecha, los importes y demás
    verificaciones conservan sus propios estados.
    """
    if (fila.get("estado") == "Duplicado contenido"
            or fila.get("clasificacion") not in ("factura_proveedor", "albaran_proveedor")
            or normalizar_nif(fila.get("destinatario_nif")) != NIF_PROPIO
            or str(fila.get("origen_analisis") or "").startswith(("Error API", "Sin análisis"))):
        return False
    nif = normalizar_nif(fila.get("emisor_nif"))
    proveedor = next((p for p in PROVEEDORES_CONFIRMADOS.values() if p[0] == nif), None)
    if not proveedor:
        return False
    aliases = ALIAS_CONFIRMADOS.get(nif, set())
    nombre_actual = compacto(fila.get("emisor_nombre"))
    # Un nombre BU asociado a otro NIF, cuando BU ya es receptor, es
    # una contradicción de roles, no un nombre fiscal corroborado.
    nombre_bu_erroneo = "BERMUDEZULLOA" in nombre_actual
    if nombre_actual and nombre_actual not in aliases and not nombre_bu_erroneo:
        return False
    for observacion in str(fila.get("observacion_visual") or "").split(" | "):
        if observacion.startswith("emisor_nombre: "):
            if (compacto(observacion.split(": ", 1)[1]) not in {compacto(proveedor[1]), *aliases}
                    and not nombre_bu_erroneo):
                return False
    if nombre_actual:
        fila["emisor_nombre_extraido"] = fila.get("emisor_nombre_extraido") or fila["emisor_nombre"]
    fila["emisor_nombre"] = fila["proveedor"] = proveedor[1]
    fila["cif_proveedor"] = nif
    fila["origen_nombre_proveedor"] = "Catálogo fiscal confirmado por el usuario, NIF " + nif
    from .nombres_proveedores import sin_incidencia_nombre
    sin_incidencia_nombre(fila)
    return True

def corregir_roles_nombre(fila):
    """No permite que el nombre de BU se asigne a un NIF de proveedor distinto.

    El catálogo confirmado resuelve ETOOS y cualquier proveedor conocido.
    Para otros NIF se conserva la alerta específica, sin inventar el nombre.
    """
    if (fila.get("clasificacion") not in ("factura_proveedor", "albaran_proveedor")
            or normalizar_nif(fila.get("destinatario_nif")) != NIF_PROPIO
            or not normalizar_nif(fila.get("emisor_nif"))
            or normalizar_nif(fila.get("emisor_nif")) == NIF_PROPIO
            or "BERMUDEZULLOA" not in compacto(fila.get("emisor_nombre"))):
        return False
    if completar_nombre_proveedor(fila):
        return True
    fila["emisor_nombre_extraido"] = fila.get("emisor_nombre_extraido") or fila["emisor_nombre"]
    fila["emisor_nombre"] = fila["proveedor"] = ""
    if fila.get("estado") == "Clasificado":
        fila["estado"] = "Clasificado - revisar"
    from .nombres_proveedores import MOTIVO_NOMBRE
    notas = [n.strip() for n in str(fila.get("motivo") or "").split(";") if n.strip()]
    fila["motivo"] = "; ".join(dict.fromkeys([*notas, MOTIVO_NOMBRE]))
    return True
