"""Durable EXIT sender: once POST starts it is never automatically repeated."""
import logging
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select
from .config import settings
from .db import SessionLocal
from .exit_api_client import create_order, order_payload, ExitApiRejected, ExitApiUncertain
from .exit_db import fetch_exit_orders_live
from .exit_order_key import apply_key, record_key
from .exit_orders import upsert_exit_order
from .models import ExitApiCallLog, IntegrationOutbox, Order, OrderItem, OrderStatusHistory, SyncStatus, User
from .exit_api_log import clean_body, clean_url
from .sales_order_series import resolve_active_series
from fastapi import HTTPException

log = logging.getLogger(__name__)


def delivery_date(order, now=None):
    """Use the scheduled date or the calculated local preparation date."""
    if order.pickup_date:
        return order.pickup_date
    if order.attention_deadline_at:
        deadline = order.attention_deadline_at
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        return deadline.astimezone(ZoneInfo('Europe/Madrid')).date()
    return (now or datetime.now(ZoneInfo('Europe/Madrid'))).astimezone(ZoneInfo('Europe/Madrid')).date()


def _note(db, order, message):
    db.add(OrderStatusHistory(order_id=order.id, estado_registro_exit=order.estado_registro_exit,
                              source='EXIT_API', note=message))


def process_one(db):
    event = db.scalar(select(IntegrationOutbox).where(
        IntegrationOutbox.event_type == 'EXIT_API_ORDER', IntegrationOutbox.sync_status == SyncStatus.pending
    ).order_by(IntegrationOutbox.id).with_for_update(skip_locked=True).limit(1))
    if not event:
        db.rollback()
        return False
    order = db.scalar(select(Order).where(Order.public_id == event.aggregate_id).with_for_update())
    if not order:
        event.sync_status = SyncStatus.error
        event.last_error = 'No se encontró el pedido local.'
        db.commit()
        return True
    identity = (event.payload or {}).get('exit_identity')
    if not identity:
        try:
            items = db.scalars(select(OrderItem).where(OrderItem.order_id == order.id).order_by(OrderItem.id)).all()
            observations = ' | '.join(str(x) for x in [order.order_number, order.customer_reference, order.job_name,
                                                        order.notes, f'Delegación solicitada: {order.delegation_code}',
                                                        order.delivery_address] if x)
            try:
                serie = resolve_active_series(db, order.company_code, order.delegation_code)['series_code']
            except HTTPException as exc:
                raise ValueError(str(exc.detail)) from exc
            payload = order_payload(order.customer_code, [{'sku': item.sku, 'quantity': item.quantity} for item in items],
                                    observations, delivery_date(order), delegation=order.delegation_code, series=serie)
            if not (settings.exit_api_url and settings.exit_api_client_id > 0 and settings.exit_api_key and settings.exit_api_username and settings.exit_api_password):
                raise ValueError('Faltan las credenciales de la API EXIT')
        except ValueError as exc:
            event.sync_status = SyncStatus.error
            event.last_error = str(exc)
            order.sync_status = SyncStatus.error
            _note(db, order, f'No se envió a EXIT: {exc}')
            db.commit()
            return True
        # Commit before the network call. A crash or timeout is uncertain, not retryable.
        event.attempts += 1
        event.sync_status = SyncStatus.error
        event.last_error = 'Envío iniciado; comprueba EXIT antes de volver a enviar.'
        call = ExitApiCallLog(order_id=order.id, order_number=order.order_number, method='POST',
                              url=clean_url(settings.exit_api_url.rstrip('/') + '/api/PedV'),
                              request_body=clean_body(payload))
        db.add(call)
        db.commit()
        def record_response(status, body):
            call.response_status = status
            call.response_body = clean_body(body)
            call.response_at = datetime.now(timezone.utc)
            call.state = 'RESPUESTA'
            db.commit()
        def record_error(error):
            call.error = error
            call.response_at = datetime.now(timezone.utc)
            call.state = 'SIN_RESPUESTA'
            db.commit()
        try:
            result = create_order(settings.exit_api_url, settings.exit_api_username, settings.exit_api_password, payload,
                                  client_id=settings.exit_api_client_id, api_key=settings.exit_api_key,
                                  on_response=record_response, on_error=record_error)
        except (ValueError, ExitApiRejected, ExitApiUncertain) as exc:
            if call.state == 'INICIADA':
                call.state = 'SIN_ENVIO' if isinstance(exc, ValueError) else 'SIN_RESPUESTA'
                call.error = type(exc).__name__
                call.response_at = datetime.now(timezone.utc)
            event.last_error = str(exc)
            order.sync_status = SyncStatus.error
            _note(db, order, f'API EXIT: {exc}')
            db.commit()
            return True
        identity = {'year': result.year, 'series': result.series, 'number': result.number}
        event.payload = {**event.payload, 'exit_identity': identity}
        if result.needs_review:
            event.last_error = 'Pedido creado parcialmente o con avisos en EXIT; revisar las líneas antes de continuar.'
            event.sync_status = SyncStatus.error
            order.sync_status = SyncStatus.error
            _note(db, order, f"Pedido EXIT {result.year}/{result.series}/{result.number}: creación con incidencias; no reenviar.")
            db.commit()
            return True
        event.last_error = 'EXIT respondió con el número; pendiente de verificar el pedido completo.'
        event.sync_status = SyncStatus.error
        _note(db, order, f"EXIT respondió con {result.year}/{result.series}/{result.number}; verificando el detalle.")
        db.commit()
    try:
        ref = f"{identity['year']}/{identity['series']}/{identity['number']}"
        records = fetch_exit_orders_live('web', exit_order_id=ref)
        expected = (order.company_code, identity['year'], identity['series'].strip().upper(), str(identity['number']))
        matches = [r for r in records if record_key(r) == expected and str(r.customer_code).strip() == str(order.customer_code).strip()]
        if len(records) != 1 or len(matches) != 1 or 'lines' not in matches[0].model_fields_set or not matches[0].lines:
            raise ValueError('No se pudo verificar empresa, cliente y detalle del pedido en EXIT')
        record = matches[0]
        if str(record.store_code).strip() != str(order.delegation_code).strip():
            raise ValueError('La delegación de EXIT no coincide con la solicitada; requiere revisión')
        apply_key(db, order, {'exit_order_year': identity['year'], 'exit_series': identity['series'],
                              'exit_order_number': str(identity['number'])})
        user = db.get(User, order.user_id)
        if not user:
            raise ValueError('No se encontró el usuario del pedido local')
        upsert_exit_order(db, record, user)
        event.sync_status = SyncStatus.synced
        event.last_error = None
        _note(db, order, 'Pedido creado y comprobado en EXIT mediante la API.')
        db.commit()
    except Exception as exc:
        db.rollback()
        event = db.get(IntegrationOutbox, event.id)
        order = db.get(Order, order.id)
        event.sync_status = SyncStatus.error
        event.last_error = 'EXIT devolvió un número, pero no se pudo verificar el pedido completo. Revisión necesaria.'
        order.sync_status = SyncStatus.error
        _note(db, order, f"Pedido EXIT {identity['year']}/{identity['series']}/{identity['number']}: pendiente de revisión; no reenviar.")
        db.commit()
        log.warning('No se pudo verificar el pedido EXIT para evento %s: %s', event.id, type(exc).__name__)
    return True


def main():
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            with SessionLocal() as db:
                worked = process_one(db)
        except Exception:
            log.exception('Error en el procesador de pedidos EXIT')
            worked = False
        if not worked:
            time.sleep(10)

if __name__ == '__main__':
    main()
