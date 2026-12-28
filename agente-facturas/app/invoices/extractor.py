import io,re
from datetime import datetime
from pypdf import PdfReader

def extract_text(data:bytes, name:str)->str:
    if name.lower().endswith('.xml'):
        from defusedxml import ElementTree as ET
        root=ET.fromstring(data)
        return ' '.join((node.text or '') for node in root.iter())
    if name.lower().endswith('.pdf'):
        return '\n'.join(page.extract_text() or '' for page in PdfReader(io.BytesIO(data)).pages[:20])
    return ''

def extract_fields(text:str)->dict:
    patterns={
      'invoice_number':r'(?:factura\s*(?:n[úu]m(?:ero)?\.?|n[ºo°]\.?|#)?|invoice\s*(?:no\.?|number|#)?)\s*[:\-]?\s*([A-Z0-9][A-Z0-9/\-]{2,})',
      'tax_id':r'\b(?:[A-Z]\d{7}[A-Z0-9]|\d{8}[A-Z])\b',
      'date':r'\b(\d{2}[/-]\d{2}[/-]\d{4})\b',
      'total':r'(?:total\s*(?:factura|a pagar)?|importe\s*total)\s*[:€ ]*([\d.,]+)'
    }
    out={}
    for key,pattern in patterns.items():
        match=re.search(pattern,text,re.I)
        out[key]=match.group(1) if match and match.lastindex else (match.group(0) if match else None)
    if out['date']:
        try: out['date']=datetime.strptime(out['date'].replace('-','/'),'%d/%m/%Y').date().isoformat()
        except ValueError: out['date']=None
    return out
