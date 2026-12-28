"""Reponer el detalle del informe desde las líneas de la misma huella."""
from pathlib import Path
import json,os,sys,copy
from .revisiones import cargar_ronda,aplicar_revisiones,clave_linea
from .detalle_postgres import COLUMNAS
from .base_datos import preparar_cache
from .sincronizacion_sharepoint import bloqueo_repositorio
from .configuracion import VERSION_DETALLE
from .destinos_sharepoint import estado_y_carpeta,REVISION
from .solo_detalle import poner

def reponer(db,objetivos):
    filas,_=cargar_ronda(db)
    vistas=aplicar_revisiones(db,filas)
    vistos=set()
    for i,f in enumerate(vistas):
        n=f.get('numero_documento')
        if n not in objetivos or f.get('estado') in ('Duplicado contenido','Duplicado equivalente'):continue
        if estado_y_carpeta(f)[2]!=REVISION or f.get('clasificacion')=='otro':
            print(n,'fuera de Pendientes Revision, sin cambios');continue
        h=f['sha256']
        vistos.add(n)
        if f.get('lineas_materiales') or filas[i].get('lineas_materiales') or f.get('lineas_retiradas'):
            print(n,'Se conservan las líneas existentes y sus retiradas');continue
        datos=db.execute('SELECT '+','.join(COLUMNAS)+' FROM bu_pipeline.bu_documentos_ia_materiales WHERE sha256=? ORDER BY posicion',(h,)).fetchall()
        lineas=[]
        for row in datos:
            l={c:str(v) if v is not None else '' for c,v in zip(COLUMNAS,row) if c!='sha256'}
            l['posicion']=int(l['posicion'])
            if not l.get('estado_linea'): l['estado_linea']='Revisar'
            lineas.append(l)
        if not lineas:
            print(n,'sin líneas en materiales');continue
        claves={a for a, in db.execute("SELECT DISTINCT linea FROM revisiones_manuales WHERE sha256=? AND linea<>''",(h,)).fetchall() if not a.startswith('manual-')}
        # Recuperar identificadores originales para reaplicar cambios de código o descripción.
        if claves:
            for (texto,) in db.execute('SELECT resultado FROM analisis WHERE sha256=? AND version LIKE ? ORDER BY version DESC',(h,VERSION_DETALLE+'%')).fetchall():
                try: antiguas=json.loads(texto).get('lineas',[])
                except (TypeError,ValueError,AttributeError):continue
                for a in antiguas:
                    if clave_linea(a) not in claves:continue
                    for l in lineas:
                        if str(a.get('posicion'))==str(l['posicion']) and clave_linea(l) not in claves:
                            for c in ('referencia_material','descripcion_material','pagina'): l[c]=a.get(c,'')
        faltan=claves-{clave_linea(l) for l in lineas}
        if faltan:
            print(n,'Ediciones sin correspondencia. Se conserva el historial y no se reactivan líneas.')
            continue
        motivo='Detalle recuperado de PostgreSQL. Verificar líneas y confirmar la tabla completa.'
        propuesta=copy.deepcopy(filas[i])
        poner(propuesta,dict(lineas=lineas,tabla_completa=False,estado_detalle='Revisar detalle',motivo_detalle=motivo))
        vista=aplicar_revisiones(db,[propuesta])[0]
        if not vista.get('lineas_materiales') and not vista.get('lineas_retiradas'):
            print(n,'sin líneas recuperables');continue
        filas[i]=propuesta
        if db.execute('UPDATE ultima_ronda SET filas=? WHERE repositorio=?',(json.dumps(filas,ensure_ascii=False),db.repositorio)).rowcount!=1:
            raise RuntimeError('No se pudo actualizar la ronda')
        nueva=aplicar_revisiones(db,cargar_ronda(db)[0])[i]
        if nueva.get('lineas_materiales')!=vista.get('lineas_materiales'):
            raise RuntimeError('Verificación fallida')
        db.commit()
    for n in objetivos-vistos:print(n,'sin coincidencia pendiente')
    return vistos

def comprobar(db,objetivos):
    filas=aplicar_revisiones(db,cargar_ronda(db)[0])
    for f in filas:
        if f.get('numero_documento') in objetivos and f.get('estado') not in ('Duplicado contenido','Duplicado equivalente'):
            print(f['numero_documento'],'· activas',len(f.get('lineas_materiales') or []),'· retiradas',len(f.get('lineas_retiradas') or []))
def main():
    objetivos=set(sys.argv[1:]) or {'DQ/2026/04216','1826046322'}
    os.environ.pop('BU_BUZON',None)
    db=preparar_cache(Path('/tmp/bureponer.sqlite3'))
    try:
        with bloqueo_repositorio(db):
            reponer(db,objetivos)
            comprobar(db,objetivos)
            from .servidor_revision import regenerar,SALIDA
            regenerar(db,SALIDA)
            print('Informe actualizado')
    finally: db.close()
if __name__=='__main__':main()
