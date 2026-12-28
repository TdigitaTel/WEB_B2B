from test_marcas_bu import Marcas as Base
from app.documentos_ia.marcas_reproceso import filtrar
class Pendientes(Base):
    def test_solo_conocidos(self):
        objetos={x*64:x for x in 'abcdef'}
        self.assertEqual(list(filtrar(self.db,objetos,10).values()),['b','e'])
        self.marcar(2)
        self.assertEqual(list(filtrar(self.db,objetos,1).values()),['c'])
        self.assertIn('f',filtrar(self.db,objetos).values())
from test_sincronizacion_sharepoint import Biblioteca, db_prueba, factura, BUZONES, REVISION, guardar_ronda, registrar_cambios, sincronizar
from unittest import TestCase
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path
from app.documentos_ia.revisiones import cargar_ronda, huellas_pendientes_sync
from app.documentos_ia import servidor_revision

class SoloLote(TestCase):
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
            sp.solo_bu={filas[1]["sha256"]}
            with patch('app.documentos_ia.sincronizacion_sharepoint.inventario',side_effect=AssertionError), patch.object(sp,'obtener',wraps=sp.obtener) as obtener:
                r=sincronizar(db,sp,raiz,solo_huellas='cambios',preparar=False)
                self.assertIn(item['id'],[c.args[0] for c in obtener.call_args_list])
            self.assertTrue(r['coincide'],r)
            self.assertEqual(r['procesados'],1)
            self.assertEqual(r['movidos'],0)
            self.assertTrue(huellas_pendientes_sync(db,*cargar_ronda(db)))
