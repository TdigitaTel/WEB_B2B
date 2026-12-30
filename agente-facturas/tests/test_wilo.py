from unittest import TestCase
from app.documentos_ia.wilo import detalle_wilo
from app.documentos_ia.materiales import validar_materiales

T="""--- PÁGINA 1 ---
FACTURA Nº FRA2611018
Pag 1 de 1
Su Ref.: AL / 6.002.367
Descripción Cód Arancelario Ctd Neto Unitario Importe Total
Fra.rectificativa s/ FRA2610654:
NºAlbaran CALB2611144
2120644 Yonos MAXO 30/0,5–12 PN10 84137030 1 691,92 691,92
501479092 Portes 1 19,00 19,00"""
F=dict(clasificacion="factura_proveedor",emisor_nif="A80115777",destinatario_nif="B15794092",base_imponible="710.92")

class Wilo(TestCase):
    def test_detalle(self):
        r=validar_materiales(detalle_wilo(T,F),T,F)
        self.assertEqual(r["estado_detalle"],"Detalle corroborado",r)
        self.assertEqual([x["referencia_material"] for x in r["lineas"]],["2120644","501479092"])
        self.assertNotIn("84137030",r["lineas"][0]["descripcion_material"])
        self.assertTrue(any(x["referencia"]=="AL / 6.002.367" for x in r["pedidos_cliente"]))
    def test_incompleto(self):
        self.assertIsNone(detalle_wilo(T.split("501479092")[0],F))
        self.assertIsNone(detalle_wilo(T.replace("1 de 1","1 de 2"),F))
    def test_cache_vacia_sin_api(self):
        from app.documentos_ia import materiales as m
        from app.documentos_ia.revisiones import preparar_revisiones
        from cache_pruebas import preparar_cache_pruebas
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        with TemporaryDirectory() as tmp:
            raiz=Path(tmp)
            db=preparar_cache_pruebas(raiz/"db")
            preparar_revisiones(db)
            fila=dict(F,sha256="b"*64,archivo_original="ejemplo.pdf")
            db.execute(m.SQL_GUARDAR_ANALISIS,(fila["sha256"],"modelo",m.VERSION_DETALLE,'{"lineas":[],"estado_detalle":"Detalle sin líneas"}','{}'))
            db.commit()
            with patch.object(m,"leer_pdf",return_value=(T,"Texto")):
                r=m.procesar_materiales([fila],raiz,db,"modelo","",0,False,True,False,False)
            self.assertEqual(r["llamadas"],0)
            self.assertEqual(fila["cantidad_lineas"],2)
            self.assertEqual(fila["lineas_materiales"][0]["referencia_albaran"],"CALB2611144")
            self.assertTrue(fila["lineas_materiales"][0]["pedido_cliente_linea"])
            db.close()
