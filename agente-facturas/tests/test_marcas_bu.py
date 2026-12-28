from pathlib import Path
from unittest import TestCase
from tempfile import TemporaryDirectory
from cache_pruebas import preparar_cache_pruebas
from test_versiones_documento import factura
from app.documentos_ia.revisiones import preparar_revisiones,registrar_cambios,aplicar_revisiones,guardar_ronda
from app.documentos_ia.marcas_reproceso import marcas,filtrar,integrar,confirmar
from app.documentos_ia.informes import generar_informe_html

class Marcas(TestCase):
    def setUp(self):
        self.db=preparar_cache_pruebas(Path(':memory:'))
        self.addCleanup(self.db.close)
        preparar_revisiones(self.db)
        self.fs=[factura('a','1'),factura('b','2',lineas_materiales=[]),factura('c','3',clasificacion='otro',tipo_documento='otro'),factura('d','1'),factura('e','5',clasificacion='pendiente',tipo_documento='desconocido')]
        guardar_ronda(self.db,self.fs,{})
    def marcar(self,i,v='sí'):
        registrar_cambios(self.db,self.fs[i],'',{'reprocesar':v})
    def elegidos(self):
        return {k[0] for k in filtrar(self.db,{x*64:x for x in 'abcdef'})}
    def test_seleccion(self):
        self.assertEqual(self.elegidos(),set('bef'))
        for i in [0,2,3]:self.marcar(i)
        self.assertEqual(self.elegidos(),set('abcdef'))
        self.marcar(0,'no')
        self.assertEqual(self.elegidos(),set('bcdef'))
    def test_sin_marca(self):
        registrar_cambios(self.db,self.fs[0],'',{'numero_documento':'123'})
        self.assertFalse(marcas(self.db))
    def test_html(self):
        self.marcar(3)
        f=aplicar_revisiones(self.db,self.fs)
        with TemporaryDirectory() as tmp:
            html=generar_informe_html(Path(tmp),f,{}).read_text()
            self.assertIn('value="reprocesar" data-valor="sí" data-modo="booleano"',html)
            self.assertIn('Reproceso solicitado',html)
    def test_error(self):
        self.marcar(0)
        rows,fin=integrar(self.db,[dict(self.fs[0],origen_analisis='Error API visual')],self.fs,{'a'*64},set(),marcas(self.db))
        self.assertEqual(rows,self.fs)
        self.assertFalse(fin)
        self.assertTrue(marcas(self.db))
    def test_exito(self):
        self.marcar(0)
        h='a'*64
        rows,fin=integrar(self.db,[dict(self.fs[0],origen_analisis='OpenAI PDF completo')],self.fs,{h},{h},marcas(self.db))
        self.assertEqual(len(rows),5)
        self.assertIn(h,fin)
        confirmar(self.db,fin)
        self.assertFalse(marcas(self.db))
    def test_nueva_solicitud(self):
        self.marcar(0)
        antes=marcas(self.db)
        self.marcar(0)
        confirmar(self.db,antes)
        self.assertTrue(marcas(self.db))
