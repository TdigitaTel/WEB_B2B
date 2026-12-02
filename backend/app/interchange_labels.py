"""Interchange packing, policies and durable browser-print queue."""
import hashlib
import json
import logging
from typing import Literal
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from pydantic import BaseModel,ConfigDict,Field,model_validator
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from .auth import require_roles,audit
from .db import get_db
from .models import User,DelegationWarehouse,InterchangeLabelPolicy,InterchangeLabelJob
from .delegations import fetch_delegations
from .location_labels import allowed_warehouses,require_warehouse
from .operator_permissions import delegation_scope
from .label_settings import movement_config
from . import interchange_label_source as source
from .interchange_label_pdf import generate_pdf,page_count

router=APIRouter(prefix='/api/v1/store/interchange-labels',tags=['Etiquetas de intercambios'])
settings_router=APIRouter(prefix='/api/v1/store/label-settings/interchanges',tags=['Parámetros de intercambios'])
operator=require_roles('ADMIN','OPERADOR_TIENDA')
logger=logging.getLogger(__name__)


def seats(db,user):
    scope=delegation_scope(user,db)
    return [seat for seat in fetch_delegations() if scope is None or (str(seat.company),seat.code) in scope]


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


def policy(db,company,delegation,zone,locked=False):
    row=(db.scalar(select(InterchangeLabelPolicy).where(InterchangeLabelPolicy.company_code==company,
        InterchangeLabelPolicy.delegation_code==delegation,InterchangeLabelPolicy.zone==zone).with_for_update().execution_options(populate_existing=True))
        if locked else db.get(InterchangeLabelPolicy,(company,delegation,zone)))
    # Preserve the old automatic setting, but source no longer splits documents.
    legacy=[]
    if row is None and zone in ('DETAIL','PACKING'):
        legacy=[r for z in ('KARDEX','SGA') if (r:=db.get(InterchangeLabelPolicy,(company,delegation,z))) is not None and r.deleted_at is None]
    return {'company':company,'delegation':delegation,'zone':zone,'enabled':row.enabled if row else (len(legacy)<2 or any(r.enabled for r in legacy)) if legacy else True,
        'automatic':row.automatic if row else any(r.enabled and r.automatic for r in legacy),'version':row.version if row else 0}



def job_info(job):
    return {'id':job.id,'document':job.document,'zone':job.zone,'status':job.status,'error':job.error,
        'automatic':bool(job.automatic_key),'label_count':job.label_count,'created_at':job.created_at,
        'detail':job.document.get('_label_options',{}).get('detail',True),
        'packing':job.document.get('_label_options',{}).get('packing',False)}


def automatic_key(header,zone):
    identity=[header[k] for k in ('company','year','movement_series','movement')]+[zone]
    return hashlib.sha256(json.dumps(identity,ensure_ascii=True,separators=(',',':')).encode()).hexdigest()


def create_job(db,header,lines,detail=True,packing=True,automatic=False):
    if not lines:return None
    formats={}
    for kind,requested in (('DETAIL',detail),('PACKING',packing)):
        config=policy(db,header['company'],header['origin_delegation'],kind,locked=True)
        formats[kind]=bool(requested and config['enabled'] and (not automatic or config['automatic']))
    detail,packing=formats['DETAIL'],formats['PACKING']
    if not detail and not packing:return None
    key=automatic_key(header,'DOCUMENT_V2') if automatic else None
    if key and db.scalar(select(InterchangeLabelJob).where(InterchangeLabelJob.automatic_key==key)):return None
    copies=movement_config(db,'INTERCHANGE_ORDER')['copies']
    document={**header,'_label_options':{'detail':detail,'packing':packing}}
    kind='BOTH' if detail and packing else 'DETAIL' if detail else 'PACKING'
    job=InterchangeLabelJob(company_code=header['company'],warehouse_code=header['origin'],
        delegation_code=header['origin_delegation'],zone=kind,document=document,automatic_key=key,copies=copies)
    try:
        job.pdf=generate_pdf(header,lines,copies,detail=detail,packing=packing)
        job.status='PENDING';job.label_count=page_count(lines,detail,packing)*copies
    except ValueError as exc:
        job.status='FAILED';job.error=str(exc)
    db.add(job)
    return job


class PolicyIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    company:int=Field(gt=0)
    delegation:str=Field(min_length=1,max_length=40)
    zone:Literal['DETAIL','PACKING']
    enabled:bool
    automatic:bool
    version:int=Field(ge=0)


@settings_router.get('')
def policies(user:User=Depends(operator),db=Depends(get_db)):
    try:
        return {'items':[{**policy(db,s.company,s.code,z),'name':s.name} for s in seats(db,user) for z in ('DETAIL','PACKING')]}
    except Exception as exc:
        logger.exception('Error consultando delegaciones de etiquetas')
        raise HTTPException(503,'No se pudieron consultar las delegaciones de EXIT') from exc


@settings_router.put('')
def save_policy(data:PolicyIn,user:User=Depends(operator),db=Depends(get_db)):
    if not any((s.company,s.code)==(data.company,data.delegation) for s in seats(db,user)):
        raise HTTPException(403,'No tienes acceso a esta delegación')
    row=db.scalar(select(InterchangeLabelPolicy).where(InterchangeLabelPolicy.company_code==data.company,
        InterchangeLabelPolicy.delegation_code==data.delegation,InterchangeLabelPolicy.zone==data.zone).with_for_update())
    if (row.version if row else 0)!=data.version:raise HTTPException(409,'La configuración ha cambiado; actualiza antes de guardar')
    if data.automatic and not data.enabled:raise HTTPException(422,'Activa este formato antes de habilitar la generación automática')
    if row is None:
        row=InterchangeLabelPolicy(company_code=data.company,delegation_code=data.delegation,zone=data.zone,version=0);db.add(row)
    row.enabled=data.enabled;row.automatic=data.automatic;row.version+=1
    audit(db,user,'INTERCHANGE_LABEL_POLICY_CHANGED','DELEGATION',data.delegation,data.model_dump())
    try:db.commit()
    except IntegrityError as exc:
        db.rollback();raise HTTPException(409,'La configuración ha cambiado; actualiza antes de guardar') from exc
    return policy(db,data.company,data.delegation,data.zone)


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
        job=create_job(db,header,lines,detail=data.detail,packing=data.packing)
        jobs=[job] if job is not None else []
        if not jobs:raise HTTPException(422,'No hay materiales o los formatos seleccionados están desactivados en esta delegación')
        db.flush()
        audit(db,user,'INTERCHANGE_LABELS_GENERATED','INTERCHANGE',str(header['movement']),{'jobs':[j.id for j in jobs]})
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
