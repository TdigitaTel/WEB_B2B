from decimal import Decimal
from datetime import date
import httpx
import pytest
from app.exit_api_client import ExitApiRejected,ExitApiUncertain,create_order,order_payload


def test_payload_preserves_codes_rejects_fraction_and_no_empty_order():
    assert order_payload(' 001 ',[{'sku':'00042','quantity':Decimal('2.000')}],delivery_date=date(2026,12,10))=={'codigoCliente':'001','observaciones':'','lineas':[{'codigoArticulo':'00042','unidades':2}],'fechaEntrega':'2026-12-10T00:00:00'}
    with pytest.raises(ValueError,match='decimales'):order_payload('1',[{'sku':'1','quantity':Decimal('1.5')}])
    with pytest.raises(ValueError):order_payload('1',[])


def test_create_uses_https_basic_auth_and_reads_full_identity():
    def respond(request):
        assert str(request.url)=='https://websuite.bermudezulloa.es:9443/ExitAPI/api/Pedido'
        assert request.headers['authorization'].startswith('Basic ')
        return httpx.Response(200,json={'ejercicio':2026,'serie':'PV','pedido':123})
    identity=create_order('https://websuite.bermudezulloa.es:9443/ExitAPI','API','private',{'lineas':[1]},transport=httpx.MockTransport(respond))
    assert (identity.year,identity.series,identity.number)==(2026,'PV',123)


@pytest.mark.parametrize('status,body,error',[(200,{'ejercicio':0,'serie':'','pedido':0},ExitApiRejected),(401,{},ExitApiRejected),(500,{},ExitApiUncertain),(200,{'pedido':123},ExitApiUncertain),(302,{},ExitApiUncertain)])
def test_no_retry_or_false_success(status,body,error):
    calls=[]
    def respond(request):calls.append(request);return httpx.Response(status,json=body)
    with pytest.raises(error):create_order('https://example.test/ExitAPI','API','private',{},transport=httpx.MockTransport(respond))
    assert len(calls)==1


def test_timeout_is_uncertain_not_retried():
    calls=[]
    def timeout(request):calls.append(request);raise httpx.ReadTimeout('timeout',request=request)
    with pytest.raises(ExitApiUncertain):create_order('https://example.test','API','private',{},transport=httpx.MockTransport(timeout))
    assert len(calls)==1
