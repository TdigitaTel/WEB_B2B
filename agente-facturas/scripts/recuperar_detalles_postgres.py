#!/usr/bin/env python3
"""Recupera detalles perdidos desde la caché histórica de análisis.

Modo seguro por defecto: solo informa. Con --aplicar inserta detalles para
facturas cuya tabla relacional está completamente vacía; nunca borra ni
sobrescribe líneas existentes. Requiere backup previo de PostgreSQL.
"""
from __future__ import annotations
import argparse
import csv
import json
import os
from pathlib import Path

VERSION_DETALLE = "2026-12-21-materiales-v1"


def calidad(resultado: dict) -> tuple:
    lineas = resultado.get("lineas") or []
    return (
        bool(resultado.get("tabla_completa")),
        sum(x.get("estado_linea") == "Corroborada" for x in lineas),
        sum(bool(x.get("cantidad") not in (None, "")) for x in lineas),
        len(lineas),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aplicar", action="store_true", help="Inserta solo detalles totalmente ausentes; por defecto es simulación")
    parser.add_argument("--informe", type=Path, default=Path("/salida/recuperacion_detalles.csv"))
    args = parser.parse_args()

    url = os.environ.get("DATABASE_URL", "").replace("postgresql+psycopg://", "postgresql://", 1)
    if not url.startswith(("postgresql://", "postgres://")):
        raise SystemExit("Falta DATABASE_URL.")
    import psycopg

    informe = []
    with psycopg.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT to_regclass('bu_pipeline.bu_documentos_ia_materiales'), to_regclass('bu_pipeline.analisis')")
            tablas = cur.fetchone()
            if not all(tablas):
                raise SystemExit("No se encuentran las tablas bu_pipeline.bu_documentos_ia_materiales y bu_pipeline.analisis.")
            cur.execute("SELECT sha256, numero_documento, emisor_nombre FROM bu_pipeline.bu_documentos_ia")
            documentos = cur.fetchall()
            for huella, numero, proveedor in documentos:
                cur.execute("SELECT COUNT(*) FROM bu_pipeline.bu_documentos_ia_materiales WHERE sha256=%s", (huella,))
                existentes = cur.fetchone()[0]
                cur.execute(
                    "SELECT version, resultado FROM bu_pipeline.analisis "
                    "WHERE sha256=%s AND version LIKE %s ORDER BY version DESC",
                    (huella, VERSION_DETALLE + "%"),
                )
                candidatos = []
                for version, bruto in cur.fetchall():
                    try:
                        resultado = json.loads(bruto) if isinstance(bruto, str) else bruto
                    except (TypeError, json.JSONDecodeError):
                        continue
                    if isinstance(resultado, dict) and resultado.get("lineas"):
                        candidatos.append((calidad(resultado), version, resultado))
                if not candidatos:
                    continue
                q, version, resultado = max(candidatos, key=lambda x: x[0])
                lineas = resultado.get("lineas") or []
                accion = "SIN_CAMBIO: ya hay líneas" if existentes else "RECUPERABLE: caché histórica disponible"
                if args.aplicar and existentes == 0:
                    for i, linea in enumerate(lineas, 1):
                        cur.execute(
                            "INSERT INTO bu_pipeline.bu_documentos_ia_materiales "
                            "(sha256,posicion,referencia_material,descripcion_material,cantidad,cantidad_propuesta,"
                            "cantidad_original,unidad,pagina,referencia_albaran,pedido_cliente_linea,estado_linea,motivo_linea) "
                            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (sha256,posicion) DO NOTHING",
                            (huella, int(linea.get("posicion") or i), linea.get("referencia_material") or None,
                             linea.get("descripcion_material") or None, linea.get("cantidad") or None,
                             linea.get("cantidad_propuesta") or None, linea.get("cantidad_original") or None,
                             linea.get("unidad") or None, str(linea.get("pagina") or "") or None,
                             linea.get("referencia_albaran") or None, linea.get("pedido_cliente_linea") or None,
                             linea.get("estado_linea") or None, linea.get("motivo_linea") or None),
                        )
                    accion = "RECUPERADO desde caché; no se sobrescribió ninguna línea existente"
                informe.append({"factura": numero or "", "proveedor": proveedor or "", "sha256": huella,
                               "lineas_existentes": existentes, "lineas_en_cache": len(lineas),
                               "version_cache": version, "tabla_completa": q[0],
                               "corroboradas": q[1], "cantidades": q[2], "accion": accion})
        # El contexto confirma la transacción solo en modo --aplicar.
        if not args.aplicar:
            conn.rollback()

    args.informe.parent.mkdir(parents=True, exist_ok=True)
    with args.informe.open("w", newline="", encoding="utf-8-sig") as f:
        campos = ["factura", "proveedor", "sha256", "lineas_existentes", "lineas_en_cache",
                  "version_cache", "tabla_completa", "corroboradas", "cantidades", "accion"]
        w = csv.DictWriter(f, fieldnames=campos, delimiter=";")
        w.writeheader(); w.writerows(informe)
    print(f"Documentos con detalle histórico: {len(informe)}")
    print(f"Informe: {args.informe}")
    print("Modo: " + ("APLICADO (solo tablas vacías)" if args.aplicar else "SIMULACIÓN; no se modificó PostgreSQL"))


if __name__ == "__main__":
    main()
