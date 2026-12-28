"""Pruebas de importación de materiales con un cursor PostgreSQL simulado."""

import csv
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

from app.documentos_ia.detalle_postgres import COLUMNAS, guardar_lineas, leer_lineas


class TestDetallePostgres(unittest.TestCase):
    def crear_csv(self, ruta, filas):
        """Genera un CSV de prueba con las mismas columnas que el exportador."""
        with ruta.open("w", newline="", encoding="utf-8") as archivo:
            escritor = csv.DictWriter(archivo, fieldnames=COLUMNAS, delimiter=";")
            escritor.writeheader()
            escritor.writerows(filas)

    def test_importa_cantidades_y_referencias(self):
        huella = "a" * 64
        fila = dict(sha256=huella, posicion="1", referencia_material="00075",
                    cantidad="2.125", estado_linea="Corroborada")
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "materiales.csv"
            self.crear_csv(ruta, [fila])
            datos = leer_lineas(ruta, {huella})
            valores = dict(zip(COLUMNAS, datos[huella][0]))
            self.assertEqual(valores["referencia_material"], "00075")
            self.assertEqual(valores["cantidad"], Decimal("2.125"))
            cursor = MagicMock()
            cursor.fetchone.return_value = (0, 0, 0)
            self.assertEqual(guardar_lineas(cursor, datos), 1)
            llamadas = [llamada.args for llamada in cursor.execute.call_args_list]
            self.assertEqual(llamadas[1][1], (huella,))
            self.assertIn("COUNT(*)", llamadas[1][0])
            self.assertEqual(llamadas[2][1], (huella,))
            self.assertIn("DELETE FROM bu_documentos_ia_materiales", llamadas[2][0])
            self.assertIn("INSERT INTO bu_documentos_ia_materiales", llamadas[3][0])

    def test_propuestas_invalidas_no_bloquean_otras_modificaciones(self):
        huella = "a" * 64
        filas = [dict(sha256=huella, posicion=str(i), cantidad="40,00", cantidad_propuesta=propuesta)
                 for i, propuesta in enumerate(("40,00", "40 uds", "NaN", "+2.50", "1.234,50"), 1)]
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "materiales.csv"
            self.crear_csv(ruta, filas)
            lineas = leer_lineas(ruta, {huella})[huella]
            valores = [dict(zip(COLUMNAS, l)) for l in lineas]
            self.assertEqual([v["cantidad_propuesta"] for v in valores],
                             [Decimal("40.00"), None, None, Decimal("2.50"), None])
            self.assertTrue(all(v["cantidad"] == Decimal("40.00") for v in valores))
            self.crear_csv(ruta, [dict(sha256=huella, posicion="1", cantidad="40 uds")])
            with self.assertRaisesRegex(ValueError, "Cantidad de material inválida"):
                leer_lineas(ruta, {huella})

    def test_no_borra_detalle_cuando_no_hay_lineas(self):
        cursor = MagicMock()
        self.assertEqual(guardar_lineas(cursor, {}), 0)
        self.assertEqual(cursor.execute.call_count, 1)


    def test_no_reemplaza_detalle_anterior_por_extraccion_parcial(self):
        huella = "a" * 64
        # CSV entrante con una sola línea, frente a tres ya guardadas.
        valores = [None] * len(COLUMNAS)
        valores[COLUMNAS.index("sha256")] = huella
        valores[COLUMNAS.index("posicion")] = 1
        valores[COLUMNAS.index("estado_linea")] = "Corroborada"
        valores[COLUMNAS.index("cantidad")] = Decimal("1")
        cursor = MagicMock()
        cursor.fetchone.return_value = (3, 3, 3)
        self.assertEqual(guardar_lineas(cursor, {huella: [valores]}), 0)
        llamadas = [llamada.args[0] for llamada in cursor.execute.call_args_list]
        self.assertFalse(any("DELETE FROM bu_documentos_ia_materiales" in sql for sql in llamadas))
        self.assertFalse(any("INSERT INTO bu_documentos_ia_materiales" in sql for sql in llamadas))

    def test_no_reemplaza_detalle_si_baja_corrobacion(self):
        huella = "b" * 64
        valores = [None] * len(COLUMNAS)
        valores[COLUMNAS.index("sha256")] = huella
        valores[COLUMNAS.index("posicion")] = 1
        valores[COLUMNAS.index("estado_linea")] = "Revisar"
        valores[COLUMNAS.index("cantidad")] = None
        cursor = MagicMock()
        cursor.fetchone.return_value = (1, 1, 1)
        self.assertEqual(guardar_lineas(cursor, {huella: [valores]}), 0)
        llamadas = [llamada.args[0] for llamada in cursor.execute.call_args_list]
        self.assertFalse(any("DELETE FROM bu_documentos_ia_materiales" in sql for sql in llamadas))

    def test_rechaza_posiciones_duplicadas(self):
        huella = "b" * 64
        fila = dict(sha256=huella, posicion="1")
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "materiales.csv"
            self.crear_csv(ruta, [fila, fila])
            with self.assertRaises(ValueError):
                leer_lineas(ruta, {huella})

    def test_rechaza_linea_sin_cabecera(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "materiales.csv"
            self.crear_csv(ruta, [dict(sha256="c" * 64, posicion="1")])
            with self.assertRaises(ValueError):
                leer_lineas(ruta, {"d" * 64})


if __name__ == "__main__":
    unittest.main()
