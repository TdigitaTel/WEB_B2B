import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from app.documentos_ia.detalle_registro_honorarios import leer
from app.documentos_ia import materiales
from app.documentos_ia.revisiones import preparar_revisiones
from cache_pruebas import preparar_cache_pruebas

FILA = {'clasificacion':'factura_proveedor','emisor_nif':'E75660944',
        'sha256':'f'*64,'archivo_original':'ejemplo.pdf'}
TEXTO = '''--- PÁGINA 1 ---
Bases Arancel Descripción Cantidad Honorarios Total
0 dl Servicio de presentación 1 4,000000 € 4,000000 €
0 20 Gestión de trámite 2 2,000000 € 4,000000 €
administrativo
o 21 Anotación registral 6 0,200000 € 1,200000 €
o 23 Revisión de una 5 1,000000 € 5,000000 €
solicitud
o 24 Comprobación de datos 10 1,000000€ 10,000000 €
0 26 Diligencia de archivo E 0,700000 € 0,700000 €
de expedientes
o 25 Gestión de documentos 13 2,000000€ 26,000000€ (*)
(*) Aplicadas reducciones
Importe base total: 50,00 €
--- PÁGINA 2 ---
Protección de datos
'''


class Honorarios(TestCase):
    def test_recupera_tabla_sin_inventar_cantidad_y_marca_revision(self):
        datos = leer(TEXTO, FILA)
        self.assertEqual(len(datos['lineas']),7)
        self.assertEqual(datos['lineas'][1]['descripcion_material'],'Gestión de trámite administrativo')
        self.assertEqual(datos['lineas'][5]['cantidad'],'')
        self.assertEqual(datos['lineas'][5]['cantidad_original'],'E')
        self.assertTrue(all(not x['referencia_material'] for x in datos['lineas']))
        detalle = materiales.validar_materiales(datos,TEXTO,FILA)
        self.assertTrue(all(x['estado_linea']=='Revisar' for x in detalle['lineas']))
        from app.documentos_ia.corroborar_bu import candidatos
        self.assertTrue(all('descripcion_material' in candidatos(x,True) for x in detalle['lineas']))
        self.assertIn('cantidad', candidatos(detalle['lineas'][0],True))
        from app.documentos_ia.revisiones import aplicar_linea
        corregida = dict(detalle['lineas'][0])
        aplicar_linea(corregida, {'descripcion_material':corregida['descripcion_material'], 'cantidad':corregida['cantidad']})
        self.assertEqual(corregida['estado_linea'], 'Corroborada')
        self.assertNotIn('cantidad', candidatos(detalle['lineas'][5],True))
        self.assertFalse(detalle['tabla_completa'])
        self.assertIsNone(leer(TEXTO, dict(FILA,emisor_nif='OTRO')))
        self.assertIsNone(leer(TEXTO.replace('Honorarios Total','Otros Total'), FILA))

    def test_cache_vacia_se_recupera_localmente_sin_llamar_a_ia(self):
        with TemporaryDirectory() as tmp:
            raiz=Path(tmp)
            db=preparar_cache_pruebas(raiz/'db')
            preparar_revisiones(db)
            fila=dict(FILA)
            vacio={'lineas':[], 'estado_detalle':'Detalle sin líneas','tabla_completa':True}
            db.execute(materiales.SQL_GUARDAR_ANALISIS,(fila['sha256'],'modelo',materiales.VERSION_DETALLE,json.dumps(vacio),'{}'))
            db.commit()
            with patch.object(materiales,'leer_pdf',return_value=(TEXTO,'OCR')), patch.object(materiales,'analizar_materiales_ia') as ia:
                resultado=materiales.procesar_materiales([fila],raiz,db,'modelo','',0,False,True,False,False)
            self.assertEqual(resultado['llamadas'],0)
            ia.assert_not_called()
            self.assertEqual(fila['cantidad_lineas'],7)
            self.assertTrue(all(x['estado_linea']=='Revisar' for x in fila['lineas_materiales']))
            self.assertTrue(db.execute("SELECT 1 FROM analisis WHERE version LIKE '%-historico-%'").fetchone())
            db.close()

    def test_respeta_correcciones_manuales(self):
        with TemporaryDirectory() as tmp:
            raiz=Path(tmp)
            db=preparar_cache_pruebas(raiz/'db')
            preparar_revisiones(db)
            fila=dict(FILA)
            previo={'lineas':[], 'estado_detalle':'Detalle sin líneas','tabla_completa':True,'motivo_detalle':'','pedidos_cliente':[]}
            db.execute(materiales.SQL_GUARDAR_ANALISIS,(fila['sha256'],'modelo',materiales.VERSION_DETALLE,json.dumps(previo),'{}'))
            db.execute('INSERT INTO revisiones_manuales (sha256,linea,campo,anterior,nuevo,fecha) VALUES (?,?,?,?,?,?)',
                       (fila['sha256'],'linea-1','cantidad','','3','2026-01-01'))
            db.commit()
            with patch.object(materiales,'leer_pdf',return_value=(TEXTO,'OCR')):
                materiales.procesar_materiales([fila],raiz,db,'modelo','',0,False,True,False,False)
            valor=db.execute('SELECT resultado FROM analisis WHERE sha256=? AND modelo=? AND version=?',
                             (fila['sha256'],'modelo',materiales.VERSION_DETALLE)).fetchone()[0]
            self.assertEqual(json.loads(valor)['lineas'], [])
            self.assertEqual(db.execute('SELECT nuevo FROM revisiones_manuales WHERE sha256=?', (fila['sha256'],)).fetchone()[0], '3')
            db.close()

    def test_extraccion_selectiva_no_llama_openai(self):
        from types import SimpleNamespace
        from app.documentos_ia import solo_detalle
        args=SimpleNamespace(objetos={FILA['sha256']:('item','ejemplo.pdf')},sin_ia=False,max_llamadas=1)
        lector=solo_detalle.Lector(args)
        with patch.object(solo_detalle,'sha256',return_value=FILA['sha256']), \
             patch.object(solo_detalle,'leer_pdf',return_value=(TEXTO,'OCR')), \
             patch.object(solo_detalle,'analizar_materiales_ia') as ia:
            detalle,uso,origen=lector.extraer(None,dict(FILA),FILA['sha256'],Path('/tmp'))
        self.assertEqual(len(detalle['lineas']),7)
        self.assertEqual(origen,'OCR local')
        self.assertEqual(lector.llamadas,0)
        ia.assert_not_called()
