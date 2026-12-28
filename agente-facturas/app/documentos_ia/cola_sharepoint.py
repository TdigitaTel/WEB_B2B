"""Entrada temporal de PDF en SharePoint y auditoría PostgreSQL.

Se conserva una sola copia por huella, bajo el primer buzón que la entrega.
La tabla de fuentes registra todas las cuentas y rutas, incluso cuando aún
no existe una clasificación. El archivo temporal solo se retira cuando se
ha validado su destino definitivo o su exclusión del archivo de proveedores.
"""
from pathlib import Path
from collections import defaultdict
import re
from .almacenamiento import sha256, nombre_seguro, nombre_adjunto_original
from .destinos_sharepoint import REVISION, PROCESADAS, NO_IDENTIFICADAS, pdf_archivado
from .procedencia import BUZONES, MODO_CONSOLIDADO, origen_archivo
from .estado_informe import estado_documento_informe
from .sharepoint_graph import ErrorGraph


def preparar_cola(db):
    """Crea tablas independientes, sin borrar datos de ejecuciones anteriores."""
    db.execute("""CREATE TABLE IF NOT EXISTS cola_sharepoint (
        destino TEXT NOT NULL, sha256 TEXT NOT NULL, buzon TEXT NOT NULL,
        item_id TEXT NOT NULL, estado TEXT NOT NULL DEFAULT 'pendiente',
        recibido_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        actualizado_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY(destino, sha256))""")
    db.execute("""CREATE TABLE IF NOT EXISTS fuentes_cola_sharepoint (
        destino TEXT NOT NULL, sha256 TEXT NOT NULL, buzon TEXT NOT NULL,
        archivo_original TEXT NOT NULL, recibido_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY(destino, sha256, buzon, archivo_original))""")
    db.commit()


def clave_destino(sp):
    """El sitio/librería y carpeta raíz identifican el archivo compartido."""
    return sp.drive + ":" + sp.raiz


class IndiceRecepcion:
    """Índice temporal de la cola, compartido por ambas cuentas de recepción.

    Enumera las dos carpetas una sola vez, no por cada adjunto. Incorpora
    los nuevos objetos confirmados y se invalida si falla una transferencia.
    No confunde el nombre con una verificación real del contenido.
    """
    def __init__(self, sp, carpetas):
        self.sp = sp
        self.carpetas = dict(carpetas)
        self.indice = None
        self.verificados = set()

    def cargar(self):
        if self.indice is not None:
            return
        self.indice = defaultdict(list)
        self.por_nombre = defaultdict(list)
        self.hijos_cuenta = {}
        for cuenta, padre in self.carpetas.items():
            hijos = list(self.sp.hijos(padre))
            self.hijos_cuenta[cuenta] = hijos
            for item in hijos:
                if "folder" in item and re.fullmatch(r"Coincidencia-[a-f0-9]{64}", item["name"]):
                    for copia in self.sp.hijos(item["id"]):
                        if "file" in copia:
                            self.por_nombre[copia["name"].casefold()].append((cuenta, copia))
                if "file" not in item or (item["name"].startswith("Respaldo - ") and re.search(r" - [a-f0-9]{64}$", Path(item["name"]).stem.casefold())):
                    continue
                self.por_nombre[item["name"].casefold()].append((cuenta, item))
                coincidencia = re.search(r"(?: - |documento_)([a-f0-9]{64})$", Path(item["name"]).stem.casefold())
                if coincidencia:
                    self.indice[coincidencia.group(1)].append((cuenta, item))

    def buscar(self, huella, nombre=None):
        self.cargar()
        resultados = {i["id"]: (c, i) for c, i in self.indice.get(huella, [])}
        if nombre:
            for c, i in self.por_nombre.get(nombre.casefold(), []):
                if i["id"] not in resultados and self.sp.huella_remota(i) == huella:
                    resultados[i["id"]] = (c, i)
        return list(resultados.values())

    def destino_nombre(self, cuenta, nombre, huella):
        self.cargar()
        if not any(i["name"].casefold() == nombre.casefold() for i in self.hijos_cuenta[cuenta]):
            return self.carpetas[cuenta]
        return self.sp.carpeta_hija(self.carpetas[cuenta], "Coincidencia-" + huella)

    def agregar(self, huella, cuenta, item):
        if self.indice is not None:
            self.indice[huella].append((cuenta, item))
            self.por_nombre[item["name"].casefold()].append((cuenta, item))
            if item.get("parentReference", {}).get("id", self.carpetas[cuenta]) == self.carpetas[cuenta]:
                self.hijos_cuenta[cuenta].append(item)
        self.verificados.add(item["id"])

    def invalidar(self):
        self.indice = None
        self.verificados.clear()

    def verificar(self, item_id):
        """Comprueba existencia por ID una sola vez durante la recepción."""
        if item_id not in self.verificados:
            item = self.sp.obtener(item_id)
            if "file" not in item or item.get("id") != item_id:
                raise ValueError("El objeto registrado en SharePoint no es el archivo esperado.")
            self.verificados.add(item_id)


def registrar_entrada(db, sp, archivo, cuenta, ruta, recuperar_retirados=False, indice=None):
    """Registra el origen antes de analizar y sube el PDF si aún no existe.

    El nombre por SHA permite reintentar una carga interrumpida sin duplicarla.
    Solo se recuperan archivos con el mismo contenido y nombre determinista
    dentro de las carpetas temporales de los buzones de este piloto.
    """
    huella = sha256(archivo)
    destino = clave_destino(sp)
    # La procedencia se confirma incluso cuando el servidor de archivos falla.
    with db:
        db.execute("""INSERT INTO fuentes_cola_sharepoint
            (destino,sha256,buzon,archivo_original) VALUES (?,?,?,?)
            ON CONFLICT DO NOTHING""", (destino, huella, cuenta, ruta))
    with db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext(?), hashtext(?))", (destino, huella))
        publicado = db.execute("SELECT item_id FROM publicaciones_sharepoint WHERE destino=? AND sha256=?",
                              (destino, huella)).fetchone()
        cola = db.execute("SELECT item_id,estado FROM cola_sharepoint WHERE destino=? AND sha256=?",
                         (destino, huella)).fetchone()
        if publicado or (cola and (cola[1] != "retirado" or not recuperar_retirados)):
            if not recuperar_retirados:
                return "existente"
            # La nueva recepción usa SharePoint como original. Si un objeto
            # publicado falta, no crea silenciosamente otra factura definitiva.
            # Un pendiente desaparecido sí se puede recuperar desde el correo.
            identificador = publicado[0] if publicado else cola[0]
            try:
                if indice is None:
                    sp.obtener(identificador)
                else:
                    indice.verificar(identificador)
                return "existente"
            except ErrorGraph as error:
                if error.estado != 404 or publicado:
                    raise
        padre = (indice.carpetas[cuenta] if indice is not None
                 else sp.carpeta_hija(sp.estados[REVISION], cuenta))
        extension = nombre_seguro(archivo.suffix.lower().lstrip(".")) if archivo.suffix else ""
        extension = "." + extension if extension else ""
        nombre = (nombre_adjunto_original(archivo.name) if indice is not None
                  else nombre_seguro(archivo.stem) + " - " + huella + extension)
        # Una ejecución que cayó antes del COMMIT puede haber terminado la carga.
        # Busca el nombre exacto en ambas carpetas antes de crear otro objeto.
        encontrados = []
        if indice is not None:
            encontrados = indice.buscar(huella, nombre)
        else:
            for carpeta in sp.hijos(sp.estados[REVISION]):
                if "folder" in carpeta and carpeta["name"].casefold() in (*BUZONES, cuenta.casefold()):
                    for item in sp.hijos(carpeta["id"]):
                        if Path(item["name"]).stem.casefold().endswith(" - " + huella) or item["name"].casefold() == "documento_" + huella + ".pdf":
                            encontrados.append((carpeta["name"], item))
        if len(encontrados) > 1:
            raise ValueError("Hay varias copias temporales del mismo PDF; revisar SharePoint.")
        if encontrados:
            cuenta_cola, item = encontrados[0]
            if sp.huella_remota(item) != huella:
                raise ValueError("El PDF temporal existente no coincide con su huella.")
        else:
            cuenta_cola = cuenta
            if indice is None:
                item = sp.subir(padre, nombre, archivo)
            else:
                try:
                    padre = indice.destino_nombre(cuenta, nombre, huella)
                    item = sp.subir_rapido(padre, nombre, archivo)
                    if not item.get("name"):
                        item = sp.obtener(item["id"])
                    indice.agregar(huella, cuenta, item)
                except (ValueError, RuntimeError, OSError):
                    indice.invalidar()
                    raise
        db.execute("""INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id)
                      VALUES (?,?,?,?) ON CONFLICT(destino,sha256) DO UPDATE SET
                      item_id=excluded.item_id,buzon=excluded.buzon,estado='pendiente',actualizado_en=NOW()""",
                   (destino, huella, cuenta_cola, item["id"]))
        return "recuperado" if encontrados else "subido"


def preparar_entradas(db, sp, entrada, buzon=MODO_CONSOLIDADO):
    """Crea o reutiliza ambas subcarpetas y recibe todos los PDF descargados."""
    cuentas = BUZONES if buzon == MODO_CONSOLIDADO else (buzon,)
    for cuenta in cuentas:
        sp.carpeta_hija(sp.estados[REVISION], cuenta)
    resumen = {"subido": 0, "existente": 0, "recuperado": 0}
    for pdf in sorted(entrada.rglob("*")):
        if not pdf.is_file() or pdf.is_symlink() or pdf.suffix.lower() != ".pdf":
            continue
        cuenta, ruta = origen_archivo(str(pdf.relative_to(entrada)), buzon)
        resultado = registrar_entrada(db, sp, pdf, cuenta, ruta)
        resumen[resultado] += 1
    return resumen


def resolver_entrada(db, sp, fila, datos, salida, carpeta_destino):
    """Resuelve un PDF de la cola sin volver a subirlo ni perder su registro.

    Devuelve None si no pertenece a la cola (publicación anterior al piloto).
    Mantiene los errores y los documentos incompletos en la carpeta del buzón.
    Traslada los recibidos completos a 01, o los posibles no identificados
    a 04. Retira propios y otros solo cuando el análisis está completo y el
    PDF local fue comprobado. El retiro va a la papelera, no es definitivo.
    """
    destino = clave_destino(sp)
    huella = fila["sha256"]
    with db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext(?), hashtext(?))", (destino, huella))
        registro = db.execute("""SELECT item_id,buzon,estado FROM cola_sharepoint
            WHERE destino=? AND sha256=?""", (destino, huella)).fetchone()
        if not registro:
            return None
        item_id, cuenta, estado = registro
        if estado == "archivado":
            return None  # El registro de publicación controla el archivo definitivo.
        if estado == "retirado":
            return None if datos else "existente"

        # No se retira un documento incompleto, aun si tiene tipo provisional.
        completo = (estado_documento_informe(fila)[0] == "Clasificado"
                    and fila.get("estado_detalle") != "Detalle no analizado")
        excluir = completo and fila.get("clasificacion") in ("factura_propia", "albaran_propio", "otro")
        if not excluir and (not datos or datos.estado == REVISION):
            return "pendiente"
        # Comprueba la existencia local antes de cualquier retirada/movimiento.
        pdf_archivado(fila, salida)
        try:
            item = sp.obtener(item_id)
        except ErrorGraph as error:
            if error.estado != 404 or not excluir:
                raise
            # Si ya fue retirado (interrupción después de DELETE), no se recrea.
            db.execute("UPDATE cola_sharepoint SET estado='retirado', actualizado_en=NOW() WHERE destino=? AND sha256=?",
                       (destino, huella))
            return "retirado"
        if sp.huella_remota(item) != huella:
            raise ValueError("El documento de la cola fue modificado; no se retira.")
        actual = sp.estado_de_item(item)
        if excluir:
            # Nunca elimina un PDF definitivo ni uno movido manualmente.
            padre = sp.carpeta_hija(sp.estados[REVISION], cuenta)
            if actual != REVISION or item.get("parentReference", {}).get("id") != padre:
                raise ValueError("El PDF ya no está en la cola original; no se retira.")
            sp.retirar_pdf(item)
            db.execute("UPDATE cola_sharepoint SET estado='retirado', actualizado_en=NOW() WHERE destino=? AND sha256=?",
                       (destino, huella))
            return "retirado"

        # Se mueve el mismo archivo remoto, sin generar una segunda copia.
        padre = carpeta_destino(sp, datos)
        if actual not in (REVISION, datos.estado):
            raise ValueError("El archivo de la cola está fuera de su destino autorizado.")
        if item.get("parentReference", {}).get("id") != padre or item.get("name") != datos.fichero:
            if any(h["name"].casefold() == datos.fichero.casefold() and h["id"] != item_id
                   for h in sp.hijos(padre)):
                raise ValueError("El destino ya contiene otro documento; se conserva el pendiente.")
            item = sp.trasladar_pdf(item, padre, datos.fichero)
        db.execute("""INSERT INTO publicaciones_sharepoint(destino,sha256,item_id)
            VALUES (?,?,?) ON CONFLICT DO NOTHING""", (destino, huella, item_id))
        db.execute("UPDATE cola_sharepoint SET estado='archivado', actualizado_en=NOW() WHERE destino=? AND sha256=?",
                   (destino, huella))
        return "trasladado"
