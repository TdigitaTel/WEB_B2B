from unittest import TestCase
from unittest.mock import patch,Mock
from pathlib import Path
from tempfile import TemporaryDirectory
from cache_pruebas import preparar_cache_pruebas
from test_versiones_documento import factura
from app.documentos_ia.revisiones import preparar_revisiones,aplicar_revisiones,guardar_ronda,registrar_cambios
from app.documentos_ia.corroborar_bu import plan,firma,guardar,control
from app.documentos_ia.marcas_reproceso import integrar,marcas
from app.documentos_ia.doble_ia import Ronda,uso_api
from app.documentos_ia.informes import generar_informe_html
from app.documentos_ia.destinos_sharepoint import estado_y_carpeta,PROCESADAS
class TestBu(TestCase):
    def setUp(self):
        self.db=preparar_cache_pruebas(Path(':memory:'))
        self.addCleanup(self.db.close)
        preparar_revisiones(self.db)
        self.f=factura(destinatario_nombre='',observacion_visual='destinatario_nombre: SUMINISTROS BERMUDEZ ULLOA, S.L.',tabla_completa_detalle=False,estado_detalle='Revisar detalle',estado='Clasificado - revisar',motivo='Nombre del destinatario no corroborado')
        self.f['lineas_materiales'][0].update(cantidad='',cantidad_propuesta='12',estado_linea='Revisar',motivo_linea='Cantidad no corroborada')
        self.fs=[self.f,factura('b','2')]
        guardar_ronda(self.db,self.fs,{})
    def vista(self):
        return aplicar_revisiones(self.db,self.fs)[0]
    def dato(self,modo='todo'):
        f=self.vista()
        return dict(firma=[firma(f,plan(f))],valor=[modo])
    def test_todo(self):
        datos=self.dato()
        guardar(self.db,self.fs,self.f,datos)
        f=self.vista()
        self.assertEqual(f['lineas_materiales'][0]['cantidad'],'12')
        self.assertEqual(f['lineas_materiales'][0]['estado_linea'],'Corroborada')
        self.assertTrue(f['tabla_completa_detalle'])
        self.assertTrue(f['destinatario_nombre'])
        self.assertFalse(plan(f))
        self.assertRaises(ValueError,guardar,self.db,self.fs,self.f,datos)
        self.assertEqual(self.db.execute('SELECT DISTINCT sha256 FROM revisiones_manuales').fetchall(),[('a'*64,)])
    def test_individual(self):
        guardar(self.db,self.fs,self.f,self.dato('0'))
        self.assertEqual(len(plan(self.vista())),2)
    def test_html(self):
        with TemporaryDirectory() as d:
            html=generar_informe_html(Path(d),[self.vista()],{}).read_text()
            self.assertIn('Corroborar todo (3)',html)
            self.assertIn('Por corroborar',html)
    def test_vacio(self):
        self.f['lineas_materiales']=[]
        guardar(self.db,self.fs,self.f,self.dato())
        self.assertNotEqual(estado_y_carpeta(self.vista())[2],PROCESADAS)
    def test_otros(self):
        registrar_cambios(self.db,self.f,'',{'clasificacion_manual':'otro'})
        registrar_cambios(self.db,self.f,'',{'reprocesar':'sí'})
        h='a'*64
        filas,fin=integrar(self.db,[dict(self.f,origen_analisis='Error API visual')],self.fs,{h},set(),marcas(self.db))
        self.assertIn(h,fin)
        f=aplicar_revisiones(self.db,filas)[0]
        self.assertEqual(f['clasificacion'],'otro')
        self.assertEqual(estado_y_carpeta(f)[2],PROCESADAS)
    def test_directo(self):
        with patch.dict('os.environ',{'OPENAI_MODEL_FALLBACK':'gpt-6.2-sol'}):
            m=Mock(return_value=({}, {},uso_api({})))
            r=Ronda()
            with patch('app.documentos_ia.doble_ia.motivo',return_value=''):
                r.ejecutar(m,None,'gpt-5.4-mini','',{},'','a'*64,1,reproceso=True)
            self.assertEqual(m.call_count,1)
            self.assertEqual(m.call_args.args[1],'gpt-5.4-mini')
    def test_auto_otro(self):
        self.f.update(clasificacion='otro',estado='Pendiente',origen_analisis='Error API visual',lineas_materiales=[])
        h='a'*64
        filas,fin=integrar(self.db,[dict(self.f,origen_analisis='OpenAI PDF completo')],self.fs,{h},set(),{h:'m1'})
        f=aplicar_revisiones(self.db,filas)[0]
        self.assertEqual(fin,{h:'m1'})
        self.assertEqual(estado_y_carpeta(f)[2],PROCESADAS)
    def test_rollback(self):
        from app.documentos_ia import corroborar_bu as mod
        def fallo(db,fila,l,cambios,en_lote):
            if l:raise ValueError('fallo')
            registrar_cambios(db,fila,l,cambios,en_lote)
        with patch.object(mod,'registrar_cambios',side_effect=fallo):
            self.assertRaises(ValueError,guardar,self.db,self.fs,self.f,self.dato())
        self.assertEqual(self.db.execute('SELECT count(*) FROM revisiones_manuales').fetchone()[0],0)
