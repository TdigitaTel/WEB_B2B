"""Extracción y validación de líneas de materiales.

Contrasta referencias, descripción y cantidades contra las páginas del PDF.
Reutiliza la caché independiente del detalle y respeta el límite de API.
"""

from __future__ import annotations
from . import traza

from decimal import Decimal
from decimal import InvalidOperation
from pathlib import Path
import json
import os
import re
import subprocess

from .base_datos import ConexionDocumental, SQL_GUARDAR_ANALISIS
from .configuracion import VERSION_DETALLE
from .esquemas_ia import CAMPOS_MATERIAL
from .extraccion_ia import ErrorAPI, analizar_materiales_ia, coste_estimado, uso_api
from .identidad import compacto
from .lectura_pdf import leer_pdf, pagina_texto
from .integridad_materiales import VERSION_INTEGRIDAD, confirmar_integridad_local
from .pedidos import (version_pedidos,
                      pedidos_para_exit, validar_pedidos_cliente, identidad_destinatario_pedido,
                      separar_numero_adicional, asociar_pedidos_etoos)
from .validacion import PATRON_IMPORTE, etiqueta_presente
from .tiempos import fecha_proceso


def decimal_cantidad(valor: object) -> Decimal | None:
    """Interpreta una cantidad impresa con hasta seis decimales.

    La coma decimal es habitual en documentos españoles. Una única marca
    de punto con tres dígitos es ambigua (decimal o miles): no se resuelve
    suponiendo un formato. Acepta negativos para rectificativas.
    """
    s = re.sub(r"[\s\u00a0\u202f]", "", str(valor or "").strip())
    if not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)*", s):
        return None
    if "," in s and "." in s:
        sep = "," if s.rfind(",") > s.rfind(".") else "."
        miles = "." if sep == "," else ","
        if s.count(sep) != 1:
            return None
        entero, frac = s.split(sep)
        if not re.fullmatch(r"[+-]?\d{1,3}(?:" + re.escape(miles) + r"\d{3})+", entero):
            return None
        s = entero.replace(miles, "") + "." + frac
    elif "," in s:
        if s.count(",") != 1:
            return None
        s = s.replace(",", ".")
    elif "." in s:
        if s.count(".") != 1 or len(s.rsplit(".", 1)[1]) == 3:
            return None
    try:
        n = Decimal(s)
        if not n.is_finite() or abs(n) >= Decimal("1000000000000") or n != n.quantize(Decimal(".000001")):
            return None
        return n
    except InvalidOperation:
        return None


def cantidad_corrobora(valor: str, literal: str, pagina: str) -> str:
    """Acepta cantidad solo cuando propuesta, literal y texto local coinciden.

    No transforma porcentajes, fechas, referencias o subcadenas de cantidades
    mayores en cantidades validables. No redondea para forzar coincidencias.
    """
    if not re.fullmatch(r"[+-]?\d+(?:\.\d{1,6})?", valor or ""):
        return ""
    n = Decimal(valor)
    if decimal_cantidad(literal) != n or not n.is_finite():
        return ""
    if not any(decimal_cantidad(m.group()) == n for m in PATRON_IMPORTE.finditer(pagina)):
        return ""
    return format(n, "f")


def validar_materiales(datos: dict, texto: str, fila: dict | None = None) -> dict:
    """Contrasta las líneas propuestas con el texto de la página indicada.

    El modelo visual asocia las columnas de cada fila; el control local
    corrobora referencia/descripción, cantidad y unidad. Una coincidencia
    de página no prueba por sí sola la asociación espacial, por eso se
    conserva la línea y su evidencia para revisión. No agrupa materiales.
    """
    fila = fila or {}
    lineas = []
    for posicion, propuesta in enumerate(datos["lineas"], 1):
        linea = {c: str(propuesta.get(c) or "").strip() for c in CAMPOS_MATERIAL}
        pagina = pagina_texto(texto, linea["pagina"])
        notas = []
        ref, descripcion = linea["referencia_material"], linea["descripcion_material"]
        ref_ok = bool(ref and etiqueta_presente(ref, pagina))
        desc_ok = bool(descripcion and len(compacto(descripcion)) >= 3
                       and (etiqueta_presente(descripcion, pagina)
                            or compacto(descripcion) in compacto(pagina)))
        if not ref_ok and not desc_ok:
            notas.append("Material no corroborado en la página")
        elif ref and not ref_ok:
            notas.append("Referencia no corroborada")
        elif descripcion and not desc_ok:
            notas.append("Descripción no corroborada")
        candidata = linea["cantidad"]
        cantidad = cantidad_corrobora(candidata, linea["cantidad_original"], pagina) if pagina and (ref_ok or desc_ok) else ""
        if not cantidad:
            notas.append("Cantidad no corroborada")
        if linea["unidad"] and not etiqueta_presente(linea["unidad"], pagina):
            notas.append("Unidad no corroborada")
        if linea["referencia_albaran"] and not etiqueta_presente(linea["referencia_albaran"], pagina):
            notas.append("Referencia de albarán no corroborada")
        if linea["pedido_cliente_linea"] and not etiqueta_presente(linea["pedido_cliente_linea"], pagina):
            notas.append("Pedido asociado no corroborado")
        if datos.get("revision_ocr"):
            if "Descripción no corroborada" not in notas:
                notas.append("Descripción no corroborada")
            if "Cantidad no corroborada" not in notas:
                notas.append("Cantidad no corroborada")
        linea.update(posicion=posicion, cantidad=cantidad, cantidad_propuesta=candidata,
                     estado_linea="Revisar" if notas else "Corroborada", motivo_linea="; ".join(notas))
        lineas.append(linea)
    estado = ("Detalle sin líneas" if not lineas and datos["tabla_completa"] else
              "Detalle corroborado" if lineas and datos["tabla_completa"]
              and all(l["estado_linea"] == "Corroborada" for l in lineas) else "Revisar detalle")
    resultado = {"estado_detalle": estado, "lineas": lineas,
            "pedidos_cliente": validar_pedidos_cliente(datos.get("pedidos_cliente", []), texto,
                                                      fila.get("referencia_pedido", ""), fila.get("codigo_cliente", ""), fila),
            "motivo_detalle": str(datos["motivo"] or ""),
            "tabla_completa": datos["tabla_completa"],
            "version_validacion_pedidos": version_pedidos(fila)}
    asociar_pedidos_etoos(resultado["lineas"], resultado["pedidos_cliente"], fila)
    if resultado.get("tabla_completa") and resultado["lineas"] and all(l["estado_linea"] == "Corroborada" for l in resultado["lineas"]):
        resultado["estado_detalle"] = "Detalle corroborado"
    confirmar_integridad_local(resultado, texto)
    return resultado



def guardar_detalle_conjunto(db: ConexionDocumental, huella: str, modelo: str,
                             datos: dict, texto: str, fila: dict, reemplazar=False) -> bool:
    """Valida las líneas de la respuesta conjunta y las guarda junto a la cabecera.

    Conserva el análisis de detalle anterior, si existe. El consumo pertenece
    a la petición conjunta y se registra solamente en la cabecera. La transacción
    se confirma desde el módulo de cabeceras una vez guardadas las dos secciones.
    """
    clave_cache = (huella, modelo, VERSION_DETALLE)
    guardado = db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?",
                          clave_cache).fetchone()
    if guardado and not reemplazar:
        return False
    from .dquarzo import leer as leer_dq
    from .detalle_jgs import leer as leer_jgs
    resultado = leer_jgs(texto,fila,datos) or leer_dq(texto,fila) or validar_materiales(datos, texto, fila)
    if guardado:
        from .reintentos import conservar_cache, calidad_detalle
        # Las claves de edición dependen de la extracción original. No
        # sustituir una tabla que una persona ya haya modificado.
        manual = db.execute("SELECT 1 FROM revisiones_manuales WHERE sha256=? AND (linea<>'' OR campo='tabla_completa_detalle') LIMIT 1",
                            (huella,)).fetchone()
        if manual:
            from .marcas_reproceso import marcas
            if huella in marcas(db):
                from .revisiones import clave_linea
                previo=json.loads(guardado[0])
                antes=[clave_linea(l) for l in previo.get("lineas",[])]
                nuevas=[clave_linea(l) for l in resultado.get("lineas",[])]
                # Solo se cambia la base de las ediciones si su identidad sigue intacta.
                if antes and antes==nuevas:
                    manual=False
        anterior = json.loads(guardado[0])
        recuperacion_vacia = datos.get("revision_ocr") and not anterior.get("lineas")
        if manual or (not recuperacion_vacia and calidad_detalle(resultado) < calidad_detalle(anterior)):
            return False
        conservar_cache(db, clave_cache)
    db.execute(SQL_GUARDAR_ANALISIS,
               (*clave_cache, json.dumps(resultado, ensure_ascii=False), json.dumps(uso_api({}))))
    return True

def procesar_materiales(filas: list[dict], entrada: Path, db: ConexionDocumental,
                        modelo: str, clave: str, max_restante: int,
                        solicitar: bool, solo_local: bool, api_detenida: bool,
                        ocr_total: bool, huellas_consultadas: set[str] | None = None,
                        detalles_conjuntos: set[str] | None = None, progreso=None, memoria=False,
                        huellas_excluidas=None) -> dict:
    """Carga las líneas ya analizadas y solicita solo detalles que falten.

    Se ejecuta después de todas las cabeceras, con el presupuesto restante de
    llamadas de esa ejecución. Aprovecha el detalle de la respuesta conjunta.
    Solo solicita materiales cuando falta un detalle histórico y no hubo
    una petición para ese PDF en la ronda. No repite cabeceras ni duplicados.
    Conserva resultados en la caché independiente y registra los tokens.
    Un fallo de detalle no invalida una cabecera correctamente clasificada.
    """
    llamadas = errores = reutilizados = desde_conjunta = 0
    huellas_consultadas = huellas_consultadas if huellas_consultadas is not None else set()
    detalles_conjuntos = detalles_conjuntos or set()
    total_uso = uso_api({})
    perfiles_aplicados = 0
    recorridos = lineas = 0

    def notificar():
        if progreso is not None:
            progreso({"apariciones_revisadas": recorridos, "lineas": lineas,
                      "llamadas": llamadas, "errores_api": errores,
                      "reutilizados": reutilizados, "desde_conjunta": desde_conjunta, **total_uso})

    solo_factura = os.getenv("BU_SOLO_FACTURA", "").strip().upper()
    for fila in filas:
        notificar()
        recorridos += 1
        traza.evento("materiales","Evaluar detalle",objeto=str(fila.get("sha256"))[:12],actual=recorridos,total=len(filas))
        if solo_factura and str(fila.get("numero_documento") or "").strip().upper() != solo_factura:
            continue
        if fila.get("estado") == "Duplicado contenido":
            fila["estado_detalle"] = "Duplicado; consultar original"
            fila["fecha_procesamiento"] = fecha_proceso()[0]
            continue
        if fila.get("sha256") in (huellas_excluidas or set()):
            # Se conserva íntegra la extracción anterior, incluida su fecha.
            # El resultado efectivo se reclasifica después de esta etapa.
            continue
        if fila.get("clasificacion") not in ("factura_proveedor", "factura_propia", "albaran_proveedor", "albaran_propio"):
            fila["estado_detalle"] = "No aplica"
            # Un documento sin clasificar puede contener una referencia
            # de compra útil. Se lee localmente sin solicitar otra IA.
            if identidad_destinatario_pedido(fila):
                try:
                    texto, _ = leer_pdf(entrada / fila["archivo_original"], ocr_total=ocr_total)
                    pedidos_para_exit(fila, validar_pedidos_cliente([], texto,
                        fila.get("referencia_pedido", ""), fila.get("codigo_cliente", ""), fila))
                except (ValueError, OSError, subprocess.SubprocessError):
                    fila["estado_pedidos_bermudez"] = "Pedido no comprobado (lectura local fallida)"
            fila["fecha_procesamiento"] = fecha_proceso()[0]
            continue
        clave_cache = (fila["sha256"], modelo, VERSION_DETALLE)
        guardado = db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?", clave_cache).fetchone()
        from .dquarzo import leer as leer_dq
        if str(fila.get("emisor_nif") or "").upper().removeprefix("ES")=="B73974354" and (not guardado or not json.loads(guardado[0]).get("lineas")):
            try:
                cuerpo,_=leer_pdf(entrada / fila["archivo_original"],ocr_total=ocr_total)
                dq=leer_dq(cuerpo,fila)
                if dq and guardar_detalle_conjunto(db,fila["sha256"],modelo,dq,cuerpo,fila,reemplazar=True):
                    db.commit()
                    guardado=db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?",clave_cache).fetchone()
            except (ValueError,OSError,subprocess.SubprocessError) as error:
                traza.error(error)
        from .detalle_registro_honorarios import es_registro, leer as leer_honorarios
        tiene_revision_detalle = db.execute("SELECT 1 FROM revisiones_manuales WHERE sha256=? AND (linea<>'' OR campo='tabla_completa_detalle') LIMIT 1", (fila["sha256"],)).fetchone() if es_registro(fila) else None
        if es_registro(fila) and not tiene_revision_detalle and (not guardado or not json.loads(guardado[0]).get("lineas")):
            try:
                cuerpo, _ = leer_pdf(entrada / fila["archivo_original"], ocr_total=ocr_total)
                local = leer_honorarios(cuerpo, fila)
                if local and guardar_detalle_conjunto(db, fila["sha256"], modelo, local, cuerpo, fila, reemplazar=True):
                    db.commit()
                    guardado = db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?", clave_cache).fetchone()
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                traza.error(error)
        from .wilo import es_wilo, detalle_wilo
        # Recuperación local de ARIAS NADELA: las líneas aparecen agrupadas
        # bajo cabeceras independientes de albarán y número de pedido BU.
        # Solo sustituye una caché vacía y nunca pisa revisiones manuales.
        from .arias_nadela import es_arias_nadela, detalle_arias_nadela
        if (str(fila.get("destinatario_nif") or "").replace(" ", "").upper() == "B15794092"
                and (not guardado or not json.loads(guardado[0]).get("lineas"))):
            try:
                cuerpo, _ = leer_pdf(entrada / fila["archivo_original"], ocr_total=ocr_total)
                local = detalle_arias_nadela(cuerpo, fila)
                if local and guardar_detalle_conjunto(db, fila["sha256"], modelo, local, cuerpo, fila, reemplazar=True):
                    db.commit()
                    guardado = db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?", clave_cache).fetchone()
                    traza.evento("detalle", "Detalle ARIAS NADELA recuperado localmente", lineas=len(local["lineas"]))
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                traza.error(error)
        if es_wilo(fila) and (not guardado or not json.loads(guardado[0]).get("lineas")):
            try:
                cuerpo, _ = leer_pdf(entrada / fila["archivo_original"], ocr_total=ocr_total)
                local = detalle_wilo(cuerpo,fila)
                if local and guardar_detalle_conjunto(db,fila["sha256"],modelo,local,cuerpo,fila,reemplazar=True):
                    db.commit()
                    guardado=db.execute("SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?",clave_cache).fetchone()
                    traza.evento("detalle","Detalle Wilo recuperado y conciliado localmente",lineas=len(local["lineas"]))
            except (ValueError,OSError,subprocess.SubprocessError) as error:
                traza.error(error)
        resultado = None
        pedido_lectura_fallida = False
        uso = uso_api({})
        if guardado:
            resultado = json.loads(guardado[0])
            if fila["sha256"] in detalles_conjuntos:
                desde_conjunta += 1
            else:
                reutilizados += 1
            # Revalidar una sola vez la evidencia de pedido de la caché
            # anterior. No repetir el análisis de materiales con OpenAI.
            revisar_pedidos = (fila.get("clasificacion") in ("factura_proveedor", "albaran_proveedor")
                               and resultado.get("version_validacion_pedidos") != version_pedidos(fila))
            revisar_integridad = (resultado.get("tabla_completa") is not True
                                  and resultado.get("version_integridad") != VERSION_INTEGRIDAD
                                  and bool(resultado.get("lineas")))
            if revisar_pedidos or revisar_integridad:
                try:
                    pdf = entrada / fila["archivo_original"]
                    texto, _ = leer_pdf(pdf, ocr_total=ocr_total)
                    if revisar_pedidos:
                        resultado["pedidos_cliente"] = validar_pedidos_cliente(
                            resultado.get("pedidos_cliente", []), texto,
                            fila.get("referencia_pedido", ""), fila.get("codigo_cliente", ""), fila
                        )
                        resultado["version_validacion_pedidos"] = version_pedidos(fila)
                        asociar_pedidos_etoos(resultado["lineas"], resultado["pedidos_cliente"], fila)
                        if resultado.get("tabla_completa") and resultado["lineas"] and all(l["estado_linea"] == "Corroborada" for l in resultado["lineas"]):
                            resultado["estado_detalle"] = "Detalle corroborado"
                    if revisar_integridad:
                        confirmar_integridad_local(resultado, texto)
                    db.execute("UPDATE analisis SET resultado=? WHERE sha256=? AND modelo=? AND version=?",
                               (json.dumps(resultado, ensure_ascii=False), *clave_cache))
                    db.commit()
                except (ValueError, OSError, subprocess.SubprocessError):
                    # No trasladar un pedido histórico dudoso; no borrar
                    # pedidos corroborados cuando solo se comprobaba la tabla.
                    if revisar_pedidos:
                        resultado["pedidos_cliente"] = []
                        pedido_lectura_fallida = True
        elif solo_local or not solicitar:
            fila["estado_detalle"] = "Detalle no analizado"
        elif fila["sha256"] in huellas_consultadas:
            # Una petición ya intentada para este contenido nunca se repite
            # en la segunda etapa, aunque su respuesta haya fallado.
            fila["estado_detalle"] = "Detalle pendiente: consulta ya intentada"
        elif api_detenida or llamadas >= max_restante:
            fila["estado_detalle"] = "Detalle pendiente: límite o API detenida"
        else:
            try:
                pdf = entrada / fila["archivo_original"]
                texto, _ = leer_pdf(pdf, ocr_total=ocr_total)
                llamadas += 1
                huellas_consultadas.add(fila["sha256"])
                from .memoria_proveedores import contexto_para_pdf, registrar_uso
                contexto = contexto_para_pdf(db, texto, fila["sha256"]) if memoria else None
                if contexto:
                    registrar_uso(db, fila["sha256"], modelo, "detalle", contexto)
                    perfiles_aplicados += 1
                datos, uso = analizar_materiales_ia(pdf, modelo, clave, **({"contexto": contexto} if contexto else {}))
                resultado = validar_materiales(datos, texto, fila)
                db.execute(SQL_GUARDAR_ANALISIS,
                           (*clave_cache, json.dumps(resultado, ensure_ascii=False), json.dumps(uso)))
                db.commit()
            except ErrorAPI as error:
                traza.error(error)
                errores += 1
                uso = error.uso
                api_detenida = api_detenida or error.detener
                fila["estado_detalle"] = "Error al extraer detalle"
                fila["motivo_detalle"] = str(error)
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                traza.error(error)
                fila["estado_detalle"] = "Error de lectura de detalle"
                fila["motivo_detalle"] = type(error).__name__
        if resultado:
            lineas += len(resultado["lineas"])
            fila["estado_detalle"] = resultado["estado_detalle"]
            fila["lineas_materiales"] = resultado["lineas"]
            fila["cantidad_lineas"] = len(resultado["lineas"])
            fila["lineas_por_revisar"] = sum(l["estado_linea"] != "Corroborada" for l in resultado["lineas"])
            fila["motivo_detalle"] = resultado["motivo_detalle"]
            fila["origen_integridad_detalle"] = resultado.get("origen_integridad_detalle", "")
            fila["tabla_completa_detalle"] = resultado.get("tabla_completa", resultado["estado_detalle"] == "Detalle corroborado")
        pedidos_confirmables = resultado.get("pedidos_cliente", []) if resultado else []
        # Un detalle aún no analizado no implica que falte el pedido:
        # consultar el texto local, sin gastar llamadas en materiales.
        if resultado is None and fila.get("clasificacion") in ("factura_proveedor", "albaran_proveedor"):
            try:
                texto, _ = leer_pdf(entrada / fila["archivo_original"], ocr_total=ocr_total)
                pedidos_confirmables = validar_pedidos_cliente([], texto, fila.get("referencia_pedido", ""),
                                                               fila.get("codigo_cliente", ""), fila)
            except (ValueError, OSError, subprocess.SubprocessError):
                pedidos_confirmables = []
                pedido_lectura_fallida = True
        pedidos_para_exit(fila, pedidos_confirmables)
        if pedido_lectura_fallida and not fila.get("pedido_bermudez_impreso"):
            fila["estado_pedidos_bermudez"] = "Pedido no comprobado (lectura local fallida)"
        # Cada línea conserva su pedido aunque la cabecera tenga otro o ninguno.
        if fila.get("clasificacion") in ("factura_proveedor", "albaran_proveedor"):
            codigo_cliente = compacto(str(fila.get("codigo_cliente") or ""))
            for linea in fila.get("lineas_materiales", []):
                linea["pedido_cliente_linea"] = separar_numero_adicional(linea.get("pedido_cliente_linea") or "")
                if codigo_cliente and compacto(linea.get("pedido_cliente_linea") or "") == codigo_cliente:
                    linea["pedido_cliente_linea"] = ""
        for k, valor in uso.items():
            total_uso[k] += valor
            fila[k] = int(fila.get(k) or 0) + valor
        fila["coste_estimado_usd"] = coste_estimado(modelo, {k: int(fila.get(k) or 0) for k in uso})
        if fila.get("sha256") in huellas_consultadas and fila.get("estado")!="Duplicado contenido" and "coste_ronda_bu" in fila:
            fila["coste_estimado_usd"]=fila["coste_ronda_bu"]
        fila["fecha_procesamiento"] = fecha_proceso()[0]
        if solicitar:
            traza.evento("detalle","Detalle procesado",lineas=fila.get("cantidad_lineas",0),estado=fila["estado_detalle"])
            print(f"Detalle {fila.get('numero_documento') or fila['archivo_original']}: {fila.get('cantidad_lineas', 0)} líneas | {fila['estado_detalle']}")
    notificar()
    return {"llamadas": llamadas, "errores": errores, "reutilizados": reutilizados,
            "desde_conjunta": desde_conjunta, "uso": total_uso, "perfiles_aplicados": perfiles_aplicados}

# BU DQ perfil 1

# BU referencias por linea v1

# BU marca individual 1

# BU IA escalonada 1
