"""Exportación de datos estructurados en CSV.

Genera cabeceras y líneas de materiales con sus campos y huellas.
Protege los textos no confiables frente a fórmulas de hoja de cálculo.
"""

from __future__ import annotations

from pathlib import Path
import csv
import re


CAMPOS_CSV = [
    "archivo_original", "buzon_origen", "archivo_origen_buzon", "buzones_documento", "sha256", "tipo_documento", "clasificacion", "estado",
    "emisor_nombre", "emisor_nif", "destinatario_nombre", "destinatario_nif",
    "proveedor", "cif_proveedor", "numero_documento", "fecha_documento", "origen_fecha_documento",
    "fecha_procesamiento", "fecha_revision_manual", "campos_revisados_manualmente",
    "codigo_cliente", "comercial", "referencia_pedido", "fecha_vencimiento",
    "importe_vencimiento", "forma_pago", "regla_documental",
    "base_imponible", "iva", "importe_total", "moneda", "numeros_albaran",
    "validacion_importes", "metodo_lectura", "motivo", "ruta_destino", "sharepoint_url", "estado_sharepoint", "sha256_documento_principal", "estado_versiones", "motivo_versiones", "modelo",
    "origen_analisis", "observacion_visual", "pagina_numero", "pagina_identidades",
    "tokens_entrada", "tokens_entrada_cache",
    "tokens_salida", "tokens_total", "coste_estimado_usd",
    "diagnostico_importes", "origen_base_imponible",
    "emisor_nombre_extraido", "origen_nombre_proveedor", "origen_nif_emisor", "origen_nif_destinatario", "destinatario_nombre_extraido",
    "estado_detalle", "cantidad_lineas", "lineas_por_revisar", "motivo_detalle", "origen_integridad_detalle",
    "pedido_bermudez_impreso", "pedidos_bermudez_candidatos", "estado_pedidos_bermudez", "pedido_propuesto",
]


def fila_vacia() -> dict:
    """Devuelve todos los campos CSV vacíos para errores y documentos dudosos."""
    return dict.fromkeys(CAMPOS_CSV, "")


def celda_segura(valor) -> str:
    """Evita que datos de terceros se interpreten como fórmulas en Excel."""
    texto = "" if valor is None else str(valor)
    return "'" + texto if texto.lstrip().startswith(("=", "+", "-", "@")) else texto


def escribir_csv(ruta: Path, filas: list[dict]) -> None:
    """Escribe el informe de forma atómica; separador punto y coma para Excel ES."""
    temporal = ruta.with_suffix(".tmp")
    with temporal.open("w", newline="", encoding="utf-8-sig") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=CAMPOS_CSV, delimiter=";")
        escritor.writeheader()
        for fila in filas:
            numericos = {"base_imponible", "iva", "importe_total", "importe_vencimiento", "tokens_entrada",
                         "tokens_entrada_cache", "tokens_salida", "tokens_total", "coste_estimado_usd"}
            paquete = {}
            for campo in CAMPOS_CSV:
                valor = str(fila.get(campo, ""))
                if campo in numericos and re.fullmatch(r"-?\d+(?:\.\d+)?", valor):
                    paquete[campo] = valor
                else:
                    paquete[campo] = celda_segura(valor)
            escritor.writerow(paquete)
    temporal.replace(ruta)


CAMPOS_CSV_DETALLE = [
    "sha256", "numero_documento", "archivo_original", "clasificacion", "posicion",
    "referencia_material", "descripcion_material", "cantidad", "cantidad_propuesta",
    "cantidad_original", "unidad", "pagina", "referencia_albaran",
    "estado_linea", "motivo_linea", "fecha_revision_manual_linea", "campos_revisados_manualmente_linea", "pedido_cliente_linea",
    "pedido_bermudez_impreso", "pedidos_bermudez_candidatos", "estado_pedidos_bermudez",
]


def escribir_csv_materiales(salida: Path, filas: list[dict]) -> None:
    """Exporta una fila por línea de material, relacionada por hash con el PDF."""
    archivo = salida / "detalle_materiales.csv"
    temporal = archivo.with_suffix(".tmp")
    with temporal.open("w", encoding="utf-8-sig", newline="") as f:
        escritor = csv.DictWriter(f, fieldnames=CAMPOS_CSV_DETALLE, delimiter=";")
        escritor.writeheader()
        for fila in filas:
            for linea in fila.get("lineas_materiales", []):
                registro = {**{c: fila.get(c, "") for c in CAMPOS_CSV_DETALLE}, **linea}
                escritor.writerow({c: (str(registro.get(c, "")) if c in ("cantidad", "cantidad_propuesta", "posicion")
                                       and re.fullmatch(r"-?\d+(?:\.\d+)?", str(registro.get(c, "")))
                                       else celda_segura(registro.get(c, ""))) for c in CAMPOS_CSV_DETALLE})
    temporal.replace(archivo)
