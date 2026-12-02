from contextlib import contextmanager
from io import BytesIO
import re
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from app import location_labels as module
from app.bootstrap import main as bootstrap
from app.db import SessionLocal
from app.models import User,OperatorAccess,AuthSession,AuditEvent,DelegationWarehouse,LabelMovementSetting
from app.auth import hash_password
from app.main import app
from app.delegations import Delegation

bootstrap()


def location(code='PL01RK39NV01P01',company=1,warehouse='00',description=''):
    return {'company':company,'warehouse':warehouse,'warehouse_name':'Almeiras',
        'location':code,'description':description,**module.components(code)}


@pytest.fixture
def staff(monkeypatch):
    with SessionLocal() as db:
        user=User(email='location-labels@test.local',full_name='Ubicaciones',role='OPERADOR_TIENDA',
            password_hash=hash_password('test1234'),active=True,company_code=1,delegation_code='00')
        db.add(user);db.flush();uid=user.id
        db.add(OperatorAccess(user_id=uid,exit_code='locationtest',permissions={'labels':True,'settings':True}))
        db.commit()
    monkeypatch.setattr(module,'fetch_warehouses',lambda:[{'company_code':c,'code':w,'name':'Almacén '+w} for c,w in ((1,'00'),(1,'99'),(1,'02'),(2,'00'))])
    monkeypatch.setattr(module,'fetch_delegations',lambda:[Delegation(1,'00','Almeiras','','00','Almeiras'),Delegation(1,'02','Ferrol','','02','Ferrol')])
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'location-labels@test.local','password':'test1234'}).status_code==200
    yield client,uid
    with SessionLocal() as db:
        for model in (AuditEvent,AuthSession):db.execute(delete(model).where(model.user_id==uid))
        db.execute(delete(OperatorAccess).where(OperatorAccess.user_id==uid))
        db.execute(delete(User).where(User.id==uid))
        db.execute(delete(LabelMovementSetting).where(LabelMovementSetting.movement_type=='LOCATION'))
        db.commit()


def test_query_joins_full_warehouse_key_and_parameterizes_search_and_codes(monkeypatch):
    calls=[]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params):calls.append((sql,params))
        def fetchall(self):return [{'CodigoEmpresa':1,'CodigoAlmacen':'00 ','Ubicacion':'PL01RK39NV01P01 ',
            'DescripcionUbicacion':None,'OrdenAlmacen':0,'DescripcionAlmacen':'Almeiras'}]
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect():yield Connection()
    monkeypatch.setattr(module,'connect_sqlserver',connect)
    rows=module.fetch_locations(1,'00',"%'",page=2)
    sql,params=calls[-1]
    assert 'a.CodigoEmpresa=u.CodigoEmpresa AND a.CodigoAlmacen=u.CodigoAlmacen' in sql
    assert 'u.DescripcionUbicacion' in sql and 'a.Almacen AS DescripcionAlmacen' in sql
    assert "%'" not in sql and params[:2]==(1,'00')
    assert 'OFFSET 50 ROWS FETCH NEXT 51 ROWS ONLY' in sql
    assert rows[0]['location']=='PL01RK39NV01P01' and rows[0]['position']=='P01'
    assert rows[0]['description']=='' and rows[0]['warehouse_name']=='Almeiras'
    module.fetch_locations(1,'00',codes=["x' OR 1=1"])
    assert calls[-1][1]==(1,'00',"x' OR 1=1") and "x' OR" not in calls[-1][0]
    assert module.fetch_locations(1,'00',codes=[])==[]


def test_scoping_listing_and_no_cross_company_access(staff,monkeypatch):
    client,_=staff
    calls=[]
    monkeypatch.setattr(module,'fetch_locations',lambda *args,**kw:calls.append((args,kw)) or [location()]*51)
    options=client.get('/api/v1/store/location-labels/options').json()
    assert [(w['company_code'],w['code']) for w in options['warehouses']]==[(1,'00')]
    response=client.get('/api/v1/store/location-labels?company=1&warehouse=00')
    assert response.status_code==200 and len(response.json()['items'])==50 and response.json()['has_more']
    for company,warehouse in ((2,'00'),(1,'99'),(1,'02')):
        assert client.get(f'/api/v1/store/location-labels?company={company}&warehouse={warehouse}').status_code==403
    assert len(calls)==1
    assert client.get('/api/v1/store/location-labels?company=1&warehouse=00&page=0').status_code==422


def test_active_additional_warehouse_is_available_even_without_stock_flag(staff):
    client,uid=staff
    with SessionLocal() as db:
        link=DelegationWarehouse(company_code=1,delegation_code='00',warehouse_code='99',delegation_name='Almeiras',warehouse_name='Auxiliar',active=True,use_for_stock=False)
        db.add(link);db.commit()
    try:
        rows=client.get('/api/v1/store/location-labels/options').json()['warehouses']
        assert [row['code'] for row in rows]==['99']  # Configured links take precedence over primary fallback.
        with SessionLocal() as db:
            db.get(DelegationWarehouse,(1,'00','99')).active=False;db.commit()
        assert client.get('/api/v1/store/location-labels/options').json()['warehouses']==[]
    finally:
        with SessionLocal() as db:db.execute(delete(DelegationWarehouse).where(DelegationWarehouse.company_code==1,DelegationWarehouse.delegation_code=='00',DelegationWarehouse.warehouse_code=='99'));db.commit()


def test_pdf_uses_live_descriptions_copies_and_composite_identity(staff,monkeypatch):
    client,_=staff
    rows=[location(),location('PL01RK39NV01P02',description='Zona de tornillería')]
    monkeypatch.setattr(module,'fetch_locations',lambda *a,**kw:rows)
    response=client.put('/api/v1/store/label-settings/LOCATION',json={'label_size':'101.6x76.2','copies':2,'version':0})
    assert response.status_code==200
    body={'locations':[{key:row[key] for key in ('company','warehouse','location')} for row in rows]}
    response=client.post('/api/v1/store/location-labels/pdf',json=body)
    assert response.status_code==200,response.text
    assert response.headers['x-label-count']=='4'
    assert len(re.findall(rb'/Type /Page\b',response.content))==4
    assert client.post('/api/v1/store/location-labels/pdf',json={'locations':[body['locations'][0]]*2}).status_code==422
    assert client.post('/api/v1/store/location-labels/pdf',json={'locations':[{**body['locations'][0],'description':'forged'}]}).status_code==422
    assert client.post('/api/v1/store/location-labels/pdf',json={'locations':[{**body['locations'][0],'company':2}]}).status_code==403
    monkeypatch.setattr(module,'fetch_locations',lambda *a,**kw:[])
    assert client.post('/api/v1/store/location-labels/pdf',json=body).status_code==404
    client.put('/api/v1/store/label-settings/LOCATION',json={'copies':20,'version':1})
    response=client.post('/api/v1/store/location-labels/pdf',json={'locations':[{'company':1,'warehouse':'00','location':f'P{i}'} for i in range(26)]})
    assert response.status_code==422 and '500' in response.json()['detail']


def test_location_pdf_preserves_p_and_po_and_barcode_full_key(monkeypatch):
    placed=[];payloads=[]
    original_text,original_barcode=module.text,module.barcode
    def text(c,value,*args,**kw):placed.append(str(value));return original_text(c,value,*args,**kw)
    def barcode(c,value,*args,**kw):payloads.append(value);return original_barcode(c,value,*args,**kw)
    monkeypatch.setattr(module,'text',text);monkeypatch.setattr(module,'barcode',barcode)
    rows=[location(),location('PL01RK39NV01PO01',warehouse='99',description='Zona A')]
    pdf=module.generate_location_pdf(rows,height_mm=152.4)
    assert payloads==['U1/00/PL01RK39NV01P01','U1/99/PL01RK39NV01PO01']
    assert 'P01' in placed and 'PO01' in placed and 'Descripción: Sin descripción' in placed
    assert 'Descripción: Zona A' in placed and 'ALMACÉN 00 · Almeiras' in placed
    assert re.search(rb'/MediaBox\s*\[\s*0\s+0\s+288\s+432\s*\]',pdf)
    assert module.components('CAJON-OTRO')=={}


def test_module_permission_denies_all_routes(staff):
    client,uid=staff
    with SessionLocal() as db:db.get(OperatorAccess,uid).permissions={'labels':False};db.commit()
    for path in ('/options','?company=1&warehouse=00'):
        assert client.get('/api/v1/store/location-labels'+path).status_code==403
    assert client.post('/api/v1/store/location-labels/pdf',json={'locations':[]}).status_code==403
