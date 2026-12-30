from test_sincronizacion_sharepoint import Biblioteca, db_prueba, factura, BUZONES, REVISION, guardar_ronda, registrar_cambios, sincronizar
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from app.documentos_ia.revisiones import cargar_ronda, huellas_pendientes_sync
from app.documentos_ia import servidor_revision

class Cambios(TestCase):
    def test_solo_modificados(self):
        with TemporaryDirectory() as tmp:
            raiz=Path(tmp)
            db,sp=db_prueba(raiz/'db'),Biblioteca()
            self.addCleanup(db.close)
            filas=[]
            for n in ('uno','dos'):
                item=sp.nuevo(sp.estados[REVISION], n+'.pdf',n.encode())
                h=sp.huella_remota(item)
                db.execute("INSERT INTO cola_sharepoint(destino,sha256,buzon,item_id) VALUES (?,?,?,?)",("drive:root",h,BUZONES[0],item["id"]))
                filas.append(factura(sha256=h,archivo_original=n+'.pdf',numero_documento=n,clasificacion="pendiente",tipo_documento="desconocido",estado="Pendiente"))
            guardar_ronda(db,filas,{})
            sincronizar(db,sp,raiz,preparar=False)
            registrar_cambios(db,filas[0],"",{"clasificacion_manual":"otro"})
            with patch('app.documentos_ia.sincronizacion_sharepoint.inventario',side_effect=AssertionError), patch.object(sp,'obtener',wraps=sp.obtener) as obtener:
                r=sincronizar(db,sp,raiz,solo_huellas='cambios',preparar=False)
                self.assertNotIn(item['id'],[c.args[0] for c in obtener.call_args_list])
            self.assertTrue(r['coincide'],r)
            self.assertEqual(r['procesados'],1)
            self.assertEqual(r['movidos'],1)
            self.assertFalse(huellas_pendientes_sync(db,*cargar_ronda(db)))
            with patch('app.documentos_ia.sincronizacion_sharepoint.conectar_sync',side_effect=AssertionError):
                self.assertEqual(servidor_revision.sincronizar_editor(db,raiz)['procesados'],0)
            registrar_cambios(db,filas[0],"",{"clasificacion_manual":"automatica"})
            from app.documentos_ia import sincronizacion_sharepoint as sync
            original=sync.inventario_cambios
            def durante(*args):
                registrar_cambios(db,filas[1],"",{"clasificacion_manual":"otro"})
                return original(*args)
            with patch.object(sync,"inventario_cambios",side_effect=durante):
                r=sincronizar(db,sp,raiz,solo_huellas='cambios',preparar=False)
            self.assertTrue(r['coincide'],r)
            self.assertEqual(huellas_pendientes_sync(db,*cargar_ronda(db)),{filas[1]['sha256']})
            with patch.object(sp,'trasladar_pdf',side_effect=RuntimeError("Fallo remoto")):
                r=sincronizar(db,sp,raiz,solo_huellas='cambios',preparar=False)
            self.assertFalse(r['coincide'])
            self.assertEqual(r['revisiones_pendientes'],1)
            db.close()
