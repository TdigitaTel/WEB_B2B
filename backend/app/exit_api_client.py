"""EXIT sales-order API transport. Never retry an uncertain order creation."""
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
import math
import httpx


class ExitApiRejected(Exception):
    """EXIT explicitly refused the request before creating an order."""


class ExitApiUncertain(Exception):
    """Creation may have happened. Never retry until reconciled."""


@dataclass(frozen=True)
class ExitOrderIdentity:
    year: int
    series: str
    number: int
    needs_review: bool = False


def order_payload(customer, items, notes='', delivery_date=None, *, delegation, series):
    if not customer or not customer.strip():
        raise ValueError('El cliente EXIT es obligatorio')
    if not isinstance(delegation, str) or not delegation.strip():
        raise ValueError('La delegación es obligatoria')
    if not isinstance(series, str):
        raise ValueError('La serie de pedidos es obligatoria')
    lines=[]
    for item in items:
        code=str(item['sku']).strip()
        try: quantity=Decimal(str(item['quantity']))
        except (InvalidOperation,ValueError): raise ValueError('Cantidad no válida') from None
        if not code or not quantity.is_finite() or quantity<=0:
            raise ValueError('Cada material debe tener código y cantidad positiva')
        units=int(quantity) if quantity == quantity.to_integral_value() else float(quantity)
        if isinstance(units,float) and (not math.isfinite(units) or Decimal(str(units)) != quantity):
            raise ValueError('La cantidad no se puede enviar a EXIT sin perder precisión')
        lines.append({'CodigoArticulo':code,'Unidades':units,'EX_TipoPedVLinKARDEX':'NO'})
    if not lines: raise ValueError('El pedido debe contener materiales')
    payload={'CodigoCliente':customer.strip(),'SeriePedido':series,'IdDelegacion':delegation.strip(),
             'Observaciones':notes,'Lineas':lines}
    if delivery_date: payload['FechaEntrega']=delivery_date.isoformat()+'T00:00:00'
    return payload


def _get(data, key, default=None):
    return next((v for k,v in data.items() if k.casefold()==key.casefold()),default)


def _line_counts(lines):
    try:
        return Counter((str(_get(row,'CodigoArticulo')).strip(),Decimal(str(_get(row,'Unidades')))) for row in lines)
    except (TypeError,AttributeError,InvalidOperation):
        return None


def create_order(base_url, username, password, payload, *, client_id, api_key, transport=None, on_response=None, on_error=None):
    parsed=urlsplit(base_url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Configura una dirección HTTPS válida para EXIT')
    if not username or not password or not api_key or not str(client_id).isdigit() or int(client_id)<=0:
        raise ValueError('Faltan las credenciales de la nueva API EXIT')
    base=base_url.rstrip('/')
    try:
        with httpx.Client(timeout=20,transport=transport,follow_redirects=False,trust_env=False) as client:
            try:
                auth=client.post(base+'/api/Token',json={'clientId':int(client_id),'apiKey':api_key,'exitUser':username,'exitPassword':password})
            except httpx.RequestError as exc:
                raise ExitApiRejected('No se pudo obtener el token de EXIT; no se ha enviado el pedido') from exc
            if auth.status_code != 200:
                if on_response: on_response(auth.status_code, '{"error":"No se pudo obtener el token de EXIT"}')
                raise ExitApiRejected(f'EXIT rechazó la autenticación (HTTP {auth.status_code}); no se ha enviado el pedido')
            try: token=auth.json()['access_token']
            except (ValueError,TypeError,KeyError): raise ExitApiRejected('EXIT no devolvió un token válido; no se ha enviado el pedido') from None
            if not isinstance(token,str) or not token: raise ExitApiRejected('EXIT no devolvió un token válido; no se ha enviado el pedido')
            response=client.post(base+'/api/PedV',json=payload,headers={'Authorization':'Bearer '+token})
    except httpx.RequestError as exc:
        if on_error: on_error(type(exc).__name__)
        raise ExitApiUncertain('No se pudo confirmar la creación en EXIT; comprueba el pedido antes de reintentar') from exc
    if on_response: on_response(response.status_code, response.text)
    if response.status_code in (400,401,403,404,405,422):
        raise ExitApiRejected(f'EXIT rechazó la petición (HTTP {response.status_code})')
    if response.status_code!=201:
        raise ExitApiUncertain(f'EXIT no confirmó la creación (HTTP {response.status_code}); comprueba el pedido antes de reintentar')
    try:
        result=response.json(); doc=_get(result,'documento')
        number=_get(doc,'NumeroPedido'); year=_get(doc,'EjercicioPedido'); series=_get(doc,'SeriePedido','')
        if isinstance(number,bool) or isinstance(year,bool) or not isinstance(series,str): raise ValueError()
        number=int(number);year=int(year)
        if number<=0 or year<=0: raise ValueError()
    except (ValueError,TypeError,KeyError,AttributeError):
        raise ExitApiUncertain('EXIT devolvió una identificación incompleta; comprueba el pedido antes de reintentar') from None
    returned=_get(doc,'Lineas')
    expected=_line_counts(payload.get('Lineas',[]))
    actual=_line_counts(returned) if isinstance(returned,list) else None
    observations=str(_get(result,'observaciones','')).strip()
    review=actual is None or expected != actual or observations.casefold() != 'pedido de venta creado correctamente.'
    return ExitOrderIdentity(year,series,number,review)
