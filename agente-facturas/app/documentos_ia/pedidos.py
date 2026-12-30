"""Identificación segura de pedidos de compra de Bermúdez Ulloa.

No se sustituyen pedidos ausentes por el código de cliente, número de
albarán, factura ni una referencia genérica. Se exige un valor asociado
a una etiqueta de pedido del PDF. Se interpretan también las tablas
compactadas por OCR, sin confundir su última columna con el pedido.
"""

from __future__ import annotations

import re
import unicodedata

from .configuracion import NIF_PROPIO
from .identidad import compacto, normalizar_nif
from .lectura_pdf import pagina_texto

VERSION_VALIDACION_PEDIDOS = "2026-12-22-pedido-orden-v10"

# Etiquetas que identifican expresamente el pedido del comprador.
# Las más genéricas (ORD. Nº, Nº PEDIDO, documento externo) requieren
# además el formato de referencia corporativa que BU nos ha confirmado.
ETIQUETA_EXPLICITA = re.compile(
    r"(?<!\w)(?:"
    r"(?:n(?:[º°o.]|umero)?\.?\s*(?:de\s+)?)?pedidos?\s+(?:del?\s+)?cliente"
    r"|referencia(?:\s+de)?\s+pedido(?:\s+del?\s+cliente)?"
    r"|(?:pedido|orden)\s+(?:de\s+)?compra|orden\s+(?:del?\s+)?cliente"
    r"|customer\s+order|purchase\s+order|customer\s+po|po\s+number)(?!\w)", re.I
)

ETIQUETA_GENERICA = re.compile(
    r"(?<!\w)(?:"
    r"ord(?:en)?\.?\s*n\.?\s*(?:[º°o]|ro\.?)?\.?"
    r"|n\.?\s*(?:[º°o]|ro\.?|umero)?\.?\s*(?:de\s+)?pedido(?!\s+(?:(?:de\s+)?compra|(?:del?\s+)?cliente))"
    r"|pedido\s*n\.?\s*(?:[º°o]|ro\.?)?\.?"
    r"|n\.?\s*(?:[º°o]|ro\.?)?\.?\s*documento\s+externo"
    r"|ref(?:erencia)?\.?\s*(?:del?\s+)?cliente(?!\w)\.{0,3}"
    r"|su\s+pedido|referencia(?!\s+(?:auxiliar|material|articulo|albaran|proveedor|de|interna|pedido|cliente)\b)|pedido(?=\s*(?:[:|]|$)))(?!\w)", re.I
)
ETIQUETA_PEDIDO = re.compile(
    ETIQUETA_EXPLICITA.pattern + "|" + ETIQUETA_GENERICA.pattern, re.I)

# Ejemplos BU: AL/6002365, AL / 6.002.365, SX/6.000.670.
# El formato no depende de la empresa que emite el documento.
# En una etiqueta genérica, no se acepta SO2609324 ni un número aislado.
REFERENCIA_BU = re.compile(r"[A-Z]{2,3}\s*[-/]\s*6(?:\.\d{3}\.\d{3}|\d{6})(?![\w.])", re.I)
MILES_PEDIDO = re.compile(r"\d{1,3}(?:\.\d{3})+|6\d{3}\.\d{3}")
# EGB imprime el pedido de siete cifras con un solo punto antes de las tres últimas.
REFERENCIA_EGB = re.compile(r"6\d{3}\.\d{3}|6\d{6}")
REFERENCIA_FLUIDRA = re.compile(r"[A-Z]{1,4}\d{2,8}\s*/\s*[A-Z]{2,3}\s*/\s*(6(?:\.\d{3}\.\d{3}|\d{6}))(?![\w.])", re.I)

# Una referencia puede contener prefijos y números separados por guion o
# barra. No acepta una cantidad decimal o una fecha como pedido.
ETIQUETA_CLIENTE = re.compile(r"\b(?:cod(?:igo)?\.?\s*(?:de\s+)?cliente|customer\s+code)\b", re.I)

REFERENCIA = re.compile(r"[A-Z0-9][A-Z0-9._/-]*(?:\s*[-/]\s*[A-Z0-9][A-Z0-9._/-]*)*", re.I)


def sin_acentos(valor: str) -> str:
    """Normaliza las letras para reconocer etiquetas manteniendo columnas."""
    return "".join(c for c in unicodedata.normalize("NFD", valor) if not unicodedata.combining(c))


def referencia_valida(valor: str) -> bool:
    """Rechaza valores vacíos, etiquetas, importes decimales y fechas."""
    return bool(REFERENCIA.fullmatch(valor) and any(c.isdigit() for c in valor)
                and not re.fullmatch(r"0+|\d+[.,]\d{2}", valor)
                and not re.fullmatch(r"\d{1,4}[-/]\d{1,2}[-/]\d{1,4}", valor))


def normalizar_referencia_pedido(valor: str) -> str:
    """Normaliza espacios de separadores y puntos de miles, conservando el prefijo."""
    ref = re.sub(r"\s*([-/,])\s*", r"\1", str(valor or "").strip().upper())
    return re.sub(r"(?<![\d.])(?:6\d{3}\.\d{3}|\d{1,3}(?:\.\d{3})+)(?![\d.])",
                  lambda m: m.group().replace(".", ""), ref)


def numeros_pedido(referencia: str) -> list[str]:
    """Convierte 6.002.365 en 6002365; no interpreta ni expande intervalos."""
    fluidra = REFERENCIA_FLUIDRA.fullmatch(referencia.strip())
    if fluidra:
        return [fluidra.group(1).replace('.', '')]
    numeros = []
    for bloque in re.findall(r"\d+(?:\.\d+)*", referencia):
        if "." not in bloque:
            numeros.append(bloque)
        elif MILES_PEDIDO.fullmatch(bloque):
            numeros.append(bloque.replace(".", ""))
        # Una puntuación numérica ambigua no da lugar a candidatos parciales.
    return list(dict.fromkeys(numeros))


def separar_numero_adicional(valor: str) -> str:
    """Aísla un código BU seguido de un identificador numérico no BU.

    Ejemplo: AL / 6.002.365 - 1000353697. El segundo número tiene más
    cifras que un pedido BU y está separado por un guion con espacios.
    No recorta dos pedidos de siete cifras ni un código alfanumérico.
    """
    valor = valor.strip()
    bu = REFERENCIA_BU.match(valor)
    if bu and re.fullmatch(r"\s+-\s+\d{8,}", valor[bu.end():]):
        return bu.group()
    return valor


def valor_para_etiqueta(valor: str, etiqueta: str) -> str:
    """En campos genéricos exige un pedido BU identificable, no un número cualquiera.

    Puede haber una nota después del pedido (p. ej. «RESTOS»). Solo se
    separa esa nota si el código BU completo está al inicio y tiene un
    límite claro; no se recortan referencias alfanuméricas más largas.
    """
    valor = separar_numero_adicional(valor)
    if valor.endswith(".") and REFERENCIA_BU.fullmatch(valor[:-1]):
        valor = valor[:-1]
    generica = bool(ETIQUETA_GENERICA.fullmatch(sin_acentos(etiqueta).strip()))
    if referencia_valida(valor) and (not generica or REFERENCIA_BU.fullmatch(valor)):
        return valor
    bu = REFERENCIA_BU.match(valor)
    if bu and (bu.end() == len(valor) or valor[bu.end()].isspace()):
        resto = valor[bu.end():].strip()
        # Una nota alfabética no se convierte en parte del pedido.
        # Un posible segundo código no se descarta para forzar coincidencia.
        if (not resto or re.fullmatch(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ ]+", resto)
                or (re.fullmatch(r"su\s+pedido", sin_acentos(etiqueta).strip(), re.I)
                    and re.fullmatch(r"\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4}", resto))):
            return bu.group()
    return ""


def tabla_pedido_cliente(lineas: list[str], indice: int, etiqueta: re.Match) -> tuple[str, str] | None:
    """Lee pedido y código de cliente cuando son las dos últimas columnas.

    pdftotext puede perder la alineación o compactar los espacios. En ese
    caso se identifica primero el código de cliente (último campo) y solo
    se acepta el campo anterior si tiene forma de referencia de pedido.
    Un descuento decimal y una celda vacía nunca se convierten en pedido.
    None significa que no se reconoció la disposición; ("", código)
    significa que el campo de pedido está vacío.
    """
    cola = sin_acentos(lineas[indice])[etiqueta.end():]
    cliente = ETIQUETA_CLIENTE.fullmatch(cola.strip(" :"))
    if not cliente:
        return None
    siguiente = next((l for l in lineas[indice + 1:indice + 4]
                      if l.strip(" \t-_=|")), "")
    valores = siguiente.split()
    if not valores or not referencia_valida(valores[-1]):
        return None
    codigo = valores[-1]
    candidato = valores[-2] if len(valores) > 1 else ""
    if len(valores) >= 4 and valores[-3] in ("-", "/"):
        candidato = " ".join(valores[-4:-1])
    if referencia_valida(candidato) and (len(compacto(candidato)) >= 5 or "/" in candidato):
        return candidato, codigo
    return "", codigo


def pedidos_en_pagina(texto: str) -> list[dict]:
    """Recupera valores asociados a una etiqueta explícita en la página.

    Admite etiquetas con valor a continuación y tablas de cabecera. En
    tablas, el valor de la fila siguiente debe estar dentro de la columna
    de pedido, no en la columna siguiente (por ejemplo Cod. Cliente).
    Si la distribución no demuestra la asociación, devuelve vacío.
    """
    lineas = texto.splitlines()
    pedidos = []
    for indice, linea in enumerate(lineas):
        normalizada = sin_acentos(linea)
        for etiqueta in ETIQUETA_PEDIDO.finditer(normalizada):
            par = tabla_pedido_cliente(lineas, indice, etiqueta)
            if par is not None:
                valor, _ = par
                valor = valor_para_etiqueta(valor, etiqueta.group())
                if valor:
                    pedidos.append({"referencia": valor, "etiqueta": linea[etiqueta.start():etiqueta.end()],
                                    "corroborado": True})
                # Esta disposición ha sido resuelta, incluso si está vacía.
                continue
            cola = linea[etiqueta.end():]
            # Una separación amplia delimita las columnas de texto.
            cola_limpia = cola.lstrip(" :\t|")
            primer_campo = re.split(r"\s{2,}|\t|\|", cola_limpia, maxsplit=1)[0].strip()
            valor = valor_para_etiqueta(primer_campo, etiqueta.group())
            if not valor and not linea[:etiqueta.start()].strip(" \t|") and not cola.strip(" :\t|"):
                # En un recuadro de una sola columna, la etiqueta puede
                # estar centrada y el valor alineado a la izquierda.
                # Sólo se acepta la siguiente fila si contiene un único
                # código BU completo, no otros campos ni texto de factura.
                siguiente = next((l for l in lineas[indice+1:indice+4]
                                  if l.strip(" \t-_=|")), "")
                candidato = siguiente.strip(" \t|")
                if candidato.endswith("."):
                    candidato = candidato[:-1]
                if REFERENCIA_BU.fullmatch(candidato):
                    valor = candidato
            if not valor:
                # Si hay otra etiqueta a la derecha, su comienzo determina
                # el límite superior de la columna del pedido.
                columna_siguiente = re.search(r"[ \t]{2,}(?=\S)", cola)
                if columna_siguiente:
                    limite = etiqueta.end() + columna_siguiente.end()
                elif not cola.strip(" :\t"):
                    limite = None
                else:
                    # Texto consecutivo que no es referencia ni columna.
                    continue

                # Busca solo la siguiente línea real, omitiendo separadores.
                siguiente = next((l for l in lineas[indice + 1:indice + 4]
                                  if l.strip(" \t-_=|")), "")
                if not siguiente:
                    continue

                # El fragmento debe quedar en la columna del pedido, y no
                # incluir el comienzo de otra columna ni una etiqueta.
                inicio = (0 if not linea[:etiqueta.start()].strip(" \t|")
                          else max(0, etiqueta.start() - 1))
                fragmento = siguiente[inicio:limite].strip(" \t|")
                # En la primera columna, OCR puede desplazar unos
                # caracteres el inicio de la segunda columna. Aceptamos
                # sólo un código BU completo antes de un separador amplio
                # y de otra celda real situada cerca de su encabezado.
                if inicio == 0 and limite is not None:
                    primera_celda = re.match(r"[ \t]*(\S.*?)[ \t]{2,}(?=\S)", siguiente)
                    if (primera_celda and primera_celda.start(1) < etiqueta.end()
                            and primera_celda.end(1) <= limite
                            and abs(primera_celda.end() - limite) <= 4
                            and REFERENCIA_BU.fullmatch(primera_celda[1])):
                        fragmento = primera_celda[1]
                        limite = primera_celda.end()
                valor_fragmento = valor_para_etiqueta(fragmento, etiqueta.group())
                if valor_fragmento:
                    # Evita aceptar una subcadena cortada de un código
                    # situado a la derecha del límite.
                    if limite is not None and len(siguiente) > limite:
                        anterior = siguiente[limite - 1:limite]
                        posterior = siguiente[limite:limite + 1]
                        if anterior.isalnum() and posterior.isalnum():
                            continue
                    if inicio > 0 and siguiente[inicio-1:inicio].isalnum() and siguiente[inicio:inicio+1].isalnum():
                        continue
                    valor = valor_fragmento

            if valor:
                registro = {"referencia": valor, "etiqueta": linea[etiqueta.start():etiqueta.end()],
                            "corroborado": True}
                if registro not in pedidos:
                    pedidos.append(registro)
    return pedidos


# Formato confirmado por el usuario para Ibide. «Nº» por sí mismo
# no es una etiqueta universal de pedido: podría ser la factura.
NIF_IBIDE = "B54982723"
ETIQUETA_NUMERO_IBIDE = re.compile(
    r"(?<!\w)n(?:[º°o]|ro\.?)\.?[ \t]*:?[ \t]+", re.I)


def pedidos_ibide(texto: str, fila: dict | None) -> list[dict]:
    """Reconoce Nº seguido de un código BU solo en facturas de Ibide.

    La identidad fiscal del proveedor y del comprador deben estar
    confirmadas, y debe existir un número de documento distinto.
    No se acepta Nº de factura/albarán ni ningún otro número genérico.
    """
    fila = fila or {}
    numero_documento = fila.get("numero_documento")
    if (normalizar_nif(fila.get("emisor_nif")) != NIF_IBIDE
            or normalizar_nif(fila.get("destinatario_nif")) != NIF_PROPIO
            or fila.get("clasificacion") not in ("factura_proveedor", "albaran_proveedor")
            or not numero_documento):
        return []
    resultados = []
    for linea in texto.splitlines():
        for etiqueta in ETIQUETA_NUMERO_IBIDE.finditer(linea):
            antes = linea[:etiqueta.start()]
            # No usamos la etiqueta genérica si está subordinada a otro
            # campo de numeración, por ejemplo «Factura Nº AL/...».
            if re.search(r"factura|albar[aá]n|documento|cliente|serie", antes, re.I):
                continue
            if antes.strip(" \t|") and not re.search(r"(?:[ \t]{2,}|\|)$", antes):
                continue
            valor = re.split(r"[ \t]{2,}|\|", linea[etiqueta.end():].strip(), maxsplit=1)[0].strip()
            if valor.endswith("."):
                valor = valor[:-1]
            if (REFERENCIA_BU.fullmatch(valor)
                    and compacto(valor) != compacto(numero_documento)):
                resultados.append({"referencia": valor, "etiqueta": etiqueta.group().strip(),
                                   "corroborado": True})
    return resultados


def pedidos_egb(texto: str, fila: dict | None) -> list[dict]:
    """En EGB, el campo REFERENCIA de cabecera es el pedido del comprador.

    Requiere identificación fiscal de BU y emisor EGB identificado, número
    documental distinto y el formato de siete cifras confirmado. La celda
    REFERENCIA AUXILIAR, el albarán y el código de proveedor no son pedidos.
    No se habilita «Referencia» aislada en otros proveedores.
    """
    fila = fila or {}
    nombre = compacto(fila.get("emisor_nombre"))
    firma_egb = bool(re.search(r"(?i)\begbgroup\s*\.\s*com\b", texto))
    nombre_egb = bool(re.fullmatch(r"EGB(?:GROUP)?(?:SAU?|SLU?)?", nombre))
    # El dominio impreso y la cabecera reconocida corroboran la plantilla
    # aunque todavía no se haya extraído el NIF del emisor. El NIF ausente
    # sigue pendiente de identificación, pero no bloquea la lectura del pedido.
    if (not (firma_egb or nombre_egb)
            or normalizar_nif(fila.get("emisor_nif")) == NIF_PROPIO
            or not identidad_destinatario_pedido(fila)
            or fila.get("clasificacion") not in ("factura_proveedor", "albaran_proveedor", "pendiente")):
        return []
    resultados = []
    lineas = texto.splitlines()
    for i, linea in enumerate(lineas):
        # Exigimos la pareja de etiquetas de la cabecera de EGB. Su
        # disposición distingue inequívocamente las dos referencias.
        etiqueta = re.match(r"[ \t|]*REFERENCIA[ \t]+(?:\|[ \t]*)?REFERENCIA[ \t]+AUXILIAR\b",
                            sin_acentos(linea), re.I)
        if etiqueta:
            limite = re.search(r"REFERENCIA[ \t]+AUXILIAR", sin_acentos(linea), re.I).start()
            siguiente = next((l for l in lineas[i+1:i+4] if l.strip(" \t|_=-")), "")
            valor = siguiente[:limite].strip(" \t|")
            comienzo_referencia = sin_acentos(linea).upper().index("REFERENCIA")
            if len(siguiente) - len(siguiente.lstrip(" \t|")) > comienzo_referencia + 10:
                continue
            if (limite < len(siguiente) and siguiente[limite-1:limite].isdigit()
                    and siguiente[limite:limite+1].isdigit()):
                continue
        else:
            # OCR puede leer cada recuadro por separado. Solo se acepta si
            # REFERENCIA y su valor forman un bloque antes de AUXILIAR.
            campo = re.fullmatch(r"[ \t|]*REFERENCIA[ \t:|]*(6\d{3}\.\d{3}|6\d{6})?[ \t|]*", linea, re.I)
            if not campo:
                continue
            proximas = [l.strip(" \t|") for l in lineas[i+1:i+5] if l.strip(" \t|_=-")]
            if campo[1] and proximas and re.match(r"REFERENCIA[ \t]+AUXILIAR\b", proximas[0], re.I):
                valor = campo[1]
            elif (not campo[1] and len(proximas) > 1 and REFERENCIA_EGB.fullmatch(proximas[0])
                  and re.match(r"REFERENCIA[ \t]+AUXILIAR\b", proximas[1], re.I)):
                valor = proximas[0]
            else:
                continue
        if not REFERENCIA_EGB.fullmatch(valor):
            continue
        if compacto(valor) == compacto(fila.get("numero_documento")):
            continue
        resultados.append({"referencia": valor, "etiqueta": "Referencia", "corroborado": True})
    return resultados


NIF_ETOOS = "A20062188"


def pedidos_etoos(texto: str, fila: dict | None) -> list[dict]:
    """Lee todos los «Ped.» de la tabla de ETOOS / Eizaguirre.

    Se admite la referencia en la misma celda o la siguiente línea,
    seguida de «-Email» incluso partido por un salto de línea. No se
    incluye la fecha del correo ni se recorta un pedido compuesto.
    Si el código de material está en la misma fila, se conserva su
    asociación para el detalle, también cuando el pedido se repite.
    """
    fila = fila or {}
    if (normalizar_nif(fila.get("emisor_nif")) != NIF_ETOOS
            or normalizar_nif(fila.get("destinatario_nif")) != NIF_PROPIO
            or fila.get("clasificacion") not in ("factura_proveedor", "albaran_proveedor", "pendiente")):
        return []
    resultados = []
    lineas = texto.splitlines()
    # Si hay una cabecera de tabla, limitamos la lectura a sus filas.
    cabeceras = [i for i, l in enumerate(lineas)
                 if re.search(r"\bcodigo\b.*\bdescripcion\b.*\breferencia\b", sin_acentos(l), re.I)]
    inicio = cabeceras[0] + 1 if cabeceras else 0
    for i in range(inicio, len(lineas)):
        linea = lineas[i]
        for etiqueta in re.finditer(r"(?<!\w)Ped\.(?!\w)", linea, re.I):
            columna = etiqueta.start()
            resto = linea[etiqueta.end():].lstrip(" \t:")
            ref = REFERENCIA_BU.match(resto)
            if not ref and i+1 < len(lineas):
                siguiente = lineas[i+1]
                # La referencia partida debe comenzar en la celda Ped.
                # No leer un código encontrado arbitrariamente en otra columna.
                candidato = re.search(REFERENCIA_BU, siguiente)
                if candidato and abs(candidato.start() - columna) <= 4:
                    resto = siguiente[candidato.start():]
                    ref = REFERENCIA_BU.match(resto)
            if not ref:
                continue
            sufijo = resto[ref.end():]
            if sufijo.startswith("-") and not re.match(r"-ema(?:il)?\b", sufijo, re.I):
                continue
            if sufijo.startswith("/"):
                continue
            if compacto(ref.group()) == compacto(fila.get("numero_documento")):
                continue
            material = re.match(r"\s*(\d{8})\s+", linea[:columna])
            item = {"referencia": ref.group(), "etiqueta": "Ped.",
                    "corroborado": True}
            if material:
                item["referencia_material"] = material[1]
                # La posición distingue ocurrencias físicas del mismo artículo.
                item["fila_pdf"] = i
            resultados.append(item)
    return resultados


def asociar_pedidos_etoos(lineas, pedidos, fila):
    """Asocia pedidos locales con materiales de la misma página y orden.

    Si el número de ocurrencias de un artículo no coincide, no se asigna
    por aproximación; la cabecera conserva todos los pedidos comprobados.
    """
    if normalizar_nif(fila.get("emisor_nif")) != NIF_ETOOS:
        return
    from collections import defaultdict
    por_articulo = defaultdict(list)
    for p in pedidos:
        if p.get("referencia_material") and p.get("corroborado"):
            por_articulo[(str(p["pagina"]), p["referencia_material"])].append(p["referencia"])
    extraidas = defaultdict(list)
    for l in lineas:
        if l.get("referencia_material") and "Referencia no corroborada" not in str(l.get("motivo_linea") or ""):
            extraidas[(str(l.get("pagina")), l["referencia_material"])].append(l)
    for clave, referencias in por_articulo.items():
        candidatas = extraidas.get(clave, [])
        if len(candidatas) != len(referencias):
            continue
        for linea, referencia in zip(candidatas, referencias):
            previo = linea.get("pedido_cliente_linea")
            if previo and normalizar_referencia_pedido(previo) != normalizar_referencia_pedido(referencia):
                continue
            linea["pedido_cliente_linea"] = referencia
            notas = [n.strip() for n in str(linea.get("motivo_linea") or "").split(";")
                     if n.strip() and n.strip() != "Pedido asociado no corroborado"]
            linea["motivo_linea"] = "; ".join(notas)
            if not notas and linea.get("cantidad"):
                linea["estado_linea"] = "Corroborada"


# GROHE imprime el pedido BU con la serie detrás del número.
REF_GROHE = re.compile(r"(6(?:\d{6}|\.\d{3}\.\d{3}))[ \t]*/[ \t]*([a-z]{2,3})(?![\w/-])", re.I)
SU_REF_GROHE = re.compile(r"\bsu[ \t]+ref(?:erencia)?\.?[ \t]*:?[ \t]*(?:\r?\n[ \t]*)?("+REF_GROHE.pattern+r")", re.I)


def es_grohe(fila):
    fila = fila or {}
    return any(compacto(str(fila.get(campo) or "")).startswith("GROHEESPANA")
               for campo in ("emisor_nombre", "emisor_nombre_extraido", "proveedor"))


def es_fluidra(fila):
    fila = fila or {}
    nif = normalizar_nif(fila.get("emisor_nif"))
    return nif == "A08503930" if nif else compacto(fila.get("emisor_nombre") or "").startswith("FLUIDRACOMERCIAL")


def referencia_visible(fila, valor):
    """Mantiene el literal de la factura en los datos y normaliza la vista."""
    m = REF_GROHE.fullmatch(valor) if es_grohe(fila) else None
    if not m:
        return valor
    n = m[1].replace(".", "")
    return f"{m[2].upper()}/{n[0]}.{n[1:4]}.{n[4:]}"


def version_pedidos(fila):
    return VERSION_VALIDACION_PEDIDOS + ("-grohe1" if es_grohe(fila) else "-fluidra1" if es_fluidra(fila) else "")


def pedidos_grohe(texto, fila):
    if not es_grohe(fila):
        return []
    return [{"referencia": m[1], "etiqueta": "Su Ref.", "corroborado": True}
            for m in SU_REF_GROHE.finditer(texto)]


def pedidos_fluidra(texto, fila):
    """Recupera S.REF. en la columna fiscal de facturas de Fluidra a BU."""
    fila = fila or {}
    if not es_fluidra(fila):
        return []
    if not identidad_destinatario_pedido(fila):
        return []
    lineas = texto.splitlines()
    for i, linea in enumerate(lineas):
        if not re.search(r"\bCLIENTE\b.*\bC\.?\s*I\.?\s*F\.?\s+S\.?\s*REF\.?", linea, re.I):
            continue
        for siguiente in lineas[i + 1:i + 3]:
            m = re.search(r"(?<!\w)(?:ES)?B15794092\s+(" + REFERENCIA_FLUIDRA.pattern + r")", siguiente, re.I)
            if m:
                return [{"referencia": m.group(1), "etiqueta": "S.REF.", "corroborado": True}]
    return []


def extraer_pedidos_locales(texto: str, fila: dict | None = None) -> list[dict]:
    """Extrae referencias comprobadas en cada página del PDF, sin usar IA."""
    paginas = re.findall(r"(?m)^--- PÁGINA (\d+) ---\s*$", texto) or ["1"]
    salida = []
    for numero in paginas:
        pagina = pagina_texto(texto, numero)
        from .wilo import pedidos_wilo
        for pedido in pedidos_wilo(pagina, fila) + pedidos_grohe(pagina, fila) + pedidos_fluidra(pagina, fila) + pedidos_en_pagina(pagina) + pedidos_ibide(pagina, fila) + pedidos_egb(pagina, fila) + pedidos_etoos(pagina, fila):
            item = {**pedido, "pagina": numero}
            if item not in salida:
                salida.append(item)
    return salida


def validar_pedidos_cliente(pedidos: list[dict], texto: str,
                            referencia_cabecera: str = "", codigo_cliente: str = "", fila: dict | None = None) -> list[dict]:
    """Recupera tanto pedidos locales como propuestas visuales anteriores.

    La propuesta debe pertenecer a un campo de pedido visible en la página.
    Si se reconoce una tabla con pedido vacío o con otro valor, prevalece la
    lectura de la tabla. El código de cliente se excluye siempre.
    """
    from .validacion import etiqueta_presente

    locales = extraer_pedidos_locales(texto, fila)
    salida = list(locales)
    internos = set()
    if es_grohe(fila):
        internos.update(re.findall(r"(?i)\bn\.?\s*n[º°o.]?\.?\s*pedido\s*:?\s*(\d+)\b", texto))
        salida = [p for p in salida if p["referencia"] not in internos]
    paginas = re.findall(r"(?m)^--- PÁGINA (\d+) ---\s*$", texto) or ["1"]
    codigos = {compacto(codigo_cliente or "")}
    tablas = {}
    for pagina in paginas:
        lineas = pagina_texto(texto, pagina).splitlines()
        pares = [par for i, linea in enumerate(lineas)
                 for etiqueta in ETIQUETA_PEDIDO.finditer(sin_acentos(linea))
                 if (par := tabla_pedido_cliente(lineas, i, etiqueta)) is not None]
        tablas[pagina] = pares
        codigos.update(compacto(codigo) for _, codigo in pares)
    salida = [p for p in salida if compacto(p["referencia"]) not in codigos]
    propuestas = list(pedidos or [])
    if referencia_cabecera:
        propuestas.extend({"referencia": referencia_cabecera, "etiqueta": "Referencia pedido",
                           "pagina": pagina} for pagina in paginas)
    for propuesta in propuestas:
        ref = separar_numero_adicional(str(propuesta.get("referencia") or ""))
        if ref.endswith(".") and REFERENCIA_BU.fullmatch(ref[:-1]):
            ref = ref[:-1]
        pagina = str(propuesta.get("pagina") or "")
        etiqueta = str(propuesta.get("etiqueta") or "")
        if ref in internos or (es_grohe(fila) and any(
                normalizar_referencia_pedido(referencia_visible(fila,p["referencia"])) ==
                normalizar_referencia_pedido(referencia_visible(fila,ref)) for p in salida if p.get("corroborado"))):
            continue
        if not ref or any(compacto(p["referencia"]) == compacto(ref) and p["pagina"] == pagina for p in salida):
            continue
        contenido = pagina_texto(texto, pagina)
        # Recupera propuestas válidas si el OCR desplazó las columnas.
        # Una tabla reconocida es evidencia más fuerte que la propuesta.
        pares = tablas.get(pagina, [])
        asociacion = (not pares or any(compacto(pedido) == compacto(ref) for pedido, _ in pares))
        etiqueta_explicita = ETIQUETA_EXPLICITA.search(sin_acentos(etiqueta))
        etiqueta_generica = ETIQUETA_GENERICA.search(sin_acentos(etiqueta))
        # La coincidencia local se incorporó antes. Una etiqueta genérica
        # sin valor localmente asociado no basta para una confirmación visual.
        corroborado = bool(referencia_valida(ref) and compacto(ref) not in codigos
                           and asociacion and etiqueta_explicita
                           and ETIQUETA_EXPLICITA.search(sin_acentos(contenido))
                           and etiqueta_presente(ref, contenido))
        salida.append({"referencia": ref, "etiqueta": etiqueta,
                       "pagina": pagina, "corroborado": corroborado,
                       "por_revisar": bool(not corroborado and referencia_valida(ref)
                                           and compacto(ref) not in codigos and asociacion
                                           and (etiqueta_explicita or
                                                (etiqueta_generica and REFERENCIA_BU.fullmatch(ref))))})
    return salida


def identidad_destinatario_pedido(fila: dict) -> str:
    """Distingue destinatario BU fiscalmente confirmado y reconocido por nombre.

    Los documentos pendientes también pueden contener un pedido explícito.
    Si no se conoce el NIF del destinatario, se conserva la referencia
    pero queda señalada la identidad por revisar. Nunca se atribuye a BU
    un destinatario con un NIF confirmado diferente ni un documento propio.
    """
    if fila.get("clasificacion") not in ("factura_proveedor", "albaran_proveedor", "pendiente"):
        return ""
    if normalizar_nif(fila.get("emisor_nif")) == NIF_PROPIO:
        return ""
    nif = normalizar_nif(fila.get("destinatario_nif"))
    if nif:
        return "fiscal" if nif == NIF_PROPIO else ""
    if "BERMUDEZULLOA" in compacto(fila.get("destinatario_nombre")):
        return "nominal"
    # No se inventa el NIF ausente. El nombre propuesto solo conserva
    # una pista, no confirma que la empresa sea el destinatario fiscal.
    for dato in str(fila.get("observacion_visual") or "").split(" | "):
        if dato.startswith("destinatario_nombre: ") and "BERMUDEZULLOA" in compacto(dato):
            return "nominal"
    return ""


def pedidos_para_exit(fila: dict, pedidos: list[dict]) -> None:
    """Rellena exclusivamente referencias de compra BU corroboradas.

    El código de cliente se excluye expresamente, incluso ante un análisis
    histórico que lo hubiese marcado como corroborado. Se conserva la
    referencia compuesta literal y los números efectivamente impresos.
    La ausencia se representa con campos vacíos y el estado «Sin pedido».
    """
    identidad = identidad_destinatario_pedido(fila)
    if not identidad:
        fila["estado_pedidos_bermudez"] = "No aplica"
        return
    codigo = compacto(fila.get("codigo_cliente") or "")
    referencias_por_codigo = {}
    for p in pedidos:
        ref = str(p.get("referencia") or "")
        if ref and p.get("corroborado") and compacto(ref) != codigo:
            referencias_por_codigo.setdefault(normalizar_referencia_pedido(ref), ref)
    referencias = list(referencias_por_codigo.values())
    numeros = list(dict.fromkeys(n for ref in referencias for n in numeros_pedido(ref)))
    fila["pedido_bermudez_impreso"] = " | ".join(referencias)
    fila["pedidos_bermudez_candidatos"] = " | ".join(numeros)
    # No mantener en el registro final una referencia de cabecera que no
    # ha podido confirmarse como pedido de compra.
    fila["referencia_pedido"] = " | ".join(referencias)
    propuestas = list(dict.fromkeys(str(p["referencia"]) for p in pedidos
                                    if p.get("por_revisar") and p.get("referencia")))
    fila["pedido_propuesto"] = " | ".join(propuestas)
    if not referencias and propuestas:
        estado = "Pedido no comprobado; revisar referencia propuesta"
    elif not referencias:
        estado = "Sin pedido"
    elif identidad == "nominal":
        estado = "Pedido localizado; revisar identidad destinatario"
    elif len(referencias) > 1:
        estado = "Pedidos cliente corroborados; cotejar en EXIT"
    elif len(numeros) > 1:
        estado = "Referencia compuesta; cotejar en EXIT"
    else:
        estado = "Pedido cliente corroborado; cotejar en EXIT"
    fila["estado_pedidos_bermudez"] = estado

# BU referencias por linea v1
