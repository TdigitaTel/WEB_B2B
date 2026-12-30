from unittest import TestCase
from app.documentos_ia.productos_qp import corregir
T='QP03051986001 SUMINISTROS BERMUDEZ ULLOA B15794092 FACTURA 51.986 CIF A 96335203'
class TestQP(TestCase):
    def test_identidad(self):
        f=dict(numero_documento='51.986',lineas_materiales=[dict(cantidad='4')])
        self.assertTrue(corregir(f,T))
        self.assertEqual(f['emisor_nif'],'A96335203')
        self.assertEqual(f['lineas_materiales'],[dict(cantidad='4')])
        self.assertEqual(f['estado'],'Clasificado - revisar')
    def test_conflictos(self):
        for datos in (dict(emisor_nif='A00000000'),dict(destinatario_nif='A00000000'),dict(clasificacion='otro')):
            self.assertFalse(corregir(dict(numero_documento='51.986',**datos),T))
    def test_sin_cif(self):
        self.assertFalse(corregir(dict(numero_documento='51.986'),T.split('CIF')[0]))
    def test_futura(self):
        f=dict(numero_documento='88.123')
        self.assertTrue(corregir(f,T.replace('51.986','88.123')))
