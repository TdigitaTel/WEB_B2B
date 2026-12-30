"""Concilia PostgreSQL con el archivo físico de SharePoint sin IA ni Outlook.

Los PDF activos se cuentan por identificador/huella, no por correo.
El respaldo de recepción está separado de las cuatro carpetas de estado.
Nunca se elimina ni sobrescribe un objeto de SharePoint.
"""
from . import traza
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
import hashlib
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo
import os

from .almacenamiento import nombre_adjunto_original, sha256
from .cola_sharepoint import clave_destino, preparar_cola
from .destinos_sharepoint import (CARPETAS_ESTADO, CARPETAS_REPOSITORIO, REVISION,
    PROCESADAS, DUPLICADAS, NO_IDENTIFICADAS, RESPALDO,
    plan_proveedor, estado_y_carpeta)
from .enlaces_sharepoint import ResolutorEnlaces
from .procedencia import buzones_configurados, buzon_revision
from .publicar_sharepoint import preparar_registro
from .repositorio_sharepoint import objetos_registrados, registrar_objeto_existente
from .revisiones import cargar_ronda, aplicar_revisiones, guardar_ronda, ultima_revision, huellas_pendientes_sync
from .tiempos import fecha_proceso
from .estado_informe import INCIDENCIA
from .sharepoint_graph import SharePoint


@contextmanager
def bloqueo_repositorio(db):
    """Excluye análisis, recepción y edición/sync concurrentes del informe."""
    if not db.es_postgres:
        yield
        return
    clave = ("bu-documentos-sharepoint", db.repositorio)
    tomado = db.execute("SELECT pg_try_advisory_lock(hashtext(?),hashtext(?))", clave).fetchone()[0]
    db.commit()
    if not tomado:
        raise ValueError("Ya hay un procesamiento o sincronización en curso. Inténtalo al terminar.")
    try:
        yield
    finally:
        db.rollback()
        db.execute("SELECT pg_advisory_unlock(hashtext(?),hashtext(?))", clave)
        db.commit()


def preparar_respaldo(db, sp):
    preparar_registro(db)
    preparar_cola(db)
    db.execute("""CREATE TABLE IF NOT EXISTS respaldos_sharepoint (
        destino TEXT NOT NULL, sha256 TEXT NOT NULL, item_id TEXT NOT NULL,
        fecha TEXT NOT NULL, buzon TEXT NOT NULL,
        PRIMARY KEY(destino,sha256))""")
    db.commit()
    sp.estados[RESPALDO] = sp.carpeta_hija(sp.raiz, RESPALDO)


def fecha_actual():
    return fecha_proceso()[0][:10]



def bu_otros(f):
    from datetime import datetime
    from app.documentos_ia.almacenamiento import nombre_seguro
    import re
    fechas=f.get("fechas_correo") or []
    if isinstance(fechas,str): fechas=[fechas]
    candidatos=[f.get("fecha_documento")]+sorted(str(x) for x in fechas if x)
    for valor in candidatos:
        for formato in ("%Y-%m-%d","%d/%m/%Y","%d-%m-%Y"):
            try: dia=datetime.strptime(str(valor).strip()[:10],formato).date()
            except ValueError: continue
            meses="Enero Febrero Marzo Abril Mayo Junio Julio Agosto Septiembre Octubre Noviembre Diciembre".split()
            nif=re.sub("[ .-]","",str(f.get("emisor_nif") or "").upper())
            nombre=str(f.get("emisor_nombre") or "").strip()
            valido=bool(re.fullmatch("[A-Z0-9]{5,20}",nif))
            p=nombre_seguro(nombre or (nif if valido else "Sin proveedor identificado"))[:75].rstrip(" .")
            if valido: p+=" - "+nif
            return str(dia.year).zfill(4),p,f"{dia.month:02d}. {meses[dia.month-1]}",dia.isoformat()
    return ()

def bu_padre_otros(c,ruta):
    import re
    a,p,m,d=ruta
    padre=c.hija(c.sp.estados["01. Procesadas"],a)
    nif=p.rpartition(" - ")[2]
    if re.fullmatch("[A-Z0-9]{5,20}",nif):
        padre=c.proveedor(padre,nif,p)
    else:
        padre=c.hija(padre,p)
    return c.hija(c.hija(padre,m),d)


def bu_archivo_fecha(fila):
    return bu_otros(fila)

class Carpetas:
    """Resuelve cada carpeta una vez por ejecución, sin cambiar las existentes."""
    def __init__(self, sp):
        self.sp = sp
        self.cache = {}

    def hija(self, padre, nombre):
        clave = (padre, nombre.casefold())
        if clave not in self.cache:
            self.cache[clave] = self.sp.carpeta_hija(padre, nombre)
        return self.cache[clave]

    def proveedor(self, padre, nif, nombre):
        clave = (padre, "nif:" + nif)
        if clave not in self.cache:
            self.cache[clave] = self.sp.carpeta_proveedor(padre, nif, nombre)
        return self.cache[clave]

    def respaldo(self, fecha, cuenta):
        dia = self.hija(self.sp.estados[RESPALDO], fecha)
        return self.hija(dia, cuenta if cuenta in buzones_configurados() else "Origen sin registrar")

    def estado_destino(self, fila, huella):
        estado, _, carpeta = estado_y_carpeta(fila)
        padre = self.sp.estados[carpeta]
        nombre = "Documento_"+huella+".pdf"
        if carpeta == PROCESADAS:
            ruta=bu_archivo_fecha(fila)
            if not ruta: raise ValueError("Sin fecha documental ni de recepción. No se mueve.")
            padre=bu_padre_otros(self,ruta)
            plan=plan_proveedor(fila)
            if plan and plan.estado==PROCESADAS: nombre=plan.fichero
        return padre, nombre, carpeta, estado


@traza.operacion("Inventario SharePoint")
def inventario(sp, incluir=CARPETAS_REPOSITORIO):
    """Lista todos los objetos de las carpetas conocidas, incluidos no PDF."""
    from .auditoria_sharepoint import listar_archivos
    return {item["id"]: (item, ruta) for estado in incluir if estado in sp.estados
            for item, ruta in listar_archivos(sp, estado)}


def fecha_registrada(db, sp, huella, defecto):
    row = db.execute("SELECT recibido_en FROM cola_sharepoint WHERE destino=? AND sha256=?",
                     (clave_destino(sp), huella)).fetchone()
    if row and isinstance(row[0], datetime):
        valor = row[0]
        if valor.tzinfo:
            return valor.astimezone(ZoneInfo("Europe/Madrid")).date().isoformat()
    return defecto


def mover(sp, item, padre, nombre, huella=None, verificar=True):
    """Mueve el mismo ID con If-Match, conflicto fail y comprobación posterior."""
    if item.get("parentReference", {}).get("id") == padre and item["name"] == nombre:
        return item, False
    if any(h["name"].casefold() == nombre.casefold() and h["id"] != item["id"]
           for h in sp.hijos(padre)):
        raise ValueError("Existe otro archivo con el mismo nombre en el destino; no se sobrescribe.")
    anterior = item
    item = sp.obtener(item["id"])
    if (item.get("id") != anterior.get("id") or
            item.get("parentReference", {}).get("id") != anterior.get("parentReference", {}).get("id") or
            (anterior.get("eTag") and item.get("eTag") != anterior.get("eTag"))):
        raise ValueError("El archivo cambió de ubicación o versión durante la sincronización.")
    if huella and verificar and sp.huella_remota(item) != huella:
        raise ValueError("El contenido remoto cambió respecto a PostgreSQL.")
    sp.trasladar_pdf(item, padre, nombre)
    confirmado = sp.obtener(item["id"])
    if confirmado.get("parentReference", {}).get("id") != padre or confirmado.get("name") != nombre:
        raise ValueError("SharePoint no confirmó el movimiento.")
    return confirmado, True


def metadatos_recepcion(db, sp, filas, registrados):
    """Nombres literales y fechas reales de correo, no fechas de descarga."""
    destino = clave_destino(sp)
    nombres, fechas = {}, {}
    if db.es_postgres:
        existe = db.execute("SELECT to_regclass('bu_pipeline.recepcion_outlook')").fetchone()[0]
    else:
        existe = db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='recepcion_outlook'").fetchone()
    if existe:
        for huella, buzon, nombre, recibido in db.execute(
                """SELECT sha256,buzon,nombre,recibido FROM recepcion_outlook
                   WHERE destino=? AND sha256 IS NOT NULL AND estado IN ('recibido','sin_analizar')
                   ORDER BY recibido,nombre""", (destino,)).fetchall():
            if nombre and (huella not in nombres or (buzon == registrados.get(huella, ("",""))[1] and nombres[huella][0] != buzon)):
                nombres[huella] = (buzon, nombre_adjunto_original(nombre))
            try:
                dt = datetime.fromisoformat(recibido)
                if dt.tzinfo:
                    fechas.setdefault(huella, set()).add(dt.astimezone(ZoneInfo("Europe/Madrid")).date().isoformat())
            except (TypeError, ValueError):
                pass
    for huella, cuenta, ruta in db.execute("""SELECT sha256,buzon,archivo_original
        FROM fuentes_cola_sharepoint WHERE destino=? ORDER BY buzon,archivo_original""", (destino,)).fetchall():
        if ruta and not ruta.startswith("sharepoint/"):
            nombres.setdefault(huella, (cuenta, nombre_adjunto_original(ruta)))
    for fila in filas:
        huella = fila.get("sha256")
        if fila.get("archivo_original") and "sharepoint" not in Path(str(fila["archivo_original"])).parts:
            nombres.setdefault(huella, ("", nombre_adjunto_original(fila["archivo_original"])))
        fila["fechas_correo"] = sorted(fechas.get(huella, set()))
    return {h: n for h, (_, n) in nombres.items()}


def ubicacion_respaldo(sp, carpetas, fecha, cuenta, nombre, clave, excluir=None):
    """Separa las colisiones por carpeta, nunca cambia el nombre del archivo."""
    cuenta = cuenta if cuenta in buzones_configurados() else "Origen sin registrar"
    padre = carpetas.respaldo(fecha, cuenta)
    ruta = (RESPALDO, fecha, cuenta)
    def ocupado(p):
        return any(h["name"].casefold() == nombre.casefold() and h["id"] != excluir for h in sp.hijos(p))
    if ocupado(padre):
        sub = "Coincidencia-" + clave
        padre = carpetas.hija(padre, sub)
        ruta += (sub,)
        if ocupado(padre):
            # Una copia histórica puede tener idénticos bytes y nombre.
            # Se conserva también, en su propio directorio estable.
            sub = "Coincidencia-" + hashlib.sha256(str(excluir or clave).encode()).hexdigest()
            padre = carpetas.hija(padre, sub)
            ruta += (sub,)
            if ocupado(padre):
                raise ValueError("Nombre de respaldo ocupado; se conserva el archivo sin mover.")
    return padre, (*ruta, nombre)


def restaurar_nombres_respaldo(db, sp, carpetas, invent, registrados, nombres, resumen):
    identidades = {i: h for h, (i, _) in registrados.items()}
    identidades.update({i: h for h, i in db.execute(
        "SELECT sha256,item_id FROM respaldos_sharepoint WHERE destino=?", (clave_destino(sp),)).fetchall()})
    for identificador, (item, ruta) in list(invent.items()):
        if ruta[0] != RESPALDO or len(ruta) < 4:
            continue
        huella = identidades.get(identificador)
        if not huella:
            anterior = re.search(r"(?: - |documento_)([a-f0-9]{64})$", Path(item["name"]).stem.casefold())
            if anterior and anterior[1] in nombres:
                huella = anterior[1]  # mover comprobaba SHA; no adopta registros por nombre.
        nombre = nombres.get(huella)
        if not nombre:
            continue
        if nombre == item["name"] and len(ruta) == 4:
            continue
        try:
            # Aplana una colisión temporal si el activo ya salió del respaldo.
            padre, nueva = ubicacion_respaldo(sp, carpetas, ruta[1], ruta[2],
                                               nombre, huella, identificador)
            movido, cambio = mover(sp, item, padre, nombre, huella)
            invent[identificador] = (movido, nueva)
            resumen["nombres_respaldo_restaurados"] += int(cambio)
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            traza.error(error)
            resumen["errores"] += 1
            resumen["detalles"].append(f"Respaldo {item['name']}: {error}")


def garantizar_respaldo(db, sp, carpetas, item, huella, cuenta, fecha, fila, temporal, existentes, nombres):
    """Una copia de respaldo por SHA, confirmada antes de mover el PDF activo.

    Las copias previas se reutilizan por ID. Si una carga fue confirmada
    antes del COMMIT, el nombre determinista y la huella permiten adoptarla.
    """
    destino = clave_destino(sp)
    previo = db.execute("SELECT item_id FROM respaldos_sharepoint WHERE destino=? AND sha256=?",
                        (destino, huella)).fetchone()
    if previo:
        backup = existentes.get(previo[0])
        if not backup or backup[1][0] != RESPALDO or previo[0] == item["id"]:
            raise ValueError("El respaldo registrado no está en su carpeta; se conserva el activo sin mover.")
        return False
    # Una carga interrumpida o una copia histórica ya archivada puede
    # estar en otro día. Adóptala únicamente al confirmar la misma huella.
    nombre = nombres.get(huella) or item["name"]
    for id_copia, (candidata, ruta) in existentes.items():
        if (id_copia != item["id"] and ruta[0] == RESPALDO
                and (candidata["name"].casefold() == nombre.casefold()
                     or Path(candidata["name"]).stem.casefold().endswith(" - " + huella))):
            if sp.huella_remota(candidata) != huella:
                continue
            with db:
                db.execute("""INSERT INTO respaldos_sharepoint(destino,sha256,item_id,fecha,buzon)
                              VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING""",
                           (destino, huella, id_copia, ruta[1] if len(ruta) > 2 else fecha, cuenta))
            return False
    padre, ruta = ubicacion_respaldo(sp, carpetas, fecha, cuenta, nombre, huella)
    archivo = temporal / (huella + ".pdf")
    previo_local = getattr(sp,"pdf_recuperados",{}).get(huella)
    if (previo_local and item.get("eTag") and previo_local[0].get("eTag")==item["eTag"]
            and previo_local[0].get("id")==item["id"] and previo_local[1].is_file()):
        archivo = previo_local[1]
        traza.evento("reuso","Usar PDF temporal para respaldo, misma versión")
    else:
        sp.descargar(item, archivo)
    if sha256(archivo) != huella:
        raise ValueError("El contenido del documento cambió; no se crea respaldo.")
    copia = sp.subir_rapido(padre, nombre, archivo)
    if copia.get("id") == item["id"] or sp.huella_remota(copia) != huella:
        raise ValueError("No se pudo verificar el respaldo cargado.")
    with db:
        db.execute("""INSERT INTO respaldos_sharepoint(destino,sha256,item_id,fecha,buzon)
                    VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING""",
                   (destino, huella, copia["id"], fecha, cuenta))
    existentes[copia["id"]] = (copia, ruta)
    return True


def trasladar_legado(db, sp, carpetas, invent, registrados, filas, fecha, resumen, nombres):
    """Vacía las antiguas entradas de buzón sin borrar archivos ni carpetas.

    Lo que ya tiene análisis se traslada en la conciliación de estados.
    Adjuntos no PDF y PDF sin análisis se guardan por fecha y buzón; los PDF
    manuales sin procedencia se registran para respetar el filtro de asuntos.
    """
    por_id = {i: (h, b) for h, (i, b) in registrados.items()}
    for identificador, (item, ruta) in list(invent.items()):
        if ruta[0] != REVISION or len(ruta) < 3 or ruta[1].casefold() not in buzones_configurados():
            continue
        cuenta = ruta[1].casefold()
        es_pdf = item["name"].lower().endswith(".pdf")
        huella, _ = por_id.get(identificador, ("", cuenta))
        if es_pdf and huella in filas:
            continue
        try:
            if not huella and es_pdf:
                with TemporaryDirectory(prefix="bu-legado-") as tmp:
                    archivo = Path(tmp) / "entrada.pdf"
                    sp.descargar(item, archivo)
                    huella, canonico = registrar_objeto_existente(db, sp, cuenta, item, archivo)
                if canonico == identificador:
                    registrados[huella] = (identificador, cuenta)
                # Una segunda copia histórica se conserva en respaldo, sin
                # crear otro documento activo ni alterar su registro canónico.
            dia = fecha_registrada(db, sp, huella, fecha) if huella else fecha
            nombre = nombres.get(huella) or item["name"]
            clave = huella or hashlib.sha256(identificador.encode()).hexdigest()
            padre, nueva = ubicacion_respaldo(sp, carpetas, dia, cuenta, nombre, clave, identificador)
            movido, cambio = mover(sp, item, padre, nombre, huella or None)
            invent[identificador] = (movido, nueva)
            resumen["entradas_archivadas"] += int(cambio)
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            traza.error(error)
            resumen["errores"] += 1
            print("No se pudo archivar entrada antigua:", item["name"], str(error), flush=True)


def archivar_copias_historicas(db, sp, carpetas, invent, registrados, fecha, resumen, nombres):
    """Retira de los estados activos copias antiguas verificadas por SHA.

    Solo actúa si el PDF canónico está en el repositorio y tiene el mismo
    contenido. Un archivo ajeno o un ID canónico ausente queda señalado.
    """
    ids = {i for i, _ in registrados.values()}
    for identificador, (item, ruta) in list(invent.items()):
        if ruta[0] not in CARPETAS_ESTADO or identificador in ids or not item["name"].lower().endswith(".pdf"):
            continue
        try:
            huella = sp.huella_remota(item)
            canonico, cuenta = registrados.get(huella, ("", ""))
            if not canonico or canonico not in invent or canonico == identificador:
                continue
            if sp.huella_remota(invent[canonico][0]) != huella:
                continue
            dia = fecha_registrada(db, sp, huella, fecha)
            nombre = nombres.get(huella) or item["name"]
            padre, nueva = ubicacion_respaldo(sp, carpetas, dia, cuenta, nombre, huella, identificador)
            movido, cambio = mover(sp, item, padre, nombre, huella)
            invent[identificador] = (movido, nueva)
            resumen["entradas_archivadas"] += int(cambio)
        except (ValueError, RuntimeError, OSError, KeyError) as error:
            traza.error(error)
            resumen["errores"] += 1
            resumen["detalles"].append(f"Copia antigua {item['name']}: {error}")


def inventario_cambios(db, sp, seleccion, registrados):
    """Comprueba por ID solo los activos editados y sus respaldos."""
    raices = {v:k for k,v in sp.estados.items() if k in (*CARPETAS_ESTADO, RESPALDO)}
    cache = {}
    invent = {}
    def leer(ident):
        if ident not in cache:
            cache[ident] = sp.obtener(ident)
        return cache[ident]
    for h in seleccion:
        activo = registrados.get(h, ("", ""))[0]
        copia = db.execute("SELECT item_id FROM respaldos_sharepoint WHERE destino=? AND sha256=?",
                           (clave_destino(sp),h)).fetchone()
        if not activo or not copia:
            raise ValueError("Falta el activo o su respaldo. Ejecuta la sincronización completa.")
        for ident, respaldo in ((activo,False),(copia[0],True)):
            item = leer(ident)
            ruta = [item["name"]]
            padre = item["parentReference"]["id"]
            while padre not in raices and padre != sp.raiz and len(ruta)<20:
                carpeta = leer(padre)
                if "folder" not in carpeta:
                    raise ValueError("Carpeta no válida.")
                ruta.insert(0,carpeta["name"])
                padre = carpeta["parentReference"]["id"]
            if ("file" not in item or padre not in raices or
                    (raices[padre]==RESPALDO) != respaldo):
                raise ValueError("Ubicación inesperada. Ejecuta la sincronización completa.")
            invent[ident] = (item,(raices[padre],*ruta))
    return invent


def finalizar_cambios(db, originales, metadatos, filas, resumen, marca, ubicaciones, enlaces, registro):
    anterior = metadatos.get("sincronizacion_sharepoint") or {}
    for f in originales:
        h = f["sha256"]
        if h in ubicaciones:
            f.update(estado_sharepoint=ubicaciones[h], sharepoint_url=enlaces[h], ruta_destino="")
    etiquetas = {PROCESADAS:"Clasificado", DUPLICADAS:"Duplicado", REVISION:INCIDENCIA,
                 NO_IDENTIFICADAS:"No identificada"}
    destinos = {f["sha256"]:f.get("estado_sharepoint") for f in originales
                if f.get("estado")!="Duplicado contenido"}
    fisicos = Counter(etiquetas[c] for c in destinos.values() if c in etiquetas)
    ok = not resumen["errores"]
    resumen.update(parcial=True, fecha_completa=anterior.get("fecha_completa",anterior.get("fecha","")),
                   coincide=ok, revision_confirmada_hasta=marca if ok else anterior.get("revision_confirmada_hasta",0),
                   fisicos=dict(fisicos), deseados=dict(Counter(estado_y_carpeta(f)[0] for f in filas.values())))
    for k in ("archivos_respaldo","adjuntos_no_pdf_respaldo","sin_analizar","sin_registro","descuadres"):
        resumen[k]=anterior.get(k,0)
    metadatos["sincronizacion_sharepoint"]=resumen
    resumen["revisiones_pendientes"]=len(huellas_pendientes_sync(db,originales,metadatos))
    guardar_ronda(db,originales,metadatos)
    if registro:
        registro.avance("sincronizacion", resumen, True)
    return resumen


def sincronizar(db, sp, salida, registro=None, solo_huellas=None, preparar=True):
    """Sincronización idempotente. Lee los estados efectivos y verifica inventario.

    La sincronización total inventaría todas las carpetas y mueve entradas
    antiguas; el editor consulta por ID los cambios del lote.
    No descarga correo ni llama a la IA. Los PDF se descargan temporalmente
    solo para respaldar/verificar movimientos, no para reinterpretarlos.
    """
    if preparar:
        preparar_respaldo(db, sp)
    existe_ronda = db.execute("SELECT repositorio FROM ultima_ronda WHERE repositorio=?", (db.repositorio,)).fetchone()
    originales, metadatos = cargar_ronda(db) if existe_ronda else ([], {})
    registrados = objetos_registrados(db, sp)
    nombres = metadatos_recepcion(db, sp, originales, registrados)
    # La sincronización trabaja con una revisión estable. Los cambios guardados
    # durante las operaciones remotas se conservan para el próximo lote.
    marca_revision = ultima_revision(db)
    efectivos = aplicar_revisiones(db, originales, hasta_id=marca_revision)
    cambios_lote = huellas_pendientes_sync(db, originales, metadatos, hasta_id=marca_revision)
    db.commit()
    filas = {f["sha256"]: f for f in efectivos if f.get("sha256") and f.get("estado") != "Duplicado contenido"}
    carpetas = Carpetas(sp)
    # Crear incluso las carpetas sin documentos, una vez por cuenta y sincronización.
    for buzon in (buzones_configurados() if solo_huellas != "cambios" else ()):
        carpetas.hija(sp.estados[REVISION], buzon)
    fecha = fecha_actual()
    resumen = {"fecha": fecha_proceso()[0], "procesados": 0, "movidos": 0,
               "documentos_con_cambios": len(cambios_lote),
               "respaldos_nuevos": 0, "entradas_archivadas": 0, "nombres_respaldo_restaurados": 0, "errores": 0,
               "sin_registro": 0, "sin_analizar": 0, "descuadres": 0,
               "archivos_respaldo": 0, "adjuntos_no_pdf_respaldo": 0,
               "deseados": {}, "fisicos": {}, "detalles": []}
    # En la edición de un campo también conservamos el inventario real
    # para informar de discrepancias; nunca reprocesamos el contenido.
    incremental = solo_huellas == "cambios"
    if incremental:
        solo_huellas = set(cambios_lote)
        # Una revisión puede cambiar la versión principal o el destino de otra copia.
        limite = int((metadatos.get("sincronizacion_sharepoint") or {}).get("revision_confirmada_hasta") or 0)
        anteriores = {f.get("sha256"):estado_y_carpeta(f)[2]
                      for f in aplicar_revisiones(db,originales,hasta_id=limite)
                      if f.get("estado")!="Duplicado contenido"}
        for h,f in filas.items():
            if h in anteriores and estado_y_carpeta(f)[2] != anteriores[h]:
                solo_huellas.add(h)
        individual=getattr(sp,"solo_bu",None)
        if isinstance(individual,set):
            solo_huellas=individual
            # Una publicación parcial nunca confirma las ediciones de otros documentos.
            marca_revision=limite
        if not solo_huellas.issubset(filas):
            raise ValueError("Falta una versión del documento en la ronda.")
        invent = inventario_cambios(db,sp,solo_huellas,registrados)
    else:
        invent = inventario(sp)
    if solo_huellas is None:
        trasladar_legado(db, sp, carpetas, invent, registrados, filas, fecha, resumen, nombres)
        archivar_copias_historicas(db, sp, carpetas, invent, registrados, fecha, resumen, nombres)
    enlaces = {}
    ubicaciones = {}
    resolutor = ResolutorEnlaces(sp)
    with TemporaryDirectory(prefix="bu-sync-") as tmp:
        temporal = Path(tmp)
        # Liberar primero nombres ocupados por una versión duplicada.
        orden = sorted(filas.items(), key=lambda par: par[1].get("estado") != "Duplicado equivalente")
        lote=getattr(sp,"lote_bu",None)
        if isinstance(lote,set) and solo_huellas is None:
            activos=lote.union(cambios_lote)
            orden=[(h,f) for h,f in orden if h in activos or f.get("estado_sharepoint")!=estado_y_carpeta(f)[2]]
            print("SharePoint · verificar destinos sin IA:",len(orden),flush=True)
        if solo_huellas is not None:
            orden = [(h,f) for h,f in orden if h in solo_huellas]
        for pos,(huella, fila) in enumerate(orden,1):
            traza.evento("sincronizar","Verificar ubicación y respaldo",objeto=huella[:12],actual=pos,total=len(orden),documento=fila.get("numero_documento"))
            if solo_huellas is not None and huella not in solo_huellas:
                continue
            identificador, cuenta = registrados.get(huella, ("", ""))
            if not identificador or identificador not in invent:
                resumen["errores"] += 1
                traza.evento("alerta","Objeto ausente",accion="Buscar el archivo en las carpetas autorizadas.")
                resumen["detalles"].append(f"{fila.get('numero_documento') or huella[:12]}: objeto no encontrado en carpetas autorizadas")
                continue
            item, _ = invent[identificador]
            if not item["name"].lower().endswith(".pdf"):
                resumen["errores"] += 1
                continue
            cuenta = cuenta or fila.get("buzon_origen") or ""
            try:
                padre, nombre, estado, etiqueta = carpetas.estado_destino(fila, huella)
                if estado == PROCESADAS and bu_archivo_fecha(fila) and not plan_proveedor(fila):
                    nombre = item["name"]
                if estado == REVISION:
                    cuenta = buzon_revision(cuenta, fila)
                    if not cuenta:
                        raise ValueError("Sin buzón receptor confirmado en MAILBOXES. Se conserva la ubicación actual.")
                    padre = carpetas.hija(padre, cuenta)
                # BU nombre original para otros, también si se clasificaron manualmente.
                if (fila.get("clasificacion")=="otro" or fila.get("clasificacion_manual")=="otro") and estado!=DUPLICADAS:
                    original=nombres.get(huella) or ""
                    if not original.lower().endswith(".pdf") or re.fullmatch(r"(?:Documento_)?[0-9a-f]{64}\.pdf",original,re.I):
                        original=item["name"]
                    nombre=original
                    if item.get("parentReference",{}).get("id")!=padre or item["name"]!=nombre:
                        if any(h["id"]!=identificador and h["name"].casefold()==nombre.casefold() for h in sp.hijos(padre)):
                            padre=carpetas.hija(padre,"Coincidencia "+huella[:16])
                elif estado in (REVISION, NO_IDENTIFICADAS):
                    original = nombres.get(huella) or item["name"]
                    if original.lower().endswith(".pdf"):
                        nombre = original
                    if incremental and any(x["id"] != identificador and x["name"].casefold()==nombre.casefold()
                                           for x in sp.hijos(padre)):
                        nombre = nombre_adjunto_original(Path(nombre).stem[:220]+" - "+huella[:12]+".pdf")
                    elif any(i != identificador and x.get("parentReference",{}).get("id")==padre
                           and x["name"].casefold()==nombre.casefold() for i,(x,_) in invent.items()):
                        nombre = nombre_adjunto_original(Path(nombre).stem[:220]+" - "+huella[:12]+".pdf")
                if estado==PROCESADAS and fila.get("clasificacion")=="otro":
                    nombre=item["name"]
                dia = fecha_registrada(db, sp, huella, fecha)
                resumen["respaldos_nuevos"] += int(garantizar_respaldo(
                    db, sp, carpetas, item, huella, cuenta, dia, fila, temporal, invent, nombres))
                item, cambio = mover(sp, item, padre, nombre, huella)
                invent[identificador] = (item, (estado, nombre))
                if incremental:
                    enlace, _ = resolutor.resolver(item, estado_verificado=True)
                    if not enlace:
                        raise ValueError("No se pudo verificar el enlace de SharePoint.")
                    enlaces[huella] = enlace
                    ubicaciones[huella] = estado
                resumen["movidos"] += int(cambio)
                resumen["procesados"] += 1
                with db:
                    db.execute("""INSERT INTO publicaciones_sharepoint(destino,sha256,item_id)
                        VALUES (?,?,?) ON CONFLICT DO NOTHING""", (clave_destino(sp), huella, identificador))
                    db.execute("""UPDATE cola_sharepoint SET estado='archivado',actualizado_en=NOW()
                       WHERE destino=? AND sha256=?""", (clave_destino(sp), huella))
                traza.evento("destino","Movido" if cambio else "Sin movimiento",carpeta=estado)
                print(f"[{pos}/{len(orden)}] {fila.get('numero_documento') or item['name']}: {estado} / {etiqueta}", flush=True)
            except (ValueError, RuntimeError, OSError, KeyError) as error:
                traza.error(error)
                resumen["errores"] += 1
                resumen["detalles"].append(f"{fila.get('numero_documento') or huella[:12]}: {str(error)}")
                print("Sincronización:", resumen["detalles"][-1], flush=True)
            if registro:
                registro.avance("sincronizacion", {k: v for k, v in resumen.items() if k != "detalles"})
    if not incremental:
        restaurar_nombres_respaldo(db, sp, carpetas, invent, registrados, nombres, resumen)
    ids_copia = dict(db.execute("SELECT sha256,item_id FROM respaldos_sharepoint WHERE destino=?",
                               (clave_destino(sp),)).fetchall())
    for original in originales:
        h = original.get("sha256")
        if incremental and h not in solo_huellas:
            continue
        copia = invent.get(ids_copia.get(h))
        original["ruta_respaldo_verificada"] = "/".join(copia[1]) if copia and copia[1][0]==RESPALDO else ""
    if incremental:
        return finalizar_cambios(db, originales, metadatos, filas, resumen, marca_revision, ubicaciones, enlaces, registro)
    # Listado final, no confiar en la respuesta PATCH ni en la ubicación previa.
    fisicos = {i: (item, ruta) for i, (item, ruta) in invent.items() if ruta[0] == RESPALDO}
    traza.evento("verificacion","Recontar carpetas tras sincronizar",objeto="")
    fisicos.update(inventario(sp, CARPETAS_ESTADO))
    por_id = {i: h for h, (i, _) in registrados.items()}
    deseados = Counter(estado_y_carpeta(f)[0] for f in filas.values())
    reales = Counter()
    for identificador, (item, ruta) in fisicos.items():
        raiz = ruta[0]
        huella = por_id.get(identificador)
        fila = filas.get(huella)
        if raiz == RESPALDO:
            resumen["archivos_respaldo"] += 1
            resumen["adjuntos_no_pdf_respaldo"] += int(not item["name"].lower().endswith(".pdf"))
            if huella and not fila and item["name"].lower().endswith(".pdf"):
                resumen["sin_analizar"] += 1
            continue
        if not item["name"].lower().endswith(".pdf"):
            resumen["sin_registro"] += 1
            resumen["detalles"].append("Adjunto no PDF en carpeta de estado: " + "/".join(ruta))
            continue
        etiqueta = {PROCESADAS: "Clasificado", DUPLICADAS: "Duplicado",
                    NO_IDENTIFICADAS: "No identificada", REVISION: INCIDENCIA}.get(raiz)
        reales[etiqueta] += 1
        if not fila:
            resumen["sin_registro"] += 1
            resumen["detalles"].append("PDF físico sin documento registrado: " + "/".join(ruta))
        elif estado_y_carpeta(fila)[0] != etiqueta or (raiz == REVISION and (len(ruta) != 3 or ruta[1].casefold() != buzon_revision(registrados[huella][1],fila).casefold())):
            resumen["descuadres"] += 1
            resumen["detalles"].append(f"{fila.get('numero_documento') or item['name']}: esperado {estado_y_carpeta(fila)[0]}, encontrado {'/'.join(ruta)}")
        if huella:
            ubicaciones[huella] = raiz
            enlaces[huella], _ = resolutor.resolver(item, estado_verificado=True)
    for huella, fila in filas.items():
        identificador = registrados.get(huella, ("", ""))[0]
        if identificador not in fisicos or fisicos[identificador][1][0] == RESPALDO:
            resumen["descuadres"] += 1
            resumen["detalles"].append(f"{fila.get('numero_documento') or huella[:12]}: no está en ninguna de las cuatro carpetas activas.")
            ubicaciones[huella] = RESPALDO if identificador in fisicos else ""
            if identificador in fisicos:
                enlaces[huella], _ = resolutor.resolver(fisicos[identificador][0], estado_verificado=True)
            else:
                enlaces[huella] = ""
    resumen["deseados"] = dict(deseados)
    resumen["fisicos"] = dict(reales)
    resumen["coincide"] = (deseados == reales and not any(resumen[k] for k in ("errores", "sin_registro", "descuadres")))
    for fila in originales:
        if fila["sha256"] in ubicaciones:
            fila["estado_sharepoint"] = ubicaciones[fila["sha256"]]
            fila["sharepoint_url"] = enlaces.get(fila["sha256"], "")
            fila["ruta_destino"] = ""
    marca_previa = int((metadatos.get("sincronizacion_sharepoint") or {}).get("revision_confirmada_hasta") or 0)
    resumen["revision_confirmada_hasta"] = (marca_revision if resumen["coincide"] and solo_huellas is None
                                             else marca_previa)
    metadatos["sincronizacion_sharepoint"] = resumen
    resumen["revisiones_pendientes"] = len(huellas_pendientes_sync(db, originales, metadatos))
    guardar_ronda(db, originales, metadatos)
    if registro:
        registro.avance("sincronizacion", {k: v for k, v in resumen.items() if k != "detalles"}, True)
    print("Conciliación SharePoint:", resumen, flush=True)
    return resumen


def conectar_sync():
    if os.getenv("SHAREPOINT_PUBLICAR", "").lower() != "true":
        raise ValueError("Configura SHAREPOINT_PUBLICAR=true en .env.")
    sp = SharePoint()
    sp.conectar()
    sp.resolver_estados(CARPETAS_ESTADO)
    return sp

# BU lote 2

# BU pendientes 3

# BU_ANIOS_5
