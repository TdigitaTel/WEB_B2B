from app.invoices.classifier import destination,safe_part
from app.invoices.extractor import extract_fields

def test_destination():
    path,name=destination({'tax_id':'B12345678','invoice_number':'F-22','date':'2026-12-17'},'factura.pdf')
    assert path=='01. Procesadas/B12345678/2026'
    assert name.startswith('2026-12-17_F-22')

def test_unknown():
    assert destination({},'doc.pdf')[0]=='04. No identificadas'

def test_safe_part():
    assert '/' not in safe_part('../test/file')

def test_extract():
    fields=extract_fields('Factura Nº F-123 Fecha 17/12/2026 CIF B12345678 Total 100,00')
    assert fields['tax_id']=='B12345678'
    assert fields['date']=='2026-12-17'
