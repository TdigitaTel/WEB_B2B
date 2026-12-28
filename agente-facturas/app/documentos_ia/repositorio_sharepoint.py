"""Repositorio canónico de documentos: SharePoint, no el disco del Mac.

Registra los objetos remotos cargados en las carpetas de los buzones,
recupera los PDF por ID para que el analizador trabaje en un directorio
temporal y mueve el mismo objeto cuando termina su clasificación. La
huella se verifica antes de mover. Este modo nunca elimina documentos.
"""
from . import traza
from collections import defaultdict
from dataclasses import replace
from pathlib import Path, PurePosixPath
import hashlib
import os

from .almacenamiento import nombre_seguro, sha256
from .cola_sharepoint import clave_destino
from .destinos_sharepoint import datos_publicables, PROCESADAS, REVISION, NO_IDENTIFICADAS, DUPLICADAS, CARPETAS_ESTADO, RESPALDO, CARPETAS_REPOSITORIO
from .estado_informe import estado_documento_informe
from .procedencia import BUZONES, MODO_CONSOLIDADO, origen_archivo
from .publicar_sharepoint import carpeta_destino, comprobar_legado
from .filtro_asuntos import asuntos_excluidos, huellas_autorizadas


def registrar_objeto_existente(db, sp, cuenta, item, archivo):
    """Registra un PDF que ya está en una carpeta de revisión del buzón.

    No se mueve ni elimina una copia agregada manualmente. Si ya hay otro
    objeto registrado para esos mismos bytes se conserva la referencia
    canónica y la incidencia queda visible al operador.
    """
    huella = sha256(archivo)
    destino = clave_destino(sp)
    ruta = "sharepoint/" + hashlib.sha256(item["id"].encode()).hexdigest() + "/" + nombre_seguro(item["name"])
    with db:
        db.execute("""INSERT INTO fuentes_cola_sharepoint(destino,sha256,buzon,archivo_original)
            VALUES (?,?,?,?) ON CONFLICT DO NOTHING""", (destino, huella, cuenta, ruta))
        db.execute("SELECT pg_advisory_xact_lock(hashtext(?),hashtext(?))", (destino, huella))
        publicado = db.execute("SELECT item_id FROM publicaciones_sharepoint WHERE destino=? AND sha256=?",
                              (destino, huella)).fetchone()
        cola = db.execute("SELECT item_id,estado FROM cola_sharepoint WHERE destino=? AND sha256=?",
                         (destino, huella)).fetchone()
        actual = publicado[0] if publicado else (cola[0] if cola and cola[1] != "retirado" else None)
        if actual and actual != item["id"]:
            print("Copia coincidente agregada manualmente; se conserva sin borrar:", item["name"])
            return huella, actual
        if not actual:
            db.execute("""INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id)
                VALUES (?,?,?,?) ON CONFLICT(destino,sha256) DO UPDATE SET
                item_id=excluded.item_id,buzon=excluded.buzon,estado='pendiente',actualizado_en=NOW()""",
                       (destino, huella, cuenta, item["id"]))
    return huella, item["id"]


def objetos_registrados(db, sp):
    """Obtiene el objeto canónico por SHA; una publicación tiene prioridad."""
    destino = clave_destino(sp)
    objetos = {h: (i, b) for h, i, b in db.execute("""SELECT sha256,item_id,buzon
        FROM cola_sharepoint WHERE destino=? AND estado<>'retirado'""", (destino,)).fetchall()}
    for h, i in db.execute("SELECT sha256,item_id FROM publicaciones_sharepoint WHERE destino=?",
                          (destino,)).fetchall():
        objetos[h] = (i, objetos.get(h, ("", ""))[1])
    return objetos


def recuperar_pdf(db, sp, temporal):
    """Lee los PDF de SharePoint y recrea fuentes temporales por buzón.

    Cada contenido remoto se descarga una sola vez. Las apariciones en
    varios correos utilizan enlaces físicos temporales y conservan sus
    rutas originales. No se escribe ningún PDF en las carpetas del Mac.
    Se incluyen los publicados registrados para mantener el informe acumulado.
    """
    temporal.mkdir(parents=True, exist_ok=True)
    originales = temporal / "objetos"
    entrada = temporal / "entrada"
    originales.mkdir(exist_ok=True)
    entrada.mkdir(exist_ok=True)
    objetos = objetos_registrados(db, sp)
    from .reglas_correo import filtro
    autorizadas = huellas_autorizadas(db, sp, filtro(db,sp).privadas)
    conocidos = {i for i, _ in objetos.values()}
    archivos = {}
    # Incluye también los PDF depositados manualmente en las carpetas de revisión.
    for cuenta in (() if RESPALDO in sp.estados else BUZONES):
        padre = sp.carpeta_hija(sp.estados[REVISION], cuenta)
        for item in sp.hijos(padre):
            if "file" not in item or not item["name"].lower().endswith(".pdf") or item["id"] in conocidos:
                continue
            # Con una política de asuntos activa no se procesa un archivo
            # incorporado manualmente cuyo mensaje original no es verificable.
            if autorizadas is not None:
                continue
            candidato = originales / (hashlib.sha256(item["id"].encode()).hexdigest() + ".pdf")
            sp.descargar(item, candidato)
            huella, canonico = registrar_objeto_existente(db, sp, cuenta, item, candidato)
            if canonico == item["id"]:
                archivos[huella] = candidato
            conocidos.add(item["id"])
    objetos = objetos_registrados(db, sp)
    destino = clave_destino(sp)
    fuentes = defaultdict(list)
    for h, cuenta, ruta in db.execute("""SELECT sha256,buzon,archivo_original
        FROM fuentes_cola_sharepoint WHERE destino=? ORDER BY buzon,archivo_original""",
        (destino,)).fetchall():
        if cuenta in BUZONES:
            fuentes[h].append((cuenta, ruta))
    # Recupera fuentes históricas de publicaciones anteriores al registro de cola.
    if db.execute("SELECT to_regclass('bu_pipeline.bu_documentos_ia_fuentes')").fetchone()[0]:
        for h, cuenta, ruta in db.execute("""SELECT sha256,buzon,archivo_original
            FROM bu_pipeline.bu_documentos_ia_fuentes ORDER BY buzon,archivo_original""").fetchall():
            if cuenta in BUZONES and (cuenta, ruta) not in fuentes[h]:
                fuentes[h].append((cuenta, ruta))

    if getattr(sp,"bu_seleccion",False) is True:
        from .marcas_reproceso import filtrar
        limite=getattr(sp,"limite_pendientes_bu",None)
        objetos=filtrar(db,objetos,limite if type(limite) is int else None)
    recuperados = {}
    for pos,(huella, (item_id, cuenta)) in enumerate(sorted(objetos.items()),1):
        traza.evento("recuperar","Comprobar archivo",objeto=huella[:12],actual=pos,total=len(objetos))
        if autorizadas is not None and huella not in autorizadas:
            continue
        if not fuentes[huella] and cuenta not in BUZONES:
            continue
        item = sp.obtener(item_id)
        if "file" not in item or not item["name"].lower().endswith(".pdf"):
            continue  # Documentos de otros formatos permanecen en revisión.
        if sp.estado_de_item(item) not in CARPETAS_REPOSITORIO:
            raise ValueError("Un documento registrado está fuera de las carpetas autorizadas: " + item["name"])
        archivo = archivos.get(huella)
        if archivo is None:
            archivo = originales / (huella + ".pdf")
            if not archivo.exists():
                sp.descargar(item, archivo)
        if sha256(archivo) != huella:
            raise ValueError("El archivo remoto cambió respecto a la huella registrada.")
        traza.evento("verificado","Contenido validado por SHA")
        recuperados[huella] = (item, archivo, cuenta)
        rutas = fuentes[huella] or [(cuenta, "sharepoint/" + huella + "/" + nombre_seguro(item["name"]))]
        for buzon, ruta in rutas:
            origen_archivo(buzon + "/" + ruta, MODO_CONSOLIDADO)
            relativa = PurePosixPath(ruta)
            if relativa.suffix.lower() != ".pdf":
                relativa = relativa.with_suffix(".pdf")
            destino_local = entrada / buzon / relativa
            destino_local.parent.mkdir(parents=True, exist_ok=True)
            if destino_local.exists():
                if sha256(destino_local) == huella:
                    continue
                destino_local = destino_local.with_name(destino_local.stem + "-" + huella + ".pdf")
            os.link(archivo, destino_local)
    return entrada, recuperados


def resolver_remoto(db, sp, fila, item, archivo, cuenta):
    """Mueve el PDF validado a su destino definitivo y nunca lo elimina.

    Los propios y otros clasificados se guardan en subcarpetas separadas
    de 01. Procesadas. Los pendientes permanecen bajo el buzón que los
    recibió. Los posibles recibidos sin identificar van a 04 únicamente
    cuando hay indicios suficientes. No degrada un archivo ya procesado.
    """
    huella = fila["sha256"]
    if sha256(archivo) != huella:
        raise ValueError("La copia temporal no coincide con el documento.")
    actual = sp.estado_de_item(item)
    if actual not in CARPETAS_ESTADO:
        raise ValueError("El documento está fuera de una carpeta autorizada.")
    clase = fila.get("clasificacion")
    es_version_equivalente = fila.get("estado") == "Duplicado equivalente"
    datos = None if es_version_equivalente else datos_publicables(fila, Path("/no-usado"), archivo_verificado=archivo)
    completo = (estado_documento_informe(fila)[0] == "Clasificado"
                 and fila.get("estado_detalle") != "Detalle no analizado")
    if es_version_equivalente:
        # Se conserva el objeto original con su ID y su huella. La copia
        # alternativa no compite por el nombre de la factura principal.
        estado = DUPLICADAS
        padre = sp.estados[DUPLICADAS]
        nombre = "Documento_" + huella + ".pdf"
    elif datos:
        datos = replace(datos, buzon=cuenta or fila.get("buzon_origen") or "")
        comprobar_legado(sp, datos)
        estado = datos.estado
        if estado == REVISION and actual == REVISION:
            return item  # Ya está en la cola del buzón.
        if actual == PROCESADAS and estado != PROCESADAS:
            return item
        padre = carpeta_destino(sp, datos)
        nombre = datos.fichero
    elif completo and clase in ("factura_propia", "albaran_propio", "otro"):
        estado = PROCESADAS
        grupo = "Otros documentos" if clase == "otro" else "Documentos propios"
        from .sincronizacion_sharepoint import Carpetas, bu_otros, bu_padre_otros
        ruta=bu_otros(fila)
        if not ruta: return item
        padre=bu_padre_otros(Carpetas(sp),ruta)
        nombre=item["name"]
    elif actual == DUPLICADAS:
        # Una revisión manual puede romper la equivalencia. Se recupera
        # el objeto en la cola de su buzón; nunca se elimina.
        estado = REVISION
        origen = cuenta or fila.get("buzon_origen")
        if origen not in BUZONES:
            raise ValueError("No se conoce el buzón original de esta versión.")
        padre = sp.carpeta_hija(sp.estados[REVISION], origen)
        nombre = "Documento_" + huella + ".pdf"
    else:
        return item
    if item.get("parentReference", {}).get("id") != padre or item.get("name") != nombre:
        if any(h["name"].casefold() == nombre.casefold() and h["id"] != item["id"] for h in sp.hijos(padre)):
            raise ValueError("Existe otro archivo con el mismo nombre; el original sigue conservado.")
        # Se comprueba de nuevo el contenido remoto antes de mover el mismo ID.
        if sp.huella_remota(item) != huella:
            raise ValueError("El archivo de SharePoint cambió; no se mueve.")
        sp.trasladar_pdf(item, padre, nombre)
        item = sp.obtener(item["id"])
        if item.get("parentReference", {}).get("id") != padre:
            raise ValueError("SharePoint no confirmó el destino definitivo.")
    if estado != REVISION:
        destino = clave_destino(sp)
        with db:
            db.execute("""INSERT INTO publicaciones_sharepoint(destino,sha256,item_id)
                VALUES (?,?,?) ON CONFLICT(destino,sha256) DO NOTHING""", (destino, huella, item["id"]))
            db.execute("""UPDATE cola_sharepoint SET estado='archivado',actualizado_en=NOW()
                WHERE destino=? AND sha256=?""", (destino, huella))
    return item

# BU marca individual 1

# BU pendientes 3

# BU reglas SQL 1

# BU_ANIOS_5
