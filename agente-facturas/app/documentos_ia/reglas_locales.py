"""Reconocimiento documental sin IA.

Reconoce disposiciones de cabecera y roles verificables en documentos.
Complementa resultados anteriores sin repetir una petición a OpenAI.
"""

from __future__ import annotations

from decimal import Decimal
import re

from .configuracion import NIF_PROPIO, NOMBRE_PROPIO
from .identidad import compacto, normalizar_nif, sin_acentos
from .validacion import decimal_impreso, fecha_normalizada


PATRON_NIF = r"(?:ES[ \t]*)?(?:[A-Z]\d{7}[A-Z0-9]|\d{8}[A-Z])"


PATRON_FECHA = r"(?:\d{1,2}[./-]\d{1,2}[./-]\d{4}|\d{4}-\d{2}-\d{2})"


def cabecera_documento(texto: str) -> str:
    """Conserva la primera página hasta el encabezado de detalle de productos.

    No interpreta una referencia a un albarán en las líneas como título.
    Devuelve texto original (mayúsculas/nombres y espacios de columnas intactos).
    """
    pagina = re.split(r"(?m)^--- PÁGINA [2-9]\d* ---", texto, maxsplit=1)[0]
    pagina = "\n".join(pagina.splitlines()[:100])
    detalle = re.search(r"(?im)^[ \t]*REFERENCIA[ \t]+DESCRIPCI[ÓO]N\b", pagina)
    return pagina[:detalle.start()] if detalle else pagina


def primer_valor(patron: str, texto: str) -> str:
    """Devuelve una coincidencia solo si el campo etiquetado es inequívoco."""
    valores = {v.strip() for v in re.findall(patron, texto, re.I | re.M) if v.strip()}
    return next(iter(valores)) if len(valores) == 1 else ""


def titulo_y_numero(cabecera: str) -> tuple[str, str, str]:
    """Busca el título y el número impresos juntos o en líneas consecutivas.

    Devuelve tipo, número y resto de la línea (útil para cliente en otra columna).
    Rechaza referencias de albarán/pedido como número de factura y fechas.
    Si hay dos números diferentes en cabecera, devuelve vacío.
    """
    texto = sin_acentos(cabecera)
    # El marcador de tipo debe aparecer al principio de línea. El formato
    # alternativo N.º de factura también se acepta; nunca se usa el filename.
    patrones = [
        r"^[ \t]*(?P<tipo>FACTURA[ \t]+RECTIFICATIVA|FACTURA|ALBARAN)"
        r"(?:[ \t]*(?:N[º°o.]|NUM(?:ERO)?\.?)[ \t.:]*)?"
        r"[ \t:]+(?P<numero>[A-Z0-9][A-Z0-9./_-]*)(?P<resto>[^\n]*)",
        r"^[ \t]*(?:N[º°o.]|NUMERO)[ \t]*(?:DE[ \t]+)?"
        r"(?P<tipo>FACTURA|ALBARAN)[ \t:]+(?P<numero>[A-Z0-9][A-Z0-9./_-]*)(?P<resto>[^\n]*)",
        r"^[ \t]*(?P<tipo>FACTURA|ALBARAN)[ \t:]*\n[ \t]*"
        r"(?:N[º°o.]?[ \t.:]*)?(?P<numero>[A-Z0-9][A-Z0-9./_-]*)(?P<resto>[^\n]*)",
    ]
    opciones = {}
    for patron in patrones:
        for m in re.finditer(patron, texto, re.I | re.M):
            n = m.group("numero")
            t = m.group("tipo").upper()
            if not any(c.isdigit() for c in n) or fecha_normalizada(n):
                continue
            if t.startswith("FACTURA") and re.match(r"^(?:AL|PED|REF)[/-]", n, re.I):
                continue
            clase = "albaran" if t == "ALBARAN" else ("factura_rectificativa" if "RECTIFICATIVA" in t else "factura")
            opciones[(clase, n)] = m.group("resto")
    if len(opciones) == 1:
        (tipo, numero), resto = next(iter(opciones.items()))
        return tipo, numero, resto
    return "", "", ""


def razon_social_visible(nombre: str) -> bool:
    """Reconoce razones sociales explícitas y descarta etiquetas/direcciones.

    Solo se usa como apoyo para identificar nombres situados en otra columna.
    No obliga a que todos los clientes tengan forma societaria: si no se
    reconoce el nombre, se conserva su NIF y se solicita revisión.
    """
    nombre = nombre.strip()
    if not 3 <= len(nombre) <= 120 or len(re.findall(r"\d", nombre)) > 2:
        return False
    if re.search(r"^(?:CIF|NIF|CLIENTE|FECHA|FACTURA|DIRECCION|COMERCIAL|REFERENCIA|DELEGACIONES)[ \t]*:"
                 r"|^(?:POLIGONO|CALLE|AVENIDA)[ \t]", sin_acentos(nombre), re.I):
        return False
    return bool(re.search(r"(?:\bS[ .]*L(?:[ .]*U)?|\bS[ .]*A(?:[ .]*U)?|\bS[ .]*C)[ .]*$", nombre, re.I))


def nombre_cliente_bu(bloque: str, resto_titulo: str) -> str:
    """Recupera el nombre del bloque derecho sin confundir el comercial asignado.

    Prefiere la razón social que comparte la línea del título. Si el PDF
    separa columnas, acepta una única razón social en la cabecera del cliente.
    """
    candidato = resto_titulo.strip()
    if razon_social_visible(candidato):
        return candidato
    candidatos = set()
    for linea in bloque.splitlines()[:18]:
        for fragmento in re.split(r" {3,}|\t+", linea.strip()):
            if razon_social_visible(fragmento) and "BERMUDEZULLOA" not in compacto(fragmento):
                candidatos.add(fragmento.strip())
    return next(iter(candidatos)) if len(candidatos) == 1 else ""


def importes_etiquetados(texto: str) -> dict:
    """Extrae solo importes explícitos en etiquetas inequívocas de total/base/IVA.

    No toma un importe de vencimiento, una línea de producto ni un porcentaje
    como total de factura; deja vacío el valor si el formato no es verificable.
    """
    patrones = {
        "base_imponible": r"^[ \t]*(?:TOTAL[ \t]+)?BASE[ \t]+IMPONIBLE[ \t:]+",
        "iva": r"^[ \t]*(?:TOTAL[ \t]+IVA|IMPORTE[ \t]+IVA)[ \t:]+",
        "importe_total": r"^[ \t]*(?:TOTAL[ \t]+FACTURA|IMPORTE[ \t]+TOTAL|TOTAL[ \t]+A[ \t]+PAGAR)[ \t:]+",
    }
    resultado = {}
    for campo, patron in patrones.items():
        literal = primer_valor(patron + r"([-+]?\d[\d.,]*)(?![\d.,%])", texto)
        decimal = decimal_impreso(literal)
        if decimal is not None and abs(decimal) < Decimal("1000000000000000"):
            if decimal == decimal.quantize(Decimal(".01")):
                resultado[campo] = format(decimal, ".2f")
    return resultado


def completar_regla(resultado: dict, texto: str, anterior: dict | None) -> dict:
    """Fusiona una regla de roles explícita con información ya validada.

    Reutiliza únicamente datos de la misma huella y contenido. Los campos
    identificados por la regla tienen prioridad. El número de una referencia
    de pedido o albarán no se transforma en número de factura.
    """
    anterior = anterior or {}
    tipo = resultado["tipo_documento"]
    if tipo and anterior.get("tipo_documento") == tipo:
        numero_anterior = anterior.get("numero_documento", "")
        if (not resultado.get("numero_documento") and numero_anterior
                and compacto(numero_anterior) in compacto(texto)
                and not (tipo.startswith("factura") and
                         (re.match(r"^(?:AL|PED|REF)[/-]", numero_anterior, re.I)
                          or compacto(numero_anterior) == compacto(resultado.get("referencia_pedido"))))):
            resultado["numero_documento"] = numero_anterior
        if not resultado.get("fecha_documento") and anterior.get("fecha_documento"):
            resultado["fecha_documento"] = anterior["fecha_documento"]
    if (not resultado.get("destinatario_nombre") and anterior.get("destinatario_nombre")
            and anterior.get("destinatario_nif") == resultado.get("destinatario_nif")
            and compacto(anterior["destinatario_nombre"]) in compacto(texto)):
        resultado["destinatario_nombre"] = anterior["destinatario_nombre"]
    for campo in ("base_imponible", "iva", "importe_total", "moneda"):
        if not resultado.get(campo) and anterior.get(campo):
            resultado[campo] = anterior[campo]
    importes_explicitos = importes_etiquetados(texto)
    for campo, valor in importes_explicitos.items():
        if not resultado.get(campo):
            resultado[campo] = valor
    # Si el único importe visto es el de una cuota, no confirmamos que
    # corresponda al total de factura, aunque el modelo anterior lo propusiera.
    if (resultado.get("importe_vencimiento") and
            resultado.get("importe_total") == resultado["importe_vencimiento"] and
            not importes_explicitos.get("importe_total")):
        resultado["importe_total"] = ""
    for campo in ("base_imponible", "iva", "importe_total", "moneda"):
        resultado.setdefault(campo, "")
    if not resultado["moneda"] and ("€" in texto or re.search(r"\bEUR\b", texto)):
        resultado["moneda"] = "EUR"
    notas = []
    if not tipo:
        notas.append("Tipo documental sin confirmar")
    if not resultado.get("destinatario_nombre"):
        notas.append("Nombre del cliente no identificado; NIF confirmado")
    if not resultado.get("numero_documento"):
        notas.append("Número de documento no confirmado; no se usa el nombre del PDF ni una referencia")
    if not resultado.get("fecha_documento"):
        notas.append("Fecha de emisión no confirmada")
    if all(resultado[c] != "" for c in ("base_imponible", "iva", "importe_total")):
        diferencia = abs(Decimal(resultado["base_imponible"]) + Decimal(resultado["iva"])
                         - Decimal(resultado["importe_total"]))
        resultado["validacion_importes"] = "Cuadra" if diferencia <= Decimal(".02") else "Revisar: posible retención/ajuste"
    elif tipo.startswith("factura"):
        resultado["validacion_importes"] = "Importes incompletos"
    else:
        resultado["validacion_importes"] = "No aplica o sin precios"
    if tipo.startswith("factura") and resultado["validacion_importes"] != "Cuadra":
        notas.append(resultado["validacion_importes"])
    resultado["estado"] = ("Pendiente" if not tipo or not resultado.get("numero_documento") or not resultado.get("fecha_documento")
                           else "Clasificado - revisar" if notas else "Clasificado")
    resultado["motivo"] = "; ".join(notas)
    return resultado


def reconocer_plantilla_bu(texto: str, anterior: dict | None = None) -> dict | None:
    """Identifica facturas propias del formato EXIT de Bermúdez Ulloa.

    Exige cabecera de delegaciones, razón social propia y NIF en el mismo
    bloque, título y NIF/DNI del cliente distinto al nuestro. Lee campos en
    columnas o en bloques de etiquetas/valores. No confunde el código de
    cliente o el comercial con su nombre ni con el número de documento.

    Devuelve datos estructurados verificables, o None cuando esta plantilla
    no coincide. No utiliza OpenAI.
    """
    cabecera = cabecera_documento(texto)
    cabecera_norm = sin_acentos(cabecera)
    firma = re.search(
        r"(?im)^[ \t]*SUMINISTROS[ \t]+BERMUDEZ[ \t]+ULLOA[ \t,]+S[ .]*L[ .]*"
        r"[ \t]+(?:CIF|NIF)[ \t:]*B15794092\b",
        cabecera_norm,
    )
    if not firma:
        return None
    previo = cabecera_norm[:firma.start()]
    if "DELEGACIONES" not in previo.upper() and len(re.findall(r"@bermudezulloa\.es\b", previo, re.I)) < 2:
        return None
    if re.search(r"(?im)^[ \t]*(?:FACTURA|INVOICE)[ \t]+\d", previo):
        return None
    bloque = cabecera[firma.end():]
    tipo, numero, resto = titulo_y_numero(bloque)
    rectificada = re.search(r"(?im)^\s*FACTURA\s+RECTIFICADA\s*:", bloque)
    serie = re.search(r"(?im)^[ \t]*FACTURA[ \t:]+R[ \t]*(\d+)\b([^\n]*)", bloque)
    if serie and rectificada and serie.start() < rectificada.start():
        tipo, numero, resto = "factura_rectificativa", "R " + serie[1], serie[2]
    if not tipo:
        return None
    fecha_original = primer_valor(r"^[ \t]*FECHA[ \t:]+(" + PATRON_FECHA + r")\b", bloque)
    codigo = primer_valor(r"^[ \t]*CLIENTE[ \t:]+(\d{2,12})\b", bloque)
    cliente_nif = primer_valor(r"^[ \t]*CIF[ \t]*/[ \t]*DNI[ \t:]+(" + PATRON_NIF + r")\b", bloque)

    # Poppler u OCR pueden devolver primero todas las etiquetas y después
    # sus valores. Solo se recuperan cuando están en el orden observado.
    vertical = re.search(r"(?im)^[ \t]*FECHA[ \t:]*\n[ \t]*CLIENTE[ \t:]*\n"
                         r"[ \t]*CIF[ \t]*/[ \t]*DNI[ \t:]*\n[ \t]*("
                         + PATRON_FECHA + r")[ \t]*\n[ \t]*(\d{2,12})[ \t]*\n[ \t]*("
                         + PATRON_NIF + r")\b", bloque)
    if vertical:
        fecha_original = fecha_original or vertical.group(1)
        codigo = codigo or vertical.group(2)
        cliente_nif = cliente_nif or vertical.group(3)
    cliente_nif = normalizar_nif(cliente_nif)
    if not cliente_nif or cliente_nif == NIF_PROPIO:
        return None
    if not re.search(r"(?im)^[ \t]*COMERCIAL[ \t:]", bloque):
        return None
    comercial = primer_valor(r"^[ \t]*COMERCIAL[ \t:]+([^\n]+)", bloque)
    comercial = re.split(r" {3,}|\t+", comercial.strip())[0] if comercial else ""
    if comercial and len(comercial) > 80:
        comercial = ""
    if not comercial:
        comercial = primer_valor(r"^[ \t]*COMERCIAL[ \t:]*\n[ \t]*([^\n]{2,80})", bloque)
    referencias = sorted(set(re.findall(r"(?i)\bALBAR[ÁA]N[ \t]+([A-Z0-9][A-Z0-9./-]{2,})[ \t]+FECHA\b", texto)))
    referencias = list(dict.fromkeys(referencias + albaranes_exit(texto)))
    resultado = {
        "tipo_documento": tipo,
        "clasificacion": "albaran_propio" if tipo == "albaran" else "factura_propia",
        "emisor_nombre": NOMBRE_PROPIO, "emisor_nif": NIF_PROPIO,
        "destinatario_nombre": nombre_cliente_bu(bloque, resto),
        "destinatario_nif": cliente_nif, "codigo_cliente": codigo,
        "comercial": comercial, "numero_documento": numero,
        "fecha_documento": fecha_normalizada(fecha_original),
        "proveedor": "", "cif_proveedor": "", "numeros_albaran": " | ".join(referencias),
        "regla_documental": "Cabecera EXIT Bermúdez Ulloa",
    }
    return completar_regla(resultado, texto, anterior)


def reconocer_tabla_cliente(texto: str, anterior: dict | None = None) -> dict | None:
    """Identifica una factura de proveedor con NIF del cliente en tabla.

    Separa el bloque fiscal del emisor del campo explícito NIF del cliente.
    Reconoce el orden de etiquetas/valores (NIF, divisa, fecha de factura).
    No asigna AL/... como número de factura ni toma el importe de vencimiento
    como total. Si falta número, conserva la dirección como dato estructurado
    y mantiene el PDF en revisión.
    """
    cabecera = cabecera_documento(texto)
    etiqueta = re.search(r"(?im)^[^\n]*\bNIF[ \t]+DEL[ \t]+CLIENTE\b[^\n]*\bFECHA[ \t]+DE[ \t]+FACTURA\b[^\n]*", cabecera)
    if not etiqueta:
        return None
    anterior_cabecera = cabecera[:etiqueta.start()]
    siguientes = "\n".join(cabecera[etiqueta.end():].splitlines()[:5])
    # El NIF debe estar en la fila/primera columna de valores de esa tabla.
    receptor = re.search(r"(?im)^[ \t]*(" + PATRON_NIF + r")[ \t]+([A-Z]{3})\b", siguientes)
    if not receptor or normalizar_nif(receptor.group(1)) != NIF_PROPIO:
        return None
    # Nombre de razón social justo encima del NIF emisor, o juntos en línea.
    pares = []
    for m in re.finditer(r"(?im)^[ \t]*([^\n]{3,120})\n[ \t]*(?:NIF|CIF)[ \t:]*(" + PATRON_NIF + r")\b",
                         anterior_cabecera):
        nombre, nif = m.group(1).strip(), normalizar_nif(m.group(2))
        if razon_social_visible(nombre) and nif and nif != NIF_PROPIO:
            pares.append((nombre, nif))
    for m in re.finditer(r"(?im)^[ \t]*([^\n]{3,120}?)[ \t]+(?:NIF|CIF)[ \t:]*(" + PATRON_NIF + r")\b",
                         anterior_cabecera):
        nombre, nif = m.group(1).strip(), normalizar_nif(m.group(2))
        if razon_social_visible(nombre) and nif and nif != NIF_PROPIO:
            pares.append((nombre, nif))
    if len(set(pares)) != 1:
        return None
    nombre, nif = pares[0]
    tipo, numero, _ = titulo_y_numero(anterior_cabecera)
    anterior = anterior or {}
    # Si el título del número no se puede leer localmente, el campo validado
    # por el análisis anterior puede confirmar que es factura; nunca su filename.
    if not tipo and anterior.get("tipo_documento") in ("factura", "factura_rectificativa"):
        tipo = anterior["tipo_documento"]
    if not tipo and re.search(r"(?im)^[ \t]*FACTURA[ \t:]*$", anterior_cabecera):
        tipo = "factura"
    # La tabla contiene explícitamente fecha de factura y vencimiento.
    # Proforma/pedido/albarán explícitos no se reclasifican como factura.
    if (not tipo and re.search(r"(?i)\bFECHA[ \t]+DE[ \t]+VENCIMIENTO\b", texto)
            and not re.search(r"(?im)^[ \t]*(?:FACTURA[ \t]+PROFORMA|PROFORMA|ALBAR[ÁA]N|PRESUPUESTO|PEDIDO)\b", anterior_cabecera)):
        tipo = "factura"
    if tipo and not tipo.startswith("factura"):
        return None
    fechas = set(re.findall(r"\b" + PATRON_FECHA + r"\b", siguientes))
    fecha = fecha_normalizada(next(iter(fechas))) if len(fechas) == 1 else ""
    # Ref. / Referencia pedido es un dato separado; nunca número documental.
    ref = primer_valor(r"(?i)\b(AL/[A-Z0-9.-]+)\b", siguientes)
    bloque_pedido = re.search(r"(?im)^.*\bREFERENCIA[ \t]+PEDIDO\b.*\bCOD\.?[ \t]+CLIENTE\b[^\n]*\n([^\n]+)", cabecera)
    codigo = ""
    if bloque_pedido:
        datos_pedido = re.search(r"\b(AL/[A-Z0-9.-]+)[ \t]+(\d{2,12})\s*$", bloque_pedido.group(1), re.I)
        if datos_pedido:
            ref = ref or datos_pedido.group(1)
            codigo = datos_pedido.group(2)
    # Un vencimiento no es necesariamente el total de la factura.
    # Guarda por separado solo el vencimiento cuando existe una fila única.
    vencimiento_fecha = vencimiento_importe = ""
    fila_vencimiento = re.search(
        r"(?im)^[^\n]*FECHA[ \t]+DE[ \t]+VENCIMIENTO[ \t]+IMPORTE[^\n]*\n([^\n]+)", texto)
    if fila_vencimiento:
        match = re.search(r"(" + PATRON_FECHA + r")[ \t]+([-+]?\d[\d.,]*)", fila_vencimiento.group(1))
        if match:
            vencimiento_fecha = fecha_normalizada(match.group(1))
            cantidad = decimal_impreso(match.group(2))
            if cantidad is not None and abs(cantidad) < Decimal("1000000000000000"):
                if cantidad == cantidad.quantize(Decimal(".01")):
                    vencimiento_importe = format(cantidad, ".2f")
    forma_pago = primer_valor(r"(?i)\b(GIROS[ \t]+A[ \t]+\d+[ \t]+D[ÍI]AS)\b", texto)
    resultado = {
        "tipo_documento": tipo, "clasificacion": "factura_proveedor" if tipo else "pendiente",
        "emisor_nombre": nombre, "emisor_nif": nif, "proveedor": nombre, "cif_proveedor": nif,
        "destinatario_nombre": NOMBRE_PROPIO, "destinatario_nif": NIF_PROPIO,
        "numero_documento": numero, "fecha_documento": fecha, "codigo_cliente": codigo,
        "referencia_pedido": ref, "comercial": "", "moneda": receptor.group(2).upper(),
        "fecha_vencimiento": vencimiento_fecha, "importe_vencimiento": vencimiento_importe,
        "forma_pago": forma_pago,
        "regla_documental": "NIF del cliente explícito en tabla de facturación",
    }
    return completar_regla(resultado, texto, anterior)


def aplicar_reglas_documentales(texto: str, anterior: dict | None = None) -> dict | None:
    """Prueba primero la plantilla propia, después la tabla fiscal genérica."""
    return reconocer_plantilla_bu(texto, anterior) or reconocer_tabla_cliente(texto, anterior)


def albaranes_exit(texto):
    """Referencias impresas junto a su fecha en el cuerpo de una factura EXIT."""
    patron = (r"(?im)\bALBAR[ÁA]N\s*:?\s*AL\s*/\s*"
              r"(\d{3}(?:[ \t]*\.[ \t]*\d{3}){2}|\d{9})\s*(?:FECHA\s*:?|:)\s*("
              + PATRON_FECHA + r")\b")
    refs = []
    for numero, fecha in re.findall(patron, texto):
        if fecha_normalizada(fecha):
            ref = "AL / " + re.sub(r"\s+", "", numero)
            if ref not in refs:
                refs.append(ref)
    return refs


def completar_lineas_exit(fila):
    """Solo hereda una referencia inequívoca. Las decisiones manuales prevalecen."""
    ref = str(fila.get("numeros_albaran") or "").strip()
    if (fila.get("clasificacion") != "factura_propia" or
            not re.fullmatch(r"AL\s*/\s*(?:\d{3}\.\d{3}\.\d{3}|\d{9})",ref,re.I)):
        return
    lineas = fila.get("lineas_materiales") or []
    if any(l.get("referencia_albaran") and compacto(l["referencia_albaran"])!=compacto(ref) for l in lineas):
        return
    for l in lineas:
        if not l.get("referencia_albaran") and "referencia_albaran" not in (l.get("campos_revisados_manualmente_linea") or ""):
            l["referencia_albaran"] = ref
