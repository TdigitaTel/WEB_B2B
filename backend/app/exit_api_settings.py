"""Switch new web orders between the existing robot and EXIT's API."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from .auth import audit, require_roles
from .config import settings
from .db import get_db
from sqlalchemy import select
from .models import ExitApiCallLog, ExitApiSettings, IntegrationOutbox, Order, OrderStatusHistory, OperatorAccess, SyncStatus, User

router = APIRouter(prefix='/api/v1/store/exit-api-settings', tags=['Integración EXIT'])

class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')
    enabled: bool


def api_enabled(db):
    row = db.get(ExitApiSettings, 1)
    return bool(row and row.enabled)


def can_manage_exit_api(user, db):
    if not user.active or user.role not in {'ADMIN', 'OPERADOR_TIENDA'}:
        return False
    access = db.get(OperatorAccess, user.id)
    if not access:
        return False
    identities = {(user.access_code or '').strip().casefold(), (access.exit_code or '').strip().casefold()}
    return bool(identities & {'administrador', 'rpa'})


def require_exit_api_manager(user: User = Depends(require_roles('ADMIN', 'OPERADOR_TIENDA')), db=Depends(get_db)):
    if not can_manage_exit_api(user, db):
        raise HTTPException(403, 'Solo administrador o RPA pueden gestionar la API EXIT')
    return user


@router.get('')
def read(user: User = Depends(require_roles('ADMIN', 'OPERADOR_TIENDA')), db=Depends(get_db)):
    return {'enabled': api_enabled(db), 'credentials_configured': bool(settings.exit_api_client_id > 0 and settings.exit_api_key and settings.exit_api_username and settings.exit_api_password), 'can_manage': can_manage_exit_api(user, db), 'can_view_logs': can_manage_exit_api(user, db)}


@router.put('')
def save(data: Input, user: User = Depends(require_exit_api_manager), db=Depends(get_db)):
    if data.enabled and not (settings.exit_api_url and settings.exit_api_client_id > 0 and settings.exit_api_key and settings.exit_api_username and settings.exit_api_password):
        raise HTTPException(422, 'Configura primero las credenciales de la API EXIT en el servidor')
    row = db.get(ExitApiSettings, 1)
    if row is None:
        row = ExitApiSettings(id=1, enabled=False)
        db.add(row)
    row.enabled = data.enabled
    audit(db, user, 'EXIT_API_SETTINGS_CHANGED', 'EXIT_API_SETTINGS', '1', {'enabled': data.enabled})
    db.commit()
    return {'enabled': row.enabled, 'credentials_configured': bool(settings.exit_api_client_id > 0 and settings.exit_api_key and settings.exit_api_username and settings.exit_api_password), 'can_manage': can_manage_exit_api(user, db), 'can_view_logs': can_manage_exit_api(user, db)}


def retryable(call, order, event, latest_id):
    return bool(call and order and event and call.id == latest_id
        and call.state == 'RESPUESTA' and call.response_status in (400, 422)
        and call.url.rstrip('/').endswith('/api/PedV')
        and order.origen_pedido == 'B2B' and not order.nro_pedido_exit
        and not order.exit_order_number and not (event.payload or {}).get('exit_identity')
        and event.sync_status == SyncStatus.error)


@router.get('/calls')
def calls(user: User = Depends(require_exit_api_manager), db=Depends(get_db)):
    rows = db.scalars(select(ExitApiCallLog).order_by(ExitApiCallLog.id.desc()).limit(100)).all()
    ids={row.order_id for row in rows}
    orders={row.id:row for row in db.scalars(select(Order).where(Order.id.in_(ids)))} if ids else {}
    public_ids=[row.public_id for row in orders.values()]
    events={}
    if public_ids:
        for event in db.scalars(select(IntegrationOutbox).where(IntegrationOutbox.aggregate_id.in_(public_ids), IntegrationOutbox.event_type=='EXIT_API_ORDER').order_by(IntegrationOutbox.id.desc())):
            events.setdefault(event.aggregate_id,event)
    latest={}
    for row in rows: latest.setdefault(row.order_id,row.id)
    return {'items': [{'id': row.id, 'order_number': row.order_number, 'method': row.method,
                       'url': row.url, 'request_body': row.request_body,
                       'requested_at': row.requested_at, 'response_at': row.response_at,
                       'response_status': row.response_status, 'response_body': row.response_body,
                       'state': row.state, 'error': row.error,
                       'can_retry':retryable(row, orders.get(row.order_id), events.get(orders[row.order_id].public_id) if row.order_id in orders else None, latest[row.order_id])} for row in rows]}


@router.post('/calls/{call_id}/retry')
def retry(call_id: int, user: User = Depends(require_exit_api_manager), db=Depends(get_db)):
    call=db.get(ExitApiCallLog,call_id)
    order=db.get(Order,call.order_id) if call else None
    if not order: raise HTTPException(404,'No se encontró el pedido de la llamada')
    # El trabajador también bloquea primero el evento y después el pedido.
    event=db.scalar(select(IntegrationOutbox).where(IntegrationOutbox.aggregate_id==order.public_id,
        IntegrationOutbox.event_type=='EXIT_API_ORDER').order_by(IntegrationOutbox.id.desc()).with_for_update())
    order=db.scalar(select(Order).where(Order.id==order.id).with_for_update())
    latest=db.scalar(select(ExitApiCallLog.id).where(ExitApiCallLog.order_id==order.id).order_by(ExitApiCallLog.id.desc()).limit(1))
    if not retryable(call,order,event,latest):
        raise HTTPException(409,'Solo se puede reenviar la última llamada rechazada sin pedido creado en EXIT')
    if not (settings.exit_api_url and settings.exit_api_client_id > 0 and settings.exit_api_key and settings.exit_api_username and settings.exit_api_password):
        raise HTTPException(422,'Configura primero las credenciales de la API EXIT')
    event.sync_status=SyncStatus.pending
    event.last_error=None
    order.sync_status=SyncStatus.pending
    db.add(OrderStatusHistory(order_id=order.id,estado_registro_exit=order.estado_registro_exit,changed_by_user_id=user.id,source='EXIT_API',note='Reenvío manual solicitado tras un rechazo de EXIT.'))
    audit(db,user,'EXIT_API_ORDER_RETRY','ORDER',order.public_id,{'call_id':call.id,'previous_status':call.response_status})
    db.commit()
    return {'ok':True,'message':'Pedido preparado para reenviar a EXIT.'}
