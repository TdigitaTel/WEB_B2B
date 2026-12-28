from test_sincronizacion_sharepoint import Biblioteca,db_prueba,factura,BUZONES,REVISION,guardar_ronda,sincronizar,cargar_ronda
from app.documentos_ia.versiones_documento import elegir_version,firma_grupo
from app.documentos_ia.revisiones import aplicar_revisiones
from app.documentos_ia.procedencia import documentos_unicos
from app.documentos_ia.informes import generar_informe_html
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest import TestCase

class Eleccion(TestCase):
    def test_decision(self):
        with TemporaryDirectory() as tmp:
            raiz=Path(tmp)
            db,sp=db_prueba(raiz/'db'),Biblioteca()
            self.addCleanup(db.close)
            filas=[]
            for n in ('uno','dos'):
                item=sp.nuevo(sp.estados[REVISION], n+'.pdf',n.encode())
                h=sp.huella_remota(item)
                db.execute("INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id) VALUES (?,?,?,?)",("drive:root",h,BUZONES[0],item["id"]))
                filas.append(factura(sha256=h,archivo_original=n+'.pdf'))
            filas[0].update(base_imponible='',importe_total='',validacion_importes='Importes incompletos',estado='Clasificado - revisar')
            guardar_ronda(db,filas,{})
            sincronizar(db,sp,raiz,preparar=False)
            firma=firma_grupo(f['sha256'] for f in filas)
            with self.assertRaises(ValueError):
                elegir_version(db,filas,filas[0]['sha256'],firma)
            elegir_version(db,filas,h,firma)
            r=sincronizar(db,sp,raiz,solo_huellas='cambios',preparar=False)
            self.assertEqual(r['fisicos'],{'Clasificado':1,'Duplicado':1})
            raw,meta=cargar_ronda(db)
            finales=aplicar_revisiones(db,raw)
            self.assertEqual([x['sha256'] for x in documentos_unicos(finales)],[h])
            html=generar_informe_html(raiz,finales,meta).read_text()
            for palabra in ['Usar como principal','Ver respaldo','uno.pdf','dos.pdf']:
                self.assertIn(palabra,html)
            self.assertNotEqual(aplicar_revisiones(db,raw+[factura('c')])[0].get('estado_versiones'),'Principal elegida manualmente')
