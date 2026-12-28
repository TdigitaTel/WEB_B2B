"""Validación de cabeceras e importes.

Comprueba números, fechas e importes en el texto y aplica reglas para
distinguir facturas propias, de proveedor, albaranes y otros documentos.
Reconcilia importes solo con evidencia impresa y aritmética coherente.
"""

from __future__ import annotations

from decimal import Decimal
from decimal import InvalidOperation
from datetime import datetime
import re
import unicodedata

from .configuracion import NIF_PROPIO
from .identidad import (
    compacto,
    documento_tipo,
    evidencia_valida,
    validar_parte,
    validar_parte_visual,
)
from .lectura_pdf import pagina_texto


def fecha_normalizada(valor: str | None) -> str:
    """Convierte una fecha impresa a ISO sin inferir un año ausente.

    Admite ISO, DD/MM/AAAA, DD-MM-AAAA, DD.MM.AAAA y meses en español.
    Una fecha inválida o no interpretada queda vacía.
    """
    valor = str(valor or "").strip()
    for formato in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(valor, formato).date().isoformat()
        except ValueError:
            pass
    meses = ("enero febrero marzo abril mayo junio julio agosto septiembre "
             "octubre noviembre diciembre").split()
    match = re.fullmatch(r"(\d{1,2})\s+(?:de\s+)?([a-z]+)\s+(?:de\s+)?(\d{4})",
                         valor.lower())
    if match and match.group(2) in meses:
        try:
            return datetime(int(match.group(3)), meses.index(match.group(2)) + 1,
                            int(match.group(1))).date().isoformat()
        except ValueError:
            pass
    return ""


def decimal_impreso(valor: str | None) -> Decimal | None:
    """Interpreta importes europeos o anglosajones sin inventar decimales.

    Rechaza porcentajes, expresiones y separadores con interpretación ambigua.
    Admite formatos 1.250,00, 1,250.00, 1250,00 y 1250.
    """
    valor = str(valor or "").upper().strip()
    valor = re.sub(r"(EUR|USD|GBP|€|\$|£|\s)", "", valor)
    if not re.fullmatch(r"[-+]?\d[\d.,]*", valor):
        return None
    if "," in valor and "." in valor:
        separador = "," if valor.rfind(",") > valor.rfind(".") else "."
        miles = "." if separador == "," else ","
        valor = valor.replace(miles, "").replace(separador, ".")
    elif "," in valor or "." in valor:
        separador = "," if "," in valor else "."
        partes = valor.split(separador)
        if len(partes) == 2 and len(partes[-1]) in (1, 2):
            valor = ".".join(partes)
        elif len(partes) > 2 and all(len(p) == 3 for p in partes[1:]):
            valor = "".join(partes)
        else:
            return None
    try:
        numero = Decimal(valor)
        return numero if numero.is_finite() else None
    except InvalidOperation:
        return None


# Tokens numéricos completos, sin unir cifras de columnas o líneas distintas.
# Un espacio no separable puede formar parte del separador de miles.
PATRON_IMPORTE = re.compile(
    r"(?<![\w.,+\-/:])[-+]?(?:\d{1,3}(?:[\u00a0\u202f]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d+)*)(?![\w.,%/:-])(?![ \t]*%)"
)


def validar_importe(valor: str | None, original: str | None, texto: str) -> str:
    """Contrasta un importe normalizado con lo impreso en el documento.

    Comprueba tres cosas: el decimal propuesto coincide con el original, ese
    valor aparece como token numérico completo en el texto y su escala es
    válida. Así 8.540,18 y 8540,18 pueden ser el mismo importe sin unir dos
    columnas ni aceptar 40,00 dentro de 140,00 o un porcentaje de IVA.
    La asociación semántica con una etiqueta se verifica aparte en modo visual.
    """
    if valor is None or original is None:
        return ""
    observado = decimal_impreso(original)
    try:
        propuesto = Decimal(str(valor))
    except InvalidOperation:
        return ""
    if observado is None or not propuesto.is_finite() or observado != propuesto:
        return ""
    if abs(propuesto) >= Decimal("1000000000000000"):
        return ""
    if propuesto != propuesto.quantize(Decimal(".01")):
        return ""
    if not any(decimal_impreso(m.group()) == observado for m in PATRON_IMPORTE.finditer(texto)):
        return ""
    return format(propuesto, ".2f")


ETIQUETAS_IMPORTES = {
    "base_imponible": ("BASE", "BIMPONIBLE", "TAXABLE", "NETAMOUNT", "NETTOTAL"),
    "iva": ("IVA", "VAT", "CUOTA", "TAX"),
    "importe_total": ("TOTAL", "IMPORTEFACTURA", "MONTOFACTURA", "GRANDTOTAL", "INVOICEAMOUNT"),
    "importe_vencimiento": ("VENCIMIENTO", "DUE", "CUOTA", "IMPORTE", "AMOUNT"),
}


def etiqueta_presente(etiqueta: str, texto: str) -> bool:
    """Busca la etiqueta por palabras completas, no TOTAL dentro de SUBTOTAL."""
    def sin_marcas(valor: str) -> str:
        return "".join(c for c in unicodedata.normalize("NFKD", valor.upper())
                       if not unicodedata.combining(c))
    palabras = re.findall(r"\w+", sin_marcas(etiqueta))
    if not palabras:
        return False
    patron = r"(?<!\w)" + r"[^\w]+".join(map(re.escape, palabras)) + r"(?!\w)"
    return bool(re.search(patron, sin_marcas(texto)))


def importe_visual(datos: dict, texto: str, campo: str, original: str,
                   sufijo: str) -> tuple[str, str]:
    """Valida un importe visual por concepto, página y valor numérico.

    Recibe el JSON del modelo y los nombres de sus campos. Comprueba etiqueta
    y cifra en la página indicada, pero no pretende demostrar por sí solo la
    relación espacial: el modelo debe leerla en la imagen. Si falta evidencia
    o el OCR no confirma, devuelve un diagnóstico y no una cifra contable.
    """
    valor = datos.get(campo)
    if valor is None or valor == "":
        return "", f"{campo}: no extraído"
    etiqueta = str(datos.get("evidencia_" + sufijo) or "").strip()
    pagina = pagina_texto(texto, datos.get("pagina_" + sufijo))
    normalizada = compacto(etiqueta)
    valida = any(x in normalizada for x in ETIQUETAS_IMPORTES[campo])
    if campo == "importe_total" and any(x in normalizada for x in (
            "VENCIMIENTO", "DUE", "SUBTOTAL", "BASE", "TOTALIVA", "IVATOTAL", "TOTALVAT", "VATTOTAL", "CUOTA", "SALDO")):
        valida = False
    if not pagina or not valida or not etiqueta_presente(etiqueta, pagina):
        return "", f"{campo}: {valor} (etiqueta/página sin confirmar: {etiqueta or 'sin etiqueta'}, pág. {datos.get('pagina_' + sufijo) or '?'})"
    cantidad = validar_importe(valor, datos.get(original), pagina)
    if not cantidad:
        return "", f"{campo}: {valor} (cifra original/texto sin confirmar: {datos.get(original) or 'sin original'}, pág. {datos.get('pagina_' + sufijo) or '?'})"
    return cantidad, ""


def validar_y_clasificar(datos: dict, texto: str) -> dict:
    """Aplica reglas de negocio al JSON estructurado, sin confiar ciegamente en GPT.

    Verifica tipo, roles, NIF, número, fecha e importes contra el contenido.
    Los importes son opcionales para albaranes. Si faltan campos principales,
    queda en revisión, manteniendo el posible tipo en el informe. Para facturas
    exige confirmar el NIF propio en su papel correcto; si falta el NIF de la
    contraparte, permite archivar por nombre evidente marcado para revisión.
    Para albaranes admite nombres evidentes sin inventar NIF. Los abonos se
    tratan como facturas rectificativas.
    """
    from .partes_bu import completar,externos
    datos=completar(datos,texto)
    tipo = documento_tipo(datos, texto)
    validar_identidad = validar_parte_visual if datos.get("_modo_visual") else validar_parte
    emisor = validar_identidad(datos, texto, "emisor")
    cliente = validar_identidad(datos, texto, "destinatario")

    numero = str(datos.get("numero_documento") or "").strip()
    cita_numero = datos.get("evidencia_numero")
    if not (numero and any(c.isdigit() for c in numero)
            and evidencia_valida(cita_numero, texto)
            and compacto(numero) in compacto(cita_numero)):
        numero = ""

    fecha_original = datos.get("fecha_original")
    fecha = fecha_normalizada(fecha_original)
    if not fecha or fecha != datos.get("fecha_documento") or not evidencia_valida(fecha_original, texto):
        fecha = ""

    base = validar_importe(datos.get("base_imponible"), datos.get("base_original"), texto)
    iva = validar_importe(datos.get("iva"), datos.get("iva_original"), texto)
    total = validar_importe(datos.get("importe_total"), datos.get("total_original"), texto)
    moneda = str(datos.get("moneda") or "").upper()
    simbolos = {"EUR": "€", "USD": "$", "GBP": "£"}
    if (not re.fullmatch(r"[A-Z]{3}", moneda)
            or not (re.search(r"\b" + moneda + r"\b", texto.upper())
                    or (moneda in simbolos and simbolos[moneda] in texto))):
        moneda = ""

    notas = []
    clase = "pendiente"
    if tipo in ("factura", "factura_rectificativa", "albaran"):
        prefijo = "albaran" if tipo == "albaran" else "factura"
        evidencia_e = datos.get("evidencia_emisor_nif") if datos.get("_modo_visual") else datos.get("evidencia_emisor")
        evidencia_r = datos.get("evidencia_destinatario_nif") if datos.get("_modo_visual") else datos.get("evidencia_destinatario")
        distintas = (not (emisor["nif"] and cliente["nif"] and emisor["nif"] == cliente["nif"])
                     and bool(compacto(evidencia_e or datos.get("evidencia_emisor_nombre")))
                     and compacto(evidencia_e or datos.get("evidencia_emisor_nombre")) != compacto(evidencia_r or datos.get("evidencia_destinatario_nombre")))
        roles_ok = bool(datos.get("roles_claros") and distintas
                        and emisor["confirmado"] and cliente["confirmado"])
        # Para facturas exige el NIF propio, no solo el nombre. Para albaranes
        # puede faltar NIF impreso; la identificación nominal queda señalada.
        emisor_propio = emisor["propio"] and (prefijo == "albaran" or emisor["nif"] == NIF_PROPIO)
        cliente_propio = cliente["propio"] and (prefijo == "albaran" or cliente["nif"] == NIF_PROPIO)
        if datos.get('_conflicto_bu'):
            notas.append('Identidades contradictorias en el documento')
        elif roles_ok and tipo=='factura' and numero and fecha and externos(emisor,cliente,texto):
            clase='otro'
            tipo='factura_terceros'
        elif roles_ok and emisor_propio and not cliente["propio"]:
            clase = prefijo + ("_propio" if prefijo == "albaran" else "_propia")
        elif roles_ok and cliente_propio and not emisor["propio"] and (emisor["nombre"] or emisor["nif"]):
            clase = prefijo + "_proveedor"
            if (not emisor["nombre"] and emisor["nif"]=="B70270228"
                    and "GRUPOJGSCOM" in compacto(texto)):
                emisor["nombre"]="JGS Rent"
                notas.append("Nombre comercial por NIF y dominio. Verificar razón social")
            if not emisor["nombre"]:
                notas.append("Nombre del proveedor no corroborado; se agrupa por NIF")
        else:
            if emisor["nif"] and emisor["nif"] == cliente["nif"]:
                notas.append("Conflicto de identidad: mismo NIF en emisor y destinatario")
            else:
                notas.append("No se pudo confirmar emisor/destinatario de Bermúdez Ulloa")
        if clase != "pendiente" and (not numero or not fecha):
            notas.append("Número o fecha sin evidencia")
            # Conserva la dirección conocida en el CSV pero no la archiva como completa.
        if clase != "pendiente" and not cliente["nombre"]:
            notas.append("Nombre del destinatario no corroborado")
        if clase != "pendiente" and (not emisor["nif"] or not cliente["nif"]):
            notas.append("Identificación por nombre; falta NIF impreso en alguna parte")
    elif tipo in ("factura_proforma", "presupuesto", "pedido", "otro"):
        clase = "otro"
    else:
        notas.append("Tipo documental sin evidencia suficiente")

    if base != "" and iva != "" and total != "":
        diferencia = abs(Decimal(base) + Decimal(iva) - Decimal(total))
        revision_importes = "Cuadra" if diferencia <= Decimal(".02") else "Revisar: posible retención/ajuste"
    elif tipo in ("factura", "factura_rectificativa"):
        revision_importes = "Importes incompletos"
    elif tipo == "albaran" and total != "":
        revision_importes = "Albarán con importe; base/IVA no corroborados"
    else:
        revision_importes = "No aplica o sin precios"

    # No impedimos archivar una factura con identidad, fecha y número comprobados
    # porque un impuesto no figure explícitamente; el CSV pide revisar importes.
    estado = "Clasificado"
    if clase == "pendiente" or (clase != "otro" and (not numero or not fecha)):
        estado = "Pendiente"
    elif notas or (tipo in ("factura", "factura_rectificativa") and revision_importes != "Cuadra"):
        estado = "Clasificado - revisar"

    referencias = []
    for referencia in datos.get("numeros_albaran") or []:
        if isinstance(referencia, str) and len(compacto(referencia)) >= 3 and compacto(referencia) in compacto(texto):
            if referencia not in referencias:
                referencias.append(referencia)

    return {
        "tipo_documento": tipo, "clasificacion": clase, "estado": estado,
        "emisor_nombre": emisor["nombre"], "emisor_nif": emisor["nif"],
        "destinatario_nombre": cliente["nombre"], "destinatario_nif": cliente["nif"],
        "proveedor": emisor["nombre"] if clase.endswith("_proveedor") else "",
        "cif_proveedor": emisor["nif"] if clase.endswith("_proveedor") else "",
        "numero_documento": numero, "fecha_documento": fecha,
        "base_imponible": base, "iva": iva, "importe_total": total, "moneda": moneda,
        "numeros_albaran": " | ".join(referencias),
        "validacion_importes": revision_importes, "motivo": "; ".join(notas),
    }


def candidato_base_pendiente(resultado: dict) -> tuple[str, str, str] | None:
    """Recupera una base rechazada por etiqueta/página de un análisis visual.

    Solo actúa en facturas ya identificadas, con IVA y total validados y con
    la base ausente. Usa los dos registros de evidencia de la caché: el
    candidato visual y su diagnóstico con la etiqueta y página originales.
    No extrae candidatos de texto libre ni calcula importes que GPT no leyó.
    """
    if (resultado.get("tipo_documento") not in ("factura", "factura_rectificativa")
            or resultado.get("clasificacion") not in ("factura_propia", "factura_proveedor")
            or resultado.get("estado") != "Clasificado - revisar"
            or resultado.get("base_imponible")
            or not resultado.get("iva") or not resultado.get("importe_total")
            or resultado.get("validacion_importes") != "Importes incompletos"):
        return None
    diagnosticos = str(resultado.get("diagnostico_importes") or "").split(" | ")
    observaciones = str(resultado.get("observacion_visual") or "").split(" | ")
    for diagnostico in diagnosticos:
        m = re.fullmatch(
            r"base_imponible: (-?\d+(?:\.\d+)?) \(etiqueta/página sin confirmar: (.+), pág\. (\d+)\)",
            diagnostico)
        if m and f"base_imponible: {m[1]}" in observaciones:
            return m[1], m[2], m[3]
    return None


def reconciliar_base_visual(resultado: dict, texto: str) -> dict:
    """Revalida una base visual con el PDF local y una ecuación exacta.

    1. Recupera el candidato, la etiqueta y su página, sin llamar a la IA.
    2. Exige que el número completo aparezca en esa página, que la etiqueta
       exista y que base + IVA = total, exactamente al céntimo.
    3. Una etiqueta inequívoca ("Base imponible", "B.Imponible", etc.) permite
       confirmar la base con la misma política de evidencias del modo visual.
    4. Si el encabezado es ambiguo ("IVA", "Suma Total", etc.), acepta la
       base conciliada por coincidencia literal y aritmética (política BU).
       Conserva su procedencia; no la declara una lectura inequívoca.

    Devuelve un diccionario nuevo si mejora el registro, o el original si no
    puede corroborar la cifra. No modifica IVA, total, roles, número ni fecha.
    """
    candidato = candidato_base_pendiente(resultado)
    if candidato is None:
        return resultado
    valor, etiqueta, numero_pagina = candidato
    pagina = pagina_texto(texto, numero_pagina)
    cantidad = validar_importe(valor, valor, pagina)
    if not cantidad or not etiqueta_presente(etiqueta, pagina):
        return resultado
    try:
        base = Decimal(cantidad)
        iva = Decimal(str(resultado["iva"]))
        total = Decimal(str(resultado["importe_total"]))
        if not iva.is_finite() or not total.is_finite() or base + iva != total:
            return resultado
    except (InvalidOperation, ValueError):
        return resultado

    # La etiqueta explícita distingue una lectura directa de una conciliada.
    # No se añade a la lista de alias "IVA" o "Suma Total" como si fueran base.
    explicita = any(x in compacto(etiqueta) for x in ETIQUETAS_IMPORTES["base_imponible"])
    nuevo = dict(resultado, base_imponible=cantidad)
    notas = [n.strip() for n in str(nuevo.get("motivo") or "").split(";")
             if n.strip() and n.strip() != "Importes incompletos"]
    diagnosticos = [d for d in str(nuevo.get("diagnostico_importes") or "").split(" | ")
                    if d and not d.startswith("base_imponible:")]
    origen = f"pág. {numero_pagina}; etiqueta: {etiqueta}"
    if explicita:
        nuevo["validacion_importes"] = "Cuadra"
        nuevo["origen_base_imponible"] = f"Leída y validada localmente ({origen})"
        diagnosticos.append(f"Base confirmada: {cantidad} ({origen}); base + IVA = total")
        nuevo["observacion_visual"] = " | ".join(
            o for o in str(nuevo.get("observacion_visual") or "").split(" | ")
            if o and not o.startswith("base_imponible:"))
    else:
        nuevo["validacion_importes"] = "Cuadra (base conciliada)"
        nuevo["origen_base_imponible"] = f"Conciliada con cifra del PDF ({origen})"
        diagnosticos.append(f"Base conciliada: {cantidad} ({origen}); base + IVA = total; etiqueta ambigua aceptada por política BU")
    nuevo["motivo"] = "; ".join(notas)
    nuevo["diagnostico_importes"] = " | ".join(diagnosticos)
    nuevo["estado"] = "Clasificado" if not notas else "Clasificado - revisar"
    return nuevo


def aceptar_base_conciliada_previa(resultado: dict) -> dict:
    """Actualiza la política de revisión para bases ya conciliadas en caché.

    Solo acepta registros de la versión anterior con marca de conciliación,
    evidencia guardada de coincidencia con el PDF y la ecuación intacta.
    Elimina exclusivamente la advertencia del concepto de base. Si existen
    otras causas de revisión, conserva esas causas y el estado de revisión.
    No llama a OpenAI ni deduce valores que falten.
    """
    if (resultado.get("tipo_documento") not in ("factura", "factura_rectificativa")
            or resultado.get("clasificacion") not in ("factura_propia", "factura_proveedor")
            or resultado.get("estado") != "Clasificado - revisar"
            or resultado.get("validacion_importes") != "Cuadra (base conciliada; concepto por confirmar)"
            or not str(resultado.get("origen_base_imponible") or "").startswith("Conciliada con cifra del PDF")
            or "base + IVA = total" not in str(resultado.get("diagnostico_importes") or "")
            or "Base conciliada; confirmar su concepto" not in str(resultado.get("motivo") or "")):
        return resultado
    try:
        base, iva, total = (Decimal(str(resultado[c])) for c in
                            ("base_imponible", "iva", "importe_total"))
        if not all(n.is_finite() for n in (base, iva, total)) or base + iva != total:
            return resultado
    except (InvalidOperation, ValueError, KeyError):
        return resultado
    nuevo = dict(resultado, validacion_importes="Cuadra (base conciliada)")
    motivo = str(resultado.get("motivo", "")).replace("Base conciliada; confirmar su concepto", "")
    notas = [n.strip() for n in motivo.split(";") if n.strip()]
    nuevo["motivo"] = "; ".join(notas)
    nuevo["estado"] = "Clasificado - revisar" if notas else "Clasificado"
    nuevo["diagnostico_importes"] = str(resultado["diagnostico_importes"]) + " | Conciliación aceptada por política BU"
    return nuevo


def extraer_resultado_visual(datos: dict, texto: str) -> dict:
    """Valida la extracción multimodal y conserva campos con evidencia literal.

    Los valores visuales no corroborados se registran como observaciones
    candidatas, no se inventan ni se utilizan como claves fiscales definitivas.
    """
    datos = dict(datos, _modo_visual=True)
    # Validamos importes mediante la página y etiqueta específicas. Mantenemos
    # la extracción inicial como candidato para diagnóstico; no se archiva
    # como importe confirmado si la comprobación independiente ha fallado.
    originales = dict(datos)
    diagnosticos = []
    cantidades = {}
    for campo, original, sufijo in (
        ("base_imponible", "base_original", "base"),
        ("iva", "iva_original", "iva"),
        ("importe_total", "total_original", "total"),
        ("importe_vencimiento", "importe_vencimiento_original", "vencimiento"),
    ):
        cantidad, diagnostico = importe_visual(datos, texto, campo, original, sufijo)
        cantidades[campo] = cantidad
        if diagnostico and (campo != "importe_vencimiento" or originales.get(campo)):
            diagnosticos.append(diagnostico)
        if not cantidad:
            datos[campo] = None
    resultado = validar_y_clasificar(datos, texto)
    # El validador general también verifica los decimales. Estos ya han sido
    # comprobados contra la página respectiva.
    for campo in ("codigo_cliente", "comercial", "referencia_pedido", "forma_pago"):
        valor = str(datos.get(campo) or "").strip()
        resultado[campo] = valor if len(compacto(valor)) >= 2 and compacto(valor) in compacto(texto) else ""
    fecha_ven = fecha_normalizada(datos.get("fecha_vencimiento_original"))
    resultado["fecha_vencimiento"] = (fecha_ven if fecha_ven
        and fecha_ven == datos.get("fecha_vencimiento")
        and evidencia_valida(datos.get("fecha_vencimiento_original"), texto) else "")
    resultado["importe_vencimiento"] = cantidades["importe_vencimiento"]
    if (str(resultado.get("tipo_documento", "")).startswith("factura")
            and resultado.get("numero_documento")
            and any(compacto(resultado["numero_documento"]) == compacto(r) for r in
                    [resultado.get("referencia_pedido", "")] + (datos.get("numeros_albaran") or []))):
        resultado["numero_documento"] = ""
        resultado["estado"] = "Pendiente"
        resultado["motivo"] = ((resultado.get("motivo") or "") + "; El número coincide con una referencia, no se confirma").strip("; ")
    if resultado.get("tipo_documento") in ("factura", "factura_rectificativa"):
        resultado["diagnostico_importes"] = " | ".join(diagnosticos)
        if resultado.get("validacion_importes") != "Cuadra":
            resultado["motivo"] = ((resultado.get("motivo") or "") + "; " +
                                   resultado["validacion_importes"]).strip("; ")
    for campo in ("pagina_numero", "pagina_identidades"):
        valor = str(datos.get(campo) or "")
        resultado[campo] = valor if valor.isdigit() else ""
    # El modelo puede encontrar correctamente un dato en la imagen que el OCR
    # local no leyó. Conserva la sugerencia para revisión, no la convierte en
    # información confirmada sin evidencia.
    candidatos = []
    for campo in ("tipo_documento", "emisor_nombre", "emisor_nif", "destinatario_nombre",
                  "destinatario_nif", "numero_documento", "fecha_documento", "base_imponible",
                  "iva", "importe_total", "importe_vencimiento"):
        valor = str(originales.get(campo) if originales.get(campo) is not None else "").strip()
        if valor and (not resultado.get(campo) or (campo == "tipo_documento" and resultado.get(campo) == "desconocido")):
            candidatos.append(f"{campo}: {valor}")
    resultado["observacion_visual"] = " | ".join(candidatos)
    resultado["regla_documental"] = "Interpretación visual genérica del PDF"
    if resultado.get("base_imponible"):
        resultado["origen_base_imponible"] = "Leída y validada"
    return reconciliar_base_visual(resultado, texto)

# BU corroborar 1
