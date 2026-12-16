"""Thermal delivery labels. All text/barcodes remain vector; only thumbnails are raster."""
from io import BytesIO
import re
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.graphics.barcode.code128 import Code128
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from pathlib import Path
import reportlab
from .order_label_layout import packing_rows, packing_table, detail_heading, detail_material
from PIL import Image, ImageChops, ImageOps

# Bundled, embedded fonts render consistently without depending on Windows fonts.
_font_dir = Path(reportlab.__file__).parent / 'fonts'
pdfmetrics.registerFont(TTFont('Label', str(_font_dir / 'Vera.ttf')))
pdfmetrics.registerFont(TTFont('Label-Bold', str(_font_dir / 'VeraBd.ttf')))

WIDTH, HEIGHT = 101.6*mm, 76.2*mm
def packing_pages(items,store_name=None):
    data=[]
    for item in items:
        annotation='Ref. proveedor: '+(item.get('supplier_reference') or '—')
        if item.get('dispatch_delegation') and item['dispatch_delegation']!=store_name:
            annotation+=' · Salida: '+delegation_name(item['dispatch_delegation'])
        data.append({**item,'article':item['sku'],'annotation':annotation,
                     'cells':[(73,f"{item['quantity']:g}",12,7),(86,item.get('unit') or 'UD',12,7)]})
    return packing_rows(data)


def packing_page_count(items,store_name=None):
    return len(packing_pages(items,store_name))


def label_image(content):
    """Keep source pixels; remove white padding so the material fills its box."""
    with Image.open(BytesIO(content)) as source:
        rgba = ImageOps.exif_transpose(source).convert('RGBA')
        picture = Image.new('RGB', rgba.size, 'white')
        picture.paste(rgba, mask=rgba.getchannel('A'))
    difference = ImageChops.difference(picture, Image.new('RGB', picture.size, 'white'))
    bounds = difference.convert('L').point(lambda value: 255 if value > 3 else 0).getbbox()
    if bounds:
        # A small border keeps the object away from the image-box edges.
        pad = max(2, round(min(picture.size)*.015))
        bounds = (max(0,bounds[0]-pad),max(0,bounds[1]-pad),
                  min(picture.width,bounds[2]+pad),min(picture.height,bounds[3]+pad))
        picture = picture.crop(bounds)
    return ImageReader(picture)


def y_position(c, value):
    return value * getattr(c, "label_y_scale", 1)


def text(c, value, x, y, size=8, bold=False, width=93.6, align="left"):
    font = 'Label-Bold' if bold else 'Label'
    value = str(value or '').replace('\n', ' ')
    while stringWidth(value, font, size) > width*mm and size > 6:
        size -= .25
    if stringWidth(value, font, size) > width*mm:
        while value and stringWidth(value+'…', font, size) > width*mm:
            value = value[:-1]
        value += '…'
    c.setFont(font, size)
    if align == "center":
        c.drawCentredString((x + width/2)*mm, y_position(c,y)*mm, value)
    else:
        c.drawString(x*mm, y_position(c,y)*mm, value)


def barcode(c, value, y, caption=None, height=7):
    value = str(value)
    if not value or any(ord(ch) < 32 or ord(ch) > 126 for ch in value):
        raise ValueError('El código de barras requiere caracteres ASCII imprimibles')
    # At least two 203-dpi dots per narrow bar, with explicit quiet zones.
    code = Code128(value, barWidth=72/203*3, barHeight=height*mm, quiet=True)
    if code.width > 93.6*mm:
        code = Code128(value, barWidth=72/203*2, barHeight=height*mm, quiet=True)
    if code.width > 93.6*mm:
        raise ValueError('Identificador demasiado largo para un código de barras legible en esta etiqueta')
    code.drawOn(c, (WIDTH-code.width)/2, y_position(c,y)*mm)
    text(c, caption or value, 4, y-3, 7, align="center")


def date_text(value):
    if not value:
        return '—'
    return value.strftime('%d/%m/%Y') if hasattr(value, 'strftime') else str(value)[:10]


def references(note):
    document = f"{note['year']}/{note['series']}/{note['document_number']}"
    order = None
    if note.get('exit_order_number') and str(note['exit_order_number']) != '0':
        order = f"{note['exit_order_year']}/{note.get('exit_series') or ''}/{note['exit_order_number']}"
    return document, order


def codes(note):
    doc, order = references(note)
    return f"A{note['company_code']}/{doc}", f"P{note['company_code']}/{order}" if order else None


def delegation_name(value):
    """Keep the dispatch branch distinct from the fixed business heading."""
    return re.sub(r'^berm[úu]dez\s+ulloa[\s·:–-]*', '', str(value or '').strip(), flags=re.IGNORECASE).strip()


def detail_page(c, note, item, index, copies, thumbnail, show_images=True):
    doc, order = references(note)
    a_code, p_code = codes(note)
    detail_heading(c,'DETALLE DE VENTA',index,copies,text)
    dispatch = item.get('dispatch_delegation') or note.get('store_name') or note['store_code']
    text(c, f"DELEGACIÓN DE DESPACHO: {delegation_name(dispatch)}", 4, 68.5, 7, True)
    text(c, f"Albarán: {date_text(note.get('created_at'))} · Pedido: {date_text(note.get('order_date'))}",4,65,6.5)
    detail_material(c,{**item,'article':item['sku']},thumbnail,show_images,text,label_image)
    text(c, f"Cantidad: {item['quantity']:g} {item.get('unit') or 'UD'}", 4, 40, 10, True)
    text(c, f"CLIENTE: {note['customer_code']} · {note['customer_name']}", 4, 35, 7, True, align="center")
    barcode(c,item['sku'],26,item['sku'],height=6)
    if p_code:barcode(c,p_code,15.5,'PEDIDO '+order,height=5.5)
    else:text(c,'Sin pedido vinculado',4,17,7,align='center')
    barcode(c,a_code,5,'ALBARÁN '+doc,height=5.5)
    c.showPage()


def packing_page(c, note, items, page, pages):
    doc, order = references(note)
    a_code, p_code = codes(note)
    text(c,'PACKING DE VENTA',4,72,9,True,width=43)
    text(c,'Despacho: '+delegation_name(note.get('store_name') or note['store_code']),48,72,6.5,True,width=35)
    text(c,f'{page}/{pages}',85,72,7,width=12)
    text(c,f"{note['customer_code']} · {note['customer_name']}",4,68.5,7,True,width=65)
    text(c,f"NIF: {note.get('customer_tax_id') or 'No informado'}",70,68.5,6.5,width=27.6)
    text(c,f"Albarán: {date_text(note.get('created_at'))} · Pedido: {date_text(note.get('order_date'))}",4,65,6.5)
    # The caller paginates using exactly these measured rows, including dispatch annotations.
    rows=packing_pages(items,note.get('store_name'))[0] if items else []
    packing_table(c,rows,text,((4,'MATERIAL / DESCRIPCIÓN',66),(73,'CANT.',12),(86,'UD.',12)))
    if p_code:barcode(c,p_code,16.5,'PEDIDO '+order,height=6)
    else:text(c,'Sin pedido vinculado',4,19,7,align='center')
    barcode(c,a_code,6.5,'ALBARÁN '+doc,height=5.5)
    c.showPage()


def generate_pdf(jobs, thumbnails=None, *, height_mm=76.2, show_images=True, packing_copies=1):
    if height_mm not in (76.2,152.4):
        raise ValueError("Tamaño de etiqueta no admitido")
    thumbnails = thumbnails or {}
    output = BytesIO()
    c = canvas.Canvas(output, pagesize=(WIDTH, height_mm*mm), pageCompression=1)
    c.label_y_scale=height_mm/76.2
    c.setTitle(f'Etiquetas de albaranes · 101,6 × {height_mm:g} mm')
    for note, detail, packing, quantities in jobs:
        if detail:
            for item in note['items']:
                copies = quantities.get(item['line'], 1)
                for n in range(copies):
                    detail_page(c, note, {**item, 'quantity':1} if item.get('_per_unit') else item, n+1, copies, thumbnails.get(item['sku']),show_images=show_images)
        if packing:
            pages = packing_pages(note['items'],note.get('store_name'))
            for copy in range(packing_copies):
                for n,rows in enumerate(pages):
                    packing_page(c,note,[row[0] for row in rows],n+1,len(pages))
    c.save()
    return output.getvalue()
