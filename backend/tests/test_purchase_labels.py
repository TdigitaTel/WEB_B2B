from datetime import date
from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock
from pypdf import PdfReader
from fastapi.testclient import TestClient
from app.bootstrap import main as bootstrap
from app.main import app
from app import purchase_label_source as source, purchase_labels
from app.purchase_label_pdf import generate_pdf, page_count

bootstrap()

def note():
    return {'id':'1:2026:AC:123','company':1,'year':2026,'series':'AC','number':123,'date':'2026-12-10',
            'order_year':2026,'order_series':'PC','order_number':321,'supplier_code':'P01','supplier_name':'PROVEEDOR EJEMPLO',
            'delegation':'00','delegation_name':'Bermúdez Ulloa Almeiras','warehouse':'00',
            'items':[{'sku':f'0000{i}','description':f'MATERIAL {i}','supplier_reference':f'REF{i}','quantity':1.5,'unit':'UD'} for i in range(1,6)]}

def test_purchase_pdf_contains_supplier_location_refs_and_at_least_five_lines():
    receipt=note()
    assert page_count(receipt['items'],True,True)==6
    pdf=generate_pdf([(receipt,True,True)],copies=1,show_images=False)
    pages=PdfReader(BytesIO(pdf)).pages
    assert len(pages)==6
    assert round(float(pages[0].mediabox.width)/72*25.4,1)==101.6
    assert round(float(pages[0].mediabox.height)/72*25.4,1)==76.2
    detail=pages[0].extract_text();packing=pages[-1].extract_text()
    for value in ('NONE','PROVEEDOR EJEMPLO','00001','REF1','2026/AC/123','2026/PC/321'):
        assert value in detail
    for value in ('NONE','PROVEEDOR EJEMPLO','00001','00005','REF5'):
        assert value in packing

def test_source_scopes_both_company_and_delegation_and_matches_all_keys(monkeypatch):
    header={'company':1,'year':2026,'series':' AC ','number':123,'date':date(2026,12,10),'delegation':'00',
            'warehouse':'00','supplier_code':'P01','supplier_name':'PROVEEDOR','order_year':2026,'order_series':'PC','order_number':321}
    line={'company':1,'year':2026,'series':'AC','number':123,'sku':'00001','description':'PIEZA',
          'supplier_reference':'ABC','quantity':Decimal('2.5'),'unit':'UD'}
    conn=MagicMock();conn.__enter__.return_value=conn;cursor=conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect=[[{'TABLE_NAME':'AlbaranCompraLineas','COLUMN_NAME':'CodigoAlmacen'}],[header],[{**line,'warehouse':'99'}]]
    monkeypatch.setattr(source,'connect_sqlserver',lambda:conn)
    rows=source.fetch_receipts([(1,'00')],number='123',date_from=date(2026,12,1))
    queries=cursor.execute.call_args_list
    assert len(queries)==3
    assert 'h.CodigoEmpresa=%s AND h.IdDelegacion=%s' in queries[1].args[0]
    assert queries[1].args[1][:2]==(1,'00')
    assert 'NULL AS warehouse' in queries[1].args[0]
    assert 'p.CodigoEmpresa=h.CodigoEmpresa AND p.CodigoProveedor=h.CodigoProveedor' in queries[1].args[0]
    for col in ('CodigoEmpresa','EjercicioAlbaran','SerieAlbaran','NumeroAlbaran'):
        assert f'l.{col}=%s' in queries[2].args[0]
    assert 'l.[CodigoAlmacen] AS warehouse' in queries[2].args[0]
    assert queries[2].args[1]==(1,2026,'AC',123)
    assert rows[0]['items'][0]['quantity']==2.5 and rows[0]['items'][0]['supplier_reference']=='ABC'
    assert rows[0]['items'][0]['warehouse']=='99' and rows[0]['warehouse']=='99'
    assert source.fetch_receipts([])==[]

def test_pdf_print_scopes_to_allowed_delegation(monkeypatch):
    seat=SimpleNamespace(company=1,code='00',name='Almeiras',id='1:00')
    monkeypatch.setattr(purchase_labels,'scoped_delegations',lambda *args:[seat])
    def fetch(allowed,**kwargs):
        assert allowed==[(1,'00')]
        if kwargs.get('identity')==(1,2026,'AC',123):return [note()]
        return []
    monkeypatch.setattr(source,'fetch_receipts',fetch)
    monkeypatch.setattr(purchase_labels,'user_config',lambda *args:{'copies':1,'height_mm':76.2,'width_mm':101.6,'show_images':False})
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'admin@bermudez.test','password':'123456'}).status_code==200
    job={'company':1,'year':2026,'series':'AC','number':123,'detail':False,'packing':True}
    response=client.post('/api/v1/store/purchase-labels/pdf',json={'documents':[job]})
    assert response.status_code==200 and response.headers['content-type']=='application/pdf'
    assert len(PdfReader(BytesIO(response.content)).pages)==1
    assert client.post('/api/v1/store/purchase-labels/pdf',json={'documents':[{**job,'company':2}]}).status_code==404

def test_options_are_available_even_when_receipt_query_fails(monkeypatch):
    seats=[SimpleNamespace(company=1,code='00',name='Almeiras',id='1:00'),
           SimpleNamespace(company=1,code='02',name='Ferrol',id='1:02')]
    monkeypatch.setattr(purchase_labels,'scoped_delegations',lambda *args:seats)
    def fail(*args,**kwargs):raise RuntimeError('EXIT no disponible')
    monkeypatch.setattr(source,'fetch_receipts',fail)
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'admin@bermudez.test','password':'123456'}).status_code==200
    assert client.get('/api/v1/store/purchase-labels').status_code==503
    result=client.get('/api/v1/store/purchase-labels/options')
    assert result.status_code==200 and [row['code'] for row in result.json()['delegations']]==['00','02']


def test_supplier_filter_is_parameterized_and_order_is_recent_first(monkeypatch):
    conn=MagicMock();conn.__enter__.return_value=conn;cursor=conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect=[[],[]]
    monkeypatch.setattr(source,'connect_sqlserver',lambda:conn)
    source.fetch_receipts([(1,'00')],supplier='PROV_50%')
    sql,params=cursor.execute.call_args_list[1].args
    assert 'p.Nombre LIKE %s' in sql
    assert 'PROV_50%' not in sql
    assert params[2:4]==('%PROV[_]50[%]%','%PROV[_]50[%]%')
    assert 'ORDER BY h.FechaAlbaran DESC' in sql

def test_warehouses_follow_each_line_and_missing_value_is_not_guessed(monkeypatch):
    header={'company':1,'year':2026,'series':'AC','number':123,'date':date(2026,12,10),'delegation':'00',
            'warehouse':None,'supplier_code':'P01','supplier_name':'PROVEEDOR','order_year':2026,'order_series':'PC','order_number':321}
    common={'company':1,'year':2026,'series':'AC','number':123,'description':'PIEZA','supplier_reference':'ABC','quantity':1,'unit':'UD'}
    lines=[{**common,'sku':'001','warehouse':'00'},{**common,'sku':'002','warehouse':'99'},{**common,'sku':'003','warehouse':None}]
    conn=MagicMock();conn.__enter__.return_value=conn;cursor=conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.side_effect=[[{'TABLE_NAME':'AlbaranCompraLineas','COLUMN_NAME':'CodigoAlmacen'}],[header],lines]
    monkeypatch.setattr(source,'connect_sqlserver',lambda:conn)
    row=source.fetch_receipts([(1,'00')])[0]
    assert row['warehouse']=='00, 99, sin informar'
    assert [item['warehouse'] for item in row['items']]==['00','99','']
    row['delegation_name']='Almeiras'
    pdf=generate_pdf([(row,True,False)],show_images=False)
    pages=PdfReader(BytesIO(pdf)).pages
    assert 'Alm. 00' in pages[0].extract_text()
    assert 'Alm. 99' in pages[1].extract_text()
    assert 'Alm. No informado' in pages[2].extract_text()

def test_purchase_modes_and_kardex_preserve_packing(monkeypatch):
    from app import label_article_rules as rules
    seat=SimpleNamespace(company=1,code='00',name='Almeiras',id='1:00')
    monkeypatch.setattr(purchase_labels,'scoped_delegations',lambda *args:[seat])
    def fetch(allowed,**kwargs):
        value=note();value['items']=value['items'][:3]
        for item,qty in zip(value['items'],(3,5,2)):item['quantity']=qty
        return [value]
    monkeypatch.setattr(source,'fetch_receipts',fetch)
    monkeypatch.setattr(purchase_labels,'user_config',lambda *args:{'copies':1,'height_mm':76.2,'width_mm':101.6,'show_images':False})
    monkeypatch.setattr(rules,'modes_for',lambda db,skus:{'00001':'UNIT','00002':'NONE'})
    monkeypatch.setattr(rules,'fetch_kardex_flags',lambda company,skus:{sku:(-1 if sku=='00003' else 0) for sku in skus})
    client=TestClient(app);assert client.post('/api/v1/auth/login',json={'email':'admin@bermudez.test','password':'123456'}).status_code==200
    doc={'company':1,'year':2026,'series':'AC','number':123,'detail':True,'packing':True}
    response=client.post('/api/v1/store/purchase-labels/pdf',json={'documents':[doc]})
    assert response.status_code==200,response.text
    pages=PdfReader(BytesIO(response.content)).pages
    assert len(pages)==4
    assert 'Cantidad: 1 UD' in pages[0].extract_text()
    assert all(sku in pages[-1].extract_text() for sku in ('00001','00002','00003'))
    response=client.post('/api/v1/store/purchase-labels/pdf',json={'documents':[doc],'include_kardex':True})
    assert response.status_code==200 and len(PdfReader(BytesIO(response.content)).pages)==5
