"""Read purchase receipt headers/lines from EXIT, preserving company-scoped keys."""
from .erp_db import connect_sqlserver, _discovered_column


def clean(value):
    return str(value if value is not None else '').strip()


def key(row):
    return (int(row['company']),int(row['year']),clean(row['series']),int(row['number']))


def fetch_receipts(allowed, *, number='', supplier='', date_from=None, date_to=None, offset=0, limit=26, identity=None):
    if not allowed:
        return []
    if not 1<=limit<=26 or offset<0:
        raise ValueError('Paginación no válida')
    scope=' OR '.join('(h.CodigoEmpresa=%s AND h.IdDelegacion=%s)' for _ in allowed)
    params=[v for company,delegation in allowed for v in (company,delegation)]
    where=['('+scope+')']
    if identity:
        where.append('h.CodigoEmpresa=%s AND h.EjercicioAlbaran=%s AND h.SerieAlbaran=%s AND h.NumeroAlbaran=%s')
        params.extend(identity)
    if number:
        number=number.strip().replace('[','[[]').replace('%','[%]').replace('_','[_]')
        where.append("CONCAT(h.EjercicioAlbaran,'/',h.SerieAlbaran,'/',h.NumeroAlbaran) LIKE %s")
        params.append('%'+number.replace('-','/')+'%')
    if supplier.strip():
        term=supplier.strip().replace('[','[[]').replace('%','[%]').replace('_','[_]')
        where.append('(CONVERT(varchar(200),h.CodigoProveedor) LIKE %s OR p.Nombre LIKE %s)')
        params.extend(('%'+term+'%','%'+term+'%'))
    if date_from:
        where.append('h.FechaAlbaran >= %s');params.append(date_from)
    if date_to:
        where.append('h.FechaAlbaran < DATEADD(day, 1, %s)');params.append(date_to)
    with connect_sqlserver() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT TABLE_NAME,COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA=%s AND TABLE_NAME IN (%s,%s)",
                           ('dbo','AlbaranCompraCabecera','AlbaranCompraLineas'))
            schema=cursor.fetchall()
        columns={(clean(row['TABLE_NAME']).lower(),clean(row['COLUMN_NAME']).lower()):clean(row['COLUMN_NAME']) for row in schema}
        header_warehouse=columns.get(('albarancompracabecera','codigoalmacen'))
        line_warehouse=columns.get(('albarancompralineas','codigoalmacen'))
        warehouse_select='h.'+_discovered_column(header_warehouse) if header_warehouse else 'NULL'
        line_warehouse_select='l.'+_discovered_column(line_warehouse) if line_warehouse else 'NULL'
        query="""SELECT h.CodigoEmpresa AS company, h.EjercicioAlbaran AS year,
            h.SerieAlbaran AS series, h.NumeroAlbaran AS number, h.FechaAlbaran AS date,
            h.IdDelegacion AS delegation, """+warehouse_select+""" AS warehouse,
            h.CodigoProveedor AS supplier_code, p.Nombre AS supplier_name,
            h.EjercicioPedido AS order_year, h.SeriePedido AS order_series, h.NumeroPedido AS order_number
            FROM dbo.AlbaranCompraCabecera h
            LEFT JOIN dbo.Proveedores p ON p.CodigoEmpresa=h.CodigoEmpresa AND p.CodigoProveedor=h.CodigoProveedor
            WHERE """+' AND '.join(where)+"""
            ORDER BY h.FechaAlbaran DESC,h.CodigoEmpresa,h.EjercicioAlbaran DESC,h.SerieAlbaran,h.NumeroAlbaran DESC
            OFFSET %s ROWS FETCH NEXT %s ROWS ONLY"""
        with connection.cursor() as cursor:
            cursor.execute(query,tuple(params+[offset,limit]));headers=cursor.fetchall()
        if not headers:return []
        identities=[key(row) for row in headers]
        if len(set(identities))!=len(identities):
            raise ValueError('Hay albaranes de compra duplicados con la misma clave')
        conditions=' OR '.join('(l.CodigoEmpresa=%s AND l.EjercicioAlbaran=%s AND l.SerieAlbaran=%s AND l.NumeroAlbaran=%s)' for _ in identities)
        details="""SELECT l.CodigoEmpresa AS company,l.EjercicioAlbaran AS year,l.SerieAlbaran AS series,
            l.NumeroAlbaran AS number,l.CodigoArticulo AS sku,a.DescripcionArticulo AS description,
            l.CodigoAlternativo2 AS supplier_reference,l.Unidades AS quantity,l.EX_TipoUnidad AS unit,
            """+line_warehouse_select+""" AS warehouse
            FROM dbo.AlbaranCompraLineas l
            LEFT JOIN dbo.Articulos a ON a.CodigoEmpresa=l.CodigoEmpresa AND a.CodigoArticulo=l.CodigoArticulo
            WHERE ("""+conditions+""") AND l.CodigoArticulo IS NOT NULL AND LTRIM(RTRIM(l.CodigoArticulo))<>''
            ORDER BY l.CodigoEmpresa,l.EjercicioAlbaran,l.SerieAlbaran,l.NumeroAlbaran,l.CodigoArticulo"""
        with connection.cursor() as cursor:
            cursor.execute(details,tuple(value for identity in identities for value in identity));lines=cursor.fetchall()
    grouped={identity:[] for identity in identities}
    for line in lines:
        identity=key(line)
        if identity not in grouped:raise ValueError('La línea no pertenece al albarán consultado')
        grouped[identity].append({'sku':clean(line['sku']),'description':clean(line.get('description')) or clean(line['sku']),
            'supplier_reference':clean(line.get('supplier_reference')),'quantity':float(line.get('quantity') or 0),
            'unit':clean(line.get('unit')) or 'UD','warehouse':clean(line.get('warehouse'))})
    result=[]
    for row in headers:
        company,year,series,doc_number=key(row)
        doc_date=row.get('date')
        items=grouped[(company,year,series,doc_number)]
        header_code=clean(row.get('warehouse'))
        for item in items:
            if not item['warehouse']:item['warehouse']=header_code
        known=sorted({item['warehouse'] for item in items if item['warehouse']})
        if not known and header_code:known=[header_code]
        warehouse=', '.join(known) if known else 'No informado'
        if known and any(not item['warehouse'] for item in items):warehouse+=', sin informar'
        result.append({'id':f'{company}:{year}:{series}:{doc_number}','company':company,'year':year,'series':series,
            'number':doc_number,'date':doc_date.isoformat() if hasattr(doc_date,'isoformat') else clean(doc_date),
            'order_year':int(row['order_year']) if row.get('order_year') else None,
            'order_series':clean(row.get('order_series')),'order_number':int(row['order_number']) if row.get('order_number') else None,
            'supplier_code':clean(row.get('supplier_code')),'supplier_name':clean(row.get('supplier_name')),
            'delegation':clean(row.get('delegation')),'warehouse':warehouse,'items':items})
    return result
