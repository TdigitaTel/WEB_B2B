"""Segunda lectura por filas de facturas de vehículos JGS. Sin datos de otras facturas."""
import re, subprocess,tempfile
from decimal import Decimal,InvalidOperation,ROUND_HALF_UP
from pathlib import Path
from .lectura_pdf import ejecutar
from .identidad import compacto,normalizar_nif
from .pedidos import version_pedidos
from .esquemas_ia import CAMPOS_MATERIAL

def por_filas(pdf,texto,datos):
    s=compacto(texto)
    if 'B70270228' not in s and normalizar_nif(datos.get('emisor_nif'))!='B70270228':return texto
    if 'VENTAVEHICULO' not in s and 'BASTIDOR' not in s and 'VEHICULO' not in s:return texto
    try:
        with tempfile.TemporaryDirectory() as carpeta:
            out=Path(carpeta)/'jgs'
            ejecutar(['pdftoppm','-scale-to','2400','-f','1','-l','1','-singlefile','-png',str(pdf),str(out)])
            nuevo=ejecutar(['tesseract',str(out)+'.png','stdout','-l','spa+eng','--psm','6'])
            if nuevo.strip():
                print('JGS · lectura complementaria por filas',flush=True)
                return re.sub(r'(--- PÁGINA 1 ---)',lambda m:m.group()+'\n'+nuevo+'\n',texto,count=1) if '--- PÁGINA 1 ---' in texto else nuevo+'\n'+texto
    except (OSError,subprocess.SubprocessError,ValueError) as error:
        print('JGS · falla segunda lectura:',type(error).__name__,flush=True)
    return texto

NUM=r'(?:\d{1,3}(?:\.\d{3})+|\d+),\d{2,3}'
FILA=re.compile(r'^([0-9]+(?:,[0-9]{1,3})?)\s+(.+?)\s+('+NUM+r')\s+('+NUM+r')\s*€?$')
def valor(n):return Decimal(n.replace('.','').replace(',','.'))
def leer(texto,f,d):
    if normalizar_nif(f.get('emisor_nif'))!='B70270228' or normalizar_nif(f.get('destinatario_nif'))!='B15794092' or f.get('clasificacion')!='factura_proveedor':return
    s=compacto(texto)
    if not all(x in s for x in ('B70270228','B15794092','VEHICULO')):return
    try:base=Decimal(str(f['base_imponible']).replace(',','.'))
    except (InvalidOperation,KeyError):return
    if not base.is_finite() or base<=0:return
    primera=texto.split('--- PÁGINA 2 ---')[0]
    for bloque in re.split(r'(?im)^[^\n]{0,8}cantidad\b',primera)[1:]:
        lineas=[];suma=Decimal(0);fallo=False
        for bruta in bloque.splitlines():
            raw=' '.join(bruta.replace('|',' ').split())
            if not raw:continue
            if re.match(r'^(?:BASE\s+IMPONIBLE|IVA\b|TOTAL\b|FORMA DE PAGO|VENCIMIENTO|SUBTOTAL)',raw,re.I):break
            m=FILA.fullmatch(raw)
            if m:
                cant,desc,precio,importe=m.groups()
                q=valor(cant);imp=valor(importe)
                if q<=0 or imp<=0 or (q*valor(precio)).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)!=imp:
                    fallo=True;break
                l=dict.fromkeys(CAMPOS_MATERIAL,'')
                l.update(posicion=len(lineas)+1,pagina='1',cantidad=str(q),cantidad_original=cant,
                    cantidad_propuesta=str(q),descripcion_material=desc,importe_linea=str(imp),
                    estado_linea='Corroborada',motivo_linea='')
                lineas.append(l);suma+=imp
            elif lineas:
                aux=re.sub(r'^\d+,\d{3}\s+','',raw)
                c=compacto(aux)
                if c.startswith('MATRICULA') or 'BASTIDOR' in c or 'KMREGISTRADOS' in c:
                    lineas[0]['descripcion_material']+=' · '+re.sub(r'\s+0$','',aux)
                elif c=='ARVAL':lineas[-1]['descripcion_material']+=' '+aux
                elif re.match(r'^\d+,\d{2,3}\s+',raw):fallo=True;break
        if fallo or not lineas or suma!=base or 'VEHICULO' not in compacto(lineas[0]['descripcion_material']):continue
        if len(re.findall(r'(?m)^\s*[| ]*\d+,\d{3}\s+.{3,}',bloque))==0:continue
        if any(l.get('referencia_albaran') or l.get('pedido_cliente_linea') or l.get('referencia_material') for l in d.get('lineas',[])):continue
        print('JGS ·',len(lineas),'conceptos conciliados · base',suma,flush=True)
        return dict(lineas=lineas,tabla_completa=True,estado_detalle='Detalle corroborado',motivo_detalle='',
                    pedidos_cliente=[],version_validacion_pedidos=version_pedidos(f),
                    origen_integridad_detalle='JGS: cantidades por precio y suma igual a base')
    print('JGS · tabla local no conciliada, se conserva la vía de IA',flush=True)
