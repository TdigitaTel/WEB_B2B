"""Identificación por evidencia fiscal en el margen de facturas Productos QP."""
import re,subprocess,tempfile
from pathlib import Path
from .identidad import compacto,normalizar_nif
QP='A96335203'
BU='B15794092'
NOMBRE='PRODUCTOS QP, S.A.'
def plantilla(t):
    s=compacto(t)
    return BU in s and 'BERMUDEZULLOA' in s and 'FACTURA' in s and (
        bool(re.search(r'QP\d{7,}',s)) or ('FLEMING' in s and 'UTEBO' in s))
def margen(ruta):
    from .lectura_pdf import ejecutar
    with tempfile.TemporaryDirectory() as tmp:
        base=Path(tmp)/'lateral'
        ejecutar(['pdftoppm','-gray','-f','1','-l','1','-singlefile','-scale-to','3200',str(ruta),str(base)])
        with base.with_suffix('.pgm').open('rb') as f:
            if f.readline().strip()!=b'P5': return ''
            linea=f.readline()
            while linea.startswith(b'#'): linea=f.readline()
            w,h=map(int,linea.split())
            if f.readline().strip()!=b'255':return ''
            buf=f.read()
        if len(buf)!=w*h:return ''
        for ancho in (int(w*.065),int(w*.095)):
            giro=b''.join(buf[i::w][::-1] for i in range(ancho))
            base.with_suffix('.pgm').write_bytes(('P5\n%d %d\n255\n'%(h,ancho)).encode()+giro)
            t=ejecutar(['tesseract',str(base.with_suffix('.pgm')),'stdout','-l','eng','--psm','6'])
            if QP in compacto(t):return t.strip()
    return ''
def ampliar(ruta,t):
    if not plantilla(t) or QP in compacto(t):return t
    from .lectura_pdf import ejecutar
    for modo in ('raw','margen'):
        try:
            s=ejecutar(['pdftotext','-raw','-f','1','-l','1',str(ruta),'-']) if modo=='raw' else margen(ruta)
            if QP in compacto(s):return t+'\nMargen fiscal verificado: CIF '+QP+'\n'
        except (ValueError,OSError,subprocess.SubprocessError):pass
    return t
def perfil(t):
    if not plantilla(t):return None
    return dict(nif=QP,pistas=['Razón social en logotipo superior izquierdo. CIF del emisor en margen vertical izquierdo. NIF del cliente bajo código de barras.',
        'Factura y albarán en columnas diferentes. Pedido cliente distinto de Pedido Nº y de código cliente.',
        'Código artículo, descripción, cantidad y unidad. Descuento y cargo por portes sin código son ajustes, no artículos.'])
def corregir(f,t):
    if not plantilla(t) or QP not in compacto(t):return False
    if f.get('tipo_documento') not in ('factura','desconocido','',None):return False
    if f.get('clasificacion') in ('otro','factura_propia','albaran_propio') or str(f.get('estado')).startswith('Duplicado'):return False
    if normalizar_nif(f.get('emisor_nif') or '') not in ('',QP) or normalizar_nif(f.get('destinatario_nif') or '') not in ('',BU):return False
    if not f.get('numero_documento') or compacto(f['numero_documento']) not in compacto(t):return False
    if f.get('clasificacion')=='factura_proveedor' and f.get('emisor_nif')==QP and f.get('emisor_nombre') and f.get('destinatario_nif')==BU:return False
    f.update(emisor_nif=QP,emisor_nombre=NOMBRE,proveedor=NOMBRE,cif_proveedor=QP,
        destinatario_nif=BU,destinatario_nombre='SUMINISTROS BERMUDEZ ULLOA, S.L.',
        origen_nif_emisor='CIF verificado en PDF de Productos QP',tipo_documento='factura',clasificacion='factura_proveedor')
    notas=[x.strip() for x in str(f.get('motivo') or '').split(';') if x.strip() and x.strip() not in (
        'No se pudo confirmar emisor/destinatario de Bermúdez Ulloa','Identificación por nombre',
        'falta NIF impreso en alguna parte','Tipo documental sin evidencia suficiente','Nombre del destinatario no corroborado',
        'Nombre del proveedor no corroborado','se agrupa por NIF')]
    if not f.get('fecha_documento') or f.get('validacion_importes')!='Cuadra':notas.append('Verificar fecha e importes')
    f.update(estado='Clasificado - revisar' if notas else 'Clasificado',motivo='; '.join(notas))
    return True

def reparar(db,numero):
    import json
    from .revisiones import cargar_ronda,aplicar_revisiones
    from .destinos_sharepoint import estado_y_carpeta,NO_IDENTIFICADAS,REVISION
    from .sharepoint_graph import SharePoint
    from .cola_sharepoint import clave_destino
    from .solo_detalle import descargar
    from .lectura_pdf import leer_pdf
    from .configuracion import VERSION_VISUAL
    originales,_=cargar_ronda(db)
    vistas=aplicar_revisiones(db,originales)
    candidatas=[i for i,f in enumerate(vistas) if compacto(str(f.get('numero_documento') or ''))==compacto(numero)
                and estado_y_carpeta(f)[2] in (NO_IDENTIFICADAS,REVISION) and f.get('clasificacion')!='otro']
    if len(candidatas)!=1:raise SystemExit('Sin una coincidencia única pendiente. No se modificó nada.')
    i=candidatas[0]; h=vistas[i]['sha256']
    campos={c for c, in db.execute("SELECT campo FROM revisiones_manuales WHERE sha256=? AND linea=''",(h,)).fetchall()}
    if campos.intersection({'emisor_nombre','emisor_nif','destinatario_nombre','destinatario_nif','clasificacion_manual'}):
        raise SystemExit('Hay una revisión manual de identidad o tipo. Se conserva.')
    sp=SharePoint();sp.conectar()
    with tempfile.TemporaryDirectory() as td:
        pdf=Path(td)/'factura.pdf'
        descargar(db,sp,clave_destino(sp),h,pdf,numero)
        t,_=leer_pdf(pdf)
        if not plantilla(t) or QP not in compacto(t):
            from .lectura_pdf import ejecutar
            base=Path(td)/'pagina'
            ejecutar(['pdftoppm','-png','-scale-to','2600','-f','1','-l','1','-singlefile',str(pdf),str(base)])
            frontal=ejecutar(['tesseract',str(base.with_suffix('.png')),'stdout','-l','eng','--psm','6'])
            t=ampliar(pdf,t+'\n'+frontal)
        if not corregir(originales[i],t):
            raise SystemExit('No se pudo confirmar la identidad o ya consta correctamente. No se modificó nada.')
    for modelo,resultado in db.execute('SELECT modelo,resultado FROM analisis WHERE sha256=? AND version=?',(h,VERSION_VISUAL)).fetchall():
        dato=json.loads(resultado)
        if corregir(dato,t):
            from .reintentos import conservar_cache
            key=(h,modelo,VERSION_VISUAL)
            conservar_cache(db,key)
            db.execute('UPDATE analisis SET resultado=? WHERE sha256=? AND modelo=? AND version=?',(json.dumps(dato),*key))
    db.execute('UPDATE ultima_ronda SET filas=? WHERE repositorio=?',(json.dumps(originales,ensure_ascii=False),db.repositorio))
    final=aplicar_revisiones(db,cargar_ronda(db)[0])[i]
    if final.get('emisor_nif')!=QP or final.get('lineas_materiales')!=vistas[i].get('lineas_materiales'):
        raise ValueError('Verificación fallida. Se cancela el cambio.')
    db.commit()
    print(numero,final['emisor_nombre'],final['emisor_nif'],len(final.get('lineas_materiales') or []),'líneas',estado_y_carpeta(final))
if __name__=='__main__':
    import sys
    from .base_datos import preparar_cache
    from .sincronizacion_sharepoint import bloqueo_repositorio
    db=preparar_cache(Path('/tmp/bu-qp.sqlite3'))
    try:
        with bloqueo_repositorio(db):reparar(db,sys.argv[1])
    finally:db.close()
