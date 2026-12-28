"""BU Mail Automation: importación de datos estructurados a PostgreSQL.

OBJETIVO
    Importar un CSV generado por clasificar_documentos_ia.py, después de que
    una persona revise los datos. No utiliza embeddings ni OpenAI.

FUNCIONAMIENTO
    1. Lee DATABASE_URL del entorno del servicio agent existente.
    2. Crea tablas independientes de las del piloto anterior.
    3. Inserta o actualiza cada documento por SHA-256, sin duplicar registros.
    4. Conserva cada ruta de procedencia asociada al buzón.
    5. Conserva el motivo de revisión, las evidencias pendientes y el origen
       de la base imponible (leída o conciliada).
    6. Si se indica un CSV de detalle, registra los materiales y cantidades
       asociados a cada documento en la misma transacción.
    7. Confirma la transacción completa o la revierte en caso de error.

IMPORTANTE
    Este registro no sustituye la contabilidad ni modifica EXIT ERP.
    Incluye también pendientes, conservando el estado de revisión. No
    importa los archivos PDF; registra su ubicación local.
"""
import argparse
import csv
import os
import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

DDL_DOCUMENTOS = """
CREATE TABLE IF NOT EXISTS bu_documentos_ia (
    sha256 varchar(64) PRIMARY KEY,
    tipo_documento text NOT NULL,
    clasificacion text NOT NULL,
    estado text NOT NULL,
    emisor_nombre text,
    emisor_nombre_extraido text,
    emisor_nif text,
    destinatario_nombre text,
    destinatario_nombre_extraido text,
    destinatario_nif text,
    numero_documento text,
    fecha_documento date,
    codigo_cliente text,
    comercial text,
    referencia_pedido text,
    pedido_bermudez_impreso text,
    pedidos_bermudez_candidatos text,
    estado_pedidos_bermudez text,
    fecha_vencimiento date,
    importe_vencimiento numeric(18,2),
    forma_pago text,
    regla_documental text,
    observacion_visual text,
    diagnostico_importes text,
    origen_base_imponible text,
    origen_analisis text,
    pagina_numero text,
    pagina_identidades text,
    base_imponible numeric(18,2),
    iva numeric(18,2),
    importe_total numeric(18,2),
    moneda text,
    numeros_albaran text,
    metodo_lectura text,
    validacion_importes text,
    motivo text,
    ruta_destino text,
    sharepoint_url text,
    modelo text,
    fecha_procesamiento timestamptz,
    fecha_revision_manual timestamptz,
    campos_revisados_manualmente text,
    actualizado_en timestamptz NOT NULL DEFAULT now()
)
"""

DDL_FUENTES = """
CREATE TABLE IF NOT EXISTS bu_documentos_ia_fuentes (
    sha256 varchar(64) NOT NULL REFERENCES bu_documentos_ia (sha256),
    buzon text NOT NULL,
    archivo_original text NOT NULL,
    registrado_en timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (sha256, buzon, archivo_original)
)
"""

COLUMNAS = [
    "sha256", "tipo_documento", "clasificacion", "estado", "emisor_nombre",
    "emisor_nombre_extraido", "origen_nombre_proveedor", "emisor_nif", "origen_nif_emisor", "destinatario_nombre",
    "destinatario_nombre_extraido", "destinatario_nif", "origen_nif_destinatario", "numero_documento",
    "fecha_documento", "origen_fecha_documento", "codigo_cliente", "comercial", "referencia_pedido",
    "pedido_bermudez_impreso", "pedidos_bermudez_candidatos", "estado_pedidos_bermudez",
    "fecha_vencimiento", "importe_vencimiento", "forma_pago", "regla_documental",
    "observacion_visual", "diagnostico_importes", "origen_base_imponible",
    "origen_analisis", "pagina_numero", "pagina_identidades",
    "base_imponible", "iva", "importe_total", "moneda",
    "numeros_albaran", "metodo_lectura", "validacion_importes", "motivo",
    "origen_integridad_detalle", "ruta_destino", "sharepoint_url", "estado_sharepoint", "sha256_documento_principal", "estado_versiones", "motivo_versiones", "modelo", "fecha_procesamiento", "fecha_revision_manual", "campos_revisados_manualmente",
]


def valor_csv(valor: str | None):
    """Convierte una celda vacía a NULL y revierte el escape protector de Excel."""
    if not valor:
        return None
    if valor.startswith("'") and valor[1:].lstrip().startswith(("=", "+", "-", "@")):
        return valor[1:]
    return valor


def campos_documento(fila: dict) -> list:
    """Prepara los valores tipados de SQL.

    Valida el hash y convierte fecha/importes. La consulta SQL posterior
    usa parámetros; no incorpora el contenido del CSV a la sintaxis SQL.
    """
    if not re.fullmatch(r"[a-f0-9]{64}", fila.get("sha256", "")):
        raise ValueError("SHA-256 inválido en CSV")
    valores = []
    for columna in COLUMNAS:
        valor = valor_csv(fila.get(columna))
        if valor is not None and columna in ("base_imponible", "iva", "importe_total", "importe_vencimiento"):
            valor = Decimal(valor)
            # Impide almacenar NaN/infinito o redondear silenciosamente cifras.
            if (not valor.is_finite() or abs(valor) >= Decimal("10000000000000000")
                    or valor != valor.quantize(Decimal(".01"))):
                raise ValueError(f"Importe inválido para {columna}")
        if valor is not None and columna in ("fecha_documento", "fecha_vencimiento"):
            valor = date.fromisoformat(valor)
        if valor is not None and columna in ("fecha_procesamiento", "fecha_revision_manual"):
            valor = datetime.fromisoformat(valor)
        if columna in ("tipo_documento", "clasificacion", "estado") and valor is None:
            valor = "desconocido"
        valores.append(valor)
    return valores


def importar(ruta: Path, buzon: str, ruta_detalle: Path | None = None) -> int:
    """Crea las tablas y registra cada documento y su procedencia sin duplicados.

    Requiere psycopg y DATABASE_URL ya configurados en bu-mail-automation.
    Devuelve cantidad de contenidos distintos tratados. Un fallo revierte
    la transacción. No borra otras tablas ni ejecuta SQL generado por facturas.
    """
    import psycopg
    url = os.environ.get("DATABASE_URL", "").replace("postgresql+psycopg://", "postgresql://", 1)
    if not url.startswith("postgresql://"):
        raise ValueError("Falta DATABASE_URL de PostgreSQL en el entorno del agente")
    if not buzon.strip():
        raise ValueError("El buzón no puede estar vacío")
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.DictReader(archivo, delimiter=";")
        # No se confunde un CSV de otra aplicación con un registro documental.
        requeridas = {"sha256", "archivo_original", "tipo_documento",
                      "clasificacion", "estado", "validacion_importes"}
        if not requeridas.issubset(lector.fieldnames or []):
            raise ValueError("El CSV no contiene las columnas mínimas del registro documental")
        filas = list(lector)
    from app.documentos_ia.procedencia import origen_archivo
    fuentes = [origen_archivo(valor_csv(fila.get("archivo_original")) or "", buzon) for fila in filas]
    # Valida los detalles antes de escribir en la base de datos.
    if ruta_detalle is not None:
        from app.documentos_ia.detalle_postgres import leer_lineas, guardar_lineas

        lineas = leer_lineas(ruta_detalle, {fila["sha256"] for fila in filas})
    # Las columnas son constantes de código, no datos del usuario.
    sql = (
        "INSERT INTO bu_documentos_ia (" + ", ".join(COLUMNAS) + ") VALUES ("
        + ", ".join(["%s"] * len(COLUMNAS)) + ") ON CONFLICT (sha256) DO UPDATE SET "
        + ", ".join(
            (f"{col}=CASE WHEN bu_documentos_ia.estado='Clasificado' "
             f"AND EXCLUDED.estado IN ('Pendiente','Clasificado - revisar') "
             f"THEN bu_documentos_ia.{col} ELSE EXCLUDED.{col} END")
            if col == "estado" else
            (f"{col}=CASE WHEN bu_documentos_ia.estado='Clasificado' "
             f"AND EXCLUDED.estado IN ('Pendiente','Clasificado - revisar') "
             f"THEN bu_documentos_ia.{col} ELSE EXCLUDED.{col} END")
            if col in {"clasificacion", "numero_documento", "fecha_documento", "emisor_nombre", "emisor_nif",
                       "destinatario_nombre", "destinatario_nif", "base_imponible", "iva", "importe_total",
                       "validacion_importes", "motivo"}
            else f"{col}=EXCLUDED.{col}"
            for col in COLUMNAS if col != "sha256"
        )
        + ", actualizado_en=now()"
    )
    vistos = set()
    with psycopg.connect(url) as conexion:
        with conexion.cursor() as cursor:
            cursor.execute("SET LOCAL search_path TO bu_pipeline")
            cursor.execute(DDL_DOCUMENTOS)
            # Migración aditiva compatible con una tabla creada por el piloto v1.
            cursor.execute("""ALTER TABLE bu_documentos_ia
                ADD COLUMN IF NOT EXISTS sharepoint_url text,
                ADD COLUMN IF NOT EXISTS estado_sharepoint text,
                ADD COLUMN IF NOT EXISTS sha256_documento_principal text,
                ADD COLUMN IF NOT EXISTS estado_versiones text,
                ADD COLUMN IF NOT EXISTS motivo_versiones text,
                ADD COLUMN IF NOT EXISTS emisor_nombre_extraido text,
                ADD COLUMN IF NOT EXISTS origen_nombre_proveedor text,
                ADD COLUMN IF NOT EXISTS origen_nif_emisor text,
                ADD COLUMN IF NOT EXISTS origen_nif_destinatario text,
                ADD COLUMN IF NOT EXISTS origen_fecha_documento text,
                ADD COLUMN IF NOT EXISTS origen_integridad_detalle text,
                ADD COLUMN IF NOT EXISTS destinatario_nombre_extraido text,
                ADD COLUMN IF NOT EXISTS codigo_cliente text,
                ADD COLUMN IF NOT EXISTS comercial text,
                ADD COLUMN IF NOT EXISTS referencia_pedido text,
                ADD COLUMN IF NOT EXISTS pedido_bermudez_impreso text,
                ADD COLUMN IF NOT EXISTS pedidos_bermudez_candidatos text,
                ADD COLUMN IF NOT EXISTS estado_pedidos_bermudez text,
                ADD COLUMN IF NOT EXISTS fecha_vencimiento date,
                ADD COLUMN IF NOT EXISTS importe_vencimiento numeric(18,2),
                ADD COLUMN IF NOT EXISTS forma_pago text,
                ADD COLUMN IF NOT EXISTS regla_documental text,
                ADD COLUMN IF NOT EXISTS observacion_visual text,
                ADD COLUMN IF NOT EXISTS diagnostico_importes text,
                ADD COLUMN IF NOT EXISTS origen_base_imponible text,
                ADD COLUMN IF NOT EXISTS origen_analisis text,
                ADD COLUMN IF NOT EXISTS pagina_numero text,
                ADD COLUMN IF NOT EXISTS pagina_identidades text,
                ADD COLUMN IF NOT EXISTS fecha_procesamiento timestamptz,
                ADD COLUMN IF NOT EXISTS fecha_revision_manual timestamptz,
                ADD COLUMN IF NOT EXISTS campos_revisados_manualmente text""")
            cursor.execute(DDL_FUENTES)
            # La tabla base conserva una extracción por PDF. Consultar esta
            # vista para recuentos e importes sin sumar versiones alternativas.
            cursor.execute("""CREATE OR REPLACE VIEW bu_documentos_ia_unicos AS
                SELECT d.* FROM bu_documentos_ia d
                WHERE COALESCE(NULLIF(d.sha256_documento_principal, ''), d.sha256) = d.sha256
                  AND d.estado NOT IN ('Duplicado contenido', 'Duplicado equivalente')""")
            for fila, (cuenta, ruta_origen) in zip(filas, fuentes):
                huella = fila["sha256"]
                if not valor_csv(fila.get("archivo_original")):
                    raise ValueError("Falta archivo_original en CSV")
                # El primer registro por hash es el análisis, las siguientes
                # filas son procedencias adicionales (duplicados del contenido).
                if huella not in vistos:
                    cursor.execute(sql, campos_documento(fila))
                    vistos.add(huella)
                cursor.execute(
                    "INSERT INTO bu_documentos_ia_fuentes (sha256,buzon,archivo_original) "
                    "VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                    (huella, cuenta, ruta_origen),
                )
            if ruta_detalle is not None:
                # Solo una baja explícita permite sustituir el último material por un detalle vacío.
                for registro in filas:
                    if "detalle_vaciado_manualmente" in (registro.get("campos_revisados_manualmente") or "").split(" | "):
                        lineas.setdefault(registro["sha256"], [])
                cantidad_lineas = guardar_lineas(cursor, lineas)
                print(f"Líneas de materiales registradas: {cantidad_lineas}")
    return len(vistos)


def main():
    """Ejecuta la importación explícita de un CSV revisado."""
    parser = argparse.ArgumentParser(description="Importar registro estructurado a PostgreSQL")
    parser.add_argument("--csv", type=Path, required=True)
    parser.add_argument("--csv-detalle", type=Path, help="CSV opcional de materiales y cantidades")
    parser.add_argument("--buzon", required=True, help="Buzón del que se descargaron los PDF")
    args = parser.parse_args()
    cantidad = importar(args.csv, args.buzon, args.csv_detalle)
    print(f"Documentos distintos registrados/actualizados: {cantidad}")


if __name__ == "__main__":
    main()
