"""Prueba los tipos, las advertencias y la importación sin servidor PostgreSQL.

Se simula psycopg para comprobar llamadas y parámetros SQL. Las pruebas no
representan una ejecución contra el servidor real de la empresa.
"""
import csv
import importlib.util
import os
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, patch

RUTA = Path(__file__).resolve().parents[1] / "app" / "importar_documentos_ia.py"
spec = importlib.util.spec_from_file_location("importador", RUTA)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def factura(**cambios):
    """Crea una factura sintética con base conciliada y revisión pendiente."""
    fila = dict(sha256="a" * 64, archivo_original="correo/prueba.pdf",
                tipo_documento="factura", clasificacion="factura_proveedor",
                estado="Clasificado - revisar",
                fecha_documento="2026-01-01", numero_documento="00123",
                codigo_cliente="00001", base_imponible="100.00", iva="21.00",
                importe_total="121.00", moneda="EUR",
                validacion_importes="Cuadra (base conciliada; concepto por confirmar)",
                motivo="Base conciliada; confirmar su concepto",
                diagnostico_importes="Etiqueta ambigua en página 1",
                origen_base_imponible="Conciliada con cifra del PDF",
                origen_analisis="Cache visual + validación local")
    fila.update(cambios)
    return fila


class TestImportarDocumentos(unittest.TestCase):
    """Comprueba que el dato y la incertidumbre viajan juntos a PostgreSQL."""

    def test_tipos_y_evidencia(self):
        datos = dict(zip(mod.COLUMNAS, mod.campos_documento(factura())))
        self.assertEqual(datos["base_imponible"], Decimal("100.00"))
        self.assertEqual(datos["fecha_documento"], date(2026, 1, 1))
        self.assertEqual(datos["codigo_cliente"], "00001")
        self.assertEqual(datos["numero_documento"], "00123")
        self.assertEqual(datos["estado"], "Clasificado - revisar")
        self.assertIn("Conciliada", datos["origen_base_imponible"])
        self.assertEqual(datos["diagnostico_importes"], "Etiqueta ambigua en página 1")

    def test_compatibilidad_csv_anterior(self):
        fila = factura()
        del fila["origen_base_imponible"]
        del fila["diagnostico_importes"]
        datos = dict(zip(mod.COLUMNAS, mod.campos_documento(fila)))
        self.assertIsNone(datos["origen_base_imponible"])
        self.assertIsNone(datos["diagnostico_importes"])

    def test_rechaza_hash_e_importes_invalidos(self):
        with self.assertRaises(ValueError):
            mod.campos_documento(factura(sha256="incorrecto"))
        for valor in ("NaN", "Infinity", "0.001", "10000000000000000"):
            with self.subTest(valor=valor), self.assertRaises(ValueError):
                mod.campos_documento(factura(iva=valor))

    def test_parametros_sql_y_duplicado_de_contenido(self):
        """Un mismo hash genera un documento y dos fuentes, sin SQL dinámico
        procedente del contenido del CSV; la migración añade las evidencias."""
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "registro.csv"
            primera = factura()
            copia = factura(archivo_original="otro/prueba.pdf", estado="Duplicado contenido")
            with ruta.open("w", encoding="utf-8-sig", newline="") as f:
                escritor = csv.DictWriter(f, fieldnames=list(primera), delimiter=";")
                escritor.writeheader()
                escritor.writerows([primera, copia])
            psycopg = MagicMock()
            cursor = psycopg.connect.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
            with patch.dict(sys.modules, {"psycopg": psycopg}), patch.dict(os.environ,
                    {"DATABASE_URL": "postgresql+psycopg://user:prueba@db:5432/bu_mail"}):
                n = mod.importar(ruta, "prueba@example.invalid")
            self.assertEqual(n, 1)
            llamadas = [llamada.args for llamada in cursor.execute.call_args_list]
            migracion = [a for a in llamadas if a[0].startswith("ALTER TABLE")][0][0]
            self.assertIn("ADD COLUMN IF NOT EXISTS origen_base_imponible", migracion)
            self.assertIn("ADD COLUMN IF NOT EXISTS diagnostico_importes", migracion)
            documentos = [a for a in llamadas if a[0].startswith("INSERT INTO bu_documentos_ia (")]
            fuentes = [a for a in llamadas if a[0].startswith("INSERT INTO bu_documentos_ia_fuentes")]
            self.assertEqual(len(documentos), 1)
            self.assertEqual(len(fuentes), 2)
            valores = dict(zip(mod.COLUMNAS, documentos[0][1]))
            self.assertEqual(valores["estado"], "Clasificado - revisar")
            self.assertIn("Conciliada", valores["origen_base_imponible"])
            self.assertIn("ON CONFLICT (sha256)", documentos[0][0])

    def test_csv_incorrecto_no_intenta_conectar(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "otro.csv"
            ruta.write_text("fecha;nombre\n2026-01-01;Prueba\n", encoding="utf-8")
            psycopg = MagicMock()
            with patch.dict(sys.modules, {"psycopg": psycopg}), patch.dict(os.environ,
                    {"DATABASE_URL": "postgresql://test@db:5432/bu_mail"}):
                with self.assertRaises(ValueError):
                    mod.importar(ruta, "prueba@example.invalid")
                psycopg.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
