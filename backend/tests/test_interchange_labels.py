from contextlib import contextmanager
from decimal import Decimal
from io import BytesIO
import re
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete,select
from app import interchange_labels as module,interchange_label_source as source,location_labels
from app.interchange_label_pdf import generate_pdf
from app.bootstrap import main as bootstrap
from app.db import SessionLocal
from app.models import User,OperatorAccess,AuthSession,AuditEvent,DelegationWarehouse,LabelMovementSetting,InterchangeLabelPolicy,InterchangeLabelJob
from app.auth import hash_password
from app.main import app
from app.delegations import Delegation

bootstrap()


def header(**patch):
    return dict(company=1,year=2026,movement=10914,movement_series='',order_year=2026,order_series='',order_number=1234,
        origin='00',destination='02',requested_at='2026-12-01T10:00:00',prepared_at='2026-12-02T11:00:00',
        user_code='U1',user_name='Néstor',state='Preparación',**patch)


def lines():
    return [dict(article='03283',zone=z,requested=Decimal('12.50'),served=Decimal('5.25'),unit='PZ',description='TE LATÓN HEMBRA 1/2 PULGADA',supplier_reference='REF-123') for z in ('KARDEX','SGA')]


@pytest.fixture
def staff(monkeypatch):
    monkeypatch.setattr(module,'fetch_product_image',lambda sku:None)
    seats=[Delegation(1,'00','Almeiras','','00','Almeiras'),Delegation(1,'02','Ferrol','','02','Ferrol')]
    for mod in (module,location_labels):monkeypatch.setattr(mod,'fetch_delegations',lambda:seats)
    monkeypatch.setattr(location_labels,'fetch_warehouses',lambda:[{'company_code':c,'code':w,'name':w} for c,w in ((1,'00'),(1,'99'),(1,'02'),(2,'00'))])
    monkeypatch.setattr(source,'fetch_headers',lambda *a,**kw:[header()])
    monkeypatch.setattr(source,'fetch_lines',lambda h:lines())
    with SessionLocal() as db:
        user=User(email='interchange@test.local',full_name='Etiquetas',role='OPERADOR_TIENDA',password_hash=hash_password('test1234'),active=True,company_code=1,delegation_code='00')
        db.add(user);db.flush();uid=user.id
        db.add(OperatorAccess(user_id=uid,exit_code='interchange-test',permissions={'labels':True,'settings':True}));db.commit()
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'interchange@test.local','password':'test1234'}).status_code==200
    yield client,uid
    with SessionLocal() as db:
        for model in (InterchangeLabelJob,InterchangeLabelPolicy):db.execute(delete(model))
        db.execute(delete(DelegationWarehouse).where(DelegationWarehouse.company_code==1,DelegationWarehouse.delegation_code=='00',DelegationWarehouse.warehouse_code=='99'))
        db.execute(delete(LabelMovementSetting).where(LabelMovementSetting.movement_type=='INTERCHANGE_ORDER'))
        for model in (AuditEvent,AuthSession):db.execute(delete(model).where(model.user_id==uid))
        db.execute(delete(OperatorAccess).where(OperatorAccess.user_id==uid));db.execute(delete(User).where(User.id==uid));db.commit()


def body(**patch):return dict(company=1,warehouse='00',year=2026,movement=10914,movement_series='',**patch)


def test_scope_permissions(staff):
    client,uid=staff
    assert client.get('/api/v1/store/interchange-labels/options').json()['warehouses'][0]['code']=='00'
    for company,warehouse in ((2,'00'),(1,'02'),(1,'99')):
        assert client.get(f'/api/v1/store/interchange-labels?company={company}&warehouse={warehouse}').status_code==403
        assert client.post('/api/v1/store/interchange-labels/prepare',json={**body(),'company':company,'warehouse':warehouse}).status_code==403
    assert '/api/v1/store/label-settings/interchanges' not in app.openapi()['paths']
    with SessionLocal() as db:db.get(OperatorAccess,uid).permissions={'labels':True,'settings':False};db.commit()
    assert client.get('/api/v1/store/interchange-labels/queue').status_code==200
    with SessionLocal() as db:db.get(OperatorAccess,uid).permissions={'labels':False,'settings':True};db.commit()
    assert client.get('/api/v1/store/interchange-labels/queue').status_code==403


def test_manual_groups_pdf_copies_and_archive(staff):
    client,_=staff
    assert client.put('/api/v1/store/label-settings/INTERCHANGE_ORDER',json={'version':0,'copies':2}).status_code==200
    assert client.put('/api/v1/store/label-settings/INTERCHANGE_ORDER',json={'version':1,'label_size':'101.6x152.4'}).status_code==422
    response=client.post('/api/v1/store/interchange-labels/prepare',json=body());assert response.status_code==200,response.text
    jobs=response.json()['items'];assert len(jobs)==1
    assert jobs[0]['detail'] and jobs[0]['packing']
    assert jobs[0]['label_count']==4
    for job in jobs:
        response=client.get('/api/v1/store/interchange-labels/queue/'+job['id']+'/pdf')
        assert response.status_code==200
        assert len(re.findall(rb'/Type /Page\b',response.content))==4
        assert re.search(rb'/MediaBox\s*\[\s*0\s+0\s+288\s+216\s*\]',response.content)
    assert len(client.get('/api/v1/store/interchange-labels/queue').json()['items'])==1
    client.post('/api/v1/store/interchange-labels/queue/'+jobs[0]['id']+'/archive')
    assert len(client.get('/api/v1/store/interchange-labels/queue').json()['items'])==0
    # Archive does not claim printer success, and PDF remains available for an explicit reprint.
    assert client.get('/api/v1/store/interchange-labels/queue/'+jobs[0]['id']+'/pdf').status_code==200


def test_queue_scoped_even_if_pdf_id_is_known(staff):
    client,_=staff
    with SessionLocal() as db:
        job=InterchangeLabelJob(company_code=2,warehouse_code='00',delegation_code='00',zone='SGA',document=header(),pdf=b'test',copies=1,label_count=1)
        db.add(job);db.commit();job_id=job.id
    assert client.get('/api/v1/store/interchange-labels/queue').json()['items']==[]
    assert client.get(f'/api/v1/store/interchange-labels/queue/{job_id}/pdf').status_code==403
    assert client.post(f'/api/v1/store/interchange-labels/queue/{job_id}/archive').status_code==403


def test_disabled_types_and_additional_warehouse_mapping(staff):
    client,_=staff
    with SessionLocal() as db:
        db.add(DelegationWarehouse(company_code=1,delegation_code='00',warehouse_code='99',delegation_name='Almeiras',warehouse_name='Auxiliar',active=True,use_for_stock=False))
        db.add(InterchangeLabelPolicy(company_code=1,delegation_code='00',zone='KARDEX',enabled=False,automatic=False));db.commit()
        mapping=module.warehouse_delegations(db)
        assert module.enrich({**header(),'origin':'99'},mapping)['origin_name']=='Almeiras'
        assert (1,'00') not in mapping
    assert client.post('/api/v1/store/interchange-labels/prepare',json=body()).status_code==403


def test_failed_pdf_is_visible_and_cannot_print(staff,monkeypatch):
    client,_=staff
    monkeypatch.setattr(module,'generate_pdf',lambda *a,**kw:(_ for _ in ()).throw(ValueError('Código demasiado largo')))
    result=client.post('/api/v1/store/interchange-labels/prepare',json=body()).json()['items']
    assert result[0]['status']=='FAILED' and result[0]['error']=='Código demasiado largo'
    assert client.get(f"/api/v1/store/interchange-labels/queue/{result[0]['id']}/pdf").status_code==409


@contextmanager
def fake_connection(monkeypatch,responses,calls):
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params):calls.append((sql,params))
        def fetchall(self):return responses.pop(0)
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect():yield Connection()
    monkeypatch.setattr(source,'connect_sqlserver',connect)
    yield


def columns(with_series=False):
    rows=[{'TABLE_NAME':t,'COLUMN_NAME':'CodigoEmpresa'} for t in source.TABLES]
    rows.append({'TABLE_NAME':source.TABLES[1],'COLUMN_NAME':'TipoMovimientoAlmacen'})
    if with_series:
        rows +=[{'TABLE_NAME':t,'COLUMN_NAME':c} for t,c in zip(source.TABLES,('Serie','Serie','SeriePedido','SeriePedido'))]
        rows.append({'TABLE_NAME':source.TABLES[0],'COLUMN_NAME':'SeriePedidoIntercambio'})
    return rows


def test_query_header_state_parameters_and_series(monkeypatch):
    calls=[]
    with fake_connection(monkeypatch,[columns(True),[header()]],calls):
        source.fetch_headers(1,'00',kind='order',number=1234,year=2026,preparation=True)
    sql,params=calls[-1]
    assert 'pic.[SeriePedido]=mac.[SeriePedidoIntercambio]' in sql
    assert 'pic.EX_EstadoMovA=%s' in sql and 'mal.EX_EstadoMovA' not in sql
    assert params==(1,'00',1234,2026,'Preparación')
    assert 'pic.NumeroPedido=%s' in sql and 'pic.EjercicioPedido=%s' in sql
    with fake_connection(monkeypatch,[columns(),[header()]],calls):source.fetch_headers(1,'00')
    assert "ORDER BY mac.Ejercicio DESC,mac.Numero DESC" in calls[-1][0]


def test_lines_aggregate_requested_separately_and_served_by_zone(monkeypatch):
    calls=[]
    data=[{'article':'X','zone':z,'served':Decimal(q),'unit':'PZ','description':'Artículo','supplier_reference':'ABC'} for z,q in (('SGA','2.1'),('SGA','3.2'),('KARDEX','4'))]
    with fake_connection(monkeypatch,[columns(True),data,[{'article':'X','requested':Decimal('12')}]],calls):
        result=source.fetch_lines(header())
    assert len(result)==2 and result[1]['served']==Decimal('5.3')
    assert all(r['requested']==12 for r in result)
    assert 'SUM(pil.Unidades)' in calls[-1][0] and 'GROUP BY pil.CodigoArticulo' in calls[-1][0]
    assert 'JOIN dbo.PedidoIntercambioLineas' not in calls[-2][0]
    assert 'mal.[Serie]=%s' in calls[-2][0] and 'pil.[SeriePedido]=%s' in calls[-1][0]
    assert calls[-1][1]==(1,2026,1234,'')
    assert "mal.TipoMovimientoAlmacen='T'" in calls[-2][0]


def test_incomplete_series_metadata_fails_closed():
    data=columns(True)[:-1]
    mapping={t.casefold():{} for t in source.TABLES}
    for r in data:mapping[r['TABLE_NAME'].casefold()][r['COLUMN_NAME'].casefold()]=r['COLUMN_NAME']
    with pytest.raises(ValueError,match='serie completa'):source.identities(mapping)


def test_pdf_all_requested_content_and_barcodes(monkeypatch):
    from app import interchange_label_pdf as pdf
    payloads=[];placed=[]
    actual_barcode=pdf.barcode;actual_text=pdf.text
    def barcode(c,value,*a,**kw):payloads.append(value);return actual_barcode(c,value,*a,**kw)
    def text(c,value,*a,**kw):placed.append(str(value));return actual_text(c,value,*a,**kw)
    monkeypatch.setattr(pdf,'barcode',barcode);monkeypatch.setattr(pdf,'text',text)
    h={**header(),'origin_name':'Almeiras','destination_name':'Ferrol','prepared_at':None}
    content=pdf.generate_pdf(h,lines())
    assert payloads==['03283','I1/2026/1234','M1/2026/10914','I1/2026/1234','M1/2026/10914']
    assert any('Atención: Pendiente' in p for p in placed)
    assert any('Ref. proveedor: REF-123' in p for p in placed)
    assert any('12,5' in p and '10,5' in p for p in placed)
    assert 'PACKING DE INTERCAMBIO' in placed and 'DETALLE DE INTERCAMBIO' in placed
    assert 'KARDEX / SGA' in placed
    assert 'Origen: Almeiras (alm. 00) · Destino: Ferrol (alm. 02)' in placed
    assert len(re.findall(rb'/Type /Page\b',content))==2


@pytest.mark.parametrize('detail,packing,count',[(True,False,1),(False,True,1),(True,True,2)])
def test_select_detail_packing_or_both(staff,detail,packing,count):
    client,_=staff
    response=client.post('/api/v1/store/interchange-labels/prepare',json={**body(),'detail':detail,'packing':packing})
    assert response.status_code==200,response.text
    jobs=response.json()['items'];assert len(jobs)==1
    job=jobs[0];assert (job['detail'],job['packing'],job['label_count'])==(detail,packing,count)
    content=client.get(f"/api/v1/store/interchange-labels/queue/{job['id']}/pdf").content
    from pypdf import PdfReader
    pages=PdfReader(BytesIO(content)).pages
    assert len(pages)==count
    text=''.join(page.extract_text() for page in pages)
    assert ('PACKING DE INTERCAMBIO' in text)==packing
    assert ('DETALLE DE INTERCAMBIO' in text)==detail
    assert 'KARDEX / SGA' in text
    assert client.post('/api/v1/store/interchange-labels/prepare',json={**body(),'detail':False,'packing':False}).status_code==422


def test_packing_all_articles_once_with_pagination_and_totals():
    from app.interchange_label_pdf import generate_pdf,material_items,page_count
    from pypdf import PdfReader
    h={**header(),'origin_name':'Almeiras','destination_name':'Ferrol'}
    data=lines()+[{**lines()[1],'article':f'000{i:02d}','description':'Descripción de prueba'} for i in range(7)]
    items=material_items(data)
    assert len(items)==8 and items[0]['requested']==Decimal('12.5') and items[0]['served']==Decimal('10.5')
    assert items[0]['zone']=='KARDEX / SGA'
    pdf=generate_pdf(h,data,packing=True,detail=False,copies=2)
    pages=PdfReader(BytesIO(pdf)).pages
    assert len(pages)==page_count(data,detail=False,packing=True)*2
    texts=[page.extract_text() for page in pages]
    for article in [item['article'] for item in items]:assert sum(text.count(article) for text in texts)==2
    assert all('PACKING DE INTERCAMBIO' in text and 'INTERCAMBIO 2026/1234' in text and 'MOVIMIENTO 2026/10914' in text for text in texts)
    assert '12,5' in texts[0] and '10,5' in texts[0]




@pytest.mark.parametrize('detail,packing',[(True,False),(False,True),(True,True)])
def test_old_delegation_configuration_does_not_restrict_printing(staff,detail,packing):
    client,_=staff
    with SessionLocal() as db:
        for kind in ('DETAIL','PACKING','KARDEX','SGA'):
            db.add(InterchangeLabelPolicy(company_code=1,delegation_code='00',zone=kind,enabled=False,automatic=True))
        db.commit()
    response=client.post('/api/v1/store/interchange-labels/prepare',json={**body(),'detail':detail,'packing':packing})
    assert response.status_code==200,response.text
    job=response.json()['items'][0]
    assert (job['detail'],job['packing'])==(detail,packing)
    assert not job['automatic']


@pytest.mark.parametrize('count,expected_pages',[(5,1),(6,2),(10,2),(11,3)])
def test_compact_packing_fits_five_materials_and_keeps_header(count,expected_pages):
    from app.interchange_label_pdf import generate_pdf,page_count
    from pypdf import PdfReader
    data=[{**lines()[1],'article':f'990{i:02d}',
           'description':'ENLACE TUERCA LOCA PPR EGB 32-1 PULGADA',
           'supplier_reference':'PPR.ETL321'} for i in range(count)]
    h={**header(),'origin_name':'Almeiras','destination_name':'Ferrol',
       'requested_at':'2026-12-01T10:12:34','prepared_at':'2026-12-02T11:23:45',
       'user_code':'NROJAS','user_name':'Néstor Rojas'}
    pages=PdfReader(BytesIO(generate_pdf(h,data,detail=False))).pages
    assert len(pages)==expected_pages==page_count(data,detail=False)
    for page in pages:
        assert float(page.mediabox.width)==pytest.approx(101.6*72/25.4,abs=.001)
        assert float(page.mediabox.height)==pytest.approx(76.2*72/25.4,abs=.001)
        content=page.extract_text()
        assert 'Origen: Almeiras (alm. 00) · Destino: Ferrol (alm. 02)' in content
        assert 'Solicitud: 01/12/2026 · Atención: 02/12/2026 · Usuario: NROJAS Néstor Rojas' in content
        assert '10:12' not in content and '11:23' not in content
    combined=''.join(page.extract_text() for page in pages)
    for item in data:assert combined.count(item['article'])==1
    assert combined.count('PPR.ETL321')==count


def test_compact_packing_wraps_long_descriptions_without_losing_text():
    from app.interchange_label_pdf import generate_pdf,packing_pages,material_items
    from pypdf import PdfReader
    description='ENLACE PARA TUBERÍA CON ACCESORIOS DE INSTALACIÓN Y SOPORTES DE FIJACIÓN PARA EQUIPOS DE CALEFACCIÓN'
    data=[{**lines()[1],'article':f'880{i:02d}','description':description} for i in range(5)]
    rows=packing_pages(material_items(data))
    assert len(rows)>1 and all(sum(row[3] for row in page)<=36.001 for page in rows)
    content=''.join(page.extract_text() for page in PdfReader(BytesIO(generate_pdf({**header(),'origin_name':'Almeiras','destination_name':'Ferrol'},data,detail=False))).pages)
    assert content.count('CALEFACCIÓN')==5
    for item in data:assert content.count(item['article'])==1


@pytest.mark.parametrize('detail,show_images,expected_calls',[(True,True,1),(True,False,0),(False,True,0)])
def test_interchange_thumbnail_configuration_and_source(staff,monkeypatch,detail,show_images,expected_calls):
    from PIL import Image
    from app.models import LabelMovementSetting
    image=BytesIO();Image.new('RGB',(800,600),'white').save(image,format='PNG')
    calls=[]
    def fetch(sku):calls.append(sku);return image.getvalue()
    monkeypatch.setattr(module,'fetch_product_image',fetch)
    client,_=staff
    with SessionLocal() as db:
        row=db.get(LabelMovementSetting,'INTERCHANGE_ORDER')
        if row is None:row=LabelMovementSetting(movement_type='INTERCHANGE_ORDER',version=0);db.add(row)
        row.configuration={'show_images':show_images,'copies':1};db.commit()
    response=client.post('/api/v1/store/interchange-labels/prepare',json={**body(),'detail':detail,'packing':not detail})
    assert response.status_code==200,response.text
    job=response.json()['items'][0]
    content=client.get(f"/api/v1/store/interchange-labels/queue/{job['id']}/pdf").content
    assert len(calls)==expected_calls
    assert (b'/Subtype /Image' in content)==bool(expected_calls)


def test_individual_sale_and_interchange_use_same_material_positions_and_pixels():
    from PIL import Image,ImageDraw
    from pypdf import PdfReader
    from app.delivery_label_pdf import generate_pdf as sale_pdf
    from app.interchange_label_pdf import generate_pdf as interchange_pdf
    image=BytesIO();source=Image.new('RGB',(800,600),'white')
    ImageDraw.Draw(source).rectangle((50,50,749,549),fill='gray');source.save(image,format='PNG')
    item={**lines()[1],'description':'TE LATÓN HEMBRA 1/2 PULGADA'}
    h={**header(),'origin_name':'Almeiras','destination_name':'Ferrol'}
    sale={'company_code':1,'year':2026,'series':'AL','document_number':123,
          'store_name':'Almeiras','store_code':'00','created_at':'2026-12-02',
          'customer_code':'CLI1','customer_name':'Cliente de prueba',
          'items':[{'line':1,'sku':item['article'],'description':item['description'],
                    'supplier_reference':item['supplier_reference'],'quantity':item['served'],'unit':item['unit']}]}
    image_map={item['article']:image.getvalue()}
    contents=[sale_pdf([(sale,True,False,{})],image_map),
              interchange_pdf(h,[item],detail=True,packing=False,thumbnails=image_map)]
    positions=[]
    for content in contents:
        page=PdfReader(BytesIO(content)).pages[0];placed={}
        def visit(value,cm,tm,font,size):
            value=value.strip()
            if value in (item['article'],item['description'],'Ref. proveedor: '+item['supplier_reference']):
                placed.setdefault(value,(tm[4],tm[5],size))
        page.extract_text(visitor_text=visit);positions.append(placed)
        images=[value.get_object() for value in page['/Resources']['/XObject'].values() if value.get_object()['/Subtype']=='/Image']
        assert len(images)==1 and images[0]['/Width']>=700
    assert positions[0]==positions[1] and len(positions[0])==3

def test_interchange_kardex_exclusion_preserves_packing(staff,monkeypatch):
    from app import label_article_rules as rules
    from pypdf import PdfReader
    client,_=staff
    monkeypatch.setattr(rules,'fetch_kardex_flags',lambda company,skus:{sku:-1 for sku in skus})
    result=client.post('/api/v1/store/interchange-labels/prepare',json=body()).json()['items'][0]
    assert result['status']=='PENDING' and result['label_count']==1
    pdf=client.get('/api/v1/store/interchange-labels/queue/'+result['id']+'/pdf')
    assert '03283' in PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
    result=client.post('/api/v1/store/interchange-labels/prepare',json=body(include_kardex=True)).json()['items'][0]
    assert result['status']=='PENDING' and result['label_count']==2
