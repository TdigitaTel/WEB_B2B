"""Procesamiento de cabeceras, clasificación y archivo de PDF.

Esta etapa toma los PDF locales y obtiene una fila por archivo. Consulta
primero las cachés, luego aplica las reglas locales o la extracción IA según
el modo. Entrega los datos de cabecera y el presupuesto utilizado a la etapa
de materiales. No genera informes, no descarga correo ni modifica originales.
"""

from __future__ import annotations
from . import traza

import json
import subprocess
from copy import deepcopy
from pathlib import Path

from .albaranes import completar_albaran_valorado
from .almacenamiento import archivar, sha256
from .base_datos import ConexionDocumental, SQL_GUARDAR_ANALISIS
from .configuracion import VERSION_PROMPT, VERSION_REGLAS, VERSION_VISUAL, VERSION_VISUAL_ANTERIOR, VERSION_DETALLE
from .exportar_csv import fila_vacia
from .extraccion_ia import ErrorAPI, analizar_con_ia, analizar_documento_completo, coste_estimado, uso_api
from .materiales import guardar_detalle_conjunto
from .memoria_proveedores import contexto_para_pdf, registrar_uso, guardar_observacion
from .pedidos import pedidos_para_exit
from .reintentos import conservar_cache, calidad_cabecera
from .identidad import normalizar_nombre_empresa
from .fecha_documento_local import recuperar_fecha_emision
from .lectura_pdf import leer_pdf
from .reglas_locales import aplicar_reglas_documentales
from .proveedores_documentales import revalidar_proveedor
from .validacion import (
    aceptar_base_conciliada_previa,
    candidato_base_pendiente,
    extraer_resultado_visual,
    reconciliar_base_visual,
    validar_y_clasificar,
)


def procesar_cabeceras(pdfs: list[Path], entrada: Path, salida: Path,
                      db: ConexionDocumental, modelo: str, clave: str,
                      max_llamadas: int, ocr_total: bool, solo_local: bool,
                      pdf_visual: bool, revisar_incompletos: bool,
                      detalle_materiales: bool = False, progreso=None, memoria=False, reintentar_huellas=None,
                      excluidos=None) -> tuple[list[dict], dict]:
    """Clasifica y archiva los PDF, recuperando análisis ya existentes.

    Cada fila contiene la identidad, el documento, sus importes, estado
    y ruta de la copia local. Un análisis por huella y versión evita volver
    a consumir API por una factura que ya se procesó. Devuelve también
    los contadores de llamadas, revisiones y tokens para el informe final.
    """
    copias = {sha256(p): p for p in salida.rglob("*.pdf") if p.is_file() and not p.is_symlink()}
    from .doble_ia import Ronda, sumar
    ronda_ia=Ronda()
    filas, vistos = [], {}
    llamadas = errores_api = cache_hits = reglas = bases_revalidadas = bases_aceptadas = 0
    api_detenida = False
    llamadas_conjuntas = 0
    perfiles_aplicados = 0
    huellas_consultadas, detalles_conjuntos = set(), set()
    acumulado = uso_api({})
    for pos,archivo in enumerate(pdfs,1):
        huella = sha256(archivo)
        traza.evento("cabecera","Examinar aparición",objeto=huella[:12],actual=pos,total=len(pdfs))
        fila = fila_vacia()
        fila.update(archivo_original=str(archivo.relative_to(entrada)), sha256=huella, modelo=modelo)
        uso = uso_api({})
        if huella in vistos:
            anterior = vistos[huella]
            fila.update({k: v for k, v in anterior.items() if k != "archivo_original"})
            fila.update(estado="Duplicado contenido", origen_analisis="Duplicado en esta ronda")
        elif huella in (excluidos or {}):
            # No se modifica la extracción automática ni se consulta la IA.
            if excluidos[huella]:
                fila.update(deepcopy(excluidos[huella]))
            else:
                fila.update(clasificacion="pendiente", estado="Pendiente", motivo="Sin extracción previa")
            fila.update(archivo_original=str(archivo.relative_to(entrada)), sha256=huella)
            try:
                destino = archivar(salida, archivo, dict(fila, clasificacion="otro", estado="Clasificado"), huella, copias)
                fila["ruta_destino"] = str(destino.relative_to(salida))
            except (ValueError, OSError):
                fila.update(ruta_destino="", estado="Pendiente", motivo="Error de archivo local; original intacto")
            vistos[huella] = dict(fila)
            cache_hits += 1
            print(f"{archivo.name}: resultado anterior pendiente de revisión; sin nueva extracción.")
        else:
            texto = None
            clave_cache = (huella, modelo, VERSION_PROMPT + ("-ocr" if ocr_total else ""))
            clave_regla = (huella, modelo, VERSION_REGLAS + ("-ocr" if ocr_total else ""))
            guardado = db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?", clave_cache).fetchone()
            guardado_regla = db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?", clave_regla).fetchone()
            anterior = json.loads(guardado[0]) if guardado else None
            if pdf_visual:
                # La versión nueva conserva las extracciones buenas. El modo
                # de revisión repite una sola vez los pendientes y revisables
                # de versiones anteriores. Un resultado v2 nunca se repite
                # automáticamente, ni siquiera si sigue pendiente.
                clave_visual = (huella, modelo, VERSION_VISUAL)
                visual_guardado = db.execute(
                    "SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?",
                    clave_visual).fetchone()
                antiguo_visual = db.execute(
                    "SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?",
                    (huella, modelo, VERSION_VISUAL_ANTERIOR)).fetchone()
                previo_visual = json.loads(antiguo_visual[0]) if antiguo_visual else None
                previo = previo_visual or anterior
                reutilizar = bool(previo and (
                    previo.get("estado") == "Clasificado"
                    or (not revisar_incompletos and
                        (previo_visual or previo.get("estado") != "Pendiente"))))
                visual_previo = json.loads(visual_guardado[0]) if visual_guardado else previo
                reintento = (huella in (reintentar_huellas or set()) and not solo_local
                             and not api_detenida and llamadas < max_llamadas)
                if visual_guardado and not reintento:
                    visual = json.loads(visual_guardado[0])
                    origen = "Cache visual"
                    if candidato_base_pendiente(visual) is not None:
                        try:
                            texto, _ = leer_pdf(archivo, ocr_total=ocr_total)
                            mejorado = reconciliar_base_visual(visual, texto)
                            if mejorado is not visual:
                                visual = mejorado
                                bases_revalidadas += 1
                                origen = "Cache visual + validación local"
                                # Mantiene los contadores de uso originales.
                                db.execute("UPDATE analisis SET resultado=? WHERE sha256=? AND modelo=? AND version=?",
                                           (json.dumps(visual, ensure_ascii=False), *clave_visual))
                                db.commit()
                        except (ValueError, OSError, subprocess.SubprocessError):
                            # Un error de lectura/OCR no pierde el análisis que ya existe.
                            pass
                    aceptado = aceptar_base_conciliada_previa(visual)
                    if aceptado is not visual:
                        visual = aceptado
                        bases_aceptadas += 1
                        origen = "Cache visual + política de conciliación"
                        db.execute("UPDATE analisis SET resultado=? WHERE sha256=? AND modelo=? AND version=?",
                                   (json.dumps(visual, ensure_ascii=False), *clave_visual))
                        db.commit()
                    fila.update(visual, origen_analisis=origen)
                    cache_hits += 1
                elif (reutilizar and not reintento) or (solo_local and previo):
                    fila.update(previo, origen_analisis="Cache visual anterior" if previo_visual else "Cache local anterior")
                    cache_hits += 1
                elif solo_local:
                    fila.update(clasificacion="pendiente", estado="Pendiente",
                                motivo="Sin análisis visual previo; modo sin conexión",
                                origen_analisis="Sin llamada API")
                else:
                    try:
                        if api_detenida:
                            raise ValueError("API detenida tras error de autorización, cuota o configuración")
                        if llamadas >= max_llamadas:
                            raise ValueError("Límite de llamadas de esta ejecución")
                        texto, metodo = leer_pdf(archivo, ocr_total=ocr_total)
                        fila["metodo_lectura"] = metodo
                        contexto = contexto_para_pdf(db, texto, huella) if memoria else None
                        extras = {"contexto": contexto} if contexto else {}
                        if contexto:
                            registrar_uso(db, huella, modelo, "completo" if detalle_materiales else "cabecera", contexto)
                            perfiles_aplicados += 1
                        llamadas += 1
                        huellas_consultadas.add(huella)
                        if detalle_materiales:
                            llamadas_conjuntas += 1
                            datos, detalle, uso, elegido, intentos = ronda_ia.ejecutar(
                                analizar_documento_completo,archivo,modelo,clave,extras,texto,huella,max_llamadas-llamadas,reproceso=reintento)
                            llamadas += len(intentos)-1
                            llamadas_conjuntas += len(intentos)-1
                            fila.update(ia_reproceso_bu=reintento,modelo=elegido,intentos_ia=intentos,coste_ronda_bu=sumar([i["usd"] for i in intentos]))
                        else:
                            datos, uso = analizar_con_ia(texto, modelo, clave, pdf=archivo, **extras)
                        from .detalle_jgs import por_filas
                        texto = por_filas(archivo,texto,datos)
                        resultado = extraer_resultado_visual(datos, texto)
                        from .productos_qp import corregir
                        corregir(resultado,texto)
                        from .partes_bu import resolver
                        resultado=resolver(resultado,datos,texto,visual_previo)
                        resultado["metodo_lectura"] = metodo + " + PDF visual"
                        if reintento and visual_previo and calidad_cabecera(resultado) < calidad_cabecera(visual_previo):
                            # Un reintento no debe perder una identificación ya confirmada.
                            resultado = visual_previo
                            print(f"{archivo.name}: se conserva la cabecera anterior; el reintento es menos completo.")
                        if reintento:
                            conservar_cache(db, clave_visual)
                        if detalle_materiales:
                            if guardar_detalle_conjunto(db, huella, modelo, detalle, texto, resultado, reemplazar=reintento):
                                detalles_conjuntos.add(huella)
                        fila.update(resultado, origen_analisis="OpenAI PDF completo" if detalle_materiales
                                    else "OpenAI PDF visual")
                        db.execute(SQL_GUARDAR_ANALISIS,
                                   (*clave_visual, json.dumps(resultado, ensure_ascii=False), json.dumps(uso)))
                        db.commit()
                        if memoria:
                            # Aprender inmediatamente lo validado para el siguiente
                            # PDF de la misma ejecución. El cierre de ronda
                            # vuelve a aplicar las correcciones humanas.
                            registro = dict(resultado, sha256=huella)
                            if detalle_materiales:
                                guardado_detalle = db.execute(
                                    "SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?",
                                    (huella, modelo, VERSION_DETALLE)).fetchone()
                                if guardado_detalle:
                                    d = json.loads(guardado_detalle[0])
                                    registro["lineas_materiales"] = d.get("lineas", [])
                                    pedidos_para_exit(registro, d.get("pedidos_cliente", []))
                            from .revisiones import aplicar_revisiones
                            guardar_observacion(db, aplicar_revisiones(db, [registro])[0], texto)
                    except ErrorAPI as error:
                        traza.error(error)
                        uso = error.uso
                        errores_api += 1
                        if error.detener:
                            api_detenida = True
                        fila.update(visual_previo or {}, origen_analisis="Error API visual")
                        fila["estado"] = fila.get("estado") or "Pendiente"
                        fila["motivo"] = ((fila.get("motivo") or "") + "; Revisión no completada: " + str(error)).strip("; ")
                        fila["clasificacion"] = fila.get("clasificacion") or "pendiente"
                    except (ValueError, OSError, subprocess.SubprocessError) as error:
                        traza.error(error)
                        motivo = str(error) if isinstance(error, ValueError) else type(error).__name__
                        fila.update(visual_previo or {}, origen_analisis="Sin análisis visual")
                        fila["estado"] = fila.get("estado") or "Pendiente"
                        fila["motivo"] = ((fila.get("motivo") or "") + "; Revisión no completada: " + motivo).strip("; ")
                        fila["clasificacion"] = fila.get("clasificacion") or "pendiente"
            else:
                local = json.loads(guardado_regla[0]) if guardado_regla else None
                texto = metodo = None

                if local is None:
                    # No vuelve a consumir OpenAI para aplicar las reglas nuevas.
                    # Intenta enriquecer propios y pendientes, incluso si ya
                    # existía un análisis completo de OpenAI en la caché.
                    necesita_regla = (not anterior or anterior.get("estado") == "Pendiente"
                                      or anterior.get("clasificacion") in ("factura_propia", "albaran_propio"))
                    if necesita_regla:
                        try:
                            texto, metodo = leer_pdf(archivo, ocr_total=ocr_total)
                            local = aplicar_reglas_documentales(texto, anterior)
                            if local:
                                local["metodo_lectura"] = metodo
                        except (ValueError, OSError, subprocess.SubprocessError) as error:
                            traza.error(error)
                            fila["motivo"] = str(error) if isinstance(error, ValueError) else type(error).__name__

                # Una regla válida prevalece sobre un resultado previo ambiguo.
                # Si el documento quedó sin número y existe un análisis anterior,
                # conserva lo identificado sin gastar nuevos tokens.
                if local and (local.get("estado") != "Pendiente" or anterior or solo_local):
                    fila.update(local, origen_analisis="Regla documental local", modelo="local")
                    reglas += 1
                    if local.get("estado") != "Pendiente":
                        db.execute(SQL_GUARDAR_ANALISIS,
                                   (*clave_regla, json.dumps(local, ensure_ascii=False), json.dumps(uso)))
                        db.commit()
                elif anterior:
                    fila.update(anterior, origen_analisis="Cache local")
                    cache_hits += 1
                elif solo_local:
                    fila.update(clasificacion="pendiente", estado="Pendiente",
                                motivo=fila.get("motivo") or "Sin regla local ni análisis previo",
                                origen_analisis="Sin llamada API")
                else:
                    try:
                        if api_detenida:
                            raise ValueError("API detenida tras error de autorización, cuota o configuración")
                        if llamadas >= max_llamadas:
                            raise ValueError("Límite de llamadas de esta ejecución")
                        if texto is None:
                            texto, metodo = leer_pdf(archivo, ocr_total=ocr_total)
                        fila["metodo_lectura"] = metodo
                        llamadas += 1
                        huellas_consultadas.add(huella)
                        contexto = contexto_para_pdf(db, texto, huella) if memoria else None
                        extras = {"contexto": contexto} if contexto else {}
                        if contexto:
                            registrar_uso(db, huella, modelo, "cabecera_texto", contexto)
                            perfiles_aplicados += 1
                        datos, uso = analizar_con_ia(texto, modelo, clave, **extras)
                        resultado = validar_y_clasificar(datos, texto)
                        resultado["metodo_lectura"] = metodo
                        db.execute(SQL_GUARDAR_ANALISIS,
                                   (*clave_cache, json.dumps(resultado, ensure_ascii=False), json.dumps(uso)))
                        # Reaplica el patrón con los campos que GPT consiguió
                        # validar, conservando el rol explícito de cada NIF.
                        local_mejorado = aplicar_reglas_documentales(texto, resultado)
                        if local_mejorado:
                            local_mejorado["metodo_lectura"] = metodo
                            fila.update(local_mejorado, origen_analisis="Regla local + OpenAI")
                            reglas += 1
                            if local_mejorado.get("estado") != "Pendiente":
                                db.execute(SQL_GUARDAR_ANALISIS,
                                           (*clave_regla, json.dumps(local_mejorado, ensure_ascii=False), json.dumps(uso)))
                        else:
                            fila.update(resultado, origen_analisis="OpenAI")
                        db.commit()
                        if memoria:
                            from .revisiones import aplicar_revisiones
                            guardar_observacion(db, aplicar_revisiones(db, [dict(resultado, sha256=huella)])[0], texto)
                    except ErrorAPI as error:
                        traza.error(error)
                        uso = error.uso
                        errores_api += 1
                        if error.detener:
                            api_detenida = True
                        if local:
                            fila.update(local)
                        fila.update(estado="Pendiente", motivo=((fila.get("motivo") or "")+"; "+str(error)).strip("; "),
                                    origen_analisis="Error API")
                        fila["clasificacion"] = fila.get("clasificacion") or "pendiente"
                    except (ValueError, OSError, subprocess.SubprocessError) as error:
                        traza.error(error)
                        motivo = str(error) if isinstance(error, ValueError) else type(error).__name__
                        if local:
                            fila.update(local)
                        fila.update(estado="Pendiente", motivo=motivo, origen_analisis="Sin análisis")
                        fila["clasificacion"] = fila.get("clasificacion") or "pendiente"
            # Las plantillas confirmadas se aplican también en el flujo
            # PDF visual/SharePoint, incluida la caché sin nueva IA.
            if revalidar_proveedor(fila, archivo, db, modelo, leer_pdf, ocr_total):
                reglas += 1
            if fila.get("clasificacion") == "factura_propia":
                from .reglas_locales import albaranes_exit
                try:
                    clave_alb = (huella, modelo, "exit-albaranes-v1" + ("-ocr" if ocr_total else ""))
                    previo_alb = db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?", clave_alb).fetchone()
                    if previo_alb:
                        refs = json.loads(previo_alb[0])["refs"]
                    else:
                        cuerpo = texto if texto is not None else leer_pdf(archivo, ocr_total=ocr_total)[0]
                        refs = albaranes_exit(cuerpo)
                        db.execute(SQL_GUARDAR_ANALISIS, (*clave_alb, json.dumps({"refs":refs}), "{}"))
                        db.commit()
                    if refs:
                        previas = [r.strip() for r in str(fila.get("numeros_albaran") or "").split("|") if r.strip()]
                        from .identidad import compacto
                        fila["numeros_albaran"] = " | ".join(refs + [r for r in previas
                            if compacto(r) not in {compacto(x) for x in refs}])
                except (ValueError, OSError, subprocess.SubprocessError) as error:
                    traza.error(error)
            # Las facturas ya identificadas con fecha pendiente se revalidan
            # con el texto local, incluso si vienen de la caché histórica.
            if (fila.get("clasificacion") == "factura_proveedor" and fila.get("numero_documento")
                    and not fila.get("fecha_documento") and fila.get("emisor_nif")):
                try:
                    texto_fecha, _ = leer_pdf(archivo, ocr_total=ocr_total)
                    if recuperar_fecha_emision(fila, texto_fecha):
                        print(f"{archivo.name}: fecha de emisión recuperada localmente.")
                except (ValueError, OSError, subprocess.SubprocessError):
                    pass
            completar_albaran_valorado(fila, archivo, db, modelo, ocr_total)
            normalizar_nombre_empresa(fila)
            from .catalogo_proveedores import corregir_roles_nombre
            corregir_roles_nombre(fila)
            try:
                destino = archivar(salida, archivo, fila, huella, copias)
                fila["ruta_destino"] = str(destino.relative_to(salida))
            except (ValueError, OSError):
                fila.update(estado="Pendiente", motivo="Error de archivo local; original intacto")
            vistos[huella] = dict(fila)
        for k, cantidad in uso.items():
            acumulado[k] += cantidad
            fila[k] = cantidad
        fila["coste_estimado_usd"] = fila.get("coste_ronda_bu",coste_estimado(modelo, uso)) if huella in huellas_consultadas and fila.get("estado")!="Duplicado contenido" else coste_estimado(modelo,uso)
        filas.append(fila)
        if progreso is not None:
            progreso({"apariciones_revisadas": len(filas), "pdf_unicos": len(vistos),
                      "llamadas": llamadas, "llamadas_conjuntas": llamadas_conjuntas,
                      "errores_api": errores_api, "cache_hits": cache_hits, **acumulado})
        traza.evento("clasificacion","Cabecera procesada",estado=fila["estado"],origen=fila["origen_analisis"])
        print(f"[{pos}/{len(pdfs)}] {archivo.name} -> {fila['clasificacion']} | {fila['estado']} | {fila['origen_analisis']}")
    resumen = {
        "llamadas": llamadas,
        "perfiles_aplicados": perfiles_aplicados,
        "llamadas_conjuntas": llamadas_conjuntas,
        "huellas_consultadas": huellas_consultadas,
        "detalles_conjuntos": detalles_conjuntos,
        "errores_api": errores_api,
        "cache_hits": cache_hits,
        "reglas": reglas,
        "bases_revalidadas": bases_revalidadas,
        "bases_aceptadas": bases_aceptadas,
        "api_detenida": api_detenida,
        "uso": acumulado, "ronda_ia": ronda_ia,
    }
    return filas, resumen

# BU IA escalonada 1

# BU corroborar 1
