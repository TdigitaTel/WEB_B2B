from unittest import TestCase
from pathlib import Path
from app.documentos_ia.dquarzo import leer,perfil,conciliar
from app.documentos_ia.materiales import guardar_detalle_conjunto
from cache_pruebas import preparar_cache_pruebas
import json
F=dict(emisor_nif='B73974354',destinatario_nif='B15794092',clasificacion='factura_proveedor',base_imponible='45.00')
T="""--- PÁGINA 1 ---
B73974354 ESB15794092
Factura DQ/2027/09999
Descripción Cantidad Precio unitario Impuestos Importe
Pedido: Dquarzo/SO99999
00. NUEVO ARTÍCULO (90x110, 3,00 Unidad 15,00 21% B 45,00 €
BLANCO)
--- PÁGINA 2 ---
Descripción Cantidad Precio unitario Impuestos Importe
[PORTES] TRANSPORTE 1,00 Unidad 0,00 21% B 0,00 €
Importe base 45,00 €"""
class Prueba(TestCase):
    def test_otro(self):
        d=leer(T,F)
        self.assertEqual(len(d['lineas']),2)
        self.assertEqual(d['lineas'][1]['pedido_cliente_linea'],'Dquarzo/SO99999')
        self.assertEqual(d['lineas'][0]['cantidad'],'3.00')
    def test_rechazo(self):
        self.assertIsNone(leer(T.replace('15,00','16,00'),F))
        self.assertIsNone(leer(T,dict(F,emisor_nif='B12345678')))
        self.assertIsNone(leer(T.replace('Importe base','Otro'),F))
    def test_memoria(self):
        self.assertIn('formato_tabla',perfil(T))
        self.assertNotIn('SO99999',str(perfil(T)))
    def test_extraccion(self):
        db=preparar_cache_pruebas(Path(':memory:'))
        self.addCleanup(db.close)
        self.assertTrue(guardar_detalle_conjunto(db,'a'*64,'prueba',{},T,F))
        self.assertEqual(len(json.loads(db.execute('select resultado from analisis').fetchone()[0])['lineas']),2)
    def test_conflicto(self):
        ls=leer(T,F)['lineas']
        self.assertTrue(conciliar([dict(ls[0],cantidad='5')],ls))
        self.assertEqual(ls[0]['estado_linea'],'Revisar')
