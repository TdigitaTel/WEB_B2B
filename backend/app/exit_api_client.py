"""EXIT sales-order API transport. Does not schedule or retry order creation."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlsplit
import math
import httpx


class ExitApiRejected(Exception):
    """An explicit response refused the order; the caller must review it."""


class ExitApiUncertain(Exception):
    """Creation may have happened. Never retry until the order is reconciled."""


@dataclass(frozen=True)
class ExitOrderIdentity:
    year: int
    series: str
    number: int


def order_payload(customer, items, notes='', delivery_date=None, *, delegation):
    if not customer or not customer.strip():
        raise ValueError('El cliente EXIT es obligatorio')
    if not isinstance(delegation, str) or not delegation.strip():
        raise ValueError('La delegación EXIT es obligatoria')
    lines=[]
    for item in items:
        code=str(item['sku']).strip()
        try:quantity=Decimal(str(item['quantity']))
        except (InvalidOperation,ValueError):raise ValueError('Cantidad no válida') from None
        if not code or not quantity.is_finite() or quantity<=0:
            raise ValueError('Cada material debe tener código y cantidad positiva')
        if quantity == quantity.to_integral_value():
            units = int(quantity)
        else:
            units = float(quantity)
            if not math.isfinite(units) or Decimal(str(units)) != quantity:
                raise ValueError('La cantidad no se puede enviar a EXIT sin perder precisión')
        lines.append({'codigoArticulo':code,'unidades':units})
    if not lines:raise ValueError('El pedido debe contener materiales')
    payload={'codigoCliente':customer.strip(),'idDelegacion':delegation.strip(),'EX_CreadoPideFacil':'Pedido B2B','observaciones':notes,'lineas':lines}
    if delivery_date:payload['fechaEntrega']=delivery_date.isoformat()+'T00:00:00'
    return payload


def create_order(base_url, username, password, payload, *, transport=None, on_response=None, on_error=None):
    parsed=urlsplit(base_url)
    if parsed.scheme!='https' or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError('Configura una dirección HTTPS válida para EXIT')
    if not username or not password:raise ValueError('Faltan las credenciales de la API EXIT')
    try:
        with httpx.Client(auth=(username,password),timeout=20,transport=transport,follow_redirects=False,trust_env=False) as client:
            response=client.post(base_url.rstrip('/')+'/api/Pedido',json=payload)
    except httpx.RequestError as exc:
        if on_error:
            on_error(type(exc).__name__)
        raise ExitApiUncertain('No se pudo confirmar la creación en EXIT; comprueba el pedido antes de reintentar') from exc
    if on_response:
        on_response(response.status_code, response.text)
    if response.status_code in (400,401,403,404,405,422):
        raise ExitApiRejected(f'EXIT rechazó la petición (HTTP {response.status_code})')
    if response.status_code!=200:
        raise ExitApiUncertain(f'EXIT no confirmó la creación (HTTP {response.status_code}); comprueba el pedido antes de reintentar')
    try:
        result=response.json()
        number=result['pedido'];year=result['ejercicio'];series=result['serie']
        if isinstance(number,bool) or not isinstance(number,int) or isinstance(year,bool) or not isinstance(year,int) or not isinstance(series,str):raise ValueError()
    except (ValueError,TypeError,KeyError):
        raise ExitApiUncertain('EXIT devolvió una respuesta incompleta; comprueba el pedido antes de reintentar') from None
    if number==0 and year==0 and series=='':
        raise ExitApiRejected('EXIT indicó que no pudo crear el pedido; revisa el resultado con el proveedor')
    if number<=0 or year<=0:
        raise ExitApiUncertain('EXIT devolvió una identificación incompleta; comprueba el pedido antes de reintentar')
    return ExitOrderIdentity(year,series,number)
