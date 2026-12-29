import os
from unittest import TestCase
from unittest.mock import patch, Mock
from pathlib import Path
from tempfile import TemporaryDirectory
from test_extraccion_unificada import documento_ficticio, preparar_cache_pruebas, pipeline,cabeceras
from app.documentos_ia.doble_ia import Ronda,ErrorAPI,uso_api,motivo,mejora
@patch.dict(os.environ,{'OPENAI_MODEL_FALLBACK':'gpt-6.2-sol'})
class Doble(TestCase):
    def setUp(self):
        self.texto,d=documento_ficticio()
        u=uso_api({'usage':{'input_tokens':100,'output_tokens':20,'total_tokens':120}})
        self.a=(d['cabecera'],dict(d['detalle'],lineas=[],tabla_completa=False),u)
        self.b=(d['cabecera'],d['detalle'],u)
    def runia(self,m,n=1):
        self.r=Ronda()
        return self.r.ejecutar(m,None,'gpt-5.4-mini','',{},self.texto,'a'*64,n)
    def test_segundo(self):
        with patch('app.documentos_ia.doble_ia.motivo',return_value='Documento sin identificar'):
            a,b,u,m,i=self.runia(Mock(side_effect=[self.a,self.b]))
        self.assertEqual((len(b['lineas']),m,len(i),u['tokens_total']),(1,'gpt-6.2-sol',2,240))
        self.assertEqual(self.r.coste_total('gpt-5.4-mini',u),'0.00056500')
    def test_peor(self):
        self.assertEqual(self.runia(Mock(side_effect=[self.b,self.a]))[3],'gpt-5.4-mini')
    def test_presupuesto(self):
        self.assertEqual(len(self.runia(Mock(return_value=self.a),0)[4]),1)
    def test_prohibido(self):
        with patch('app.documentos_ia.doble_ia.motivo',return_value='Documento sin identificar'):
            self.assertEqual(self.runia(Mock(side_effect=[self.a,ErrorAPI('403',detener=True)]))[3],'gpt-5.4-mini')
        self.assertTrue(self.r.desactivado)
    def test_solo_escalar_si_no_identifica(self):
        self.assertEqual(motivo({'clasificacion':'pendiente'},{}),'Documento sin identificar')
        self.assertEqual(motivo({'clasificacion':'factura_proveedor'},{}),'Proveedor sin identificar')
        self.assertFalse(motivo({'clasificacion':'factura_proveedor','emisor_nombre':'Proveedor','estado':'Clasificado - revisar'}, {'lineas':[]}))
        self.assertFalse(motivo({'clasificacion':'otro'},{}))
    def test_ok(self):
        f=dict(estado='Clasificado',clasificacion='factura_proveedor',emisor_nombre='a',emisor_nif='b')
        t=dict(lineas=[dict(estado_linea='Corroborada')],tabla_completa=True)
        self.assertFalse(motivo(f,t))
        with patch('app.documentos_ia.doble_ia.evaluar',return_value=(f,t)):
            self.assertEqual(len(self.runia(Mock(return_value=self.b))[4]),1)
    def test_integracion(self):
        with TemporaryDirectory() as carpeta:
            raiz=Path(carpeta)
            ent=raiz/'entrada'
            ent.mkdir()
            for nombre in ['a.pdf','b.pdf']:(ent/nombre).write_bytes(b'prueba')
            with patch.object(pipeline,'preparar_cache',preparar_cache_pruebas),patch.object(cabeceras,'leer_pdf',return_value=(self.texto,'PDF')),patch.object(cabeceras,'analizar_documento_completo',side_effect=[self.a,self.b]) as m,patch('app.documentos_ia.doble_ia.motivo',return_value='Documento sin identificar'):
                r=pipeline.procesar(ent,raiz/'salida','gpt-5.4-mini','prueba',2,pdf_visual=True,detalle_materiales=True)
                self.assertEqual(m.call_count,2)
                self.assertEqual(r['llamadas_api_intentadas'],2)
                self.assertEqual(r['coste_estimado_usd'],'0.00056500')
                self.assertGreater(r['lineas_materiales'],0)
