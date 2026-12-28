from unittest import TestCase
from app.documentos_ia import pedidos

class Grohe(TestCase):
    def setUp(self):
        self.fila=dict(emisor_nombre="GROHE España, S.A.",destinatario_nif="B15794092",clasificacion="factura_proveedor")
        self.texto="Su Ref. 6000876/sd del 16.12.26,  N. nº pedido 10211550"

    def test_literal_y_exit(self):
        f=self.fila
        ps=pedidos.validar_pedidos_cliente([], self.texto,"10211550",fila=f)
        pedidos.pedidos_para_exit(f,ps)
        self.assertEqual(f["pedido_bermudez_impreso"],"6000876/sd")
        self.assertEqual(f["pedido_propuesto"],"")
        self.assertEqual(f["pedidos_bermudez_candidatos"],"6000876")
        self.assertEqual(pedidos.referencia_visible(f,f["pedido_bermudez_impreso"]),"SD/6.000.876")

    def test_otro(self):
        self.assertFalse(pedidos.extraer_pedidos_locales(self.texto,{"emisor_nombre":"Tercero"}))

    def test_varios(self):
        ps=pedidos.extraer_pedidos_locales(self.texto+"\nSu Ref.: 6.002.400 / AL",self.fila)
        self.assertEqual([p["referencia"] for p in ps],["6000876/sd","6.002.400 / AL"])
