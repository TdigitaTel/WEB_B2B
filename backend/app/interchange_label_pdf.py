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


def date(value):
    if not value:return 'Pendiente'
    try:return datetime.fromisoformat(value).strftime('%d/%m/%Y %H:%M')
    except ValueError:return str(value)


def identifier(header,order=False):
    year,series,num=(header['order_year'],header['order_series'],header['order_number']) if order else (header['year'],header['movement_series'],header['movement'])
    return '/'.join(str(part) for part in (year,series,num) if str(part))


def generate_pdf(header,lines,copies=1):
    if not lines:raise ValueError('No hay materiales para esta etiqueta')
    if len(lines)*copies>500:raise ValueError('Máximo 500 etiquetas, incluidas las copias')
    output=BytesIO();c=Canvas(output,pagesize=(WIDTH,76.2*mm),pageCompression=1)
    c.label_y_scale=1
    c.setTitle('Packing de intercambio '+identifier(header,True))
    for index,line in enumerate(lines):
        for _ in range(copies):
            text(c,'KARDEX' if line['zone']=='KARDEX' else 'SGA (ESTANTERÍA)',4,72,11,True,width=72)
            text(c,f'{index+1}/{len(lines)}',78,72,8,width=19,align='right')
            text(c,f"ORIGEN: {delegation_name(header['origin_name'])} · DESTINO: {delegation_name(header['destination_name'])}",4,67.5,8,True)
            barcode(c,f"I{header['company']}/"+identifier(header,True),58.5,'INTERCAMBIO '+identifier(header,True),height=6)
            barcode(c,f"M{header['company']}/"+identifier(header),46.5,'MOVIMIENTO '+identifier(header),height=6)
            text(c,f"Solicitud: {date(header['requested_at'])} · Atención: {date(header['prepared_at'])}",4,39,6.8)
            text(c,f"Usuario: {header['user_code']} · {header['user_name']}",4,35.5,7)
            text(c,f"Almacén origen: {header['origin']} · Destino: {header['destination']}",4,32,7)
            text(c,line['article'],4,27.5,12,True)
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
    c.save();return output.getvalue()
