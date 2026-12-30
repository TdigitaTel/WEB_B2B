import pytest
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

@pytest.fixture(autouse=True)
def nueva_api_configurada(monkeypatch):
    monkeypatch.setattr(settings, 'exit_api_client_id', 12)
    monkeypatch.setattr(settings, 'exit_api_key', 'test-api-key')
    monkeypatch.setattr(worker, 'resolve_active_series', lambda db, company, delegation: {'series_code':'AL'})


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
    def uncertain(*args, **kwargs):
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

def test_decimal_quantity_is_sent_without_changing_value(monkeypatch):
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    sent=[]
    def reject(*args, **kwargs):
        from app.exit_api_client import ExitApiRejected
        sent.append(args[3])
        raise ExitApiRejected('Rechazado para la prueba')
    monkeypatch.setattr(worker, 'create_order', reject)
    oid=make_order('WEB-API-DECIMAL', Decimal('1.5'))
    with SessionLocal() as db:
        assert worker.process_one(db)
        assert sent[0]['Lineas'][0]['Unidades'] == 1.5
        assert event_for(db,oid).sync_status == SyncStatus.error

def test_verified_order_is_bound_and_lines_reconciled(monkeypatch):
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    monkeypatch.setattr(worker, 'create_order', lambda *args, **kwargs: ExitOrderIdentity(2026, 'AL', 321))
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
            event.sync_status = SyncStatus.synced
            db.commit()
    with SessionLocal() as db:
        db.get(ExitApiSettings,1).enabled=False;db.commit()

def test_api_response_is_saved_and_credentials_removed(monkeypatch):
    import httpx
    from app.models import ExitApiCallLog
    from app.exit_api_client import create_order
    monkeypatch.setattr(settings, 'exit_api_password', 'secret-test-42')
    def respond(request):
        if request.url.path.endswith('/api/Token'):
            return httpx.Response(200,json={'access_token':'very-private-token'})
        assert request.headers.get('authorization', '') == 'Bearer very-private-token'
        return httpx.Response(201, json={'documento':{'EjercicioPedido':2026,'SeriePedido':'AL','NumeroPedido':892,'Lineas':[{'CodigoArticulo':'00042','Unidades':2}]}, 'observaciones':'Pedido de venta creado correctamente.', 'token':'very-private-token','message':'secret-test-42'})
    monkeypatch.setattr(worker, 'create_order', lambda *args, **kwargs: create_order(*args, transport=httpx.MockTransport(respond), **kwargs))
    monkeypatch.setattr(worker, 'fetch_exit_orders_live', lambda *args, **kwargs: [])
    oid=make_order('WEB-API-LOG')
    with SessionLocal() as db:
        assert worker.process_one(db)
        order=db.scalar(select(Order).where(Order.public_id==oid))
        call=db.scalar(select(ExitApiCallLog).where(ExitApiCallLog.order_id==order.id))
        assert call.method=='POST' and call.order_number==order.order_number
        assert call.request_body['CodigoCliente']=='CLI00001'
        assert call.request_body['SeriePedido']=='AL' and call.request_body['IdDelegacion']=='ALM'
        assert 'Delegación solicitada: ALM' in call.request_body['Observaciones']
        assert 'EX_CreadoPideFacil' not in call.request_body
        assert 'WEB-API-LOG' in call.request_body['Observaciones']
        assert call.request_body['Lineas'][0]['CodigoArticulo']=='00042'
        assert call.request_body['Lineas'][0]['EX_TipoPedVLinKARDEX']=='NO'
        assert 'EX_ArticuloKARDEX' not in call.request_body['Lineas'][0]
        assert call.response_status==201 and call.state=='RESPUESTA'
        assert '892' in call.response_body
        assert 'secret-test-42' not in call.response_body and 'very-private-token' not in call.response_body
        assert call.response_at is not None
        assert event_for(db,oid).sync_status==SyncStatus.error


def test_api_timeout_is_saved_without_retry(monkeypatch):
    import httpx
    from app.models import ExitApiCallLog
    from app.exit_api_client import create_order
    monkeypatch.setattr(settings, 'exit_api_password', 'secret-test-42')
    calls=[]
    def timeout(request):
        if request.url.path.endswith('/api/Token'): return httpx.Response(200,json={'access_token':'token'})
        calls.append(1)
        raise httpx.ReadTimeout('network detail', request=request)
    monkeypatch.setattr(worker, 'create_order', lambda *args, **kwargs: create_order(*args, transport=httpx.MockTransport(timeout), **kwargs))
    oid=make_order('WEB-API-LOG-TIMEOUT')
    with SessionLocal() as db:
        assert worker.process_one(db)
        order=db.scalar(select(Order).where(Order.public_id==oid))
        call=db.scalar(select(ExitApiCallLog).where(ExitApiCallLog.order_id==order.id))
        assert call.state=='SIN_RESPUESTA' and call.error=='ReadTimeout' and call.response_status is None
        assert not worker.process_one(db)
    assert len(calls)==1


@pytest.fixture
def exit_api_accounts():
    from sqlalchemy import delete
    from app.auth import hash_password
    from app.models import AuditEvent, AuthSession, ExitApiSettings, OperatorAccess
    ids=[]
    with SessionLocal() as db:
        for code, role in [('administrador', 'OPERADOR_TIENDA'), ('RPA', 'OPERADOR_TIENDA'), ('admini', 'ADMIN')]:
            user=User(email=code+'@test.invalid', access_code=code, full_name='Administrador', role=role,
                      active=True, password_hash=hash_password('password123'))
            db.add(user); db.flush(); ids.append(user.id)
            db.add(OperatorAccess(user_id=user.id, exit_code=code, permissions={'settings':True}))
        db.commit()
    try:
        yield
    finally:
        with SessionLocal() as db:
            row=db.get(ExitApiSettings,1)
            if row:
                row.enabled=False
            for model, column in ((AuthSession, AuthSession.user_id), (AuditEvent, AuditEvent.user_id),
                                  (OperatorAccess, OperatorAccess.user_id), (User, User.id)):
                db.execute(delete(model).where(column.in_(ids)))
            db.commit()


def test_only_named_exit_users_can_manage_api_and_view_logs(monkeypatch, exit_api_accounts):
    from fastapi.testclient import TestClient
    from app.main import app
    monkeypatch.setattr(settings, 'exit_api_password', 'test-password')
    anonymous=TestClient(app)
    assert anonymous.get('/api/v1/store/exit-api-settings/calls').status_code==401
    for code, permitted in [('administrador', True), ('RPA', True), ('admini', False)]:
        client=TestClient(app)
        assert client.post('/api/v1/auth/login',json={'email':code,'password':'password123'}).status_code==200
        info=client.get('/api/v1/store/exit-api-settings')
        assert info.status_code==200 and info.json()['can_manage'] is permitted
        result=client.put('/api/v1/store/exit-api-settings',json={'enabled':True})
        assert result.status_code==(200 if permitted else 403),result.text
        logs=client.get('/api/v1/store/exit-api-settings/calls')
        assert logs.status_code==(200 if permitted else 403),logs.text
        if permitted:
            assert any(row['order_number']=='WEB-API-LOG' for row in logs.json()['items'])


def test_api_rejection_records_response(monkeypatch):
    import httpx
    from app.models import ExitApiCallLog
    from app.exit_api_client import create_order
    monkeypatch.setattr(settings, 'exit_api_password', 'secret-test-42')
    transport=httpx.MockTransport(lambda request: httpx.Response(401,json={'error':'Credenciales incorrectas'}))
    monkeypatch.setattr(worker, 'create_order', lambda *args, **kwargs: create_order(*args, transport=transport, **kwargs))
    oid=make_order('WEB-API-LOG-401')
    with SessionLocal() as db:
        assert worker.process_one(db)
        order=db.scalar(select(Order).where(Order.public_id==oid))
        call=db.scalar(select(ExitApiCallLog).where(ExitApiCallLog.order_id==order.id))
        assert call.response_status==401 and 'token' in call.response_body
        assert order.estado_registro_exit=='BLOQUEADO' and event_for(db,oid).sync_status==SyncStatus.error

def test_exit_delivery_date_uses_scheduled_then_local_calculated_then_today():
    from datetime import date
    from types import SimpleNamespace
    now=datetime(2026,12,7,23,30,tzinfo=timezone.utc)
    order=SimpleNamespace(pickup_date=date(2026,12,15), attention_deadline_at=now)
    assert worker.delivery_date(order, now)==date(2026,12,15)
    order.pickup_date=None
    assert worker.delivery_date(order, now)==date(2026,12,8)
    order.attention_deadline_at=None
    assert worker.delivery_date(order, now)==date(2026,12,8)


def test_outgoing_order_contains_calculated_delivery_date(monkeypatch):
    from app.exit_api_client import ExitApiRejected
    from app.models import ExitApiCallLog
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    sent=[]
    def reject(*args, **kwargs):
        sent.append(args[3])
        raise ExitApiRejected('Rechazado para la prueba')
    monkeypatch.setattr(worker, 'create_order', reject)
    oid=make_order('WEB-API-DELIVERY-DATE')
    with SessionLocal() as db:
        order=db.scalar(select(Order).where(Order.public_id==oid))
        order.attention_deadline_at=datetime(2026,12,7,23,30,tzinfo=timezone.utc)
        db.commit()
        assert worker.process_one(db)
        assert sent[0]['FechaEntrega']=='2026-12-08T00:00:00'
        call=db.scalar(select(ExitApiCallLog).where(ExitApiCallLog.order_id==order.id))
        assert call.request_body['FechaEntrega']=='2026-12-08T00:00:00'


def test_missing_series_never_sends_order(monkeypatch):
    from fastapi import HTTPException
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    def missing(*args): raise HTTPException(404, 'No hay una serie PedV activa')
    monkeypatch.setattr(worker, 'resolve_active_series', missing)
    calls=[]
    monkeypatch.setattr(worker, 'create_order', lambda *args, **kwargs: calls.append(1))
    oid=make_order('WEB-API-SIN-SERIE')
    with SessionLocal() as db:
        assert worker.process_one(db)
        assert 'serie PedV activa' in event_for(db,oid).last_error
    assert not calls


def test_partial_order_preserves_identity_without_resending(monkeypatch):
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    calls=[]
    def partial(*args, **kwargs):
        calls.append(1)
        return ExitOrderIdentity(2026, 'AL', 987, needs_review=True)
    monkeypatch.setattr(worker, 'create_order', partial)
    oid=make_order('WEB-API-PARCIAL')
    with SessionLocal() as db:
        assert worker.process_one(db)
        event=event_for(db,oid)
        assert event.payload['exit_identity']=={'year':2026,'series':'AL','number':987}
        assert event.sync_status==SyncStatus.error
        assert not worker.process_one(db)
    assert len(calls)==1


def test_manual_retry_only_for_latest_confirmed_rejection(monkeypatch, exit_api_accounts):
    from app.main import app
    from fastapi.testclient import TestClient
    from app.models import ExitApiCallLog
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    oid=make_order('WEB-API-REENVIO')
    with SessionLocal() as db:
        order=db.scalar(select(Order).where(Order.public_id==oid))
        event_for(db,oid).sync_status=SyncStatus.error
        order.sync_status=SyncStatus.error
        call=ExitApiCallLog(order_id=order.id,order_number=order.order_number,method='POST',
            url='https://example.test/api/PedV',request_body={},state='RESPUESTA',response_status=400)
        db.add(call);db.commit();call_id=call.id
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'RPA','password':'password123'}).status_code==200
    calls=client.get('/api/v1/store/exit-api-settings/calls').json()['items']
    assert next(row for row in calls if row['id']==call_id)['can_retry']
    url=f'/api/v1/store/exit-api-settings/calls/{call_id}/retry'
    assert client.post(url).status_code==200
    assert client.post(url).status_code==409
    with SessionLocal() as db:
        assert event_for(db,oid).sync_status==SyncStatus.pending
        event_for(db,oid).sync_status=SyncStatus.synced
        db.commit()


@pytest.mark.parametrize('status,state,identity',[(201,'RESPUESTA',False),(500,'RESPUESTA',False),(None,'SIN_RESPUESTA',False),(400,'RESPUESTA',True)])
def test_manual_retry_blocks_uncertain_or_created_orders(monkeypatch,exit_api_accounts,status,state,identity):
    from app.main import app
    from fastapi.testclient import TestClient
    from app.models import ExitApiCallLog
    monkeypatch.setattr(settings, 'exit_api_password', 'test')
    oid=make_order(f'WEB-NO-RETRY-{status}-{state}-{identity}')
    with SessionLocal() as db:
        order=db.scalar(select(Order).where(Order.public_id==oid))
        event=event_for(db,oid);event.sync_status=SyncStatus.error
        if identity:event.payload={'exit_identity':{'year':2026,'series':'AL','number':123}}
        call=ExitApiCallLog(order_id=order.id,order_number=order.order_number,method='POST',url='https://example.test/api/PedV',request_body={},state=state,response_status=status)
        db.add(call);db.commit();call_id=call.id
    client=TestClient(app)
    assert client.post('/api/v1/auth/login',json={'email':'RPA','password':'password123'}).status_code==200
    assert client.post(f'/api/v1/store/exit-api-settings/calls/{call_id}/retry').status_code==409
