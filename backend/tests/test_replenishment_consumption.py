from copy import deepcopy
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.replenishment_consumption import delegation_consumption
from test_replenishment import source_for,calculate,login


def comparison(raw):
    row=calculate(raw,{'history_days':5})
    return delegation_consumption(raw,raw['articles'][0],row,['02'])


def test_common_window_all_branches_net_returns_and_snapshot_availability():
    raw=source_for(values=[10]*30);raw['consumption_method']='NET_PERIOD_V2'
    raw['sales'] += [dict(sku='03009',delegation='01',day='2026-04-29',sold=4,returned=0),
                     dict(sku='03009',delegation='01',day='2026-04-29',sold=6,returned=12),
                     dict(sku='03009',delegation='01',day='2026-04-01',sold=999,returned=0)]
    raw['stocks'] += [dict(sku='03009',delegation='01',stock=2,outgoing=3,incoming=1000),
                      dict(sku='03009',delegation='04',stock=0,outgoing=0,incoming=99),
                      dict(sku='03009',delegation='05',stock=8,outgoing=1,incoming=0)]
    result=comparison(raw);seats={row['delegation']:row for row in result['items']}
    assert set(seats)=={'00','01','02','04','05'}
    assert (result['window_start'],result['window_end'])==('2026-04-26','2026-04-30')
    assert seats['02']['monthly_mean']==300 and seats['02']['net_consumption']==50
    assert seats['01']['gross_sales']==10 and seats['01']['returns']==12
    assert seats['01']['net_consumption']==-2 and seats['01']['monthly_mean']==-12
    assert seats['01']['days_with_sales']==1 and seats['01']['available']==0
    assert seats['01']['status']=='HAS_SALES_NO_AVAILABLE'  # Negative net is not "no sales".
    assert seats['04']['status']=='NO_SALES_NO_AVAILABLE' and seats['04']['available']==0
    assert seats['05']['status']=='NO_SALES_WITH_AVAILABLE' and seats['05']['available']==7
    assert result['stock_history_available'] is False
    assert sum(month['consumption'] for month in seats['01']['months'])==-2
    assert all(row['observed_days']==5 for row in result['items'])


def test_missing_stock_and_unrecorded_legacy_branches_are_not_zero_sales():
    raw=source_for(values=[0]*30);raw.pop('sales_delegations');raw['stocks']=[]
    before=deepcopy(raw);result=comparison(raw)
    seats={row['delegation']:row for row in result['items']}
    assert seats['02']['gross_sales']==0 and seats['02']['available'] is None
    assert seats['02']['status']=='NO_SALES_UNKNOWN_STOCK'
    assert seats['00']['gross_sales'] is None and seats['00']['monthly_mean'] is None
    assert seats['00']['status']=='NOT_CAPTURED' and seats['00']['months']==[]
    assert raw==before


def test_comparison_endpoint_uses_saved_source_and_ignores_result_filters(monkeypatch):
    from app import replenishment as module
    raw=source_for();raw['consumption_method']='NET_PERIOD_V2'
    monkeypatch.setattr(module,'read_replenishment_source',lambda *a:deepcopy(raw))
    client=login();base='/api/v1/store/replenishment'
    response=client.post(base+'/simulations',json={'filters':{'date_from':raw['start'],'date_to':raw['end'],'delegations':['02']}})
    assert response.status_code==201,response.text
    sid=response.json()['id'];rows=client.get(f'{base}/simulations/{sid}/results').json()['items'];rid=rows[0]['id']
    def forbidden(*a,**kw):raise AssertionError('The comparison must not read live EXIT')
    monkeypatch.setattr(module,'read_replenishment_source',forbidden)
    path=f'{base}/simulations/{sid}/results/{rid}/delegation-consumption'
    result=client.get(path+'?consumption_basis=MEAN')
    assert result.status_code==200,result.text
    assert len(result.json()['items'])==5 and result.json()['captured_at']==raw['captured_at']
    assert client.get(path.replace(sid,'missing')).status_code==404
    assert client.get(path.replace(f'/{rid}/',f'/{rid+100000}/')).status_code==404
    assert TestClient(app).get(path).status_code in (401,403)
    assert client.get(f'{base}/simulations/{sid}/results').json()['items']==rows


def test_batched_comparison_reads_the_articles_saved_batch(client,monkeypatch):
    # Use the real worker publication path; the scenario itself has no sales arrays.
    from test_replenishment_jobs import setup_source,request,PREFIX
    from app import replenishment_worker as worker
    calls=setup_source(monkeypatch,['COMPARE-BATCH'])
    queued=client.post(PREFIX+'/jobs',json=request());assert queued.status_code==202
    assert worker.process_one()
    status=client.get(PREFIX+'/jobs/'+queued.json()['id']).json();sid=status['result']['id']
    row=client.get(f'{PREFIX}/simulations/{sid}/results').json()['items'][0]
    result=client.get(f"{PREFIX}/simulations/{sid}/results/{row['id']}/delegation-consumption")
    assert result.status_code==200,result.text
    assert calls==[['COMPARE-BATCH']]
    assert all(item['gross_sales']==1 for item in result.json()['items'])


# Reuse the worker-test fixture with its job cleanup.
from test_replenishment_jobs import client
