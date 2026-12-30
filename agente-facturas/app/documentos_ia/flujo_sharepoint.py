"""Orquesta exclusivamente el flujo documental con SharePoint como repositorio.

Recepción (Outlook → cola SharePoint), lectura de la cola y del histórico
registrado, clasificación de PDF, traslado al archivo definitivo y generación
del informe. Los PDF se descargan únicamente a una zona de trabajo temporal
del contenedor. PostgreSQL conserva datos, auditoría y enlaces corporativos.
"""
from . import traza
from argparse import ArgumentParser
from pathlib import Path
from tempfile import TemporaryDirectory
import os
import sys

from .almacenamiento import preparar_cache
from .auditoria_sharepoint import auditar_carpetas, verificar_publicacion_fisica
from .cola_sharepoint import preparar_cola, IndiceRecepcion, clave_destino
from .configuracion import MODELO_PREDETERMINADO
from .destinos_sharepoint import CARPETAS_ESTADO, REVISION, RESPALDO
from .enlaces_sharepoint import ResolutorEnlaces
from .historial import ahora, preparar_historial, importar_ultima_ronda, RegistroEjecucion
from .pipeline import procesar
from .procedencia import BUZONES
from .publicar_sharepoint import preparar_registro
from .recepcion_outlook import preparar_recepcion, recibir_buzon, intervalo_dia
from .repositorio_sharepoint import recuperar_pdf, resolver_remoto, objetos_registrados
from .revisiones import preparar_revisiones, cargar_ronda, guardar_ronda, aplicar_revisiones
from .servidor_revision import regenerar
from .sincronizacion_sharepoint import (sincronizar, preparar_respaldo, Carpetas,
                                        fecha_actual, bloqueo_repositorio)
from .sharepoint_graph import SharePoint, token_graph


def publicar_ronda(db, sp, recuperados, salida, registro=None):
    """Compatibilidad: el archivo consolidado usa una única conciliación."""
    resultado = sincronizar(db, sp, salida, registro)
    regenerar(db, salida)
    return resultado["errores"] + resultado["descuadres"] + resultado["sin_registro"]


def actualizar_enlaces(db, sp, salida, registro=None):
    """Refresca enlaces de vista por ID, sin mover PDF ni leer correos o IA.

    Usa exclusivamente objetos de la biblioteca corporativa ya registrados.
    No descarga los bytes del PDF, ni crea enlaces compartidos o anónimos.
    """
    originales, resumen = cargar_ronda(db)
    registrados = objetos_registrados(db, sp)
    enlaces = {}
    estados_remotos = {}
    resolutor = ResolutorEnlaces(sp)
    progreso = {"confirmados": 0, "sin_enlace": 0, "errores": 0,
                "motivos": {}}
    for fila in originales:
        huella = fila["sha256"]
        if huella in enlaces:
            continue
        enlace, motivo = "", "sin_registro"
        if huella in registrados:
            try:
                item = sp.obtener(registrados[huella][0])
                segmentos = resolutor.segmentos_parent(item)
                estado = segmentos[0] if segmentos else sp.estado_de_item(item)
                if "file" in item and estado in (*CARPETAS_ESTADO, RESPALDO):
                    estados_remotos[huella] = estado
                    enlace, motivo = resolutor.resolver(item, estado_verificado=True)
                else:
                    motivo = "fuera_de_carpeta_o_no_pdf"
            except (ValueError, RuntimeError, OSError, KeyError):
                progreso["errores"] += 1
                motivo = "error_graph"
        progreso["motivos"][motivo] = progreso["motivos"].get(motivo, 0) + 1
        enlaces[huella] = enlace
        progreso["confirmados" if enlace else "sin_enlace"] += 1
        if registro:
            registro.avance("enlaces", progreso)
    for fila in originales:
        fila["sharepoint_url"] = enlaces[fila["sha256"]]
        fila["estado_sharepoint"] = estados_remotos.get(fila["sha256"], "")
    if registro:
        registro.avance("enlaces", progreso, True)
        registro.etapa("Regeneración del informe")
    guardar_ronda(db, originales, resumen)
    salida.mkdir(parents=True, exist_ok=True)
    regenerar(db, salida)
    print("Enlaces de PDF:", progreso, flush=True)
    return progreso["errores"] + progreso["sin_enlace"]

@traza.registrar
def main():
    """Ejecuta una recepción independiente o la clasificación consolidada."""
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--limite", type=int, default=None, help="Máximo opcional por buzón dentro del día seleccionado")
    fechas = parser.add_mutually_exclusive_group()
    fechas.add_argument("--ayer", action="store_true", help="Solo el día natural de ayer (opción predeterminada)")
    fechas.add_argument("--fecha", help="Solo los correos recibidos en YYYY-MM-DD, Europe/Madrid")
    parser.add_argument("--max-llamadas", type=int, default=100)
    modos = parser.add_mutually_exclusive_group()
    modos.add_argument("--solo-descarga", action="store_true")
    modos.add_argument("--sin-descarga", action="store_true")
    modos.add_argument("--publicar", "--sincronizar", dest="publicar", action="store_true", help="Concilia carpetas y revisiones sin IA ni Outlook")
    modos.add_argument("--auditar-sharepoint", action="store_true", help="Lista físicamente las carpetas y compara con PostgreSQL, solo lectura")
    modos.add_argument("--actualizar-enlaces", action="store_true", help="Verifica enlaces de PDF sin descargar, mover ni analizar")
    parser.add_argument("--reprocesar-pendientes", action="store_true",
                        help="Reintenta con IA las extracciones pendientes, sin leer correo")
    parser.add_argument("--sin-ia", action="store_true", help="Reutiliza la caché PostgreSQL")
    parser.add_argument("--hasta",help="Último día incluido")
    args = parser.parse_args()
    if args.hasta:
        if not args.fecha or args.hasta < args.fecha or any((args.sin_descarga,args.publicar,args.actualizar_enlaces,args.auditar_sharepoint,args.reprocesar_pendientes)):
            parser.error("Indica --fecha y --hasta en orden para recibir correo")
        intervalo_dia(args.hasta)
    if args.reprocesar_pendientes:
        if args.sin_ia or args.solo_descarga or args.publicar or args.actualizar_enlaces or args.auditar_sharepoint:
            parser.error("--reprocesar-pendientes requiere análisis con IA.")
        args.sin_descarga = True
    if (args.limite is not None and not 1 <= args.limite <= 100) or not 1 <= args.max_llamadas <= 100:
        parser.error("Los límites deben estar entre 1 y 100.")
    if os.getenv("SHAREPOINT_PUBLICAR", "").lower() != "true":
        parser.error("Configura SHAREPOINT_PUBLICAR=true en .env.")
    clave = os.getenv("OPENAI_API_KEY", "").strip()
    if not (args.solo_descarga or args.publicar or args.actualizar_enlaces or args.auditar_sharepoint or args.sin_ia) and not clave:
        parser.error("Falta OPENAI_API_KEY para analizar.")
    modelo = os.getenv("OPENAI_MODEL", MODELO_PREDETERMINADO)
    salida = Path("/salida")
    salida.mkdir(parents=True, exist_ok=True)
    errores = 0
    traza.evento("fase","Conectar a PostgreSQL")
    db = preparar_cache(salida / "estado_documentos.sqlite3")
    registro = None
    bloqueo = None
    estado_final, error_tipo = "Error", None
    try:
        candidato_bloqueo = bloqueo_repositorio(db)
        candidato_bloqueo.__enter__()
        bloqueo = candidato_bloqueo
        preparar_registro(db)
        preparar_cola(db)
        preparar_recepcion(db)
        preparar_revisiones(db)
        preparar_historial(db)
        importar_ultima_ronda(db)
        modo = ("Solo recepción" if args.solo_descarga else
                "Publicación de revisiones" if args.publicar else
                "Actualización de enlaces" if args.actualizar_enlaces else
                "Auditoría física SharePoint" if args.auditar_sharepoint else
                "Solo análisis" if args.sin_descarga else "Recepción y análisis")
        if args.reprocesar_pendientes:
            modo = "Reintento de pendientes"
        if args.sin_ia and not args.solo_descarga and not args.publicar and not args.actualizar_enlaces:
            modo += " (sin IA)"
        dia = intervalo_dia(args.fecha)[0] if not (args.sin_descarga or args.publicar or args.actualizar_enlaces or args.auditar_sharepoint) else None
        registro = RegistroEjecucion(db, modo, dia)
        registro.etapa("Conexión a SharePoint")
        sp = SharePoint()
        sp.conectar()
        sp.resolver_estados(CARPETAS_ESTADO)
        if args.auditar_sharepoint:
            registro.etapa("Auditoría de carpetas reales")
            auditoria = auditar_carpetas(db, sp, imprimir=lambda mensaje: print(mensaje, flush=True))
            registro.avance("auditoria_sharepoint", auditoria, True)
            estado_final = "Con incidencias" if auditoria["descuadres"] or auditoria["sin_registro"] else "Completado"
            return 0
        if args.actualizar_enlaces:
            registro.etapa("Verificación de enlaces SharePoint")
            errores += actualizar_enlaces(db, sp, salida, registro)
            estado_final = "Con incidencias" if errores else "Completado"
            return int(errores > 0)
        # Primero concilia las correcciones existentes y migra la recepción
        # anterior. No usa IA ni depende de que haya PDF nuevos.
        preparar_respaldo(db, sp)
        if args.publicar or args.solo_descarga:
            registro.etapa("Sincronización previa de SharePoint")
            conciliacion = sincronizar(db, sp, salida, registro, preparar=False)
            errores += conciliacion["errores"]
        if args.publicar:
            regenerar(db, salida)
            estado_final = "Completado" if conciliacion["coincide"] else "Con incidencias"
            return int(not conciliacion["coincide"])
        carpetas = {}
        if not args.sin_descarga:
            rutas = Carpetas(sp)
            for cuenta in BUZONES:
                carpetas[cuenta] = rutas.respaldo(fecha_actual(), cuenta)
                print("Recepción y respaldo por fecha:", fecha_actual(), cuenta, flush=True)
        if not (args.sin_descarga or args.publicar or args.actualizar_enlaces or args.auditar_sharepoint):
            dia, desde, hasta = intervalo_dia(args.fecha)
            if args.hasta:
                hasta=intervalo_dia(args.hasta)[2]
                print("Último día incluido:",args.hasta,flush=True)
            print(f"Fecha de recepción: {dia} (Europe/Madrid). "
                  f"{'Sin límite de correos' if args.limite is None else 'Máximo ' + str(args.limite) + ' por buzón'}.", flush=True)
            # Impide iniciar dos recepciones simultáneas sobre la misma biblioteca.
            con_bloqueo = db.execute("SELECT pg_try_advisory_lock(hashtext(?),hashtext(?))",
                                     ("bu-recepcion-sharepoint", clave_destino(sp))).fetchone()[0]
            db.commit()
            if not con_bloqueo:
                raise ValueError("Ya hay una recepción de Outlook en curso.")
            indice = IndiceRecepcion(sp, carpetas)
            max_bytes = int(os.getenv("MAX_ATTACHMENT_MB", "15")) * 1024 * 1024
            if max_bytes <= 0:
                raise ValueError("MAX_ATTACHMENT_MB debe ser positivo.")
            errores_recepcion = 0
            for cuenta in BUZONES:
                registro.etapa("Recepción: " + cuenta)
                resumen = recibir_buzon(db, sp, cuenta, args.limite, max_bytes, desde, hasta, indice,
                                        progreso=lambda datos, c=cuenta: registro.recepcion(c, datos))
                registro.recepcion(cuenta, resumen, True)
                print("Recepción", cuenta, resumen, flush=True)
                errores += resumen["errores"]
                errores_recepcion += resumen["errores"]
            registro.avance("recepcion_finalizada", {"fecha": ahora(), "errores": errores_recepcion}, True)
        if args.solo_descarga:
            sp.token = token_graph()
            conciliacion = sincronizar(db, sp, salida, registro, preparar=False)
            errores += conciliacion["errores"] + conciliacion["descuadres"] + conciliacion["sin_registro"]
            print("Recepción terminada. Los archivos están en SharePoint; no se ha utilizado IA.")
            estado_final = "Con incidencias" if errores else "Completado"
            return int(errores > 0)

        with TemporaryDirectory(prefix="bu-analisis-sharepoint-") as carpeta:
            temporal = Path(carpeta)
            sp.bu_seleccion=True
            if args.reprocesar_pendientes:
                sp.limite_pendientes_bu=args.max_llamadas
            registro.etapa("Recuperación de PDF")
            from .sharepoint_graph import ConexionGraph
            try:
                entrada, objetos = recuperar_pdf(db, sp, temporal)
            except ConexionGraph:
                from time import sleep
                print("Conexión interrumpida. Reanudando recuperación en 20 s sin repetir Outlook.", flush=True)
                traza.evento("reintento","Recuperar PDF sin repetir Outlook",espera_s=20,intento=2)
                sleep(20)
                sp.token = token_graph()
                entrada, objetos = recuperar_pdf(db, sp, temporal)
            registro.avance("recuperacion", {"pdf_unicos": len(objetos)}, True)
            if not objetos and args.reprocesar_pendientes:
                regenerar(db,salida)
                print("Sin pendientes recuperables. No se publica ningún cambio.")
                estado_final="Sin documentos"
                return 0
            if not objetos:
                registro.etapa("Publicación de cambios sin análisis")
                sp.token=token_graph()
                sync=sincronizar(db,sp,salida,registro,solo_huellas="cambios",preparar=False)
                errores+=sync["errores"]
                regenerar(db, salida)
                print("Sin PDF nuevos, pendientes o marcados para analizar.")
                estado_final = "Con incidencias" if errores else "Sin documentos"
                return int(errores > 0)
            if not args.publicar:
                # El analizador existente necesita archivos temporales para OCR.
                # La salida con copias PDF se elimina al salir de este bloque.
                fases = {"cabeceras": "Análisis de cabeceras", "materiales": "Validación de materiales",
                         "analisis": "Exportación de datos analizados"}
                def progreso(seccion, datos, cambio_fase):
                    if cambio_fase:
                        registro.etapa(fases[seccion])
                    registro.avance(seccion, datos, cambio_fase)
                resumen_analisis = procesar(entrada, temporal / "analisis", modelo, clave, args.max_llamadas,
                         solo_local=args.sin_ia, pdf_visual=True, detalle_materiales=not args.sin_ia,
                         progreso=progreso, reprocesar_pendientes=args.reprocesar_pendientes)
                from .marcas_reproceso import confirmar
                from .revisiones import cargar_ronda as leer_bu, aplicar_revisiones as ver_bu
                terminadas=resumen_analisis.get("solicitudes_completadas",{})
                if terminadas:
                    otros_bu={f["sha256"] for f in ver_bu(db,leer_bu(db)[0]) if f.get("clasificacion")=="otro"}
                    confirmar(db,{h:m for h,m in terminadas.items() if h in otros_bu})
                errores += resumen_analisis["errores_api"]
                if not args.sin_ia and not os.getenv("OPENAI_MODEL_FALLBACK","").strip():
                    from .solo_detalle import completar_vacios
                    restantes=max(0,args.max_llamadas-resumen_analisis["llamadas_api_intentadas"])
                    completar_vacios(db,objetos,restantes)
            # El análisis OCR/IA puede durar más que el token inicial.
            registro.etapa("Publicación en SharePoint")
            sp.pdf_recuperados = objetos
            sp.lote_bu=set(objetos)
            if args.reprocesar_pendientes:
                sp.solo_bu=set(resumen_analisis["consultadas_bu"]).intersection(objetos)
                print("Publicación selectiva sin IA · documentos consultados",len(sp.solo_bu),flush=True)
            sp.token = token_graph()
            if args.reprocesar_pendientes:
                conciliacion=sincronizar(db,sp,salida,registro,solo_huellas="cambios",preparar=False)
                errores+=conciliacion["errores"]
            else:
                conciliacion = sincronizar(db, sp, salida, registro, preparar=False)
                errores += conciliacion["errores"] + conciliacion["descuadres"] + conciliacion["sin_registro"]
            registro.etapa("Regenerar informe final")
            regenerar(db, salida)
            fin=resumen_analisis.get("solicitudes_completadas",{})
            if fin and not errores and conciliacion.get("coincide"):
                from .marcas_reproceso import confirmar
                confirmar(db,fin)
                regenerar(db,salida)
        print("PDF en SharePoint. Informe y datos estructurados regenerados.")
        estado_final = "Con incidencias" if errores else "Completado"
        return int(errores > 0)
    except KeyboardInterrupt:
        estado_final = "Interrumpido"
        print("\nRecepción detenida. Se conservan las cargas confirmadas y se podrán reintentar los pendientes.", flush=True)
        return 130
    except (ValueError, RuntimeError, OSError, KeyError) as error:
        traza.error(error)
        error_tipo = type(error).__name__
        print(f"Flujo SharePoint: {error}", file=sys.stderr)
        return 1
    except Exception as error:
        traza.error(error)
        error_tipo = type(error).__name__
        raise
    finally:
        if registro is not None:
            try:
                # Si una consulta falló, no conservar una transacción abortada.
                db.rollback()
                registro.cerrar(estado_final, error_tipo)
            except Exception as error:
                traza.error(error)
                print(f"No se pudo cerrar el historial: {type(error).__name__}", file=sys.stderr)
        if bloqueo is not None:
            try:
                bloqueo.__exit__(None, None, None)
            except Exception:
                pass  # Cerrar la conexión también libera el bloqueo de sesión.
        db.close()


if __name__ == "__main__":
    sys.exit(main())

# BU marca individual 1

# BU lote 2

# BU IA escalonada 1

# BU pendientes 3

# BU corroborar 1
