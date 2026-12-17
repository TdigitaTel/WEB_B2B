"""Persistent, serialized replenishment queue. Run in its own container, never in the API."""
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
import time
import uuid
from sqlalchemy import insert, select, text, func
from .db import SessionLocal, engine
from .models import ReplenishmentJob as Job, ReplenishmentBatch as Batch, ReplenishmentScenario as Scenario, ReplenishmentResult as Result
from .replenishment import RunInput, enrich_source, selected_product_codes
from .category_visibility import hidden_codes
from .replenishment_engine import prepare_context, calculate_article, annotate_central, summarize, calculate_all_bases, annotate_all_bases
from .replenishment_source import list_replenishment_codes, read_replenishment_source
from .replenishment_read_model import filter_projection

logger=logging.getLogger(__name__)
BATCH_SIZE=1000
CALCULATION_SLICE_SIZE=100
LOCK_KEY=724130291


def now():return datetime.now(timezone.utc)


def digest(value):
    checksum=hashlib.sha256()
    for part in json.JSONEncoder(sort_keys=True,ensure_ascii=False).iterencode(value):checksum.update(part.encode())
    return checksum.hexdigest()


class LostClaim(Exception):pass


def owned(db,job_id,token):
    job=db.scalar(select(Job).where(Job.id==job_id).with_for_update().execution_options(populate_existing=True))
    if job.status!='RUNNING' or job.worker_token!=token:raise LostClaim()
    return job


@contextmanager
def worker_lock():
    # A session advisory lock prevents simultaneous workers, including during a rolling deployment.
    # The dedicated connection is held for the entire job and released automatically on process death.
    if engine.dialect.name!='postgresql':
        yield True
        return
    with engine.connect() as connection:
        acquired=connection.scalar(text('SELECT pg_try_advisory_lock(:key)'),{'key':LOCK_KEY})
        connection.commit()
        try:yield acquired
        finally:
            if acquired:
                connection.execute(text('SELECT pg_advisory_unlock(:key)'),{'key':LOCK_KEY})
                connection.commit()


def initialize(job_id,token):
    with SessionLocal() as db:
        job=owned(db,job_id,token)
        if job.scenario_id:return
        request=RunInput.model_validate(job.request)
        if request.source_id:
            base=db.scalar(select(Scenario).where(Scenario.public_id==request.source_id))
            old_job=db.scalar(select(Job).where(Job.scenario_id==base.id,Job.status=='COMPLETED')) if base else None
            if not base or not old_job or not base.source_snapshot.get('batched'):
                raise ValueError('El cálculo original ya no está disponible. Inicia un cálculo nuevo.')
            originals=list(db.scalars(select(Batch).where(Batch.job_id==old_job.id).order_by(Batch.number)))
            if any(not b.fingerprint or (b.source or {}).get('calculation_delegations')!=base.filters['delegations'] for b in originals):
                raise ValueError('Este cálculo antiguo no comparte los bloques entre delegaciones. Genera un cálculo nuevo para reutilizar su histórico.')
            source={**base.source_snapshot,'consumption_bases':[request.temporary_parameters.get('consumption_basis','MEAN')],
                    'reused_scenario_id':base.id,'reused_scenario_version':base.version}
            scenario=Scenario(created_by=job.created_by,source_snapshot=source,source_fingerprint='',filters=request.filters.model_dump(mode='json'),
                policies_snapshot=base.policies_snapshot,temporary_parameters=request.temporary_parameters,summary={})
            db.add(scenario);db.flush();job.scenario_id=scenario.id
            job.total_articles=sum(len(b.codes) for b in originals);job.total_batches=len(originals)
            db.add_all([Batch(job_id=job.id,number=i+1,codes=b.codes,source={'calculation_delegations':request.filters.delegations,'reused_batch_id':b.id}) for i,b in enumerate(originals)])
            job.phase=f'Preparados {job.total_articles:,} artículos desde el histórico guardado';db.commit();return
        job.phase='Identificando los artículos seleccionados en EXIT';db.commit()
        selected=selected_product_codes(db,request.filters)
        codes=list_replenishment_codes(selected,job.article_limit,hidden_codes(db) if selected is None else [])
        job=owned(db,job_id,token)
        source={'consumption_method':'NET_PERIOD_V2','consumption_bases':(['MEAN','MEDIAN','MODE'] if request.all_consumption_bases else [request.temporary_parameters.get('consumption_basis','MEAN')]),'batched':True,'source_articles':len(codes),'articles':[], 'sales':[], 'stocks':[],
            'captured_at':now().isoformat(),'extraction_started_at':job.started_at.isoformat(),
            'article_limit':job.article_limit,'company':1,'sales_delegations':['00','01','02','04','05'],
            'start':request.filters.date_from.isoformat(),'end':request.filters.date_to.isoformat()}
        scenario=Scenario(created_by=job.created_by,source_snapshot=source,source_fingerprint='',
            filters=request.filters.model_dump(mode='json'),policies_snapshot=[],
            temporary_parameters=request.temporary_parameters,summary={})
        db.add(scenario);db.flush();job.scenario_id=scenario.id
        groups=[[code] for code in request.filters.delegations] if request.sequential_delegations else [request.filters.delegations]
        job.total_articles=len(codes)*len(groups);job.total_batches=((len(codes)+BATCH_SIZE-1)//BATCH_SIZE)*len(groups)
        pending=[]
        for delegations in groups:
            for index in range(0,len(codes),BATCH_SIZE):
                pending.append(Batch(job_id=job.id,number=len(pending)+1,codes=codes[index:index+BATCH_SIZE],source={'calculation_delegations':delegations}))
        db.add_all(pending)
        job.phase=f'Preparados {len(codes):,} artículos en {job.total_batches} bloques';db.commit()


def process_batch(job_id,token):
    with SessionLocal() as db:
        job=owned(db,job_id,token)
        batch=db.scalar(select(Batch).where(Batch.job_id==job.id,Batch.fingerprint.is_(None)).order_by(Batch.number).limit(1))
        if batch is None:return False
        if batch.attempts>=3:
            raise ValueError('El proceso se interrumpió tres veces en el mismo bloque. Revisa la memoria y los registros del proceso de reposición antes de repetir el cálculo.')
        request=RunInput.model_validate(job.request)
        delegations=(batch.source or {}).get('calculation_delegations',request.filters.delegations)
        prefix=('Delegación '+delegations[0]+' · ') if len(delegations)==1 else ''
        reuse_batch_id=(batch.source or {}).get('reused_batch_id')
        phase='Leyendo histórico guardado' if reuse_batch_id else 'Consultando EXIT'
        batch.attempts+=1;job.phase=prefix+f'{phase} · bloque {batch.number} de {job.total_batches}'
        method=db.get(Scenario,job.scenario_id).source_snapshot.get('consumption_method','MONTHLY_NORMALIZED_V1')
        batch_id=batch.id;codes=list(batch.codes);number=batch.number;db.commit()
        # End the DB session before expensive I/O/CPU work: the website keeps its connection pool.
    read_started=time.monotonic()
    if reuse_batch_id:
        with SessionLocal() as db:
            base=db.scalar(select(Scenario).where(Scenario.public_id==request.source_id))
            scenario=db.get(Scenario,db.get(Job,job_id).scenario_id)
            original=db.get(Batch,reuse_batch_id)
            if not base or base.version!=scenario.source_snapshot.get('reused_scenario_version') or not original or not original.fingerprint:
                raise ValueError('El cálculo original cambió o dejó de estar disponible. Vuelve a solicitar el criterio.')
            source=deepcopy(original.source)
    else:
        source=read_replenishment_source(request.filters.date_from,request.filters.date_to,codes,BATCH_SIZE)
    read_seconds=time.monotonic()-read_started
    source['consumption_method']=method
    if len(source['articles'])!=len(codes) or {row['sku'] for row in source['articles']}!=set(codes):
        raise ValueError('La selección de artículos cambió en EXIT durante el cálculo. Vuelve a calcular para obtener un conjunto completo.')
    with SessionLocal() as db:
        job=owned(db,job_id,token)
        if not reuse_batch_id:enrich_source(db,source)
        job.phase=prefix+f'Calculando y guardando · bloque {number} de {job.total_batches}';db.commit()
    source['calculation_delegations']=delegations
    source.setdefault('statistics',[])
    calculation_started=time.monotonic()
    with SessionLocal() as db:
        job=owned(db,job_id,token)
        batch=db.get(Batch,batch_id)
        if batch.fingerprint is not None:raise LostClaim()
        prior={}
        if reuse_batch_id:
            base_id=db.get(Scenario,job.scenario_id).source_snapshot['reused_scenario_id']
            prior={(row.sku,row.delegation):row.payload for row in db.scalars(select(Result).where(
                Result.scenario_id==base_id,Result.sku.in_(codes),Result.delegation.in_(delegations)))}
            if len(prior)!=len(codes)*len(delegations):
                raise ValueError('Faltan resultados del cálculo original. Genera un cálculo nuevo.')
        summary={};coverage_count=0;coverage_sum=0
        for offset in range(0,len(source['articles']),CALCULATION_SLICE_SIZE):
            articles=source['articles'][offset:offset+CALCULATION_SLICE_SIZE]
            skus={article['sku'] for article in articles}
            part={**source,'articles':articles,
                'sales':[row for row in source['sales'] if row['sku'] in skus],
                'stocks':[row for row in source['stocks'] if row['sku'] in skus],
                'statistics':[row for row in source['statistics'] if row['sku'] in skus]}
            if request.all_consumption_bases:
                results=calculate_all_bases(part,delegations,[],request.temporary_parameters)
            else:
                context=prepare_context(part,delegations,[],request.temporary_parameters)
                cached_keys={(item['sku'],item['delegation'],item['history_days']) for item in part['statistics']}
                for (sku,delegation),stats in context['stats'].items():
                    history=context['resolved'][(sku,delegation)][0]['history_days']
                    if (sku,delegation,history) not in cached_keys:
                        source['statistics'].append({'sku':sku,'delegation':delegation,'history_days':history,
                            'value':{**stats,'demand_values':[]}})
                results=[]
                for article in articles:
                    for delegation in delegations:
                        previous=prior.get((article['sku'],delegation))
                        patch=(previous or {}).get('manual_parameters',{})
                        override={**patch,'consumption_basis':request.temporary_parameters.get('consumption_basis','MEAN')} if patch else None
                        result=calculate_article(article,delegation,context,override) if override else calculate_article(article,delegation,context)
                        if previous:
                            result['manual_parameters']={**patch,'consumption_basis':request.temporary_parameters.get('consumption_basis','MEAN')} if 'consumption_basis' in patch else patch
                            result['manually_excluded']=previous.get('manually_excluded',False)
                            result['adjusted_quantity']=previous.get('adjusted_quantity')
                            if result['adjusted_quantity'] is not None:result['final_quantity']=result['adjusted_quantity']
                        results.append(result)
                annotate_central(results,part)
            partial=summarize(results)
            for key,value in partial.items():
                if key!='average_coverage_days':summary[key]=summary.get(key,0)+value
            coverage_count+=sum(row.get('daily_reference',row['daily_mean'])>0 for row in results)
            coverage_sum+=sum(row['target_stock']/row.get('daily_reference',row['daily_mean']) for row in results if row.get('daily_reference',row['daily_mean'])>0)
            for result in results:result['source_batch']=number
            db.execute(insert(Result),[{'scenario_id':job.scenario_id,'sku':row['sku'],'delegation':row['delegation'],'payload':row,'filter_data':filter_projection(row)} for row in results])
        batch.source=source;batch.fingerprint=digest(source)
        scenario=db.get(Scenario,job.scenario_id)
        if job.request.get('source_id'):
            base=db.scalar(select(Scenario).where(Scenario.public_id==job.request['source_id']).with_for_update())
            if not base or base.version!=scenario.source_snapshot.get('reused_scenario_version'):
                raise ValueError('El cálculo original cambió o dejó de estar disponible. Vuelve a solicitar el criterio.')
        previous=scenario.summary
        merged={key:previous.get(key,0)+value for key,value in summary.items() if key!='average_coverage_days'}
        merged['_coverage_count']=previous.get('_coverage_count',0)+coverage_count
        merged['_coverage_sum']=previous.get('_coverage_sum',0)+coverage_sum
        scenario.summary=merged
        scenario.source_snapshot={**scenario.source_snapshot,'captured_at':source['captured_at']}
        job.processed_articles+=len(codes);job.completed_batches+=1
        job.phase=prefix+f'Guardados {job.processed_articles:,} de {job.total_articles:,} artículos'
        # Sources, results and progress are atomic per batch. A restart never duplicates a committed batch.
        db.commit()
    logger.info('Reposición bloque %s: %s artículos, %s delegaciones, lectura %s %.2f s, cálculo y guardado %.2f s',
        number,len(codes),len(delegations),'histórico guardado' if reuse_batch_id else 'EXIT',read_seconds,time.monotonic()-calculation_started)
    return True


def publish(job_id,token):
    with SessionLocal() as db:
        job=owned(db,job_id,token)
        if job.completed_batches!=job.total_batches or job.processed_articles!=job.total_articles:
            raise ValueError('No se han guardado todos los bloques; no se publicará un resultado incompleto.')
        scenario=db.get(Scenario,job.scenario_id)
        if job.request.get('source_id'):
            base=db.scalar(select(Scenario).where(Scenario.public_id==job.request['source_id']).with_for_update())
            if not base or base.version!=scenario.source_snapshot.get('reused_scenario_version'):
                raise ValueError('El cálculo original cambió o dejó de estar disponible. Vuelve a solicitar el criterio.')
        fingerprints=db.scalars(select(Batch.fingerprint).where(Batch.job_id==job.id).order_by(Batch.number)).all()
        if len(fingerprints)!=job.total_batches or any(value is None for value in fingerprints):
            raise ValueError('Faltan bloques de origen; el cálculo no puede publicarse.')
        if job.request.get('sequential_delegations'):
            # Recheck joint Almeiras coverage once all delegation loops have finished.
            last=job.request['filters']['delegations'][-1]
            batches=db.scalars(select(Batch).where(Batch.job_id==job.id).order_by(Batch.number).execution_options(yield_per=1))
            for batch in batches:
                if batch.source.get('calculation_delegations')!=[last]:continue
                stored=db.scalars(select(Result).where(Result.scenario_id==scenario.id,Result.sku.in_(batch.codes))).all()
                payloads=[deepcopy(row.payload) for row in stored];annotate_all_bases(payloads,batch.source)
                for row,payload in zip(stored,payloads):row.payload=payload
                db.flush()
            scenario.summary={**scenario.summary,
                'central_covered':db.scalar(select(func.count()).select_from(Result).where(Result.scenario_id==scenario.id,Result.payload['central_can_supply'].as_boolean().is_(True))),
                'alerts':db.scalar(select(func.coalesce(func.sum(func.json_array_length(Result.payload['recommendations'])),0)).where(Result.scenario_id==scenario.id))}
        summary=dict(scenario.summary)
        count=summary.pop('_coverage_count',0);coverage=summary.pop('_coverage_sum',0)
        summary['articles_analyzed']=scenario.source_snapshot['source_articles']
        summary['average_coverage_days']=coverage/count if count else None
        scenario.summary=summary;scenario.source_fingerprint=digest(fingerprints)
        job.status='COMPLETED';job.phase='Cálculo completo y publicado';job.finished_at=now();job.error=None
        from .replenishment_saved import publish_calculations
        if not job.request.get('source_id'):
            publish_calculations(db,scenario)
        db.commit()


def process_job(job_id,token):
    try:
        initialize(job_id,token)
        while process_batch(job_id,token):pass
        publish(job_id,token)
    except LostClaim:
        logger.warning('Se cedió la ejecución de reposición %s a otro proceso',job_id)
    except Exception as exc:
        logger.exception('Error en el cálculo de reposición %s',job_id)
        with SessionLocal() as db:
            job=owned(db,job_id,token)
            job.status='FAILED';job.phase='Cálculo interrumpido; no se ha publicado el resultado parcial';job.finished_at=now()
            job.error=str(exc) if isinstance(exc,ValueError) else 'No se pudo completar la consulta o el cálculo. Revisa la conexión con EXIT y los registros de reposición. El resultado anterior se conserva.'
            db.commit()


def process_one():
    with worker_lock() as acquired:
        if not acquired:return False
        with SessionLocal() as db:
            # A RUNNING job can only be reclaimed once the previous process has released its global lock.
            job=db.scalar(select(Job).where(Job.status.in_(['QUEUED','RUNNING'])).order_by(Job.id).with_for_update().limit(1))
            if job is not None:
                token=str(uuid.uuid4());job.status='RUNNING';job.worker_token=token
                job.started_at=job.started_at or now();job.phase='Iniciando cálculo por bloques';job_id=job.id;db.commit()
        if job is None:
            from .redistribution_jobs import process_one_unlocked
            return process_one_unlocked()
        process_job(job_id,token)
        return True


def main():
    logging.basicConfig(level=logging.INFO)
    while True:
        try:
            if not process_one():
                from .procurement import process_one as process_purchase
                if not process_purchase():time.sleep(2)
        except Exception:
            logger.exception('Error del proceso de reposición; se volverá a consultar la cola')
            time.sleep(5)


if __name__=='__main__':main()
