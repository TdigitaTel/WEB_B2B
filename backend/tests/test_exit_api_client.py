from decimal import Decimal
from datetime import date
import httpx
import pytest
from app.exit_api_client import ExitApiRejected, ExitApiUncertain, create_order, order_payload


def payload():
    return order_payload(' 001 ',[{'sku':'00042','quantity':Decimal('2.5')}],notes='Delegación solicitada: 00',delivery_date=date(2026,12,10),delegation='00',series='AL')


def test_payload_preserves_series_decimals_and_local_delegation():
    result=payload()
    assert result['CodigoCliente']=='001' and result['SeriePedido']=='AL'
    assert result['Lineas']==[{'CodigoArticulo':'00042','Unidades':2.5,'EX_TipoPedVLinKARDEX':'NO'}]
    assert result['FechaEntrega']=='2026-12-10T00:00:00'
    assert 'Delegación solicitada: 00' in result['Observaciones']
    assert result['IdDelegacion']=='00'
    assert 'EX_CreadoPideFacil' not in result
    with pytest.raises(ValueError,match='precisión'):
        order_payload('1',[{'sku':'1','quantity':Decimal('0.1234567890123456789')}],delegation='01',series='AL')
    with pytest.raises(ValueError): order_payload('1',[],delegation='01',series='AL')


def send(handler):
    return create_order('https://example.test','API','pass',payload(),client_id=12,api_key='key',transport=httpx.MockTransport(handler))


def test_token_then_order_and_identity():
    calls=[]
    def respond(request):
        calls.append(request)
        if request.url.path=='/api/Token':
            assert b'"clientId":12' in request.content and b'"apiKey":"key"' in request.content
            return httpx.Response(200,json={'access_token':'token-test'})
        assert request.url.path=='/api/PedV' and request.headers['authorization']=='Bearer token-test'
        assert b'"EX_TipoPedVLinKARDEX":"NO"' in request.content
        return httpx.Response(201,json={'documento':{'EjercicioPedido':2026,'SeriePedido':'AL','NumeroPedido':123,'Lineas':[{'CodigoArticulo':'00042','Unidades':2.5}]},'observaciones':'Pedido de venta creado correctamente.'})
    identity=send(respond)
    assert (identity.year,identity.series,identity.number,identity.needs_review)==(2026,'AL',123,False)
    assert len(calls)==2


def test_partial_creation_is_kept_for_review():
    def respond(request):
        if request.url.path=='/api/Token':return httpx.Response(200,json={'access_token':'token'})
        return httpx.Response(201,json={'documento':{'EjercicioPedido':2026,'SeriePedido':'AL','NumeroPedido':123,'Lineas':[]},'observaciones':'Error en línea'})
    result=send(respond)
    assert result.number==123 and result.needs_review


def test_auth_failure_does_not_send_order():
    calls=[]
    def respond(request):calls.append(request.url.path);return httpx.Response(401,json={'Error':'No autorizado'})
    with pytest.raises(ExitApiRejected):send(respond)
    assert calls==['/api/Token']


@pytest.mark.parametrize('status,error',[(400,ExitApiRejected),(422,ExitApiRejected),(500,ExitApiUncertain),(302,ExitApiUncertain)])
def test_order_response_cannot_trigger_retry(status,error):
    calls=[]
    def respond(request):
        calls.append(request.url.path)
        return httpx.Response(200,json={'access_token':'token'}) if request.url.path=='/api/Token' else httpx.Response(status,json={})
    with pytest.raises(error):send(respond)
    assert calls==['/api/Token','/api/PedV']


def test_timeout_after_send_is_uncertain():
    calls=[]
    def respond(request):
        calls.append(request.url.path)
        if request.url.path=='/api/Token':return httpx.Response(200,json={'access_token':'token'})
        raise httpx.ReadTimeout('timeout',request=request)
    with pytest.raises(ExitApiUncertain):send(respond)
    assert calls==['/api/Token','/api/PedV']


def test_every_order_line_is_sent_with_exit_kardex_type_no():
    data=order_payload('001',[{'sku':'00042','quantity':1},{'sku':'00043','quantity':2}],delegation='00',series='AL')
    assert [line['EX_TipoPedVLinKARDEX'] for line in data['Lineas']]==['NO','NO']
    assert all('EX_ArticuloKARDEX' not in line for line in data['Lineas'])
