from decimal import Decimal
from contextlib import nullcontext
from datetime import date
from app.procurement_abc import classifications, rank
from app import replenishment_source


def test_abc_boundaries_company_and_delegations():
    sales=[{'sku':'A','delegation':'00','consumption':'8'},
           {'sku':'B','delegation':'00','consumption':'1.5'},
           {'sku':'C','delegation':'01','consumption':'0.5'},
           {'sku':'D','delegation':'01','consumption':'-2'},
           {'sku':'D','delegation':'02','consumption':'2'}]
    result=classifications(sales)
    assert result['company']=={'A':'A','B':'B','C':'C'}
    assert result['delegations']['00']=={'A':'A','B':'B'}
    assert result['delegations']['01']=={'C':'A'}
    assert result['delegations']['02']=={'D':'A'}
    assert 'D' not in result['company']


def test_ties_share_class_and_zero_consumption_has_no_class():
    assert rank({'A':Decimal('8'),'B':Decimal('1'),'C':Decimal('1'),'ZERO':Decimal(0)})=={'A':'A','B':'B','C':'B'}
    assert rank({'ZERO':Decimal(0),'NEG':Decimal('-2')})=={}


def test_company_query_covers_all_delegations_and_filtered_articles(monkeypatch):
    captured=[]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params):captured.append((sql,params))
        def fetchall(self):return [{'sku':'0001','delegation':'09','consumption':Decimal('2.5')}]
    class Connection:
        def cursor(self):return Cursor()
    monkeypatch.setattr(replenishment_source,'connect_sqlserver',lambda: nullcontext(Connection()))
    assert replenishment_source.read_company_abc_consumption(date(2026,1,1),date(2026,1,31))==[{'sku':'0001','delegation':'09','consumption':'2.5'}]
    sql,params=captured[0]
    assert 'avc.CodigoEmpresa=1' in sql
    assert 'IdDelegacion IN' not in sql and 'CodigoArticulo IN' not in sql
    assert params==(date(2026,1,1),date(2026,2,1))
