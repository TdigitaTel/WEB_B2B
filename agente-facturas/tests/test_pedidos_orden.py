"""Casos de compra BU con orden, referencia externa y miles impresos."""
from unittest import TestCase
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from app.documentos_ia import materiales, configuracion
from cache_pruebas import preparar_cache_pruebas
from app.documentos_ia import pedidos

class TestPedidosOrden(TestCase):
    def fila(self, **cambios):
        fila = dict(clasificacion="factura_proveedor", destinatario_nif="B15794092")
        fila.update(cambios)
        return fila

    def comprobar(self, texto, literal, candidato, **cambios):
        fila = self.fila(**cambios)
        pedidos.pedidos_para_exit(fila,pedidos.validar_pedidos_cliente([],texto))
        self.assertEqual(fila["pedido_bermudez_impreso"],literal)
        self.assertEqual(fila["pedidos_bermudez_candidatos"],candidato)
        return fila

    def test_orden_numero_puntos(self):
        self.comprobar("ORD. Nº: AL / 6.002.365","AL / 6.002.365","6002365")

    def test_aliaxis_orden_seguida_de_identificador_largo(self):
        self.comprobar("ORD. Nº: AL / 6.002.365 - 1000353697",
                       "AL / 6.002.365", "6002365")
        self.comprobar("Referencia pedido: AL / 6.002.365 - 1000353697",
                       "AL / 6.002.365", "6002365")
        # No recortar como si fuera un identificador externo otro pedido BU.
        self.comprobar("Pedido de compra: 6002411-6002416",
                       "6002411-6002416", "6002411 | 6002416")

    def test_referencia_cliente_kassandra(self):
        for texto in ("Ref.Cliente.. SD/6.000.878", "Ref. Cliente: SD/6.000.878.",
                      "Ref.Cliente.. SD/6000878"):
            with self.subTest(texto=texto):
                literal = "SD/6000878" if texto.endswith("6000878") else "SD/6.000.878"
                self.comprobar(texto, literal, "6000878")
        self.comprobar("Ref.Cliente.. 8120244", "", "")
        self.comprobar("Ref.Cliente..    Cod. Cliente: 8120244", "", "")
        self.comprobar("Ref.Cliente.. SD/6.000.878ABC", "", "")
        self.comprobar("Ref.Cliente..", "", "")

    def test_numero_pedido_potermic(self):
        self.comprobar("Nº PEDIDO: AL/6.002.148.","AL/6.002.148","6002148")

    def test_pedido_compra_potermic_en_albaran_por_nombre(self):
        f=self.comprobar("N.º pedido compra  SX/6.000.670 RESTOS","SX/6.000.670","6000670",
                        clasificacion="pendiente",destinatario_nif="",destinatario_nombre="BERMUDEZ ULLOA SANXENXO")
        self.assertIn("revisar identidad", f["estado_pedidos_bermudez"])

    def test_documento_externo_y_pedido_interno_distintos(self):
        self.comprobar("No. documento externo  AL-6.002.368\nNo. Pedido. SO2609324",
                       "AL-6.002.368","6002368")

    def test_generico_no_confirma_numero_interno_o_cliente(self):
        for texto in ("ORD. Nº: SO2609324","Nº PEDIDO: 6002148","ORD. Nº: 8120244",
                      "ORD. Nº: AL/6002365ABC","ORD. Nº: AL/6.002.365.1"):
            with self.subTest(texto=texto):
                self.comprobar(texto,"","")
        self.comprobar("ORD. Nº: AL / 6.002.365","","",codigo_cliente="AL6002365")

    def test_dos_extremos_sin_inventar_intermedios(self):
        self.comprobar("Pedido de compra: 6.002.365-6.002.369",
                       "6.002.365-6.002.369","6002365 | 6002369")

    def test_normalizacion_preserva_literal_ceros_y_prefijo(self):
        self.assertEqual(pedidos.normalizar_referencia_pedido("AL / 6.002.365"),"AL/6002365")
        self.assertEqual(pedidos.numeros_pedido("AL/0001234"),["0001234"])

    def test_no_asigna_a_documento_propio(self):
        f=self.fila(clasificacion="factura_propia")
        pedidos.pedidos_para_exit(f,pedidos.extraer_pedidos_locales("ORD. Nº: AL / 6.002.365"))
        self.assertEqual(f["estado_pedidos_bermudez"],"No aplica")

    def test_pendiente_reprocesa_pedido_local_sin_api(self):
        with TemporaryDirectory() as carpeta:
            raiz = Path(carpeta)
            fila = self.fila(clasificacion="pendiente", destinatario_nif="",
                             destinatario_nombre="BERMUDEZ ULLOA SANXENXO",
                             sha256="a"*64, archivo_original="potermic.pdf", estado="Pendiente")
            db = preparar_cache_pruebas(raiz / "estado.sqlite3")
            try:
                with patch.object(materiales, "leer_pdf",
                                  return_value=("Nº PEDIDO: AL/6.002.148", "Texto PDF")), \
                     patch.object(materiales, "analizar_materiales_ia") as ia:
                    resultado = materiales.procesar_materiales([fila], raiz, db,
                        configuracion.MODELO_PREDETERMINADO, "", 0, False, True, False, False)
                ia.assert_not_called()
                self.assertEqual(resultado["llamadas"], 0)
                self.assertEqual(fila["estado"], "Pendiente")
                self.assertEqual(fila["pedidos_bermudez_candidatos"], "6002148")
            finally:
                db.close()
