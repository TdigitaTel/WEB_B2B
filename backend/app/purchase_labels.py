"""Receipt list and printing, scoped to the operator's assigned delegations."""
import logging
from datetime import date
from fastapi import APIRouter,Depends,HTTPException,Query,Response
from .auth import require_roles,audit
from .db import get_db
from .models import User
from .delivery_labels import PrintIn,scoped_delegations
from .erp_db import fetch_product_image
from .label_images import load_images
from .label_settings import user_config
from .purchase_label_pdf import generate_pdf,page_count
from . import purchase_label_source as source
from . import label_article_rules

router=APIRouter(prefix='/api/v1/store/purchase-labels',tags=['Etiquetas de compra'])
operator=require_roles('ADMIN','OPERADOR_TIENDA')
logger=logging.getLogger(__name__)


@router.get('/options')
def options(user:User=Depends(operator),db=Depends(get_db)):
    try:
        seats=scoped_delegations(user,db)
        return {'delegations':[{'id':d.id,'code':d.code,'name':d.name} for d in seats]}
    except Exception as exc:
        logger.exception('Error consultando delegaciones autorizadas para compras')
        raise HTTPException(503,'No se pudieron consultar tus delegaciones autorizadas') from exc


@router.get('')
def listing(number:str=Query('',max_length=100),supplier:str=Query('',max_length=200),date_from:date|None=None,date_to:date|None=None,
            delegation:str=Query('',max_length=80),page:int=Query(1,ge=1,le=10000),
            user:User=Depends(operator),db=Depends(get_db)):
    if date_from and date_to and date_from>date_to:raise HTTPException(422,'La fecha desde no puede ser posterior a hasta')
    try:
        seats=scoped_delegations(user,db)
        allowed=[(d.company,d.code) for d in seats if not delegation or delegation==d.id]
        if delegation and not allowed:raise HTTPException(403,'Delegación no autorizada')
        rows=source.fetch_receipts(allowed,number=number,supplier=supplier,date_from=date_from,date_to=date_to,offset=(page-1)*25,limit=26)
        names={(d.company,d.code):d.name for d in seats}
        for row in rows:row['delegation_name']=names.get((row['company'],row['delegation']),'')
        return {'items':rows[:25],'page':page,'has_more':len(rows)>25,
                'delegations':[{'id':d.id,'code':d.code,'name':d.name} for d in seats]}
    except HTTPException:raise
    except Exception as exc:
        logger.exception('Error consultando albaranes de compra')
        raise HTTPException(503,'No se pudieron consultar los albaranes de compra en EXIT') from exc


@router.post('/pdf')
def print_labels(data:PrintIn,user:User=Depends(operator),db=Depends(get_db)):
    try:
        seats=scoped_delegations(user,db);names={(d.company,d.code):d.name for d in seats}
        allowed=list(names);config=user_config(db,user,'PURCHASE_DELIVERY');copies=config['copies']
        jobs=[];total=0;identities=set()
        for job in data.documents:
            identity=(job.company,job.year,job.series.strip(),job.number)
            if identity in identities:raise HTTPException(422,'Albarán repetido en la selección')
            identities.add(identity)
            rows=source.fetch_receipts(allowed,identity=identity,limit=1)
            if len(rows)!=1:raise HTTPException(404,'Albarán no encontrado o fuera de tus delegaciones autorizadas')
            note=rows[0];note['delegation_name']=names.get((note['company'],note['delegation']),'')
            if not note['items']:raise HTTPException(422,'El albarán no tiene materiales imprimibles')
            if job.detail:label_article_rules.annotate(db,note['company'],note['items'],sku_key='sku',quantity_key='quantity',include_kardex=data.include_kardex)
            total+=page_count(note['items'],job.detail,job.packing)*copies
            if total>500:raise HTTPException(422,'Selecciona como máximo 500 etiquetas por impresión')
            jobs.append((note,job.detail,job.packing))
        if not total:raise HTTPException(422,'No hay etiquetas individuales; selecciona packing o revisa las reglas')
        images=load_images(db,(line['sku'] for note,detail,_ in jobs if detail for line in note['items']),fetch_product_image) if config['show_images'] else {}
        pdf=generate_pdf(jobs,images,copies=copies,height_mm=config['height_mm'],show_images=config['show_images'])
        audit(db,user,'PURCHASE_LABELS_GENERATED','PURCHASE_RECEIPTS',None,{'documents':[list(i) for i in sorted(identities)],'labels':total,'include_kardex':data.include_kardex})
        db.commit()
        return Response(pdf,media_type='application/pdf',headers={'Content-Disposition':'inline; filename="etiquetas-compras.pdf"','Cache-Control':'no-store','X-Label-Count':str(total),'X-Label-Width':str(config['width_mm']),'X-Label-Height':str(config['height_mm'])})
    except HTTPException:raise
    except ValueError as exc:raise HTTPException(422,str(exc)) from exc
    except Exception as exc:
        logger.exception('Error generando etiquetas de compra')
        raise HTTPException(503,'No se pudieron generar las etiquetas de compra en EXIT') from exc
