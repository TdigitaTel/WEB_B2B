"""Operator-only delivery-note listing and label printing, scoped before reading EXIT."""
import logging
from datetime import date
from typing import Literal
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from .auth import require_roles, audit
from .db import get_db
from .models import User, Product, LabelUserPrinter
from .operator_permissions import delegation_scope
from .delegations import fetch_delegations
from .erp_db import fetch_customer_delivery_notes, fetch_product_image
from .config import settings
from .delivery_label_pdf import generate_pdf, packing_page_count
from .label_settings import user_config
from .account_permissions import effective_permissions

router = APIRouter(prefix='/api/v1/store/delivery-labels', tags=['Albaranes y etiquetas'])
operator = require_roles('ADMIN', 'OPERADOR_TIENDA')
logger = logging.getLogger(__name__)


class PrinterIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    movement: Literal['SALE_ORDER','INTERCHANGE_ORDER','SALE_DELIVERY','PURCHASE_ORDER','PURCHASE_DELIVERY'] = 'SALE_DELIVERY'
    printer_name: str | None = Field(None, max_length=240)
    dpi: Literal[203, 300, 600] | None = None
    show_document_images: bool | None = None


class DocumentIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    company: int = Field(gt=0)
    year: int = Field(ge=1900, le=9999)
    series: str = Field('', max_length=30)
    number: int = Field(gt=0)
    detail: bool = True
    packing: bool = True

    @model_validator(mode='after')
    def validate_job(self):
        if not (self.detail or self.packing):
            raise ValueError('Selecciona detalle, packing o ambos')
        return self


class PrintIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    documents: list[DocumentIn] = Field(min_length=1, max_length=20)


def scoped_delegations(user, db):
    allowed = delegation_scope(user, db)
    allowed = None if allowed is None else {(int(c), d) for c, d in allowed}
    return [d for d in fetch_delegations() if allowed is None or (d.company, d.code) in allowed]


@router.get('/preferences')
def get_preferences(movement: str='SALE_DELIVERY', user: User = Depends(operator), db=Depends(get_db)):
    return user_config(db,user,movement)


@router.put('/preferences')
def save_preferences(data: PrinterIn, user: User = Depends(operator), db=Depends(get_db)):
    if data.printer_name is not None:
        previous=user_config(db,user,data.movement)
        row=db.get(LabelUserPrinter,(user.id,data.movement))
        if row is None:
            row=LabelUserPrinter(user_id=user.id,movement_type=data.movement);db.add(row)
        row.printer_name=data.printer_name.strip()
        row.dpi=data.dpi or previous['dpi']
    if data.show_document_images is not None:
        db.get(User,user.id).show_delivery_note_images=data.show_document_images
    db.commit()
    return user_config(db,db.get(User,user.id),data.movement)


def scoped_document(db,user,identity):
    keys=[(d.company,d.code) for d in scoped_delegations(user,db)]
    rows=fetch_customer_delivery_notes(None,1,delegation_keys=keys,document_key=identity)
    if not rows:
        raise HTTPException(404,'Albarán no encontrado o fuera de tus delegaciones autorizadas')
    return rows[0]


@router.get('/document')
def document(company:int,year:int,series:str,number:int,user:User=Depends(operator),db=Depends(get_db)):
    try:
        row=scoped_document(db,user,(company,year,series.strip(),number))
        permissions=effective_permissions(user,db)
        if not permissions['can_view_prices']:
            from .price_visibility import protect_payload
            row=protect_payload(row,permissions,True)
        return {'document':row,'can_view_prices':permissions['can_view_prices'],
                'can_view_invoices':permissions['can_view_invoices']}
    except HTTPException:raise
    except Exception as exc:
        logger.exception('Error consultando detalle de albarán')
        raise HTTPException(503,'No se pudo consultar el albarán en EXIT') from exc


@router.get('')
def listing(document_number: str = Query('', max_length=100), date_from: date | None = None,
            date_to: date | None = None, delegation: str = Query('', max_length=80),
            page: int = Query(1, ge=1, le=10000), user: User = Depends(operator), db=Depends(get_db)):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, 'La fecha desde no puede ser posterior a hasta')
    try:
        stores = scoped_delegations(user, db)
        keys = [(d.company, d.code) for d in stores if not delegation or d.id == delegation]
        if delegation and not keys:
            raise HTTPException(403, 'Delegación no autorizada')
        rows = fetch_customer_delivery_notes(None, 26, document_number, date_from, date_to,
                                             delegation_keys=keys, offset=(page-1)*25)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception('Error consultando albaranes para etiquetas')
        raise HTTPException(503, 'No se pudieron consultar los albaranes en EXIT') from exc
    # This screen and labels never expose prices.
    clean = []
    for row in rows[:25]:
        clean.append({k: v for k, v in row.items() if k not in {'subtotal', 'tax_total', 'total', 'items'}} | {
            'items': [{k: v for k, v in item.items() if k in {'line', 'sku', 'description', 'supplier_reference', 'quantity', 'unit', 'warehouse', 'dispatch_delegation'}} for item in row['items']]})
    return {'items': clean, 'page': page, 'has_more': len(rows)>25,
            'delegations': [{'id': d.id, 'name': d.name, 'company': d.company, 'code': d.code} for d in stores]}


@router.post('/pdf')
def print_labels(data: PrintIn, user: User = Depends(operator), db=Depends(get_db)):
    try:
        config=user_config(db,user)
        copies=config['copies']
        jobs, total = [], 0
        identities = set()
        for job in data.documents:
            identity = (job.company, job.year, job.series.strip(), job.number)
            if identity in identities:
                raise HTTPException(422, 'Albarán repetido en la selección')
            identities.add(identity)
            note=scoped_document(db,user,identity)
            quantities={item['line']:copies for item in note['items']}
            count=len(note['items']) if job.detail else 0
            count+=packing_page_count(note['items']) if job.packing else 0
            total+=count*copies
            if total > 500:
                raise HTTPException(422, 'Selecciona como máximo 500 etiquetas por impresión')
            jobs.append((note, job.detail, job.packing, quantities))
        if not total:
            raise HTTPException(422, 'Selecciona al menos una etiqueta')
        thumbnails = {}
        for note, detail, _, quantities in jobs:
            if not detail or not config['show_images']: continue
            for item in note['items']:
                sku = item['sku']
                if sku in thumbnails or not quantities.get(item['line'], 1): continue
                product = db.scalar(select(Product).where(Product.sku == sku))
                image = product.image_data if product and settings.product_image_source != 'sqlserver' else None
                if not image and settings.product_image_source != 'postgres':
                    try:
                        image = fetch_product_image(sku)
                    except Exception:
                        logger.warning('Miniatura no disponible para etiqueta %s', sku)
                thumbnails[sku] = image
        pdf = generate_pdf(jobs, thumbnails, height_mm=config['height_mm'], show_images=config['show_images'], packing_copies=copies)
        audit(db, user, 'DELIVERY_LABELS_GENERATED', 'DELIVERY_NOTES', None, {'documents': [list(i) for i in sorted(identities)], 'labels': total,'configuration':config})
        db.commit()
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except Exception as exc:
        logger.exception('Error generando etiquetas de albaranes')
        raise HTTPException(503, 'No se pudieron generar las etiquetas. No se ha enviado nada a imprimir.') from exc
    return Response(pdf, media_type='application/pdf', headers={'Content-Disposition': 'inline; filename="etiquetas-albaranes.pdf"', 'Cache-Control': 'no-store', 'X-Label-Count': str(total), 'X-Label-Width':str(config['width_mm']), 'X-Label-Height':str(config['height_mm'])})
