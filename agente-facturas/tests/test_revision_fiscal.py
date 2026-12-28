import unittest
from test_revision_manual import factura
from app.documentos_ia.revisiones import aplicar_cabecera

class RevisionFiscal(unittest.TestCase):
    def test_tegasca(self):
        aviso="Importes de la factura sin conciliación: lectura OCR del resumen fiscal"
        for total,extra,estado in [
            ("5184.54","","Clasificado"),
            ("5184.54","; Revisar fecha","Clasificado - revisar"),
            ("5185.54","","Clasificado - revisar")]:
            f=factura()
            f.update(motivo=aviso+extra, numero_documento="A 1887",emisor_nif="B36175727")
            aplicar_cabecera(f,dict(base_imponible="4284.74",iva="899.80",importe_total=total))
            self.assertEqual(f["estado"],estado)
            self.assertEqual(aviso in f["motivo"],total!="5184.54")
            if extra:
                self.assertEqual(f["motivo"],"Revisar fecha")
