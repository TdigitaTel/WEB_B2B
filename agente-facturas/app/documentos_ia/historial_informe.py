"""Vista HTML de la auditoría de ejecuciones, sin cargar los PDF ni sus datos.

Una tarjeta desplegable representa una ejecución. Los números no disponibles
se muestran como guion, no como cero; las rondas históricas son parciales.
"""
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from html import escape
from decimal import Decimal, InvalidOperation
from collections import Counter
from .estado_informe import etiqueta_estado, estado_operativo


def h(valor):
    return escape(str(valor if valor is not None else "—"), quote=True)


def fecha(valor):
    """Presenta la fecha guardada en horario peninsular."""
    if not valor:
        return "—"
    try:
        return datetime.fromisoformat(valor).astimezone(ZoneInfo("Europe/Madrid")).strftime("%d/%m/%Y %H:%M:%S")
    except (ValueError, TypeError):
        return "—"


def duracion(valor):
    """Transforma segundos reales en una duración legible."""
    if valor is None:
        return "—"
    segundos = int(valor)
    horas, resto = divmod(segundos, 3600)
    minutos, segundos = divmod(resto, 60)
    return f"{horas} h {minutos:02d} m {segundos:02d} s" if horas else f"{minutos} m {segundos:02d} s"


def numero(valor):
    if valor is None:
        return "—"
    if isinstance(valor, (int, float)):
        return f"{valor:,}".replace(",", " ")
    return str(valor)


def suma(recepcion, campo):
    """No inventa totales de campos que no fueron registrados."""
    return sum(v.get(campo, 0) for v in recepcion.values()) if recepcion else None


def coste(valor):
    if valor in (None, ""):
        return "—"
    try:
        n = Decimal(str(valor))
        return f"{n:.4f}".replace(".", ",") + " USD" if n.is_finite() else "—"
    except InvalidOperation:
        return "—"


def indicadores(datos, campos):
    """Presenta exclusivamente las métricas enumeradas por el llamador."""
    return '<dl class="metricas">' + "".join(
        f'<div><dt>{h(etiqueta)}</dt><dd>{h(numero(datos.get(campo)))}</dd></div>'
        for campo, etiqueta in campos
    ) + "</dl>"


def conteos(datos):
    if not datos:
        return '<p class="muted">Sin datos registrados.</p>'
    return '<dl class="metricas">' + "".join(
        f'<div><dt>{h(clave)}</dt><dd>{h(numero(valor))}</dd></div>' for clave, valor in datos.items()
    ) + "</dl>"


def conteos_sharepoint(estados):
    agrupados = Counter()
    for estado, cantidad in estados.items():
        agrupados[etiqueta_estado(estado_operativo(estado))] += cantidad
    return conteos(agrupados)


def tarjeta(fila):
    """Resume y permite desplegar las fases de un único proceso."""
    metricas = fila["metricas"]
    rec = metricas.get("recepcion", {})
    ana = metricas.get("analisis", {})
    cab = metricas.get("cabeceras", {})
    det = metricas.get("materiales", {})
    pub = metricas.get("publicacion", {})
    sinc = metricas.get("sincronizacion", {})
    recuperado = metricas.get("recuperacion", {})
    estados = ana.get("estados_informe") or ana.get("estados", {})
    duplicados = ana.get("estados", {}).get("Duplicado contenido") if ana else None
    if ana and duplicados is None:
        duplicados = 0
    unicos = (ana["pdf_revisados"] - duplicados if "pdf_revisados" in ana and duplicados is not None
              else cab.get("pdf_unicos", recuperado.get("pdf_unicos")))
    estados_atencion = sinc.get("deseados", estados)
    por_revisar = (sum(cantidad for estado, cantidad in estados_atencion.items()
                       if estado in ("Incidencia", "Revisar", "Clasificado - revisar", "Pendiente"))
                   if estados_atencion or "deseados" in sinc else None)
    llamadas = ana.get("llamadas_api_intentadas")
    if llamadas is None and (cab or det):
        llamadas = cab.get("llamadas", 0) + det.get("llamadas", 0)
    estado = fila["estado"]
    clase = ("bien" if estado == "Completado" else "alerta-h" if estado in ("Error", "Interrumpido", "Con incidencias") else "neutro")
    inicio = fecha(fila["inicio"] or fila["actualizado"])
    resumen = f"""
    <summary class="fila-h">
      <span><strong>{h(inicio)}</strong><small>{h(fila['modo'])} · {h(duracion(fila['segundos']))}</small></span>
      <span><strong>{h(numero(suma(rec,'correos')))}</strong><small>correos · {h(numero(suma(rec,'subidos')))} adjuntos nuevos</small></span>
      <span><strong>{h(numero(unicos))}</strong><small>PDF únicos · {h(numero(duplicados))} repeticiones</small></span>
      <span><strong>{h(numero(por_revisar))}</strong><small>requieren atención</small></span>
      <span><strong>{h(numero(sinc.get('movidos', pub.get('movidos_o_renombrados'))))}</strong><small>movidos o renombrados</small></span>
      <span><strong>{h(numero(llamadas))}</strong><small>{h(coste(ana.get('coste_estimado_usd')))}</small></span>
      <span><span class="estado-h {clase}">{h(estado)}</span><small>{h(fila['fase'])}</small></span>
    </summary>"""
    secciones = [
        f'<p class="muted">Inicio: {h(fecha(fila["inicio"]))} · Último avance: {h(fecha(fila["actualizado"]))} · Fin: {h(fecha(fila["fin"]))} · Fecha de correo: {h(fila["fecha_correo"])}</p>'
    ]
    if fila["error_tipo"]:
        secciones.append(f'<p>Incidencia técnica: {h(fila["error_tipo"])}</p>')
    if estado == "Histórico parcial":
        secciones.append('<p class="muted">Recuperado del último informe anterior. No se registraron los tiempos de ejecución, la recepción ni los movimientos.</p>')
    if metricas.get("fases"):
        secciones.append('<h3>Tiempo por etapa</h3>' + '<dl class="metricas">' + "".join(
            f'<div><dt>{h(fase["fase"])}</dt><dd>{h(duracion(fase.get("segundos")))}</dd></div>'
            for fase in metricas["fases"]) + '</dl>')
    if rec:
        secciones.append('<h3>Recepción por buzón</h3>')
        for cuenta, datos in rec.items():
            secciones.append(f'<h4>{h(cuenta)}</h4>' + indicadores(datos, (
                ("correos","Correos revisados"), ("correos_excluidos_asunto","Excluidos por asunto"),
                ("correos_sin_adjuntos","Sin adjuntos"), ("subidos","Adjuntos nuevos"),
                ("existentes","Ya existentes"), ("incrustados","Imágenes incrustadas omitidas"),
                ("sin_analizar","No analizados"), ("errores","Errores de recepción"), ("segundos","Segundos"))))
    if sinc:
        secciones.append('<h3>Conciliación SharePoint</h3>' + indicadores(sinc, (
            ("procesados", "PDF comprobados"), ("movidos", "Movidos o renombrados"),
            ("documentos_con_cambios", "PDF modificados en el lote"), ("revisiones_pendientes", "PDF con cambios pendientes"),
            ("respaldos_nuevos", "Respaldos nuevos"), ("entradas_archivadas", "Adjuntos de buzones archivados"),
            ("sin_analizar", "PDF sin analizar en respaldo"), ("errores", "Errores"),
            ("descuadres", "Descuadres"), ("sin_registro", "Archivos sin registro"))))
        secciones.append('<h4>Estados esperados</h4>' + conteos_sharepoint(sinc.get("deseados", {})))
        secciones.append('<h4>PDF físicos</h4>' + conteos_sharepoint(sinc.get("fisicos", {})))
    if recuperado:
        secciones.append('<h3>Recuperación de SharePoint</h3>' + indicadores(recuperado, (("pdf_unicos","PDF únicos recuperados"),)))
    if ana:
        secciones.append('<h3>Análisis documental y consumo de IA</h3>' + indicadores(ana, (
            ("pdf_revisados","Apariciones de PDF"), ("analisis_reutilizados","Cabeceras reutilizadas"),
            ("detalles_reutilizados","Detalles reutilizados"), ("llamadas_api_intentadas","Peticiones totales"),
            ("llamadas_api_conjuntas","Peticiones conjuntas"), ("llamadas_con_memoria","Peticiones con memoria"),
            ("proveedores_con_memoria","Proveedores con memoria"), ("observaciones_memoria_actualizadas","Actualizaciones de memoria"),
            ("llamadas_api_cabecera","Solo cabecera"),
            ("llamadas_api_detalle","Solo detalle"), ("errores_api","Errores de API"),
            ("tokens_entrada","Tokens de entrada"), ("tokens_entrada_cache","Tokens de entrada en caché"),
            ("tokens_salida","Tokens de salida"), ("tokens_total","Tokens totales"),
            ("lineas_materiales","Líneas de materiales"), ("lineas_por_revisar","Líneas por revisar"),
            ("modelo","Modelo"))) + f'<p>Coste estimado: <strong>{h(coste(ana.get("coste_estimado_usd")))}</strong>. Los intentos fallidos podrían tener consumo no reportado.</p>')
        secciones.append("<h3>Estados al analizar</h3>" + conteos(estados))
        clases = ana.get("clasificaciones_unicas") or ana.get("clasificaciones")
        secciones.append("<h3>Tipos de documento " + ("únicos" if ana.get("clasificaciones_unicas") else "(incluyen repeticiones)") + "</h3>" + conteos(clases))
    elif cab or det:
        secciones.append('<h3>Avance de análisis (parcial)</h3>' + indicadores(cab, (
            ("apariciones_revisadas","Cabeceras recorridas"), ("pdf_unicos","PDF únicos"),
            ("llamadas","Peticiones de cabecera/conjuntas"), ("errores_api","Errores de API"),
            ("tokens_total","Tokens de cabecera/conjuntos"))) + indicadores(det, (
            ("apariciones_revisadas","Detalles recorridos"), ("lineas","Líneas extraídas"),
            ("llamadas","Peticiones solo detalle"), ("errores_api","Errores de API"), ("tokens_total","Tokens de detalle"))))
    if metricas.get("enlaces"):
        secciones.append('<h3>Verificación de enlaces PDF</h3>' + indicadores(metricas["enlaces"], (
            ("confirmados","Enlaces confirmados"), ("sin_enlace","Sin enlace verificable"), ("errores","Errores"))) + conteos(metricas["enlaces"].get("motivos")))
    if pub:
        secciones.append('<h3>Publicación en SharePoint</h3>' + indicadores(pub, (
            ("pdf_comprobados","PDF comprobados"), ("movidos_o_renombrados","Documentos modificados"),
            ("trasladados","Trasladados"), ("renombrados","Renombrados"),
            ("sin_cambios","Sin cambios"), ("errores","Errores de publicación"))) +
            '<h4>Carpetas confirmadas al terminar</h4>' + conteos(pub.get("carpetas")))
    return '<details class="ejecucion">' + resumen + '<div class="detalle-h">' + "".join(secciones) + '</div></details>'


def generar_historial(filas, total, pagina, limite=50):
    """Genera una página ligera, sin el JavaScript del informe documental."""
    estilos = (Path(__file__).with_name("plantillas") / "informe.css").read_text(encoding="utf-8")
    estilos += """
    .ejecucion{background:white;border:1px solid var(--line);border-radius:8px;margin:8px 0}
    .fila-h{display:grid;grid-template-columns:1.55fr 1fr 1fr .8fr .9fr .8fr 1.15fr;gap:14px;cursor:pointer;padding:15px;align-items:center}
    .fila-h:hover{background:#edf5f5}.ejecucion[open] .fila-h{background:#e5f0f3;border-bottom:1px solid var(--line)}
    .fila-h strong{font-size:15px}.detalle-h{padding:18px 22px}.detalle-h h3{margin:20px 0 8px;font-size:16px}
    .detalle-h h4{margin:10px 0 6px}.metricas{display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:8px;margin:8px 0 12px}
    .metricas div{background:#f4f7fa;border-radius:6px;padding:8px 10px}.metricas dt{color:var(--muted);font-size:12px}
    .metricas dd{font-weight:650;margin:3px 0;overflow-wrap:anywhere}
    .estado-h{font-size:12px;padding:4px 7px;border-radius:5px;font-weight:600;display:inline-block}
    .bien{background:#d9f3e5;color:#16634b}.alerta-h{background:#fff0d6;color:#81530c}.neutro{background:#e9edf3;color:#46556b}
    .titulos-h{color:var(--muted);font-weight:600;font-size:12px;padding-bottom:0}
    .paginacion{display:flex;gap:18px;align-items:center;margin-top:18px}
    @media(max-width:850px){.fila-h{grid-template-columns:repeat(2,minmax(0,1fr))}.titulos-h{display:none}}
    """
    anteriores = f'<a href="/historial?pagina={pagina-1}">Anterior</a>' if pagina > 1 else ""
    siguientes = f'<a href="/historial?pagina={pagina+1}">Siguiente</a>' if pagina*limite < total else ""
    contenido = "".join(tarjeta(f) for f in filas) or '<div class="panel">No hay ejecuciones registradas en esta página.</div>'
    return f"""<!doctype html><html lang="es"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Historial de procesamiento | Bermúdez Ulloa</title><style>{estilos}</style>
    <body><header><strong>Bermúdez Ulloa · Administración</strong><span>Procesamiento documental</span></header>
    <main><div class="encabezado"><div><h1>Historial de procesamiento</h1>
    <p class="muted">{h(total)} ejecuciones registradas · Europe/Madrid</p></div>
    <div class="botones"><a class="boton" href="/">Volver a documentos</a><a class="boton" href="/historial?pagina={pagina}">Actualizar</a></div></div>
    <p class="muted">Selecciona una ejecución para ver sus fases. Un guion indica un dato no registrado; «En curso / sin cierre» puede corresponder a una ejecución interrumpida abruptamente.</p>
    <div class="fila-h titulos-h"><span>Fecha / proceso</span><span>Recepción</span><span>Documentos</span><span>Pendientes Revision</span><span>SharePoint</span><span>IA / coste</span><span>Estado</span></div>
    {contenido}<nav class="paginacion">{anteriores}<span>Página {pagina}</span>{siguientes}</nav></main></body></html>"""


def panel_ejecuciones(db):
    """Mantiene visible el último fallo de análisis aunque se sincronice después."""
    from .historial import listar_ejecuciones
    filas, _ = listar_ejecuciones(db, limite=100)
    if not filas:
        return ""
    analisis = next((f for f in filas if f["modo"].startswith(
        ("Recepción y análisis", "Solo análisis", "Reintento de pendientes"))), None)
    recepcion = next((f for f in filas if f["metricas"].get("recepcion")), None)
    avisos = []
    for f in (filas[0], analisis, recepcion):
        if not f or f["estado"] == "Completado" or f["id"] in [a[0] for a in avisos]:
            continue
        if f == recepcion and f != filas[0] and f != analisis:
            if f["metricas"].get("recepcion_finalizada") or f["fase"] == "Recuperación de PDF":
                continue
        if f["estado"] not in ("Error","Interrumpido","En curso / sin cierre","Con incidencias"):
            continue
        accion = ""
        if f["estado"] in ("Error","Interrumpido"):
            if f["fase"] == "Publicación en SharePoint":
                accion = "Reanuda con <code>bash scripts/procesar_buzones.sh --sincronizar</code>."
            elif f["fase"] in ("Recuperación de PDF", "Análisis de cabeceras", "Validación de materiales", "Exportación de datos analizados"):
                accion = "Continúa sin volver a leer Outlook con <code>bash scripts/procesar_buzones.sh --sin-descarga</code>."
        avisos.append((f["id"], f'<div role="alert" style="background:#fff1f0;color:#91211d;padding:12px;border-left:4px solid #ba3028;margin-bottom:12px"><strong>{h(f["estado"])} · {h(f["modo"])} · {h(fecha(f["actualizado"]))}</strong><br>Fase: {h(f["fase"])}. Los contadores pueden reflejar un análisis anterior. {accion} <a href="/historial">Ver historial</a></div>'))
    texto = "".join(a[1] for a in avisos)
    if recepcion:
        m = recepcion["metricas"]
        fin = m.get("recepcion_finalizada", {})
        momento = fin.get("fecha") or next((p["inicio"] for p in m.get("fases", []) if p.get("fase") == "Recuperación de PDF"), None)
        etiqueta = "Última recepción" if momento else "Última recepción registrada (hora de inicio)"
        dia = recepcion.get("fecha_correo")
        if dia:
            dia = "-".join(reversed(str(dia).split("-")))
        n = sum(int(d.get("subidos") or 0) for d in m["recepcion"].values())
        errores = sum(int(d.get("errores") or 0) for d in m["recepcion"].values())
        texto += f'<p class="muted" style="margin-bottom:12px">{etiqueta}: {h(fecha(momento or recepcion["inicio"]))} · Correos del {h(dia)} · {n} adjuntos subidos · {errores} errores de recepción</p>'
    return texto
