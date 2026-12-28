import os,json,tempfile,unittest
from unittest.mock import patch
from pathlib import Path
from app.documentos_ia import traza
from app.documentos_ia.sharepoint_graph import SharePoint

class Registro(unittest.TestCase):
    def test_log(self):
        with tempfile.TemporaryDirectory() as carpeta, patch.dict(os.environ,BU_LOG_DIR=carpeta):
            pdf = Path(carpeta)/'a.pdf'
            pdf.write_bytes(b'prueba')
            llamadas = []
            @traza.reutilizar_texto
            def leer(*args):
                llamadas.append(args)
                return "secreto"
            @traza.operacion("Graph")
            def solicitar(url):
                raise ValueError(url)
            @traza.registrar
            def proceso():
                leer(pdf)
                leer(pdf)
                leer(pdf,True)
                with self.assertRaises(ValueError):
                    solicitar('https://secreto')
                return 0
            proceso()
            self.assertEqual(len(llamadas),2)
            datos=next(Path(carpeta).glob('*.jsonl')).read_text()
            self.assertNotIn('secreto',datos)
            filas=list(map(json.loads,datos.splitlines()))
            self.assertEqual([f['evento'] for f in filas],['inicio','reuso','operacion','error','fin'])
            self.assertIn('Graph',filas[-1]['tiempos_s'])

    def test_ciclo(self):
        class Falso:
            def graph(self,ruta):
                return {'value':[], '@odata.nextLink':ruta}
        with self.assertRaisesRegex(RuntimeError,'ya recorrida'):
            list(SharePoint.listar(Falso(),'/pag'))
