"""Interchange list and manually selected detail/packing PDFs."""
import logging
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,model_validator
from sqlalchemy import select
from .auth import require_roles,audit
from .db import get_db
from .models import User,DelegationWarehouse,InterchangeLabelJob
from .delegations import fetch_delegations
from .location_labels import allowed_warehouses,require_warehouse
from .label_images import load_images
from .erp_db import fetch_product_image
from .label_settings import movement_config
from . import interchange_label_source as source
from .interchange_label_pdf import generate_pdf,page_count,material_items
from . import label_article_rules

router=APIRouter(prefix='/api/v1/store/interchange-labels',tags=['Etiquetas de intercambios'])
operator=require_roles('ADMIN','OPERADOR_TIENDA')
logger=logging.getLogger(__name__)


def warehouse_delegations(db):
    result={}
    links=db.scalars(select(DelegationWarehouse)).all()
    for seat in fetch_delegations():
        configured=[r for r in links if (r.company_code,r.delegation_code)==(seat.company,seat.code)]
        codes=[r.warehouse_code for r in configured if r.active and r.deleted_at is None] if configured else [seat.warehouse_code]
        for code in codes:
            if code:result.setdefault((seat.company,code),[]).append(seat)
    return result


def enrich(header,mapping):
    item=dict(header)
    for key in ('origin','destination'):
        found=mapping.get((item['company'],item[key]),[])
        if len(found)>1:raise ValueError(f"El almacén {item[key]} está vinculado a varias delegaciones; revisa su configuración")
        item[key+'_name']=found[0].name if found else f"Almacén {item[key]} (sin delegación vinculada)"
        item[key+'_delegation']=found[0].code if found else None
    if not item['origin_delegation']:raise ValueError('Vincula el almacén de origen a una delegación antes de generar etiquetas')
    return item


def job_info(job):
    return {'id':job.id,'document':job.document,'zone':job.zone,'status':job.status,'error':job.error,
        'automatic':bool(job.automatic_key),'label_count':job.label_count,'created_at':job.created_at,
        'detail':job.document.get('_label_options',{}).get('detail',True),
        'packing':job.document.get('_label_options',{}).get('packing',False)}


def create_job(db,header,lines,detail=True,packing=True,include_kardex=False):
    if not lines:return None
    if not detail and not packing:raise ValueError('Selecciona detalle, packing o ambos')
    config=movement_config(db,'INTERCHANGE_ORDER');copies=config['copies']
    document={**header,'_label_options':{'detail':detail,'packing':packing,'include_kardex':include_kardex}}
    kind='BOTH' if detail and packing else 'DETAIL' if detail else 'PACKING'
    job=InterchangeLabelJob(company_code=header['company'],warehouse_code=header['origin'],
        delegation_code=header['origin_delegation'],zone=kind,document=document,copies=copies)
    try:
        grouped=material_items(lines)
        if detail:label_article_rules.annotate(db,header['company'],grouped,sku_key='article',quantity_key='served',include_kardex=include_kardex)
        counts={line['article']:line.get('_labels',1) for line in grouped}
        units={line['article'] for line in grouped if line.get('_per_unit')}
        total=page_count(lines,detail,packing,individual_counts=counts)*copies
        if not total:raise ValueError('No hay etiquetas individuales; selecciona packing o revisa las reglas')
        if total>500:raise ValueError('Máximo 500 etiquetas, incluidas las copias')
        thumbnails=load_images(db,(line['article'] for line in grouped if counts.get(line['article'],1)),fetch_product_image) if detail and config['show_images'] else {}
        job.pdf=generate_pdf(header,lines,copies,detail=detail,packing=packing,thumbnails=thumbnails,show_images=config['show_images'],individual_counts=counts,unit_articles=units)
        job.status='PENDING';job.label_count=total
    except ValueError as exc:
        job.status='FAILED';job.error=str(exc)
    db.add(job)
    return job


@router.get('/options')
def options(user:User=Depends(operator),db=Depends(get_db)):
    try:return {'warehouses':allowed_warehouses(db,user),'configuration':movement_config(db,'INTERCHANGE_ORDER')}
    except Exception as exc:raise HTTPException(503,'No se pudieron consultar los almacenes de EXIT') from exc


@router.get('')
def listing(company:int=Query(gt=0),warehouse:str=Query(min_length=1,max_length=40),
        kind:Literal['movement','order']='movement',number:int|None=Query(None,ge=1),year:int|None=Query(None,ge=1900,le=9999),
        page:int=Query(1,ge=1,le=100000),user:User=Depends(operator),db=Depends(get_db)):
    require_warehouse(db,user,company,warehouse)
    try:
        mapping=warehouse_delegations(db)
        rows=source.fetch_headers(company,warehouse,kind,number,year,page)
        return {'items':[enrich(row,mapping) for row in rows[:50]],'has_more':len(rows)>50,'page':page}
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    except Exception as exc:
        logger.exception('Error consultando intercambios')
        raise HTTPException(503,'No se pudieron consultar los intercambios de EXIT') from exc


class PrepareIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    company:int=Field(gt=0)
    warehouse:str=Field(min_length=1,max_length=40)
    year:int=Field(ge=1900,le=9999)
    movement:int=Field(gt=0)
    movement_series:str=Field('',max_length=40)
    detail:bool=True
    packing:bool=True
    include_kardex:bool=False
    @model_validator(mode='after')
    def selected(self):
        if not (self.detail or self.packing):raise ValueError('Selecciona detalle, packing o ambos')
        return self


@router.post('/prepare')
def prepare(data:PrepareIn,user:User=Depends(operator),db=Depends(get_db)):
    require_warehouse(db,user,data.company,data.warehouse)
    try:
        rows=source.fetch_headers(data.company,data.warehouse,'movement',data.movement,data.year)
        found=[row for row in rows if row['movement_series']==data.movement_series]
        if len(found)!=1:raise HTTPException(404,'El movimiento ya no está disponible o no tiene una identidad única')
        header=enrich(found[0],warehouse_delegations(db));lines=source.fetch_lines(header)
        job=create_job(db,header,lines,detail=data.detail,packing=data.packing,include_kardex=data.include_kardex)
        jobs=[job] if job is not None else []
        if not jobs:raise HTTPException(422,'No hay materiales en este movimiento')
        db.flush()
        audit(db,user,'INTERCHANGE_LABELS_GENERATED','INTERCHANGE',str(header['movement']),{'jobs':[j.id for j in jobs],'include_kardex':data.include_kardex})
        db.commit()
        return {'items':[job_info(job) for job in jobs]}
    except HTTPException:raise
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    except Exception as exc:
        db.rollback();logger.exception('Error generando packing de intercambio')
        raise HTTPException(503,'No se pudieron generar las etiquetas del intercambio') from exc


def visible_job(db,user,job_id):
    job=db.get(InterchangeLabelJob,job_id)
    if job is None:raise HTTPException(404,'Etiqueta no encontrada')
    require_warehouse(db,user,job.company_code,job.warehouse_code)
    return job


@router.get('/queue')
def queue(page:int=Query(1,ge=1,le=100000),user:User=Depends(operator),db=Depends(get_db)):
    allowed={(w['company_code'],w['code']) for w in allowed_warehouses(db,user)}
    from sqlalchemy import or_,and_
    conditions=[and_(InterchangeLabelJob.company_code==c,InterchangeLabelJob.warehouse_code==w) for c,w in allowed]
    if not conditions:return {'items':[],'has_more':False}
    rows=db.scalars(select(InterchangeLabelJob).where(or_(*conditions),InterchangeLabelJob.status.in_(['PENDING','FAILED']))
        .order_by(InterchangeLabelJob.created_at,InterchangeLabelJob.id).offset((page-1)*50).limit(51)).all()
    return {'items':[job_info(row) for row in rows[:50]],'has_more':len(rows)>50}


@router.get('/queue/{job_id}/pdf')
def pdf(job_id:str,user:User=Depends(operator),db=Depends(get_db)):
    job=visible_job(db,user,job_id)
    if not job.pdf:raise HTTPException(409,job.error or 'El PDF no está disponible')
    return Response(job.pdf,media_type='application/pdf',headers={'Cache-Control':'no-store',
        'Content-Disposition':'inline; filename="etiquetas-intercambio.pdf"'})


@router.post('/queue/{job_id}/archive')
def archive(job_id:str,user:User=Depends(operator),db=Depends(get_db)):
    job=visible_job(db,user,job_id);job.status='ARCHIVED'
    audit(db,user,'INTERCHANGE_LABELS_ARCHIVED','LABEL_JOB',job.id,{})
    db.commit();return {'ok':True}
