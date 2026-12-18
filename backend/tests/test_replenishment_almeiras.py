from contextlib import contextmanager
from datetime import date
import sqlite3

from app import replenishment_source, replenishment_transit
from app.replenishment_engine import prepare_context, calculate_article, annotate_central


def test_almeiras_uses_only_configured_stock_warehouses_and_company(monkeypatch):
    db=sqlite3.connect(':memory:');db.row_factory=sqlite3.Row
    db.execute("ATTACH DATABASE ':memory:' AS dbo")
    db.execute('CREATE TABLE dbo.vis_ex_stockarticuloalmacen (CodigoEmpresa INT, CodigoAlmacen TEXT, CodigoArticulo TEXT, UnidadSaldo REAL)')
    db.executemany('INSERT INTO dbo.vis_ex_stockarticuloalmacen VALUES (?,?,?,?)',[(1,'00','A',4),(1,'99','A',6),(1,'98','A',100),(2,'00','A',500)])
    class Cursor:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def execute(self,sql,params=()):self.sql,self.params=sql,params
        def fetchall(self):
            if 'INFORMATION_SCHEMA' in self.sql:
                fields=('CodigoEmpresa','CodigoAlmacen','CodigoArticulo','UnidadSaldo') if 'vis_ex_stockarticuloalmacen' in self.sql else ()
                return [{'COLUMN_NAME':x} for x in fields]
            if 'FROM dbo.articulos' in self.sql:return [{'codigoarticulo':'A','descripcionarticulo':'A','fechaalta':date(2020,1,1)}]
            if 'FROM dbo.vis_ex_stockarticuloalmacen' in self.sql:return [dict(r) for r in db.execute(self.sql.replace('%s','?'),self.params)]
            if 'FROM dbo.VIS_EX_StockVentasDelegacion' in self.sql:return [{'sku':'A','delegation':'00','stock':999,'incoming':2,'outgoing':1}]
            return []
    class Connection:
        def cursor(self):return Cursor()
    @contextmanager
    def connect():yield Connection()
    monkeypatch.setattr(replenishment_source,'connect_sqlserver',connect)
    monkeypatch.setattr(replenishment_transit,'stock_warehouse_map',lambda:{'00':'00','99':'00','02':'02'})
    monkeypatch.setattr(replenishment_transit,'fetch_transits',lambda cursor,batch:[])
    result=replenishment_source.read_replenishment_source(date(2026,1,1),date(2026,1,31),['A'])
    row=result['stocks'][0]
    assert row['stock']==10 and row['stock_warehouses']==['00','99']
    assert row['incoming']==2 and row['outgoing']==1
    db.close()


def test_almeiras_store_proposal_does_not_add_other_delegations_consumption():
    source={'consumption_method':'NET_PERIOD_V2','start':'2026-01-01','end':'2026-01-31','sales_delegations':['00','02'],
        'articles':[{'sku':'A','description':'A','created_at':'2020-01-01','exit_multiple':1}],
        'stocks':[{'sku':'A','delegation':'00','stock':0,'incoming':0,'outgoing':0}],
        'sales':[{'sku':'A','delegation':'00','day':'2026-01-05','sold':31,'returned':0},
                 {'sku':'A','delegation':'02','day':'2026-01-05','sold':3100,'returned':0}]}
    params={'simple_formula':True,'lead_days':0,'review_days':10,'use_safety_stock':False}
    context=prepare_context(source,['00'],[],params)
    row=calculate_article(source['articles'][0],'00',context)
    annotate_central([row],source)
    assert row['daily_mean']==1 and row['quantity_without_multiple']==10
    assert row['central_can_supply'] is False
