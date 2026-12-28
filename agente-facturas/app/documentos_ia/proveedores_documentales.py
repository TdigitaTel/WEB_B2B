"""Recupera dos formatos documentales confirmados por Administración.

Potermic usa Ventas - Envío; Tegasca imprime el CIF en texto legal
vertical y una tabla de factura con año abreviado. Las reglas reconocen
la evidencia del PDF, no su nombre, ni números de ejemplo fijos.
"""
from datetime import date
from decimal import Decimal
import json
import re
import subprocess

from .base_datos import SQL_GUARDAR_ANALISIS
from .configuracion import NIF_PROPIO, NOMBRE_PROPIO, VERSION_DETALLE
from .identidad import compacto, normalizar_nif, sin_acentos
from .lectura_pdf import pagina_texto
from .pedidos import extraer_pedidos_locales
from .validacion import decimal_impreso, fecha_normalizada

VERSION = "2026-12-22-plantillas-potermic-tegasca-v1"
POTERMIC = ("A58868035", "Potermic, S.A.")
TEGASCA = ("B36175727", "Tegasca, S.L.")
IMPORTE = r"[-+]?\d+(?:\.\d{3})*,\d{2}"


def unico(patron, texto):
    """Un campo repetido con distinto valor no permite confirmar una cifra."""
    valores = set(re.findall(patron, texto, re.I | re.M))
    return next(iter(valores)) if len(valores) == 1 else ""


def importes(base, iva, total):
    """Acepta únicamente las tres cifras impresas y conciliadas."""
    valores = tuple(decimal_impreso(x) for x in (base, iva, total))
    if None in valores or valores[0] + valores[1] != valores[2]:
        return {}
    return dict(zip(("base_imponible", "iva", "importe_total"),
                    (format(x, ".2f") for x in valores)))


def cabecera(nif, nombre, tipo, numero, fecha, origen_receptor, regla):
    return dict(tipo_documento=tipo, clasificacion=tipo + "_proveedor",
                emisor_nombre=nombre, emisor_nif=nif, proveedor=nombre, cif_proveedor=nif,
                destinatario_nombre=NOMBRE_PROPIO, destinatario_nif=NIF_PROPIO,
                origen_nif_destinatario=origen_receptor,
                numero_documento=numero, fecha_documento=fecha,
                origen_fecha_documento="Fecha impresa en cabecera de " + nombre,
                moneda="EUR", regla_documental=regla,
                origen_analisis="Regla documental local", estado="Clasificado", motivo="")


def reconocer_potermic(texto):
    """Distingue número de envío AV de su pedido interno PV y pedido BU SX.

    El receptor está identificado por el nombre exacto de la delegación y
    su dirección de Sanxenxo, no por el NIF de Potermic. El NIF BU procede
    de los datos maestros de la empresa; no se afirma que esté impreso.
    """
    pagina = pagina_texto(texto, "1")
    normal = sin_acentos(pagina)
    if not (re.search(r"(?im)^[ \t]*Ventas[ \t]*[-–][ \t]*Envio\s*$", normal)
            and re.search(r"(?i)\bPOTERMIC\s*,?\s*S\.?\s*A\.?\b", normal)
            and re.search(r"(?i)N[º°o.]?\s*Reg\.?\s*IVA\s+A58868035\b", normal)
            and re.search(r"(?im)^\s*BERMUDEZ\s+ULLOA[ \t]+SANXENXO(?=[ \t]{2,}|$)", normal)
            and re.search(r"(?im)^\s*LG\.?\s*FORXAN[ \t]+N[º°o.]?[ \t]*61(?=[ \t]{2,}|$)", normal)
            and re.search(r"(?im)^\s*36979[ \t]+SANXENXO(?=[ \t]{2,}|$)", normal)):
        return None
    numero = unico(r"^\s*Numero de envio\s+(AV\d+)\b", normal)
    fecha = fecha_normalizada(unico(r"^\s*Fecha del documento\s+(\d{1,2} de [a-z]+ de \d{4})\b", normal))
    if not numero or not fecha:
        return None
    fila = cabecera(*POTERMIC, "albaran", numero, fecha,
                    "Datos maestros BU: delegación Sanxenxo y dirección impresas (NIF no impreso)",
                    "Potermic: Ventas - Envío / Número de envío")
    fila.update(destinatario_nombre_extraido="BERMUDEZ ULLOA SANXENXO",
                codigo_cliente=unico(r"^\s*Venta a-N[º°o.]? cliente\s+(\d+)\b", normal))
    refs = extraer_pedidos_locales(texto, fila)
    fila["referencia_pedido"] = " | ".join(dict.fromkeys(r["referencia"] for r in refs))
    cifras = importes(
        unico(r"^\s*Base imponible\s+(" + IMPORTE + r")\s*$", normal),
        unico(r"^\s*Importe IVA\+RE\s*\(\d+(?:[.,]\d+)?%\)\s+(" + IMPORTE + r")\s*$", normal),
        unico(r"^\s*Total EUR IVA\+RE incl\.\s+(" + IMPORTE + r")\s*$", normal))
    if cifras:
        fila.update(cifras, validacion_importes="Cuadra (albarán valorado)",
                    origen_base_imponible="Resumen fiscal impreso de Potermic")
    else:
        fila.update(estado="Clasificado - revisar", motivo="Resumen fiscal del albarán sin conciliación",
                    validacion_importes="Importes incompletos")
    return fila


def fecha_tegasca(literal, texto):
    """Año abreviado: se corrobora el siglo con años completos de albaranes."""
    fecha = fecha_normalizada(literal)
    if fecha:
        return fecha
    m = re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{2})", literal)
    if not m:
        return ""
    anios = {a for a in re.findall(r"(?i)\b(?:ALBARAN|LBARAN)\s+[A-Z0-9/-]+\s+FECHA\s+\d{1,2}/\d{1,2}/(\d{4})", texto)
             if a[-2:] == m[3]}
    if len(anios) == 1:
        return fecha_normalizada(f"{m[1]}/{m[2]}/{next(iter(anios))}")
    return ""


def importes_tegasca(texto):
    """Lee el bloque fiscal (no vencimiento); rechaza cifras OCR discordantes.

    El valor de base se reconoce en la tabla de totales; un bruto repetido
    solo se acepta cuando coincide con la base. El importe de IVA debe
    estar junto al porcentaje y el total debe ser el último de esa fila.
    """
    lineas = texto.splitlines()
    for i, linea in enumerate(lineas):
        etiqueta = compacto(linea)
        if not ("BRUTO" in etiqueta and "BASEIMPONIBLE" in etiqueta and "IMPORTE" in etiqueta and etiqueta.endswith("TOTAL")):
            continue
        siguiente = next((l for l in lineas[i+1:i+4] if l.strip(" \t|_=-")), "")
        # En esta plantilla sin portes ni recargo aparecen, en orden,
        # bruto (puede estar mal leído), base, tipo IVA, cuota y total.
        tokens = re.findall(r"(?<![\d.,])[-+]?\d+(?:\.\d{3})*,\d{1,2}(?![\d.,])", siguiente)
        if len(tokens) != 5:
            continue
        bruto, base, porcentaje, iva, total = tokens
        tasa, b, i_v = map(decimal_impreso, (porcentaje, base, iva))
        if (tasa is None or b is None or i_v is None or not 0 <= tasa <= 100
                or abs(b * tasa / 100 - i_v) > Decimal(".01")):
            continue
        # El bruto puede tener un decimal perdido por OCR; no se usa
        # como base. No se calcula el total faltante ni se usa vencimiento.
        return importes(base, iva, total)
    return {}


def reconocer_tegasca(texto):
    """CIF legal vertical, cliente y cabecera factura con valores debajo."""
    normal = sin_acentos(pagina_texto(texto, "1"))
    firma = (re.search(r"(?i)\bTEGASCA\s*,?\s*S\.?\s*L\.?\b", normal)
             or re.search(r"(?i)\btegasca\s*@\s*tegasca\.com\b", normal))
    if not firma or not re.search(r"(?i)\bB[.\- ]?36[.\- ]?175[.\- ]?727\b", normal):
        return None
    # El OCR de esta factura confunde I/1, pero la razón social y el
    # identificador fiscal en SU bloque son inequívocos. No se corrigen
    # otros caracteres ni otros NIF por similitud.
    nombre_bu = re.search(r"(?i)SUMINISTROS\s+BERMUDEZ\s+ULLOA\s+S\.?\s*L\.?", normal)
    if not nombre_bu:
        return None
    bloque = normal[nombre_bu.start():nombre_bu.start()+900]
    receptor = re.search(r"(?i)B[1I]5794092\b", bloque)
    if not receptor:
        return None
    tabla = re.search(r"(?im)^\s*FACTURA[ \t|]+FECHA[ \t|]+CODIGO[ \t]+CLIENTE[ \t|]*\n"
                      r"[ \t|]*([A-Z]+[ \t]+\d+)[ \t|]+(\d{1,2}/\d{1,2}/(?:\d{4}|\d{2}))[ \t|]+(\d+)\b", normal)
    if not tabla:
        return None
    fecha = fecha_tegasca(tabla[2], normal)
    if not fecha:
        return None
    fila = cabecera(*TEGASCA, "factura", " ".join(tabla[1].split()), fecha,
                    "NIF propio en bloque de cliente; I/1 OCR corroborado por razón social"
                    if receptor.group().upper() != NIF_PROPIO else "NIF impreso en bloque cliente",
                    "Tegasca: CIF legal y tabla Factura / Fecha / Código cliente")
    fila.update(codigo_cliente=tabla[3], origen_nif_emisor="CIF de Tegasca impreso en margen legal",
                numeros_albaran=" | ".join(dict.fromkeys(re.findall(
                    r"(?i)\b(?:ALBARAN|LBARAN)\s+([A-Z0-9/-]+)\s+FECHA", normal))))
    cifras = importes_tegasca(normal)
    if cifras:
        fila.update(cifras, validacion_importes="Cuadra", origen_base_imponible="Tabla fiscal de Tegasca impresa")
    else:
        fila.update(estado="Clasificado - revisar", motivo="Importes de la factura sin conciliación: lectura OCR del resumen fiscal",
                    validacion_importes="Importes incompletos")
    return fila


def detalle_potermic(texto, fila):
    """Extrae todas las filas de esta tabla textual si suman la base impresa."""
    if fila.get("validacion_importes") != "Cuadra (albarán valorado)":
        return None
    if re.search(r"(?m)^--- PÁGINA [2-9]\d* ---", texto):
        return None
    pagina = pagina_texto(texto, "1")
    tabla = re.search(r"(?im)^\s*N[º°o.]?\s+Descripcion\s+Cantidad\s+Precio\s+%\s*Dto\.\s+Importe\s*$", sin_acentos(pagina))
    if not tabla:
        return None
    fin = re.search(r"(?im)^\s*Base imponible\s+", pagina[tabla.end():])
    if not fin:
        return None
    lineas = []
    total = Decimal(0)
    for l in pagina[tabla.end():tabla.end()+fin.start()].splitlines():
        if not l.strip(" \t|_=-"):
            continue
        m = re.fullmatch(r"\s*([A-Z0-9./_-]+)\s{2,}(.+?)\s{2,}([-+]?\d+(?:[.,]\d+)?)\s+"
                         r"([A-Z]{1,6})\s+(" + IMPORTE + r")\s+(\d+(?:[.,]\d+)?)\s+(" + IMPORTE + r")\s*", l)
        if not m:
            return None
        cantidad = decimal_impreso(m[3])
        neto = decimal_impreso(m[7])
        if cantidad is None or neto is None:
            return None
        total += neto
        lineas.append(dict(referencia_material=m[1], descripcion_material=m[2], cantidad=format(cantidad,"f"),
                           cantidad_original=m[3], unidad=m[4], pagina="1", referencia_albaran="",
                           pedido_cliente_linea=fila.get("referencia_pedido") or ""))
    if not lineas or total != Decimal(fila["base_imponible"]):
        return None
    return dict(lineas=lineas, tabla_completa=True, motivo="", pedidos_cliente=extraer_pedidos_locales(texto, fila))


def reconocer(texto):
    return reconocer_potermic(texto) or reconocer_tegasca(texto)


def revalidar_proveedor(fila, archivo, db, modelo, lector, ocr_total=False):
    """Revalida una sola vez por versión, con OCR fino solo para Tegasca.

    Conserva la extracción IA original y las revisiones manuales. Las
    reglas se aplican antes del archivo y después de recuperar la caché.
    """
    if fila.get("clasificacion") in ("factura_propia", "albaran_propio"):
        return False
    if normalizar_nif(fila.get("destinatario_nif")) not in ("", NIF_PROPIO):
        return False
    pista = compacto(str(fila.get("emisor_nombre") or "") + str(fila.get("observacion_visual") or ""))
    objetivo = ("POTERMIC" in pista or "TEGASCA" in pista
                or fila.get("emisor_nif") in (POTERMIC[0], TEGASCA[0]))
    if not objetivo and fila.get("estado") not in ("Pendiente", "Clasificado - revisar") and fila.get("clasificacion") != "otro":
        return False
    clave = (fila["sha256"], modelo, VERSION + ("-ocr" if ocr_total else ""))
    guardado = db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?", clave).fetchone()
    if guardado:
        regla = json.loads(guardado[0])
    else:
        try:
            texto, metodo = lector(archivo, ocr_total=ocr_total)
            regla = reconocer(texto)
            # La primera lectura puede omitir o alterar cifras del escaneo.
            # Solo se intenta la segunda en un documento Tegasca reconocido.
            es_tegasca = ((regla and regla["emisor_nif"] == TEGASCA[0])
                          or "TEGASCA" in pista or "TEGASCA" in compacto(texto))
            if es_tegasca and (not regla or regla["estado"] != "Clasificado"):
                try:
                    fino, _ = lector(archivo, ocr_total=True, escala_ocr=3600)
                    mejor = reconocer_tegasca(fino)
                    misma = (not regla or (mejor and mejor["numero_documento"] == regla["numero_documento"]
                                           and mejor["fecha_documento"] == regla["fecha_documento"]))
                    if mejor and misma and (not regla or mejor["estado"] == "Clasificado"):
                        regla, texto, metodo = mejor, fino, "OCR alta resolución"
                except (ValueError, OSError, subprocess.SubprocessError):
                    pass
            if regla and normalizar_nif(fila.get("emisor_nif")) not in ("", regla["emisor_nif"]):
                return False
            if regla:
                regla["metodo_lectura"] = metodo
                if regla["emisor_nif"] == POTERMIC[0]:
                    d = detalle_potermic(texto, regla)
                    if d:
                        from .materiales import guardar_detalle_conjunto
                        guardar_detalle_conjunto(db, fila["sha256"], modelo, d, texto, regla, reemplazar=True)
            db.execute(SQL_GUARDAR_ANALISIS, (*clave, json.dumps(regla or {}, ensure_ascii=False), "{}"))
            db.commit()
        except (ValueError, OSError, subprocess.SubprocessError):
            return False
    if not regla:
        return False
    if normalizar_nif(fila.get("emisor_nif")) not in ("", regla["emisor_nif"]):
        return False
    # Las reglas prueban qué número es el del documento. Los campos que
    # la regla no verifica siguen siendo los de la extracción original.
    if (regla.get("estado") != "Clasificado" and fila.get("estado") == "Clasificado"
            and fila.get("clasificacion") == regla["clasificacion"]
            and fila.get("numero_documento") == regla["numero_documento"]):
        return False
    fila.update(regla)
    return True
