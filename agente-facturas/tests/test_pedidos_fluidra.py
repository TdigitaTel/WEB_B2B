from unittest import TestCase
from app.documentos_ia.pedidos import extraer_pedidos_locales, pedidos_para_exit


class TestPedidoFluidra(TestCase):
    def test_su_referencia_en_celda_fiscal(self):
        texto = ('DIRECCION FISCAL          CLIENTE        C.I.F       S.REF.\n'
                 'AVDA. EJEMPLO 1           115785     ESB15794092   EB2706/SX/6.000.667\n')
        fila = dict(clasificacion='factura_proveedor', emisor_nif='A08503930',
                    destinatario_nif='B15794092', emisor_nombre='Fluidra Comercial España SAU')
        pedidos = extraer_pedidos_locales(texto, fila)
        self.assertEqual(len(pedidos), 1)
        pedidos_para_exit(fila, pedidos)
        self.assertEqual(fila['pedido_bermudez_impreso'], 'EB2706/SX/6.000.667')
        self.assertEqual(fila['pedidos_bermudez_candidatos'], '6000667')
        self.assertTrue(pedidos[0]['corroborado'])

    def test_no_confunde_otro_cliente_o_proveedor(self):
        texto = ('CLIENTE  C.I.F  S.REF.\n'
                 '115785 ESB15794092 EB2706/SX/6.000.667\n')
        base = dict(clasificacion='factura_proveedor', emisor_nif='A08503930',
                    destinatario_nif='B15794092')
        self.assertFalse(extraer_pedidos_locales(texto, dict(base, emisor_nif='B12345678')))
        self.assertFalse(extraer_pedidos_locales(texto.replace('B15794092', 'B00000000'), base))
