from decimal import Decimal
from datetime import date
import httpx
import pytest
from app.exit_api_client import ExitApiRejected,ExitApiUncertain,create_order,order_payload


def test_payload_preserves_codes_rejects_fraction_and_no_empty_order():
    assert order_payload(' 001 ',[{'sku':'00042','quantity':Decimal('2.000')}],delivery_date=date(2026,12,10),delegation='00')=={'codigoCliente':'001','idDelegacion':'00','EX_CreadoPideFacil':'Pedido B2B','observaciones':'','lineas':[{'codigoArticulo':'00042','unidades':2}],'fechaEntrega':'2026-12-10T00:00:00'}
    assert order_payload('1',[{'sku':'1','quantity':Decimal('2.5')}],delegation='01')['lineas'][0]['unidades']==2.5
    with pytest.raises(ValueError,match='precisión'):order_payload('1',[{'sku':'1','quantity':Decimal('0.1234567890123456789')}],delegation='01')
    with pytest.raises(ValueError):order_payload('1',[],delegation='01')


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


def test_decimal_is_sent_as_json_number_with_dot():
    def respond(request):
        assert b'"unidades":2.5' in request.content
        assert b'"idDelegacion":"00"' in request.content
        assert b'"EX_CreadoPideFacil":"Pedido B2B"' in request.content
        return httpx.Response(200,json={'ejercicio':2026,'serie':'PV','pedido':123})
    payload=order_payload('001',[{'sku':'TUBO','quantity':Decimal('2.500')}],delegation='00')
    create_order('https://example.test/ExitAPI','API','private',payload,transport=httpx.MockTransport(respond))


def test_delegation_must_be_present_and_zeros_preserved():
    items=[{'sku':'TUBO','quantity':Decimal('1')}]
    assert order_payload('001',items,delegation=' 05 ')['idDelegacion']=='05'
    with pytest.raises(ValueError,match='delegación'):order_payload('001',items,delegation=' ')
