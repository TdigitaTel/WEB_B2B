"""Shared defaults per movement; user printer overrides never change global layout/copies."""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from typing import Literal
from sqlalchemy.exc import IntegrityError
from .auth import require_roles, audit
from .db import get_db
from .models import LabelMovementSetting, LabelUserPrinter, LabelPrinterPreference, User

MOVEMENTS = {
    'SALE_ORDER': 'Pedidos de venta',
    'INTERCHANGE_ORDER': 'Pedidos de intercambio',
    'SALE_DELIVERY': 'Albaranes de venta',
    'PURCHASE_ORDER': 'Pedidos de compra',
    'PURCHASE_DELIVERY': 'Albaranes de compra',
    'LOCATION': 'Ubicaciones de almacén',
}
SIZES = {'101.6x76.2': (101.6, 76.2), '101.6x152.4': (101.6, 152.4)}
DEFAULTS = {'printer_name':'', 'dpi':203, 'label_size':'101.6x76.2', 'copies':1, 'show_images':True}
router = APIRouter(prefix='/api/v1/store/label-settings', tags=['Parámetros de etiquetas'])
manager = require_roles('ADMIN','OPERADOR_TIENDA')


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra='forbid')
    printer_name: str = Field('', max_length=240)
    dpi: Literal[203,300,600] = 203
    label_size: Literal['101.6x76.2','101.6x152.4'] = '101.6x76.2'
    copies: int = Field(1, ge=1, le=20, strict=True)
    show_images: bool = True
    version: int = Field(ge=0)


def movement_config(db, movement):
    if movement not in MOVEMENTS:
        raise HTTPException(422,'Tipo de movimiento no válido')
    row = db.get(LabelMovementSetting, movement)
    values = {**DEFAULTS, **(row.configuration if row else {})}
    if movement=='INTERCHANGE_ORDER':values['label_size']='101.6x76.2'
    width,height = SIZES[values['label_size']]
    return {**values, 'movement':movement, 'name':MOVEMENTS[movement], 'version':row.version if row else 0,
            'width_mm':width, 'height_mm':height, 'implemented':movement in {'SALE_DELIVERY','LOCATION','INTERCHANGE_ORDER','PURCHASE_DELIVERY'}}


def user_config(db, user, movement='SALE_DELIVERY'):
    general = movement_config(db,movement)
    row = db.get(LabelUserPrinter, (user.id,movement))
    # Preserve the printer chosen before per-movement configuration was introduced.
    legacy = db.get(LabelPrinterPreference,user.id) if row is None and movement=='SALE_DELIVERY' else None
    override = row if row is not None else legacy
    personal = bool(override and override.printer_name)
    return {**general, 'printer_name':override.printer_name if personal else general['printer_name'],
            'dpi':override.dpi if personal else general['dpi'], 'use_default_printer':not personal,
            'default_printer_name':general['printer_name'], 'default_dpi':general['dpi'], 'show_document_images':bool(user.show_delivery_note_images)}


@router.get('')
def listing(user:User=Depends(manager), db=Depends(get_db)):
    return {'items':[movement_config(db,key) for key in MOVEMENTS]}


@router.put('/{movement}')
def save(movement:str, data:SettingsIn, user:User=Depends(manager), db=Depends(get_db)):
    if movement not in MOVEMENTS:
        raise HTTPException(422,'Tipo de movimiento no válido')
    if movement=='INTERCHANGE_ORDER' and data.label_size!='101.6x76.2':
        raise HTTPException(422,'Los intercambios utilizan etiquetas de 101,6 × 76,2 mm')
    row = db.query(LabelMovementSetting).filter_by(movement_type=movement).with_for_update().first()
    if (row.version if row else 0)!=data.version:
        raise HTTPException(409,'Los parámetros han cambiado; actualiza antes de guardar')
    if row is None:
        row=LabelMovementSetting(movement_type=movement,version=0);db.add(row)
    row.configuration={**data.model_dump(exclude={'version'}), 'printer_name':data.printer_name.strip()}
    row.version+=1
    audit(db,user,'LABEL_MOVEMENT_SETTINGS_CHANGED','LABEL_MOVEMENT',movement,row.configuration)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(409,'Los parámetros han cambiado; actualiza antes de guardar') from exc
    return movement_config(db,movement)
