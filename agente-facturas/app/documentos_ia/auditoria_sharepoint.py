"""Auditoría de la ubicación real de los PDF en SharePoint.

La tabla de PostgreSQL almacena la última ubicación conocida, no una
lectura en vivo de la biblioteca. Consultamos las carpetas mediante
Graph y cruzamos sus identificadores reales con el registro por SHA.
No descargamos PDF, no usamos IA, no movemos ni eliminamos archivos.
Las copias no registradas se muestran como tales; no se presupone que
correspondan a un documento tratado aunque su nombre se parezca.
"""

from .procedencia import buzon_revision
from .destinos_sharepoint import REVISION, DUPLICADAS, NO_IDENTIFICADAS, PROCESADAS, estado_y_carpeta
from .estado_informe import estado_documento_informe
from .enlaces_sharepoint import ResolutorEnlaces, enlace_sharepoint
from .repositorio_sharepoint import objetos_registrados
from .revisiones import cargar_ronda, aplicar_revisiones


CARPETAS_AUDITADAS = (PROCESADAS, REVISION, DUPLICADAS, NO_IDENTIFICADAS)


def listar_archivos(sp, estado):
    """Enumera archivos reales en la carpeta y sus subcarpetas, sin leer contenido."""
    pendientes = [(sp.estados[estado], (estado,))]
    visitados = set()
    while pendientes:
        padre, ruta = pendientes.pop()
        if padre in visitados:
            continue
        visitados.add(padre)
        for item in sp.hijos(padre):
            nombre = item.get("name") or "(sin nombre)"
            if "folder" in item and item.get("id"):
                pendientes.append((item["id"], (*ruta, nombre)))
            elif "file" in item:
                yield item, (*ruta, nombre)


def auditar_carpetas(db, sp, imprimir=print):
    """Contrasta las tres carpetas de incidencias con los documentos registrados.

    Cada resultado incluye el nombre real, el estado del análisis, los
    motivos pendientes y la URL de acceso corporativo cuando existe.
    También indica documentos que PostgreSQL sitúa allí, pero que no están
    incluidos en el listado real de esa carpeta.
    """
    originales, _ = cargar_ronda(db)
    filas = aplicar_revisiones(db, originales)
    por_sha = {f["sha256"]: f for f in filas if f.get("sha256") and f.get("estado") != "Duplicado contenido"}
    registrados = objetos_registrados(db, sp)
    por_id = {identificador: huella for huella, (identificador, _) in registrados.items()}
    resolutor = ResolutorEnlaces(sp)
    resumen = {"carpetas": {}, "descuadres": 0, "sin_registro": 0}
    fisicos = {}
    for estado in CARPETAS_AUDITADAS:
        if estado not in sp.estados:
            continue
        carpeta = sp.obtener(sp.estados[estado])
        url = enlace_sharepoint(carpeta.get("webUrl")) or resolutor.url_carpeta(sp.estados[estado])
        imprimir(f"\n=== {estado} ===")
        if url:
            imprimir("Carpeta real: " + url)
        total = pdfs = 0
        for item, ruta in listar_archivos(sp, estado):
            total += 1
            es_pdf = item.get("name", "").lower().endswith(".pdf")
            pdfs += int(es_pdf)
            huella = por_id.get(item.get("id"))
            fila = por_sha.get(huella)
            fisicos[item["id"]] = estado
            imprimir("  " + "/".join(ruta))
            if fila:
                actual, motivo, esperado = estado_y_carpeta(fila)
                previo = fila.get("estado_sharepoint") or "sin estado guardado"
                imprimir(f"    Documento: {fila.get('numero_documento') or 'sin número'} | {actual} | PostgreSQL: {previo}")
                if motivo:
                    imprimir("    Motivo: " + motivo)
                if previo != estado or esperado != estado or (estado == REVISION and (len(ruta) != 3 or ruta[1].casefold() != buzon_revision(registrados[huella][1],fila).casefold())):
                    resumen["descuadres"] += 1
                    imprimir("    INCIDENCIA: la carpeta física no coincide con el estado documental efectivo.")
            elif huella:
                imprimir("    Registrado en la cola, todavía sin análisis en esta ronda.")
            else:
                resumen["sin_registro"] += 1
                imprimir("    SIN REGISTRO: no se moverá ni eliminará automáticamente.")
            if es_pdf:
                enlace, _ = resolutor.resolver(item, estado_verificado=True)
                if enlace:
                    imprimir("    PDF: " + enlace)
        resumen["carpetas"][estado] = {"archivos": total, "pdf": pdfs}
        imprimir(f"Total físico: {total} archivo(s), {pdfs} PDF.")
    # Ausencias verificadas por listado, no por el nombre ni por el hash.
    for huella, fila in por_sha.items():
        previo = fila.get("estado_sharepoint")
        if previo not in CARPETAS_AUDITADAS:
            continue
        identificador = registrados.get(huella, ("", ""))[0]
        if identificador not in fisicos:
            resumen["descuadres"] += 1
            imprimir(f"INCIDENCIA: {fila.get('numero_documento') or fila.get('archivo_original')} "
                     f"figura en PostgreSQL como {previo}, pero no aparece en las carpetas auditadas.")
            if identificador:
                try:
                    item = sp.obtener(identificador)
                    imprimir("  Ubicación actual por ID: " + str(sp.estado_de_item(item) or "fuera del repositorio"))
                except (ValueError, RuntimeError, OSError, KeyError) as error:
                    imprimir("  No se pudo recuperar el objeto por ID: " + str(error))
    imprimir("\nAuditoría física: " + str(resumen))
    return resumen


def verificar_publicacion_fisica(sp, recuperados, estados_remotos, imprimir=print):
    """Confirma al final de la publicación que los ID aparecen en sus carpetas.

    No se considera confirmada una ubicación por el simple éxito del PATCH
    ni por una etiqueta de PostgreSQL. Las tres carpetas de atención se
    enumeran de nuevo tras los movimientos. Si hay discrepancia, registra
    el estado físico que se ha visto, o «Sin verificar» si no se encontró.
    Nunca borra, crea ni reintenta movimientos por su cuenta.
    """
    fisicos = {}
    cantidades = {}
    errores = 0
    comprobadas = set()
    for estado in CARPETAS_AUDITADAS:
        if estado not in sp.estados:
            continue
        try:
            items = list(listar_archivos(sp, estado))
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            imprimir(f"No se pudo verificar físicamente {estado}: {error}")
            errores += 1
            continue
        comprobadas.add(estado)
        cantidades[estado] = sum(item.get("name", "").lower().endswith(".pdf") for item, _ in items)
        fisicos.update({item["id"]: estado for item, _ in items if item.get("id")})
    for huella, anterior in list(estados_remotos.items()):
        if huella not in recuperados:
            continue
        identificador = recuperados[huella][0]["id"]
        fisico = fisicos.get(identificador)
        if fisico and fisico != anterior:
            imprimir(f"INCIDENCIA de ubicación: {huella[:12]}: Graph indicaba {anterior}, listado real {fisico}.")
            estados_remotos[huella] = fisico
            errores += 1
        elif anterior in CARPETAS_AUDITADAS and not fisico:
            imprimir(f"INCIDENCIA: {huella[:12]} no se pudo confirmar en el listado real de {anterior}.")
            estados_remotos[huella] = "Sin verificar"
            errores += 1
    imprimir("PDF existentes físicamente en SharePoint: " + str(cantidades))
    return {"pdf_por_carpeta": cantidades, "carpetas_verificadas": len(comprobadas), "incidencias": errores}
