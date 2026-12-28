"""Pruebas de visibilidad de documentos sin conectar a servicios externos."""

from html.parser import HTMLParser
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from app.documentos_ia.filtros_informe import categoria_visibilidad, visible_por_defecto
from app.documentos_ia.informes import generar_informe_html


class ElementosInforme(HTMLParser):
    """Recoge atributos de casillas y filas sin depender de un navegador."""

    def __init__(self):
        super().__init__()
        self.casillas = {}
        self.filas = []
        self.detalles = []
        self.grupos = []

    def handle_starttag(self, tag, attrs):
        atributos = dict(attrs)
        if tag == "input" and atributos.get("class") == "filtro-documento":
            self.casillas[atributos["value"]] = "checked" in atributos
        if tag == "tr" and atributos.get("class") == "grupo-proveedor":
            self.grupos.append(atributos)
        if tag == "tr" and "data-categoria" in atributos:
            self.filas.append(atributos)
        if tag == "tr" and atributos.get("class") == "detalle-inline":
            self.detalles.append(atributos)


def documento(tipo, **cambios):
    """Crea un documento ficticio con una clasificación y estado inicial."""
    fila = {"clasificacion": tipo, "estado": "Clasificado",
            "archivo_original": f"{tipo}.pdf", "numero_documento": tipo}
    fila.update(cambios)
    return fila


class TestFiltrosInforme(unittest.TestCase):
    def test_categorias_predeterminadas(self):
        for tipo in ("factura_proveedor", "albaran_proveedor", "pendiente"):
            with self.subTest(tipo=tipo):
                self.assertTrue(visible_por_defecto(categoria_visibilidad(documento(tipo))))
        for tipo in ("factura_propia", "albaran_propio", "otro"):
            with self.subTest(tipo=tipo):
                self.assertFalse(visible_por_defecto(categoria_visibilidad(documento(tipo))))

    def test_fallos_previos_a_clasificar_no_se_ocultan(self):
        self.assertEqual(categoria_visibilidad(documento("factura_propia", estado="Pendiente")), "pendiente")
        self.assertEqual(categoria_visibilidad(documento("otro", origen_analisis="Error API visual")), "pendiente")
        self.assertEqual(categoria_visibilidad(documento("desconocido")), "pendiente")

    def test_fallo_de_detalle_tiene_prioridad(self):
        for estado_detalle in ("Error al extraer detalle", "Error de lectura de detalle",
                              "Detalle pendiente: límite o API detenida"):
            with self.subTest(estado=estado_detalle):
                self.assertEqual(categoria_visibilidad(documento(
                    "albaran_propio", estado_detalle=estado_detalle)), "pendiente")

    def test_revision_manual_no_cambia_tipo_confirmado(self):
        fila = documento("factura_propia", estado="Clasificado - revisar")
        self.assertEqual(categoria_visibilidad(fila), "factura_propia")

    def test_duplicado_conserva_tipo(self):
        self.assertEqual(categoria_visibilidad(documento(
            "otro", estado="Duplicado contenido")), "otro")

    def test_casillas_y_filas_reales_del_informe(self):
        filas = [documento("factura_proveedor"), documento("albaran_proveedor"),
                 documento("factura_propia", lineas_materiales=[
                     {"referencia_material": "123", "cantidad": "2", "descripcion_material": "Tubo"}
                 ]), documento("albaran_propio"), documento("otro"),
                 documento("pendiente", estado="Pendiente", motivo="PDF ilegible"),
                 documento("factura_propia", numero_documento="F-fallo",
                           estado_detalle="Error de lectura de detalle", motivo_detalle="Error OCR")]
        with TemporaryDirectory() as carpeta:
            informe = generar_informe_html(Path(carpeta), filas, {}).read_text(encoding="utf-8")
        lector = ElementosInforme()
        lector.feed(informe)
        self.assertEqual(lector.casillas, {
            "factura_proveedor": True, "albaran_proveedor": True,
            "factura_propia": False, "albaran_propio": False,
            "pendiente": True, "otro": False, "factura_terceros": True,
        })
        self.assertEqual(len(lector.filas), len(filas))
        visibles = [f for f in lector.filas if "hidden" not in f]
        self.assertEqual(len(visibles), 0)  # Se abre primero el grupo.
        self.assertEqual(sum(f["data-categoria"] == "pendiente" for f in lector.filas), 2)
        self.assertEqual(len([g for g in lector.grupos if "hidden" not in g]), 2)
        self.assertIn("4 de 7 documentos", informe)
        self.assertIn("PDF ilegible", informe)
        self.assertIn("Error OCR", informe)
        self.assertIn("data-atencion=\"true\"", informe)
        self.assertEqual(len(lector.detalles), 1)
        self.assertIn("hidden", lector.detalles[0])

    def test_proveedor_por_nif_contador_unico_y_numero_exacto(self):
        primera = documento("factura_proveedor", emisor_nombre="Proveedor SA",
                            emisor_nif="ESB12345678", numero_documento="F-101", sha256="a"*64)
        segunda = documento("albaran_proveedor", emisor_nombre="PROVEEDOR S.A.",
                            emisor_nif="B12345678", numero_documento="A-200", sha256="b"*64)
        copia = dict(primera, estado="Duplicado contenido")
        with TemporaryDirectory() as carpeta:
            informe = generar_informe_html(Path(carpeta), [primera, segunda, copia], {}).read_text()
        lector = ElementosInforme()
        lector.feed(informe)
        self.assertEqual(len(lector.grupos), 1)
        self.assertEqual(lector.grupos[0]["data-total"], "2")
        self.assertEqual(len({f["data-grupo"] for f in lector.filas}), 1)
        self.assertEqual({f["data-numero"] for f in lector.filas}, {"F-101", "A-200"})
        self.assertIn('Nro. de documento</label>', informe)

    def test_pedido_en_columna_y_busqueda_independiente(self):
        fila = documento("factura_proveedor",
                         numero_documento="PRUEBA-1",
                         pedido_bermudez_impreso="6002411-6002416",
                         pedidos_bermudez_candidatos="6002411 | 6002416",
                         estado_pedidos_bermudez="Referencia compuesta; cotejar en EXIT",
                         lineas_materiales=[{"referencia_material": "123", "cantidad": "2"}])
        with TemporaryDirectory() as carpeta:
            informe = generar_informe_html(Path(carpeta), [fila], {}).read_text(encoding="utf-8")
        self.assertIn('<th>Pedido BU</th>', informe)
        self.assertIn('id="buscar-pedido"', informe)
        self.assertIn('<td class="pedido-bu"><strong title="Referencia compuesta; cotejar en EXIT">6002411-6002416</strong>', informe)
        self.assertIn('data-pedidos="6002411-6002416 | 6002411 | 6002416"', informe)
        self.assertNotIn('<strong>Pedido BU:</strong>', informe)
        self.assertIn('<tr id="materiales-1" class="detalle-inline" hidden', informe)

    def test_estado_unico_y_lista_de_incidencias(self):
        filas = [
            documento("factura_proveedor", numero_documento="F-100",
                      estado_detalle="Revisar detalle",
                      lineas_materiales=[{"estado_linea":"Revisar", "motivo_linea":"Cantidad no corroborada"}]),
            documento("albaran_propio", numero_documento="A-200",
                      estado="Clasificado - revisar", motivo="Fecha no corroborada"),
            documento("factura_proveedor", numero_documento="F-300", estado_detalle="Detalle corroborado",
                      lineas_materiales=[{"referencia_material":"REF1", "cantidad":"1", "estado_linea":"Corroborada"}]),
        ]
        with TemporaryDirectory() as carpeta:
            informe = generar_informe_html(Path(carpeta), filas, {}).read_text(encoding="utf-8")
        lector = ElementosInforme()
        lector.feed(informe)
        self.assertIn("2 documentos requieren atención.", informe)
        self.assertIn("Factura F-100", informe)
        self.assertIn("Albarán A-200", informe)
        self.assertIn("Cantidad no corroborada", informe)
        self.assertEqual(sum(f["data-estado"] == "Incidencia" for f in lector.filas), 2)
        self.assertEqual(sum(f["data-atencion"] == "true" for f in lector.filas), 2)
        self.assertIn("Detalle de factura F-100", informe)
        self.assertIn("Cerrar detalle", informe)
        self.assertNotIn("Materiales (1)", informe)

    def test_informe_sin_documentos_visibles(self):
        with TemporaryDirectory() as carpeta:
            informe = generar_informe_html(Path(carpeta), [documento("otro")], {}).read_text(encoding="utf-8")
        self.assertIn("0 de 1 documentos", informe)
        self.assertIn('<tr id="sin-resultados">', informe)

    def test_aviso_incluye_fallo_de_detalle(self):
        fila = documento("albaran_propio", estado_detalle="Error al extraer detalle")
        with TemporaryDirectory() as carpeta:
            informe = generar_informe_html(Path(carpeta), [fila], {}).read_text(encoding="utf-8")
        self.assertIn("1 documento requiere atención.", informe)
        self.assertNotIn("No hay documentos pendientes de revisión.", informe)


if __name__ == "__main__":
    unittest.main()
