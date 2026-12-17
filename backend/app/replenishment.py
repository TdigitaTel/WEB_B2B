"""API de simulación de reposición. Nunca genera outbox ni escribe en EXIT."""
from copy import deepcopy
import hashlib
import io
import json
import logging
import math
from datetime import date, datetime
from types import SimpleNamespace
from typing import Literal
from zoneinfo import ZoneInfo
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import get_column_letter
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select, func, or_, case
from sqlalchemy.orm import Session
from .auth import require_roles
from .db import get_db
from .category_visibility import hidden_areas, hidden_codes, visible_catalog_codes, unclassified_area_ids, UNCLASSIFIED_CODE
from .models import (AuditEvent, MaterialArea, MaterialFamily, MaterialSubfamily, MaterialProductType, Product,
    ReplenishmentPolicy as Policy, ReplenishmentScenario as Scenario, ReplenishmentResult as Result,
    ReplenishmentAdjustment as Adjustment, ReplenishmentSettings as ModuleSettings,
    ReplenishmentJob as Job, ReplenishmentBatch as Batch, User)
from .replenishment_engine import Parameters, PRECEDENCE, prepare_context, calculate_article, annotate_central, summarize, rounded_dispatch, quantity_comparison, ConsumptionBasis, selected_basis, calculate_all_bases, annotate_all_bases, consumption_analysis_label, demand_statistics, history_statistics
from .replenishment_alerts import with_stock_alert, stock_alert_expression
from .replenishment_source import DELEGATIONS, CALCULATION_DELEGATIONS, MAX_ARTICLES, HARD_MAX_ARTICLES, read_replenishment_source

operator=require_roles('ADMIN','OPERADOR_TIENDA')
router=APIRouter(prefix='/api/v1/store/replenishment',tags=['replenishment'],dependencies=[Depends(operator)])
logger=logging.getLogger(__name__)

def today():return datetime.now(ZoneInfo('Europe/Madrid')).date()

def validate_parameters(patch):
    try:Parameters.model_validate({**Parameters().model_dump(),**patch})
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    return patch

class Filters(BaseModel):
    date_from: date = date(2026,1,1)
    date_to: date = Field(default_factory=today)
    delegations: list[Literal['00','01','02','04','05']] = Field(default_factory=lambda:list(DELEGATIONS),min_length=1,max_length=5)
    area_id:int|None=None
    family_id:int|None=None
    subfamily_id:int|None=None
    type_id:int|None=None
    skus:list[str]=Field(default_factory=list,max_length=HARD_MAX_ARTICLES)
    @model_validator(mode='after')
    def dates(self):
        if self.date_from>self.date_to or self.date_to>today() or (self.date_to-self.date_from).days>1095:
            raise ValueError('El periodo debe terminar como máximo hoy y abarcar entre 1 y 1.096 días')
        self.delegations=list(dict.fromkeys(self.delegations))
        self.skus=list(dict.fromkeys(code.strip() for code in self.skus if code.strip()))
        if any(len(code)>50 for code in self.skus):raise ValueError('Código de artículo demasiado largo')
        return self

class PolicyInput(BaseModel):
    scope:Literal['GLOBAL','AREA','FAMILY','SUBFAMILY','TYPE','DELEGATION','ARTICLE_DELEGATION']
    scope_key:str=Field(min_length=1,max_length=100)
    parameters:dict=Field(default_factory=dict)
    active:bool=True

class RunInput(BaseModel):
    all_consumption_bases:bool=False
    sequential_delegations:bool=False
    filters:Filters=Field(default_factory=Filters)
    temporary_parameters:dict=Field(default_factory=dict)
    source_id:str|None=None
    preview_only:bool=False

class RecalculateInput(BaseModel):
    parameters:dict=Field(default_factory=dict)

class AdjustmentInput(BaseModel):
    parameters:dict=Field(default_factory=dict)
    quantity:float|None=Field(None,ge=0,le=1e9,allow_inf_nan=False)
    excluded:bool=False
    reason:str=Field(min_length=3,max_length=500)
    expected_version:int=Field(ge=1)

def policy_payload(row):
    return {'id':row.id,'scope':row.scope,'scope_key':row.scope_key,'parameters':row.parameters,'active':row.active}

def scenario_or_404(db,public_id,lock=False):
    query=select(Scenario).where(Scenario.public_id==public_id)
    if lock:query=query.with_for_update()
    row=db.scalar(query)
    if not row:raise HTTPException(404,'Simulación no encontrada')
    ensure_published(db,row.id)
    return row

def ensure_published(db,scenario_id):
    status=db.scalar(select(Job.status).where(Job.scenario_id==scenario_id))
    if status and status!='COMPLETED':raise HTTPException(409,'El cálculo todavía no está completo. Consulta su progreso.')

def result_or_404(db,scenario,result_id):
    row=db.scalar(select(Result).where(Result.id==result_id,Result.scenario_id==scenario.id))
    if not row:raise HTTPException(404,'Artículo de simulación no encontrado')
    return row

def audit(db,user,action,entity,metadata):
    db.add(AuditEvent(user_id=user.id,action=action,entity_type='REPLENISHMENT',entity_id=str(entity),metadata_json=metadata))

def scenario_payload(row):
    return {'id':row.public_id,'name':row.name,'saved':row.saved,'version':row.version,'created_at':row.created_at,
        'captured_at':row.source_snapshot['captured_at'],'extraction_started_at':row.source_snapshot.get('extraction_started_at'),'source_fingerprint':row.source_fingerprint,
        'consumption_bases':row.source_snapshot.get('consumption_bases',[row.temporary_parameters.get('consumption_basis','MEAN')]),'filters':row.filters,'temporary_parameters':row.temporary_parameters,'summary':row.summary,
        'article_limit':row.source_snapshot.get('article_limit',5000),'source_articles':row.source_snapshot.get('source_articles',len(row.source_snapshot['articles'])),'read_only_exit':True,
        'source_notes':['Stock transferible Almeiras = stock físico − comprometido − reserva de consumo; no incluye entradas pendientes.',
            'Ventas: empresa 1. La vista de stock se usa con el alcance indicado, sin campo de empresa.',
            'Ventas del periodo elegido y stock consultado en la extracción; no se reconstruye stock histórico.',
            'La clave documental completa es empresa, ejercicio, serie y número. Los cálculos anteriores necesitan una nueva extracción para aplicar correcciones de unión.']}

def scenario_metadata(db,scenario_id):
    """Metadata only: never fetch the full EXIT snapshot to restore a saved screen."""
    fields=('public_id','name','saved','version','created_at','source_fingerprint','filters','temporary_parameters','summary')
    source=Scenario.source_snapshot
    row=db.execute(select(*(getattr(Scenario,key) for key in fields),
        source['captured_at'].as_string().label('captured_at'),
        source['extraction_started_at'].as_string().label('extraction_started_at'),
        source['consumption_bases'].label('consumption_bases'),
        source['article_limit'].as_integer().label('article_limit'),
        func.coalesce(source['source_articles'].as_integer(),func.json_array_length(source['articles'])).label('source_articles'))
        .where(Scenario.id==scenario_id)).mappings().one_or_none()
    if row is None:return None
    snapshot={key:row[key] for key in ('captured_at','extraction_started_at','consumption_bases','article_limit','source_articles') if row[key] is not None}
    snapshot['articles']=[]
    return scenario_payload(SimpleNamespace(**{key:row[key] for key in fields},source_snapshot=snapshot))


class SettingsInput(BaseModel):
    article_limit:int=Field(ge=1,le=HARD_MAX_ARTICLES)

def module_settings(db):
    row=db.get(ModuleSettings,1)
    return {'article_limit':row.article_limit if row else MAX_ARTICLES,'maximum_article_limit':HARD_MAX_ARTICLES}

@router.get('/settings')
def read_settings(db:Session=Depends(get_db)):
    return module_settings(db)

@router.put('/settings')
def save_settings(body:SettingsInput,db:Session=Depends(get_db),user:User=Depends(operator)):
    previous=module_settings(db)
    row=db.get(ModuleSettings,1)
    if row is None:
        row=ModuleSettings(id=1);db.add(row)
    row.article_limit=body.article_limit;row.updated_by=user.id
    audit(db,user,'REPLENISHMENT_SETTINGS_SAVED','1',{'previous':previous,'article_limit':body.article_limit})
    db.commit();return module_settings(db)

@router.get('/options')
def options(db:Session=Depends(get_db)):
    result={'server_date':today().isoformat(),'delegations':[{'code':key,'name':value} for key,value in CALCULATION_DELEGATIONS.items()],
        'defaults':Parameters().model_dump(),'precedence':PRECEDENCE,**module_settings(db)}
    visible_areas=select(MaterialArea.id).where(MaterialArea.id.not_in(hidden_areas(db)),
        MaterialArea.id.not_in(unclassified_area_ids(db)) | (MaterialArea.code==UNCLASSIFIED_CODE))
    visible_families=select(MaterialFamily.id).where(MaterialFamily.area_id.in_(visible_areas))
    visible_subfamilies=select(MaterialSubfamily.id).where(MaterialSubfamily.family_id.in_(visible_families))
    for key,model,parent in [('areas',MaterialArea,None),('families',MaterialFamily,'area_id'),
        ('subfamilies',MaterialSubfamily,'family_id'),('types',MaterialProductType,'subfamily_id')]:
        condition={'areas':MaterialArea.id.in_(visible_areas),'families':MaterialFamily.area_id.in_(visible_areas),
            'subfamilies':MaterialSubfamily.family_id.in_(visible_families),'types':MaterialProductType.subfamily_id.in_(visible_subfamilies)}[key]
        result[key]=[{'id':row.id,'code':row.code,'name':row.name,**({parent:getattr(row,parent)} if parent else {})}
            for row in db.scalars(select(model).where(condition).order_by(model.name)).all()]
    return result

@router.get('/policies')
def policies(db:Session=Depends(get_db)):
    return [policy_payload(row) for row in db.scalars(select(Policy).order_by(Policy.scope,Policy.scope_key)).all()]

@router.put('/policies')
def save_policy(body:PolicyInput,db:Session=Depends(get_db),user:User=Depends(operator)):
    validate_parameters(body.parameters)
    key=body.scope_key.strip()
    models={'AREA':MaterialArea,'FAMILY':MaterialFamily,'SUBFAMILY':MaterialSubfamily,'TYPE':MaterialProductType}
    if body.scope=='GLOBAL':key='*'
    elif body.scope in models and (not key.isdigit() or not db.get(models[body.scope],int(key))):
        raise HTTPException(422,'Clasificación no encontrada')
    elif body.scope=='DELEGATION' and key not in CALCULATION_DELEGATIONS:raise HTTPException(422,'Delegación no admitida')
    elif body.scope=='ARTICLE_DELEGATION' and (len(key.rsplit('|',1))!=2 or key.rsplit('|',1)[1] not in CALCULATION_DELEGATIONS or not key.rsplit('|',1)[0]):
        raise HTTPException(422,'Utiliza código de artículo|delegación, por ejemplo 03009|02')
    row=db.scalar(select(Policy).where(Policy.scope==body.scope,Policy.scope_key==key).with_for_update())
    previous=policy_payload(row) if row else None
    if row is None:
        row=Policy(scope=body.scope,scope_key=key,updated_by=user.id);db.add(row)
    row.parameters=body.parameters;row.active=body.active;row.updated_by=user.id
    db.flush();audit(db,user,'REPLENISHMENT_POLICY_SAVED',row.id,{'previous':previous,'new':policy_payload(row)})
    db.commit();return policy_payload(row)

def selected_product_codes(db,filters):
    query=select(Product.sku)
    for key,column in [('area_id',Product.material_area_id),('family_id',Product.material_family_id),
                       ('subfamily_id',Product.material_subfamily_id),('type_id',Product.material_product_type_id)]:
        if getattr(filters,key) is not None:
            if key=='area_id' and db.scalar(select(MaterialArea.code).where(MaterialArea.id==filters.area_id))==UNCLASSIFIED_CODE:
                query=query.where(or_(Product.material_area_id.is_(None),Product.material_area_id.in_(unclassified_area_ids(db))))
            else:query=query.where(column==getattr(filters,key))
    selected=list(db.scalars(query).all()) if any(getattr(filters,key) is not None for key in ('area_id','family_id','subfamily_id','type_id')) else None
    if filters.skus:selected=filters.skus if selected is None else sorted(set(selected).intersection(filters.skus))
    return visible_catalog_codes(db,selected)

def classified_source(db,filters):
    selected=selected_product_codes(db,filters)
    limit=min(1000,module_settings(db)['article_limit'])
    source=read_replenishment_source(filters.date_from,filters.date_to,selected,limit,hidden_codes(db) if selected is None else [])
    source['article_limit']=limit
    return enrich_source(db,source)

def enrich_source(db,source):
    codes=[row['sku'] for row in source['articles']]
    rows=[]
    for offset in range(0,len(codes),1000):
        rows.extend(db.execute(select(Product.sku,Product.material_area_id,Product.material_family_id,
            Product.material_subfamily_id,Product.material_product_type_id).where(Product.sku.in_(codes[offset:offset+1000]))).all())
    metadata={row[0]:dict(zip(('area_id','family_id','subfamily_id','type_id'),row[1:])) for row in rows}
    names={key:{row.id:row.name for row in db.scalars(select(model)).all()} for key,model in
        [('area',MaterialArea),('family',MaterialFamily),('subfamily',MaterialSubfamily),('type',MaterialProductType)]}
    for article in source['articles']:
        article.update(metadata.get(article['sku'],{}))
        for key in names:article[key]=names[key].get(article.get(key+'_id'))
    return source

def job_payload(db,row):
    result=scenario_metadata(db,row.scenario_id) if row.status=='COMPLETED' else None
    progress=100 if row.status=='COMPLETED' else min(99,int(row.processed_articles*100/max(1,row.total_articles)))
    return {'id':row.public_id,'status':row.status,'phase':row.phase,'progress':progress,
        'total_articles':row.total_articles,'processed_articles':row.processed_articles,
        'total_batches':row.total_batches,'completed_batches':row.completed_batches,'batch_size':1000,
        'started_at':row.started_at,'finished_at':row.finished_at,'error':row.error,'result':result,
        'sequential_delegations':row.request.get('sequential_delegations',False),'filters':row.request['filters'],'temporary_parameters':row.request['temporary_parameters']}

@router.post('/jobs',status_code=202)
def enqueue(body:RunInput,db:Session=Depends(get_db),user:User=Depends(operator)):
    validate_parameters(body.temporary_parameters)
    if body.preview_only:
        raise HTTPException(422,'La vista previa no está disponible en el cálculo por bloques.')
    if body.source_id:
        if body.all_consumption_bases or body.sequential_delegations:
            raise HTTPException(422,'Solicita un criterio por vez al reutilizar un cálculo guardado.')
        source=scenario_or_404(db,body.source_id)
        requested=body.filters.model_dump(mode='json')
        same_filters={k:v for k,v in requested.items() if k!='delegations'}=={k:v for k,v in source.filters.items() if k!='delegations'}
        if not source.source_snapshot.get('batched') or not same_filters or not set(requested['delegations']).issubset(source.filters['delegations']):
            raise HTTPException(422,'Para reutilizar el histórico conserva las delegaciones y filtros del cálculo original.')
        if source.temporary_parameters | {'consumption_basis':body.temporary_parameters.get('consumption_basis','MEAN')} != body.temporary_parameters:
            raise HTTPException(422,'Para reutilizar el histórico conserva los parámetros del cálculo original.')
    # Comparables require the complete population; the current simple calculation never uses them.
    if body.temporary_parameters.get('simple_formula') is not True:
        raise HTTPException(422,'El cálculo por bloques utiliza la fórmula simple visible de reposición.')
    db.scalar(select(User).where(User.id==user.id).with_for_update())
    existing=db.scalar(select(Job).where(Job.created_by==user.id,Job.status.in_(['QUEUED','RUNNING'])).order_by(Job.id))
    if existing:return job_payload(db,existing)
    row=Job(created_by=user.id,request=body.model_dump(mode='json'),article_limit=module_settings(db)['article_limit'])
    db.add(row);db.flush()
    audit(db,user,'REPLENISHMENT_QUEUED',row.public_id,{'batch_size':1000,'article_limit':row.article_limit})
    db.commit();return job_payload(db,row)

@router.get('/jobs/current')
def current_job(db:Session=Depends(get_db),user:User=Depends(operator)):
    latest=db.scalar(select(Job).where(Job.created_by==user.id).order_by(Job.id.desc()).limit(1))
    completed=db.scalar(select(Job).where(Job.created_by==user.id,Job.status=='COMPLETED').order_by(Job.id.desc()).limit(1))
    job=job_payload(db,latest) if latest else None
    return {'job':job,'latest_result':(job['result'] if latest and latest.id==completed.id else scenario_metadata(db,completed.scenario_id)) if completed else None}

@router.get('/jobs/{job_id}')
def read_job(job_id:str,db:Session=Depends(get_db),user:User=Depends(operator)):
    row=db.scalar(select(Job).where(Job.public_id==job_id,Job.created_by==user.id))
    if not row:raise HTTPException(404,'Cálculo no encontrado')
    return job_payload(db,row)

@router.post('/simulations',status_code=201)
def run_simulation(body:RunInput,db:Session=Depends(get_db),user:User=Depends(operator)):
    validate_parameters(body.temporary_parameters)
    filters=body.filters.model_dump(mode='json')
    if body.source_id:
        base=scenario_or_404(db,body.source_id)
        if base.filters!=filters:raise HTTPException(422,'Para reutilizar datos conserva los filtros originales o actualiza la extracción')
        source=base.source_snapshot
        if source.get('batched'):raise HTTPException(422,'Para repetir un cálculo por bloques utiliza /jobs.')
    else:
        try:source=classified_source(db,body.filters)
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc
        except Exception as exc:
            logger.exception('Error leyendo fuentes de reposición EXIT')
            raise HTTPException(503,'No se pudieron leer las fuentes EXIT indicadas. Revisa el registro de la API y la conexión') from exc
    if len(source['articles'])>1000:
        raise HTTPException(422,'Para más de 1.000 artículos utiliza el cálculo por bloques (/jobs).')
    source={**source,'consumption_bases':(['MEAN','MEDIAN','MODE'] if body.all_consumption_bases else [body.temporary_parameters.get('consumption_basis','MEAN')])}
    snapshots=[]  # El cálculo simple usa exclusivamente los parámetros visibles enviados.
    fingerprint=hashlib.sha256(json.dumps(source,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    scenario=Scenario(created_by=user.id,source_snapshot=source,source_fingerprint=fingerprint,filters=filters,
        policies_snapshot=snapshots,temporary_parameters=body.temporary_parameters,summary={})
    db.add(scenario);db.flush()
    results=[]
    if not body.preview_only:
        try:
            if body.all_consumption_bases:
                results=calculate_all_bases(source,body.filters.delegations,snapshots,body.temporary_parameters)
            else:
                context=prepare_context(source,body.filters.delegations,snapshots,body.temporary_parameters)
                results=[calculate_article(article,delegation,context) for article in source['articles'] for delegation in body.filters.delegations]
        except ValueError as exc:raise HTTPException(422,f'Parámetros incompatibles al resolver políticas: {exc}') from exc
        annotate_central(results,source);scenario.summary=summarize(results)
        db.add_all([Result(scenario_id=scenario.id,sku=row['sku'],delegation=row['delegation'],payload=row) for row in results])
    audit(db,user,'REPLENISHMENT_SIMULATED',scenario.public_id,{'preview_only':body.preview_only,'source_fingerprint':fingerprint})
    if not body.preview_only:
        from .replenishment_saved import publish_calculations
        publish_calculations(db,scenario)
    db.commit();return scenario_payload(scenario)

class ResultFilters(BaseModel):
    consumption_basis:ConsumptionBasis|None=None
    delegation:Literal['00','01','02','04','05']|None=None
    q:str=Field(default='',max_length=200)
    alerts_only:bool=False
    needed_only:bool=False
    central_only:bool=False
    central_coverage:Literal['ALL','COVERED','UNCOVERED','UNKNOWN']='ALL'
    stock_alert:Literal['ALL','ATTENTION','NO_STOCK','INSUFFICIENT','UNKNOWN']='ALL'
    overstock_only:bool=False
    consumption:Literal['ALL','WITH','WITHOUT']='ALL'
    minimum_monthly_consumption:float=Field(0,ge=0,le=1e9,allow_inf_nan=False)
    maximum_monthly_consumption:float|None=Field(None,ge=0,le=1e9,allow_inf_nan=False)
    exceptionality_flags:str=Field('',max_length=100,pattern=r'^(?:(?:HIGH|MEDIUM|LOW|UNKNOWN)(?:,(?:HIGH|MEDIUM|LOW|UNKNOWN))*)?$')
    sort:Literal['sku','description','delegation','stock','incoming','outgoing','inventory_position','monthly_mean','exceptionality','minimum_stock','replenishment_point','maximum_stock','quantity_without_multiple','quantity_with_exit_multiple','exit_multiple','central_available','central_physical_available','alerts','coverage','quantity']='sku'
    descending:bool=False


def basis_expression(payload,basis=None):
    if basis is None:return payload
    variant=payload['consumption_variants'][basis]
    return case((variant['consumption_basis'].as_string()==basis,variant),else_=payload)


def filter_payload():
    return func.coalesce(Result.filter_data,Result.payload)


def filtered_results(scenario_id,filters):
    if filters.maximum_monthly_consumption is not None and filters.maximum_monthly_consumption<filters.minimum_monthly_consumption:
        raise HTTPException(422,'El consumo mensual máximo debe ser mayor o igual que el mínimo.')
    payload=basis_expression(filter_payload(),filters.consumption_basis)
    q=filters.q;alerts_only=filters.alerts_only;needed_only=filters.needed_only
    central_only=filters.central_only;overstock_only=filters.overstock_only;consumption=filters.consumption
    query=select(Result).where(Result.scenario_id==scenario_id)
    if filters.consumption_basis:query=query.where(func.coalesce(payload['consumption_basis'].as_string(),'MEAN')==filters.consumption_basis)
    if filters.delegation:query=query.where(Result.delegation==filters.delegation)
    if q:
        query=query.where(or_(func.lower(Result.sku).contains(q.lower(),autoescape=True),
            func.lower(payload['description'].as_string()).contains(q.lower(),autoescape=True)))
    if alerts_only:query=query.where(func.json_array_length(payload['recommendations'])>0)
    if needed_only:query=query.where(payload['final_quantity'].as_float()>0)
    if central_only:query=query.where(payload['central_can_supply'].as_boolean().is_(True))
    if filters.central_coverage!='ALL':
        # Coverage describes transfers to branches, never Almeiras supplying itself.
        original=basis_expression(Result.payload,filters.consumption_basis)
        need=func.coalesce(payload['quantity_without_multiple'].as_float(),original['quantity_without_multiple'].as_float(),
            payload['final_quantity'].as_float(),original['final_quantity'].as_float())
        alarm=stock_alert_expression(payload,original,Result.delegation)
        query=query.where(Result.delegation!='00',need>0,original['manually_excluded'].as_boolean().is_not(True))
        if filters.central_coverage=='COVERED':query=query.where(alarm=='NONE')
        elif filters.central_coverage=='UNCOVERED':query=query.where(alarm.in_(['NO_STOCK','INSUFFICIENT']))
        else:query=query.where(alarm=='UNKNOWN')
    if filters.stock_alert!='ALL':
        alarm=stock_alert_expression(payload,basis_expression(Result.payload,filters.consumption_basis),Result.delegation)
        query=query.where(alarm.in_(['NO_STOCK','INSUFFICIENT']) if filters.stock_alert=='ATTENTION' else alarm==filters.stock_alert)
    if overstock_only:query=query.where(payload['overstock'].as_boolean().is_(True))
    if filters.minimum_monthly_consumption>0 or filters.maximum_monthly_consumption is not None:
        monthly=func.coalesce(payload['monthly_mean'].as_float(),payload['daily_mean'].as_float()*30)
        query=query.where(monthly>=filters.minimum_monthly_consumption)
        if filters.maximum_monthly_consumption is not None:query=query.where(monthly<=filters.maximum_monthly_consumption)
    if filters.exceptionality_flags:
        # Older saved projections lack this small field: read only their stored level.
        original=basis_expression(Result.payload,filters.consumption_basis)
        level=func.coalesce(payload['exceptionality_level'].as_string(),original['exceptionality']['level'].as_string(),'NOT_ANALYZED')
        flags=set(filters.exceptionality_flags.split(','))
        conditions=[level.in_(sorted(flags-{'UNKNOWN'}))] if flags-{'UNKNOWN'} else []
        if 'UNKNOWN' in flags:conditions.append(level.not_in(['HIGH','MEDIUM','LOW']))
        query=query.where(or_(*conditions))
    if consumption=='WITHOUT':query=query.where(payload['total_demand'].as_float()<=0)
    if consumption=='WITH':query=query.where(payload['total_demand'].as_float()>0)
    return query


def ordered_results(query,sort,descending,basis=None):
    payload=basis_expression(filter_payload(),basis)
    original=basis_expression(Result.payload,basis)
    def numeric(key):return func.coalesce(payload[key].as_float(),original[key].as_float())
    level=func.coalesce(payload['exceptionality_level'].as_string(),original['exceptionality']['level'].as_string())
    orders={'sku':Result.sku,'description':func.lower(func.coalesce(payload['description'].as_string(),original['description'].as_string())),
        'delegation':Result.delegation,'quantity':numeric('final_quantity'),'coverage':numeric('coverage_days'),
        'alerts':func.json_array_length(payload['recommendations']),
        'exceptionality':case((level=='LOW',1),(level=='MEDIUM',2),(level=='HIGH',3),else_=None)}
    orders.update({key:numeric(key) for key in ('stock','incoming','outgoing','inventory_position','minimum_stock','replenishment_point','maximum_stock','quantity_with_exit_multiple','exit_multiple','central_available','central_physical_available')})
    orders['monthly_mean']=func.coalesce(numeric('monthly_mean'),numeric('daily_mean')*30)
    orders['quantity_without_multiple']=func.coalesce(numeric('quantity_without_multiple'),numeric('final_quantity'))
    order=orders[sort]
    return query.order_by((order.desc() if descending else order.asc()).nulls_last(),Result.sku,Result.delegation,Result.id)



def result_summary(db,query,full=False,basis=None):
    # Do not project the full historical payload into the aggregate subquery.
    data=query.with_only_columns(Result.sku,filter_payload().label("filter_data"),stock_alert_expression(basis_expression(filter_payload(),basis),basis_expression(Result.payload,basis),Result.delegation).label("stock_alert_code")).subquery()
    payload=basis_expression(data.c.filter_data,basis)
    count_if=lambda condition:func.coalesce(func.sum(case((condition,1),else_=0)),0)
    columns=[func.count().label('article_delegations'),func.count(func.distinct(data.c.sku)).label('articles_analyzed'),
        count_if(payload['final_quantity'].as_float()>0).label('to_replenish'),
        count_if(payload['central_can_supply'].as_boolean().is_(True)).label('central_covered'),
        count_if(payload['overstock'].as_boolean().is_(True)).label('overstock'),
        count_if(payload['total_demand'].as_float()<=0).label('without_movement'),
        count_if(data.c.stock_alert_code=='NO_STOCK').label('central_no_stock'),
        count_if(data.c.stock_alert_code=='INSUFFICIENT').label('central_insufficient'),
        count_if(data.c.stock_alert_code.in_(['NO_STOCK','INSUFFICIENT'])).label('central_attention'),
        count_if(data.c.stock_alert_code=='UNKNOWN').label('central_unknown')]
    reference=func.coalesce(payload['daily_reference'].as_float(),payload['daily_mean'].as_float())
    if full:columns.extend([
        func.coalesce(func.sum(payload['final_quantity'].as_float()),0).label('units_proposed'),
        count_if(payload['irregular'].as_boolean().is_(True)).label('irregular'),
        func.coalesce(func.sum(func.json_array_length(payload['recommendations'])),0).label('alerts'),
        func.coalesce(func.sum(payload['target_stock'].as_float()),0).label('target_stock'),
        func.coalesce(func.avg(case((reference>0,payload['target_stock'].as_float()/func.nullif(reference,0)),else_=None)),0).label('average_coverage_days')])
    row=db.execute(select(*columns)).mappings().one()
    return dict(row)


def result_scenario(db,public_id):
    row=db.execute(select(Scenario.id,Scenario.public_id,Scenario.version,Scenario.filters,Scenario.temporary_parameters,
        Scenario.policies_snapshot,Scenario.source_fingerprint,Scenario.source_snapshot['captured_at'].as_string().label('captured_at'))
        .where(Scenario.public_id==public_id)).one_or_none()
    if row is None:raise HTTPException(404,'Cálculo no encontrado')
    ensure_published(db,row.id)
    return row


@router.get('/simulations/{scenario_id}/results')
def results(scenario_id:str,filters:ResultFilters=Depends(),page:int=Query(1,ge=1),
        page_size:int=Query(50,ge=1,le=100),db:Session=Depends(get_db)):
    scenario=result_scenario(db,scenario_id)
    query=filtered_results(scenario.id,filters)
    summary=result_summary(db,query,basis=filters.consumption_basis)
    rows=db.scalars(ordered_results(query,filters.sort,filters.descending,filters.consumption_basis).offset((page-1)*page_size).limit(page_size)).all()
    return {'items':[{'id':row.id,**with_stock_alert(quantity_comparison(selected_basis(row.payload,filters.consumption_basis)))} for row in rows],'total':summary['article_delegations'],
        'summary':summary,'page':page,'version':scenario.version}


def source_for_result(db,scenario,result):
    if not scenario.source_snapshot.get('batched'):return scenario.source_snapshot
    source=db.scalar(select(Batch.source).join(Job,Job.id==Batch.job_id).where(
        Job.scenario_id==scenario.id,Batch.number==result.payload.get('source_batch')))
    if not source:raise HTTPException(404,'Bloque de origen no encontrado')
    # The simple formula is independent per SKU; detail/adjustments need no other article histories.
    return {**source,**{key:[row for row in source[key] if row['sku']==result.sku] for key in ('articles','sales','stocks')}}

def article_context(scenario,result,db):
    source=source_for_result(db,scenario,result)
    article=next((row for row in source['articles'] if row['sku']==result.sku),None)
    if not article:raise HTTPException(404,'Artículo ausente en la instantánea')
    context=prepare_context(source,scenario.filters['delegations'],scenario.policies_snapshot,scenario.temporary_parameters)
    return article,context

@router.get('/simulations/{scenario_id}/results/{result_id}')
def detail(scenario_id:str,result_id:int,consumption_basis:ConsumptionBasis|None=None,db:Session=Depends(get_db)):
    scenario=scenario_or_404(db,scenario_id);row=result_or_404(db,scenario,result_id)
    view=selected_basis(row.payload,consumption_basis)
    if view is None:raise HTTPException(409,'Este cálculo no incluye el criterio solicitado. Genera un cálculo nuevo.')
    source=source_for_result(db,scenario,row)
    article=next((item for item in source['articles'] if item['sku']==row.sku),None)
    if not article:raise HTTPException(404,'Artículo ausente en la instantánea')
    sales_index={}
    for item in source['sales']:
        if item['sku']!=row.sku or item['delegation']!=row.delegation:continue
        key=(row.sku,row.delegation,item['day']);old=sales_index.get(key,(0,0))
        sales_index[key]=(old[0]+item['sold'],old[1]+item['returned'])
    stats=demand_statistics(article,row.delegation,source,view['parameters'],sales_index,True)
    calculated={**view,'daily_reference':view.get('daily_reference',view['daily_mean']),
        'consumption_basis':view.get('consumption_basis',view['parameters'].get('consumption_basis','MEAN')),
        **history_statistics(stats),'exceptionality':stats['exceptionality'],'spot_analysis':stats['spot_analysis']}
    history=db.scalars(select(Adjustment).where(Adjustment.result_id==row.id).order_by(Adjustment.created_at)).all()
    return {'id':row.id,**quantity_comparison(view),**{key:calculated[key] for key in ('exceptionality','spot_analysis','daily_mean','daily_reference','consumption_basis','daily_sales','daily_median','daily_median_frequency','daily_median_dates','daily_mode_occurrences','daily_modes','daily_mode_frequency','positive_consumption_days','weekly_sales')},'scenario_version':scenario.version,
        'adjustments':[{'created_at':event.created_at,'user_id':event.user_id,'reason':event.reason,'changes':event.changes} for event in history]}

@router.get('/simulations/{scenario_id}/results/{result_id}/delegation-consumption')
def consumption_by_delegation(scenario_id:str,result_id:int,consumption_basis:ConsumptionBasis|None=None,db:Session=Depends(get_db)):
    scenario=scenario_or_404(db,scenario_id);row=result_or_404(db,scenario,result_id)
    view=selected_basis(row.payload,consumption_basis)
    if view is None:raise HTTPException(409,'Este cálculo no incluye el criterio solicitado. Genera un cálculo nuevo.')
    source=source_for_result(db,scenario,row)
    article=next((item for item in source['articles'] if item['sku']==row.sku),None)
    if not article:raise HTTPException(404,'Artículo ausente en la instantánea')
    from .replenishment_consumption import delegation_consumption
    return delegation_consumption(source,article,view,scenario.filters['delegations'])


@router.post('/simulations/{scenario_id}/results/{result_id}/recalculate')
def recalculate(scenario_id:str,result_id:int,body:RecalculateInput,db:Session=Depends(get_db)):
    validate_parameters(body.parameters)
    scenario=scenario_or_404(db,scenario_id);row=result_or_404(db,scenario,result_id)
    article,context=article_context(scenario,row,db)
    try:result=calculate_article(article,row.delegation,context,{**row.payload.get('manual_parameters',{}),**body.parameters},True)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    other=[selected_basis(item.payload,result['consumption_basis']) for item in db.scalars(select(Result).where(Result.scenario_id==scenario.id,Result.sku==row.sku,Result.id!=row.id)).all()]
    other=[item for item in other if item is not None]
    annotate_central([*other,result],context['source'])
    return result

@router.post('/simulations/{scenario_id}/results/{result_id}/adjustments')
def adjust(scenario_id:str,result_id:int,body:AdjustmentInput,db:Session=Depends(get_db),user:User=Depends(operator)):
    validate_parameters(body.parameters)
    scenario=scenario_or_404(db,scenario_id,True);row=result_or_404(db,scenario,result_id)
    if scenario.version!=body.expected_version:raise HTTPException(409,'Otra persona modificó el escenario. Actualiza los datos')
    article,context=article_context(scenario,row,db);previous=dict(row.payload)
    patch={**previous.get('manual_parameters',{}),**body.parameters}
    try:updated=calculate_article(article,row.delegation,context,patch)
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    if 'source_batch' in previous:updated['source_batch']=previous['source_batch']
    updated['manual_parameters']=patch
    if not body.excluded and body.quantity is not None and body.quantity>0 and updated['parameters']['multiple_mode']=='EXIT':
        multiple=updated['effective_multiple']
        if multiple is None:raise HTTPException(422,'No hay un EX_multiplo válido. Corrige EXIT o selecciona otro modo de agrupación')
        if abs(rounded_dispatch(body.quantity,multiple)-body.quantity)>1e-8:
            raise HTTPException(422,f'La cantidad ajustada debe ser múltiplo de {multiple:g}, según EX_multiplo de EXIT')
    updated['adjusted_quantity']=0 if body.excluded else body.quantity
    updated['final_quantity']=updated['recommended_quantity'] if updated['adjusted_quantity'] is None else updated['adjusted_quantity']
    updated['manually_excluded']=body.excluded;updated['calculated_quantity']=previous['calculated_quantity']
    if previous.get('consumption_variants'):
        variants={}
        for basis in ('MEAN','MEDIAN','MODE'):
            if basis==updated['consumption_basis']:continue
            variant=calculate_article(article,row.delegation,context,{**patch,'consumption_basis':basis})
            variant.update(manual_parameters={**patch,'consumption_basis':basis},adjusted_quantity=updated['adjusted_quantity'],manually_excluded=body.excluded)
            if variant['adjusted_quantity'] is not None:variant['final_quantity']=variant['adjusted_quantity']
            variants[basis]=variant
        updated['consumption_variants']=variants
    row.payload=updated
    all_rows=db.scalars(select(Result).where(Result.scenario_id==scenario.id,Result.sku==row.sku)).all()
    payloads=[deepcopy(item.payload) for item in all_rows];annotate_all_bases(payloads,context['source'])
    for item,payload in zip(all_rows,payloads):item.payload=payload
    db.flush()
    scenario.summary=result_summary(db,filtered_results(scenario.id,ResultFilters()),full=True);scenario.version+=1
    db.add(Adjustment(scenario_id=scenario.id,result_id=row.id,user_id=user.id,reason=body.reason,previous=previous,changes=body.model_dump()))
    audit(db,user,'REPLENISHMENT_MANUAL_ADJUSTMENT',scenario.public_id,{'sku':row.sku,'delegation':row.delegation,'reason':body.reason})
    db.commit();return {'scenario':scenario_payload(scenario),'result':{'id':row.id,**row.payload}}

@router.get('/simulations/{scenario_id}/export.xlsx')
def export(scenario_id:str,filters:ResultFilters=Depends(),db:Session=Depends(get_db),mode:Literal["simple","expanded"]="simple"):
    scenario=result_scenario(db,scenario_id)
    query=ordered_results(filtered_results(scenario.id,filters),filters.sort,filters.descending,filters.consumption_basis)
    rows=db.scalars(query.execution_options(yield_per=500))
    book=Workbook(write_only=True);sheet=book.create_sheet('Reposición')
    sheet.freeze_panes='A2'
    def append(sheet,values):
        cells=[]
        for value in values:
            if isinstance(value,str):
                value=ILLEGAL_CHARACTERS_RE.sub('',value)
                cell=WriteOnlyCell(sheet,value=value);cell.data_type='s';cells.append(cell)
            else:cells.append(value)
        sheet.append(cells)
    fields=[('sku','Código'),('description','Descripción'),('consumption_basis_label','Criterio de consumo'),('daily_reference','Base diaria utilizada'),('delegation','Delegación'),('unit_type','Tipo unidad'),('family','Familia'),('target_mode','Objetivo elegido'),
        ('central_stock','Stock Almeiras'),('central_outgoing','Comprometido Almeiras'),('central_incoming','Pendiente recibir Almeiras'),('central_monthly_consumption','Consumo mensual Almeiras'),('central_reserve','Reserva Almeiras'),('central_available','Disponible para despacho Almeiras'),('central_total_requested','Propuesta conjunta'),('central_can_supply','Almeiras cubre propuesta conjunta'),('overstock','Sobrestock'),('excess_stock','Exceso previsto'),('no_consumption','Sin consumo'),('stock','Stock'),('incoming','Entrada +Inter'),('outgoing','Salida +Inter'),('inventory_position','Disponible previsto'),('monthly_mean','Referencia mensual guardada (30 días en NET_PERIOD_V2)'),('consumption_analysis','Excepcionalidad'),('positive_consumption_days','Días con consumo'),('consumption_day_percent','Frecuencia de consumo (%)'),('top3_share_percent','Consumo en los 3 mayores días (%)'),('largest_quantity','Mayor consumo diario'),('largest_date','Fecha mayor consumo'),
        ('incoming_exit','Pendiente recibir EXIT'),('incoming_transit','Intercambios entrantes en tránsito'),('outgoing_exit','Pendiente servir EXIT'),('outgoing_transit','Intercambios salientes en tránsito'),('safety_stock','Seguridad'),('minimum_stock','Mínimo'),('maximum_stock','Stock máximo'),('expected_cycle_consumption','Consumo hasta próxima reposición'),('replenishment_point','Punto de reposición'),('target_stock','Objetivo aplicado'),('calculated_quantity','Cantidad calculada'),
        ('exit_multiple','Múltiplo EXIT'),('effective_multiple','Múltiplo aplicado'),('quantity_before_rounding','Cantidad antes de agrupar'),('recommended_quantity','Cantidad recomendada'),('adjusted_quantity','Ajuste manual'),('quantity_without_multiple','A reponer sin agrupación'),('quantity_with_exit_multiple','A reponer con múltiplos EXIT'),('central_total_without_multiple','Propuesta conjunta sin agrupación'),('central_total_with_exit_multiple','Propuesta conjunta con múltiplos EXIT'),('central_covers_without_multiple','Almeiras cubre sin agrupación'),('central_covers_with_exit_multiple','Almeiras cubre con múltiplos EXIT'),('final_quantity','Cantidad final'),('method','Método'),('confidence','Confianza')]
    if mode=='simple':
        fields=[('sku','Código'),('description','Descripción'),('delegation','Delegación'),
            ('stock','Stock'),('incoming','Entrada +Inter'),('outgoing','Salida +Inter'),
            ('inventory_position','Disponible previsto'),('unit_type','Unidad'),('monthly_mean','Referencia mensual guardada (30 días en NET_PERIOD_V2)'),('consumption_analysis','Excepcionalidad'),('positive_consumption_days','Días con consumo'),('consumption_day_percent','Frecuencia de consumo (%)'),('top3_share_percent','Consumo en los 3 mayores días (%)'),('largest_quantity','Mayor consumo diario'),('largest_date','Fecha mayor consumo'),
            ('minimum_stock','Mínimo'),('replenishment_point','Punto reposición'),
            ('maximum_stock','Stock máximo'),('consumption_basis_label','Criterio de consumo'),('daily_reference','Base diaria utilizada'),('quantity_without_multiple','A reponer sin agrupación'),('quantity_with_exit_multiple','A reponer con múltiplos EXIT'),('exit_multiple','Múltiplo EXIT'),
            ('central_available','Disponible para despacho'),('central_status','Cobertura Almeiras sin agrupación'),('central_exit_status','Cobertura Almeiras con múltiplos EXIT'),
            ('notices','Avisos')]
    fields.append(('stock_alarm','Alerta de reposición / Almeiras'))
    fields.extend([('gross_sales','Ventas del periodo'),('returns','Devoluciones del periodo'),('accounting_net','Neto del periodo'),('observed_days','Días analizados'),('consumption_method','Método de consumo')])
    extra=['Reglas aplicadas','Recomendaciones'] if mode=='expanded' else []
    append(sheet,[label for _,label in fields]+extra)
    count=0
    for result in rows:
        view=selected_basis(result.payload,filters.consumption_basis)
        row={**quantity_comparison(view),'monthly_mean':view.get('monthly_mean',view['daily_mean']*30)}
        row['accounting_net']=row['gross_sales']-row['returns'] if row.get('gross_sales') is not None and row.get('returns') is not None else None
        row['consumption_method']=row.get('consumption_method','MONTHLY_NORMALIZED_V1')
        row['stock_alarm']=with_stock_alert(row)['stock_alert']['label']
        row['consumption_analysis']=consumption_analysis_label(row)
        info=row.get('exceptionality') or {}
        for key in ('consumption_day_percent','top3_share_percent','largest_quantity','largest_date'):row[key]=info.get(key)
        row['consumption_basis_label']={'MEAN':'Media','MEDIAN':'Mediana','MODE':'Moda'}.get(row.get('consumption_basis','MEAN'),'Media')
        row['daily_reference']=row.get('daily_reference',row['daily_mean'])
        if row.get('excess_stock') is not None:
            from decimal import Decimal, ROUND_HALF_UP
            row['excess_stock']=int(Decimal(str(row['excess_stock'])).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
        for suffix,key in [('without_multiple','central_status'),('with_exit_multiple','central_exit_status')]:
            quantity=row['quantity_'+suffix]
            covered=row.get('central_covers_'+suffix)
            row[key]='No aplica: consumo propio de Almeiras' if row['delegation']=='00' else 'Revisar múltiplo EXIT' if quantity is None else 'Sin necesidad' if not quantity else ('Revisar datos' if row.get('central_available') is None else 'Recalcular cobertura') if covered is None else 'Cubre conjunto' if covered else 'No cubre conjunto'
        if row['quantity_with_exit_multiple'] is None:row['quantity_with_exit_multiple']='Revisar múltiplo EXIT'
        row['notices']='; '.join(item['reason'] for item in row['recommendations'])
        if mode=='simple':
            for key in ('minimum_stock','replenishment_point','maximum_stock'):
                if row.get(key) is not None:row[key]=math.ceil(row[key])
            row['monthly_mean']=round(row['monthly_mean'],2)
            if row.get('central_available') is not None:row['central_available']=math.floor(row['central_available'])
        values=[row.get(key) for key,_ in fields]
        if mode=='expanded':values+=[' → '.join(row['applied_rules']),row['notices']]
        append(sheet,values);count+=1
    sheet.auto_filter.ref=f'A1:{get_column_letter(len(fields)+len(extra))}{count+1}'
    metadata=book.create_sheet('Contexto') if mode=='expanded' else None
    if metadata is not None:append(metadata,['Dato','Valor'])
    for key,value in [('Cálculo',scenario.public_id),('Corte',scenario.captured_at),('Huella de datos',scenario.source_fingerprint),
        ('Filtros del resultado',json.dumps(filters.model_dump(),ensure_ascii=False)),('Filas exportadas',count),('Filtros del cálculo',json.dumps(scenario.filters,ensure_ascii=False)),('Parámetros temporales',json.dumps(scenario.temporary_parameters,ensure_ascii=False)),
        ('Políticas',json.dumps(scenario.policies_snapshot,ensure_ascii=False)),('Modo','Solo cálculo; no genera pedidos. Almeiras protegido por su consumo y reserva.')]:
        if metadata is not None:append(metadata,[key,value])
    buffer=io.BytesIO();book.save(buffer)
    return Response(buffer.getvalue(),media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename="reposicion.xlsx"'})


@router.get('/calculations')
def saved_calculations(db:Session=Depends(get_db)):
    from .replenishment_saved import calculation_list
    data=calculation_list(db);db.commit();return data


from .redistribution_jobs import Request as RedistributionInput


@router.post('/redistribution')
def calculate_saved_redistribution(body:RedistributionInput|None=None,db:Session=Depends(get_db),user:User=Depends(operator)):
    from .replenishment_saved import calculate_redistribution
    from .redistribution_jobs import snapshot, selected_codes
    request=body or RedistributionInput()
    codes=selected_codes(db,snapshot(db),request.filters)
    if len(codes)>1000:raise HTTPException(422,'Para más de 1.000 materiales usa el cálculo de redistribución por bloques.')
    data=calculate_redistribution(db,request.consumption_basis,codes)
    audit(db,user,'REPLENISHMENT_REDISTRIBUTION_PROPOSED','CURRENT',{'summary':data['summary'],'calculations':data['calculations']})
    db.commit();return data


class RedistributionExportInput(RedistributionInput):
    fingerprint:str=Field(pattern=r'^[a-f0-9]{64}$')


@router.post('/redistribution/export.xlsx')
def export_redistribution(body:RedistributionExportInput,db:Session=Depends(get_db),user:User=Depends(operator)):
    from .replenishment_saved import calculate_redistribution
    from .replenishment_redistribution_export import workbook_bytes
    from .redistribution_jobs import snapshot, selected_codes
    codes=selected_codes(db,snapshot(db),body.filters)
    if len(codes)>1000:raise HTTPException(422,'Exporta la propuesta guardada del cálculo por bloques; no es necesario recalcularla.')
    proposal=calculate_redistribution(db,body.consumption_basis,codes)
    if proposal['fingerprint']!=body.fingerprint:
        raise HTTPException(409,'Los cálculos han cambiado desde que se generó la propuesta. Vuelve a calcular la redistribución antes de exportarla.')
    data=workbook_bytes(proposal)
    audit(db,user,'REPLENISHMENT_REDISTRIBUTION_EXPORTED','CURRENT',{'fingerprint':proposal['fingerprint'],'summary':proposal['summary']})
    db.commit()
    return Response(data,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition':'attachment; filename="redistribucion.xlsx"'})


@router.post('/redistribution/jobs',status_code=202)
def enqueue_redistribution(body:RedistributionInput,db:Session=Depends(get_db),user:User=Depends(operator)):
    from .redistribution_jobs import enqueue, public
    job=enqueue(db,user,body)
    audit(db,user,'REDISTRIBUTION_QUEUED',job.public_id,{'filters':job.request,'materials':job.total_articles,'batch_size':1000})
    db.commit();return public(job)


@router.get('/redistribution/jobs/current')
def current_redistribution(db:Session=Depends(get_db),user:User=Depends(operator)):
    from .models import RedistributionJob
    from .redistribution_jobs import public
    job=db.scalar(select(RedistributionJob).where(RedistributionJob.created_by==user.id).order_by(RedistributionJob.id.desc()).limit(1))
    return {'job':public(job) if job else None}


@router.get('/redistribution/jobs/{job_id}')
def redistribution_status(job_id:str,db:Session=Depends(get_db),user:User=Depends(operator)):
    from .redistribution_jobs import get_job, public
    return public(get_job(db,job_id,user))


@router.get('/redistribution/jobs/{job_id}/result')
def redistribution_result(job_id:str,page:int=Query(1,ge=1),page_size:int=Query(100,ge=1,le=100),q:str=Query('',max_length=200),db:Session=Depends(get_db),user:User=Depends(operator)):
    from .redistribution_jobs import get_job, result_page
    return result_page(db,get_job(db,job_id,user),page,page_size,q)


@router.get('/redistribution/jobs/{job_id}/movements/{detail_id}')
def redistribution_movement_detail(job_id:str,detail_id:str,db:Session=Depends(get_db),user:User=Depends(operator)):
    from .redistribution_jobs import get_job, movement_detail
    return movement_detail(db,get_job(db,job_id,user),detail_id)


@router.post('/redistribution/jobs/{job_id}/export.xlsx')
def redistribution_job_export(job_id:str,body:RedistributionExportInput,db:Session=Depends(get_db),user:User=Depends(operator)):
    from .redistribution_jobs import get_job, validate_snapshot, entries
    from .replenishment_redistribution_export import workbook_bytes
    job=get_job(db,job_id,user)
    if job.status!='COMPLETED':raise HTTPException(409,'La redistribución todavía no está completa')
    if job.result_metadata['fingerprint']!=body.fingerprint:raise HTTPException(409,'La referencia de la propuesta no coincide. Actualiza la redistribución.')
    validate_snapshot(db,job.snapshot)
    proposal={**job.result_metadata,**{key:entries(db,job,key) for key in ('movements','unmet_needs','material_warnings')}}
    data=workbook_bytes(proposal)
    audit(db,user,'REPLENISHMENT_REDISTRIBUTION_EXPORTED',job.public_id,{'fingerprint':body.fingerprint,'filters':job.request})
    db.commit()
    return Response(data,media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',headers={'Content-Disposition':'attachment; filename="redistribucion.xlsx"'})
