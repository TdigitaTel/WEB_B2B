"""Purchase receipt labels; vector text/barcodes and optional catalog images."""
from io import BytesIO
from decimal import Decimal
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.units import mm
from .delivery_label_pdf import WIDTH, text, barcode, label_image, date_text, delegation_name
from .order_label_layout import packing_rows, packing_table, detail_heading, detail_material


def number(value):
    return format(Decimal(str(value)).normalize(), 'f').replace('.', ',')


def document_reference(note):
    return f"{note['year']}/{note['series']}/{note['number']}"


def order_reference(note):
    if not note.get('order_number') or not note.get('order_year'):
        return None
    return f"{note['order_year']}/{note.get('order_series') or ''}/{note['order_number']}"


def pages(lines):
    items=[{**line,'article':line['sku'], 'annotation':'Ref. proveedor: '+(line.get('supplier_reference') or '—') + ((' · Alm. '+line['warehouse']) if line.get('warehouse') else ''),
            'cells':[(73,number(line['quantity']),12,7),(86,line.get('unit') or 'UD',12,7)]} for line in lines]
    return packing_rows(items)


def page_count(lines, detail, packing):
    return (sum(line.get('_labels',1) for line in lines) if detail else 0)+(len(pages(lines)) if packing else 0)


def generate_pdf(jobs, thumbnails=None, *, copies=1, height_mm=76.2, show_images=True):
    if height_mm not in (76.2,152.4):
        raise ValueError('Tamaño de etiqueta no admitido')
    thumbnails=thumbnails or {}
    result=BytesIO(); c=Canvas(result,pagesize=(WIDTH,height_mm*mm),pageCompression=1)
    c.label_y_scale=height_mm/76.2
    c.setTitle('Etiquetas de albaranes de compra')
    for note,detail,packing in jobs:
        doc=document_reference(note);order=order_reference(note)
        location='Recepción: '+delegation_name(note['delegation_name'])
        supplier=f"PROVEEDOR: {note['supplier_code']} · {note['supplier_name']}"
        if detail:
            for index,line in enumerate(note['items']):
                for _ in range(copies*line.get('_labels',1)):
                    detail_heading(c,'DETALLE DE COMPRA',index+1,len(note['items']),text)
                    warehouse=line.get('warehouse') if 'warehouse' in line else note['warehouse']
                    text(c,location,4,68.5,7,True,width=42)
                    text(c,'Alm. '+(warehouse or 'No informado'),48,68.5,6.5,True,width=23)
                    text(c,'Ubicación: NONE',72,68.5,6.5,True,width=25.6)
                    text(c,'Albarán: '+date_text(note.get('date')),4,65,6.5)
                    detail_material(c,{**line,'article':line['sku']},thumbnails.get(line['sku']),show_images,text,label_image)
                    text(c,f"Cantidad: {number(1 if line.get('_per_unit') else line['quantity'])} {line.get('unit') or 'UD'}",4,40,9,True)
                    text(c,supplier,4,35,7,True,align='center')
                    barcode(c,line['sku'],26,line['sku'],height=6)
                    if order:barcode(c,f"PC{note['company']}/{order}",15.5,'PEDIDO '+order,height=5.5)
                    else:text(c,'Sin pedido vinculado',4,17,7,align='center')
                    barcode(c,f"AC{note['company']}/{doc}",5,'ALBARÁN '+doc,height=5.5)
                    c.showPage()
        if packing:
            sheets=pages(note['items'])
            for _ in range(copies):
                for index,rows in enumerate(sheets):
                    text(c,'PACKING DE COMPRA',4,72,9,True,width=75)
                    text(c,f'{index+1}/{len(sheets)}',85,72,7,width=12)
                    text(c,location,4,68.5,6.5,True,width=42)
                    text(c,'Alm. '+note['warehouse'],48,68.5,6.5,True,width=23)
                    text(c,'Ubicación: NONE',72,68.5,6.5,True,width=25.6)
                    text(c,supplier+' · '+date_text(note.get('date')),4,65,6.5)
                    packing_table(c,rows,text,((4,'MATERIAL / DESCRIPCIÓN',66),(73,'CANT.',12),(86,'UD.',12)))
                    if order:barcode(c,f"PC{note['company']}/{order}",16.5,'PEDIDO '+order,height=6)
                    else:text(c,'Sin pedido vinculado',4,19,7,align='center')
                    barcode(c,f"AC{note['company']}/{doc}",6.5,'ALBARÁN '+doc,height=5.5)
                    c.showPage()
    c.save();return result.getvalue()
