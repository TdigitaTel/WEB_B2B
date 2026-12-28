import unittest
import csv,sqlite3
from pathlib import Path
from app.documentos_ia.reglas_correo import instalar,leer,Filtro as FiltroBU
def motivo(asunto,adjuntos):
    db=sqlite3.connect(':memory:')
    try:
        with Path(__file__).with_name('reglas_prueba.csv').open() as f:
            instalar(db,csv.reader(f))
        return FiltroBU(leer(db)).decidir(asunto,adjuntos)[0]
    finally:db.close()
class Filtro(unittest.TestCase):
    def test_excluir(self):
        for s in ['RV: PAGOS','Remesas diciembre','Felicitaciones!','Feliz Año Nuevo','encuesta de satisfacción','Justificante de pago']:
            self.assertTrue(motivo(s,[{'name':'registro.pdf'}]),s)
    def test_proteger(self):
        for s in ['Pagos pedido 45','remesas de facturas','pagos albarán','pago pendiente','tarifario','reimpagos','',None,'Felices fiestas - FRA123','Pagos: abono']:
            self.assertFalse(motivo(s,[]),s)
    def test_adjuntos(self):
        for n in ['FRA2611018.pdf','factura_23.pdf','pedido.pdf','alb-45.pdf','doc.xml','doc.zip']:
            self.assertFalse(motivo('Pagos',[{'name':'pago.pdf'},{'name':n}]),n)

    def test_comerciales(self):
        for asunto in ['TARIFA 2027','Tarifas','Proyecto obra','Proyectos','Cotizacion','Cotizaciones','Lista de precios','Catálogo comercial','Ofertas comerciales']:
            self.assertTrue(motivo(asunto,[{'name':'datos.pdf'}]),asunto)
            for m in ['pedido','factura','albarán','abono']:
                self.assertFalse(motivo(asunto+' '+m,[]))
                self.assertFalse(motivo(asunto,[{'name':m+'_124.pdf'}]))
