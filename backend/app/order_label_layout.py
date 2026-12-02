"""Shared compact layout for sale and interchange labels (101.6 x 76.2 mm)."""
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit

ROW_LINE_MM = 2.4
ROW_BUDGET_MM = 36


def packing_rows(items):
    """Keep every description/reference; paginate whole materials without truncating them."""
    pages=[];page=[];used=0
    for item in items:
        description=simpleSplit(item.get('description') or 'Sin descripción','Label',6.5,93.6*mm)
        reference=simpleSplit(item['annotation'],'Label',6,93.6*mm)
        height=ROW_LINE_MM*(1+len(description)+len(reference))
        if height>ROW_BUDGET_MM+.001:
            raise ValueError(f"La descripción del material {item['article']} no cabe en este packing; revisa el diseño")
        if page and used+height>ROW_BUDGET_MM+.001:pages.append(page);page=[];used=0
        page.append((item,description,reference,height));used+=height
    if page:pages.append(page)
    return pages


def packing_table(c,rows,text,columns):
    for x,label,width in columns:text(c,label,x,61,6.5,True,width=width)
    scale=getattr(c,'label_y_scale',1)
    c.setLineWidth(.3);c.line(4*mm,60*scale*mm,97.6*mm,60*scale*mm)
    y=57.5
    for item,description,reference,height in rows:
        text(c,item['article'],4,y,7.5,True,width=43)
        for x,value,width,size in item['cells']:text(c,value,x,y,size,True,width=width)
        for i,line in enumerate(description):text(c,line,4,y-ROW_LINE_MM*(i+1),6.5)
        for i,line in enumerate(reference):text(c,line,4,y-ROW_LINE_MM*(len(description)+i+1),6)
        y-=height


def detail_heading(c,title,index,total,text):
    text(c,'BERMÚDEZ ULLOA',4,72,8,True,width=39)
    text(c,title,44,72,6.5,True,width=39)
    text(c,f'{index}/{total}',85,72,7,width=12)


def detail_material(c,item,thumbnail,show_images,text,label_image):
    """Same material block in both labels; source pixels are never downsampled."""
    width=62 if show_images else 93.6
    text(c,item['article'],4,59,12,True,width=width)
    text(c,'Ref. proveedor: '+(item.get('supplier_reference') or '—'),4,55,7,width=width)
    size=8
    lines=simpleSplit(item.get('description') or 'Sin descripción','Label',size,width*mm)
    while len(lines)>3 and size>6.5:
        size-=.5;lines=simpleSplit(item.get('description') or 'Sin descripción','Label',size,width*mm)
    if len(lines)>3:
        raise ValueError(f"La descripción del material {item['article']} no cabe en la etiqueta individual")
    for i,line in enumerate(lines):text(c,line,4,51-i*3,size,width=width)
    if show_images:
        try:
            if not thumbnail:raise ValueError('Sin imagen')
            c.drawImage(label_image(thumbnail),69*mm,44*getattr(c,'label_y_scale',1)*mm,
                        28.5*mm,18*mm,preserveAspectRatio=True,anchor='c',mask='auto')
        except Exception:
            text(c,'Sin miniatura',69,51,6,width=28.5,align='center')
