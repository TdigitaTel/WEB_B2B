from datetime import date,timedelta
from math import ceil,sqrt
from statistics import NormalDist
import io
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from app.bootstrap import main as bootstrap
from app.main import app
from app.replenishment_engine import (Parameters,prepare_context,calculate_article,annotate_central,summarize,resolve_parameters)
bootstrap()


def source_for(skus=('03009',),values=None,stock=2):
    values=values if values is not None else [10]*30
    start=date(2026,4,1);end=start+timedelta(days=len(values)-1)
    return {'captured_at':'2026-02-01T10:00:00+00:00','sales_delegations':['00','01','02','04','05'],'company':1,'start':start.isoformat(),'end':end.isoformat(),
        'articles':[{'sku':sku,'description':'Material '+sku,'unit_type':'UD','created_at':'2020-01-01','area_id':1,'family_id':2,'subfamily_id':3,'type_id':4} for sku in skus],
        'sales':[{'sku':sku,'delegation':'02','day':(start+timedelta(days=i)).isoformat(),'sold':value,'returned':0} for sku in skus for i,value in enumerate(values) if value],
        'stocks':[{'sku':sku,'delegation':delegation,'stock':stock if delegation=='02' else 1000,'incoming':0,'outgoing':0} for sku in skus for delegation in ('00','02')]}


def calculate(source,temporary=None):
    context=prepare_context(source,['02'],[],temporary)
    return calculate_article(source['articles'][0],'02',context,include_daily=True)


def test_regular_formula_and_zero_days_and_pending_inventory():
    source=source_for();source['stocks'][1].update(stock=10,incoming=7,outgoing=4)
    row=calculate(source)
    assert row['daily_mean']==10 and row['daily_std']==0 and row['sales_days']==30
    assert row['inventory_position']==13
    assert row['safety_stock']==0 and row['minimum_stock']==10 and row['maximum_stock']==80
    assert row['final_quantity']==67
    assert row['calculation']['z']==pytest.approx(1.6448536269)
    sparse=calculate(source_for(values=[10 if i%2 else 0 for i in range(30)]))
    assert len(sparse['daily_sales'])==30 and sparse['daily_mean']==5
    assert sparse['method']=='PERCENTIL_EMPIRICO_INTERMITENTE'
    assert sparse['maximum_stock']==40


def test_service_level_sigma_and_constraints():
    row=calculate(source_for(values=[9,10,11]*10),{'service_level':99,'max_coverage_days':2,'multiple':7})
    expected=NormalDist().inv_cdf(.99)*row['daily_std']*sqrt(row['parameters']['lead_days'])
    assert row['safety_stock']==pytest.approx(expected) and row['maximum_stock']==20
    assert row['final_quantity']==21
    disabled=calculate(source_for(),{'enabled':False})
    assert disabled['final_quantity']==0
    with pytest.raises(ValueError):Parameters(manual_min=5,manual_max=2)
    with pytest.raises(ValueError):Parameters(multiple=0)
    with pytest.raises(ValueError):Parameters(service_level=100)


def test_no_sales_returns_missing_and_negative_stock():
    source=source_for(values=[0]*30)
    source['sales']=[{'sku':'03009','delegation':'02','day':'2026-04-03','sold':0,'returned':12}]
    row=calculate(source)
    assert row['daily_mean']==0 and row['returns']==12 and row['final_quantity']==0
    assert 'DEVOLUCIONES_ANOMALAS' in [item['code'] for item in row['recommendations']]
    source['stocks']=[]
    row=calculate(source)
    assert row['stock'] is None and row['final_quantity']==0
    assert 'DATOS_STOCK' in [item['code'] for item in row['recommendations']]
    row=calculate(source_for(stock=-2))
    assert row['inventory_position']==-2 and row['final_quantity']==82


def test_comparables_are_low_confidence_and_not_fabricated_history():
    source=source_for(('A','B','C','TARGET'))
    source['sales']=[row for row in source['sales'] if row['sku']!='TARGET']
    context=prepare_context(source,['02'],[])
    row=calculate_article(source['articles'][-1],'02',context)
    assert row['daily_mean']==0 and row['total_demand']==0
    assert row['comparables']['count']==3 and row['minimum_stock']==10 and row['confidence']=='BAJA'
    assert row['method']=='MINIMO_ORIENTATIVO_COMPARABLES'
    assert row['final_quantity']==8
    source['articles']=source['articles'][1:]
    row=calculate_article(source['articles'][-1],'02',prepare_context(source,['02'],[]))
    assert row['comparables'] is None and row['final_quantity']==0


def test_policy_precedence_and_shared_central_shortage():
    article=source_for()['articles'][0]
    policies=[{'scope':scope,'scope_key':key,'parameters':{'review_days':value},'active':True} for scope,key,value in
        [('GLOBAL','*',8),('AREA','1',9),('FAMILY','2',10),('SUBFAMILY','3',11),('TYPE','4',12),('DELEGATION','02',13),('ARTICLE_DELEGATION','03009|02',14)]]
    parameters,rules,origins=resolve_parameters(article,'02',policies)
    assert parameters['review_days']==14 and rules[-1]=='ARTICLE_DELEGATION:03009|02'
    assert origins['review_days']==rules[-1]
    source=source_for();source['stocks'][0]['stock']=100
    row=calculate(source);second={**row,'delegation':'01','recommendations':[]}
    annotate_central([row,second],source)
    assert row['central_total_requested']==156
    assert 'CENTRAL_INSUFICIENTE' in [item['code'] for item in row['recommendations']]
    assert summarize([row,second])['units_proposed']==156


def login(email='operador@bermudez.test'):
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':email,'password':'123456'}).status_code==200
    return client


def test_api_calculation_export_and_permissions(monkeypatch):
    import app.replenishment as module
    operator=login();client=login('compras001@cliente.test')
    assert client.get('/api/v1/store/replenishment/options').status_code==403
    raw=source_for()
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    prefix='/api/v1/store/replenishment'
    filters={'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']}
    response=operator.post(prefix+'/simulations',json={'filters':filters})
    assert response.status_code==201,response.text
    first=response.json();sid=first['id']
    assert first['summary']['units_proposed']==78
    rows=operator.get(f'{prefix}/simulations/{sid}/results').json()['items'];rid=rows[0]['id']
    baseline=operator.get(f'{prefix}/simulations/{sid}/results/{rid}').json()
    assert len(baseline['daily_sales'])==30
    recalculated=operator.post(f'{prefix}/simulations/{sid}/results/{rid}/recalculate',json={'parameters':{'review_days':1}}).json()
    assert recalculated['final_quantity']==18
    assert operator.get(f'{prefix}/simulations/{sid}/results/{rid}').json()['final_quantity']==78
    adjusted=operator.post(f'{prefix}/simulations/{sid}/results/{rid}/adjustments',json={'quantity':5,'reason':'Revisión operativa','expected_version':1})
    assert adjusted.status_code==200,adjusted.text
    result=adjusted.json();assert result['result']['calculated_quantity']==78
    assert result['result']['recommended_quantity']==78 and result['result']['adjusted_quantity']==5
    assert result['scenario']['summary']['units_proposed']==5
    assert operator.post(f'{prefix}/simulations/{sid}/results/{rid}/adjustments',json={'quantity':6,'reason':'Edición obsoleta','expected_version':1}).status_code==409
    assert operator.patch(f'{prefix}/simulations/{sid}',json={'name':'Escenario','expected_version':2}).status_code==404
    assert operator.get(prefix+'/compare',params={'a':sid,'b':sid}).status_code==404
    exported=operator.get(f'{prefix}/simulations/{sid}/export.xlsx')
    book=load_workbook(io.BytesIO(exported.content));assert book.active['A2'].value=='03009' and book.active['A2'].data_type=='s'
    assert operator.put(prefix+'/policies',json={'scope':'DELEGATION','scope_key':'02','parameters':{'review_days':5}}).status_code==200
    assert operator.put(prefix+'/policies',json={'scope':'DELEGATION','scope_key':'99','parameters':{}}).status_code==422
    assert operator.get(prefix+'/simulations').status_code==405


def test_source_sql_is_read_only_uses_prompt_fields_and_rejects_duplicate_stock(monkeypatch):
    from contextlib import contextmanager
    import app.replenishment_source as module
    calls=[];duplicate=False
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params=()):self.sql=sql;calls.append((sql,params))
        def fetchall(self):
            if 'INFORMATION_SCHEMA' in self.sql:return [{'COLUMN_NAME':name} for name in (('CodigoArticulo','CodigoAlmacen','UnidadSaldo','CodigoEmpresa') if 'vis_ex_stockarticuloalmacen' in self.sql else ('UnidadMedida1_','EX_tipounidad'))]
            if 'FROM dbo.vis_ex_stockarticuloalmacen' in self.sql:return [{'sku':'03009','stock':10}]
            if 'FROM dbo.articulos' in self.sql:return [{'codigoarticulo':'03009','descripcionarticulo':'Material','replenishment_unit':'ROL','unit_source':'UnidadMedida1_','inactivo':0,'fechaalta':date(2020,1,1),'EX_multiplo':6}]
            if 'MovimientoAlmacenCabecera' in self.sql:return [{'sku':'03009','origin':'99','destination':'00','units':3}]
            if 'AlbaranVentaCabecera' in self.sql:return [{'sku':'03009','delegation':'02','day':date(2026,1,5),'sold':4,'returned':1}]
            rows=[{'sku':'03009','delegation':'00','stock':10,'incoming':2,'outgoing':1}]
            return rows*2 if duplicate else rows
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect():yield Connection()
    monkeypatch.setattr(module,'connect_sqlserver',connect)
    from app import replenishment_transit
    monkeypatch.setattr(replenishment_transit,'stock_warehouse_map',lambda:{'99':'00','00':'00'})
    result=module.read_replenishment_source(date(2026,1,1),date(2026,1,31),['03009'])
    assert result['articles'][0]['sku']=='03009'
    assert result['articles'][0]['exit_multiple']==6
    assert result['articles'][0]['unit_type']=='ROL' and result['articles'][0]['unit_source']=='UnidadMedida1_'
    article_sql=next(sql for sql,params in calls if 'FROM dbo.articulos' in sql)
    assert article_sql.index('[UnidadMedida1_]')<article_sql.index('[EX_tipounidad]')
    assert 'EX_multiplo' in article_sql
    assert result['sales'][0]['sold']==4 and result['sales'][0]['returned']==1
    assert len(result['stocks'])==1 and result['stocks'][0]['stock']==10
    assert result['stocks'][0]['incoming']==5 and result['stocks'][0]['outgoing']==4
    assert result['stocks'][0]['incoming_exit']==2 and result['stocks'][0]['incoming_transit']==3
    assert result['warehouse_mapping']=={'99':'00','00':'00'} and result['interchanges_included']
    assert all(sql.strip().upper().startswith('SELECT') for sql,params in calls)
    sales_sql,sales_params=next((sql,params) for sql,params in calls if 'FROM dbo.AlbaranVentaCabecera' in sql)
    assert 'avc.CodigoEmpresa=avl.CodigoEmpresa' in sales_sql
    assert 'avc.SerieAlbaran=avl.SerieAlbaran' in sales_sql
    assert 'avc.IdDelegacion' in sales_sql
    assert sales_params[:2]==(date(2026,1,1),date(2026,2,1))
    warehouse_sql,warehouse_params=next((sql,params) for sql,params in calls if 'FROM dbo.vis_ex_stockarticuloalmacen' in sql)
    assert 'CodigoEmpresa=%s' in warehouse_sql and warehouse_params==('00','99','03009',1)
    assert result['stocks'][0]['stock_warehouses']==['00','99']
    duplicate=True
    with pytest.raises(ValueError,match='más de una fila'):module.read_replenishment_source(date(2026,1,1),date(2026,1,31))


def test_source_context_and_history_differences_are_disclosed(monkeypatch):
    import app.replenishment as module
    raw=source_for();monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    client=login();prefix='/api/v1/store/replenishment';filters={'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']}
    a=client.post(prefix+'/simulations',json={'filters':filters}).json()
    b=client.post(prefix+'/simulations',json={'filters':filters,'source_id':a['id'],'temporary_parameters':{'history_days':10}}).json()
    assert client.get(prefix+'/compare',params={'a':a['id'],'b':b['id']}).status_code==404
    assert client.get(f"{prefix}/simulations/{a['id']}/results").status_code==404  # Replaced calculation is removed.
    rows=client.get(f"{prefix}/simulations/{b['id']}/results",params={'needed_only':True,'alerts_only':True,'q':'Material','sort':'quantity'}).json()
    assert rows['total']==1 and len(rows['items'])==1

@pytest.mark.parametrize('mode,expected', [('EXIT',84),('MANUAL',80),('NONE',78)])
def test_dispatch_multiple_modes(mode,expected):
    source=source_for();source['articles'][0]['exit_multiple']=12
    row=calculate(source,{'multiple_mode':mode,'multiple':10})
    assert row['quantity_before_rounding']==78
    assert row['final_quantity']==expected
    assert row['effective_multiple']==({'EXIT':12,'MANUAL':10,'NONE':None}[mode])
    # A full dispatch group must not add an extra group.
    source['stocks'][1]['stock']=8
    assert calculate(source,{'multiple_mode':'EXIT'})['final_quantity']==72

@pytest.mark.parametrize('value', [None,0,-1,'bad'])
def test_invalid_exit_multiple_requires_review(value):
    source=source_for();source['articles'][0]['exit_multiple']=value
    row=calculate(source,{'multiple_mode':'EXIT'})
    assert row['final_quantity']==0 and row['effective_multiple'] is None
    assert 'MULTIPLO_EXIT_INVALIDO' in [note['code'] for note in row['recommendations']]
    # The same data must not block an explicitly ungrouped calculation.
    assert calculate(source,{'multiple_mode':'NONE'})['final_quantity']==78


def test_dispatch_days_and_decimal_exit_multiple():
    source=source_for();source['articles'][0]['exit_multiple']=2.5
    row=calculate(source,{'multiple_mode':'EXIT','review_days':3,'lead_days':1})
    assert row['calculation']['horizon']==4 and row['maximum_stock']==40
    assert row['quantity_before_rounding']==38 and row['final_quantity']==40
    assert row['calculation']['dispatch_days']==3 and row['calculation']['lead_days']==1
    row=calculate(source,{'multiple_mode':'EXIT','review_days':1,'lead_days':0,'enabled':False})
    assert row['final_quantity']==0


def test_manual_adjustment_must_respect_exit_dispatch_multiple(monkeypatch):
    import app.replenishment as module
    raw=source_for();raw['articles'][0]['exit_multiple']=12
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    client=login();prefix='/api/v1/store/replenishment'
    scenario=client.post(prefix+'/simulations',json={'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'multiple_mode':'EXIT','review_days':7}}).json()
    item=client.get(f"{prefix}/simulations/{scenario['id']}/results").json()['items'][0]
    assert item['final_quantity']==84
    path=f"{prefix}/simulations/{scenario['id']}/results/{item['id']}/adjustments"
    response=client.post(path,json={'quantity':5,'reason':'Prueba de formato','expected_version':1})
    assert response.status_code==422 and 'múltiplo de 12' in response.json()['detail']
    response=client.post(path,json={'quantity':24,'reason':'Dos agrupaciones','expected_version':1})
    assert response.status_code==200 and response.json()['result']['final_quantity']==24


def test_point_keeps_minimum_plus_consumption_until_next_replenishment():
    source=source_for(values=[63.274/30]*30,stock=24)
    row=calculate(source,{'manual_min':21,'review_days':7,'lead_days':1,'multiple_mode':'NONE'})
    assert row['daily_mean']*30==pytest.approx(63.274)
    assert row['expected_cycle_consumption']==pytest.approx(63.274/30*7)
    assert row['replenishment_point']==pytest.approx(21+63.274/30*7) and row['target_stock']==pytest.approx(21+63.274/30*7)
    assert row['final_quantity']==12
    assert row['target_stock']!=row['maximum_stock']
    # The lead time is not added a second time after an explicit minimum.
    assert calculate(source,{'manual_min':21,'review_days':7,'lead_days':5,'multiple_mode':'NONE'})['final_quantity']==12
    source['articles'][0]['exit_multiple']=6
    later=calculate(source,{'manual_min':21,'review_days':14,'multiple_mode':'EXIT'})
    assert later['replenishment_point']==pytest.approx(21+63.274/30*14) and later['quantity_before_rounding']==pytest.approx(21+63.274/30*14-24)
    assert later['final_quantity']==30
    enough=calculate(source_for(values=[63.274/30]*30,stock=40),{'manual_min':21,'review_days':7})
    assert enough['final_quantity']==0


def test_only_explicit_limits_can_reduce_replenishment_point():
    source=source_for(values=[63.274/30]*30,stock=24)
    row=calculate(source,{'manual_min':21,'manual_max':34,'review_days':7,'multiple_mode':'NONE'})
    assert row['replenishment_point']==pytest.approx(21+63.274/30*7) and row['target_stock']==34 and row['final_quantity']==10
    assert 'OBJETIVO_LIMITADO' in [note['code'] for note in row['recommendations']]


def test_article_limit_is_configurable_audited_and_passed_to_exit(monkeypatch):
    import app.replenishment as module
    raw=source_for();calls=[]
    def read(*args):calls.append(args);return dict(raw)
    monkeypatch.setattr(module,'read_replenishment_source',read)
    operator=login();customer=login('compras001@cliente.test');prefix='/api/v1/store/replenishment'
    assert operator.get(prefix+'/settings').json()['article_limit']==20000
    assert customer.put(prefix+'/settings',json={'article_limit':30000}).status_code==403
    assert operator.put(prefix+'/settings',json={'article_limit':100001}).status_code==422
    assert operator.put(prefix+'/settings',json={'article_limit':0}).status_code==422
    response=operator.put(prefix+'/settings',json={'article_limit':30000})
    assert response.status_code==200 and response.json()['article_limit']==30000
    assert operator.get(prefix+'/options').json()['article_limit']==30000
    preview=operator.post(prefix+'/simulations',json={'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'preview_only':True})
    assert preview.status_code==201 and calls[-1][3]==1000  # legacy synchronous path is bounded; /jobs preserves the configured limit
    operator.put(prefix+'/settings',json={'article_limit':20000})


def test_source_handles_more_than_5000_and_enforces_configured_limit(monkeypatch):
    from contextlib import contextmanager
    import app.replenishment_source as module
    calls=[]
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params=()):self.sql=sql;calls.append(sql)
        def fetchall(self):
            if 'vis_ex_stockarticuloalmacen' in self.sql and 'INFORMATION_SCHEMA' in self.sql:
                return [{'COLUMN_NAME':name} for name in ('CodigoArticulo','CodigoAlmacen','UnidadSaldo')]
            if 'FROM dbo.articulos' in self.sql:
                return [{'codigoarticulo':str(i).zfill(5),'descripcionarticulo':'Material','EX_multiplo':6} for i in range(5001)]
            return []
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect():yield Connection()
    monkeypatch.setattr(module,'connect_sqlserver',connect)
    from app import replenishment_transit
    monkeypatch.setattr(replenishment_transit,'stock_warehouse_map',lambda:{'00':'00','99':'00'})
    result=module.read_replenishment_source(date(2026,1,1),date(2026,1,31),max_articles=6000)
    assert len(result['articles'])==5001 and result['article_limit']==6000
    assert any('TOP 6001' in sql for sql in calls)
    with pytest.raises(ValueError,match='límite|más de'):
        module.read_replenishment_source(date(2026,1,1),date(2026,1,31),max_articles=5000)


def test_visible_point_and_maximum_formulas_and_no_consumption_option():
    raw=source_for(values=[63.274/30]*30,stock=24)
    point=calculate(raw,{'simple_formula':True,'manual_min':21,'maximum_days':30,'multiple_mode':'NONE'})
    maximum=calculate(raw,{'simple_formula':True,'manual_min':21,'target_mode':'MAXIMUM','maximum_days':30,'multiple_mode':'NONE'})
    assert point['replenishment_point']==pytest.approx(21+63.274/30*7) and point['maximum_stock']==pytest.approx(84.274)
    assert point['target_stock']==pytest.approx(21+63.274/30*7) and point['final_quantity']==12
    assert maximum['target_stock']==pytest.approx(84.274) and maximum['final_quantity']==61
    assert maximum['calculated_quantity']==pytest.approx(60.274) and maximum['target_mode']=='MAXIMUM'
    assert maximum['calculation_model']=='MAXIMUM_COVERAGE'
    assert 'Stock máximo' in maximum['calculation']['formula']
    excess=calculate(source_for(stock=400),{'simple_formula':True,'maximum_days':30})
    assert excess['overstock'] and excess['excess_stock']==90 and excess['final_quantity']==0
    with pytest.raises(ValueError):Parameters(review_days=14,maximum_days=7)
    # No usar comparables ni una reposición contra stock negativo si se excluyen sin consumo.
    empty=source_for(values=[0]*30,stock=-2)
    excluded=calculate(empty,{'simple_formula':True,'exclude_no_consumption':True,'maximum_days':30})
    assert excluded['no_consumption'] and excluded['final_quantity']==0
    assert 'SIN_CONSUMO_EXCLUIDO' in [r['code'] for r in excluded['recommendations']]
    assert calculate(empty,{'simple_formula':True,'exclude_no_consumption':False,'maximum_days':30})['final_quantity']==2


def test_central_reserves_own_consumption_and_ignores_incoming_for_dispatch():
    raw=source_for();central=raw['stocks'][0];central.update(stock=100,incoming=999,outgoing=10)
    raw['sales'] += [{**row,'delegation':'00','sold':2} for row in list(raw['sales'])]
    row=calculate(raw,{'simple_formula':True,'maximum_days':30,'central_reserve_days':7})
    row['final_quantity']=30
    second={**row,'delegation':'01','recommendations':[]}
    annotate_central([row,second],raw)
    assert row['central_monthly_consumption']==60
    assert row['central_reserve']==16 and row['central_physical_available']==90
    assert row['central_available']==74 and row['central_total_requested']==60
    assert row['central_can_supply'] and second['central_can_supply']
    # La propuesta se comprueba conjuntamente, no se ofrece el saldo completo a cada sede.
    second['final_quantity']=50
    annotate_central([row,second],raw)
    assert row['central_total_requested']==80 and row['central_shortage']==6
    assert not row['central_can_supply'] and not second['central_can_supply']
    assert 'CENTRAL_INSUFICIENTE' in [r['code'] for r in row['recommendations']]
    assert row['final_quantity']==30  # Necesidad no se confunde con despacho autorizado.


def test_central_missing_history_missing_stock_and_negative_data_do_not_allow_dispatch():
    raw=source_for();raw.pop('sales_delegations')
    row=calculate(raw);annotate_central([row],raw)
    assert row['central_available'] is None and not row['central_can_supply']
    assert 'CENTRAL_SIN_DATOS' in [r['code'] for r in row['recommendations']]
    raw['sales_delegations']=['00']
    raw['stocks'][0]['stock']=-1
    annotate_central([row],raw)
    assert row['central_available'] is None and not row['central_can_supply']
    raw['stocks']=raw['stocks'][1:]
    annotate_central([row],raw)
    assert row['central_stock'] is None and not row['central_can_supply']


def test_api_filters_central_overstock_and_zero_consumption(monkeypatch):
    import app.replenishment as module
    raw=source_for(('FILTER-A','FILTER-B','FILTER-C'))
    raw['sales']=[r for r in raw['sales'] if r['sku']!='FILTER-C']
    for stock in raw['stocks']:
        if stock['sku']=='FILTER-B' and stock['delegation']=='00':stock['stock']=1
        if stock['sku']=='FILTER-C' and stock['delegation']=='02':stock['stock']=200
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    client=login();prefix='/api/v1/store/replenishment'
    run=client.post(prefix+'/simulations',json={'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'simple_formula':True,'maximum_days':30,'exclude_no_consumption':True}})
    assert run.status_code==201,run.text
    path=prefix+'/simulations/'+run.json()['id']+'/results'
    def skus(**query):return [row['sku'] for row in client.get(path,params=query).json()['items']]
    assert skus(central_only=True)==['FILTER-A']
    assert skus(overstock_only=True)==['FILTER-C']
    assert skus(consumption='WITHOUT')==['FILTER-C']
    assert skus(consumption='WITH')==['FILTER-A','FILTER-B']
    assert skus(needed_only=True)==['FILTER-A','FILTER-B']
    assert skus(needed_only=True,consumption='WITHOUT')==[]
    assert run.json()['summary']['overstock']==1 and run.json()['summary']['central_covered']==1
    exported=client.get(prefix+'/simulations/'+run.json()['id']+'/export.xlsx',params={'mode':'expanded'})
    book=load_workbook(io.BytesIO(exported.content))
    headers=[cell.value for cell in book.active[1]]
    assert 'Consumo mensual Almeiras' in headers and 'Disponible para despacho Almeiras' in headers


def test_filtered_summary_and_export_all_pages_with_exit_control_characters(monkeypatch):
    import app.replenishment as module
    raw=source_for(tuple(f'00{i:03}' for i in range(55)))
    raw['articles'][0]['description']='=Material\x0b de EXIT'
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    client=login();prefix='/api/v1/store/replenishment'
    run=client.post(prefix+'/simulations',json={'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']}})
    assert run.status_code==201,run.text
    path=prefix+'/simulations/'+run.json()['id']
    result=client.get(path+'/results',params={'needed_only':True,'page_size':1}).json()
    assert len(result['items'])==1 and result['total']==55
    assert result['summary']['articles_analyzed']==55 and result['summary']['to_replenish']==55
    response=client.get(path+'/export.xlsx',params={'needed_only':True,'sort':'sku','descending':True})
    assert response.status_code==200
    book=load_workbook(io.BytesIO(response.content));sheet=book.active
    assert book.sheetnames==['Reposición']
    headers=[cell.value for cell in sheet[1]]
    assert 'Disponible previsto' in headers and 'Posición' not in headers
    assert 'Seguridad' not in headers and len(headers)==33 and 'Alerta de reposición / Almeiras' in headers
    assert sheet.max_row==56 and sheet['A2'].value=='00054'
    assert sheet['A56'].value=='00000' and sheet['A56'].data_type=='s'
    assert sheet['B56'].value=='=Material de EXIT' and sheet['B56'].data_type=='s'
    filtered=client.get(path+'/results',params={'q':'00000'}).json()
    assert filtered['summary']['articles_analyzed']==1
    response=client.get(path+'/export.xlsx',params={'q':'00000'})
    assert load_workbook(io.BytesIO(response.content)).active.max_row==2
    empty=client.get(path+'/results',params={'consumption':'WITHOUT'}).json()
    assert empty['total']==0 and all(value==0 for value in empty['summary'].values())
    response=client.get(path+'/export.xlsx',params={'consumption':'WITHOUT'})
    assert load_workbook(io.BytesIO(response.content)).active.max_row==1


def test_calendar_month_average_estimates_incomplete_month_and_includes_zero_month():
    raw=source_for(values=[0]*30)
    raw.update(start='2026-01-01',end='2026-03-10')
    raw['sales']=[{'sku':'03009','delegation':'02','day':day,'sold':amount,'returned':0} for day,amount in [('2026-01-05',60),('2026-02-05',40),('2026-03-05',20)]]
    row=calculate(raw,{'simple_formula':True,'multiple_mode':'NONE'})
    assert row['monthly_mean']==pytest.approx(54) and row['daily_mean']==pytest.approx(1.8)
    months=row['monthly_consumption']
    assert [m['observed_days'] for m in months]==[31,28,10]
    assert [m['monthly_consumption'] for m in months]==pytest.approx([60,40,62])
    assert [m['estimated'] for m in months]==[False,False,True]
    raw['sales']=[sale for sale in raw['sales'] if not sale['day'].startswith('2026-02')]
    assert calculate(raw)['monthly_mean']==pytest.approx((60+0+62)/3)


def test_partial_start_and_end_leap_month_and_history_window():
    raw=source_for(values=[0]*30)
    raw.update(start='2024-02-15',end='2024-03-10')
    raw['sales']=[{'sku':'03009','delegation':'02','day':day,'sold':amount,'returned':0} for day,amount in [('2024-02-20',15),('2024-03-05',20)]]
    row=calculate(raw)
    assert row['monthly_mean']==pytest.approx((29+62)/2)
    assert row['monthly_consumption'][0]['observed_days']==15
    short=calculate(raw,{'history_days':5})
    assert short['monthly_mean']==0 and short['monthly_consumption'][0]['observed_days']==5


@pytest.mark.parametrize('monthly,stock,outgoing,expected',[(32.787,11,5,3),(1.639,3,0,0)])
def test_rounds_only_final_dispatch_quantity(monthly,stock,outgoing,expected):
    raw=source_for(values=[monthly/30]*30,stock=stock)
    raw['stocks'][1]['outgoing']=outgoing
    row=calculate(raw,{'simple_formula':True,'multiple_mode':'NONE','service_level':50,'lead_days':1,'review_days':7,'maximum_days':30})
    assert row['minimum_stock']==pytest.approx(monthly/30)
    assert row['replenishment_point']==pytest.approx(monthly/30*8)
    assert row['quantity_before_rounding']==pytest.approx(max(0,monthly/30*8-(stock-outgoing)))
    assert row['final_quantity']==expected


def test_statistical_safety_keeps_decimals_until_final_quantity():
    raw=source_for(values=[0,1,2]*10)
    row=calculate(raw,{'simple_formula':True,'multiple_mode':'NONE'})
    expected=NormalDist().inv_cdf(.95)*row['daily_std']*sqrt(row['parameters']['lead_days'])
    assert row['safety_stock']==pytest.approx(expected)
    assert row['minimum_stock']==pytest.approx(row['daily_mean']+expected)
    assert row['final_quantity']==ceil(max(0,row['target_stock']-row['inventory_position']))


def test_review_days_only_change_cycle_consumption_not_statistical_safety():
    source=source_for(values=[0,1,5]*10)
    first=calculate(source,{'simple_formula':True,'review_days':7,'lead_days':1})
    later=calculate(source,{'simple_formula':True,'review_days':14,'lead_days':1})
    assert first['safety_stock']==pytest.approx(later['safety_stock'])
    assert first['minimum_stock']==pytest.approx(later['minimum_stock'])
    assert later['replenishment_point']-first['replenishment_point']==pytest.approx(first['daily_mean']*7)
    slow=calculate(source,{'simple_formula':True,'review_days':7,'lead_days':4})
    assert slow['safety_stock']==pytest.approx(first['safety_stock']*2)
    immediate=calculate(source,{'simple_formula':True,'lead_days':0})
    assert immediate['safety_stock']==0
    source['sales'] += [{**sale,'delegation':'00'} for sale in list(source['sales'])]
    short=calculate(source,{'simple_formula':True,'central_reserve_days':7})
    long=calculate(source,{'simple_formula':True,'central_reserve_days':14})
    annotate_central([short],source);annotate_central([long],source)
    assert long['central_reserve']-short['central_reserve']==pytest.approx(short['central_daily_mean']*7)


def test_monthly_threshold_does_not_change_calculated_quantity():
    raw=source_for(values=[0.499]+[0]*29,stock=0)
    raw['articles'][0]['unit_type']='ROL'
    params={'simple_formula':True,'multiple_mode':'NONE'}
    original=calculate(raw,params)
    legacy=calculate(raw,{**params,'minimum_monthly_consumption':0.5})
    assert original['monthly_mean']==pytest.approx(0.499)
    assert legacy['final_quantity']==original['final_quantity'] and original['final_quantity']>0
    assert legacy['minimum_stock']==original['minimum_stock']
    assert legacy['unit_type']=='ROL'
    assert not any(note['code']=='CONSUMO_BAJO_UMBRAL' for note in legacy['recommendations'])


@pytest.mark.parametrize('mode',['simple','expanded'])
def test_monthly_threshold_filters_summary_and_excel(monkeypatch,mode):
    import app.replenishment as module
    raw=source_for(('LOW','EQUAL','HIGH'),values=[0]*30,stock=0)
    for stock in raw['stocks']:
        if stock['delegation']=='00':stock['stock']=1000.75
    raw['sales']=[{'sku':sku,'delegation':'02','day':'2026-04-01','sold':quantity,'returned':0} for sku,quantity in [('LOW',0.499),('EQUAL',0.5),('HIGH',0.51)]]
    monkeypatch.setattr(module,'read_replenishment_source',lambda *a:raw)
    client=login();prefix='/api/v1/store/replenishment/simulations'
    response=client.post(prefix,json={'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'simple_formula':True,'multiple_mode':'NONE','minimum_monthly_consumption':0.5}})
    assert response.status_code==201,response.text
    path=prefix+'/'+response.json()['id']
    all_rows=client.get(path+'/results').json()
    assert all_rows['total']==3
    assert next(row for row in all_rows['items'] if row['sku']=='LOW')['final_quantity']>0
    filtered=client.get(path+'/results',params={'minimum_monthly_consumption':0.5}).json()
    assert filtered['total']==2 and filtered['summary']['articles_analyzed']==2
    assert all(row['central_available']==1000.75 for row in filtered['items'])
    assert {row['sku'] for row in filtered['items']}=={'EQUAL','HIGH'}
    exported=client.get(path+'/export.xlsx',params={'minimum_monthly_consumption':0.5,'mode':mode})
    assert exported.status_code==200
    sheet=load_workbook(io.BytesIO(exported.content)).active
    assert sheet.max_row==3 and {sheet['A2'].value,sheet['A3'].value}=={'EQUAL','HIGH'}
    headers=[cell.value for cell in sheet[1]]
    assert ('Unidad' if mode=='simple' else 'Tipo unidad') in headers
    available_column=headers.index('Disponible para despacho' if mode=='simple' else 'Disponible para despacho Almeiras')+1
    assert sheet.cell(2,available_column).value==(1000 if mode=='simple' else 1000.75)
    restored=client.get(path+'/results',params={'minimum_monthly_consumption':0}).json()
    assert restored['total']==3
    assert {row['sku']:row['final_quantity'] for row in restored['items']}=={row['sku']:row['final_quantity'] for row in all_rows['items']}
    assert client.get(path+'/results',params={'minimum_monthly_consumption':-1}).status_code==422


def test_unit_expression_handles_missing_measurement_columns():
    from app.replenishment_source import unit_expression
    class Cursor:
        def execute(self,*a):pass
        def fetchall(self):return []
    value,origin=unit_expression(Cursor())
    assert value==origin=="'Sin unidad'"


@pytest.mark.parametrize('target_mode',['POINT','MAXIMUM'])
def test_optional_safety_flows_into_minimum_targets_and_central(target_mode):
    raw=source_for(values=[0,1,5]*10,stock=0)
    raw['sales'] += [{**sale,'delegation':'00'} for sale in list(raw['sales'])]
    params={'simple_formula':True,'multiple_mode':'NONE','maximum_days':30,'lead_days':4,'target_mode':target_mode}
    enabled=calculate(raw,params)
    disabled=calculate(raw,{**params,'use_safety_stock':False})
    assert enabled['parameters']['use_safety_stock'] is True
    assert enabled['safety_stock']>0
    assert disabled['safety_stock']==0
    assert disabled['minimum_stock']==pytest.approx(disabled['daily_mean']*4)
    for field in ('minimum_stock','replenishment_point','maximum_stock','target_stock'):
        assert enabled[field]-disabled[field]==pytest.approx(enabled['safety_stock'])
    assert disabled['final_quantity']==ceil(disabled['target_stock'])
    assert disabled['daily_std']==enabled['daily_std'] and disabled['total_demand']==enabled['total_demand']
    assert disabled['calculation']['minimum_formula']=='consumo diario × plazo de llegada'
    annotate_central([enabled],raw);annotate_central([disabled],raw)
    assert disabled['central_reserve']==pytest.approx(disabled['central_daily_mean']*11)
    assert enabled['central_reserve']-disabled['central_reserve']==pytest.approx(enabled['safety_stock'])


def test_disabled_safety_does_not_add_an_empirical_buffer_and_respects_manual_minimum():
    raw=source_for(values=[0,1,5]*10)
    row=calculate(raw,{'use_safety_stock':False})
    assert row['safety_stock']==0
    assert row['minimum_stock']==pytest.approx(row['daily_mean'])
    assert row['method']!='PERCENTIL_EMPIRICO_INTERMITENTE'
    manual=calculate(raw,{'use_safety_stock':False,'manual_min':12})
    assert manual['minimum_stock']==12 and manual['safety_stock']==0
    _,_,origins=resolve_parameters(raw['articles'][0],'02',[{'scope':'GLOBAL','scope_key':'*','parameters':{'use_safety_stock':False}}])
    assert origins['use_safety_stock']=='GLOBAL:*'


def test_safety_selection_is_stored_and_previous_result_remains_unchanged(monkeypatch):
    import app.replenishment as module
    raw=source_for(values=[0,1,5]*10)
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    client=login();prefix='/api/v1/store/replenishment'
    filters={'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']}
    params={'simple_formula':True,'use_safety_stock':False,'maximum_days':30}
    result=client.post(prefix+'/simulations',json={'filters':filters,'temporary_parameters':params})
    assert result.status_code==201,result.text
    sid=result.json()['id']
    row=client.get(f'{prefix}/simulations/{sid}/results').json()['items'][0]
    assert row['parameters']['use_safety_stock'] is False and row['safety_stock']==0
    detail=f"{prefix}/simulations/{sid}/results/{row['id']}"
    enabled=client.post(detail+'/recalculate',json={'parameters':{'use_safety_stock':True}})
    assert enabled.status_code==200,enabled.text
    assert enabled.json()['safety_stock']>0
    saved=client.get(detail).json()
    assert saved['parameters']['use_safety_stock'] is False and saved['safety_stock']==0


def test_history_median_modes_weekly_sales_and_returns():
    source=source_for(values=[0,2,2,8,0,4,4,4,0,0])  # Wednesday through Friday
    source['sales'].append({'sku':'03009','delegation':'02','day':'2026-04-02','sold':0,'returned':5})
    source['sales'].append({'sku':'03009','delegation':'01','day':'2026-04-03','sold':999,'returned':0})
    row=calculate(source)
    # Daily net is [0,0,2,8,0,4,4,4,0,0], including the return-only excess.
    assert row['daily_median']==4
    assert row['positive_consumption_days']==5
    assert row['daily_modes']==[4] and row['daily_mode_frequency']==3
    weeks=row['weekly_sales']
    assert [(w['from'],w['to'],w['observed_days']) for w in weeks]==[
        ('2026-04-01','2026-04-05',5),('2026-04-06','2026-04-10',5)]
    assert [w['week_start'] for w in weeks]==['2026-03-30','2026-04-06']
    assert [(w['sold'],w['returned'],w['demand']) for w in weeks]==[(12,5,10),(12,0,12)]
    assert sum(w['sold'] for w in weeks)==row['gross_sales']
    assert sum(w['demand'] for w in weeks)==row['total_demand']
    context=prepare_context(source,['02'],[])
    basic=calculate_article(source['articles'][0],'02',context)
    assert 'weekly_sales' not in basic  # Loaded per opened line; not duplicated in result pages.
    for key in ('safety_stock','minimum_stock','final_quantity'):assert basic[key]==row[key]


def test_history_tied_modes_unique_values_and_zero_weeks():
    tied=calculate(source_for(values=[1,1,3,3]))
    assert tied['daily_median']==2 and tied['daily_modes']==[1,3]
    assert tied['daily_mode_frequency']==2
    unique=calculate(source_for(values=[1,2,3]))
    assert unique['daily_modes']==[] and unique['daily_mode_frequency']==1
    zero=calculate(source_for(values=[0]*14))
    assert zero['daily_median'] is None and zero['daily_modes']==[]
    assert zero['positive_consumption_days']==0 and zero['daily_mode_frequency']==0
    assert len(zero['weekly_sales'])==3
    assert all(w['sold']==0 for w in zero['weekly_sales'])


def test_history_uses_effective_window_and_article_creation():
    source=source_for(values=[100]*7+[2]*7)
    row=calculate(source,{'history_days':7})
    assert row['daily_median']==2 and row['daily_mode_frequency']==7
    assert sum(w['sold'] for w in row['weekly_sales'])==14
    assert row['weekly_sales'][0]['from']=='2026-04-08'
    source['articles'][0]['created_at']='2026-04-12'
    row=calculate(source)
    assert row['daily_mode_frequency']==3 and row['weekly_sales'][0]['from']=='2026-04-12'



def test_history_median_modes_ignore_zero_days_in_sparse_year():
    row=calculate(source_for(values=[0]*346+[1]*15+[3]*5))
    assert row['observed_days']==366 and row['positive_consumption_days']==20
    assert row['daily_median']==1 and row['daily_modes']==[1]
    assert row['daily_mode_frequency']==15
    assert len(row['daily_sales'])==366
    assert sum(w['observed_days'] for w in row['weekly_sales'])==366
    single=calculate(source_for(values=[0,0,5,0]))
    assert single['daily_median']==5 and single['positive_consumption_days']==1
    assert single['daily_modes']==[]  # No repeated value.
    decimal=calculate(source_for(values=[0,.25,.25,0,1.5]))
    assert decimal['daily_median']==.25 and decimal['daily_modes']==[.25]


def test_history_occurrences_measure_representativeness_without_inventing_median_dates():
    row=calculate(source_for(values=[0,2,2,8,0,4,4,4,0,0]))
    assert row['daily_median']==4 and row['daily_median_frequency']==3
    assert row['daily_median_dates']==['2026-04-06','2026-04-07','2026-04-08']
    assert row['daily_mode_occurrences']==[{'value':4,'count':3,'dates':row['daily_median_dates']}]
    assert row['positive_consumption_days']==6
    # Interpolated medians need not be observed: never mark a fabricated occurrence.
    interpolated=calculate(source_for(values=[0,1,1,3,3,0]))
    assert interpolated['daily_median']==2 and interpolated['daily_median_frequency']==0
    assert interpolated['daily_median_dates']==[]
    assert interpolated['daily_mode_occurrences']==[
        {'value':1,'count':2,'dates':['2026-04-02','2026-04-03']},
        {'value':3,'count':2,'dates':['2026-04-04','2026-04-05']}]
    empty=calculate(source_for(values=[0]*10))
    assert empty['daily_median_frequency']==0 and empty['daily_median_dates']==[]
    assert empty['daily_mode_occurrences']==[]


def test_history_occurrence_dates_are_net_consumption_not_weekly_sales_or_returns():
    source=source_for(values=[5,5,5,5])
    source['sales'] += [
        {'sku':'03009','delegation':'02','day':'2026-04-01','sold':0,'returned':3},
        {'sku':'03009','delegation':'02','day':'2026-04-02','sold':0,'returned':3},
        {'sku':'03009','delegation':'02','day':'2026-04-03','sold':0,'returned':9}]
    row=calculate(source)
    assert row['daily_median']==2 and row['daily_median_frequency']==2
    assert row['daily_median_dates']==['2026-04-01','2026-04-02']
    assert row['daily_mode_occurrences']==[{'value':2,'count':2,'dates':['2026-04-01','2026-04-02']}]
    assert row['gross_sales']==20 and sum(w['sold'] for w in row['weekly_sales'])==20


@pytest.mark.parametrize('multiple,expected',[(12,84),(2.5,80),(1,78),(None,None),(0,None),(-2,None),('bad',None)])
def test_both_dispatch_proposals_from_same_need(multiple,expected):
    source=source_for();source['articles'][0]['exit_multiple']=multiple
    row=calculate(source,{'simple_formula':True,'multiple_mode':'NONE'})
    assert row['quantity_without_multiple']==row['final_quantity']==78
    assert row['quantity_with_exit_multiple']==expected
    assert row['exit_multiple_valid']==(expected is not None)
    # Snapshots must survive annotation without changing the dispatch reference.
    annotate_central([row],source)
    assert row['central_total_without_multiple']==78
    assert row['central_total_with_exit_multiple']==expected


def test_dispatch_comparison_exclusions_and_saved_manual_override():
    from app.replenishment_engine import quantity_comparison
    source=source_for();source['articles'][0]['exit_multiple']=12
    disabled=calculate(source,{'enabled':False})
    assert disabled['quantity_without_multiple']==disabled['quantity_with_exit_multiple']==0
    excluded=calculate(source_for(values=[0]*30,stock=-3),{'simple_formula':True,'exclude_no_consumption':True})
    assert excluded['quantity_without_multiple']==excluded['quantity_with_exit_multiple']==0
    legacy=calculate(source,{'multiple_mode':'EXIT','simple_formula':True})
    for key in ('quantity_without_multiple','quantity_with_exit_multiple','comparison_eligible'):legacy.pop(key)
    assert quantity_comparison(legacy)['quantity_without_multiple']==78
    assert quantity_comparison(legacy)['quantity_with_exit_multiple']==84
    legacy['adjusted_quantity']=25
    assert quantity_comparison(legacy)['quantity_without_multiple']==25
    assert quantity_comparison(legacy)['quantity_with_exit_multiple']==36
    legacy['manually_excluded']=True
    assert quantity_comparison(legacy)['quantity_with_exit_multiple']==0


def test_central_coverage_distinguishes_both_joint_proposals():
    source=source_for();source['articles'][0]['exit_multiple']=12
    source['stocks'][0]['stock']=160
    first=calculate(source,{'simple_formula':True,'multiple_mode':'NONE'})
    second={**first,'delegation':'01'}
    annotate_central([first,second],source)
    for row in [first,second]:
        assert row['central_total_without_multiple']==156
        assert row['central_total_with_exit_multiple']==168
        assert row['central_covers_without_multiple'] is True
        assert row['central_covers_with_exit_multiple'] is False
        assert row['final_quantity']==78


@pytest.mark.parametrize('mode',['simple','expanded'])
def test_excel_exports_both_proposals_and_invalid_exit_multiple(monkeypatch,mode):
    import app.replenishment as module
    raw=source_for(('VALID','INVALID'))
    raw['articles'][0]['exit_multiple']=12
    monkeypatch.setattr(module,'read_replenishment_source',lambda *a:raw)
    client=login();prefix='/api/v1/store/replenishment/simulations'
    response=client.post(prefix,json={'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'simple_formula':True,'multiple_mode':'NONE'}})
    assert response.status_code==201,response.text
    path=prefix+'/'+response.json()['id']
    rows=client.get(path+'/results').json()['items']
    assert next(row for row in rows if row['sku']=='VALID')['quantity_with_exit_multiple']==84
    exported=client.get(path+'/export.xlsx',params={'mode':mode})
    assert exported.status_code==200
    sheet=load_workbook(io.BytesIO(exported.content)).active
    headers=[cell.value for cell in sheet[1]]
    base=headers.index('A reponer sin agrupación');grouped=headers.index('A reponer con múltiplos EXIT')
    data={row[0]:row for row in sheet.iter_rows(min_row=2,values_only=True)}
    assert data['VALID'][base]==78 and data['VALID'][grouped]==84
    assert data['INVALID'][base]==78 and data['INVALID'][grouped]=='Revisar múltiplo EXIT'


@pytest.mark.parametrize('basis,reference,quantity',[('MEAN',211/30,57),('MEDIAN',2,16),('MODE',1,8)])
def test_optional_consumption_basis_controls_all_targets(basis,reference,quantity):
    raw=source_for(values=[1]*11+[2]*10+[20]*9,stock=0)
    params={'simple_formula':True,'multiple_mode':'NONE','use_safety_stock':False,'maximum_days':30,'consumption_basis':basis}
    row=calculate(raw,params)
    assert row['daily_reference']==pytest.approx(reference)
    assert row['daily_mean']==pytest.approx(211/30)
    assert row['minimum_stock']==pytest.approx(reference)
    assert row['replenishment_point']==pytest.approx(reference*8)
    assert row['maximum_stock']==pytest.approx(reference*31)
    assert row['final_quantity']==quantity
    assert row['statistic_available'] is True
    raw['sales'] += [{**sale,'delegation':'00'} for sale in list(raw['sales'])]
    annotate_central([row],raw)
    assert row['central_reserve']==pytest.approx(reference*8)
    assert row['central_daily_mean']==pytest.approx(211/30)


def test_mode_ties_and_no_repeated_positive_demand_do_not_fall_back_to_mean():
    params={'simple_formula':True,'multiple_mode':'NONE','use_safety_stock':False,'consumption_basis':'MODE'}
    tied=calculate(source_for(values=[1,2,3]*10,stock=0),params)
    assert tied['daily_reference']==3
    assert any(note['code']=='MODA_MULTIPLE' for note in tied['recommendations'])
    absent=calculate(source_for(values=list(range(1,31)),stock=50),params)
    assert absent['statistic_available'] is False
    assert absent['final_quantity']==absent['quantity_without_multiple']==absent['quantity_with_exit_multiple']==0
    assert absent['overstock'] is False
    assert any(note['code']=='SIN_MODA' for note in absent['recommendations'])
    empty=calculate(source_for(values=[0]*30),params)
    assert empty['final_quantity']==0 and empty['statistic_available'] is True


@pytest.mark.parametrize('mode',['simple','expanded'])
def test_export_keeps_selected_basis_and_zero_decimal_excess(monkeypatch,mode):
    import app.replenishment as module
    raw=source_for(values=[1]*11+[2]*10+[20]*9,stock=100.25)
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    client=login();prefix='/api/v1/store/replenishment/simulations'
    result=client.post(prefix,json={'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'simple_formula':True,'maximum_days':30,'use_safety_stock':False,'consumption_basis':'MEDIAN'}})
    assert result.status_code==201,result.text
    exported=client.get(prefix+'/'+result.json()['id']+'/export.xlsx',params={'mode':mode})
    book=load_workbook(io.BytesIO(exported.content));sheet=book.active
    headers=[cell.value for cell in sheet[1]];values=[cell.value for cell in sheet[2]]
    assert values[headers.index('Criterio de consumo')]=='Mediana'
    assert values[headers.index('Base diaria utilizada')]==2
    if mode=='expanded':assert values[headers.index('Exceso previsto')]==38


def test_possible_spot_reports_daily_evidence_and_same_calendar_mean_without_removing_demand(monkeypatch):
    from app import replenishment_engine as engine
    raw=source_for(values=[10]*19+[200]+[0]*10,stock=0)
    row=calculate(raw,{'simple_formula':True})
    analysis=row['spot_analysis']
    assert analysis['status']=='POSSIBLE_SPOT'
    assert analysis['normal_daily_median']==10 and analysis['upper_threshold']==30
    assert analysis['outliers']==[{'day':'2026-04-20','demand':200,'times_normal':20}]
    assert analysis['flagged_share_percent']==pytest.approx(200/390*100)
    assert analysis['daily_mean']==13
    assert analysis['daily_mean_without_peaks']==pytest.approx(190/30)
    assert analysis['mean_uplift_percent']==pytest.approx((13-190/30)/(190/30)*100)
    assert row['total_demand']==390 and row['daily_sales'][19]['demand']==200
    assert any(note['code']=='POSIBLE_SPOT' for note in row['recommendations'])
    original=engine.spot_analysis
    monkeypatch.setattr(engine,'spot_analysis',lambda *args:{**original(*args),'status':'NO_OUTLIERS','outliers':[]})
    without_warning=calculate(raw,{'simple_formula':True})
    for key in ('daily_mean','daily_std','minimum_stock','safety_stock','replenishment_point','maximum_stock','final_quantity'):
        assert row[key]==without_warning[key],key


def test_spot_uses_strict_limit_net_demand_and_rejects_sparse_or_empty_history():
    raw=source_for(values=[10]*18+[30,31]+[0]*10)
    row=calculate(raw)
    assert row['spot_analysis']['outliers'][0]['demand']==31
    assert len(row['spot_analysis']['outliers'])==1  # Exactly 3x median is not flagged.
    assert calculate(source_for(values=[10]*6+[200]+[0]*23))['spot_analysis']['status']=='INSUFFICIENT'
    assert calculate(source_for(values=[0]*30))['spot_analysis']['status']=='NO_CONSUMPTION'
    raw=source_for(values=[10]*19+[200]+[0]*10)
    raw['sales'][-1]['returned']=190
    net=calculate(raw)['spot_analysis']
    assert net['status']=='NO_OUTLIERS' and net['normal_daily_median']==10


def test_spot_baseline_preserves_partial_month_normalization_and_selected_history():
    values=[10]*29+[200]+[10]*6  # Full April and six days of May.
    raw=source_for(values=values)
    row=calculate(raw)
    clean=source_for(values=[10]*29+[0]+[10]*6)
    assert row['spot_analysis']['daily_mean_without_peaks']==pytest.approx(calculate(clean)['daily_mean'])
    limited=calculate(raw,{'history_days':6})
    assert limited['spot_analysis']['status']=='INSUFFICIENT'
    assert limited['spot_analysis']['positive_days']==6
    assert limited['spot_analysis']['outliers']==[]


@pytest.mark.parametrize('mode',['simple','expanded'])
def test_single_consumption_91463e_is_marked_and_exported_without_automatic_exclusion(monkeypatch,mode):
    import app.replenishment as module
    raw=source_for(('91463E',),values=[30]+[0]*29,stock=0)
    raw['articles'][0]['exit_multiple']=12
    monkeypatch.setattr(module,'read_replenishment_source',lambda *a:raw)
    client=login();prefix='/api/v1/store/replenishment/simulations'
    response=client.post(prefix,json={'all_consumption_bases':True,'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'simple_formula':True,'use_safety_stock':False}})
    assert response.status_code==201,response.text
    path=prefix+'/'+response.json()['id']
    for basis in ('MEAN','MEDIAN','MODE'):
        row=client.get(path+'/results',params={'consumption_basis':basis}).json()['items'][0]
        assert row['sku']=='91463E' and row['total_demand']==30
        assert row['monthly_mean']==30
        assert row['spot_analysis']['status']=='SINGLE_CONSUMPTION'
        assert row['spot_analysis']['single_consumption']=={'day':'2026-04-01','quantity':30}
        assert row['exceptionality']['level']=='HIGH'
        assert row['exceptionality']['positive_days']==1
        assert row['exceptionality']['top3_share_percent']==100
        assert row['final_quantity']==dict(MEAN=8,MEDIAN=240,MODE=0)[basis]
        exported=client.get(path+'/export.xlsx',params={'mode':mode,'consumption_basis':basis})
        assert exported.status_code==200,exported.text
        sheet=load_workbook(io.BytesIO(exported.content)).active;headers=[cell.value for cell in sheet[1]]
        index=headers.index('Excepcionalidad')
        assert headers[index-1]=='Referencia mensual guardada (30 días en NET_PERIOD_V2)'
        text=sheet.cell(2,index+1).value
        assert 'Alta excepcionalidad' in text and '1 de 30 días' in text and '100.0 %' in text
        assert sheet.cell(2,headers.index('Mayor consumo diario')+1).value==30
        assert sheet.cell(2,headers.index('Fecha mayor consumo')+1).value=='2026-04-01'
    # The rule governs automatic proposals; an explicit operator decision remains possible.
    revised=client.post(path+'/results/'+str(row['id'])+'/adjustments',json={'quantity':12,'reason':'Necesidad comprobada manualmente','expected_version':1})
    assert revised.status_code==200,revised.text
    assert revised.json()['result']['quantity_without_multiple']==12


@pytest.mark.parametrize('values,level,positive,top_share',[
    ([30]+[0]*365,'HIGH',1,100),
    ([30,30]+[0]*364,'HIGH',2,100),
    ([30,30,30]+[0]*363,'HIGH',3,100),
    ([10]*4+[0]*362,'MEDIUM',4,75),
    ([10]*30,'LOW',30,10),
    ([10]*20+[200]+[0]*9,'HIGH',21,55),
    ([30]+[0]*6,'LIMITED_HISTORY',1,100),
    ([0]*30,'NO_CONSUMPTION',0,0),
])
def test_exceptionality_detects_one_two_many_days_concentration_and_frequency(values,level,positive,top_share):
    result=calculate(source_for(values=values))
    info=result['exceptionality']
    assert info['level']==level
    assert info['positive_days']==positive and info['observed_days']==len(values)
    assert info['top3_share_percent']==pytest.approx(top_share)
    assert info['consumption_day_percent']==pytest.approx(positive/len(values)*100)
    if positive:assert info['largest_quantity']==max(values)
    if level=='HIGH':assert 'CONCENTRATION' in info['reasons'] or 'OUTLIERS' in info['reasons']
    if positive==4:assert 'LOW_FREQUENCY' in info['reasons']
    # The diagnostic never removes original quantities.
    assert result['total_demand']==sum(values)


def test_saved_read_projection_migration_and_manual_adjustment(monkeypatch):
    from sqlalchemy import select, update, null
    from app.db import SessionLocal, engine
    from app.models import ReplenishmentResult as Result
    from app.replenishment_read_model import migrate
    import app.replenishment as module
    raw=source_for(values=[10]*20+[200]+[0]*9)
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    client=login();prefix='/api/v1/store/replenishment/simulations'
    response=client.post(prefix,json={'all_consumption_bases':True,'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'simple_formula':True}})
    assert response.status_code==201,response.text
    path=prefix+'/'+response.json()['id']
    before={basis:client.get(path+'/results',params={'consumption_basis':basis}).json() for basis in ('MEAN','MEDIAN','MODE')}
    rid=before['MEAN']['items'][0]['id']
    with SessionLocal() as db:
        row=db.get(Result,rid);original=row.payload
        assert row.filter_data is not None
        assert 'monthly_consumption' not in row.filter_data
        # Simulate an existing installation, including missing projections.
        db.execute(update(Result).where(Result.id==rid).values(filter_data=null()));db.commit()
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:pytest.fail('Read must not contact EXIT'))
    migrate(engine);migrate(engine)
    with SessionLocal() as db:
        assert db.get(Result,rid).payload==original
    for basis in before:
        assert client.get(path+'/results',params={'consumption_basis':basis}).json()==before[basis]
    adjusted=client.post(path+f'/results/{rid}/adjustments',json={'quantity':0,'reason':'Sin necesidad confirmada','expected_version':1})
    assert adjusted.status_code==200,adjusted.text
    for basis in before:
        result=client.get(path+'/results',params={'consumption_basis':basis,'needed_only':True}).json()
        assert result['total']==0 and result['summary']['to_replenish']==0


def test_detail_builds_graph_without_recalculating_proposal(monkeypatch):
    import app.replenishment as module
    raw=source_for(('FAST','OTHER'),values=[10]*29+[200])
    monkeypatch.setattr(module,'read_replenishment_source',lambda *args:raw)
    client=login();prefix='/api/v1/store/replenishment/simulations'
    created=client.post(prefix,json={'all_consumption_bases':True,'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'simple_formula':True}})
    assert created.status_code==201,created.text
    path=prefix+'/'+created.json()['id']
    monkeypatch.setattr(module,'calculate_article',lambda *a,**k:pytest.fail('Opening detail must not recalculate a proposal'))
    monkeypatch.setattr(module,'prepare_context',lambda *a,**k:pytest.fail('Opening detail must not compute all articles/delegations'))
    monkeypatch.setattr(module,'read_replenishment_source',lambda *a,**k:pytest.fail('Opening detail must not read EXIT'))
    for basis in ('MEAN','MEDIAN','MODE'):
        row=client.get(path+'/results',params={'consumption_basis':basis,'q':'FAST'}).json()['items'][0]
        detail=client.get(path+f"/results/{row['id']}",params={'consumption_basis':basis})
        assert detail.status_code==200,detail.text
        assert detail.json()['final_quantity']==row['final_quantity']
        assert detail.json()['daily_reference']==row['daily_reference']
        assert sum(week['sold'] for week in detail.json()['weekly_sales'])==490
        assert len(detail.json()['daily_sales'])==30


@pytest.mark.parametrize('mode',['simple','expanded'])
def test_flag_selection_consumption_range_and_export_use_saved_results(monkeypatch,mode):
    import app.replenishment as module
    from app.db import SessionLocal
    from app.models import ReplenishmentResult as Result
    from sqlalchemy import select, update
    raw=source_for(('HIGH','MEDIUM','LOW','GRAY'),values=[0]*30,stock=0)
    raw['sales']=[{'sku':sku,'delegation':'02','day':f'2026-04-{day:02d}','sold':quantity,'returned':0}
        for sku,values in [('HIGH',[30]+[0]*29),('MEDIUM',[1]*4+[0]*26),('LOW',[1]*30),('GRAY',[0]*30)]
        for day,quantity in enumerate(values,1) if quantity]
    monkeypatch.setattr(module,'read_replenishment_source',lambda *a:raw)
    client=login();prefix='/api/v1/store/replenishment/simulations'
    created=client.post(prefix,json={'all_consumption_bases':True,'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']},'temporary_parameters':{'simple_formula':True}})
    assert created.status_code==201,created.text
    path=prefix+'/'+created.json()['id']
    # Old saved projections must be filterable without recalculation or backfill.
    with SessionLocal() as db:
        for row in db.scalars(select(Result).where(Result.scenario_id==created.json()['id'])):
            projection=dict(row.filter_data);projection.pop('exceptionality_level',None)
            projection['consumption_variants']={key:{k:v for k,v in value.items() if k!='exceptionality_level'} for key,value in projection['consumption_variants'].items()}
            db.execute(update(Result).where(Result.id==row.id).values(filter_data=projection))
        db.commit()
    monkeypatch.setattr(module,'read_replenishment_source',lambda *a:pytest.fail('Filtering must not read EXIT'))
    for basis in ('MEAN','MEDIAN','MODE'):
        for flags,expected in [('HIGH',{'HIGH'}),('MEDIUM',{'MEDIUM'}),('LOW',{'LOW'}),('UNKNOWN',{'GRAY'}),('HIGH,MEDIUM',{'HIGH','MEDIUM'}),('HIGH,MEDIUM,LOW,UNKNOWN',{'HIGH','MEDIUM','LOW','GRAY'}),('',{'HIGH','MEDIUM','LOW','GRAY'})]:
            response=client.get(path+'/results',params={'consumption_basis':basis,'exceptionality_flags':flags})
            assert response.status_code==200,response.text
            result=response.json()
            assert {row['sku'] for row in result['items']}==expected
            assert result['summary']['articles_analyzed']==len(expected)
    params={'exceptionality_flags':'HIGH,LOW','minimum_monthly_consumption':30,'maximum_monthly_consumption':30}
    assert client.get(path+'/results',params=params).json()['total']==2
    params={'exceptionality_flags':'HIGH,MEDIUM','minimum_monthly_consumption':1,'maximum_monthly_consumption':4}
    assert {row['sku'] for row in client.get(path+'/results',params=params).json()['items']}=={'MEDIUM'}
    exported=client.get(path+'/export.xlsx',params={**params,'mode':mode})
    assert exported.status_code==200,exported.text
    sheet=load_workbook(io.BytesIO(exported.content)).active
    assert sheet.max_row==2 and sheet['A2'].value=='MEDIUM'
    assert client.get(path+'/results',params={'maximum_monthly_consumption':0}).json()['items'][0]['sku']=='GRAY'
    for endpoint in ('/results','/export.xlsx'):
        for invalid in ({'maximum_monthly_consumption':-1},{'minimum_monthly_consumption':5,'maximum_monthly_consumption':4},{'exceptionality_flags':'INVALID'}):
            assert client.get(path+endpoint,params=invalid).status_code==422


def test_recurrent_consumption_with_small_peaks_is_not_high_exceptionality():
    # 179 positive days out of 366, with many repeated 1/2/3-unit sales and three peaks.
    values=[1]*67+[2]*59+[3]*50+[7,12,16]+[0]*187
    row=calculate(source_for(values=values));info=row['exceptionality']
    assert info['positive_days']==179 and info['observed_days']==366
    assert info['level']=='LOW' and info['outlier_days']==3
    assert info['outlier_share_percent']==pytest.approx(35/370*100)
    assert info['positive_daily_mean']==pytest.approx(370/179)
    assert info['positive_daily_median']==2
    assert info['analysis_version']==2 and 'OUTLIER_IMPACT' not in info['reasons']
    assert row['total_demand']==370 and row['spot_analysis']['status']=='POSSIBLE_SPOT'


@pytest.mark.parametrize('peak,level',[(99,'LOW'),(100,'HIGH'),(101,'HIGH')])
def test_high_outlier_exceptionality_requires_material_consumption_impact(peak,level):
    row=calculate(source_for(values=[10]*30+[peak]));info=row['exceptionality']
    assert info['level']==level
    assert info['outlier_share_percent']==pytest.approx(peak/(300+peak)*100)
    assert ('OUTLIER_IMPACT' in info['reasons'])==(level=='HIGH')


def test_almeiras_own_need_is_not_counted_as_a_transfer_from_itself():
    raw=source_for(values=[10]*30,stock=0)
    raw['sales'] += [{**row,'delegation':'00'} for row in raw['sales']]
    raw['stocks'][0]['stock']=0
    context=prepare_context(raw,['00','02'],[],{'simple_formula':True})
    rows=[calculate_article(raw['articles'][0],code,context) for code in ['00','02']]
    annotate_central(rows,raw)
    central,branch=rows
    assert central['final_quantity']>0 and central['stock']==0 and central['gross_sales']==300
    assert central['central_total_requested']==branch['final_quantity']
    assert branch['central_total_requested']==branch['final_quantity']
    assert central['central_can_supply'] is False
    assert central['central_covers_without_multiple'] is None
    assert not any(note['code'].startswith('CENTRAL_') for note in central['recommendations'])
