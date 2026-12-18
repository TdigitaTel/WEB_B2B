"""Compare saved sales and captured availability; never infer historical stockouts."""
from collections import defaultdict
from .replenishment_engine import demand_statistics, NET_PERIOD_METHOD, committed_outgoing
from .replenishment_source import CALCULATION_DELEGATIONS


def delegation_consumption(source,article,view,calculated_delegations):
    # Use one common effective window, regardless of each branch's replenishment policies.
    window=view['calculation']
    start,end=window['window_start'],window['window_end']
    captured=set(source.get('sales_delegations',calculated_delegations))
    sales=defaultdict(lambda:[0,0])
    for item in source['sales']:
        if item['sku']!=article['sku']:continue
        key=(item['sku'],item['delegation'],item['day'])
        sales[key][0]+=item['sold'];sales[key][1]+=item['returned']
    stocks={item['delegation']:item for item in source['stocks'] if item['sku']==article['sku']}
    common={**source,'start':start,'end':end,'consumption_method':NET_PERIOD_METHOD}
    parameters={**view['parameters'],'history_days':None}
    rows=[]
    for code,name in CALCULATION_DELEGATIONS.items():
        stats=demand_statistics(article,code,common,parameters,sales) if code in captured else None
        stock=stocks.get(code,{})
        physical,outgoing=stock.get('stock'),stock.get('outgoing')
        available=max(0,physical-committed_outgoing(stock)) if physical is not None and outgoing is not None else None
        has_sales=stats is not None and stats['gross_sales']>0
        status=('NOT_CAPTURED' if stats is None else
                ('HAS_SALES' if has_sales else 'NO_SALES')+
                ('_UNKNOWN_STOCK' if available is None else '_NO_AVAILABLE' if available<=0 else '_WITH_AVAILABLE'))
        rows.append({'delegation':code,'name':name,'sales_captured':stats is not None,
            'gross_sales':stats['gross_sales'] if stats else None,'returns':stats['returns'] if stats else None,
            'net_consumption':stats['total_demand'] if stats else None,
            'monthly_mean':stats['monthly_mean'] if stats else None,
            'days_with_sales':sum(1 for (sku,seat,day),(sold,_) in sales.items() if seat==code and start<=day<=end and sold>0) if stats else None,
            'observed_days':stats['days'] if stats else None,
            'months':stats['monthly_consumption'] if stats else [],
            'stock':physical,'outgoing':outgoing,'available':available,'status':status})
    return {'sku':article['sku'],'description':article['description'],'unit':article['unit_type'],
        'window_start':start,'window_end':end,'captured_at':source.get('captured_at'),
        'consumption_method':NET_PERIOD_METHOD,'stock_history_available':False,'items':rows}
