"""Historial de ejecuciones independiente del informe de documentos.

Cada ejecución tiene un identificador y una fila persistente en PostgreSQL.
Se actualizan sus contadores por fase, no se suman los históricos como si
fueran documentos nuevos. Solo se guardan métricas, estados y fechas: no
asuntos, nombres de adjuntos, contenido de facturas ni credenciales.
"""
from . import traza
from datetime import datetime, timezone
from time import monotonic
from uuid import uuid4
import json

# Campos de consumo y resultados que se pueden mostrar a los usuarios.
CAMPOS_ANALISIS = (
    "pdf_revisados", "llamadas_api_intentadas", "errores_api", "analisis_reutilizados",
    "documentos_consultados_api", "llamadas_api_conjuntas", "llamadas_con_memoria",
    "observaciones_memoria_actualizadas", "proveedores_con_memoria", "llamadas_api_cabecera",
    "llamadas_api_detalle", "detalles_reutilizados", "detalles_desde_respuesta_conjunta",
    "lineas_materiales", "lineas_por_revisar", "tokens_entrada", "tokens_entrada_cache",
    "tokens_salida", "tokens_total", "coste_estimado_usd", "modelo", "estados",
    "estados_detalle", "clasificaciones", "estados_informe", "clasificaciones_unicas",
)
CAMPOS_RECEPCION = (
    "correos", "correos_excluidos_asunto", "correos_sin_adjuntos", "subidos",
    "existentes", "ya_recibidos", "sin_analizar", "incrustados", "errores", "segundos",
)


def ahora():
    """Hora UTC ordenable, incluso durante cambios de hora en España."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def seleccionar(datos, campos):
    """Copia solo campos de métricas expresamente admitidos."""
    return {c: datos[c] for c in campos if c in datos}


def preparar_historial(db):
    """Migración idempotente; no altera la caché ni las revisiones."""
    db.execute("""CREATE TABLE IF NOT EXISTS ejecuciones_documentales (
        id TEXT PRIMARY KEY, repositorio TEXT NOT NULL, modo TEXT NOT NULL,
        fecha_correo TEXT, inicio TEXT, actualizado TEXT NOT NULL, fin TEXT,
        segundos REAL, estado TEXT NOT NULL, fase TEXT NOT NULL, metricas TEXT NOT NULL,
        error_tipo TEXT)""")
    db.execute("""CREATE INDEX IF NOT EXISTS ejecuciones_documentales_repo_fecha
        ON ejecuciones_documentales(repositorio, actualizado)""")
    db.commit()


def importar_ultima_ronda(db):
    """Recupera una sola vez el resumen anterior, si aún no hay historial.

    La fecha del análisis es conocida; el inicio, duración, recepción y
    movimientos de aquella ejecución no quedaron guardados y se dejan nulos.
    """
    if db.execute("SELECT id FROM ejecuciones_documentales WHERE repositorio=? LIMIT 1",
                  (db.repositorio,)).fetchone():
        return
    fila = db.execute("SELECT resumen FROM ultima_ronda WHERE repositorio=?",
                      (db.repositorio,)).fetchone()
    if not fila:
        return
    resumen = json.loads(fila[0])
    fecha = resumen.get("fecha_procesamiento")
    if not fecha:
        return
    try:
        fecha = datetime.fromisoformat(fecha)
        if fecha.tzinfo is None:
            return
        fecha = fecha.astimezone(timezone.utc).isoformat(timespec="seconds")
    except (ValueError, TypeError):
        return
    # ID determinista para evitar duplicados, incluso si dos contenedores
    # ejecutan la migración al mismo tiempo.
    from hashlib import sha256
    identificador = "historico-" + sha256((db.repositorio + fecha).encode()).hexdigest()
    db.execute("""INSERT INTO ejecuciones_documentales
        (id, repositorio, modo, actualizado, estado, fase, metricas)
        VALUES (?,?,?,?,'Histórico parcial','Análisis anterior',?)
        ON CONFLICT(id) DO NOTHING""",
        (identificador, db.repositorio, "Análisis anterior", fecha,
         json.dumps({"analisis": seleccionar(resumen, CAMPOS_ANALISIS)}, ensure_ascii=False)))
    db.commit()


class RegistroEjecucion:
    """Registra inicio, avances y cierre de una ejecución con métricas acumuladas.

    Durante bucles largos se actualiza en memoria cada paso y se persiste
    como máximo cada cinco segundos; al cambiar de fase y al finalizar se
    fuerza un guardado. Un proceso abruptamente terminado conserva el último
    avance confirmado, con estado En curso / sin cierre.
    """
    def __init__(self, db, modo, fecha_correo=None):
        self.db = db
        self.id = str(uuid4())
        traza.evento("historial",modo,id_historial=self.id,fecha_correo=fecha_correo)
        self.inicio = ahora()
        self.reloj = monotonic()
        self.ultimo_guardado = self.reloj
        self.fase = "Inicialización"
        self.reloj_fase = self.reloj
        self.metricas = {"fases": [{"fase": self.fase, "inicio": self.inicio, "segundos": 0}]}
        self.estado = "En curso / sin cierre"
        db.execute("""INSERT INTO ejecuciones_documentales
            (id, repositorio, modo, fecha_correo, inicio, actualizado, segundos,
             estado, fase, metricas)
            VALUES (?,?,?,?,?,?,0,?,?,?)""",
            (self.id, db.repositorio, modo, fecha_correo, self.inicio, self.inicio,
             self.estado, self.fase, json.dumps(self.metricas, ensure_ascii=False)))
        db.commit()

    def guardar(self, forzar=False, fin=None, error_tipo=None):
        """Confirma un avance sin exponer texto de excepciones o documentos."""
        instante = monotonic()
        if not forzar and instante - self.ultimo_guardado < 5:
            return
        self.metricas["fases"][-1]["segundos"] = round(instante - self.reloj_fase, 1)
        self.db.execute("""UPDATE ejecuciones_documentales
            SET actualizado=?, fin=?, segundos=?, estado=?, fase=?, metricas=?,error_tipo=?
            WHERE id=? AND repositorio=?""",
            (ahora(), fin, round(instante-self.reloj, 1), self.estado, self.fase,
             json.dumps(self.metricas, ensure_ascii=False), error_tipo, self.id, self.db.repositorio))
        self.db.commit()
        self.ultimo_guardado = instante

    def etapa(self, fase):
        """Registra la entrada a una fase antes de que comience su trabajo."""
        instante = monotonic()
        self.metricas["fases"][-1]["segundos"] = round(instante - self.reloj_fase, 1)
        self.reloj_fase = instante
        traza.evento("fase",fase,anterior=self.fase,duracion_anterior_s=self.metricas["fases"][-1]["segundos"])
        self.fase = fase
        self.metricas["fases"].append({"fase": fase, "inicio": ahora(), "segundos": 0})
        self.guardar(forzar=True)

    def recepcion(self, cuenta, resumen, forzar=False):
        """Conserva contadores separados por buzón; nunca un asunto de correo."""
        self.metricas.setdefault("recepcion", {})[cuenta] = seleccionar(resumen, CAMPOS_RECEPCION)
        self.guardar(forzar)

    def avance(self, seccion, resumen, forzar=False):
        """Guarda el resumen permitido de la fase que está ejecutándose."""
        if forzar:
            traza.evento("resumen",seccion,contadores={k:v for k,v in resumen.items() if isinstance(v,(int,float))})
        if seccion == "analisis":
            resumen = seleccionar(resumen, CAMPOS_ANALISIS)
        # Los otros resúmenes son generados internamente: únicamente contadores.
        self.metricas.setdefault(seccion, {}).update(resumen)
        self.guardar(forzar)

    def cerrar(self, estado, error_tipo=None):
        traza.evento("resultado",estado,tipo=error_tipo)
        """Cierra un proceso sin borrar previos; conserva la fase del fallo."""
        self.estado = estado
        self.guardar(forzar=True, fin=ahora(), error_tipo=error_tipo)


COLUMNAS = ("id", "modo", "fecha_correo", "inicio", "actualizado", "fin",
            "segundos", "estado", "fase", "metricas", "error_tipo")


def listar_ejecuciones(db, pagina=1, limite=50):
    """Lista las ejecuciones del repositorio actual, con paginación."""
    datos = db.execute("""SELECT id,modo,fecha_correo,inicio,actualizado,fin,segundos,
        estado,fase,metricas,error_tipo FROM ejecuciones_documentales
        WHERE repositorio=? ORDER BY COALESCE(inicio,actualizado) DESC,id DESC LIMIT ? OFFSET ?""",
        (db.repositorio, limite, (pagina-1)*limite)).fetchall()
    filas = [dict(zip(COLUMNAS, fila)) for fila in datos]
    for fila in filas:
        fila["metricas"] = json.loads(fila["metricas"])
    total = db.execute("SELECT COUNT(*) FROM ejecuciones_documentales WHERE repositorio=?",
                       (db.repositorio,)).fetchone()[0]
    return filas, total
