"""Perfil de lectura D'Quarzo. Los valores proceden del documento actual."""
import re
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
NIF="B73974354"
PISTAS=[
 "Tabla multipágina. Descripción partida en varios renglones, seguida de cantidad, precio unitario, impuesto e importe.",
 "El prefijo 00. forma parte de la descripción. La referencia entre corchetes es el código de artículo.",
 "Pedido precede al bloque. Comprobar continuidad del bloque entre páginas y cambios de pedido.",
 "Incluir servicios y transporte de importe cero. No contar textos de envío, subtotales o pies de página como artículos."
]
def perfil(texto,previo=None):
    if not re.search(r'\b(?:ES)?B73974354\b',texto,re.I) or not re.search(r'\b(?:ES)?B15794092\b',texto,re.I):
        return previo
    if previo and previo.get("nif")!=NIF:
        return previo
    return dict(previo or {},nif=NIF,formato_tabla=PISTAS)

def dec(s):
    return Decimal(s.replace('.','').replace(',','.'))

def detalle(texto,f):
    if not perfil(texto) or str(f.get('emisor_nif') or '').upper().removeprefix('ES')!=NIF:
        return None
    if str(f.get('destinatario_nif') or '').upper().removeprefix('ES')!='B15794092':
        return None
    if f.get('clasificacion')!='factura_proveedor':
        return None
    paginas=re.split(r'--- PÁGINA (\d+) ---',texto)
    partes=list(zip(paginas[1::2],paginas[2::2])) or [('1',texto)]
    lineas=[]
    pedidos=[]
    pedido=''
    albaran=''
    ultimo=''
    suma=Decimal(0)
    for pagina,pag in partes:
        filas=[' '.join(l.split()) for l in pag.splitlines()]
        tabla=False
        for j,r in enumerate(filas):
            if r.startswith('Descripción Cantidad Precio unitario Impuestos Importe'):
                tabla=True
                continue
            if not tabla: continue
            if 'responsable del tratamiento' in r or 'Importe base' in r: break
            alb=re.fullmatch(r'(?i)albar[áa]n(?: nº)? *: *(.+)',r)
            if alb:
                if ultimo!='pedido': pedido=''
                albaran=alb[1].strip()
                ultimo='albaran'
                continue
            if r.startswith('Pedido:'):
                if ultimo!='albaran': albaran=''
                ultimo='pedido'
                pedido=r[7:].strip()
                if not pedido: return None
                if pedido not in pedidos: pedidos.append(pedido)
                continue
            m=re.fullmatch(r'(.+?) (-?[\d.]+,\d+) (Unidad(?:es)?) (-?[\d.]+,\d+) \d+(?:,\d+)?% [A-Z] (-?[\d.]+,\d{2}) €',r)
            if not m:
                if '€' in r or re.search(r'\d+,\d+\s+Unidad',r): return None
                continue
            desc,cant,unidad,precio,importe=m.groups()
            if '(' in desc and ')' not in desc:
                if j+1>=len(filas) or ')' not in filas[j+1] or '€' in filas[j+1]: return None
                desc+=' '+filas[j+1]
            ref=''
            codigo=re.match(r'^\[([^]]+)\]\s+(.+)$',desc)
            if codigo: ref,desc=codigo.groups()
            if j+1<len(filas) and filas[j+1].upper().startswith('ENVIO GRATIS'):
                desc+=' '+filas[j+1]
            if (dec(cant)*dec(precio)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)!=dec(importe): return None
            ultimo='material'
            suma+=dec(importe)
            lineas.append(dict(posicion=len(lineas)+1,pagina=pagina,referencia_material=ref,
                descripcion_material=desc,cantidad=str(dec(cant)),cantidad_original=cant,
                cantidad_propuesta=str(dec(cant)),unidad=unidad,pedido_cliente_linea=pedido,
                referencia_albaran=albaran,estado_linea='Corroborada',motivo_linea=''))
    bases=re.findall(r'Importe base\s+(-?[\d.]+,\d{2})\s*€',texto)
    if not lineas or len(bases)!=1 or suma!=dec(bases[0]): return None
    base=str(f.get('base_imponible') or '').strip()
    if base and (dec(base) if ',' in base else Decimal(base))!=suma: return None
    from .pedidos import version_pedidos
    return dict(lineas=lineas,tabla_completa=True,estado_detalle='Detalle corroborado',motivo_detalle='',
                origen_integridad_detalle="D'Quarzo · cantidades, precios e importes conciliados",
                version_validacion_pedidos=version_pedidos(f),perfil_dquarzo=True,
                pedidos_cliente=[dict(referencia=p,etiqueta='Pedido',corroborado=True) for p in pedidos])

def leer(texto,f):
    try:
        return detalle(texto,f)
    except (InvalidOperation,ValueError,IndexError):
        return None

def conciliar(publicas,nuevas):
    """No sustituye datos de PostgreSQL. Las diferencias reales pasan a revisión."""
    def normal(s):
        return re.sub(r'[^A-Z0-9]','',str(s or '').upper().replace('×','X'))
    por_pos={int(l['posicion']):l for l in nuevas}
    if not all(int(a['posicion']) in por_pos for a in publicas): return False
    for a in publicas:
        b=por_pos[int(a['posicion'])]
        try:
            misma=Decimal(str(a['cantidad']).replace(',','.'))==Decimal(str(b['cantidad']).replace(',','.'))
        except InvalidOperation: misma=False
        campos=('referencia_material','pedido_cliente_linea','referencia_albaran','unidad','pagina')
        cambios=[k for k in campos if normal(a.get(k)) and normal(a.get(k))!=normal(b.get(k))]
        if not misma or cambios or normal(a.get('descripcion_material'))!=normal(b.get('descripcion_material')):
            b.update(estado_linea='Revisar',motivo_linea='Comparar con PostgreSQL. Diferencia en datos del material.')
    return True

# BU referencias por linea v1
