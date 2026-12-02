"""Vector labels, one material per page; no truncation of barcode values."""
from io import BytesIO
from datetime import datetime
from decimal import Decimal
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from .delivery_label_pdf import WIDTH,text,barcode,delegation_name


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
    """Fit full descriptions/reference text; add pages rather than discard materials."""
    # 36 mm of rows: five standard materials, three 2.4-mm lines each.
    # Extra description/reference lines consume space and move whole rows to the next page.
    pages=[];page=[];used=0
    for item in items:
        description=simpleSplit(item['description'],'Label',6.5,93.6*mm) or ['Sin descripción']
        reference=simpleSplit('Ref. proveedor: '+(item['supplier_reference'] or '—')+' · '+item['unit'],'Label',6,93.6*mm)
        height=2.4*(1+len(description)+len(reference))
        if height>36.001:raise ValueError(f"La descripción del material {item['article']} no cabe en este packing; revisa el diseño")
        if page and used+height>36.001:pages.append(page);page=[];used=0
        page.append((item,description,reference,height));used+=height
    if page:pages.append(page)
    return pages


def page_count(lines,detail=True,packing=True):
    items=material_items(lines)
    return (len(items) if detail else 0)+(len(packing_pages(items)) if packing else 0)


def packing_page(c,header,rows,index,total):
    text(c,'PACKING DE INTERCAMBIO',4,72,9,True,width=75)
    text(c,f'{index+1}/{total}',85,72,8,width=12)
    text(c,f"Origen: {delegation_name(header['origin_name'])} (alm. {header['origin']}) · Destino: {delegation_name(header['destination_name'])} (alm. {header['destination']})",4,68.5,7,True)
    text(c,f"Solicitud: {date(header['requested_at'],False)} · Atención: {date(header['prepared_at'],False)} · Usuario: {header['user_code']} {header['user_name']}",4,65,6.5)
    for x,label,width in ((4,'MATERIAL / DESCRIPCIÓN',43),(48,'TIPO',23),(73,'SOL.',12),(86,'SERV.',12)):
        text(c,label,x,61,6.5,True,width=width)
    c.setLineWidth(.3)
    c.line(4*mm,60*mm,97.6*mm,60*mm)
    y=57.5
    for item,description,reference,height in rows:
        text(c,item['article'],4,y,7.5,True,width=43)
        text(c,item['zone'],48,y,6.3,True,width=23)
        text(c,number(item['requested']),73,y,7,True,width=12)
        text(c,number(item['served']),86,y,7,True,width=12)
        for i,line in enumerate(description):text(c,line,4,y-2.4*(i+1),6.5)
        for i,line in enumerate(reference):text(c,line,4,y-2.4*(len(description)+i+1),6)
        y-=height
    barcode(c,f"I{header['company']}/"+identifier(header,True),16.5,'INTERCAMBIO '+identifier(header,True),height=6)
    barcode(c,f"M{header['company']}/"+identifier(header),6.5,'MOVIMIENTO '+identifier(header),height=5.5)
    c.showPage()


def generate_pdf(header,lines,copies=1,detail=True,packing=True):
    if not lines:raise ValueError('No hay materiales para esta etiqueta')
    if not detail and not packing:raise ValueError('Selecciona detalle, packing o ambos')
    if page_count(lines,detail,packing)*copies>500:raise ValueError('Máximo 500 etiquetas, incluidas las copias')
    lines=material_items(lines)
    output=BytesIO();c=Canvas(output,pagesize=(WIDTH,76.2*mm),pageCompression=1)
    c.label_y_scale=1
    c.setTitle('Etiquetas de intercambio '+identifier(header,True))
    if detail:
        for index,line in enumerate(lines):
            for _ in range(copies):
                text(c,'DETALLE DE INTERCAMBIO',4,72,9,True,width=72)
                text(c,f'{index+1}/{len(lines)}',78,72,8,width=19,align='right')
                text(c,f"ORIGEN: {delegation_name(header['origin_name'])} · DESTINO: {delegation_name(header['destination_name'])}",4,67.5,8,True)
                barcode(c,f"I{header['company']}/"+identifier(header,True),58.5,'INTERCAMBIO '+identifier(header,True),height=6)
                barcode(c,f"M{header['company']}/"+identifier(header),46.5,'MOVIMIENTO '+identifier(header),height=6)
                text(c,f"Solicitud: {date(header['requested_at'])} · Atención: {date(header['prepared_at'])}",4,39,6.8)
                text(c,f"Usuario: {header['user_code']} · {header['user_name']}",4,35.5,7)
                text(c,f"Almacén origen: {header['origin']} · Destino: {header['destination']}",4,32,7)
                text(c,line['article'],4,27.5,12,True,width=61)
                text(c,line['zone'],66,27.5,7,True,width=31,align='center')
                font_size=8.5
                description=simpleSplit(line['description'],'Label',font_size,93.6*mm)
                while len(description)>2 and font_size>6.5:
                    font_size-=.5;description=simpleSplit(line['description'],'Label',font_size,93.6*mm)
                if len(description)>2:raise ValueError(f"La descripción del material {line['article']} no cabe en dos líneas; revisa el diseño antes de imprimir")
                for i,part in enumerate(description):text(c,part,4,23.5-i*3.4,font_size)
                text(c,'Ref. proveedor: '+(line['supplier_reference'] or '—'),4,16.5,7)
                text(c,f"Solicitada (pedido): {number(line['requested'])} {line['unit']} · Servida: {number(line['served'])} {line['unit']}",4,12.5,8,True)
                barcode(c,line['article'],4.5,line['article'],height=6)
                c.showPage()
    if packing:
        pages=packing_pages(lines)
        for index,rows in enumerate(pages):
            for _ in range(copies):packing_page(c,header,rows,index,len(pages))
    c.save();return output.getvalue()
