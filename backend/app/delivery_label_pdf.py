"""Thermal delivery labels. All text/barcodes remain vector; only thumbnails are raster."""
from io import BytesIO
import math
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
from PIL import Image, ImageChops, ImageOps

# Bundled, embedded fonts render consistently without depending on Windows fonts.
_font_dir = Path(reportlab.__file__).parent / 'fonts'
pdfmetrics.registerFont(TTFont('Label', str(_font_dir / 'Vera.ttf')))
pdfmetrics.registerFont(TTFont('Label-Bold', str(_font_dir / 'VeraBd.ttf')))

WIDTH, HEIGHT = 101.6*mm, 76.2*mm
PACKING_ITEMS_PER_PAGE = 2


def packing_page_count(items):
    return max(1, math.ceil(len(items)/PACKING_ITEMS_PER_PAGE))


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
    doc, _ = references(note)
    a_code, _ = codes(note)
    text(c, 'BERMÚDEZ ULLOA', 4, 72, 8, True)
    dispatch = item.get('dispatch_delegation') or note.get('store_name') or note['store_code']
    text(c, f"DELEGACIÓN DE DESPACHO: {delegation_name(dispatch)}", 4, 68, 8, True)
    c.line(4*mm, y_position(c,65)*mm, 97.6*mm, y_position(c,65)*mm)
    description_width=62 if show_images else 93.6
    text(c, item['sku'], 4, 58, 16, True, description_width)
    if item.get('supplier_reference'):
        text(c, f"Ref. proveedor: {item['supplier_reference']}", 4, 53, 8, width=description_width)
    words = str(item.get('description') or '').split()
    lines, line = [], ''
    for word in words:
        if stringWidth((line+' '+word).strip(), 'Label', 10.5) > description_width*mm:
            lines.append(line); line = word
        else:
            line = (line+' '+word).strip()
    if line: lines.append(line)
    for n, line in enumerate(lines[:3]):
        text(c, line, 4, 48-n*4.4, 10.5, width=description_width)
    if show_images:
        if thumbnail:
            try:
                image = label_image(thumbnail)
                c.drawImage(image, 69*mm, y_position(c,37.5)*mm, 28.5*mm, 26*mm, preserveAspectRatio=True, anchor='c', mask='auto')
            except Exception:
                text(c, 'Sin miniatura', 74, 49, 6, width=23)
        else:
            text(c, 'Sin miniatura', 74, 49, 6, width=23)
    text(c, f"Cantidad: {item['quantity']:g} {item.get('unit') or 'UD'}", 4, 33, 12.5, True)
    text(c, f"Etiqueta {index}/{copies} · Fecha albarán {date_text(note.get('created_at'))}", 4, 29.5, 6.5)
    barcode(c, item['sku'], 21, item['sku'], height=6)
    barcode(c, a_code, 10, f"ALBARÁN {doc}", height=6)
    text(c, f"CLIENTE: {note['customer_code']} · {note['customer_name']}", 4, 3.2, 7.5, True, align="center")
    c.showPage()


def packing_page(c, note, items, page, pages):
    doc, order = references(note)
    a_code, p_code = codes(note)
    text(c, f"PACKING {page}/{pages} · Albarán {date_text(note.get('created_at'))}", 4, 72, 7, True)
    text(c, f"DELEGACIÓN DE DESPACHO: {delegation_name(note.get('store_name') or note['store_code'])}", 4, 68.5, 8, True)
    text(c, f"{note['customer_code']} · {note['customer_name']}", 4, 65, 7.5, True)
    text(c, f"NIF: {note.get('customer_tax_id') or 'No informado'}", 4, 61.5, 6.5)
    if p_code:
        text(c, f"Fecha pedido: {date_text(note.get('order_date'))}", 51, 61.5, 6.5, width=46.6)
        barcode(c, p_code, 54, f"PEDIDO {order}", height=5.5)
    else:
        text(c, 'Sin pedido vinculado', 4, 54, 7)
    barcode(c, a_code, 44, f"ALBARÁN {doc}", height=5.5)
    text(c, 'MATERIAL / DESCRIPCIÓN', 4, 37, 6.5, True)
    text(c, 'CANTIDAD', 78, 37, 6.5, True, 19.6)
    c.line(4*mm, y_position(c,36)*mm, 97.6*mm, y_position(c,36)*mm)
    for n, item in enumerate(items):
        y = 32-n*17
        text(c, item['sku'], 4, y, 10, True, width=71)
        text(c, f"{item['quantity']:g} {item.get('unit') or 'UD'}", 78, y, 11, True, 19.6)
        words = str(item.get('description') or '').split()
        lines, line = [], ''
        for word in words:
            candidate = (line+' '+word).strip()
            if line and stringWidth(candidate, 'Label', 9.5) > 93.6*mm:
                lines.append(line); line = word
            else:
                line = candidate
        if line: lines.append(line)
        for index, value in enumerate(lines[:2]):
            if index==1 and len(lines)>2: value+='…'
            text(c,value,4,y-4-index*3.8,9.5)
        annotations = []
        if item.get('supplier_reference'):
            annotations.append(f"Ref. prov.: {item['supplier_reference']}")
        dispatch = item.get('dispatch_delegation')
        if dispatch and dispatch != note.get('store_name'):
            annotations.append(f"Salida: {delegation_name(dispatch)}")
        if annotations:
            text(c, ' · '.join(annotations), 4, y-11.2, 7, width=93.6)
        if n==0:
            c.line(4*mm,y_position(c,19.5)*mm,97.6*mm,y_position(c,19.5)*mm)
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
                    detail_page(c, note, item, n+1, copies, thumbnails.get(item['sku']),show_images=show_images)
        if packing:
            pages = packing_page_count(note['items'])
            for copy in range(packing_copies):
                for n in range(pages):
                    packing_page(c, note, note['items'][n*PACKING_ITEMS_PER_PAGE:(n+1)*PACKING_ITEMS_PER_PAGE], n+1, pages)
    c.save()
    return output.getvalue()
