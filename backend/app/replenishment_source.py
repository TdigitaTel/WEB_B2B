"""Fuentes EXIT del MVP. Exclusivamente SELECT; tránsitos agrupados mediante los almacenes configurados."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from .erp_db import connect_sqlserver, _insert_article_filter_codes

DELEGATIONS = {'01':'San Diego / A Coruña','02':'Ferrol','04':'Santiago','05':'Sanxenxo'}
CALCULATION_DELEGATIONS = {'00':'Almeiras',**DELEGATIONS}
MAX_ARTICLES = 20000
HARD_MAX_ARTICLES = 100000

def number(value):
    result=float(value or 0)
    if result != result or abs(result)==float('inf'):
        raise ValueError('EXIT devolvió una cantidad no finita')
    return result

def dispatch_multiple(value):
    try:
        return number(value) if value is not None else None
    except (TypeError, ValueError):
        return None

def stamp(value):
    return value.isoformat() if isinstance(value,(date,datetime)) else str(value) if value is not None else None

def unit_expression(cursor):
    # Quantities are EXIT Unidades/UnidadSaldo: use the article base unit, never infer rolls from the description.
    cursor.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s",('dbo','articulos'))
    existing={str(row['COLUMN_NAME']).lower():str(row['COLUMN_NAME']) for row in cursor.fetchall()}
    candidates=[existing[name.lower()] for name in ('UnidadMedida1_','UnidadMedidaVentas','UnidadMedida','UnidadVenta','EX_tipounidad') if name.lower() in existing]
    values=["NULLIF(LTRIM(RTRIM(CONVERT(varchar(80),["+name.replace("]","]]")+"]))),'')" for name in candidates]
    expression='COALESCE('+','.join([*values,"'Sin unidad'"])+')' if values else "'Sin unidad'"
    origin='CASE '+ ' '.join(f"WHEN {value} IS NOT NULL THEN '{name.replace(chr(39),chr(39)*2)}'" for name,value in zip(candidates,values))+" ELSE 'Sin unidad' END" if values else "'Sin unidad'"
    return expression,origin


def category_exclusion(cursor,excluded_codes):
    if not excluded_codes:return ''
    cursor.execute('CREATE TABLE #HiddenArticles (article_code nvarchar(100) PRIMARY KEY)')
    _insert_article_filter_codes(cursor,'#HiddenArticles',excluded_codes)
    return " AND NOT EXISTS (SELECT 1 FROM #HiddenArticles hidden WHERE hidden.article_code = LTRIM(RTRIM(CONVERT(nvarchar(100),codigoarticulo))))"


def list_replenishment_codes(skus: list[str] | None, max_articles: int, excluded_codes: list[str] | None = None):
    """Freeze only the active article worklist; do not load sales or stocks here."""
    if skus == []:
        return []
    codes=[]
    with connect_sqlserver() as connection, connection.cursor() as cursor:
        exclusion=category_exclusion(cursor,excluded_codes)
        batches=[None] if skus is None else [skus[i:i+1000] for i in range(0,len(skus),1000)]
        for batch in batches:
            where='CodigoEmpresa=1 AND inactivo=0'+exclusion;params=()
            if batch is not None:
                where+=' AND codigoarticulo IN ('+','.join(['%s']*len(batch))+')';params=tuple(batch)
            cursor.execute(f'SELECT TOP {max_articles+1} codigoarticulo FROM dbo.articulos WHERE {where} ORDER BY codigoarticulo',params)
            codes.extend(str(row['codigoarticulo']).strip() for row in cursor.fetchall())
            if len(codes)>max_articles:
                raise ValueError(f'La selección supera el límite de {max_articles:,} artículos. Amplía el límite o acota los filtros.')
    if len(codes)!=len(set(codes)):
        raise ValueError('EXIT devuelve códigos de artículo duplicados; revisa la selección antes de calcular.')
    return sorted(codes)


def read_replenishment_source(start: date, end: date, skus: list[str] | None = None, max_articles: int = MAX_ARTICLES, excluded_codes: list[str] | None = None):
    """Empresa 1 para ventas. La vista de stock no tiene empresa en el esquema indicado."""
    if not isinstance(max_articles,int) or not 1<=max_articles<=HARD_MAX_ARTICLES:
        raise ValueError('El límite debe estar entre 1 y 100.000 artículos')
    captured=datetime.now(timezone.utc).isoformat()
    if skus == []:
        return {'consumption_method':'NET_PERIOD_V2','captured_at':captured,'article_limit':max_articles,'sales_delegations':['00','01','02','04','05'],'company':1,'start':start.isoformat(),'end':end.isoformat(),'articles':[],'sales':[],'stocks':[]}
    if skus is not None and len(skus)>max_articles:
        raise ValueError(f'La selección supera el límite configurado de {max_articles:,} artículos. Amplíalo en Configuración o acota los filtros')
    article_rows=[]; sales=[]; stocks=[]; transits=[]; almeiras_stock={}
    from .replenishment_transit import add_transits,stock_warehouse_map
    warehouse_mapping=stock_warehouse_map()
    almeiras_warehouses=sorted(code for code,delegation in warehouse_mapping.items() if delegation=='00')
    if not almeiras_warehouses:
        raise ValueError('Configura al menos un almacén activo para stock de Almeiras en Delegaciones y almacenes antes de calcular.')
    with connect_sqlserver() as connection, connection.cursor() as cursor:
        unit,unit_origin=unit_expression(cursor)
        exclusion=category_exclusion(cursor,excluded_codes)
        cursor.execute("SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='dbo' AND TABLE_NAME='vis_ex_stockarticuloalmacen'")
        stock_columns={str(row['COLUMN_NAME']).lower() for row in cursor.fetchall()}
        if not {'codigoarticulo','codigoalmacen','unidadsaldo'}.issubset(stock_columns):
            raise ValueError('La vista de stock por almacén de EXIT no tiene los campos necesarios para calcular Almeiras.')
        batches=[None] if skus is None else [skus[i:i+1000] for i in range(0,len(skus),1000)]
        for batch in batches:
            where='CodigoEmpresa=1 AND inactivo=0'+exclusion
            params=[]
            if batch is not None:
                where+=' AND codigoarticulo IN ('+','.join(['%s']*len(batch))+')';params.extend(batch)
            cursor.execute(f'''SELECT TOP {max_articles+1} codigoarticulo, descripcionarticulo, {unit} AS replenishment_unit, {unit_origin} AS unit_source,
                inactivo, fechaalta, EX_multiplo, codigoalternativo7, codigoalternativo8, codigoalternativo9, codigoalternativo10
                FROM dbo.articulos WHERE {where} ORDER BY codigoarticulo''',tuple(params))
            article_rows.extend(cursor.fetchall())
        if len(article_rows)>max_articles:
            raise ValueError(f'Hay más de {max_articles:,} artículos. Amplía el límite en Configuración o acota la selección')
        articles=[]; seen=set()
        for raw in article_rows:
            row={str(k).lower():v for k,v in raw.items()}
            sku=str(row['codigoarticulo']).strip()
            if sku in seen:raise ValueError(f'Código de artículo duplicado en EXIT: {sku}')
            seen.add(sku)
            articles.append({'sku':sku,'description':str(row.get('descripcionarticulo') or sku),
                'exit_multiple':dispatch_multiple(row.get('ex_multiplo')),'unit_type':str(row.get('replenishment_unit') or 'Sin unidad').strip(),'unit_source':str(row.get('unit_source') or 'Sin unidad'),'created_at':stamp(row.get('fechaalta')),
                'alternatives':{str(i):str(row.get(f'codigoalternativo{i}') or '') for i in range(7,11)}})
        codes=[row['sku'] for row in articles]
        for offset in range(0,len(codes),1000):
            batch=codes[offset:offset+1000];marks=','.join(['%s']*len(batch))
            cursor.execute(f'''SELECT avl.CodigoArticulo AS sku, avc.IdDelegacion AS delegation,
                CONVERT(date,avc.FechaAlbaran) AS day,
                SUM(CASE WHEN avl.Unidades>0 THEN avl.Unidades ELSE 0 END) AS sold,
                SUM(CASE WHEN avl.Unidades<0 THEN -avl.Unidades ELSE 0 END) AS returned
                FROM dbo.AlbaranVentaCabecera avc INNER JOIN dbo.AlbaranVentaLineas avl
                ON avc.NumeroAlbaran=avl.NumeroAlbaran AND avc.EjercicioAlbaran=avl.EjercicioAlbaran
                AND avc.CodigoEmpresa=avl.CodigoEmpresa AND avc.SerieAlbaran=avl.SerieAlbaran
                WHERE avc.CodigoEmpresa=1 AND avc.FechaAlbaran>=%s AND avc.FechaAlbaran<%s
                AND avc.IdDelegacion IN ('00','01','02','04','05') AND avl.CodigoArticulo IN ({marks})
                GROUP BY avl.CodigoArticulo,avc.IdDelegacion,CONVERT(date,avc.FechaAlbaran)''',
                (start,end+timedelta(days=1),*batch))
            sales.extend({'sku':str(row['sku']).strip(),'delegation':str(row['delegation']).strip(),
                'day':stamp(row['day'])[:10],'sold':number(row['sold']),'returned':number(row['returned'])} for row in cursor.fetchall())
            cursor.execute(f'''SELECT CodigoArticulo AS sku, IdDelegacion AS delegation, UnidadSaldo AS stock,
                PendienteRecibir AS incoming, PendienteServir AS outgoing FROM dbo.VIS_EX_StockVentasDelegacion
                WHERE IdDelegacion IN ('00','01','02','04','05') AND CodigoArticulo IN ({marks})''',tuple(batch))
            stocks.extend({'sku':str(row['sku']).strip(),'delegation':str(row['delegation']).strip(),
                'stock':number(row['stock']),'incoming':number(row['incoming']),'outgoing':number(row['outgoing'])} for row in cursor.fetchall())
            warehouse_marks=','.join(['%s']*len(almeiras_warehouses))
            cursor.execute(f'''SELECT CodigoArticulo AS sku, SUM(COALESCE(UnidadSaldo,0)) AS stock
                FROM dbo.vis_ex_stockarticuloalmacen
                WHERE CodigoAlmacen IN ({warehouse_marks}) AND CodigoArticulo IN ({marks})
                {"AND CodigoEmpresa=%s" if 'codigoempresa' in stock_columns else ''}
                GROUP BY CodigoArticulo''',tuple(almeiras_warehouses+batch+([1] if 'codigoempresa' in stock_columns else [])))
            for row in cursor.fetchall():
                almeiras_stock[str(row['sku']).strip()]=number(row['stock'])
            from .replenishment_transit import fetch_transits
            transits.extend(fetch_transits(cursor,batch))
    keys=[(row['sku'],row['delegation']) for row in stocks]
    if len(keys)!=len(set(keys)):
        raise ValueError('La vista de stock devuelve más de una fila por artículo/delegación. No se sumará stock consolidado duplicado')
    for row in stocks:
        if row['delegation']=='00':
            row['stock']=almeiras_stock.get(row['sku'],0)
            row['stock_warehouses']=almeiras_warehouses
            row['stock_source']='ALMEIRAS_WAREHOUSES'
    add_transits(stocks,transits,warehouse_mapping)
    return {'interchanges_included':True,'warehouse_mapping':warehouse_mapping,'transits':transits,'consumption_method':'NET_PERIOD_V2','captured_at':datetime.now(timezone.utc).isoformat(),'extraction_started_at':captured,'article_limit':max_articles,'sales_delegations':['00','01','02','04','05'],'company':1,'start':start.isoformat(),'end':end.isoformat(),
            'articles':articles,'sales':sales,'stocks':stocks}


def read_procurement_terms(codes):
    """Purchase planning metadata from company 1; unmatched brands never hide an article."""
    if not codes:return {}
    output={}
    with connect_sqlserver() as connection, connection.cursor() as cursor:
        for offset in range(0,len(codes),1000):
            batch=codes[offset:offset+1000];marks=','.join(['%s']*len(batch))
            cursor.execute(f'''SELECT a.CodigoArticulo AS sku, a.Aprovisionamiento AS coverage_days,
                a.DiasReposicion AS lead_days, a.CodigoMarca AS brand_code, m.DescripcionMarca AS brand_name
                FROM dbo.articulos a LEFT JOIN dbo.Marcas m ON a.CodigoMarca=m.CodigoMarca AND a.CodigoEmpresa=m.CodigoEmpresa
                WHERE a.CodigoEmpresa=1 AND a.CodigoArticulo IN ({marks})''',tuple(batch))
            for row in cursor.fetchall():
                sku=str(row['sku']).strip()
                if sku in output:raise ValueError('EXIT devuelve artículos o marcas duplicados en la empresa 1; revisa el maestro antes de calcular.')
                output[sku]={'procurement_coverage_days':dispatch_multiple(row['coverage_days']),
                    'procurement_lead_days':dispatch_multiple(row['lead_days']),
                    'brand_code':str(row['brand_code']).strip() if row['brand_code'] is not None else '',
                    'brand_name':str(row['brand_name'] or '').strip()}
    if set(output)!=set(codes):raise ValueError('Faltan datos de aprovisionamiento de algún material en la empresa 1.')
    return output


def read_company_abc_consumption(start: date, end: date):
    """Ventas netas de toda la empresa para ABC, sin acotar por filtros de artículo."""
    with connect_sqlserver() as connection, connection.cursor() as cursor:
        cursor.execute('''SELECT avl.CodigoArticulo AS sku, avc.IdDelegacion AS delegation,
            SUM(COALESCE(avl.Unidades,0)) AS consumption
            FROM dbo.AlbaranVentaCabecera avc INNER JOIN dbo.AlbaranVentaLineas avl
            ON avc.NumeroAlbaran=avl.NumeroAlbaran AND avc.EjercicioAlbaran=avl.EjercicioAlbaran
            AND avc.CodigoEmpresa=avl.CodigoEmpresa AND avc.SerieAlbaran=avl.SerieAlbaran
            WHERE avc.CodigoEmpresa=1 AND avc.FechaAlbaran>=%s AND avc.FechaAlbaran<%s
            GROUP BY avl.CodigoArticulo,avc.IdDelegacion''', (start,end+timedelta(days=1)))
        return [{'sku':str(row['sku'] or '').strip(), 'delegation':str(row['delegation'] or '').strip(),
                 'consumption':str(row['consumption'] or 0)} for row in cursor.fetchall()]
