"""Memoria estructurada de proveedores (PostgreSQL), sin embeddings ni otro modelo.

Una observación por huella del PDF conserva exclusivamente pistas reutilizables:
nombre fiscal comprobado, formatos enmascarados, etiquetas presentes, posición
de columnas y campos revisados por una persona. No guarda importes anteriores,
cantidades, números completos de facturas/pedidos ni el texto del PDF.

Antes de cada llamada se construye un contexto pequeño para el NIF encontrado
en el DOCUMENTO ACTUAL. Las pistas son orientativas: nunca validan una factura
ni sustituyen su evidencia. Una factura con dos versiones cuenta como una
observación comercial. La revisión humana puede reemplazar el conocimiento
anterior y cada pista aplicada queda registrada para poder auditarla.
"""
from collections import defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
import re
import subprocess

from .configuracion import NIF_PROPIO
from .identidad import compacto, normalizar_nif
from .nombres_proveedores import nif_proveedor
from .pedidos import extraer_pedidos_locales, normalizar_referencia_pedido
from .tiempos import fecha_proceso

VERSION_MEMORIA = 4
MAX_PISTAS = 18
# Solo se conservan etiquetas de un vocabulario fijo, nunca instrucciones
# arbitrarias extraídas del PDF.
ETIQUETAS = {
    "numero_documento": ("Nº factura", "N.º factura", "Número de factura", "Factura", "Invoice", "Albarán"),
    "fecha_documento": ("Fecha de factura", "Fecha factura", "Fecha emisión", "Fecha", "Invoice date"),
    "destinatario_nif": ("NIF del cliente", "CIF/DNI", "NIF cliente", "Facturar a", "Bill to"),
    "base_imponible": ("Base imponible", "B. Imponible", "B.Imponible", "Suma Total", "Taxable amount"),
    "iva": ("Cuota IVA", "Importe IVA", "IVA", "VAT amount"),
    "importe_total": ("Total factura", "Importe total", "Total a pagar", "Total"),
}
COLUMNAS = {
    "Referencia material": ("Referencia", "Artículo", "Código artículo", "Código", "Item"),
    "Descripción": ("Descripción", "Concepto", "Material", "Description"),
    "Cantidad": ("Cantidad", "Cant.", "Quantity", "Unidades"),
    "Unidad": ("Ud.", "Unidad", "Uds.", "UM"),
    "Precio unitario": ("Precio ud.", "Precio unitario", "Precio", "Unit price"),
    "Importe": ("Importe neto", "Importe", "Total línea", "Amount"),
    "Descuento": ("Desc.", "DTO", "Descuento"),
    "IVA": ("IVA", "VAT"),
}
# Los patrones y los campos aprendidos no se ejecutan como expresiones.
CAMPOS_REVISABLES = {
    "numero_documento", "fecha_documento", "emisor_nombre", "emisor_nif",
    "destinatario_nombre", "destinatario_nif", "base_imponible", "iva",
    "importe_total", "moneda", "pedido_bermudez_impreso", "referencia_material",
    "descripcion_material", "cantidad", "unidad", "referencia_albaran",
    "pedido_cliente_linea", "tabla_completa_detalle",
}


def preparar_memoria(db):
    """Migración idempotente: no modifica análisis, revisiones ni PDF existentes."""
    db.execute("""CREATE TABLE IF NOT EXISTS memoria_proveedor_observaciones (
        sha256 TEXT PRIMARY KEY, nif TEXT NOT NULL, identidad TEXT NOT NULL,
        tipo TEXT NOT NULL, datos TEXT NOT NULL, actualizado TEXT NOT NULL)""")
    db.execute("""CREATE INDEX IF NOT EXISTS memoria_proveedor_nif
        ON memoria_proveedor_observaciones(nif, actualizado)""")
    db.execute("""CREATE TABLE IF NOT EXISTS memoria_proveedor_usos (
        sha256 TEXT NOT NULL, modelo TEXT NOT NULL, fase TEXT NOT NULL,
        nif TEXT NOT NULL, contexto TEXT NOT NULL, fecha TEXT NOT NULL,
        PRIMARY KEY (sha256, modelo, fase))""")
    db.commit()


def nif_en_texto(texto):
    """Detecta NIF españoles como tokens completos, tolerando ES y guiones.

    Si el texto contiene más de un identificador externo, no se presupone
    cuál corresponde al emisor. Tampoco se utiliza el nombre del archivo.
    """
    patron = r"(?<![A-Z0-9])(?:ES[ -]?)?([A-Z][ .-]?\d{7}[A-Z0-9]|\d{8}[A-Z])(?![A-Z0-9])"
    return {normalizar_nif(m.group(1)) for m in re.finditer(patron, texto.upper())}


def formato(valor):
    """Resume el formato sin divulgar el identificador de otra factura.

    Conserva separadores y prefijos breves (AL, FE, FK...), reemplaza las
    cifras por 9 y el resto de letras por A. Ej.: AL/6.002.365 -> AL/9.999.999.
    """
    valor = str(valor or "").strip().upper()
    if not valor or len(valor) > 60 or not re.fullmatch(r"[A-Z0-9 ./_-]+", valor):
        return ""
    prefijo = re.match(r"^[A-Z]{1,3}(?=[ /._-]*\d)", valor)
    n = prefijo.end() if prefijo else 0
    return valor[:n] + re.sub(r"[A-Z]", "A", re.sub(r"\d", "9", valor[n:]))


def nombre_seguro(valor):
    """Solo acepta nombres comerciales breves como datos, no texto libre."""
    nombre = " ".join(str(valor or "").split())
    return nombre if 2 <= len(nombre) <= 100 and re.fullmatch(r"[\w .,&'()/-]+", nombre) else ""


def identidad_fila(fila):
    """Exige identidad fiscal del proveedor y del comprador BU, tipo, número y fecha."""
    provisionales = {c.strip() for c in str(fila.get("campos_provisionales") or "").split("|")}
    if provisionales & {"emisor_nif", "destinatario_nif", "numero_documento", "fecha_documento", "clasificacion_manual"}:
        return None
    nif = nif_proveedor(fila)
    if not nif or fila.get("tipo_documento") not in ("factura", "factura_rectificativa", "albaran"):
        return None
    numero = str(fila.get("numero_documento") or "").strip().upper()
    if not numero:
        return None
    try:
        # Un número repetido en distintos ejercicios puede ser una factura
        # independiente; dos PDF del mismo documento y fecha no lo son.
        fecha = date.fromisoformat(str(fila.get("fecha_documento") or ""))
    except ValueError:
        return None
    identidad = hashlib.sha256(json.dumps([nif, fila["tipo_documento"], numero, str(fecha)]).encode()).hexdigest()
    return nif, identidad


def campos_manuales(fila):
    """Recupera solo nombres de campos revisados, nunca su valor histórico."""
    campos = set(str(fila.get("campos_revisados_manualmente") or "").split(" | "))
    for linea in fila.get("lineas_materiales") or []:
        campos.update(str(linea.get("campos_revisados_manualmente_linea") or "").split(" | "))
    return sorted(campos & CAMPOS_REVISABLES)


def etiquetas_texto(fila, texto):
    """Aprende pistas de etiquetas y encabezados que realmente aparecen.

    Las etiquetas de cabecera son lugares candidatos, no una prueba nueva
    de asociación. Para pedido se exige la asociación local corroborada.
    La tabla se aprende solo de una línea con columnas reconocibles y
    cuando al menos una línea de material está corroborada.
    """
    pistas = []
    lineas = texto.splitlines()
    for campo, etiquetas in ETIQUETAS.items():
        if not fila.get(campo):
            continue
        for etiqueta in etiquetas:
            # La etiqueta debe aparecer como palabra (no como subcadena).
            if re.search(r"(?<!\w)" + re.escape(etiqueta) + r"(?!\w)", texto, re.I):
                pistas.append((f"etiqueta_{campo}", etiqueta))
    confirmados = {normalizar_referencia_pedido(r) for r in str(fila.get("pedido_bermudez_impreso") or "").split(" | ") if r}
    for pedido in extraer_pedidos_locales(texto, fila):
        if normalizar_referencia_pedido(pedido["referencia"]) not in confirmados:
            continue
        # La etiqueta procede de expresiones regulares fijas del módulo de
        # pedidos; limitarla a caracteres de etiqueta, sin datos de factura.
        etiqueta = pedido["etiqueta"].strip()
        if len(etiqueta) <= 50 and re.fullmatch(r"[\w .º°]+", etiqueta):
            pistas.append(("etiqueta_pedido_BU", etiqueta.upper()))
    # Una corrección manual de albarán y pedido en líneas de un mismo
    # proveedor enseña el patrón de agrupación, sin almacenar los números
    # concretos de albaranes, pedidos, artículos ni importes.
    campos_linea_manual = set()
    for linea in fila.get("lineas_materiales") or []:
        campos_linea_manual.update(
            str(linea.get("campos_revisados_manualmente_linea") or "").split(" | ")
        )
    if ({"referencia_albaran", "pedido_cliente_linea"} <= campos_linea_manual
            and re.search(r"(?i)\bALBAR[ÁA]N\b", texto)
            and re.search(r"(?i)\bN[º°.]?\s*PEDIDO\b", texto)):
        pistas.append(("estructura_albaran_pedido_por_bloque",
                       "Cada línea puede tener pedido y albarán propios. Verificar cambios de bloque y columnas por separado."))
    if any(l.get("estado_linea") == "Corroborada" for l in fila.get("lineas_materiales") or []):
        for linea in lineas:
            posiciones = {}
            for campo, alternativas in COLUMNAS.items():
                for etiqueta in alternativas:
                    m = re.search(r"(?<!\w)" + re.escape(etiqueta) + r"(?!\w)", linea, re.I)
                    if m:
                        posiciones[campo] = (m.start(), etiqueta)
                        break
            if "Cantidad" in posiciones and ("Referencia material" in posiciones or "Descripción" in posiciones):
                orden = sorted(posiciones, key=lambda campo: posiciones[campo][0])
                # Ejemplo: «Artículo (Referencia material) | Descripción |
                # Cantidad | Ud. (Unidad)». Se guardan los términos reales
                # reconocidos, no los datos de las filas.
                rotulos = [posiciones[c][1] if posiciones[c][1] == c
                           else f"{posiciones[c][1]} ({c})" for c in orden]
                pistas.append(("orden_columnas_materiales", " | ".join(rotulos)))
    return sorted(set(pistas))


def observacion(fila, texto=None, anterior=None):
    """Construye el resumen por PDF y preserva pistas verificables anteriores.

    Si se corrige un campo clave, se invalidan las etiquetas aprendidas para
    ese PDF hasta poder releerlo. No se aprende de versiones en conflicto.
    """
    identidad = identidad_fila(fila)
    if not identidad or fila.get("estado") == "Duplicado contenido":
        return None
    if fila.get("estado_versiones") == "Versiones con diferencias":
        return None
    nif, clave = identidad
    revisados = campos_manuales(fila)
    pistas = []
    provisionales = {c.strip() for c in str(fila.get("campos_provisionales") or "").split("|")}
    nombre = "" if "emisor_nombre" in provisionales else nombre_seguro(fila.get("emisor_nombre"))
    if (nombre and (not fila.get("origen_nombre_proveedor") or "emisor_nombre" in revisados)
            and ("emisor_nif" not in revisados or "emisor_nombre" in revisados)):
        pistas.append(("razon_social_revisada" if "emisor_nombre" in revisados else "razon_social_leida", nombre))
        # Un alias solo si ya fue leído y el NIF no se cambió manualmente:
        # no asociar la razón social de otro contribuyente por accidente.
        alias = nombre_seguro(fila.get("emisor_nombre_extraido"))
        if "emisor_nombre" in revisados and "emisor_nif" not in revisados and alias and compacto(alias) != compacto(nombre):
            pistas.append(("nombre_alternativo_leido", alias))
    mascara = formato(fila.get("numero_documento"))
    if mascara:
        pistas.append(("formato_numero", mascara))
    for pedido in str(fila.get("pedido_bermudez_impreso") or "").split(" | "):
        mascara = formato(pedido)
        if mascara and not str(fila.get("estado_pedidos_bermudez") or "").startswith("Pedido no comprobado"):
            pistas.append(("formato_pedido_BU", mascara))
    for campo in revisados:
        pistas.append(("campo_revisado", campo))
    lineas_validas = [l for l in fila.get("lineas_materiales") or [] if l.get("estado_linea") == "Corroborada"]
    for l in lineas_validas:
        mascara = formato(l.get("referencia_material"))
        if mascara:
            pistas.append(("formato_referencia_material", mascara))
    # La firma sirve solo para invalidar pistas si cambian los datos, no se
    # transmite a OpenAI. No conserva valores financieros en la memoria.
    firma = hashlib.sha256(json.dumps([nif, clave,
        [fila.get(c) for c in ETIQUETAS], fila.get("pedido_bermudez_impreso"),
        bool(lineas_validas)], ensure_ascii=False).encode()).hexdigest()
    if texto is not None:
        # Si el OCR local no puede corroborar los NIF, no se aprenden
        # etiquetas del documento. Los campos humanos siguen aprovechables.
        texto_pistas = etiquetas_texto(fila, texto) if {nif, NIF_PROPIO} <= nif_en_texto(texto) else []
        leido = True
    elif anterior and anterior.get("firma") == firma and anterior.get("version") == VERSION_MEMORIA:
        texto_pistas = anterior.get("pistas_texto", [])
        leido = bool(anterior.get("texto_leido"))
    else:
        texto_pistas, leido = [], False
    return nif, clave, {"version": VERSION_MEMORIA, "firma": firma,
        "pistas": sorted(set(pistas)), "pistas_texto": texto_pistas, "texto_leido": leido}


def guardar_observacion(db, fila, texto=None):
    """Actualiza o retira la observación correspondiente al SHA, de forma idempotente."""
    huella = str(fila.get("sha256") or "")
    if not re.fullmatch(r"[a-f0-9]{64}", huella) or fila.get("estado") == "Duplicado contenido":
        return False
    existente = db.execute("SELECT nif,identidad,datos FROM memoria_proveedor_observaciones WHERE sha256=?", (huella,)).fetchone()
    anterior = json.loads(existente[2]) if existente else None
    resultado = observacion(fila, texto, anterior)
    if resultado is None:
        # Retirar si una revisión humana o una comparación descubrió
        # identidad errónea. Un fallo transitorio de API no borra memoria.
        if existente and (campos_manuales(fila) or fila.get("estado_versiones") == "Versiones con diferencias"):
            db.execute("DELETE FROM memoria_proveedor_observaciones WHERE sha256=?", (huella,))
            db.commit()
        return False
    nif, clave, datos = resultado
    serializado = json.dumps(datos, ensure_ascii=False, sort_keys=True)
    if existente and (nif, clave, serializado) == tuple(existente):
        return False
    db.execute("""INSERT INTO memoria_proveedor_observaciones(sha256,nif,identidad,tipo,datos,actualizado)
        VALUES (?,?,?,?,?,?) ON CONFLICT(sha256) DO UPDATE SET
        nif=excluded.nif,identidad=excluded.identidad,tipo=excluded.tipo,
        datos=excluded.datos,actualizado=excluded.actualizado""",
        (huella, nif, clave, fila["tipo_documento"], serializado, fecha_proceso()[0]))
    db.commit()
    return True


def aprender_ronda(db, filas, entrada=None, ocr_total=False):
    """Migra histórico y revisiones sin IA; solo relee PDF si faltan pistas.

    La ruta debe pertenecer a la zona de trabajo y la huella debe coincidir.
    En el editor web (sin PDF local) se aprenden las decisiones manuales
    inmediatamente y se conservan las etiquetas previas si siguen válidas.
    """
    from .lectura_pdf import leer_pdf
    from .almacenamiento import sha256
    cambios = 0
    for fila in filas:
        if fila.get("estado") == "Duplicado contenido":
            continue
        # Primero guarda las correcciones y comprueba si aún faltan etiquetas.
        cambios += int(guardar_observacion(db, fila))
        if not entrada or not identidad_fila(fila) or fila.get("estado_versiones") == "Versiones con diferencias":
            continue
        dato = db.execute("SELECT datos FROM memoria_proveedor_observaciones WHERE sha256=?", (fila.get("sha256"),)).fetchone()
        if not dato or json.loads(dato[0]).get("texto_leido"):
            continue
        try:
            raiz = Path(entrada).resolve()
            ruta = (raiz / fila["archivo_original"]).resolve()
            if not ruta.is_relative_to(raiz) or not ruta.is_file() or sha256(ruta) != fila["sha256"]:
                continue
            texto, _ = leer_pdf(ruta, ocr_total=ocr_total)
        except (ValueError, KeyError, OSError, subprocess.SubprocessError):
            continue
        cambios += int(guardar_observacion(db, fila, texto))
    return cambios


def perfil_proveedor(db, nif, excluir_sha=""):
    """Agrega señales de documentos independientes, no de copias del mismo PDF.

    Una pista de una sola factura ya es orientativa; las recurrentes y las
    confirmadas manualmente tienen prioridad. El contexto tiene tamaño fijo.
    """
    registros = db.execute("""SELECT identidad,tipo,datos FROM memoria_proveedor_observaciones
        WHERE nif=? AND sha256<>? ORDER BY actualizado DESC,sha256 LIMIT 200""", (nif, excluir_sha)).fetchall()
    por_identidad = defaultdict(set)
    for identidad, tipo, datos in registros:
        d = json.loads(datos)
        for campo, valor in d.get("pistas", []) + d.get("pistas_texto", []):
            por_identidad[identidad].add((tipo, campo, valor))
    if not por_identidad:
        return None
    frecuencias = defaultdict(int)
    for pistas in por_identidad.values():
        for pista in pistas:
            frecuencias[pista] += 1
    # Primeras pistas de cada familia para impedir que los formatos de
    # artículos desplacen las etiquetas de número, pedido e impuestos.
    prioridad = {"razon_social_revisada": 0, "razon_social_leida": 1,
                 "nombre_alternativo_leido": 1, "campo_revisado": 2,
                 "formato_numero": 3, "formato_pedido_BU": 4,
                 "etiqueta_pedido_BU": 4, "estructura_albaran_pedido_por_bloque": 5,
                 "orden_columnas_materiales": 6}
    orden = sorted(frecuencias, key=lambda p: (prioridad.get(p[1], 6 if p[1].startswith("etiqueta_") else 7),
                                               -frecuencias[p], p))
    familias = defaultdict(int)
    pistas = []
    for tipo, campo, valor in orden:
        if familias[(tipo, campo)] >= (4 if campo == "campo_revisado" else 2):
            continue
        pistas.append({"tipo": tipo, "campo": campo, "pista": valor, "documentos": frecuencias[(tipo, campo, valor)]})
        familias[(tipo, campo)] += 1
        if len(pistas) == MAX_PISTAS:
            break
    return {"nif": nif, "documentos_independientes": len(por_identidad), "pistas": pistas}


def contexto_para_pdf(db, texto, huella):
    """Selecciona únicamente el proveedor fiscal inequívoco del PDF actual."""
    from .productos_qp import perfil as perfil_qp
    qp=perfil_qp(texto)
    if qp:return qp
    nifs = nif_en_texto(texto)
    externos = nifs - {NIF_PROPIO}
    if NIF_PROPIO not in nifs or len(externos) != 1:
        return None
    nif = next(iter(externos))
    perfil = perfil_proveedor(db, nif, excluir_sha=huella)
    from .dquarzo import perfil as perfil_dq
    return perfil_dq(texto,perfil if perfil and perfil["pistas"] else None)


def registrar_uso(db, huella, modelo, fase, contexto):
    """Registra el contexto exacto de una llamada intentada, sin clave ni PDF."""
    if not contexto:
        return
    db.execute("""INSERT INTO memoria_proveedor_usos(sha256,modelo,fase,nif,contexto,fecha)
        VALUES (?,?,?,?,?,?) ON CONFLICT (sha256,modelo,fase) DO UPDATE SET
        nif=excluded.nif,contexto=excluded.contexto,fecha=excluded.fecha""",
        (huella, modelo, fase, contexto["nif"],
         json.dumps(contexto, ensure_ascii=False), fecha_proceso()[0]))
    db.commit()

def nombres_confirmados_memoria(db):
    """Recupera razones sociales que una persona confirmó para un NIF.

    No se copia ningún número de pedido, importe o fecha de otra factura.
    Si hay dos nombres corregidos distintos para un mismo NIF, se exige
    revisión; los alias solo proceden de esa misma decisión humana.
    """
    nombres = defaultdict(dict)
    for nif, contenido in db.execute("SELECT nif,datos FROM memoria_proveedor_observaciones").fetchall():
        try:
            pistas = json.loads(contenido).get("pistas", [])
            for campo, valor in pistas:
                if campo != "razon_social_revisada" or not nombre_seguro(valor):
                    continue
                entrada = nombres[nif].setdefault(compacto(valor), {"nombre": valor, "alias": set()})
                entrada["alias"].update(compacto(v) for c, v in pistas if c == "nombre_alternativo_leido")
        except (ValueError, TypeError):
            continue
    return {nif: next(iter(candidatos.values())) for nif, candidatos in nombres.items() if len(candidatos) == 1}


def nifs_confirmados_memoria(db):
    """Agrupa confirmaciones humanas por proveedor y documento comercial."""
    confirmados = defaultdict(lambda: defaultdict(set))
    for nif, identidad, contenido in db.execute(
        "SELECT nif,identidad,datos FROM memoria_proveedor_observaciones"
    ).fetchall():
        try:
            for campo, valor in json.loads(contenido).get("pistas", []):
                if campo == "campo_revisado" and valor in ("emisor_nif", "destinatario_nif"):
                    confirmados[nif][valor].add(identidad)
        except (ValueError, TypeError):
            continue
    return confirmados


def nifs_aplicables_memoria(fila, confirmados):
    """Solo reutiliza un valor propuesto tras dos facturas distintas previas."""
    from .corroborar_bu import candidatos
    from .revisiones import propuesta
    if str(fila.get("origen_analisis") or "").startswith(("Error API", "Sin análisis")):
        return {}
    if fila.get("clasificacion") in ("otro", "factura_propia", "albaran_propio"):
        return {}
    avisos = candidatos(fila)
    emisor = normalizar_nif(propuesta(fila, "emisor_nif"))
    receptor = normalizar_nif(propuesta(fila, "destinatario_nif"))
    if not emisor or emisor == NIF_PROPIO or receptor != NIF_PROPIO:
        return {}
    temporal = dict(fila, emisor_nif=emisor, destinatario_nif=receptor)
    if temporal.get("clasificacion") in (None, "", "pendiente"):
        temporal["clasificacion"] = "albaran_proveedor" if temporal.get("tipo_documento") == "albaran" else "factura_proveedor"
    identidad = identidad_fila(temporal)
    if not identidad:
        return {}
    ya_revisados = set(str(fila.get("campos_revisados_manualmente") or "").split(" | "))
    valores = {"emisor_nif": emisor, "destinatario_nif": receptor}
    return {campo: valores[campo] for campo in valores
            if campo in avisos and campo not in ya_revisados
            and len(confirmados.get(emisor, {}).get(campo, set()) - {identidad[1]}) >= 2}


def completar_nombre_memoria(fila, nombres):
    """Aplica datos maestros humanos por NIF confirmado, también sin llamada IA."""
    from .nombres_proveedores import nombre_visual, sin_incidencia_nombre
    nif = nif_proveedor(fila)
    if not nif or fila.get("emisor_nombre") or nif not in nombres:
        return False
    datos = nombres[nif]
    candidato = nombre_visual(fila)
    compatibles = {compacto(datos["nombre"]), *datos["alias"]}
    if candidato and compacto(candidato) not in compatibles:
        return False
    fila["emisor_nombre"] = fila["proveedor"] = datos["nombre"]
    fila["cif_proveedor"] = nif
    fila["origen_nombre_proveedor"] = "Memoria PostgreSQL: razón social revisada por el usuario"
    sin_incidencia_nombre(fila)
    return True

# BU DQ perfil 1

# BU referencias por linea v1
