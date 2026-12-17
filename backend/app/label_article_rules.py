"""Central rules for individual labels. Packing always lists the original items."""
from decimal import Decimal, InvalidOperation
from fastapi import APIRouter,Depends,HTTPException,Query
from pydantic import BaseModel,ConfigDict,Field
from typing import Literal
from sqlalchemy import select,func,or_
from .auth import require_roles,audit
from .db import get_db
from .erp_db import connect_sqlserver
from .models import LabelArticleSettings,LabelArticleRule,MaterialFamily,MaterialArea,Product,User

router=APIRouter(prefix='/api/v1/store/label-settings/article-rules',tags=['Reglas de etiquetas'])
manager=require_roles('ADMIN','OPERADOR_TIENDA')

class RuleIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    scope:Literal['FAMILY','SKU']
    key:str
    mode:Literal['LINE','UNIT','NONE','INHERIT']

class GeneralIn(BaseModel):
    model_config=ConfigDict(extra='forbid')
    exclude_kardex:bool=Field(strict=True)


def kardex_exclusion_enabled(db):
    row=db.get(LabelArticleSettings,1)
    return row.exclude_kardex if row else True


@router.get('/configuration')
def configuration(user:User=Depends(manager),db=Depends(get_db)):
    return {'exclude_kardex':kardex_exclusion_enabled(db)}


@router.put('/configuration')
def save_configuration(data:GeneralIn,user:User=Depends(manager),db=Depends(get_db)):
    row=db.get(LabelArticleSettings,1)
    previous=row.exclude_kardex if row else True
    if row is None:
        row=LabelArticleSettings(id=1);db.add(row)
    row.exclude_kardex=data.exclude_kardex;row.updated_by=user.id
    audit(db,user,'LABEL_GENERAL_SETTINGS_SAVED','LABEL_SETTINGS','1',{'previous_exclude_kardex':previous,'exclude_kardex':data.exclude_kardex})
    db.commit()
    return {'exclude_kardex':row.exclude_kardex}


@router.get('/families')
def families(user:User=Depends(manager),db=Depends(get_db)):
    rows=db.execute(select(MaterialFamily,MaterialArea.name,func.count(Product.id)).join(MaterialArea,MaterialArea.id==MaterialFamily.area_id).outerjoin(Product,Product.material_family_id==MaterialFamily.id).group_by(MaterialFamily.id,MaterialArea.name).order_by(MaterialArea.name,MaterialFamily.name)).all()
    rules={r.scope_key:r.mode for r in db.scalars(select(LabelArticleRule).where(LabelArticleRule.scope=='FAMILY'))}
    return {'items':[{'id':f.id,'name':f.name,'area':area,'count':count,'mode':rules.get(str(f.id),'LINE')} for f,area,count in rows]}

@router.get('/products')
def products(q:str=Query('',max_length=100),family_id:int|None=None,user:User=Depends(manager),db=Depends(get_db)):
    stmt=select(Product,MaterialFamily.name).outerjoin(MaterialFamily,MaterialFamily.id==Product.material_family_id)
    if family_id is not None:stmt=stmt.where(Product.material_family_id==family_id)
    if q.strip():
        term=q.strip();stmt=stmt.where(or_(Product.sku.contains(term,autoescape=True),Product.short_description.icontains(term,autoescape=True)))
    rows=db.execute(stmt.order_by(Product.sku).limit(50)).all()
    overrides={r.scope_key:r.mode for r in db.scalars(select(LabelArticleRule).where(LabelArticleRule.scope=='SKU',LabelArticleRule.scope_key.in_([p.sku for p,_ in rows])))}
    return {'items':[{'sku':p.sku,'name':p.short_description,'family':family or 'Sin familia','mode':overrides.get(p.sku,'INHERIT')} for p,family in rows]}

@router.put('')
def save(data:RuleIn,user:User=Depends(manager),db=Depends(get_db)):
    key=data.key.strip()
    if data.scope=='FAMILY':
        if not key.isdigit() or not db.get(MaterialFamily,int(key)):raise HTTPException(422,'Familia no encontrada')
        key=str(int(key))
    elif not key or not db.scalar(select(Product.id).where(Product.sku==key)):
        raise HTTPException(422,'Material no encontrado')
    row=db.get(LabelArticleRule,(data.scope,key))
    previous=row.mode if row else None
    if data.mode=='INHERIT' or (data.scope=='FAMILY' and data.mode=='LINE'):
        if row:db.delete(row)
    else:
        if row is None:row=LabelArticleRule(scope=data.scope,scope_key=key);db.add(row)
        row.mode=data.mode;row.updated_by=user.id
    audit(db,user,'LABEL_ARTICLE_RULE_SAVED','LABEL_RULE',f'{data.scope}:{key}',{'previous':previous,'mode':data.mode})
    db.commit();return {'scope':data.scope,'key':key,'mode':data.mode}


def modes_for(db,skus):
    skus=set(skus)
    if not skus:return {}
    products=db.execute(select(Product.sku,Product.material_family_id).where(Product.sku.in_(skus))).all()
    families={family for _,family in products if family is not None}
    rules=list(db.scalars(select(LabelArticleRule).where(or_(
        (LabelArticleRule.scope=='SKU') & LabelArticleRule.scope_key.in_(skus),
        (LabelArticleRule.scope=='FAMILY') & LabelArticleRule.scope_key.in_([str(x) for x in families])))))
    indexed={(r.scope,r.scope_key):r.mode for r in rules}
    return {sku:indexed.get(('SKU',sku),indexed.get(('FAMILY',str(family)),'LINE')) for sku,family in products} | {sku:indexed[('SKU',sku)] for sku in skus if ('SKU',sku) in indexed}


def fetch_kardex_flags(company,skus):
    skus=sorted(set(skus));result={}
    if not skus:return result
    with connect_sqlserver() as conn,conn.cursor() as cursor:
        for start in range(0,len(skus),500):
            batch=skus[start:start+500]
            sql='SELECT CodigoArticulo AS sku, EX_ArticuloKARDEX AS kardex FROM dbo.Articulos WHERE CodigoEmpresa=%s AND CodigoArticulo IN ('+','.join(['%s']*len(batch))+')'
            cursor.execute(sql,tuple([company,*batch]))
            for row in cursor.fetchall():
                sku=str(row['sku']).strip()
                if sku in result:raise ValueError(f'El artículo {sku} está duplicado en EXIT')
                result[sku]=row['kardex']
    return result


def annotate(db,company,items,*,sku_key,quantity_key,include_kardex=False):
    """Set individual counts without altering quantities or packing content."""
    skus=[str(item[sku_key]).strip() for item in items]
    modes=modes_for(db,skus)
    candidates=[sku for sku in skus if modes.get(sku,'LINE')!='NONE']
    exclude_kardex=kardex_exclusion_enabled(db) and not include_kardex
    flags=fetch_kardex_flags(company,candidates) if exclude_kardex and candidates else {}
    for item,sku in zip(items,skus):
        mode=modes.get(sku,'LINE')
        if mode=='NONE':item['_labels']=0;continue
        if exclude_kardex:
            flag=flags.get(sku)
            if flag not in (0,-1):raise ValueError(f'No se pudo confirmar si {sku} pertenece a Kardex en EXIT')
            if flag==-1:item['_labels']=0;continue
        if mode=='UNIT':
            try:value=Decimal(str(item[quantity_key]))
            except (InvalidOperation,ValueError,TypeError):raise ValueError(f'Cantidad no válida para {sku}') from None
            if not value.is_finite() or value<0 or value!=value.to_integral_value():
                raise ValueError(f'El material {sku} usa una etiqueta por unidad; su cantidad debe ser un número entero no negativo')
            item['_labels']=int(value)
        else:item['_labels']=1
        item['_per_unit']=mode=='UNIT'
    return items
