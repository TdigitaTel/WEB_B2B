"""Registro de materiales y cantidades en PostgreSQL.

Una línea queda relacionada con su documento por SHA-256 y su posición
en el PDF. Las referencias se guardan como texto para conservar ceros
iniciales; las cantidades se guardan como números decimales. Los datos
propuestos y los corroborados se mantienen separados.

Este módulo se utiliza en la misma transacción de la importación de
cabeceras. No consulta la API, ni SharePoint, ni EXIT.
"""

import csv
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path


DDL_MATERIALES = """
CREATE TABLE IF NOT EXISTS bu_documentos_ia_materiales (
    sha256 varchar(64) NOT NULL REFERENCES bu_documentos_ia (sha256),
    posicion integer NOT NULL CHECK (posicion > 0),
    referencia_material text,
    descripcion_material text,
    cantidad numeric,
    cantidad_propuesta numeric,
    cantidad_original text,
    unidad text,
    pagina text,
    referencia_albaran text,
    pedido_cliente_linea text,
    estado_linea text,
    motivo_linea text,
    actualizado_en timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sha256, posicion)
)
"""

COLUMNAS = [
    "sha256", "posicion", "referencia_material", "descripcion_material",
    "cantidad", "cantidad_propuesta", "cantidad_original", "unidad",
    "pagina", "referencia_albaran", "pedido_cliente_linea", "estado_linea",
    "motivo_linea",
]


def texto_csv(valor: str | None) -> str | None:
    """Convierte una celda vacía en NULL y retira el escape protector de CSV."""
    if not valor:
        return None
    if valor.startswith("'") and valor[1:].lstrip().startswith(("=", "+", "-", "@")):
        return valor[1:]
    return valor


def cantidad_para_postgres(valor: str, propuesta: bool = False) -> Decimal | None:
    """Convierte una cantidad a decimal sin interpretar texto como número.

    Los valores editados usan punto o coma decimal sin miles. La propuesta
    de IA puede ser un texto inválido (p. ej. '40 unidades'); ese texto
    permanece en el CSV y en la extracción original. En la columna
    numérica de PostgreSQL se guarda NULL si no puede convertirse con
    seguridad. Una cantidad ya corroborada, en cambio, no se descarta.
    """
    valor = valor.strip()
    if not valor:
        return None
    numero = None
    if re.fullmatch(r"[+-]?[0-9]+(?:[.,][0-9]+)?", valor):
        try:
            numero = Decimal(valor.replace(",", "."))
        except InvalidOperation:
            pass
    if numero is not None and numero.is_finite() and abs(numero) < Decimal("1000000000000000"):
        return numero
    if propuesta:
        return None
    raise ValueError("Cantidad de material inválida. Introduce un número sin separador de miles.")


def leer_lineas(ruta: Path, huellas_validas: set[str]) -> dict[str, list[list]]:
    """Lee y valida el detalle antes de iniciar la conexión PostgreSQL.

    Rechaza referencias a un documento ausente de las cabeceras, posiciones
    repetidas y cantidades corroboradas incorrectas. Las propuestas que no
    son numéricas conservan su evidencia y no bloquean la importación. Agrupa las líneas por
    documento para guardar de forma atómica la extracción más reciente.
    """
    documentos = {}
    claves = set()

    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.DictReader(archivo, delimiter=";")
        if not set(COLUMNAS).issubset(lector.fieldnames or []):
            raise ValueError("CSV de materiales: faltan columnas requeridas")

        for fila in lector:
            huella = fila["sha256"]
            posicion = fila["posicion"]
            if huella not in huellas_validas or not re.fullmatch(r"[a-f0-9]{64}", huella):
                raise ValueError("Una línea de material no corresponde a las cabeceras")
            if not re.fullmatch(r"[1-9]\d{0,7}", posicion):
                raise ValueError("Posición de material inválida")
            identificador = (huella, int(posicion))
            if identificador in claves:
                raise ValueError("Posición de material duplicada en CSV")
            claves.add(identificador)

            valores = []
            for columna in COLUMNAS:
                valor = texto_csv(fila[columna])
                if columna == "posicion":
                    valor = int(posicion)
                elif columna in ("cantidad", "cantidad_propuesta") and valor is not None:
                    try:
                        valor = cantidad_para_postgres(valor, propuesta=columna == "cantidad_propuesta")
                    except ValueError as error:
                        raise ValueError(f"{error} Línea {posicion} del documento {huella[:12]}.") from None
                valores.append(valor)
            documentos.setdefault(huella, []).append(valores)
    return documentos


def guardar_lineas(cursor, documentos: dict[str, list[list]]) -> int:
    """Guarda la foto del detalle para cada documento con líneas disponibles.

    Si el análisis de un PDF todavía no tiene materiales, la importación
    no borra el detalle previo de ese PDF. Para los PDF con líneas nuevas,
    sustituye únicamente sus líneas dentro de la misma transacción de las
    cabeceras. Así no quedan líneas obsoletas ni duplicadas.

    Devuelve el número de líneas registradas.
    """
    cursor.execute(DDL_MATERIALES)
    columnas = ", ".join(COLUMNAS)
    parametros = ", ".join(["%s"] * len(COLUMNAS))
    sql = f"INSERT INTO bu_documentos_ia_materiales ({columnas}) VALUES ({parametros})"
    cantidad = 0

    for huella, lineas in documentos.items():
        # Nunca sustituir una tabla consolidada por una extracción parcial.
        # Un reprocesamiento del mismo PDF (misma huella) no puede justificar
        # perder líneas: si hay menos filas o baja la corroboración, se conserva
        # íntegramente el detalle anterior. Las bajas/altas humanas se registran
        # en revisiones_manuales y no se ejecutan mediante este importador.
        cursor.execute(
            "SELECT COUNT(*), "
            "COUNT(*) FILTER (WHERE estado_linea='Corroborada'), "
            "COUNT(*) FILTER (WHERE cantidad IS NOT NULL) "
            "FROM bu_documentos_ia_materiales WHERE sha256=%s",
            (huella,),
        )
        previo = cursor.fetchone() or (0, 0, 0)
        n_previo, corroboradas_previas, cantidades_previas = (int(v or 0) for v in previo)
        n_nuevo = len(lineas)
        corroboradas_nuevas = sum(1 for v in lineas if v[COLUMNAS.index("estado_linea")] == "Corroborada")
        cantidades_nuevas = sum(1 for v in lineas if v[COLUMNAS.index("cantidad")] is not None)
        if n_previo and (
            n_nuevo < n_previo
            or corroboradas_nuevas < corroboradas_previas
            or cantidades_nuevas < cantidades_previas
        ):
            # Protección fail-safe: se informa omisión, no se destruye el detalle.
            continue
        cursor.execute("DELETE FROM bu_documentos_ia_materiales WHERE sha256=%s", (huella,))
        for valores in lineas:
            cursor.execute(sql, valores)
            cantidad += 1
    return cantidad
