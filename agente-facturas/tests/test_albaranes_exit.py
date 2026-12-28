from unittest import TestCase
from test_clasificar_documentos_ia import plantilla_propia
from app.documentos_ia.reglas_locales import reconocer_plantilla_bu, completar_lineas_exit, albaranes_exit

class AlbaranesExit(TestCase):
    def test_rectificativa(self):
        texto=plantilla_propia().replace("FACTURA 123456789","Factura: R 402").replace("REFERENCIA     DESCRIPCIÓN","Factura Rectificada: FV / 10784 de fecha 30/11/2026\nREFERENCIA     DESCRIPCIÓN").replace("ALBARAN R-12345 FECHA 05/06/2025","Albarán: AL / 682.023.960 : 22/12/2026")
        f=reconocer_plantilla_bu(texto)
        self.assertEqual(f["numero_documento"],"R 402")
        self.assertEqual(f["tipo_documento"],"factura_rectificativa")
        self.assertEqual(f["numeros_albaran"],"AL / 682.023.960")
        f["lineas_materiales"]=[dict(cantidad="-2"),dict(cantidad="-4")]
        completar_lineas_exit(f)
        self.assertEqual([(l['cantidad'],l['referencia_albaran']) for l in f['lineas_materiales']],[('-2','AL / 682.023.960'),('-4','AL / 682.023.960')])

    def test_varios(self):
        refs=albaranes_exit("ALBARAN: AL/682023960 : 22/12/2026\nAlbarán: AL / 682.023.961 : 21/12/2026")
        self.assertEqual(len(refs),2)
        f=dict(clasificacion="factura_propia",numeros_albaran=" | ".join(refs),lineas_materiales=[{}])
        completar_lineas_exit(f)
        self.assertEqual(f["lineas_materiales"],[{}])
        f.update(numeros_albaran=refs[0],lineas_materiales=[dict(referencia_albaran='manual')])
        completar_lineas_exit(f)
        self.assertEqual(f["lineas_materiales"][0]['referencia_albaran'],'manual')
