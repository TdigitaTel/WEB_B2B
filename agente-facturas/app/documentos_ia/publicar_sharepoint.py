"""Publicación por estado de facturas y albaranes de proveedores.

Lee la última ronda de PostgreSQL, incluidas las correcciones manuales.
No analiza PDF con IA ni modifica Outlook. Valida la huella del archivo,
publica en las carpetas de estado existentes y registra la identidad remota global
por destino y SHA-256, independientemente del buzón de origen.
"""

import argparse
from dataclasses import replace
import os
from pathlib import Path
import sys

from .almacenamiento import preparar_cache
from .revisiones import preparar_revisiones, cargar_ronda, aplicar_revisiones
from .sharepoint_graph import SharePoint
from .destinos_sharepoint import datos_publicables, CARPETAS_ESTADO, PRIORIDAD, NO_IDENTIFICADAS, REVISION, pdf_archivado
from .procedencia import BUZONES, MODO_CONSOLIDADO, origen_archivo
from .cola_sharepoint import preparar_cola, preparar_entradas, registrar_entrada, resolver_entrada

def preparar_registro(db):
    """Registro global de objetos remotos: un SHA por carpeta raíz y biblioteca."""
    db.execute("""CREATE TABLE IF NOT EXISTS publicaciones_sharepoint (
        destino TEXT NOT NULL, sha256 TEXT NOT NULL, item_id TEXT NOT NULL,
        publicado_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (destino, sha256))""")
    db.commit()


def carpeta_destino(sp, datos):
    """Resuelve el destino usando exclusivamente una carpeta de estado existente."""
    padre = sp.estados[datos.estado]
    if datos.estado == NO_IDENTIFICADAS:
        return padre
    if datos.estado == REVISION:
        from .procedencia import buzon_revision
        cuenta = buzon_revision(datos.buzon, {})
        if not cuenta:
            raise ValueError("Sin buzón receptor confirmado. Se conserva el documento.")
        return sp.carpeta_hija(padre, cuenta)
    from .sincronizacion_sharepoint import Carpetas, bu_otros, bu_padre_otros
    ruta=bu_otros(dict(fecha_documento=datos.fichero[-14:-4]))
    if not ruta: raise ValueError("Fecha de publicación inválida")
    return bu_padre_otros(Carpetas(sp),(ruta[0],datos.proveedor,*ruta[2:]))


def comprobar_legado(sp, datos):
    """Evita crear copias si la antigua carpeta de proveedor sigue en la raíz."""
    if datos.nif and sp.buscar_proveedor(sp.raiz, datos.nif):
        raise ValueError(f"Mueve la carpeta de {datos.proveedor} a 01. Procesadas desde SharePoint; "
                         "no la copies. Después vuelve a publicar.")


def publicar_documento(db, sp, datos):
    """Publica una única copia por SHA y promociona las revisiones resueltas.

    El destino del registro global sigue siendo el ID de la raíz, no el
    estado ni el buzón. Una revisión de otro correo no degrada documentos
    ya clasificados. Nunca sobrescribe un nombre existente.
    """
    destino = sp.drive + ":" + sp.raiz
    huella = datos.huella
    with db:
        db.execute("SELECT pg_advisory_xact_lock(hashtext(?), hashtext(?))", (destino, huella))
        anterior = db.execute("SELECT item_id FROM publicaciones_sharepoint WHERE destino=? AND sha256=?",
                              (destino, huella)).fetchone()
        if anterior:
            item = sp.obtener(anterior[0])
            if sp.huella_remota(item) != huella:
                raise ValueError("El PDF previamente publicado fue modificado.")
            estado_actual = sp.estado_de_item(item)
            if estado_actual not in PRIORIDAD:
                raise ValueError("El PDF ya existe fuera de las carpetas de estado. "
                                 "Mueve la antigua carpeta del proveedor a 01. Procesadas; no la copies.")
            if PRIORIDAD[estado_actual] >= PRIORIDAD[datos.estado]:
                return "existente"
            # La nueva ronda resolvió una incidencia. Mueve el mismo item.
            padre = carpeta_destino(sp, datos)
            conflicto = any(h["name"].casefold() == datos.fichero.casefold()
                            for h in sp.hijos(padre))
            if conflicto:
                raise ValueError("Existe un archivo en el destino de la revisión. No se sobrescribe.")
            sp.trasladar_pdf(item, padre, datos.fichero)
            return "trasladado"

        comprobar_legado(sp, datos)
        padre = carpeta_destino(sp, datos)
        existentes = [h for h in sp.hijos(padre) if h["name"].casefold() == datos.fichero.casefold()]
        if existentes:
            item = existentes[0]
            if sp.huella_remota(item) != huella:
                raise ValueError("Ya existe un PDF con ese nombre y distinto contenido.")
            resultado = "existente"
        else:
            item = sp.subir(padre, datos.fichero, datos.archivo)
            resultado = "subido"
        db.execute("INSERT INTO publicaciones_sharepoint (destino,sha256,item_id) VALUES (?,?,?)",
                   (destino, huella, item["id"]))
        return resultado


def main():
    """Comprueba acceso o publica conservando los originales en el Mac."""
    parser = argparse.ArgumentParser(description=__doc__)
    opciones = parser.add_mutually_exclusive_group(required=True)
    opciones.add_argument("--comprobar", action="store_true", help="Solo lectura: no crea carpetas ni sube PDF.")
    opciones.add_argument("--preparar", action="store_true", help="Sube los PDF de entrada a la cola por buzón.")
    opciones.add_argument("--publicar", action="store_true", help="Publica facturas y albaranes de proveedores en sus carpetas de estado.")
    args = parser.parse_args()
    try:
        if (args.publicar or args.preparar) and os.getenv("SHAREPOINT_PUBLICAR", "false").lower() != "true":
            raise ValueError("Para publicar configura SHAREPOINT_PUBLICAR=true en .env.")
        sp = SharePoint()
        sp.conectar()
        sp.resolver_estados(CARPETAS_ESTADO)
        if args.comprobar:
            print("Acceso de lectura correcto. La escritura aún no se ha probado.")
            return 0
        salida = Path("/salida")
        db = preparar_cache(salida / "estado_documentos.sqlite3")
        try:
            preparar_revisiones(db)
            preparar_registro(db)
            preparar_cola(db)
            if args.preparar:
                print("Cola SharePoint:", preparar_entradas(db, sp, Path("/entrada"),
                                                          os.getenv("BU_BUZON", MODO_CONSOLIDADO)))
                return 0
            originales, _ = cargar_ronda(db)
            filas = aplicar_revisiones(db, originales)
            resumen = dict(subido=0, existente=0, trasladado=0, duplicado=0, omitido=0,
                           pendiente=0, retirado=0, error=0)
            # La publicación de una ronda anterior también registra sus
            # fuentes y prepara los PDF que aún no tienen objeto remoto.
            for fila in filas:
                cuenta = fila.get("buzon_origen")
                if not cuenta:
                    continue
                try:
                    _, pdf = pdf_archivado(fila, salida)
                    registrar_entrada(db, sp, pdf, cuenta, fila["archivo_origen_buzon"])
                except (ValueError, RuntimeError, KeyError) as error:
                    resumen["error"] += 1
                    print(f"Entrada {fila.get('archivo_original')}: {error}", file=sys.stderr)
            for fila in filas:
                try:
                    if fila.get("estado") == "Duplicado contenido":
                        # Las procedencias ya están registradas en PostgreSQL.
                        resumen["duplicado"] += 1
                        continue
                    datos = datos_publicables(fila, salida)
                    if datos and fila.get("buzon_origen"):
                        datos = replace(datos, buzon=fila["buzon_origen"])
                    # Si hay una carpeta antigua del proveedor en la raíz,
                    # evita publicar otra versión hasta que la hayan movido.
                    if datos:
                        comprobar_legado(sp, datos)
                    resultado = resolver_entrada(db, sp, fila, datos, salida, carpeta_destino)
                    if resultado is None:
                        resultado = publicar_documento(db, sp, datos) if datos else "omitido"
                    resumen[resultado] += 1
                    if datos:
                        print(f"{fila.get('numero_documento') or datos.fichero}: {resultado} → {datos.estado}")
                except (ValueError, RuntimeError, KeyError) as error:
                    resumen["error"] += 1
                    print(f"{fila.get('numero_documento') or 'Sin número'}: {error}", file=sys.stderr)
            print("Resultado SharePoint:", resumen)
            return int(resumen["error"] > 0)
        finally:
            db.close()
    except (ValueError, RuntimeError, KeyError) as error:
        print(f"SharePoint: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

# BU_ANIOS_5
