from contextlib import contextmanager
from datetime import date
from copy import deepcopy
import re
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from app import erp_db, delivery_labels as module
from app.delivery_label_pdf import generate_pdf
from app.bootstrap import main as bootstrap
from app.db import SessionLocal
from app.main import app
from app.models import User, OperatorAccess

bootstrap()


def note():
    return {'id':'1:2026~AL~123', 'company_code':1,'year':2026,'series':'AL','document_number':'123',
            'number':'2026-AL-123','created_at':date(2026,11,27),'store_code':'00','store_name':'Almeiras',
            'customer_code':'CLI1','customer_name':'Cliente de prueba','customer_address':'Calle de prueba 1',
            'exit_order_year':2026,'exit_series':'PV','exit_order_number':'88','order_date':date(2026,11,26),
            'order_number':'2026~PV~88','total':100,'subtotal':80,
            'items':[{'line':n,'sku':f'0328{n}','description':'TE LATÓN HEMBRA','quantity':float(n), 'unit':'UD',
                      'dispatch_delegation':'Almeiras','supplier_reference':'PROV-03283','unit_price':12,'total':12} for n in range(1,5)]}


def test_query_scope_dates_company_series_pagination_and_parameterization(monkeypatch):
    statements=[]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params):statements.append((sql,params))
        def fetchall(self):
            if len(statements)==1:return [{'COLUMN_NAME':'RazonSocial'}]
            return []
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect():yield Connection()
    monkeypatch.setattr(erp_db,'connect_sqlserver',connect)
    assert erp_db.fetch_customer_delivery_notes(None,26,"123'",date(2026,1,1),date(2026,11,27),delegation_keys=[(1,'00'),(2,'00')],offset=25)==[]
    header,lines=statements[1:]
    assert header[1][:4]==(1,'00',2,'00')
    assert header[1]==lines[1]
    for sql,_ in (header,lines):
        assert 'a.CodigoEmpresa=%s' in sql and 'a.IdDelegacion' in sql
        assert 'OFFSET 25 ROWS FETCH NEXT 26 ROWS ONLY' in sql
        assert 'DATEADD(day, 1, %s)' in sql and "123'" not in sql
    assert 's.SerieAlbaran=l.SerieAlbaran' in lines[0]
    assert 's.CodigoEmpresa=l.CodigoEmpresa' in lines[0]
    assert 'p.SeriePedido=a.SeriePedido' in header[0]
    assert erp_db.fetch_customer_delivery_notes(None,delegation_keys=[])==[]
    statements.clear()
    erp_db.fetch_customer_delivery_notes(None,1,delegation_keys=[(1,'00')],document_key=(1,2026,'',123))
    assert statements[1][1]==(1,'00',1,2026,'',123)
    assert 'LTRIM(RTRIM(a.SerieAlbaran))=%s' in statements[1][0]


@pytest.fixture
def staff(monkeypatch):
    from app.auth import current_user, hash_password
    with SessionLocal() as db:
        user=User(email='labelstaff@test.local',full_name='Etiquetas',role='OPERADOR_TIENDA',password_hash=hash_password('test1234'),active=True,company_code=1,delegation_code='00')
        db.add(user);db.flush();db.add(OperatorAccess(user_id=user.id,exit_code='labelstaff',permissions={'labels':True,'delegation_ids':['1:02']}));db.commit();db.refresh(user);uid=user.id
    from app.delegations import Delegation
    stores=[Delegation(1,'00','Almeiras','','00',''),Delegation(1,'02','Ferrol','','02',''),Delegation(2,'00','Otra empresa','','00',''),Delegation(1,'04','Santiago','','04','')]
    monkeypatch.setattr(module,'fetch_delegations',lambda:stores)
    def identity():
        with SessionLocal() as db:return db.get(User,uid)
    app.dependency_overrides[current_user]=identity
    yield TestClient(app),uid
    app.dependency_overrides.pop(current_user,None)
    from app.models import LabelPrinterPreference, LabelUserPrinter, AuthSession, AuditEvent
    from sqlalchemy import delete
    with SessionLocal() as db:
        db.execute(delete(LabelUserPrinter).where(LabelUserPrinter.user_id==uid))
        db.execute(delete(LabelPrinterPreference).where(LabelPrinterPreference.user_id==uid))
        db.execute(delete(AuthSession).where(AuthSession.user_id==uid))
        db.execute(delete(AuditEvent).where(AuditEvent.user_id==uid))
        db.execute(delete(OperatorAccess).where(OperatorAccess.user_id==uid))
        db.execute(delete(User).where(User.id==uid));db.commit()


def test_listing_and_print_are_scoped_and_prices_not_exposed(staff,monkeypatch):
    client,uid=staff
    calls=[]
    def fetch(*a,**kw):
        calls.append(kw)
        if kw.get('document_key')==(2,2026,'AL',123):return []
        return [note()]
    monkeypatch.setattr(module,'fetch_customer_delivery_notes',fetch)
    monkeypatch.setattr(module,'fetch_product_image',lambda sku:None)
    response=client.get('/api/v1/store/delivery-labels')
    assert response.status_code==200,response.text
    body=response.json()
    assert calls[-1]['delegation_keys']==[(1,'00'),(1,'02')]
    assert len(body['delegations'])==2
    assert 'total' not in body['items'][0] and 'unit_price' not in body['items'][0]['items'][0]
    assert body['items'][0]['items'][0]['supplier_reference']=='PROV-03283'
    assert client.get('/api/v1/store/delivery-labels?delegation=2:00').status_code==403
    payload={'documents':[{'company':1,'year':2026,'series':'AL','number':123,'detail':True,'packing':True}]}
    response=client.post('/api/v1/store/delivery-labels/pdf',json=payload)
    assert response.status_code==200,response.text
    assert response.headers['x-label-count']=='5'  # 4 details + 1 compact packing sheet
    assert len(re.findall(rb'/Type /Page\b',response.content))==5
    assert calls[-1]['document_key']==(1,2026,'AL',123)
    assert calls[-1]['delegation_keys']==[(1,'00'),(1,'02')]
    payload['documents'][0]['company']=2
    assert client.post('/api/v1/store/delivery-labels/pdf',json=payload).status_code==404
    payload['documents'][0]['company']=1;payload['documents'][0]['quantities']={'999':1}
    assert client.post('/api/v1/store/delivery-labels/pdf',json=payload).status_code==422
    assert client.get('/api/v1/store/delivery-labels?date_from=2026-11-27&date_to=2026-01-01').status_code==422


def test_preferences_are_user_private(staff):
    client,uid=staff
    assert client.put('/api/v1/store/delivery-labels/preferences',json={'printer_name':'Zebra local','dpi':203}).status_code==200
    assert client.get('/api/v1/store/delivery-labels/preferences').json()['printer_name']=='Zebra local'
    assert client.put('/api/v1/store/delivery-labels/preferences',json={'printer_name':'test','dpi':72}).status_code==422
    from app.models import LabelUserPrinter
    with SessionLocal() as db:
        assert db.get(LabelUserPrinter,(uid,'SALE_DELIVERY')).printer_name=='Zebra local'


def test_module_denied_on_every_endpoint(monkeypatch):
    # Exercise the real login + current_user path guard (no dependency override).
    from app.auth import hash_password
    with SessionLocal() as db:
        user=User(email='nolabels@test.local',full_name='Sin permiso',role='OPERADOR_TIENDA',password_hash=hash_password('test1234'),active=True)
        db.add(user);db.flush();db.add(OperatorAccess(user_id=user.id,exit_code='nolabels',permissions={'orders':True}));db.commit()
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'nolabels@test.local','password':'test1234'}).status_code==200
    for path in ('','/preferences'):
        assert client.get('/api/v1/store/delivery-labels'+path).status_code==403
    assert client.post('/api/v1/store/delivery-labels/pdf',json={'documents':[]}).status_code==403
    assert client.put('/api/v1/store/delivery-labels/preferences',json={}).status_code==403
    assert client.get('/api/v1/store/label-settings').status_code==403
    assert client.put('/api/v1/store/label-settings/SALE_DELIVERY',json={}).status_code==403


def test_pdf_modes_copies_and_packing_continuations():
    n=note()
    for detail,packing,count in [(True,False,4),(False,True,1),(True,True,5)]:
        pdf=generate_pdf([(n,detail,packing,{})])
        assert len(re.findall(rb'/Type /Page\b',pdf))==count
        assert pdf.startswith(b'%PDF')
    with pytest.raises(ValueError):
        n['items'][0]['sku']='á';generate_pdf([(n,True,False,{})])


def test_full_number_filter_retains_empty_series_and_hyphens():
    for value, series in [('2026//123', ''), ('2026/AL/123', 'AL'), ('2026~AL-B~123', 'AL-B')]:
        sql, params = erp_db._document_filters('a', 'Albaran', value)
        assert params == ['2026', series, '123']
        assert 'SerieAlbaran' in sql


def test_material_thumbnail_is_embedded_without_serial_number():
    from PIL import Image
    from io import BytesIO
    image=BytesIO()
    Image.new('RGB',(32,32),'white').save(image,format='PNG')
    n=note();n['items']=n['items'][:1]
    pdf=generate_pdf([(n,True,False,{})],{n['items'][0]['sku']:image.getvalue()})
    assert b'/Subtype /Image' in pdf
    assert len(re.findall(rb'/Type /Page\b',pdf))==1


def test_label_image_removes_padding_without_downsampling_or_black_transparency():
    from PIL import Image, ImageDraw
    from io import BytesIO
    from app.delivery_label_pdf import label_image
    source=Image.new('RGBA',(1200,1000),(0,0,0,0))
    ImageDraw.Draw(source).rectangle((400,300,799,699),fill=(60,80,100,255))
    image=BytesIO();source.save(image,format='PNG')
    prepared=label_image(image.getvalue())
    # 400 source pixels of material remain 400 pixels, with a small white border.
    assert prepared.getSize()==(430,430)
    assert prepared.getRGBData()[:3]==bytes((255,255,255))


def test_packing_continues_after_five_materials_and_keeps_all_lines(staff,monkeypatch):
    n=note();n['items']=[{**n['items'][0],'line':i,'sku':f'9900{i}'} for i in range(1,7)]
    recorded=[]
    from app import delivery_label_pdf
    original=delivery_label_pdf.packing_page
    def record(c,note,items,page,pages):
        recorded.append(([item['line'] for item in items],page,pages))
        return original(c,note,items,page,pages)
    monkeypatch.setattr(delivery_label_pdf,'packing_page',record)
    monkeypatch.setattr(module,'fetch_customer_delivery_notes',lambda *a,**kw:[n])
    client,_=staff
    response=client.post('/api/v1/store/delivery-labels/pdf',json={'documents':[{'company':1,'year':2026,'series':'AL','number':123,'detail':False,'packing':True}]})
    assert response.status_code==200,response.text
    assert response.headers['x-label-count']=='2'
    assert len(re.findall(rb'/Type /Page\b',response.content))==2
    assert recorded==[([1,2,3,4,5],1,2),([6],2,2)]


def test_label_layout_separates_customer_and_centers_barcode_captions():
    from io import BytesIO
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.units import mm
    from app.delivery_label_pdf import detail_page, packing_page, WIDTH

    class Recorder(Canvas):
        def __init__(self):
            super().__init__(BytesIO()); self.placed=[]
        def drawString(self,x,y,value,*args,**kwargs):
            self.placed.append(('left',x,y,value))
            return super().drawString(x,y,value,*args,**kwargs)
        def drawCentredString(self,x,y,value,*args,**kwargs):
            self.placed.append(('center',x,y,value))
            return super().drawCentredString(x,y,value,*args,**kwargs)

    n=note(); n['customer_tax_id']='B12345678'
    n['store_name']='Bermúdez Ulloa Ferrol'
    item={**n['items'][0], 'supplier_reference':'PROV-03283', 'dispatch_delegation':n['store_name']}
    c=Recorder(); detail_page(c,n,item,1,1,None)
    customer=next(p for p in c.placed if p[3].startswith('CLIENTE:'))
    header=next(p for p in c.placed if p[3]=='BERMÚDEZ ULLOA')
    assert customer[2] == pytest.approx(35*mm) and customer[2] < header[2]
    assert any(p[3]=='DELEGACIÓN DE DESPACHO: Ferrol' for p in c.placed)
    assert any(p[3]=='Ref. proveedor: PROV-03283' for p in c.placed)
    for value in (item['sku'],'ALBARÁN 2026/AL/123'):
        caption=next(p for p in c.placed if p[0]=='center' and p[3]==value)
        assert caption[1] == pytest.approx(WIDTH/2)

    c=Recorder(); packing_page(c,n,[item],1,1)
    assert not any(n['customer_address'] in p[3] for p in c.placed)
    assert any(p[3]=='NIF: B12345678' for p in c.placed)
    assert any(p[3]=='Despacho: Ferrol' for p in c.placed)
    for value in ('PEDIDO 2026/PV/88','ALBARÁN 2026/AL/123'):
        caption=next(p for p in c.placed if p[0]=='center' and p[3]==value)
        assert caption[1] == pytest.approx(WIDTH/2)
    n['exit_order_number']=None
    c=Recorder(); packing_page(c,n,[item],1,1)
    assert any(p[3]=='NIF: B12345678' for p in c.placed)


def test_supplier_reference_is_read_from_delivery_line(monkeypatch):
    statements=[]
    common={'CodigoEmpresa':1,'EjercicioAlbaran':2026,'SerieAlbaran':'AL','NumeroAlbaran':123}
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params):statements.append(sql)
        def fetchall(self):
            if len(statements)==1:return [{**common,'FechaAlbaran':date(2026,11,27)}]
            return [{**common,'Orden':1,'CodigoArticulo':'03283','CodigoAlternativo2':'  PROV-03283  '}]
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect():yield Connection()
    monkeypatch.setattr(erp_db,'connect_sqlserver',connect)
    result=erp_db.fetch_customer_delivery_notes('CLI1')
    assert 'l.CodigoAlternativo2' in statements[1]
    assert result[0]['items'][0]['supplier_reference']=='PROV-03283'


@pytest.fixture
def general_settings():
    from app.models import LabelMovementSetting
    from sqlalchemy import delete
    with SessionLocal() as db:
        db.execute(delete(LabelMovementSetting));db.commit()
    yield
    with SessionLocal() as db:
        db.execute(delete(LabelMovementSetting));db.commit()


def test_general_copies_size_images_and_future_movements(staff,general_settings,monkeypatch):
    client,uid=staff
    monkeypatch.setattr(module,'fetch_customer_delivery_notes',lambda *a,**kw:[note()])
    image_queries=[]
    monkeypatch.setattr(module,'fetch_product_image',lambda sku:image_queries.append(sku))
    rows=client.get('/api/v1/store/label-settings').json()['items']
    assert len(rows)==6 and all(row['copies']==1 for row in rows)
    assert [row['movement'] for row in rows if row['implemented']]==['INTERCHANGE_ORDER','SALE_DELIVERY','PURCHASE_DELIVERY','LOCATION']
    settings={'printer_name':'General Zebra','dpi':300,'label_size':'101.6x152.4','copies':2,'show_images':False,'version':0}
    response=client.put('/api/v1/store/label-settings/SALE_DELIVERY',json=settings)
    assert response.status_code==200,response.text
    assert client.put('/api/v1/store/label-settings/SALE_DELIVERY',json=settings).status_code==409
    pref=client.get('/api/v1/store/delivery-labels/preferences').json()
    assert pref['copies']==2 and pref['height_mm']==152.4 and pref['use_default_printer']
    assert pref['printer_name']=='General Zebra' and pref['dpi']==300
    response=client.post('/api/v1/store/delivery-labels/pdf',json={'documents':[{'company':1,'year':2026,'series':'AL','number':123}]})
    assert response.status_code==200,response.text
    assert response.headers['x-label-count']=='10'
    assert image_queries==[]
    assert response.headers['x-label-height']=='152.4'
    assert len(re.findall(rb'/Type /Page\b',response.content))==10
    assert client.put('/api/v1/store/delivery-labels/preferences',json={'copies':99}).status_code==422
    assert client.put('/api/v1/store/label-settings/PURCHASE_ORDER',json={**settings,'copies':3,'version':0}).status_code==200
    assert client.get('/api/v1/store/delivery-labels/preferences').json()['copies']==2
    assert client.put('/api/v1/store/label-settings/SALE_DELIVERY',json={**settings,'copies':0,'version':1}).status_code==422


def test_user_printer_override_and_legacy_migration(staff,general_settings):
    from app.models import LabelPrinterPreference,LabelUserPrinter
    from app.label_settings import user_config
    client,uid=staff
    with SessionLocal() as db:
        db.add(LabelPrinterPreference(user_id=uid,printer_name='Legacy Zebra',dpi=203));db.commit()
    pref=client.get('/api/v1/store/delivery-labels/preferences').json()
    assert pref['printer_name']=='Legacy Zebra' and not pref['use_default_printer']
    payload={'printer_name':'General','dpi':300,'label_size':'101.6x76.2','copies':1,'show_images':True,'version':0}
    client.put('/api/v1/store/label-settings/SALE_DELIVERY',json=payload)
    pref=client.put('/api/v1/store/delivery-labels/preferences',json={'printer_name':''}).json()
    assert pref['printer_name']=='General' and pref['dpi']==300 and pref['use_default_printer']
    client.put('/api/v1/store/delivery-labels/preferences',json={'printer_name':'Personal','dpi':203})
    client.put('/api/v1/store/delivery-labels/preferences',json={'movement':'PURCHASE_ORDER','printer_name':'Compras','dpi':300})
    assert client.get('/api/v1/store/delivery-labels/preferences').json()['printer_name']=='Personal'
    assert client.get('/api/v1/store/delivery-labels/preferences?movement=PURCHASE_ORDER').json()['printer_name']=='Compras'
    pref=client.put('/api/v1/store/delivery-labels/preferences',json={'show_document_images':True}).json()
    assert pref['show_document_images'] and pref['printer_name']=='Personal'
    with SessionLocal() as db:
        assert db.get(User,uid).show_delivery_note_images
        other=db.scalar(select(User).where(User.id!=uid))
        assert user_config(db,other)['printer_name']=='General'


def test_full_document_uses_scope_and_price_permissions(staff,monkeypatch):
    client,uid=staff
    calls=[]
    def fetch(*a,**kw):
        calls.append(kw)
        return [] if kw['document_key'][0]==2 else [note()]
    monkeypatch.setattr(module,'fetch_customer_delivery_notes',fetch)
    path='/api/v1/store/delivery-labels/document?company=1&year=2026&series=AL&number=123'
    response=client.get(path)
    assert response.status_code==200,response.text
    assert response.json()['document']['items'][0]['unit_price']==12
    assert calls[-1]['delegation_keys']==[(1,'00'),(1,'02')]
    assert client.get(path.replace('company=1','company=2')).status_code==404
    with SessionLocal() as db:
        user=db.get(User,uid);user.can_view_prices=False;db.commit()
    response=client.get(path)
    assert response.json()['can_view_prices'] is False
    assert response.json()['document']['items'][0]['unit_price'] is None


def test_pdf_images_disabled_and_configured_page_size():
    from io import BytesIO
    from PIL import Image
    image=BytesIO();Image.new('RGB',(16,16),'white').save(image,format='PNG')
    n=note();n['items']=n['items'][:1]
    pdf=generate_pdf([(n,True,False,{})],{n['items'][0]['sku']:image.getvalue()},height_mm=152.4,show_images=False)
    assert b'/Subtype /Image' not in pdf
    assert re.search(rb'/MediaBox\s*\[\s*0\s+0\s+288\s+432\s*\]',pdf)



def test_label_operator_cannot_change_general_settings_but_can_view_images(staff):
    from app.auth import current_user
    app.dependency_overrides.pop(current_user,None)
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'labelstaff@test.local','password':'test1234'}).status_code==200
    assert client.get('/api/v1/store/delivery-labels/preferences').status_code==200
    assert client.get('/api/v1/store/label-settings').status_code==403
    assert client.put('/api/v1/store/label-settings/SALE_DELIVERY',json={}).status_code==403
    assert client.get('/api/v1/products/by-sku/MISSING-LABEL-IMAGE/visual').status_code==200


@pytest.mark.parametrize('count,expected',[(5,1),(6,2),(10,2),(11,3)])
def test_compact_sale_packing_matches_five_material_layout(count,expected):
    from io import BytesIO
    from pypdf import PdfReader
    from app.delivery_label_pdf import packing_page_count
    n=note();n['customer_tax_id']='B12345678'
    n['items']=[{**n['items'][0],'sku':f'990{i:02d}','line':i,
                 'description':'ENLACE TUERCA LOCA PPR EGB 32-1 PULGADA'} for i in range(count)]
    pages=PdfReader(BytesIO(generate_pdf([(n,False,True,{})]))).pages
    assert len(pages)==expected==packing_page_count(n['items'],n['store_name'])
    content=''.join(page.extract_text() for page in pages)
    for item in n['items']:assert content.count(item['sku'])==1
    assert all('NIF: B12345678' in page.extract_text() and 'PEDIDO 2026/PV/88' in page.extract_text()
               and 'ALBARÁN 2026/AL/123' in page.extract_text() for page in pages)


def test_sale_packing_measures_long_descriptions_and_dispatch_annotations():
    from io import BytesIO
    from pypdf import PdfReader
    from app.delivery_label_pdf import packing_page_count
    n=note()
    n['items']=[{**n['items'][0],'line':i,'sku':f'880{i:02d}',
        'description':'ENLACE PARA TUBERÍA CON ACCESORIOS DE INSTALACIÓN Y SOPORTES DE FIJACIÓN PARA EQUIPOS DE CALEFACCIÓN',
        'dispatch_delegation':'Bermúdez Ulloa San Diego / A Coruña'} for i in range(7)]
    pages=PdfReader(BytesIO(generate_pdf([(n,False,True,{})],packing_copies=2))).pages
    assert len(pages)==packing_page_count(n['items'],n['store_name'])*2
    content=''.join(page.extract_text() for page in pages)
    assert content.count('CALEFACCIÓN')==14 and content.count('Salida: San Diego / A Coruña')==14
    for item in n['items']:assert content.count(item['sku'])==2

def test_sales_rule_modes_and_kardex_keep_complete_packing(staff,general_settings,monkeypatch):
    from io import BytesIO
    from pypdf import PdfReader
    from app import label_article_rules as rules
    client,_=staff
    monkeypatch.setattr(module,'fetch_customer_delivery_notes',lambda *a,**kw:[note()])
    monkeypatch.setattr(module,'fetch_product_image',lambda sku:None)
    monkeypatch.setattr(rules,'modes_for',lambda db,skus:{'03282':'UNIT','03283':'NONE'})
    monkeypatch.setattr(rules,'fetch_kardex_flags',lambda company,skus:{sku:(-1 if sku=='03284' else 0) for sku in skus})
    document={'company':1,'year':2026,'series':'AL','number':123,'detail':True,'packing':True}
    response=client.post('/api/v1/store/delivery-labels/pdf',json={'documents':[document]})
    assert response.status_code==200,response.text
    pages=PdfReader(BytesIO(response.content)).pages
    assert len(pages)==4
    assert 'Cantidad: 1 UD' in pages[1].extract_text()
    packing=pages[-1].extract_text()
    assert all(f'0328{n}' in packing for n in range(1,5))
    response=client.post('/api/v1/store/delivery-labels/pdf',json={'documents':[document],'include_kardex':True})
    assert response.status_code==200 and len(PdfReader(BytesIO(response.content)).pages)==5

def test_label_rules_require_settings_permission(staff):
    from app.auth import current_user
    client,_=staff
    app.dependency_overrides.pop(current_user,None)
    assert client.post('/api/v1/auth/login',json={'email':'labelstaff@test.local','password':'test1234'}).status_code==200
    path='/api/v1/store/label-settings/article-rules'
    assert client.get(path+'/families').status_code==403
    assert client.put(path,json={'scope':'FAMILY','key':'1','mode':'UNIT'}).status_code==403
