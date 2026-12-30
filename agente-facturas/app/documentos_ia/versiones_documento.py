"""Relaciona PDF distintos que representan una misma factura o albarán.

La huella SHA-256 identifica un archivo, no una operación comercial.
Se compara el número COMPLETO (incluidos separadores y ceros iniciales),
el tipo, el NIF del emisor y la fecha. Se presenta una sola identidad comercial, aunque haya diferencias.
La equivalencia exige cabeceras y líneas extraídas coincidentes y al menos
una versión con tabla completa comprobada. Las dudas reales no se ocultan. No se utiliza IA ni se eliminan PDF.

La relación se calcula después de las revisiones manuales, sobre una copia
de la última ronda de PostgreSQL. Así una edición puede descubrir o resolver
una diferencia sin alterar la extracción original de ninguno de los PDF.
"""

from collections import defaultdict, Counter
from datetime import date
from decimal import Decimal, InvalidOperation
import re
import unicodedata

from .identidad import normalizar_nif
from .pedidos import normalizar_referencia_pedido
from .estado_informe import estado_documento_informe, incidencias_lineas
from pathlib import PurePosixPath

EQUIVALENTES = "PDF equivalentes"
DIFERENTES = "Versiones con diferencias"
INCOMPLETOS = "Equivalencia por comprobar"
DUPLICADO = "Duplicado equivalente"
COLISION_ANTERIOR = "mismo número/fecha, contenido distinto"
TIPOS = {"factura", "factura_rectificativa", "albaran"}
CLASES = {"factura_proveedor", "factura_propia", "albaran_proveedor", "albaran_propio"}


def texto(valor):
    """Normaliza solo presentación: espacios, mayúsculas y Unicode, no códigos."""
    return " ".join(unicodedata.normalize("NFC", str(valor or "")).upper().split())


def numero(valor):
    """Compara cifras estructuradas exactamente, sin redondear ni inferir vacíos."""
    if valor is None or valor == "":
        return None
    literal = str(valor)
    if not re.fullmatch(r"[+-]?\d+(?:\.\d+)?", literal):
        return None
    try:
        n = Decimal(literal)
        return n if n.is_finite() else None
    except InvalidOperation:
        return None


def referencias(valor):
    """Conserva cada referencia completa y permite distinto orden de enumeración."""
    return tuple(sorted({texto(r) for r in str(valor or "").split("|") if texto(r)}))


def identidad_documental(fila):
    """La identidad comercial exige emisor, tipo, número y fecha confirmados."""
    nif = normalizar_nif(fila.get("emisor_nif"))
    tipo = fila.get("tipo_documento")
    referencia = texto(fila.get("numero_documento"))
    if (fila.get("clasificacion") not in CLASES or tipo not in TIPOS
            or not nif or not referencia):
        return None
    try:
        fecha = date.fromisoformat(str(fila.get("fecha_documento") or ""))
    except ValueError:
        return None
    return nif, tipo, referencia, fecha


def importes_completos(fila):
    """Exige importes corroborados y conciliados; la moneda vacía no inventa una divisa."""
    valores = tuple(numero(fila.get(c)) for c in ("base_imponible", "iva", "importe_total"))
    if fila.get("tipo_documento") == "albaran":
        # Un albarán sin valorar puede no mostrar ningún importe.
        return all(v is None for v in valores) or (
            all(v is not None for v in valores)
            and str(fila.get("validacion_importes") or "").startswith("Cuadra"))
    return (all(v is not None for v in valores)
            and str(fila.get("validacion_importes") or "").startswith("Cuadra")
            and abs(valores[0] + valores[1] - valores[2]) <= Decimal(".02"))


def quitar_colision_archivo(fila):
    """Rectifica exclusivamente la falsa incidencia de nombre de las rondas antiguas.

    No aprueba importes o campos ausentes, ni elimina otras incidencias de
    identificación. La revisión de materiales sigue siendo independiente.
    """
    if fila.get("estado") != "Pendiente":
        return
    notas = [n.strip() for n in str(fila.get("motivo") or "").split(";") if n.strip()]
    if COLISION_ANTERIOR not in notas:
        return
    notas = [n for n in notas if n != COLISION_ANTERIOR]
    fila["motivo"] = "; ".join(notas)
    if identidad_documental(fila) and normalizar_nif(fila.get("destinatario_nif")):
        completa = (all(fila.get(c) for c in ("emisor_nombre", "destinatario_nombre"))
                    and importes_completos(fila))
        fila["estado"] = "Clasificado" if completa and not notas else "Clasificado - revisar"
        if not completa and not notas:
            fila["motivo"] = "Cabecera por verificar"


def firma_lineas(fila, exigir_tabla_completa=True):
    """Compara todas las líneas como multiconjunto, conservando multiplicidades.

    No compara página ni posición física: una versión puede repaginarse.
    Se exige cantidad corroborada e identidad de material. Una descripción
    no corroborada por OCR puede coincidir si su referencia sí lo está;
    la descripción es secundaria cuando la referencia está corroborada. Nunca se convierte una
    cantidad propuesta en una equivalencia confirmada. La firma de líneas
    extraídas también permite contrastar una versión cuya integridad no se confirmó.
    """
    lineas = fila.get("lineas_materiales") or []
    if not lineas or (exigir_tabla_completa and fila.get("tabla_completa_detalle") is not True):
        return None
    firma = Counter()
    for linea in lineas:
        ref, desc = texto(linea.get("referencia_material")), texto(linea.get("descripcion_material"))
        cantidad = numero(linea.get("cantidad"))
        notas = {n.strip() for n in str(linea.get("motivo_linea") or "").split(";") if n.strip()}
        corroborada = linea.get("estado_linea") == "Corroborada"
        descripcion_solamente = bool(ref and notas == {"Descripción no corroborada"})
        if cantidad is None or not (ref or desc) or not (corroborada or descripcion_solamente):
            return None
        firma[(ref, "" if ref else desc, cantidad, texto(linea.get("unidad")),
               texto(linea.get("referencia_albaran")), normalizar_referencia_pedido(linea.get("pedido_cliente_linea")))] += 1
    return firma


def duda_solo_integridad(motivo):
    """Solo acepta incertidumbre genérica, no evidencia de filas/páginas ausentes."""
    limpio = texto(motivo).rstrip(".")
    return not limpio or bool(re.fullmatch(
        r"(?:NO SE (?:HA PODIDO|PUDO|PUEDE|PODÍA) CONFIRMAR (?:QUE SE HAYAN EXTRAÍDO TODAS LAS LÍNEAS DE MATERIALES|LA (?:INTEGRIDAD|EXTRACCIÓN COMPLETA) DE LA TABLA)|"
        r"TABLA COMPLETA SIN CONFIRMAR|TABLA NO CORROBORADA|INTEGRIDAD DE LA TABLA NO CONFIRMADA|NO SE HA PODIDO CONFIRMAR TODA LA TABLA|NO SE HA CONFIRMADO QUE LA TABLA ESTÉ COMPLETA)", limpio))


def detalle_usable(fila):
    """Una revisión humana negativa o una lectura realmente incompleta bloquea."""
    if str(fila.get("origen_integridad_detalle") or "").startswith("Integridad pendiente según revisión manual"):
        return False
    if fila.get("estado_detalle") not in ("Detalle corroborado", "Revisar detalle"):
        return False
    if not duda_solo_integridad(fila.get("motivo_detalle")):
        return False
    return firma_lineas(fila, exigir_tabla_completa=False) is not None


def normalizar_detalle_corroborado(fila):
    """Quita únicamente alertas residuales de integridad ya resueltas."""
    if fila.get("tabla_completa_detalle") is not True or not detalle_usable(fila):
        return
    if any(l.get("estado_linea") != "Corroborada" for l in fila.get("lineas_materiales", [])):
        return
    fila["estado_detalle"] = "Detalle corroborado"
    fila["lineas_por_revisar"] = 0
    fila["motivo_detalle"] = ""
    if fila.get("estado") == "Clasificado - revisar" and duda_solo_integridad(fila.get("motivo")):
        # La cabecera no debe seguir pendiente por una alerta exclusiva del
        # detalle una vez resuelta, pero no se perdonan importes/identidad.
        nif, receptor = normalizar_nif(fila.get("emisor_nif")), normalizar_nif(fila.get("destinatario_nif"))
        from .configuracion import NIF_PROPIO
        roles = (receptor == NIF_PROPIO and nif and nif != NIF_PROPIO if str(fila.get("clasificacion")).endswith("_proveedor")
                 else nif == NIF_PROPIO and receptor and receptor != NIF_PROPIO)
        if (identidad_documental(fila) and roles and importes_completos(fila)
                and all(fila.get(c) for c in ("emisor_nombre", "destinatario_nombre"))
                and not str(fila.get("estado_pedidos_bermudez") or "").startswith(("Pedido no comprobado", "Pedido localizado; revisar identidad"))
                and not str(fila.get("origen_analisis") or "").startswith(("Error API", "Sin análisis"))):
            fila["estado"] = "Clasificado"
            fila["motivo"] = ""


def datos_cabecera(fila):
    """Devuelve datos relevantes para comparar versiones, sin usar el nombre del archivo."""
    return {
        "Dirección documental": fila.get("clasificacion"),
        "NIF destinatario": normalizar_nif(fila.get("destinatario_nif")),
        "Base imponible": numero(fila.get("base_imponible")),
        "IVA": numero(fila.get("iva")),
        "Total": numero(fila.get("importe_total")),
        "Moneda": texto(fila.get("moneda")),
        "Pedidos BU": tuple(sorted({normalizar_referencia_pedido(r) for r in
                                    referencias(fila.get("pedido_bermudez_impreso"))})),
        "Albaranes asociados": referencias(fila.get("numeros_albaran")),
        "Fecha de vencimiento": texto(fila.get("fecha_vencimiento")),
        "Importe de vencimiento": numero(fila.get("importe_vencimiento")),
    }


def comparar_versiones(a, b):
    """Distingue igualdad verificada, diferencias e información insuficiente.

    Si un dato falta en uno de los PDF no se presupone que sea cero.
    Las diferencias entre valores presentes se señalan aunque falte detalle.
    """
    cab_a, cab_b = datos_cabecera(a), datos_cabecera(b)
    diferencias = [f"{c}: {cab_a[c]} frente a {cab_b[c]}" for c in cab_a
                   if cab_a[c] not in (None, "", ()) and cab_b[c] not in (None, "", ())
                   and cab_a[c] != cab_b[c]]
    detalle_a, detalle_b = firma_lineas(a, False), firma_lineas(b, False)
    if detalle_a is not None and detalle_b is not None and detalle_a != detalle_b:
        # Mostrar la diferencia real, no una alarma genérica. Cada firma
        # incluye referencia, descripción, cantidad, unidad y asociaciones.
        for fila, diferencia in ((a, detalle_a - detalle_b), (b, detalle_b - detalle_a)):
            archivo = PurePosixPath(str(fila.get("archivo_original") or "PDF sin nombre")).name
            for (ref, desc, cantidad, unidad, albaran, pedido), veces in list(diferencia.items())[:3]:
                datos = f"{ref or desc}, {cantidad} {unidad}".strip()
                datos += f", descripción {desc}" if ref and desc else ""
                datos += f", albarán {albaran}" if albaran else ""
                datos += f", pedido {pedido}" if pedido else ""
                diferencias.append(f"{archivo}: {datos} ({veces} línea(s) sin correspondencia exacta)")
            if len(diferencia) > 3:
                diferencias.append(f"{archivo}: {len(diferencia)-3} diferencias más; desplegar comparación")
    if diferencias:
        return DIFERENTES, "; ".join(diferencias)
    if (cab_a == cab_b and cab_a["NIF destinatario"]
            and importes_completos(a) and importes_completos(b)
            and detalle_a is not None and detalle_a == detalle_b
            and any(f.get("tabla_completa_detalle") is True for f in (a, b))
            and all(detalle_usable(f) for f in (a, b))
            and not any(f.get("estado") == "Pendiente"
                        or (f.get("estado") == "Clasificado - revisar" and not duda_solo_integridad(f.get("motivo")))
                        or str(f.get("origen_analisis") or "").startswith(("Error API", "Sin análisis"))
                        or str(f.get("estado_pedidos_bermudez") or "").startswith(("Pedido no comprobado", "Pedido localizado; revisar identidad"))
                        for f in (a, b))):
        return EQUIVALENTES, ""
    # Cuando no hay diferencia comprobada, indicamos EXACTAMENTE por qué
    # falta evidencia, identificando el archivo y sus líneas si es posible.
    faltantes = []
    campos_incompletos = [c for c in cab_a if cab_a[c] != cab_b[c]]
    if campos_incompletos:
        faltantes.append("Valores de cabecera ausentes en una versión: " + ", ".join(campos_incompletos))
    for fila, detalle in ((a, detalle_a), (b, detalle_b)):
        notas = []
        if not normalizar_nif(fila.get("destinatario_nif")):
            notas.append("NIF destinatario sin confirmar")
        if not importes_completos(fila):
            faltan = [etiqueta for campo, etiqueta in (("base_imponible", "Base"), ("iva", "IVA"),
                      ("importe_total", "Total")) if numero(fila.get(campo)) is None]
            notas.append("Importes ausentes: " + ", ".join(faltan) if faltan else
                         "Importes sin conciliación confirmada: " + (fila.get("validacion_importes") or "sin validación"))
        if detalle is None or fila.get("tabla_completa_detalle") is not True or not detalle_usable(fila):
            if not fila.get("lineas_materiales"):
                notas.append("no hay líneas extraídas")
            elif fila.get("tabla_completa_detalle") is not True:
                notas.append("No se ha podido confirmar que se hayan extraído todas las líneas de materiales")
            if fila.get("motivo_detalle") and not duda_solo_integridad(fila["motivo_detalle"]):
                notas.append(fila["motivo_detalle"])
            if str(fila.get("origen_integridad_detalle") or "").startswith("Integridad pendiente según revisión manual"):
                notas.append("Tabla pendiente según revisión manual")
            notas.extend(incidencias_lineas(fila, limite=2))
            if fila.get("lineas_materiales") and not notas:
                notas.append("alguna cantidad, referencia o validación de línea falta")
        if fila.get("estado") == "Pendiente" or (fila.get("estado") == "Clasificado - revisar" and not duda_solo_integridad(fila.get("motivo"))):
            notas.append(fila.get("motivo") or "cabecera pendiente")
        if str(fila.get("estado_pedidos_bermudez") or "").startswith(("Pedido no comprobado", "Pedido localizado; revisar identidad")):
            notas.append(fila["estado_pedidos_bermudez"])
        if notas:
            nombre = PurePosixPath(str(fila.get("archivo_original") or "PDF sin nombre")).name
            faltantes.append(nombre + ": " + "; ".join(notas))
    return INCOMPLETOS, "; ".join(faltantes) or "Falta validar la extracción de una versión"

def cuentas_de(filas):
    """Reúne los buzones de todos los archivos de una factura."""
    cuentas = set()
    for fila in filas:
        cuentas.update(c.strip() for c in str(fila.get("buzones_documento") or "").split("|") if c.strip())
        if fila.get("buzon_origen"):
            cuentas.add(fila["buzon_origen"])
    return " | ".join(sorted(cuentas))


def datos_pdf(fila):
    """Conserva cada enlace y su procedencia sin sustituir el PDF original."""
    return {c: fila.get(c) or "" for c in (
        "sha256", "archivo_original", "sharepoint_url", "ruta_destino", "buzones_documento", "buzon_origen")}


def relacionar_versiones(filas):
    """Asocia todas las versiones a una sola identidad comercial.

    Conserva una fila física por SHA, incluida la extracción y revisión de
    cada PDF. Selecciona una cabecera representativa para el informe y Excel.
    Una discrepancia NO convierte la versión secundaria en un duplicado
    confirmado: ambas permanecen accesibles y la identidad exige revisión.
    Solo una equivalencia completa permite archivar el PDF secundario como
    duplicado. La relación se recalcula a partir de la ronda original.
    """
    grupos = defaultdict(list)
    for fila in filas:
        if fila.get("estado") == "Duplicado contenido":
            continue
        normalizar_detalle_corroborado(fila)
        identidad = identidad_documental(fila)
        if identidad and fila.get("sha256"):
            grupos[identidad].append(fila)
    for miembros in grupos.values():
        distintos = {f["sha256"]: f for f in miembros}
        if len(distintos) < 2:
            continue
        versiones = list(distintos.values())
        # Selecciona primero una versión realmente completa y utilizable.
        # Todas las secundarias se comparan con ella; no se exige que dos
        # copias secundarias tengan por separado certificada la integridad.
        orden = {"Clasificado": 0, "Revisar": 1, "Pendiente": 2}
        versiones.sort(key=lambda f: (not (f.get("tabla_completa_detalle") is True and detalle_usable(f)),
                                     orden.get(estado_documento_informe(f)[0], 3),
                                     not bool(f.get("fecha_revision_manual")), f["sha256"]))
        decisiones = {f.get("eleccion_pdf") for f in versiones}
        eleccion = next(iter(decisiones)) if len(decisiones)==1 else ""
        escogida = next((f for f in versiones if eleccion == firma_grupo(distintos)+"."+f["sha256"]
                         and importes_completos(f)),None)
        if escogida:
            versiones.remove(escogida)
            versiones.insert(0,escogida)
        principal = versiones[0]
        comparaciones = [comparar_versiones(principal, b) for b in versiones[1:]]
        equivalentes = all(estado == EQUIVALENTES for estado, _ in comparaciones)
        if escogida:
            estado, motivo = "Principal elegida manualmente", "Las demás versiones se conservan en Duplicadas."
        elif equivalentes:
            estado, motivo = EQUIVALENTES, ""
        else:
            estado = DIFERENTES if any(e == DIFERENTES for e, _ in comparaciones) else INCOMPLETOS
            motivo = "; ".join(sorted({m for e, m in comparaciones if e == estado and m}))
        enlaces = [datos_pdf(f) for f in versiones]
        cuentas = cuentas_de(versiones)
        for fila in versiones:
            fila["sha256_documento_principal"] = principal["sha256"]
            fila["estado_versiones"] = estado
            fila["motivo_versiones"] = motivo
            fila["versiones_pdf"] = enlaces
            if (equivalentes or escogida) and fila is not principal:
                fila["estado"] = DUPLICADO
        principal["buzones_documento"] = cuentas
    return filas


def firma_grupo(hashes):
    import hashlib
    return hashlib.sha256("|".join(sorted(set(hashes))).encode()).hexdigest()


def elegir_version(db, originales, sha, firma):
    """Decisión explícita, limitada al conjunto de originales que vio el usuario."""
    from .revisiones import aplicar_revisiones
    from .tiempos import fecha_proceso
    filas = aplicar_revisiones(db, originales)
    elegida = next((f for f in filas if f.get("sha256")==sha and f.get("estado")!="Duplicado contenido"), {})
    grupo = {v["sha256"] for v in elegida.get("versiones_pdf", [])}
    if sha not in grupo or len(grupo)<2 or firma_grupo(grupo)!=firma:
        raise ValueError("Las versiones han cambiado. Recarga el informe y compara los originales.")
    if not importes_completos(elegida):
        raise ValueError("Revisa los importes de este PDF antes de elegirlo como principal.")
    fecha = fecha_proceso()[0]
    with db:
        for h in sorted(grupo):
            db.execute("INSERT INTO revisiones_manuales(sha256,linea,campo,anterior,nuevo,fecha) VALUES (?,?,?,?,?,?)",
                       (h,"","eleccion_pdf",elegida.get("eleccion_pdf",""),firma+"."+sha,fecha))
