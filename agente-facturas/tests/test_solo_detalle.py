import sqlite3, unittest, json
from pathlib import Path
from unittest.mock import Mock
from decimal import Decimal
from cache_pruebas import preparar_cache_pruebas
from test_versiones_documento import factura
from app.documentos_ia.solo_detalle import recuperar, VERSION_DETALLE, COLUMNAS, elegible
from app.documentos_ia.revisiones import preparar_revisiones,clave_linea,aplicar_revisiones

class TestDetalle(unittest.TestCase):
    def setUp(self):
        sqlite3.register_adapter(Decimal,str)
        self.db=db=preparar_cache_pruebas(Path(':memory:'))
        self.addCleanup(db.close)
        preparar_revisiones(db)
        db.execute("ATTACH DATABASE ':memory:' AS bu_pipeline")
        db.execute("CREATE TABLE bu_pipeline.bu_documentos_ia(sha256 text)")
        db.execute("CREATE TABLE bu_pipeline.bu_documentos_ia_materiales("+','.join(COLUMNAS)+",PRIMARY KEY(sha256,posicion))")
        self.raw=factura(lineas_materiales=[])
        self.h=self.raw['sha256']
        db.execute("INSERT INTO bu_pipeline.bu_documentos_ia VALUES (?)",(self.h,))
        self.line=dict(factura()['lineas_materiales'][0],posicion=1)
        self.d=dict(lineas=[self.line],tabla_completa=True,estado_detalle='Detalle corroborado')
        self.reader=Mock(modelo='test')
    def cache(self):
        self.db.execute('INSERT INTO analisis VALUES (?,?,?,?,?)',(self.h,'test',VERSION_DETALLE,json.dumps(self.d),'{}'))
    def run_one(self):
        return recuperar(self.db,self.raw,aplicar_revisiones(self.db,[self.raw])[0],self.reader)
    def test_historia(self):
        self.cache()
        self.assertEqual(self.run_one(),'histórico')
        self.assertEqual(self.run_one(),'conservado')
        self.assertEqual(self.db.execute('SELECT count(*) FROM bu_pipeline.bu_documentos_ia_materiales').fetchone()[0],1)
        self.reader.extraer.assert_not_called()
    def test_manual(self):
        self.cache()
        self.db.execute("INSERT INTO revisiones_manuales(sha256,linea,campo,anterior,nuevo,fecha) VALUES (?,?,'cantidad','2','4','2026-12-24')",(self.h,clave_linea(self.line)))
        self.assertEqual(self.run_one(),'histórico')
        self.assertEqual(float(aplicar_revisiones(self.db,[self.raw])[0]['lineas_materiales'][0]['cantidad']),4)
    def test_nuevo(self):
        self.reader.extraer.return_value=self.d,{},'local'
        self.assertEqual(self.run_one(),'local')
        self.assertEqual(self.raw['importe_total'],'375.10')
        self.assertEqual(self.raw['estado'],'Clasificado')
    def test_vacio(self):
        self.reader.extraer.return_value=None,{},'local'
        self.assertEqual(self.run_one(),'sin detalle')
        self.assertEqual(self.raw,factura(lineas_materiales=[]))
    def test_filtro(self):
        self.assertFalse(elegible(self.raw,'11682'))
        self.assertFalse(elegible(factura(clasificacion='otro'),None))
    def test_conflicto(self):
        self.cache()
        self.db.execute("INSERT INTO bu_pipeline.bu_documentos_ia_materiales(sha256,posicion,referencia_material,descripcion_material,pagina,cantidad) VALUES (?,1,'REF1','Material 1','1',9)",(self.h,))
        self.assertEqual(self.run_one(),'PostgreSQL')
        self.assertEqual(self.raw['lineas_materiales'][0]['cantidad'],'9')
    def test_informe(self):
        from app.documentos_ia.informes import generar_informe_html
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as tmp:
            html=generar_informe_html(Path(tmp),[factura(numero='9010388355',lineas_materiales=[]),factura('b','DQ/2026/04216',lineas_materiales=[dict(self.line,posicion=i+1) for i in range(11)])],{}).read_text()
            self.assertIn('0 líneas · Revisar</small>',html)
            self.assertIn('11 líneas</small>',html)
    def test_respaldo(self):
        import hashlib,tempfile
        from app.documentos_ia.solo_detalle import descargar
        sp=Mock()
        sp.obtener.side_effect=[OSError(),{}]
        sp.descargar.side_effect=lambda item,p:p.write_bytes(b'prueba')
        db=Mock()
        db.execute.return_value.fetchall.side_effect=[[('a',)],[('b',)]]
        with tempfile.TemporaryDirectory() as tmp:
            descargar(db,sp,'destino',hashlib.sha256(b'prueba').hexdigest(),Path(tmp)/'a.pdf','9010388355')
            self.assertEqual(sp.obtener.call_count,2)
    def test_ronda_completa(self):
        from app.documentos_ia.revisiones import guardar_ronda,cargar_ronda
        from app.documentos_ia.solo_detalle import ejecutar
        from unittest.mock import patch
        from argparse import Namespace
        self.raw['numero_documento']='DQ/2026/04216'
        guardar_ronda(self.db,[self.raw],{})
        args=Namespace(solo_factura=None,sin_ia=False,max_llamadas=100)
        self.d['lineas']=[dict(self.line,posicion=i+1) for i in range(11)]
        with patch('app.documentos_ia.solo_detalle.Lector.extraer',return_value=(self.d,{},'IA')) as extraer:
            self.assertEqual(ejecutar(self.db,args),0)
            self.assertEqual(ejecutar(self.db,args),0)
            extraer.assert_called_once()
            self.assertEqual(len(cargar_ronda(self.db)[0][0]['lineas_materiales']),11)
    def test_control_cero(self):
        from app.documentos_ia.destinos_sharepoint import estado_y_carpeta,REVISION,PROCESADAS
        for clase in ('factura_proveedor','factura_propia','albaran_proveedor','albaran_propio'):
            f=factura(clasificacion=clase,lineas_materiales=[],fecha_revision_manual='2026',cantidad_lineas=11)
            self.assertEqual(estado_y_carpeta(f)[2],REVISION)
            self.assertIn('0 líneas',estado_y_carpeta(f)[1])
        self.assertEqual(estado_y_carpeta(factura())[2],PROCESADAS)
        for cambio in (dict(cantidad=''),dict(referencia_material='',descripcion_material='')):
            self.assertEqual(estado_y_carpeta(factura(lineas_materiales=[dict(self.line,**cambio)]))[2],REVISION)
    def test_forzar_pdf(self):
        self.cache()
        from app.documentos_ia.solo_detalle import completar_vacios
        from app.documentos_ia.revisiones import guardar_ronda,cargar_ronda
        from unittest.mock import patch
        guardar_ronda(self.db,[self.raw],{})
        with patch('app.documentos_ia.solo_detalle.Lector.extraer',return_value=(self.d,{},'IA')) as extraer:
            completar_vacios(self.db,{self.h:True},4)
            completar_vacios(self.db,{self.h:True},4)
            extraer.assert_called_once()
            self.assertEqual(len(cargar_ronda(self.db)[0][0]['lineas_materiales']),1)
