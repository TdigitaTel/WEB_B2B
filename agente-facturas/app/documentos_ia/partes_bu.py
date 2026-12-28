"""Resuelve cabeceras a partir de evidencia en el PDF actual."""
import re
from .identidad import compacto,normalizar_nif
from .configuracion import NIF_PROPIO

ETIQUETA="Factura de terceros a terceros"

def completar(d,texto):
    d=dict(d)
    s=compacto(texto)
    if 'FACTURA' not in s or any(x in s for x in ('PROFORMA','RECTIFICATIVA','FACTURASIMPLIFICADA')):return d
    if d.get('tipo_documento') not in ('factura','desconocido','otro',None,''):return d
    jgs=('B70270228' in s and NIF_PROPIO in s and 'BERMUDEZULLOA' in s
         and ('GRUPOJGSCOM' in s or 'JGSRENT' in s))
    vieites=('B15417694' in s and 'E70351671' in s and 'ANDRESVIEITESORGEIRA' in s
             and 'MATOVIHERMANOS' in s and NIF_PROPIO not in s and 'BERMUDEZULLOA' not in s)
    if not (jgs or vieites):return d
    if jgs:
        partes=[('B70270228','JGS Rent'),(NIF_PROPIO,'Suministros Bermúdez Ulloa, S.L.')]
        patron=r'\bN[º°o.]?\s*Fra\.?\s*[:|]?\s*(V\d{2}-\d+)\b'
    else:
        partes=[('B15417694','Andrés Vieites Orgeira S.L.'),('E70351671','Matovi Hermanos CB')]
        patron=r'\bN[uú]mero\s*[:|]?\s*(\d{3,})\b'
    for k,(n,nombre) in zip(('emisor','destinatario'),partes):
        actual=normalizar_nif(d.get(k+'_nif'))
        if actual and actual!=n and actual in s:return dict(d,_conflicto_bu=True)
    for k,(n,nombre) in zip(('emisor','destinatario'),partes):
        d[k+'_nif']=d['evidencia_'+k+'_nif']=d['evidencia_'+k]=n
        if compacto(nombre) in s:d[k+'_nombre']=d['evidencia_'+k+'_nombre']=nombre
    d.update(tipo_documento='factura',evidencia_tipo='FACTURA',roles_claros=True,_modo_visual=True)
    fechas=set(re.findall(r'\b(?:Fecha|Emisión)\s*[:|]?\s*(\d{2}/\d{2}/\d{4})\b',texto,re.I))
    if len(fechas)==1 and not d.get("fecha_documento"):
        from .validacion import fecha_normalizada
        d["fecha_original"]=fechas.pop()
        d["fecha_documento"]=fecha_normalizada(d["fecha_original"])
    nums=set(re.findall(patron,texto,re.I))
    if len(nums)==1:
        n=nums.pop()
        if not d.get('numero_documento') or compacto(d['numero_documento']).lstrip('0')==compacto(n).lstrip('0'):
            d['numero_documento']=n
            d['evidencia_numero']=re.search(patron,texto,re.I).group()
    return d

def externos(e,c,texto):
    s=compacto(texto)
    if NIF_PROPIO in s or 'BERMUDEZULLOA' in s or e['nif']==c['nif']:return False
    return all(not p['propio'] and re.fullmatch(r'[A-Z]\d{7}[A-Z0-9]|\d{8}[A-Z]',p['nif'] or '')
               and p['nif'] in s and len(compacto(p['nombre']))>=4 and compacto(p['nombre']) in s for p in (e,c))

def resolver(f,d,texto,previa=None):
    """Combina evidencia de un mismo PDF. Nunca transfiere valores entre facturas."""
    from decimal import Decimal,InvalidOperation
    from .validacion import fecha_normalizada
    from .revisiones import propuesta
    if not isinstance(previa,dict):previa={}
    s=compacto(texto)
    if any(v in s for v in ('PROFORMA','FACTURARECTIFICATIVA')) or d.get('tipo_documento') in ('factura_rectificativa','factura_proforma','albaran','pedido'):return f
    def opciones(k):
        return [str(v).strip() for v in (propuesta(f,k),d.get(k),propuesta(previa,k)) if v not in ('',None)]
    def primero(k):return next(iter(opciones(k)),'')
    e,c=map(lambda k:normalizar_nif(primero(k)),('emisor_nif','destinatario_nif'))
    a,b=primero('emisor_nombre'),primero('destinatario_nombre')
    def contiene(n):return n in s
    if (e=='B70270228' or contiene('B70270228')) and ('JGS' in compacto(a) or 'GRUPOJGSCOM' in s or 'JGSRENT' in s) and 'BERMUDEZULLOA' in s:
        externo=False
        ne,nc='B70270228',NIF_PROPIO
        for nif,k in ((ne,'emisor_nif'),(nc,'destinatario_nif')):
            if nif not in s and not (normalizar_nif(d.get(k))==nif and normalizar_nif(previa.get(k))==nif):return f
        if 'JGSRENTCORUNAEXPRESS' in s:a='JGS RENT CORUÑA EXPRESS S.L.' if 'JGSRENTCORUNAEXPRESSSL' in s else a
        nombres=[v for v in opciones('emisor_nombre') if 'JGS' in compacto(v) and 'BERMUDEZ' not in compacto(v)]
        a=max(nombres+[a] if 'JGS' in compacto(a) else nombres,key=len,default='JGS Rent')
        if 'BERMUDEZULLOA' not in compacto(b):b='SUMINISTROS BERMÚDEZ ULLOA, S.L.'
    elif ('ANDRESVIEITESORGEIRA' in s and 'MATOVIHERMANOS' in s and NIF_PROPIO not in s and 'BERMUDEZULLOA' not in s):
        externo=True
        ne,nc='B15417694','E70351671'
        for nif,k in ((ne,'emisor_nif'),(nc,'destinatario_nif')):
            if nif not in s and not (normalizar_nif(d.get(k))==nif and (nif in compacto(d.get('evidencia_'+k)) or normalizar_nif(propuesta(previa,k))==nif)):return f
        a,b='ANDRES VIEITES ORGEIRA S.L.','MATOVI HERMANOS CB'
    else:return f
    for k,nif in [('emisor_nif',ne),('destinatario_nif',nc)]:
        if any(normalizar_nif(v)!=nif for v in opciones(k)):return f
    if 'FACTURA' not in s and not (re.search(r'N[º°o.]?\s*Fra\b',texto,re.I) and d.get('tipo_documento')=='factura'):return f
    numeros=opciones('numero_documento')
    if not numeros:return f
    numero=max(numeros,key=len)
    if not any(x.isdigit() for x in numero) or len(compacto(numero))<3:return f
    if any(compacto(x).lstrip('0')!=compacto(numero).lstrip('0') for x in numeros):return f
    patron=r'(?<![A-Z0-9])'+r'[\W_]*'.join(map(re.escape,compacto(numero)))+r'(?![A-Z0-9])'
    if not re.search(patron,texto,re.I) and not (compacto(numero) in compacto(d.get('evidencia_numero')) and compacto(numero)==compacto(propuesta(previa,'numero_documento'))):return f
    fechas={fecha_normalizada(x) for x in opciones('fecha_documento')}
    if len(fechas)!=1 or '' in fechas:return f
    fecha=fechas.pop()
    if not (fecha==previa.get('fecha_documento') or fecha==f.get('fecha_documento')):return f
    try:
        importes=[]
        for k in ('base_imponible','iva','importe_total'):
            vals={Decimal(v.replace(',','.')) for v in opciones(k)}
            if len(vals)!=1:return f
            importes.append(vals.pop())
        base,iva,total=importes
        if not all(x.is_finite() for x in importes) or base<=0 or iva<0 or base+iva!=total:return f
        if not all(f.get(k) or previa.get(k) for k in ('base_imponible','importe_total')):return f
    except (InvalidOperation,ValueError):return f
    g=dict(f,numero_documento=numero,fecha_documento=fecha,emisor_nombre=a,emisor_nif=ne,
           destinatario_nombre=b,destinatario_nif=nc,proveedor='' if externo else a,
           cif_proveedor='' if externo else ne,clasificacion='otro' if externo else 'factura_proveedor',
           tipo_documento='factura_terceros' if externo else 'factura',estado='Clasificado',
           base_imponible=str(base),iva=str(iva),importe_total=str(total),validacion_importes='Cuadra',
           motivo='',diagnostico_importes='',identidad_conciliada_bu=True)
    print('Identificación conciliada',numero,a,'→',b,g['tipo_documento'],flush=True)
    return g
