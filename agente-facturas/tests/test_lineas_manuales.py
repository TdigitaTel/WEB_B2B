import tempfile
import unittest
from pathlib import Path
from test_revision_manual import factura
from cache_pruebas import preparar_cache_pruebas
from app.documentos_ia import revisiones as r, lineas_manuales as lm
from app.documentos_ia.servidor_revision import regenerar

class Lineas(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=preparar_cache_pruebas(self.root/'p.db')
        self.addCleanup(self.db.close)
        r.preparar_revisiones(self.db)
        self.f=factura()
        r.guardar_ronda(self.db,[self.f],{})

    def leer(self):
        return r.aplicar_revisiones(self.db,[self.f])[0]

    def cambio(self,accion,clave='',**datos):
        datos.setdefault('version',lm.version(self.leer()))
        lm.registrar(self.db,self.f,accion,clave,datos)

    def alta(self):
        self.cambio('alta',posicion='1',pagina='2',cantidad='2,50',descripcion_material='Grifo')

    def test_insertar_editar_restaurar(self):
        self.alta()
        a,b=self.leer()['lineas_materiales']
        self.assertEqual([a['posicion'],b['posicion']],[1,2])
        for x in (a,b):
            r.registrar_cambios(self.db,self.f,x['clave_revision'],{'cantidad':'3'})
        clave=a['clave_revision']
        self.cambio('eliminar',clave)
        self.assertEqual(self.leer()['lineas_materiales'][0]['descripcion_material'],'Tubo')
        self.cambio('restaurar',clave)
        self.assertFalse(self.leer()['tabla_completa_detalle'])
        r.registrar_cambios(self.db,self.f,'',{'tabla_completa_detalle':'sí'})
        self.assertEqual(self.leer()['estado_detalle'],'Detalle corroborado')
        self.assertEqual([float(l['cantidad']) for l in self.leer()['lineas_materiales']],[3,3])

    def test_baja_unica(self):
        clave=self.leer()['lineas_materiales'][0]['clave_revision']
        self.cambio('eliminar',clave)
        self.assertEqual(self.leer()['lineas_materiales'],[])
        regenerar(self.db,self.root)
        html=(self.root/'informe_procesamiento.html').read_text()
        for texto in ('Añadir línea','Restaurar'):
            self.assertIn(texto,html)
        self.cambio('restaurar',clave)
        self.assertEqual(len(self.leer()['lineas_materiales']),1)

    def test_validacion(self):
        v=lm.version(self.leer())
        with self.assertRaises(ValueError):
            self.cambio('alta',cantidad='abc',pagina='1',posicion='1',descripcion_material='X')
        self.alta()
        with self.assertRaises(ValueError):
            self.cambio('alta',version=v,cantidad='1',pagina='1',posicion='1',descripcion_material='X')
        regenerar(self.db,self.root)
        self.assertIn('Grifo',(self.root/'informe_procesamiento.html').read_text())

    def test_reextraccion(self):
        self.alta()
        self.f['lineas_materiales'].append(dict(posicion=2,pagina='2',cantidad='2.5',descripcion_material='Grifo'))
        self.assertEqual(len(self.leer()['lineas_materiales']),2)
