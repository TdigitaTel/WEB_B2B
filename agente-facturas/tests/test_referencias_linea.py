from unittest import TestCase
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from app.documentos_ia import materiales as m
from app.documentos_ia.pedidos import version_pedidos
from app.documentos_ia.revisiones import aplicar_linea
from cache_pruebas import preparar_cache_pruebas
class Referencias(TestCase):
    def test_pedido_independiente(self):
        f=dict(clasificacion='factura_proveedor',sha256='a'*64,archivo_original='ejemplo.pdf',destinatario_nif='B15794092')
        ls=[dict(referencia_material='MISMO',posicion=i,estado_linea='Corroborada',cantidad='1',pedido_cliente_linea=p,referencia_albaran=a) for i,(p,a) in enumerate([('P1','AL1'),('P2','AL2'),('','AL3'),('P4',''),('','')],1)]
        with TemporaryDirectory() as tmp:
            db=preparar_cache_pruebas(Path(tmp)/'db')
            self.addCleanup(db.close)
            d=dict(lineas=ls,tabla_completa=True,motivo_detalle='',estado_detalle='Detalle corroborado',version_validacion_pedidos=version_pedidos(f),pedidos_cliente=[dict(referencia='P999',corroborado=True)])
            db.execute(m.SQL_GUARDAR_ANALISIS,(f['sha256'],'modelo',m.VERSION_DETALLE,json.dumps(d),'{}'))
            db.commit()
            m.procesar_materiales([f],Path(tmp),db,'modelo','',0,False,True,False,False)
            self.assertEqual(ls,f['lineas_materiales'])
            aplicar_linea(f['lineas_materiales'][1],dict(pedido_cliente_linea='P55',referencia_albaran='AL55'))
            self.assertEqual(f['lineas_materiales'][0],ls[0])
    def test_wilo(self):
        from app.documentos_ia.wilo import detalle_wilo
        from test_wilo import T,F
        t=T.replace('501479092','Su Ref.: SD / 6.002.368\nNºAlbaran CALB2611145\n501479092')
        ls=detalle_wilo(t,F)['lineas']
        self.assertEqual([(l['pedido_cliente_linea'],l['referencia_albaran']) for l in ls],[('AL / 6.002.367','CALB2611144'),('SD / 6.002.368','CALB2611145')])
    def test_dq(self):
        from app.documentos_ia.dquarzo import leer
        from test_dquarzo import T,F
        t=T.replace('00. NUEVO','Albarán: A1\n00. NUEVO').replace('[PORTES]','Albarán: A2\nPedido: P2\n[PORTES]')
        ls=leer(t,F)['lineas']
        self.assertEqual([(l['pedido_cliente_linea'],l['referencia_albaran']) for l in ls],[('Dquarzo/SO99999','A1'),('P2','A2')])
