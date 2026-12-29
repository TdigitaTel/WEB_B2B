"""Revisión de propuestas por PDF. Los valores se recalculan en servidor."""
from html import escape
import json, hashlib
from .revisiones import (CAMPOS_CABECERA, CAMPOS_LINEA, clave_linea, propuesta,
                          normalizar_cambio, aplicar_revisiones, registrar_cambios)
from .edicion_informe import campos_por_revisar, permite_modificar
from .pedidos import identidad_destinatario_pedido

def candidatos(d,linea=False):
    campos=CAMPOS_LINEA if linea else CAMPOS_CABECERA
    avisos=campos_por_revisar(d,campos,linea)
    motivo=str(d.get('motivo') or '').lower()
    if not linea:
        if 'fecha del documento no corroborada' in motivo:avisos.add('fecha_documento')
        if 'número del documento no corroborado' in motivo:avisos.add('numero_documento')
        if 'sin conciliación' in motivo:avisos.update(('base_imponible','importe_total','iva'))
    manual=set(str(d.get('campos_revisados_manualmente_linea' if linea else 'campos_revisados_manualmente') or '').split(' | '))
    if not linea:manual.update(str(d.get('campos_confirmados_memoria') or '').split(' | '))
    out={}
    for c in campos:
        if c in manual or c in ('reprocesar','clasificacion_manual','tabla_completa_detalle'):continue
        if c=='pedido_bermudez_impreso' and not identidad_destinatario_pedido(d):continue
        v=propuesta(d,c).strip()
        if c=='cantidad' and not v and d.get('cantidad_propuesta')==0:v='0'
        if v and (c in avisos or d.get(c) in ('',None)):
            out[c]=v
    return out

def plan(f):
    registros=[]
    def agregar(l,c,v,etiqueta):
        try:
            valido=bool(normalizar_cambio(c,v))
        except ValueError:valido=False
        if c=='pedido_bermudez_impreso' and f.get('codigo_cliente'):
            from .identidad import normalizar_nif
            if any(normalizar_nif(x)==normalizar_nif(f['codigo_cliente']) for x in v.split('|')):valido=False
        registros.append([l,c,v,etiqueta,valido])
    if not f.get("clasificacion_manual") and f.get("clasificacion")=="pendiente":
        tipo=propuesta(f,"clasificacion_manual")
        if not tipo:
            tipo=propuesta(dict(f,tipo_documento=""),"tipo_documento")
        if tipo in ("factura","albaran","factura_rectificativa"):
            agregar("","clasificacion_manual","factura" if tipo=="factura_rectificativa" else tipo,"Tipo de documento")
    for c,v in candidatos(f).items():agregar('',c,v,CAMPOS_CABECERA[c])
    for i,d in enumerate(f.get('lineas_materiales') or [],1):
        l=d.get('clave_revision') or clave_linea(d)
        for c,v in candidatos(d,True).items():
            agregar(l,c,v,f'Línea {i} · {CAMPOS_LINEA[c]}')
    if f.get('lineas_materiales') and f.get('tabla_completa_detalle') is not True:
        agregar('','tabla_completa_detalle','sí','He comprobado que están todas las líneas del PDF')
    return registros

def firma(f,datos):
    from .lineas_manuales import version
    base=[f['sha256'],f.get('numero_documento'),version(f),datos]
    return hashlib.sha256(json.dumps(base,default=str).encode()).hexdigest()

def rojo(datos,c,original):
    if c not in datos:return original
    return '<span style="color:#ad1824;background:#fff0f1;font-weight:700;white-space:normal" title="Por corroborar">'+escape(datos[c])+' <small style="color:inherit">Por corroborar</small></span>'

def control(f):
    if not permite_modificar(f) or f.get('clasificacion')=='otro':return ''
    datos=plan(f)
    if not datos:return ''
    visibles=[[et,v,ok] for _,c,v,et,ok in datos]
    info=escape(json.dumps(visibles,ensure_ascii=False),quote=True)
    nombre=escape(str(f.get('numero_documento') or f.get('archivo_original') or 'Documento'),quote=True)
    return (f'<button type="button" class="bu-corrobora" data-doc="{nombre}" data-sha-bu="{f["sha256"]}" data-firma="{firma(f,datos)}" data-opciones="{info}" '
            'style="color:#a51622;background:#fff1f1;border:1px solid #d89696;border-radius:6px;padding:5px 8px;cursor:pointer;font-weight:bold">'
            f'Corroborar todo ({len(datos)})</button>')

def guardar(db,originales,fila,datos):
    f=next(x for x in aplicar_revisiones(db,originales) if x.get('sha256')==fila['sha256'] and x.get('estado')!='Duplicado contenido')
    lista=plan(f)
    if not permite_modificar(f) or f.get('clasificacion')=='otro' or not lista or datos.get('firma',[''])[0]!=firma(f,lista):
        raise ValueError('El documento ha cambiado. Recarga el informe y vuelve a comprobarlo.')
    modo=datos.get('valor',[''])[0]
    if modo!='todo' and (not modo.isdecimal() or int(modo)>=len(lista)):
        raise ValueError('Selección no válida.')
    lotes={}
    for i,(l,c,v,_,ok) in enumerate(lista):
        if not ok or modo not in ('todo',str(i)):continue
        if c in lotes.setdefault(l,{}):raise ValueError('Hay dos líneas con la misma identidad. Revísalas individualmente.')
        lotes[l][c]=v
    if not lotes:raise ValueError('Los valores pendientes necesitan corrección manual.')
    with db:
        for l,cambios in lotes.items():
            registrar_cambios(db,fila,l,cambios,en_lote=True)
