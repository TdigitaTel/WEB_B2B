"""Recupera detalles por huella sin ejecutar el pipeline de cabeceras."""
import argparse, json, os, re
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from .base_datos import preparar_cache, SQL_GUARDAR_ANALISIS
from .configuracion import VERSION_DETALLE, MODELO_PREDETERMINADO
from .revisiones import cargar_ronda, aplicar_revisiones, clave_linea
from .sincronizacion_sharepoint import bloqueo_repositorio
from .detalle_postgres import COLUMNAS, leer_lineas
from .exportar_csv import escribir_csv_materiales
from .reintentos import conservar_cache, tiene_recomendaciones
from .materiales import leer_pdf, validar_materiales, analizar_materiales_ia
from .almacenamiento import sha256
from .versiones_documento import DUPLICADO
from .lineas_manuales import firma

def evento(numero, accion, **datos):
    print(json.dumps(dict(documento=numero,accion=accion,**datos),ensure_ascii=False),flush=True)

def elegible(f,numero):
    return (f.get('estado') not in ('Duplicado contenido',DUPLICADO)
            and f.get('clasificacion')!='otro' and f.get('clasificacion_manual')!='otro'
            and (f.get('clasificacion') in ('factura_proveedor','factura_propia','albaran_proveedor','albaran_propio')
                 or str(f.get('tipo_documento','')).casefold() in ('factura','albaran','albarán'))
            and (not numero or str(f.get('numero_documento','')).strip().casefold()==numero.strip().casefold()))

def poner(f,d):
    ls=d['lineas']
    if not ls or len({int(l['posicion']) for l in ls})!=len(ls):
        raise ValueError('Posiciones ambiguas')
    f.update(lineas_materiales=ls,cantidad_lineas=len(ls),
             estado_detalle=d.get('estado_detalle') or 'Revisar detalle',
             motivo_detalle=d.get('motivo_detalle',''),
             tabla_completa_detalle=d.get('tabla_completa',d.get('estado_detalle')=='Detalle corroborado'),
             origen_integridad_detalle=d.get('origen_integridad_detalle',''),
             lineas_por_revisar=sum(l.get('estado_linea')!='Corroborada' for l in ls))

def compatible(previas,nuevas):
    por_pos={int(l['posicion']):l for l in nuevas}
    for l in previas:
        n=por_pos.get(int(l['posicion']))
        if not n or clave_linea(l)!=clave_linea(n) or firma(l)!=firma(n):
            return False
    return True

def historico(db,h,modelo):
    filas=db.execute("""SELECT resultado FROM analisis WHERE sha256=? AND version LIKE ?
        ORDER BY (version=?) DESC,(modelo=?) DESC,version DESC""",
        (h,VERSION_DETALLE+'%',VERSION_DETALLE,modelo)).fetchall()
    for (v,) in filas:
        d=json.loads(v)
        if d.get('lineas'):
            return d

class Lector:
    def __init__(self,args):
        self.args=args
        self.sp=None
        self.llamadas=0
        self.intentados=set()
        self.modelo=os.getenv('OPENAI_MODEL') or MODELO_PREDETERMINADO

    def extraer(self,db,f,h,carpeta):
        self.intentados.add(h)
        from .sharepoint_graph import SharePoint
        from .cola_sharepoint import clave_destino
        from .wilo import detalle_wilo
        try:
            from .arias_nadela import detalle_arias_nadela
        except ModuleNotFoundError:
            detalle_arias_nadela=lambda texto,fila: None
        objeto=getattr(self.args,'objetos',{}).get(h)
        if objeto:
            pdf=Path(objeto[1])
            if sha256(pdf)!=h:
                raise ValueError('PDF temporal con huella distinta')
        else:
            if self.sp is None:
                sp=SharePoint()
                sp.conectar()
                self.sp=sp
            pdf=carpeta/'documento.pdf'
            descargar(db,self.sp,clave_destino(self.sp),h,pdf,f.get('numero_documento'))
        texto,_=leer_pdf(pdf,ocr_total=False)
        from .detalle_registro_honorarios import leer as leer_honorarios
        honorarios = leer_honorarios(texto, f)
        if honorarios:
            return validar_materiales(honorarios, texto, f), {}, 'OCR local'
        from .dquarzo import leer as leer_dq,perfil
        dq=leer_dq(texto,f)
        if dq:
            return dq,{},"DQuarzo PDF"
        local=detalle_arias_nadela(texto,f) or detalle_wilo(texto,f)
        d=validar_materiales(local,texto,f) if local else None
        api=os.getenv('OPENAI_API_KEY')
        if d and d.get('tabla_completa') and d.get('lineas'):
            return d,{},'local'
        if not self.args.sin_ia and api and self.llamadas<self.args.max_llamadas:
            self.llamadas+=1
            evento(f.get('numero_documento'),'consultar detalle OpenAI',llamada=self.llamadas)
            pistas=perfil(texto)
            datos,uso=analizar_materiales_ia(pdf,self.modelo,api,**({"contexto":pistas} if pistas else {}))
            ia=validar_materiales(datos,texto,f)
            if ia.get('lineas') and (not d or len(ia['lineas'])>=len(d['lineas'])):
                return ia,uso,'IA'
        if not d:
            evento(f.get('numero_documento'),'sin líneas',motivo='IA desactivada' if self.args.sin_ia else 'Falta OPENAI_API_KEY' if not api else 'Límite o respuesta vacía')
        return d,{},'local'

def descargar(db,sp,destino,h,pdf,num):
    intentos=set()
    for tabla in ('publicaciones_sharepoint','respaldos_sharepoint','cola_sharepoint'):
        ids=db.execute(f'SELECT item_id FROM {tabla} WHERE destino=? AND sha256=?',(destino,h)).fetchall()
        for (item,) in ids:
            if not item or item in intentos:
                continue
            intentos.add(item)
            try:
                pdf.unlink(missing_ok=True)
                sp.descargar(sp.obtener(item),pdf)
                if sha256(pdf)!=h:
                    raise ValueError('Huella diferente')
                evento(num,'PDF verificado',fuente=tabla)
                return
            except Exception as e:
                evento(num,'copia inaccesible o distinta',fuente=tabla,tipo=type(e).__name__)
    raise ValueError('Ningún PDF accesible con la huella registrada en SharePoint')

def recuperar(db,raw,f,lector,forzar=False):
    h=f['sha256']
    num=f.get('numero_documento') or h[:12]
    if not re.fullmatch('[a-f0-9]{64}',h):
        raise ValueError('Huella inválida')
    publicas=[dict(zip(COLUMNAS,[str(x) if x is not None else '' for x in row]))
              for row in db.execute('SELECT '+','.join(COLUMNAS)+' FROM bu_pipeline.bu_documentos_ia_materiales WHERE sha256=? ORDER BY posicion',(h,)).fetchall()]
    for l in publicas:
        l.pop('sha256')
        l['posicion']=int(l['posicion'])
    cambios=db.execute("SELECT linea,campo FROM revisiones_manuales WHERE sha256=? AND linea<>''",(h,)).fetchall()
    altas={k for k,c in cambios if c=='alta'}
    visibles=f.get('lineas_materiales') or []
    evento(num,'comprobación PostgreSQL',informe=len(visibles),materiales=len(publicas))
    if not visibles and (raw.get('lineas_materiales') or f.get('lineas_retiradas')):
        return 'revisión manual protegida'
    with TemporaryDirectory() as tmp:
        carpeta=Path(tmp)
        propuesta=dict(raw)
        if visibles:
            if len(publicas)==len(visibles):
                return 'conservado' if compatible(publicas,visibles) else 'conflicto protegido'
            if not compatible(publicas,visibles):
                return 'conflicto protegido'
            efectiva=f
            origen='informe a PostgreSQL'
        else:
            opciones=[]
            if not forzar:
                try:
                    d=historico(db,h,lector.modelo)
                    if d:
                        opciones.append(('histórico',d))
                except (ValueError,TypeError,AttributeError):
                    evento(num,'histórico ilegible')
                if publicas:
                    opciones.append(('PostgreSQL',dict(lineas=publicas,motivo_detalle='Recuperado de PostgreSQL. Comprobar integridad.')))
            opciones.append(('PDF',None))
            for origen,d in opciones:
                nuevo=origen=='PDF'
                if nuevo:
                    evento(num,'regenerar desde PDF')
                    d,uso,origen=lector.extraer(db,f,h,carpeta)
                    if not d or not d.get('lineas'):
                        return 'sin detalle'
                try:
                    dq_ok=False
                    if d.get("perfil_dquarzo") and not cambios:
                        from .dquarzo import conciliar
                        dq_ok=conciliar(publicas,d["lineas"])
                        if any(l.get("estado_linea")=="Revisar" for l in d["lineas"]):
                            d["estado_detalle"]="Revisar detalle"
                            d["motivo_detalle"]="Diferencias con el detalle anterior en PostgreSQL"
                    propuesta=dict(raw)
                    poner(propuesta,d)
                    if not all(l.get('referencia_material') or l.get('descripcion_material') for l in d['lineas']):
                        raise ValueError('Material vacío')
                    efectiva=aplicar_revisiones(db,[propuesta])[0]
                    ls=efectiva.get('lineas_materiales') or []
                    claves={clave_linea(l) for l in d['lineas']}
                    if not ls or any(k not in claves|altas for k,c in cambios) or not (dq_ok or compatible(publicas,ls)):
                        raise ValueError('Detalle incompatible o vacío')
                except (ValueError,KeyError,TypeError,AttributeError) as exc:
                    evento(num,'propuesta rechazada',fuente=origen,tipo=type(exc).__name__)
                    if nuevo:
                        return 'conflicto protegido'
                    continue
                if nuevo:
                    key=(h,lector.modelo,VERSION_DETALLE)
                    conservar_cache(db,key)
                    db.execute(SQL_GUARDAR_ANALISIS,(*key,json.dumps(d),json.dumps(uso)))
                break
        if db.execute('SELECT 1 FROM bu_pipeline.bu_documentos_ia WHERE sha256=?',(h,)).fetchone():
            escribir_csv_materiales(carpeta,[efectiva])
            valores=leer_lineas(carpeta/'detalle_materiales.csv',{h})
            for row in valores.get(h,[]):
                db.execute('INSERT INTO bu_pipeline.bu_documentos_ia_materiales ('+','.join(COLUMNAS)+') VALUES ('+','.join(['?']*len(COLUMNAS))+') ON CONFLICT (sha256,posicion) DO NOTHING',tuple(row))
        raw.update(propuesta)
        return origen

def completar_vacios(db,objetos,restantes):
    args=argparse.Namespace(solo_factura=None,sin_ia=False,max_llamadas=restantes,objetos=objetos,desde_pdf=True)
    ejecutar(db,args)

def ejecutar(db,args):
    lector=Lector(args)
    db.execute("""CREATE TABLE IF NOT EXISTS intentos_detalle_pdf (
        repositorio TEXT, sha256 TEXT, PRIMARY KEY (repositorio,sha256))""")
    anteriores={x[0] for x in db.execute("SELECT sha256 FROM intentos_detalle_pdf WHERE repositorio=?",(db.repositorio,)).fetchall()}
    cuenta=Counter()
    objetivo=set()
    for ronda in range(2):
        filas,_=cargar_ronda(db)
        vistas=aplicar_revisiones(db,filas)
        db.commit()
        vistos=set()
        for i,(raw,f) in enumerate(zip(filas,vistas,strict=True)):
            h=f.get('sha256')
            if not elegible(f,args.solo_factura) or h in vistos:
                continue
            if tiene_recomendaciones(f):
                continue
            if getattr(args,'desde_pdf',False) and f.get('lineas_materiales'):
                continue
            if hasattr(args,'objetos') and (h in anteriores or h not in args.objetos or f.get('estado')!='Clasificado'):
                continue
            vistos.add(h)
            if ronda and (f.get('lineas_materiales') or h in lector.intentados):
                continue
            objetivo.add(h)
            num=f.get('numero_documento') or h[:12]
            previas=lector.llamadas
            try:
                copia=dict(raw)
                estado=recuperar(db,copia,f,lector,forzar=bool(ronda) or getattr(args,"desde_pdf",False))
                if copia!=raw:
                    filas[i]=copia
                    if db.execute('UPDATE ultima_ronda SET filas=? WHERE repositorio=?',
                                  (json.dumps(filas,ensure_ascii=False),db.repositorio)).rowcount!=1:
                        raise RuntimeError('Ronda ausente')
                    lectura,_=cargar_ronda(db)
                    if not aplicar_revisiones(db,[lectura[i]])[0].get('lineas_materiales'):
                        raise ValueError('Informe vacío tras escritura')
                db.commit()
            except Exception as exc:
                db.rollback()
                filas[i]=raw
                estado='error'
                evento(num,estado,tipo=type(exc).__name__,motivo=str(exc)[:150] if type(exc)==ValueError and 'http' not in str(exc) else 'Comprobar extracción y acceso al archivo')
            else:
                evento(num,estado,lineas=len(copia.get('lineas_materiales') or []))
            if h in lector.intentados and estado in ('sin detalle','conflicto protegido') and lector.llamadas>previas:
                db.execute("INSERT INTO intentos_detalle_pdf VALUES (?,?) ON CONFLICT DO NOTHING",(db.repositorio,h))
                db.commit()
            cuenta[estado]+=1
    filas,_=cargar_ronda(db)
    faltan=0
    for f in aplicar_revisiones(db,filas):
        if not elegible(f,args.solo_factura) or (hasattr(args,'objetos') and f['sha256'] not in objetivo):
            continue
        n=len(f.get('lineas_materiales') or [])
        m=db.execute('SELECT count(*) FROM bu_pipeline.bu_documentos_ia_materiales WHERE sha256=?',(f['sha256'],)).fetchone()[0]
        if not n or n!=m:
            faltan+=1
        evento(f.get('numero_documento'),'verificación final',informe=n,materiales=m)
    evento('TOTAL','fin',documentos=len(objetivo),resultados=dict(cuenta),llamadas=lector.llamadas,pendientes=faltan)
    return 3 if (not objetivo and args.solo_factura and not vistos) or faltan or cuenta['conflicto protegido'] else 0

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--desde-pdf',action='store_true')
    p.add_argument('--solo-detalle',action='store_true')
    p.add_argument('--solo-factura')
    p.add_argument('--sin-ia',action='store_true')
    p.add_argument('--max-llamadas',type=int,default=100,choices=range(101),metavar='0-100')
    p.add_argument('--informe',action='store_true')
    args=p.parse_args()
    if args.solo_factura is not None and not args.solo_factura.strip():
        p.error('Número vacío')

    if args.solo_factura and not args.solo_detalle:
        args.sin_ia=True
    db=preparar_cache(Path('/tmp/bu-solo-detalle.sqlite3'))
    try:
        with bloqueo_repositorio(db):
            if args.informe:
                os.environ.pop('BU_BUZON',None)
                from .servidor_revision import regenerar,SALIDA
                regenerar(db,SALIDA)
                return 0
            return ejecutar(db,args)
    finally:
        db.close()

if __name__=='__main__':
    raise SystemExit(main())

# BU DQ perfil 1
