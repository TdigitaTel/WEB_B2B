"""Pruebas del resumen fiscal de albaranes sin utilizar OpenAI."""

import unittest
from app.documentos_ia.albaranes import buscar_importes_albaran, aplicar_importes_albaran


class TestAlbaranesValorados(unittest.TestCase):
    def test_tabla_ocr_con_columnas(self):
        texto = (
            "PORTES IMPORTEBRUTO G.F. RAEE B.IMPONIBLE IMPORTEIVA %R.E. IMPORTER.E. IMPORTE TOTAL |\n"
            "0,00 150,00 0,00 150,00 31,50 181,50 |"
        )
        self.assertEqual(buscar_importes_albaran(texto), {
            "base_imponible": "150.00", "iva": "31.50", "importe_total": "181.50",
        })

    def test_encabezado_ausente(self):
        self.assertEqual(buscar_importes_albaran("Materiales\n150,00 31,50 181,50"), {})

    def test_no_cuadra(self):
        texto = "B. IMPONIBLE IMPORTE IVA IMPORTE TOTAL\n150,00 31,50 160,00"
        self.assertEqual(buscar_importes_albaran(texto), {})

    def test_ambiguo(self):
        texto = "B. IMPONIBLE IMPORTE IVA IMPORTE TOTAL\n80,00 20,00 90,00 10,00 100,00"
        self.assertEqual(buscar_importes_albaran(texto), {})

    def test_contradice_total_confirmado(self):
        fila = {"importe_total": "200.00"}
        importes = {"base_imponible": "100.00", "iva": "21.00", "importe_total": "121.00"}
        self.assertFalse(aplicar_importes_albaran(fila, importes))
        self.assertNotIn("base_imponible", fila)

    def test_completar_sin_borrar_otras_incidencias(self):
        fila = {"importe_total": "121.00", "estado": "Clasificado - revisar",
                "motivo": "Falta NIF del cliente"}
        importes = {"base_imponible": "100.00", "iva": "21.00", "importe_total": "121.00"}
        self.assertTrue(aplicar_importes_albaran(fila, importes))
        self.assertEqual(fila["estado"], "Clasificado - revisar")
        self.assertEqual(fila["motivo"], "Falta NIF del cliente")
        self.assertEqual(fila["validacion_importes"], "Cuadra (albarán valorado)")


if __name__ == "__main__":
    unittest.main()
