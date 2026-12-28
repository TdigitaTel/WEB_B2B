"""Recuperación local de tablas Wilo de una página, con control de importes."""
import re
from decimal import Decimal
from .identidad import compacto, sin_acentos


def es_wilo(fila):
    return (fila.get("clasificacion")=="factura_proveedor"
            and compacto(fila.get("destinatario_nif") or "")=="B15794092"
            and (compacto(fila.get("emisor_nif") or "")=="A80115777"
                 or compacto(fila.get("emisor_nombre") or "").startswith("WILOIBERICA")))


def pedidos_wilo(texto, fila):
    if not fila or not es_wilo(fila):
        return []
    return [dict(referencia=m[1],etiqueta="Su Ref.",corroborado=True)
            for m in re.finditer(r"(?i)\bSu\s+Ref\.?\s*:\s*([A-Z]{2}\s*/\s*6\.\d{3}\.\d{3})\b",texto)]


def detalle_wilo(texto,fila):
    normal=sin_acentos(texto).upper()
    if not es_wilo(fila) or not re.search(r"\bPAG\.?\s*1\s+DE\s+1\b",normal):
        return
    if not all(c in normal for c in ("DESCRIPCION","ARANCELARIO","CTD","IMPORTE")):
        return
    pedidos=pedidos_wilo(texto,fila)
    pedido=""
    cambio_pedido=False
    albaran=""
    lineas=[]
    suma=Decimal(0)
    dinero=r"(-?\d[\d.]*,\d{2})"
    patron=re.compile(r"(\d{5,12})\s+(.+?)\s+(?:(\d{8})\s+)?(-?\d{1,6}(?:,\d+)?)\s+"+dinero+r"\s+"+dinero)
    for raw in texto.splitlines():
        linea=raw.strip()
        alb=re.search(r"\bALBARAN\s*:?\s*(CALB\d+)\b",sin_acentos(linea).upper().replace("Nº"," ").replace("N°"," "))
        refs=pedidos_wilo(linea,fila)
        if alb:
            if albaran and not cambio_pedido:
                pedido=""
            albaran=alb[1]
            cambio_pedido=False
        if refs:
            if len(refs)>1: return None
            pedido=refs[0]["referencia"]
            cambio_pedido=not bool(alb)
        if alb or refs:
            continue
        if not albaran:
            continue
        m=patron.fullmatch(linea)
        if not m:
            if re.match(r"^\d{5,12}\s",linea):
                return
            continue
        cantidad=Decimal(m[4].replace(",","."))
        unitario,importe=[Decimal(x.replace(".","").replace(",",".")) for x in m.group(5,6)]
        if abs(cantidad*unitario-importe)>Decimal(".01"):
            return
        cambio_pedido=False
        suma+=importe
        lineas.append(dict(referencia_material=m[1],descripcion_material=m[2],cantidad=str(cantidad),
                           cantidad_original=m[4],pagina="1",referencia_albaran=albaran,pedido_cliente_linea=pedido))
    base=str(fila.get("base_imponible") or "").replace(",",".")
    if not lineas or not re.fullmatch(r"-?\d+(?:\.\d+)?",base) or suma!=Decimal(base):
        return
    return dict(lineas=lineas,tabla_completa=True,motivo="",pedidos_cliente=[])

# BU referencias por linea v1
