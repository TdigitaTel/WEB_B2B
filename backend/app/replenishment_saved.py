"""Current delegation calculations and read-only redistribution proposals."""
from collections import defaultdict
import hashlib
import json
from decimal import Decimal, ROUND_FLOOR
from math import lcm
from fastapi import HTTPException
from sqlalchemy import select, delete, or_, text
from .models import (ReplenishmentDelegationCalculation as Current, ReplenishmentScenario as Scenario,
    ReplenishmentResult as Result, ReplenishmentJob as Job, ReplenishmentBatch as Batch,
    ReplenishmentAdjustment as Adjustment)
from .replenishment_source import DELEGATIONS, CALCULATION_DELEGATIONS


def lock_registry(db):
    if db.get_bind().dialect.name=='postgresql':
        db.execute(text('SELECT pg_advisory_xact_lock(724130292)'))


def current_calculations(db):
    """Adopt already published calculations on upgrade, without reading EXIT."""
    lock_registry(db)
    db.execute(delete(Current).where(Current.scenario_id.not_in(select(Scenario.id))))
    registered={row.delegation:row for row in db.scalars(select(Current)).all()}
    missing=set(DELEGATIONS)-registered.keys()
    if missing:
        candidates=db.execute(select(Scenario.id,Scenario.filters).outerjoin(Job,Job.scenario_id==Scenario.id)
            .where(or_(Job.status=='COMPLETED', (Job.id.is_(None) & select(Result.id).where(Result.scenario_id==Scenario.id).exists())))
            .order_by(Scenario.id.desc()))
        for sid,filters in candidates:
            for code in set(filters['delegations']) & missing:
                row=Current(delegation=code,scenario_id=sid);db.add(row);registered[code]=row;missing.remove(code)
            if not missing:break
        db.flush()
    return registered


def publish_calculations(db,scenario):
    """Replace only successful publications; retain shared sources still in use."""
    current=current_calculations(db);old=set()
    for code in scenario.filters['delegations']:
        row=current.get(code)
        if row:
            if row.scenario_id!=scenario.id:old.add((row.scenario_id,code))
            row.scenario_id=scenario.id
        else:db.add(Current(delegation=code,scenario_id=scenario.id))
    scenario.saved=True;scenario.name='Cálculo de reposición'
    db.flush()
    for sid,code in old:
        ids=select(Result.id).where(Result.scenario_id==sid,Result.delegation==code)
        db.execute(delete(Adjustment).where(Adjustment.result_id.in_(ids)))
        db.execute(delete(Result).where(Result.scenario_id==sid,Result.delegation==code))
    for sid in {sid for sid,_ in old}:
        if db.scalar(select(Current.delegation).where(Current.scenario_id==sid).limit(1)):continue
        jobs=db.scalars(select(Job).where(Job.scenario_id==sid)).all()
        for job in jobs:
            db.execute(delete(Batch).where(Batch.job_id==job.id))
            job.scenario_id=None;job.status='REPLACED';job.phase='Sustituido por un cálculo más reciente'
        db.flush()
        db.execute(delete(Adjustment).where(Adjustment.scenario_id==sid))
        db.execute(delete(Result).where(Result.scenario_id==sid))
        db.execute(delete(Scenario).where(Scenario.id==sid))


def calculation_list(db):
    from .replenishment import scenario_metadata, ResultFilters, filtered_results, result_summary
    current=current_calculations(db);items=[]
    for code in CALCULATION_DELEGATIONS:
        if code not in current:continue
        sid=current[code].scenario_id
        payload=scenario_metadata(db,sid)
        calculated_at=db.scalar(select(Job.finished_at).where(Job.scenario_id==sid))
        payload.update(delegation=code,delegation_name=CALCULATION_DELEGATIONS[code],
            calculated_at=calculated_at or payload['created_at'],
            filters={**payload['filters'],'delegations':[code]},
            summary=result_summary(db,filtered_results(sid,ResultFilters(delegation=code))))
        items.append(payload)
    return {'items':items,'missing_delegations':[{'code':code,'name':DELEGATIONS[code]} for code in DELEGATIONS if code not in current]}


def number(value):
    try:
        result=Decimal(str(value))
        return result if result.is_finite() else None
    except Exception:return None


def floor_step(value,step):return (value/step).to_integral_value(rounding=ROUND_FLOOR)*step


def common_step(*rows):
    steps=[number(row['effective_multiple'] if row.get('effective_multiple') is not None else 1) for row in rows]
    if any(step is None or step<=0 for step in steps):return None
    places=max(max(0,-step.as_tuple().exponent) for step in steps)
    factor=10**places
    return Decimal(lcm(*(int(step*factor) for step in steps)))/factor


def redistribution(rows,reserve_days=None):
    """Never allocate future incoming stock or the same surplus twice."""
    groups=defaultdict(list)
    for original in rows:
        row=dict(original)
        daily=number(row.get('daily_reference'))
        if daily is None:daily=number(row.get('daily_mean'))
        safety=number(row.get('safety_stock')) or Decimal(0)
        row['retained_stock']=row.get('maximum_stock') if reserve_days is None else (float(max(Decimal(0),daily)*reserve_days+max(Decimal(0),safety)) if daily is not None else None)
        row['reserve_days']=reserve_days
        groups[row['sku']].append(row)
    moves=[];unmet=[];warnings=[]
    for sku,group in sorted(groups.items()):
        if {r['delegation'] for r in group}!=set(DELEGATIONS):
            warnings.append({'sku':sku,'reason':'Falta el cálculo de este material en alguna delegación.'});continue
        if len({r.get('unit_type','') for r in group})!=1:
            warnings.append({'sku':sku,'reason':'Las unidades del material no coinciden entre delegaciones.'});continue
        if any(row.get('statistic_available') is False for row in group):
            warnings.append({'sku':sku,'reason':'No hay moda positiva repetida en alguna delegación; material excluido con este criterio.'});continue
        if any(row['retained_stock'] is None for row in group):
            warnings.append({'sku':sku,'reason':'Falta el consumo diario para calcular los días de stock conservado; material excluido.'});continue
        fields=('stock','incoming','outgoing','maximum_stock','retained_stock','inventory_position','final_quantity')
        if any(number(r.get(key)) is None or (key in ('stock','incoming','outgoing','maximum_stock','retained_stock','final_quantity') and number(r[key])<0) for r in group for key in fields):
            warnings.append({'sku':sku,'reason':'Stock, pendientes u objetivos ausentes o negativos; revisar antes de mover.'});continue
        donors=[];needs=[];material_moves=[]
        for row in group:
            # Leave the selected consumption reserve (legacy: saved maximum), plus commitments;
            # incoming orders are deliberately excluded from dispatchable surplus.
            committed=number(row['outgoing'])-(number(row.get('outgoing_transit')) or Decimal(0))
            available=max(Decimal(0),number(row['stock'])-committed-number(row['retained_stock']))
            step=common_step(row)
            if step is None:
                warnings.append({'sku':sku,'reason':'Múltiplo de despacho no válido.'});donors=[];needs=[];break
            available=floor_step(available,step)
            need=max(Decimal(0),number(row['final_quantity']))
            if available>0:donors.append({'row':row,'left':available,'initial':available})
            elif need>0:needs.append({'row':row,'left':need,'initial':need})
        # Stockouts first, then lowest coverage, then delegation code for reproducibility.
        needs.sort(key=lambda n:(number(n['row']['inventory_position'])>0,
            number(n['row']['inventory_position'])/number(n['row']['daily_mean']) if number(n['row'].get('daily_mean')) and number(n['row']['daily_mean'])>0 else Decimal('Infinity'),n['row']['delegation']))
        donors.sort(key=lambda d:(-d['left'],d['row']['delegation']))
        def evidence(row):
            keys=('reserve_days','retained_stock','delegation','stock','incoming','outgoing','outgoing_transit','maximum_stock','inventory_position','final_quantity',
                'gross_sales','returns','total_demand','observed_days','consumption_method','daily_mean','daily_reference','monthly_mean','daily_std','safety_stock','minimum_stock','replenishment_point',
                'target_stock','effective_multiple','exit_multiple','adjusted_quantity','quantity_without_multiple',
                'parameters','calculation','manual_parameters','manually_excluded','source','consumption_basis')
            return {key:row.get(key) for key in keys}
        def movement(d,destination,quantity,kind,need=None,step=None):
            row=d['row'];before=d['left'];d['left']-=quantity
            trace={'version':1,'origin':evidence(row),'destination':evidence(need['row']) if need else None,
                'raw_surplus':float(max(Decimal(0),number(row['stock'])-number(row['outgoing'])+(number(row.get('outgoing_transit')) or Decimal(0))-number(row['retained_stock']))),
                'initial_surplus':float(d['initial']),'origin_before':float(before),'origin_after':float(d['left']),
                'already_allocated':float(d['initial']-before),'dispatch_step':float(step or common_step(row)),
                'destination_initial_need':float(need['initial']) if need else None,
                'destination_before':float(need['left']) if need else None,
                'destination_after':float(need['left']-quantity) if need else None,
                'quantity_before_rounding':float(min(before,need['left'])) if need else float(before),
                'sequence':len(material_moves)+1,'prior_movements':list(material_moves),
                'remaining_needs':([{'delegation':n['row']['delegation'],'quantity':float(n['left']),
                    'dispatch_step':float(common_step(row,n['row'])),
                    'assignable':float(floor_step(min(before,n['left']),common_step(row,n['row'])))} for n in needs if n['left']>0] if kind=='RETURN_CENTRAL' else [])}
            move={'sku':sku,'description':row['description'],'unit_type':row.get('unit_type',''),
                'from_delegation':row['delegation'],'to_delegation':destination,'quantity':float(quantity),
                'kind':kind,'reserve_days':reserve_days,'origin_retained_stock':row['retained_stock'],'origin_maximum_stock':row['maximum_stock'],'origin_transferable_surplus':float(d['initial']),
                'calculation_detail':trace}
            moves.append(move)
            material_moves.append({key:move[key] for key in ('from_delegation','to_delegation','quantity','kind')})
        for need in needs:
            for donor in donors:
                if need['left']<=0:break
                step=common_step(donor['row'],need['row'])
                qty=floor_step(min(donor['left'],need['left']),step)
                if qty>0:
                    movement(donor,need['row']['delegation'],qty,'TRANSFER',need,step);need['left']-=qty
        for donor in donors:
            if donor['left']>0:movement(donor,'00',donor['left'],'RETURN_CENTRAL')
        for need in needs:
            if need['left']>0:unmet.append({'sku':sku,'delegation':need['row']['delegation'],'quantity':float(need['left']),'unit_type':need['row'].get('unit_type','')})
    return {'movements':moves,'unmet_needs':unmet,'material_warnings':warnings,
        'summary':{'materials':len({m['sku'] for m in moves}),'transfers':sum(m['kind']=='TRANSFER' for m in moves),
                   'returns_to_central':sum(m['kind']=='RETURN_CENTRAL' for m in moves),'unmet_needs':len(unmet),'excluded_materials':len(warnings)}}


def rebased_planning_rows(db,scenario,delegation,basis,codes=None):
    """Recalculate from immutable saved sources, not live EXIT. Bound memory per source batch."""
    from .replenishment_engine import prepare_context,calculate_article
    batches=select(Result.payload['source_batch'].as_integer()).where(Result.scenario_id==scenario.id,Result.delegation==delegation)
    if codes is not None:batches=batches.where(Result.sku.in_(codes))
    batch_numbers=list(db.scalars(batches.distinct()))
    output=[]
    for number in batch_numbers:
        query=select(Result).where(Result.scenario_id==scenario.id,Result.delegation==delegation)
        if codes is not None:query=query.where(Result.sku.in_(codes))
        if number is None:query=query.where(Result.payload['source_batch'].as_integer().is_(None))
        else:query=query.where(Result.payload['source_batch'].as_integer()==number)
        source=(db.scalar(select(Batch.source).join(Job,Job.id==Batch.job_id).where(Job.scenario_id==scenario.id,Batch.number==number))
                if scenario.source_snapshot.get('batched') else scenario.source_snapshot)
        if not source:raise HTTPException(409,'Falta la instantánea del histórico. Recalcula la delegación antes de usar otro criterio.')
        if len(source['articles'])>1000:raise HTTPException(409,'El cálculo antiguo no guarda este criterio por bloques. Recalcula esa delegación con media, mediana y moda antes de redistribuir.')
        articles={article['sku']:article for article in source['articles']}
        params={**scenario.temporary_parameters,'consumption_basis':basis}
        context=prepare_context(source,[delegation],scenario.policies_snapshot,params)
        for stored in db.scalars(query):
            old=stored.payload
            if stored.sku not in articles:raise HTTPException(409,'Falta un material en la instantánea. Recalcula la delegación.')
            row=calculate_article(articles[stored.sku],delegation,context,{**old.get('manual_parameters',{}),'consumption_basis':basis})
            if old.get('adjusted_quantity') is not None:row['final_quantity']=old['adjusted_quantity'];row['adjusted_quantity']=old['adjusted_quantity']
            if old.get('manually_excluded'):row['final_quantity']=0;row['manually_excluded']=True
            row['manual_parameters']=old.get('manual_parameters',{})
            output.append({key:row.get(key) for key in ('sku','delegation','description','unit_type','stock','incoming','outgoing','maximum_stock',
                'gross_sales','returns','total_demand','observed_days','consumption_method','inventory_position','final_quantity','effective_multiple','statistic_available','daily_reference','monthly_mean','daily_std',
                'safety_stock','minimum_stock','replenishment_point','target_stock','exit_multiple','adjusted_quantity','quantity_without_multiple',
                'parameters','calculation','manual_parameters','manually_excluded')}|{'daily_mean':row['daily_reference']})
    return output


def calculate_redistribution(db,consumption_basis='MEAN',codes=None,reserve_days=None):
    current={code:row for code,row in current_calculations(db).items() if code in DELEGATIONS}
    missing=[{'code':d,'name':name} for d,name in DELEGATIONS.items() if d not in current]
    if missing:raise HTTPException(409,{'message':'Faltan cálculos guardados. Calcula todas las delegaciones antes de redistribuir.','missing_delegations':missing})
    # Lock snapshots as well as the registry: manual result adjustments serialize with this proposal.
    scenarios={s.id:s for s in db.scalars(select(Scenario).where(Scenario.id.in_({r.scenario_id for r in current.values()})).order_by(Scenario.id).with_for_update()).all()}
    rows=[];calculations=[];ranges=set()
    for code,pointer in sorted(current.items()):
        scenario=scenarios[pointer.scenario_id]
        # Read only the planning fields, not monthly history/recommendations for
        # tens of thousands of materials. The source snapshots remain untouched.
        from .replenishment import basis_expression
        payload=basis_expression(Result.payload,consumption_basis)
        columns=[Result.sku,Result.delegation]
        columns += [payload[key].as_string().label(key) for key in ('description','unit_type','consumption_method')]
        columns += [payload[key].as_float().label(key) for key in ('stock','incoming','outgoing','maximum_stock','inventory_position','final_quantity','daily_mean','effective_multiple')]
        columns += [payload['statistic_available'].as_boolean().label('statistic_available')]
        columns += [payload[key].as_float().label(key) for key in ('gross_sales','returns','total_demand','observed_days','daily_reference','monthly_mean','daily_std','safety_stock','minimum_stock',
            'replenishment_point','target_stock','exit_multiple','adjusted_quantity','quantity_without_multiple')]
        columns += [payload[key].label(key) for key in ('parameters','calculation','manual_parameters')]
        columns += [payload['manually_excluded'].as_boolean().label('manually_excluded')]
        first_row=len(rows)
        if consumption_basis in scenario.source_snapshot.get('consumption_bases',[]) and len(scenario.source_snapshot.get('consumption_bases',[]))>1:
            columns=[column for column in columns if getattr(column,'name',None)!='daily_mean']+[payload['daily_reference'].as_float().label('daily_mean')]
            query=select(*columns).where(Result.scenario_id==scenario.id,Result.delegation==code)
            if codes is not None:query=query.where(Result.sku.in_(codes))
            rows.extend(dict(row) for row in db.execute(query).mappings())
        elif consumption_basis!='MEAN' or scenario.temporary_parameters.get('consumption_basis','MEAN')!='MEAN':
            rows.extend(rebased_planning_rows(db,scenario,code,consumption_basis,codes))
        else:
            query=select(*columns).where(Result.scenario_id==scenario.id,Result.delegation==code)
            if codes is not None:query=query.where(Result.sku.in_(codes))
            rows.extend(dict(row) for row in db.execute(query).mappings())
        for row in rows[first_row:]:
            row['consumption_basis']=consumption_basis
            row['source']={'scenario_id':scenario.public_id,'version':scenario.version,'fingerprint':scenario.source_fingerprint,
                'captured_at':scenario.source_snapshot['captured_at'],'date_from':scenario.filters['date_from'],'date_to':scenario.filters['date_to']}
        ranges.add((scenario.filters['date_from'],scenario.filters['date_to']))
        calculations.append({'delegation':code,'name':DELEGATIONS[code],'scenario_id':scenario.public_id,
            'captured_at':scenario.source_snapshot['captured_at'],'date_from':scenario.filters['date_from'],'date_to':scenario.filters['date_to']})
    result=redistribution(rows,reserve_days)
    proposal={**result,'calculations':calculations,'warnings':(['Los cálculos utilizan periodos de ventas diferentes. Revisa las fechas antes de aplicar la propuesta.'] if len(ranges)>1 else []),
        'read_only_exit':True,'reserve_days':reserve_days,'consumption_basis':consumption_basis,'consumption_basis_label':{'MEAN':'Media','MEDIAN':'Mediana','MODE':'Moda'}[consumption_basis]}
    proposal['fingerprint']=hashlib.sha256(json.dumps(proposal,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()
    return proposal
