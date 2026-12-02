"""Read-only EXIT interchange data. Header identities include series when present."""
from decimal import Decimal
from .erp_db import connect_sqlserver

TABLES=('MovimientoAlmacenCabecera','MovimientoAlmacenLineas','PedidoIntercambioCabecera','PedidoIntercambioLineas')


def clean(value):
    return str(value or '').strip()


def schema(cursor):
    cursor.execute("SELECT TABLE_NAME,COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_SCHEMA='dbo' AND TABLE_NAME IN (%s,%s,%s,%s)",TABLES)
    columns={name.casefold():{} for name in TABLES}
    for row in cursor.fetchall():
        table=clean(row['TABLE_NAME']).casefold();column=clean(row['COLUMN_NAME'])
        if table in columns:columns[table][column.casefold()]=column
    return columns


def series(columns,table,candidates):
    found=columns[table.casefold()]
    return next((found[c.casefold()] for c in candidates if c.casefold() in found),None)


def identities(columns):
    if not all(columns.get(table.casefold()) for table in TABLES):
        raise ValueError('No se pudo consultar la estructura completa de las tablas de EXIT')
    movement=('Serie','SerieMovimiento','SerieMovimientoAlmacen')
    order=('SeriePedido','Serie')
    mac=series(columns,TABLES[0],movement);mal=series(columns,TABLES[1],movement)
    pic=series(columns,TABLES[2],order);pil=series(columns,TABLES[3],order)
    link=series(columns,TABLES[0],('SeriePedidoIntercambio','SerieIntercambio'))
    if bool(mac)!=bool(mal) or bool(pic)!=bool(pil) or bool(pic)!=bool(link):
        raise ValueError('No se puede identificar la serie completa del intercambio en EXIT; revisa las columnas de cabeceras y líneas')
    return mac,mal,pic,pil,link


def fetch_headers(company,warehouse,kind='movement',number=None,year=None,page=1,preparation=False,page_size=50):
    with connect_sqlserver() as connection,connection.cursor() as cursor:
        columns=schema(cursor);mac,mal,pic,pil,link=identities(columns)
        join='pic.CodigoEmpresa=mac.CodigoEmpresa AND pic.EjercicioPedido=mac.EjercicioPedidoIntercambio AND pic.NumeroPedido=mac.NumeroPedidoIntercambio'
        if pic:join+=f' AND pic.[{pic}]=mac.[{link}]'
        where="mac.CodigoEmpresa=%s AND mac.CodigoAlmacen=%s AND mac.TipoMovimientoAlmacen='T'"
        params=[company,warehouse]
        if number is not None:
            where+=(' AND mac.Numero=%s' if kind=='movement' else ' AND pic.NumeroPedido=%s');params.append(number)
        if year is not None:
            where+=(' AND mac.Ejercicio=%s' if kind=='movement' else ' AND pic.EjercicioPedido=%s');params.append(year)
        if preparation:
            where+=' AND pic.EX_EstadoMovA=%s';params.append('Preparación')
        movement_series=f'mac.[{mac}]' if mac else "''"
        order_series=f'pic.[{pic}]' if pic else "''"
        ordering='mac.Ejercicio DESC,'+(f'mac.[{mac}],' if mac else '')+'mac.Numero DESC'
        cursor.execute(f'''SELECT mac.CodigoEmpresa AS company,mac.Ejercicio AS year,mac.Numero AS movement,
            {movement_series} AS movement_series,pic.EjercicioPedido AS order_year,{order_series} AS order_series,
            pic.NumeroPedido AS order_number,pic.FechaPedido AS requested_at,mac.EX_FechaPreparacion AS prepared_at,
            mac.CodigoAlmacen AS origin,mac.AlmacenContrapartida AS destination,
            pic.CodigoUsuario AS user_code,pic.NombreCorto AS user_name,pic.EX_EstadoMovA AS state
            FROM dbo.MovimientoAlmacenCabecera mac JOIN dbo.PedidoIntercambioCabecera pic ON {join}
            WHERE {where} ORDER BY {ordering}
            OFFSET {(page-1)*page_size} ROWS FETCH NEXT {page_size+1} ROWS ONLY''',tuple(params))
        rows=cursor.fetchall()
    result=[]
    for row in rows:
        item=dict(row)
        for name in ('movement_series','order_series','origin','destination','user_code','user_name','state'):item[name]=clean(item.get(name))
        for name in ('company','year','movement','order_year','order_number'):item[name]=int(item[name])
        for name in ('requested_at','prepared_at'):
            value=item.get(name);item[name]=value.isoformat() if hasattr(value,'isoformat') else clean(value) or None
        result.append(item)
    keys=[(r['company'],r['year'],r['movement_series'],r['movement']) for r in result]
    if len(set(keys))!=len(keys):raise ValueError('La relación de cabeceras devuelve movimientos duplicados; revisa la serie del pedido')
    return result


def fetch_lines(header):
    with connect_sqlserver() as connection,connection.cursor() as cursor:
        columns=schema(cursor);mac,mal,pic,pil,link=identities(columns)
        where='mal.CodigoEmpresa=%s AND mal.Ejercicio=%s AND mal.Numero=%s'
        params=[header['company'],header['year'],header['movement']]
        if mal:where+=f' AND mal.[{mal}]=%s';params.append(header['movement_series'])
        if 'tipomovimientoalmacen' in columns[TABLES[1].casefold()]:where+=" AND mal.TipoMovimientoAlmacen='T'"
        cursor.execute(f'''SELECT mal.CodigoArticulo AS article,mal.Unidades AS served,
            mal.EX_TipoMovALinKARDEX AS zone,a.EX_TipoUnidad AS unit,
            a.DescripcionArticulo AS description,a.CodigoAlternativo2 AS supplier_reference
            FROM dbo.MovimientoAlmacenLineas mal LEFT JOIN dbo.Articulos a
            ON a.CodigoEmpresa=mal.CodigoEmpresa AND a.CodigoArticulo=mal.CodigoArticulo
            WHERE {where}''',tuple(params))
        lines=cursor.fetchall()
        where='pil.CodigoEmpresa=%s AND pil.EjercicioPedido=%s AND pil.NumeroPedido=%s'
        params=[header['company'],header['order_year'],header['order_number']]
        if pil:where+=f' AND pil.[{pil}]=%s';params.append(header['order_series'])
        cursor.execute(f'''SELECT pil.CodigoArticulo AS article,SUM(pil.Unidades) AS requested
            FROM dbo.PedidoIntercambioLineas pil WHERE {where} GROUP BY pil.CodigoArticulo''',tuple(params))
        requested={clean(r['article']):r['requested'] for r in cursor.fetchall()}
    grouped={}
    for row in lines:
        article=clean(row['article']);zone=clean(row['zone']).upper()
        if zone not in ('KARDEX','SGA'):raise ValueError(f'El material {article} no tiene un tipo KARDEX o SGA reconocido')
        key=(zone,article)
        if key not in grouped:
            grouped[key]={'article':article,'zone':zone,'served':Decimal(0),'requested':requested.get(article),
                **{name:clean(row.get(name)) for name in ('unit','description','supplier_reference')}}
        grouped[key]['served']+=Decimal(str(row['served'] or 0))
    return sorted(grouped.values(),key=lambda r:(r['zone'],r['article']))
