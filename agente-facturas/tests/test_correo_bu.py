from unittest import TestCase
from unittest.mock import patch,MagicMock
from app.documentos_ia.correo_bu import resumir, consultar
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
from app.documentos_ia.recepcion_outlook import registrar_recepcion
class TestCorreo(TestCase):
    def test_extracto(self):
        self.assertEqual(resumir('Hola,\nAdjunto factura.\nUn saludo\nFirma'),'Adjunto factura.')
        self.assertLessEqual(len(resumir('Linea '*200)),155)
        self.assertEqual(resumir(None),'')
    def test_filtro(self):
        for x in ('Retirada de efectivo','Remesa','Fichas técnicas','Ficha','Extracto bancario'):
            self.assertTrue(motivo(x,[]))
            self.assertFalse(motivo(x+' PEDIDO 12',[]))
            self.assertFalse(motivo(x,[{'name':'FRA123.pdf'}]))
    def test_guardar(self):
        db=MagicMock()
        sp=MagicMock(drive='x',raiz='y')
        registrar_recepcion(db,sp,'a',{'id':'1','subject':'tema','bodyPreview':'Hola, adjunto factura.'},{'id':'2'},'registrado')
        sql,params=db.execute.call_args.args
        self.assertEqual(params[-2:],('tema','adjunto factura.'))
        self.assertEqual(len(params),sql.count('?'))
    def test_origenes(self):
        db=MagicMock()
        db.execute.return_value.fetchall.return_value=[('a','1','','A','Resumen','x')]*2+[('a','2','','B',None,'y')]
        h='a'*64
        with patch('app.documentos_ia.revisiones.cargar_ronda',return_value=([{'sha256':h}],{})),patch('app.documentos_ia.correo_bu.destino',return_value='d'),patch('app.documentos_ia.correo_bu.buzones_configurados',return_value=['a']),patch('app.documentos_ia.correo_bu.token_graph',return_value='t'),patch('app.documentos_ia.correo_bu.solicitar',return_value={'bodyPreview':'Adjunto pedido'}) as leer:
            self.assertEqual([x['resumen'] for x in consultar(db,[h])],['Resumen','Adjunto pedido'])
            leer.assert_called_once()
