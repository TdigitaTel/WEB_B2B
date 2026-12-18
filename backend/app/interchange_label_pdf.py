"""Vector labels, one material per page; no truncation of barcode values."""
from io import BytesIO
from datetime import datetime
from decimal import Decimal
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.units import mm
from .order_label_layout import packing_rows, packing_table, detail_heading, detail_material
from .delivery_label_pdf import WIDTH,text,barcode,delegation_name,label_image


def number(value):
    if value is None:return 'Sin línea en pedido'
    return format(Decimal(str(value)).normalize(),'f').replace('.',',')


def date(value,include_time=True):
    if not value:return 'Pendiente'
    try:return datetime.fromisoformat(value).strftime('%d/%m/%Y %H:%M' if include_time else '%d/%m/%Y')
    except ValueError:return str(value)


def identifier(header,order=False):
    year,series,num=(header['order_year'],header['order_series'],header['order_number']) if order else (header['year'],header['movement_series'],header['movement'])
    return '/'.join(str(part) for part in (year,series,num) if str(part))


def material_items(lines):
    """One article across sources: requested belongs to the order, never sum it twice."""
    grouped={}
    for line in lines:
        key=line['article']
        if key not in grouped:grouped[key]={**line,'served':Decimal(0),'zones':set()}
        item=grouped[key]
        if item['requested']!=line['requested']:
            raise ValueError(f'La cantidad solicitada de {key} no coincide entre procedencias')
        item['served']+=Decimal(str(line['served']))
        item['zones'].add(line['zone'])
    return [{**item,'zone':' / '.join(sorted(item['zones']))} for item in grouped.values()]


def packing_pages(items):
    data=[{**item,'annotation':'Ref. proveedor: '+(item['supplier_reference'] or '—')+' · '+item['unit'],
           'cells':[(48,item['zone'],23,6.3),(73,number(item['requested']),12,7),(86,number(item['served']),12,7)]} for item in items]
    return packing_rows(data)


def page_count(lines,detail=True,packing=True,*,individual_counts=None):
    items=material_items(lines)
    counts=individual_counts or {}
    return (sum(counts.get(item['article'],1) for item in items) if detail else 0)+(len(packing_pages(items)) if packing else 0)


def packing_page(c,header,rows,index,total):
    text(c,'PACKING DE INTERCAMBIO',4,72,9,True,width=75)
    text(c,f'{index+1}/{total}',85,72,8,width=12)
    text(c,f"Origen: {delegation_name(header['origin_name'])} (alm. {header['origin']}) · Destino: {delegation_name(header['destination_name'])} (alm. {header['destination']})",4,68.5,7,True)
    text(c,f"Solicitud: {date(header['requested_at'],False)} · Atención: {date(header['prepared_at'],False)} · Usuario: {header['user_code']} {header['user_name']}",4,65,6.5)
    packing_table(c,rows,text,((4,'MATERIAL / DESCRIPCIÓN',43),(48,'TIPO',23),(73,'SOL.',12),(86,'SERV.',12)))
    barcode(c,f"I{header['company']}/"+identifier(header,True),16.5,'INTERCAMBIO '+identifier(header,True),height=6)
    barcode(c,f"M{header['company']}/"+identifier(header),6.5,'MOVIMIENTO '+identifier(header),height=5.5)
    c.showPage()


def generate_pdf(header,lines,copies=1,detail=True,packing=True,*,thumbnails=None,show_images=True,individual_counts=None,unit_articles=None):
    if not lines:raise ValueError('No hay materiales para esta etiqueta')
    if not detail and not packing:raise ValueError('Selecciona detalle, packing o ambos')
    if page_count(lines,detail,packing,individual_counts=individual_counts)*copies>500:raise ValueError('Máximo 500 etiquetas, incluidas las copias')
    lines=material_items(lines)
    thumbnails=thumbnails or {}
    individual_counts=individual_counts or {}
    unit_articles=unit_articles or set()
    output=BytesIO();c=Canvas(output,pagesize=(WIDTH,76.2*mm),pageCompression=1)
    c.label_y_scale=1
    c.setTitle('Etiquetas de intercambio '+identifier(header,True))
    if detail:
        for index,line in enumerate(lines):
            for _ in range(copies*individual_counts.get(line['article'],1)):
                detail_heading(c,'DETALLE DE INTERCAMBIO',index+1,len(lines),text)
                text(c,f"Origen: {delegation_name(header['origin_name'])} (alm. {header['origin']}) · Destino: {delegation_name(header['destination_name'])} (alm. {header['destination']})",4,68.5,7,True)
                text(c,f"Solicitud: {date(header['requested_at'],False)} · Atención: {date(header['prepared_at'],False)} · Usuario: {header['user_code']} {header['user_name']}",4,65,6.5)
                detail_material(c,line,thumbnails.get(line['article']),show_images,text,label_image)
                text(c,f"Solicitada: {number(line['requested'])} {line['unit']} · Servida: {number(1 if line['article'] in unit_articles else line['served'])} {line['unit']}",4,40,8.5,True)
                text(c,line['zone'],4,35,7,True,align='center')
                barcode(c,line['article'],26,line['article'],height=6)
                barcode(c,f"I{header['company']}/"+identifier(header,True),15.5,'INTERCAMBIO '+identifier(header,True),height=5.5)
                barcode(c,f"M{header['company']}/"+identifier(header),5,'MOVIMIENTO '+identifier(header),height=5.5)
                c.showPage()
    if packing:
        pages=packing_pages(lines)
        for index,rows in enumerate(pages):
            for _ in range(copies):packing_page(c,header,rows,index,len(pages))
    c.save();return output.getvalue()
