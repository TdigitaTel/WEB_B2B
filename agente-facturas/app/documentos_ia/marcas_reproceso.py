"""Selección persistente por PDF. Una corrección ordinaria no solicita análisis."""
from uuid import uuid4

def preparar(db):
    db.execute("""CREATE TABLE IF NOT EXISTS marcas_reproceso(
        repositorio TEXT NOT NULL, sha256 TEXT NOT NULL, solicitud TEXT NOT NULL,
        PRIMARY KEY(repositorio,sha256))""")

def marcas(db):
    preparar(db)
    return dict(db.execute('SELECT sha256,solicitud FROM marcas_reproceso WHERE repositorio=?',(db.repositorio,)).fetchall())

def marcar(db,h,valor):
    preparar(db)
    with db:
        if valor=='sí':
            db.execute("""INSERT INTO marcas_reproceso VALUES(?,?,?)
                ON CONFLICT(repositorio,sha256) DO UPDATE SET solicitud=excluded.solicitud""",
                (db.repositorio,h,uuid4().hex))
        elif valor=='no':
            db.execute('DELETE FROM marcas_reproceso WHERE repositorio=? AND sha256=?',(db.repositorio,h))
        else:
            raise ValueError('Selecciona Sí o No.')

def plan(db):
    from .revisiones import aplicar_revisiones,cargar_ronda
    from .destinos_sharepoint import estado_y_carpeta,REVISION,NO_IDENTIFICADAS
    solicitudes=marcas(db)
    if not db.execute('SELECT 1 FROM ultima_ronda WHERE repositorio=?',(db.repositorio,)).fetchone():
        return {},set(),solicitudes
    previas=cargar_ronda(db)[0]
    originales={f['sha256']:f for f in previas if f.get('estado')!='Duplicado contenido'}
    nuevas=set(solicitudes)
    from .reintentos import seleccionar_reintentos, tiene_recomendaciones
    vistas=aplicar_revisiones(db,previas)
    pendientes=seleccionar_reintentos(vistas)
    for f in vistas:
        if tiene_recomendaciones(f):
            nuevas.discard(f.get('sha256'))
            continue
        if f.get('estado') in ('Duplicado contenido','Duplicado equivalente') or f.get('clasificacion')=='otro' or f.get('clasificacion_manual')=='otro':
            continue
        destino=estado_y_carpeta(f)[2]
        if destino==NO_IDENTIFICADAS or (destino==REVISION and (f['sha256'] in pendientes or not f.get('lineas_materiales')) and f.get('estado_versiones')!='Versiones con diferencias'):
            nuevas.add(f['sha256'])
    return originales,nuevas,solicitudes

def filtrar(db,objetos,limite=None):
    anteriores,reintentos,solicitudes=plan(db)
    elegidos={h:v for h,v in objetos.items() if h not in anteriores or h in reintentos}
    if limite is not None:
        # Orden estable, marcas primero. El presupuesto real se aplica también en cabeceras.
        claves=[h for h in objetos if h in reintentos and (h in anteriores or h in solicitudes)]
        import os
        if os.getenv("BU_SOLO_MARCADOS")=="1":
            claves=[h for h in claves if h in solicitudes]
        claves.sort(key=lambda h:h not in solicitudes)
        elegidos={h:objetos[h] for h in claves[:limite]}
        print("Pendientes elegibles",len(claves),"· límite de llamadas",limite,flush=True)
    print("Selección para análisis · elegidos",len(elegidos),"· omitidos",len(objetos)-len(elegidos),flush=True)
    for h in elegidos:
        motivo="marca manual" if h in solicitudes else "nuevo" if h not in anteriores else "pendiente o sin clasificar"
        print("Analizar",anteriores.get(h,{}).get("numero_documento") or h[:12],motivo,flush=True)
    return elegidos

def integrar(db,filas,anteriores,consultadas,detalles,solicitudes):
    from .revisiones import aplicar_revisiones
    from .estado_informe import estado_documento_informe
    from .control_detalle import problema
    viejas={f['sha256']:f for f in anteriores if f.get('estado')!='Duplicado contenido'}
    otros={f["sha256"] for f in aplicar_revisiones(db,anteriores)
           if f.get("estado")!="Duplicado contenido" and f.get("clasificacion")=="otro"}
    aceptadas=set()
    fin={}
    for f in filas:
        h=f['sha256']
        if f.get('estado')=='Duplicado contenido':continue
        if (h in viejas and h in consultadas and f.get('identidad_conciliada_bu')
                and f.get('origen_analisis')=='OpenAI PDF completo'
                and viejas[h].get('clasificacion') in ('pendiente','otro',None,'')
                and not str(viejas[h].get('estado','')).startswith('Duplicado')):
            from .control_detalle import problema
            anterior=viejas[h]
            if anterior.get('lineas_materiales') and (
                problema(f) or len(f.get('lineas_materiales') or [])<len(anterior['lineas_materiales'])
                 or db.execute("SELECT 1 FROM revisiones_manuales WHERE sha256=? AND linea<>''",(h,)).fetchone()):
                for k in ('lineas_materiales','estado_detalle','tabla_completa_detalle','lineas_por_revisar','cantidad_lineas','motivo_detalle'):
                    if k in anterior:f[k]=anterior[k]
            if f.get('clasificacion')=='otro':
                f.update(estado_detalle='No aplica',motivo_detalle='',estado_pedidos_bermudez='No aplica')
            vista=aplicar_revisiones(db,[f])[0]
            if vista.get('clasificacion')!=f.get('clasificacion'):continue
            if any(vista.get(k)!=f.get(k) for k in ('emisor_nif','destinatario_nif')):continue
            if h in solicitudes and estado_documento_informe(vista)[0]=='Clasificado' and not problema(vista):
                fin[h]=solicitudes[h]
            aceptadas.add(h)
            continue
        if (h in viejas and h in consultadas and f.get('origen_analisis')=='OpenAI PDF completo'
                and f.get('clasificacion')=='factura_proveedor' and f.get('emisor_nif')=='B70270228'
                and f.get('destinatario_nif')=='B15794092' and viejas[h].get('clasificacion')=='pendiente'
                and not viejas[h].get('lineas_materiales') and not f.get('lineas_materiales')
                and f.get('numero_documento') and f.get('fecha_documento')
                and not any(viejas[h].get(c) and not f.get(c) for c in ('base_imponible','importe_total','iva'))
                and not db.execute("SELECT 1 FROM revisiones_manuales WHERE sha256=? AND linea<>''",(h,)).fetchone()):
            f.update(estado='Clasificado - revisar',estado_detalle='Revisar detalle',motivo_detalle='Falta detalle de la factura')
            aceptadas.add(h)
            continue
        if (h in viejas and h in consultadas and f.get("origen_analisis")=="OpenAI PDF completo"
                and f.get("tipo_documento")=="factura_terceros" and f.get("clasificacion")=="otro"
                and viejas[h].get("clasificacion") in ("pendiente","otro",None,"")
                and not viejas[h].get("lineas_materiales")
                and not db.execute("SELECT 1 FROM revisiones_manuales WHERE sha256=? AND (linea<>'' OR campo IN ('emisor_nif','destinatario_nif','clasificacion_manual','emisor_nombre','destinatario_nombre'))",(h,)).fetchone()):
            aceptadas.add(h)
            if h in solicitudes:fin[h]=solicitudes[h]
            continue
        if h in otros and h in solicitudes and h in consultadas:
            fin[h]=solicitudes[h]
            if (f.get("origen_analisis")!="OpenAI PDF completo" or
                f.get("clasificacion") not in ("factura_proveedor","factura_propia","albaran_proveedor","albaran_propio") or
                h not in detalles or problema(f) or estado_documento_informe(f)[0]!="Clasificado"):
                viejas[h]["otro_cerrado_bu"]=True
                print("Otros documentos · procesado sin reclasificar",h[:12],flush=True)
                continue
        if h not in viejas:
            aceptadas.add(h)
            continue
        if h not in consultadas or f.get('origen_analisis')!='OpenAI PDF completo':continue
        previa=viejas[h]
        if len(f.get('lineas_materiales') or [])<len(previa.get('lineas_materiales') or []):continue
        if previa.get('clasificacion') not in ('otro','pendiente',None,'') and f.get('clasificacion') in ('otro','pendiente'):continue
        if f.get('clasificacion')!='otro' and (not f.get('lineas_materiales') or h not in detalles):
            continue
        vista=aplicar_revisiones(db,[f])[0]
        if h in solicitudes:
            from .revisiones import clave_linea
            claves={clave_linea(l) for l in f.get("lineas_materiales",[])}
            ediciones=db.execute("SELECT DISTINCT linea FROM revisiones_manuales WHERE sha256=? AND linea<>''",(h,)).fetchall()
            if any(not k.startswith("manual-") and k not in claves for k, in ediciones): continue
            if estado_documento_informe(vista)[0]=='Clasificado' and not problema(vista) and not problema(f):
                fin[h]=solicitudes[h]
            else:
                print("Se mantiene la marca para revisión:",f.get("numero_documento") or h[:12])
        aceptadas.add(h)
    return ([f for f in anteriores if f['sha256'] not in aceptadas]+
            [f for f in filas if f['sha256'] in aceptadas]),fin

def confirmar(db,fin):
    for h,solicitud in fin.items():
        db.execute('DELETE FROM marcas_reproceso WHERE repositorio=? AND sha256=? AND solicitud=?',
                   (db.repositorio,h,solicitud))
    db.commit()

# BU lote 2

# BU pendientes 3

# BU corroborar 1
