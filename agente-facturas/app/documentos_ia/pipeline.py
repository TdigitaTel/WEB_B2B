"""Coordinación de una ejecución completa sobre PDF descargados.

Lee, analiza, valida, archiva y extrae materiales/pedidos. Controla el
presupuesto de peticiones, evita duplicados y genera todos los informes.
La interfaz de línea de comandos permite trabajar también sin conexión.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
import argparse
import json
import os
from .almacenamiento import preparar_cache
from .cabeceras import procesar_cabeceras
from .configuracion import CARPETAS, MODELO_PREDETERMINADO
from .exportar_csv import escribir_csv, escribir_csv_materiales
from .exportar_excel import exportar_excel
from .extraccion_ia import coste_estimado
from .informes import fecha_proceso, generar_informe_html
from .materiales import procesar_materiales
from .revisiones import preparar_revisiones, aplicar_revisiones, guardar_ronda, cargar_ronda, otros_manuales
from .memoria_proveedores import preparar_memoria, aprender_ronda
from .procedencia import origen_archivo, asignar_procedencias
from .estado_informe import estado_documento_informe
from .reintentos import seleccionar_reintentos


def procesar(entrada: Path, salida: Path, modelo: str, clave: str,
             max_llamadas: int, ocr_total: bool = False, solo_local: bool = False,
             pdf_visual: bool = False, revisar_incompletos: bool = False, detalle_materiales: bool = False, progreso=None, reprocesar_pendientes=False) -> dict:
    """Procesa todos los PDF, con un máximo de llamadas por ejecución.

    Reutiliza el análisis de contenido ya procesado, evita copias repetidas,
    registra errores por documento y mide únicamente uso reportado de esta
    ronda. Mantiene los PDF originales y no usa ningún otro servicio.
    """
    entrada, salida = entrada.resolve(), salida.resolve()
    if not entrada.is_dir() or entrada == salida or salida.is_relative_to(entrada) or entrada.is_relative_to(salida):
        raise ValueError("Entrada y salida deben ser carpetas distintas y no anidadas")
    salida.mkdir(parents=True, exist_ok=True)
    for nombre in CARPETAS.values():
        (salida / nombre).mkdir(exist_ok=True)
    pdfs = sorted(p for p in entrada.rglob("*") if p.is_file() and not p.is_symlink() and p.suffix.lower() == ".pdf")
    buzon = os.getenv("BU_BUZON")
    if buzon:
        for pdf in pdfs:
            origen_archivo(str(pdf.relative_to(entrada)), buzon)
    db = preparar_cache(salida / "estado_documentos.sqlite3")
    try:
        preparar_revisiones(db)
        preparar_memoria(db)
        # Bootstrap con histórico ya corregido, sin consumir IA ni leer correo.
        # Se releen únicamente PDF disponibles cuya memoria aún no tiene texto.
        cambios_memoria = 0
        reintentar_huellas = set()
        anteriores = []
        if db.execute("SELECT repositorio FROM ultima_ronda WHERE repositorio=?", (db.repositorio,)).fetchone():
            anteriores, resumen_previo_bu = cargar_ronda(db)
            anteriores_revisados = aplicar_revisiones(db, anteriores)
            cambios_memoria += aprender_ronda(db, anteriores_revisados, entrada, ocr_total)
            if reprocesar_pendientes:
                reintentar_huellas = seleccionar_reintentos(anteriores_revisados)
                print(f"PDF pendientes de reintento: {len(reintentar_huellas)} (una consulta máxima por PDF).", flush=True)
        # La decisión manual es independiente de la caché/modelo. Conserva la
        # extracción anterior para poder restaurarla, sin volver a usar IA.
        excluidos = dict.fromkeys(otros_manuales(db))
        for anterior in anteriores:
            if anterior.get("sha256") in excluidos and anterior.get("estado") != "Duplicado contenido":
                excluidos[anterior["sha256"]] = anterior
        seleccion=buzon=="consolidado" and pdf_visual
        solicitudes={}
        fin={}
        if seleccion:
            from .marcas_reproceso import plan,integrar
            from .almacenamiento import sha256
            previas,reintentar_huellas,solicitudes=plan(db)
            excluidos={h:f for h,f in previas.items() if h not in reintentar_huellas}
            if solicitudes:
                pdfs.sort(key=lambda pdf:sha256(pdf) not in solicitudes)
        if reprocesar_pendientes and anteriores:
            from .reintentos import tiene_recomendaciones
            for anterior, vista in zip(anteriores, anteriores_revisados, strict=True):
                if anterior.get("estado") != "Duplicado contenido" and tiene_recomendaciones(vista):
                    excluidos[anterior["sha256"]] = anterior
        # 1. Cabeceras: identidad, fecha, número, importes y ubicación PDF.
        if progreso is not None:
            progreso("cabeceras", {"apariciones_totales": len(pdfs)}, True)
        filas, cabecera = procesar_cabeceras(
            pdfs, entrada, salida, db, modelo, clave, max_llamadas,
            ocr_total, solo_local, pdf_visual, revisar_incompletos, detalle_materiales,
            progreso=(lambda datos: progreso("cabeceras", datos, False)) if progreso else None,
            memoria=True, reintentar_huellas=reintentar_huellas, excluidos=excluidos,
        )
        # 2. Materiales y pedidos: reutiliza las cabeceras y el presupuesto restante.
        if progreso is not None:
            progreso("materiales", {"apariciones_totales": len(pdfs)}, True)
        detalle = procesar_materiales(
            filas, entrada, db, modelo, clave, max_llamadas - cabecera["llamadas"],
            detalle_materiales, solo_local, cabecera["api_detenida"], ocr_total,
            cabecera["huellas_consultadas"], cabecera["detalles_conjuntos"],
            progreso=(lambda datos: progreso("materiales", datos, False)) if progreso else None,
            memoria=True, huellas_excluidas=set(excluidos),
        )
        if buzon:
            asignar_procedencias(filas, buzon)
        if seleccion:
            filas,fin=integrar(db,filas,anteriores,cabecera["huellas_consultadas"],cabecera["detalles_conjuntos"],solicitudes)
        filas_automaticas = filas
        filas = aplicar_revisiones(db, filas_automaticas)
        cambios_memoria += aprender_ronda(db, filas, entrada, ocr_total)
        proveedores_memoria = db.execute("SELECT COUNT(DISTINCT nif) FROM memoria_proveedor_observaciones").fetchone()[0]
    finally:
        db.close()

    # 3. Exportaciones: datos estructurados y vista para administración.
    acumulado = dict(cabecera["uso"])
    for campo, valor in detalle["uso"].items():
        acumulado[campo] += valor
    llamadas = cabecera["llamadas"] + detalle["llamadas"]
    errores_api = cabecera["errores_api"] + detalle["errores"]
    fecha, zona = fecha_proceso()
    from .procedencia import documentos_unicos
    unicos = [f for f in documentos_unicos(filas) if f.get("estado") != "Duplicado contenido"]
    resumen = {
        "fecha_procesamiento": fecha, "zona_horaria": zona,
        "pdf_revisados": len(pdfs), "llamadas_api_intentadas": llamadas,
        "errores_api": errores_api, "analisis_reutilizados": cabecera["cache_hits"],
        "documentos_consultados_api": len(cabecera["huellas_consultadas"]),
        "llamadas_api_conjuntas": cabecera["llamadas_conjuntas"],
        "llamadas_con_memoria": cabecera["perfiles_aplicados"] + detalle["perfiles_aplicados"],
        "observaciones_memoria_actualizadas": cambios_memoria,
        "proveedores_con_memoria": proveedores_memoria,
        "llamadas_api_cabecera": cabecera["llamadas"] - cabecera["llamadas_conjuntas"],
        "llamadas_api_detalle": detalle["llamadas"],
        "detalles_desde_respuesta_conjunta": detalle["desde_conjunta"],
        "detalles_reutilizados": detalle["reutilizados"],
        "lineas_materiales": sum(len(f.get("lineas_materiales", [])) for f in filas),
        "lineas_por_revisar": sum(int(f.get("lineas_por_revisar") or 0) for f in filas),
        "estados_detalle": dict(Counter(f.get("estado_detalle") or "No aplica" for f in filas)),
        "reglas_documentales_locales": cabecera["reglas"], "bases_revalidadas_localmente": cabecera["bases_revalidadas"],
        "bases_conciliadas_aceptadas_desde_cache": cabecera["bases_aceptadas"],
        "bases_conciliadas": sum(f.get("validacion_importes") == "Cuadra (base conciliada)"
                                and f.get("estado") != "Duplicado contenido" for f in filas),
        "solo_local": solo_local,
        "pdf_visual": pdf_visual, "revisar_incompletos": revisar_incompletos,
        "reprocesar_pendientes": reprocesar_pendientes, "pdf_seleccionados_reintento": len(reintentar_huellas),
        "estados": dict(Counter(f["estado"] for f in filas)),
        "clasificaciones": dict(Counter(f["clasificacion"] for f in filas)),
        "estados_informe": dict(Counter(estado_documento_informe(f)[0] for f in unicos)),
        "clasificaciones_unicas": dict(Counter(f["clasificacion"] for f in unicos)),
        "modelo": modelo, **acumulado,
        "coste_estimado_usd": cabecera["ronda_ia"].coste_total(modelo,acumulado),
        "intentos_segundo_modelo": len(cabecera["ronda_ia"].costes),
        "avisos_segundo_modelo": cabecera["ronda_ia"].errores,
        "advertencia": "Tokens reportados en esta ejecución; una petición fallida puede haber generado consumo no reportado.",
    }
    if progreso is not None:
        progreso("analisis", resumen, True)
    if seleccion and anteriores and "sincronizacion_sharepoint" in resumen_previo_bu:
        resumen["sincronizacion_sharepoint"]=resumen_previo_bu["sincronizacion_sharepoint"]
    escribir_csv(salida / "registro_documentos.csv", filas)
    escribir_csv_materiales(salida, filas)
    excel = exportar_excel(salida, filas)
    print(f"Excel: {excel.name}")
    (salida / "consumo_api.json").write_text(json.dumps(resumen, indent=2, ensure_ascii=False), encoding="utf-8")
    # Guarda la extracción original para la revisión humana sin reprocesar PDF.
    db = preparar_cache(salida / "estado_documentos.sqlite3")
    try:
        guardar_ronda(db, filas_automaticas, resumen)
    finally:
        db.close()
    informe = generar_informe_html(salida, filas, resumen)
    print(f"Informe de procesamiento: {informe.name}")
    # Publica los registros estructurados en las tablas relacionales del proyecto.
    if os.getenv("BU_BUZON"):
        from app.importar_documentos_ia import importar
        importar(salida / "registro_documentos.csv", os.environ["BU_BUZON"], salida / "detalle_materiales.csv")
    print(json.dumps(resumen, indent=2, ensure_ascii=False))
    resumen["consultadas_bu"]=sorted(cabecera["huellas_consultadas"])
    resumen["solicitudes_completadas"]=fin
    return resumen


def main() -> None:
    """Interpreta parámetros; verifica credenciales sin imprimirlas y ejecuta una ronda."""
    parser = argparse.ArgumentParser(description="Clasifica facturas y albaranes PDF por su contenido.")
    parser.add_argument("--entrada", type=Path, default=Path("/entrada"))
    parser.add_argument("--salida", type=Path, default=Path("/salida"))
    parser.add_argument("--max-llamadas", type=int, default=11)
    parser.add_argument("--ocr-total", action="store_true", help="Fuerza OCR de todas las páginas; nueva clave de caché.")
    parser.add_argument("--solo-local", action="store_true",
                        help="No llama a OpenAI; con --pdf-visual revalida la caché visual localmente.")
    parser.add_argument("--pdf-visual", action="store_true",
                        help="Reanaliza solo pendientes y nuevos con el PDF completo en OpenAI; conserva clasificados.")
    parser.add_argument("--revisar-incompletos", action="store_true",
                        help="Reanaliza pendientes y revisables de versiones anteriores; conserva los completos.")
    parser.add_argument("--detalle-materiales", action="store_true",
                        help="Extrae cabecera y materiales juntos en una sola petición visual; reutiliza la caché.")
    args = parser.parse_args()
    if args.detalle_materiales and not args.pdf_visual:
        parser.error("--detalle-materiales requiere --pdf-visual")
    if args.revisar_incompletos and not args.pdf_visual:
        parser.error("--revisar-incompletos requiere --pdf-visual")
    clave = os.getenv("OPENAI_API_KEY", "").strip()
    modelo = os.getenv("OPENAI_MODEL", MODELO_PREDETERMINADO).strip()
    if not clave and not args.solo_local:
        parser.error("Falta OPENAI_API_KEY en la configuración privada.")
    if not 1 <= args.max_llamadas <= 100:
        parser.error("max-llamadas debe estar entre 1 y 100.")
    procesar(args.entrada, args.salida, modelo, clave, args.max_llamadas, args.ocr_total, args.solo_local, args.pdf_visual, args.revisar_incompletos, args.detalle_materiales)

# BU marca individual 1

# BU IA escalonada 1

# BU pendientes 3
