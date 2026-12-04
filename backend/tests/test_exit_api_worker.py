from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import select
from app.bootstrap import main as bootstrap
from app.config import settings
from app.db import SessionLocal
from app.exit_api_client import ExitApiUncertain, ExitOrderIdentity
from app.exit_orders import ExitOrderInput, ExitOrderLineInput
from app.models import IntegrationOutbox, Order, OrderItem, SyncStatus, User
from app import exit_order_worker as worker

bootstrap()

def make_order(number, quantity=2):
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.role == 'CLIENTE_ADMIN'))
        order = Order(order_number=number, company_code=0, delegation_code='ALM', customer_code='CLI00001',
                      user_id=user.id, origen_pedido='B2B', estado_registro_exit='BLOQUEADO', subtotal=1, tax_total=0, total=1)
        db.add(order); db.flush()
        db.add(OrderItem(order_id=order.id, sku='00042', description='Material', quantity=quantity, unit='UD',
                         unit_price=1, discount_pct=0, tax_rate=21, line_total=quantity))
        db.add(IntegrationOutbox(aggregate_type='ORDER', aggregate_id=order.public_id, event_type='EXIT_API_ORDER',
                                 payload={}, sync_status=SyncStatus.pending))
        db.commit()
        return order.public_id

def event_for(db, oid):
    return db.scalar(select(IntegrationOutbox).where(IntegrationOutbox.aggregate_id == oid))

def test_timeout_never_reposts_and_stays_out_of_robot_queue(monkeypatch):
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    calls=[]
    def uncertain(*args):
        calls.append(1)
        raise ExitApiUncertain('Resultado sin confirmar')
    monkeypatch.setattr(worker, 'create_order', uncertain)
    oid=make_order('WEB-API-TIMEOUT')
    with SessionLocal() as db:
        assert worker.process_one(db)
        order=db.scalar(select(Order).where(Order.public_id==oid))
        assert order.estado_registro_exit=='BLOQUEADO' and order.nro_pedido_exit is None
        assert event_for(db,oid).sync_status==SyncStatus.error
        assert not worker.process_one(db)
    assert len(calls)==1

def test_decimal_is_not_sent(monkeypatch):
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    monkeypatch.setattr(worker, 'create_order', lambda *args: (_ for _ in ()).throw(AssertionError('no POST')))
    oid=make_order('WEB-API-DECIMAL', Decimal('1.5'))
    with SessionLocal() as db:
        assert worker.process_one(db)
        assert 'decimales' in event_for(db,oid).last_error

def test_verified_order_is_bound_and_lines_reconciled(monkeypatch):
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    monkeypatch.setattr(worker, 'create_order', lambda *args: ExitOrderIdentity(2026, 'AL', 321))
    record=ExitOrderInput(exit_order_id='2026/AL/321', exit_company_code=0, exit_order_year=2026,
                          exit_series='AL', exit_order_number='321', order_number='EXIT-2026-AL-321',
                          customer_code='CLI00001', company_code=0, store_code='ALM', estado_registro_exit='REGISTRADO',
                          source_updated_at=datetime.now(timezone.utc), lines=[ExitOrderLineInput(sku='00042', description='Material', quantity=2, line_number='1')])
    monkeypatch.setattr(worker, 'fetch_exit_orders_live', lambda *args, **kwargs: [record])
    oid=make_order('WEB-API-SUCCESS')
    with SessionLocal() as db:
        assert worker.process_one(db)
        order=db.scalar(select(Order).where(Order.public_id==oid))
        assert order.nro_pedido_exit=='2026/AL/321'
        assert order.estado_registro_exit=='REGISTRADO'
        assert event_for(db,oid).sync_status==SyncStatus.synced
        assert db.scalar(select(OrderItem).where(OrderItem.order_id==order.id)).exit_line_number=='1'

def test_new_orders_route_to_api_or_robot(pickup_schedule, classified_catalog):
    from datetime import date, timedelta
    from fastapi.testclient import TestClient
    from app.main import app
    from app.models import ExitApiSettings
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'compras001@cliente.test','password':'123456'}).status_code in (200, 201)
    store=client.get('/api/v1/stores').json()[0]
    product=client.get('/api/v1/products?page_size=1').json()['items'][0]
    for enabled in (False, True):
        with SessionLocal() as db:
            row=db.get(ExitApiSettings,1)
            if not row:
                row=ExitApiSettings(id=1,enabled=enabled);db.add(row)
            row.enabled=enabled;db.commit()
        assert client.post('/api/v1/cart/items',json={'product_id':product['id'],'quantity':1}).status_code in (200, 201)
        response=client.post('/api/v1/orders',json={'company_code':store['company_code'],'delegation_code':store['code'],
                                                    'pickup_date':(date.today()+timedelta(days=1)).isoformat()})
        assert response.status_code==201,response.text
        with SessionLocal() as db:
            order=db.scalar(select(Order).where(Order.public_id==response.json()['id']))
            event=event_for(db,order.public_id)
            assert order.estado_registro_exit == ('BLOQUEADO' if enabled else 'PENDIENTE')
            assert event.event_type == ('EXIT_API_ORDER' if enabled else 'ORDER_CREATED')
    with SessionLocal() as db:
        db.get(ExitApiSettings,1).enabled=False;db.commit()
