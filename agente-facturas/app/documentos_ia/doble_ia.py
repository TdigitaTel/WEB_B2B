"""Escalado de la extracción conjunta. Solo se persiste el candidato elegido."""
import os
from copy import deepcopy
from decimal import Decimal
from time import monotonic
from . import traza
from .extraccion_ia import ErrorAPI, uso_api, coste_estimado
from .reintentos import calidad_cabecera
from .materiales import validar_materiales
from .dquarzo import leer
from .productos_qp import corregir
from .validacion import extraer_resultado_visual

def secundario():
    return os.getenv('OPENAI_MODEL_FALLBACK','').strip()

def tarifa(modelo,uso):
    if modelo!='gpt-6.2-sol':
        return coste_estimado(modelo,uso)
    n=uso['tokens_entrada']
    c=uso['tokens_entrada_cache']
    a,b,d=('4','.20','15') if n>272000 else ('2','.10','10')
    return format((Decimal(a)*max(n-c,0)+Decimal(b)*c+Decimal(d)*uso['tokens_salida'])/1000000,'.8f')

def sumar(importes):
    return '' if any(x=='' for x in importes) else format(sum(Decimal(x) for x in importes),'.8f')

def evaluar(datos,detalle,texto):
    f=extraer_resultado_visual(deepcopy(datos),texto)
    corregir(f,texto)
    tabla=leer(texto,f) or validar_materiales(deepcopy(detalle),texto,f)
    return f,tabla

def motivo(f,t):
    if f.get('clasificacion')=='otro' and f.get('estado')=='Clasificado':return ''
    if f.get('clasificacion') in (None,'','pendiente') or not f.get('emisor_nif') or not f.get('emisor_nombre'):
        return 'Identificación incompleta'
    if not t.get('lineas'):return 'Sin líneas'
    if not t.get('tabla_completa') or any(l.get('estado_linea')!='Corroborada' for l in t['lineas']):
        return 'Detalle pendiente'
    if f.get('estado')!='Clasificado':return 'Cabecera o importes pendientes'
    return ''

def mejora(antes,despues):
    f,t=antes
    g,u=despues
    if g.get('clasificacion') in ('otro','pendiente',None,''):return False
    if f.get('clasificacion') not in ('otro','pendiente',None,'') and g.get('clasificacion')!=f.get('clasificacion'):return False
    for k in ('numero_documento','emisor_nif','destinatario_nif','fecha_documento'):
        if f.get(k) and f[k]!=g.get(k):return False
    for k in ('base_imponible','iva','importe_total','emisor_nombre','destinatario_nombre'):
        if f.get(k) not in (None,'') and g.get(k) in (None,''):return False
    def puntos(cab,tab):
        filas=tab.get('lineas',[])
        return (*calidad_cabecera(cab),len(filas),sum(l.get('estado_linea')=='Corroborada' for l in filas),
                int(bool(filas and tab.get('tabla_completa'))),int(not motivo(cab,tab)))
    pares=list(zip(puntos(f,t),puntos(g,u)))
    return all(b>=a for a,b in pares) and any(b>a for a,b in pares)

class Ronda:
    def __init__(self):
        self.segundo=secundario()
        self.desactivado=False
        self.extra=uso_api({})
        self.costes=[]
        self.intentos=[]
        self.errores=0

    def coste_total(self,modelo,uso):
        if not self.costes:return coste_estimado(modelo,uso)
        base={k:v-self.extra[k] for k,v in uso.items()}
        return sumar([tarifa(modelo,base),*self.costes])

    def ejecutar(self,analizar,pdf,modelo,clave,extras,texto,h,disponibles,reproceso=False):
        self.intentos=[]
        def pedir(m,razon):
            inicio=monotonic()
            uso=uso_api({})
            estado='error'
            try:
                datos,detalle,uso=analizar(pdf,m,clave,**extras)
                estado='recibido'
                return datos,detalle,uso
            except ErrorAPI as e:
                uso=e.uso
                raise
            finally:
                info=dict(modelo=m,intento=len(self.intentos)+1,duracion_s=round(monotonic()-inicio,3),
                          motivo=razon,estado=estado,usd=tarifa(m,uso),**uso)
                self.intentos.append(info)
                traza.evento('extraccion_ia','Consulta de documento',objeto=h[:12],**info)
                print('IA',h[:12],info,flush=True)
        if reproceso and self.segundo and self.segundo!=modelo:
            try:
                a,b,uso=pedir(self.segundo,'Reproceso solicitado o pendiente')
            finally:
                if self.intentos:
                    info=self.intentos[0]
                    self.costes.append(info['usd'])
                    for k in self.extra:self.extra[k]+=info[k]
            registro_bu=getattr(self,'documentos',{}).get(h,{})
            registro_bu['elegido']=self.segundo
            print('Modelo elegido',h[:12],self.segundo,flush=True)
            return a,b,uso,self.segundo,self.intentos
        a,b,uso=pedir(modelo,'Inicial')
        elegido=modelo
        if self.segundo and self.segundo!=modelo and not self.desactivado and disponibles>0:
            try:
                previo=evaluar(a,b,texto)
                razon=motivo(*previo)
                if razon:
                    c,d,otro=pedir(self.segundo,razon)
                    if mejora(previo,evaluar(c,d,texto)):
                        a,b,elegido=c,d,self.segundo
            except (ErrorAPI,ValueError,TypeError,KeyError,ArithmeticError,OSError) as exc:
                self.errores+=1
                self.desactivado=bool(getattr(exc,'detener',False))
                print('IA',h[:12],'Se conserva la primera extracción.',str(exc) if isinstance(exc,ErrorAPI) else type(exc).__name__,flush=True)
        if len(self.intentos)>1:
            info=self.intentos[1]
            self.costes.append(info['usd'])
            for k in self.extra:self.extra[k]+=info[k]
            uso={k:v+info[k] for k,v in uso.items()}
            traza.evento('extraccion_ia','Modelo elegido',objeto=h[:12],modelo=elegido)
            print('Modelo elegido',h[:12],elegido,flush=True)
        return a,b,uso,elegido,self.intentos

# BU corroborar 1
