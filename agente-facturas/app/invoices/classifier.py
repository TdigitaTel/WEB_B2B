import re
from pathlib import PurePosixPath

def safe_part(value:str)->str:
    cleaned=re.sub(r'[^\w .-]','-',value or '',flags=re.UNICODE).strip(' .')[:80]
    return cleaned or 'SIN_IDENTIFICAR'

def destination(fields, name):
    supplier=safe_part(fields.get('supplier') or fields.get('tax_id'))
    if supplier=='SIN_IDENTIFICAR': return '04. No identificadas',safe_part(name)
    if not fields.get('invoice_number') or not fields.get('date'):
        return '02. Pendientes de revisión',safe_part(name)
    year=fields['date'][:4]
    return str(PurePosixPath('01. Procesadas')/supplier/year),safe_part(fields['date']+'_'+fields['invoice_number']+'_'+name)
