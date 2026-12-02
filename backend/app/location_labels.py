"""Read-only EXIT location labels; warehouse scope is verified on every request."""
import logging
from io import BytesIO
import re
from urllib.parse import quote
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.units import mm
from reportlab.lib.utils import simpleSplit
from .auth import require_roles, audit
from .db import get_db
from .models import User, DelegationWarehouse
from .delegations import fetch_delegations
from .delegation_warehouses import fetch_warehouses
from .operator_permissions import delegation_scope
from .erp_db import connect_sqlserver
from .label_settings import movement_config
from .delivery_label_pdf import WIDTH, text, barcode

router=APIRouter(prefix='/api/v1/store/location-labels',tags=['Etiquetas de ubicaciones'])
operator=require_roles('ADMIN','OPERADOR_TIENDA')
logger=logging.getLogger(__name__)


def components(code):
    match=re.fullmatch(r'(PL\d+)(RK\d+)(NV\d+)((?:PO|P)\d+)',code)
    return dict(zip(('aisle','rack','level','position'),match.groups())) if match else {}


def allowed_warehouses(db,user):
    warehouses=fetch_warehouses()
    scope=delegation_scope(user,db)
    if scope is None:return warehouses
    scope={(int(company),code) for company,code in scope}
    links=db.scalars(select(DelegationWarehouse)).all()
    allowed=set()
    for seat in fetch_delegations():
        if (seat.company,seat.code) not in scope:continue
        assigned=[link for link in links if (link.company_code,link.delegation_code)==(seat.company,seat.code)]
        if assigned:
            allowed.update((link.company_code,link.warehouse_code) for link in assigned if link.active and link.deleted_at is None)
        elif seat.warehouse_code:
            allowed.add((seat.company,seat.warehouse_code))
    return [warehouse for warehouse in warehouses if (warehouse['company_code'],warehouse['code']) in allowed]


def require_warehouse(db,user,company,warehouse):
    if not any((row['company_code'],row['code'])==(company,warehouse) for row in allowed_warehouses(db,user)):
        raise HTTPException(403,'No tienes acceso a este almacén')


def fetch_locations(company,warehouse,search='',page=1,codes=None):
    where='u.CodigoEmpresa=%s AND u.CodigoAlmacen=%s'
    params=[company,warehouse]
    if search:
        pattern='%'+search.replace('\\','\\\\').replace('%','\\%').replace('_','\\_').replace('[','\\[')+'%'
        where+=" AND (u.Ubicacion LIKE %s ESCAPE '\\' OR u.DescripcionUbicacion LIKE %s ESCAPE '\\')"
        params.extend([pattern,pattern])
    if codes is not None:
        if not codes:return []
        where+=' AND u.Ubicacion IN ('+','.join(['%s']*len(codes))+')'
        params.extend(codes)
    sql=f'''SELECT u.CodigoEmpresa, u.CodigoAlmacen, u.Ubicacion,
        u.DescripcionUbicacion, u.OrdenAlmacen, a.Almacen AS DescripcionAlmacen
        FROM dbo.Ubicaciones u LEFT JOIN dbo.almacenes a
          ON a.CodigoEmpresa=u.CodigoEmpresa AND a.CodigoAlmacen=u.CodigoAlmacen
        WHERE {where} ORDER BY u.OrdenAlmacen,u.Ubicacion'''
    if codes is None:sql+=f' OFFSET {(page-1)*50} ROWS FETCH NEXT 51 ROWS ONLY'
    with connect_sqlserver() as connection,connection.cursor() as cursor:
        cursor.execute(sql,tuple(params))
        rows=cursor.fetchall()
    return [{'company':int(row['CodigoEmpresa']),'warehouse':str(row['CodigoAlmacen']).strip(),
        'warehouse_name':str(row.get('DescripcionAlmacen') or '').strip(),
        'location':str(row['Ubicacion'] or '').strip(),
        'description':str(row.get('DescripcionUbicacion') or '').strip(),
        'order':row.get('OrdenAlmacen') or 0,
        **components(str(row['Ubicacion'] or '').strip())} for row in rows]


def generate_location_pdf(rows,height_mm=76.2,copies=1):
    output=BytesIO();c=Canvas(output,pagesize=(WIDTH,height_mm*mm),pageCompression=1)
    c.label_y_scale=height_mm/76.2
    c.setTitle('Etiquetas de ubicaciones')
    for row in rows:
        for _ in range(copies):
            text(c,'UBICACIÓN',4,71.5,8,True)
            text(c,f"ALMACÉN {row['warehouse']} · {row['warehouse_name'] or 'Sin descripción de almacén'}",4,66,9,True)
            parts=components(row['location'])
            if parts:
                for x,key,name in ((4,'aisle','PASILLO'),(52,'rack','RACK')):
                    text(c,name,x,58,7,width=45)
                    text(c,parts[key],x,49,22,True,width=45)
                for x,key,name in ((4,'level','NIVEL / FILA'),(52,'position','POSICIÓN / COLUMNA')):
                    text(c,name,x,42,7,width=45)
                    text(c,parts[key],x,33,22,True,width=45)
            else:
                text(c,row['location'],4,47,18,True,align='center')
            description=simpleSplit(f"Descripción: {row['description'] or 'Sin descripción'}",'Label',8,93.6*mm)
            for index,line in enumerate(description[:2]):
                if index==1 and len(description)>2:line+='…'
                text(c,line,4,26-index*3.3,8)
            payload=f"U{row['company']}/{quote(row['warehouse'],safe='')}/{quote(row['location'],safe='')}"
            barcode(c,payload,12,row['location'],height=9)
            text(c,payload,4,3.8,6,align='center')
            c.showPage()
    c.save();return output.getvalue()


class LocationKey(BaseModel):
    model_config=ConfigDict(extra='forbid')
    company:int=Field(gt=0)
    warehouse:str=Field(min_length=1,max_length=40)
    location:str=Field(min_length=1,max_length=100)
    @field_validator('warehouse','location')
    @classmethod
    def trim(cls,value):
        value=value.strip()
        if not value:raise ValueError('Indica un código')
        return value


class PrintLocations(BaseModel):
    model_config=ConfigDict(extra='forbid')
    locations:list[LocationKey]=Field(min_length=1,max_length=100)


@router.get('/options')
def options(user:User=Depends(operator),db=Depends(get_db)):
    try:return {'warehouses':allowed_warehouses(db,user),'configuration':movement_config(db,'LOCATION')}
    except Exception as exc:
        logger.exception('Error consultando almacenes para etiquetas')
        raise HTTPException(503,'No se pudieron consultar los almacenes de EXIT') from exc


@router.get('')
def listing(company:int=Query(gt=0),warehouse:str=Query(min_length=1,max_length=40),
        search:str=Query('',max_length=100),page:int=Query(1,ge=1,le=100000),user:User=Depends(operator),db=Depends(get_db)):
    try:
        require_warehouse(db,user,company,warehouse)
        rows=fetch_locations(company,warehouse,search.strip(),page)
        return {'items':rows[:50],'page':page,'has_more':len(rows)>50}
    except HTTPException:raise
    except Exception as exc:
        logger.exception('Error consultando ubicaciones de EXIT')
        raise HTTPException(503,'No se pudieron consultar las ubicaciones de EXIT') from exc


@router.post('/pdf')
def printing(data:PrintLocations,user:User=Depends(operator),db=Depends(get_db)):
    try:
        config=movement_config(db,'LOCATION');copies=config['copies']
        if len(data.locations)*copies>500:raise HTTPException(422,'Selecciona como máximo 500 etiquetas, incluidas las copias')
        keys=[(key.company,key.warehouse,key.location) for key in data.locations]
        if len(set(keys))!=len(keys):raise HTTPException(422,'Ubicación repetida en la selección')
        groups={}
        for company,warehouse,location in keys:groups.setdefault((company,warehouse),[]).append(location)
        found={}
        for (company,warehouse),codes in groups.items():
            require_warehouse(db,user,company,warehouse)
            for row in fetch_locations(company,warehouse,codes=codes):
                found[(row['company'],row['warehouse'],row['location'])]=row
        if any(key not in found for key in keys):raise HTTPException(404,'Alguna ubicación ya no existe en EXIT; actualiza la lista')
        pdf=generate_location_pdf([found[key] for key in keys],config['height_mm'],copies)
        audit(db,user,'LOCATION_LABELS_GENERATED','LOCATIONS',None,{'locations':keys,'copies':copies})
        db.commit()
        return Response(pdf,media_type='application/pdf',headers={'Content-Disposition':'inline; filename="etiquetas-ubicaciones.pdf"',
            'Cache-Control':'no-store','X-Label-Count':str(len(keys)*copies),
            'X-Label-Width':str(config['width_mm']),'X-Label-Height':str(config['height_mm'])})
    except HTTPException:raise
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    except Exception as exc:
        logger.exception('Error generando etiquetas de ubicaciones')
        raise HTTPException(503,'No se pudieron generar las etiquetas de ubicaciones') from exc
