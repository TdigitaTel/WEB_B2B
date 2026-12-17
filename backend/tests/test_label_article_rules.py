from decimal import Decimal
from io import BytesIO
from unittest.mock import MagicMock
import pytest
from pypdf import PdfReader
from sqlalchemy import select
from app.bootstrap import main as bootstrap
from app.db import SessionLocal
from app.models import LabelArticleRule,MaterialArea,MaterialFamily,Product
from app import label_article_rules as rules
from app.label_article_rules import fetch_kardex_flags as real_fetch_kardex_flags
from app.label_article_rules import kardex_exclusion_enabled as real_kardex_exclusion_enabled
from app.purchase_label_pdf import generate_pdf,page_count

bootstrap()

@pytest.fixture(autouse=True)
def default_exclusion(monkeypatch):
    monkeypatch.setattr(rules,'kardex_exclusion_enabled',lambda db:True)



def test_family_rules_apply_to_materials_and_specific_rule_wins():
    with SessionLocal() as db:
        product=db.scalar(select(Product).order_by(Product.id))
        previous=product.material_family_id
        area=MaterialArea(code='LABEL-TEST-AREA',name='Etiqueta prueba')
        db.add(area);db.flush();family=MaterialFamily(code='LABEL-TEST-FAM',name='Calderas',area_id=area.id)
        db.add(family);db.flush();product.material_family_id=family.id
        family_rule=LabelArticleRule(scope='FAMILY',scope_key=str(family.id),mode='UNIT');db.add(family_rule);db.flush()
        assert rules.modes_for(db,[product.sku,'NO-CATALOG'])[product.sku]=='UNIT'
        override=LabelArticleRule(scope='SKU',scope_key=product.sku,mode='NONE');db.add(override);db.flush()
        assert rules.modes_for(db,[product.sku])[product.sku]=='NONE'
        db.delete(override);db.flush();assert rules.modes_for(db,[product.sku])[product.sku]=='UNIT'
        product.material_family_id=previous;db.delete(family_rule);db.delete(family);db.delete(area);db.commit()


def test_unit_none_and_kardex_only_affect_individual_labels(monkeypatch):
    monkeypatch.setattr(rules,'modes_for',lambda db,skus:{'C':'UNIT','N':'NONE','K':'LINE','L':'LINE'})
    monkeypatch.setattr(rules,'fetch_kardex_flags',lambda company,skus:{sku:(-1 if sku=='K' else 0) for sku in skus})
    items=[{'sku':sku,'quantity':qty,'description':'Material '+sku,'supplier_reference':'','unit':'UD'} for sku,qty in [('C',3),('N',5),('K',2),('L',10)]]
    rules.annotate(None,1,items,sku_key='sku',quantity_key='quantity')
    assert [i['_labels'] for i in items]==[3,0,0,1]
    note={'company':1,'year':2026,'series':'AC','number':123,'date':'2026-12-10','order_year':2026,'order_series':'PC','order_number':321,'supplier_code':'P01','supplier_name':'PROVEEDOR','delegation_name':'Almeiras','warehouse':'00','items':items}
    assert page_count(items,True,True)==5
    pages=PdfReader(BytesIO(generate_pdf([(note,True,True)],show_images=False))).pages
    assert len(pages)==5
    assert all('Cantidad: 1 UD' in pages[i].extract_text() for i in range(3))
    packing=pages[-1].extract_text()
    assert all('Material '+sku in packing for sku in ('C','N','K','L'))
    rules.annotate(None,1,items,sku_key='sku',quantity_key='quantity',include_kardex=True)
    assert [i['_labels'] for i in items]==[3,0,1,1]


def test_fractional_units_and_unknown_kardex_do_not_silently_print(monkeypatch):
    monkeypatch.setattr(rules,'modes_for',lambda db,skus:{'C':'UNIT'})
    monkeypatch.setattr(rules,'fetch_kardex_flags',lambda company,skus:{'C':0})
    with pytest.raises(ValueError,match='entero'):rules.annotate(None,1,[{'sku':'C','quantity':Decimal('2.5')}],sku_key='sku',quantity_key='quantity')
    monkeypatch.setattr(rules,'fetch_kardex_flags',lambda company,skus:{})
    with pytest.raises(ValueError,match='Kardex'):rules.annotate(None,1,[{'sku':'C','quantity':1}],sku_key='sku',quantity_key='quantity')


def test_exit_kardex_query_uses_company_and_exact_codes(monkeypatch):
    conn=MagicMock();conn.__enter__.return_value=conn;cursor=conn.cursor.return_value.__enter__.return_value
    cursor.fetchall.return_value=[{'sku':'0001','kardex':-1},{'sku':'0002','kardex':0}]
    monkeypatch.setattr(rules,'connect_sqlserver',lambda:conn)
    assert real_fetch_kardex_flags(1,['0002','0001'])=={'0001':-1,'0002':0}
    sql,params=cursor.execute.call_args.args
    assert 'CodigoEmpresa=%s' in sql and params==(1,'0001','0002')

def test_configuration_endpoint_saves_family_and_material_overrides():
    from fastapi.testclient import TestClient
    from sqlalchemy import delete
    from app.main import app
    from app.models import AuditEvent
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'admin@bermudez.test','password':'123456'}).status_code==200
    with SessionLocal() as db:
        product=db.scalar(select(Product).order_by(Product.id));sku=product.sku;previous=product.material_family_id
        area=MaterialArea(code='LABEL-HTTP-AREA',name='Etiqueta HTTP');db.add(area);db.flush()
        family=MaterialFamily(code='LABEL-HTTP-FAM',name='Termos prueba',area_id=area.id);db.add(family);db.flush()
        product.material_family_id=family.id;family_id=family.id;area_id=area.id;db.commit()
    try:
        base='/api/v1/store/label-settings/article-rules'
        rows=client.get(base+'/families').json()['items']
        entry=next(row for row in rows if row['id']==family_id)
        assert entry['count']>=1 and entry['mode']=='LINE'
        assert client.put(base,json={'scope':'FAMILY','key':str(family_id),'mode':'UNIT'}).status_code==200
        product_row=next(row for row in client.get(base+'/products',params={'family_id':family_id}).json()['items'] if row['sku']==sku)
        assert product_row['mode']=='INHERIT'
        assert client.put(base,json={'scope':'SKU','key':sku,'mode':'NONE'}).status_code==200
        with SessionLocal() as db:assert rules.modes_for(db,[sku])[sku]=='NONE'
        assert client.put(base,json={'scope':'SKU','key':sku,'mode':'INHERIT'}).status_code==200
        with SessionLocal() as db:assert rules.modes_for(db,[sku])[sku]=='UNIT'
        assert client.put(base,json={'scope':'FAMILY','key':'9999999','mode':'UNIT'}).status_code==422
    finally:
        with SessionLocal() as db:
            product=db.scalar(select(Product).where(Product.sku==sku));product.material_family_id=previous
            db.execute(delete(LabelArticleRule).where(LabelArticleRule.scope=='SKU',LabelArticleRule.scope_key==sku))
            db.execute(delete(LabelArticleRule).where(LabelArticleRule.scope=='FAMILY',LabelArticleRule.scope_key==str(family_id)))
            db.execute(delete(AuditEvent).where(AuditEvent.action=='LABEL_ARTICLE_RULE_SAVED',AuditEvent.entity_id.in_([f'SKU:{sku}',f'FAMILY:{family_id}'])))
            db.flush();db.delete(db.get(MaterialFamily,family_id));db.delete(db.get(MaterialArea,area_id));db.commit()

def test_no_individual_label_rule_needs_no_kardex_lookup(monkeypatch):
    monkeypatch.setattr(rules,'modes_for',lambda db,skus:{'C':'NONE'})
    def fail(*args):raise AssertionError('No se necesita consultar Kardex')
    monkeypatch.setattr(rules,'fetch_kardex_flags',fail)
    items=[{'sku':'C','quantity':3}]
    rules.annotate(None,1,items,sku_key='sku',quantity_key='quantity')
    assert items[0]['_labels']==0

def test_global_kardex_setting_and_one_time_override(monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy import delete
    from app.main import app
    from app.models import LabelArticleSettings,AuditEvent
    monkeypatch.setattr(rules,'kardex_exclusion_enabled',real_kardex_exclusion_enabled)
    monkeypatch.setattr(rules,'modes_for',lambda db,skus:{'K':'LINE','N':'NONE'})
    lookups=[]
    def flags(company,skus):lookups.append(1);return {sku:-1 for sku in skus}
    monkeypatch.setattr(rules,'fetch_kardex_flags',flags)
    client=TestClient(app);assert client.post('/api/v1/auth/login',json={'email':'admin@bermudez.test','password':'123456'}).status_code==200
    path='/api/v1/store/label-settings/article-rules/configuration'
    with SessionLocal() as db:
        old=db.get(LabelArticleSettings,1)
        before=(old.exclude_kardex,old.updated_by) if old else None
        if old:db.delete(old);db.commit()
    try:
        assert client.get(path).json()['exclude_kardex'] is True
        with SessionLocal() as db:
            items=[{'sku':'K','quantity':1},{'sku':'N','quantity':1}]
            rules.annotate(db,1,items,sku_key='sku',quantity_key='quantity')
            assert [item['_labels'] for item in items]==[0,0] and len(lookups)==1
            rules.annotate(db,1,items,sku_key='sku',quantity_key='quantity',include_kardex=True)
            assert [item['_labels'] for item in items]==[1,0] and len(lookups)==1
        assert client.put(path,json={'exclude_kardex':False}).status_code==200
        assert client.get(path).json()['exclude_kardex'] is False
        with SessionLocal() as db:
            items=[{'sku':'K','quantity':1},{'sku':'N','quantity':1}]
            rules.annotate(db,1,items,sku_key='sku',quantity_key='quantity')
            assert [item['_labels'] for item in items]==[1,0] and len(lookups)==1
        assert client.put(path,json={'exclude_kardex':'no'}).status_code==422
        assert client.put(path,json={'exclude_kardex':True}).status_code==200
    finally:
        with SessionLocal() as db:
            row=db.get(LabelArticleSettings,1)
            if before is None:
                if row:db.delete(row)
            else:
                if not row:row=LabelArticleSettings(id=1);db.add(row)
                row.exclude_kardex,row.updated_by=before
            db.execute(delete(AuditEvent).where(AuditEvent.action=='LABEL_GENERAL_SETTINGS_SAVED'))
            db.commit()
