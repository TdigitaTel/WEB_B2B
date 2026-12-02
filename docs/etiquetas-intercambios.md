# Etiquetas y packing de intercambios

## Uso

En **Albaranes y etiquetas → Intercambios**, filtra por almacén de origen autorizado, número de movimiento o número de pedido de intercambio y año. Cada fila es un movimiento real de EXIT; un pedido puede tener varios movimientos parciales.

Marca **Detalle por material**, **Packing**, o ambas opciones, y pulsa **Preparar etiquetas**. Se crea un único PDF. Si se seleccionan ambos, primero van las etiquetas de material y después las páginas del packing. La impresión normal del navegador permite elegir la impresora, papel **101,6 × 76,2 mm**, escala 100 % y **1 copia**: las copias generales ya están incluidas en el PDF. No utiliza QZ Tray.

La pantalla de **Albaranes de venta** mantiene las mismas dos opciones y su formato actual. No se ha añadido una nueva consulta de pedidos de venta: esta solicitud se refiere a los albaranes actuales.

## Diseño y cantidades

- **Detalle:** una etiqueta por artículo, con intercambio, movimiento y artículo en Code 128 vectorial; descripción, referencia del proveedor, fechas, usuario, almacenes, delegaciones, cantidades y procedencia SGA/Kardex.
- **Packing:** listado conjunto de materiales, con columnas de código/descripcion, procedencia, solicitada y servida, referencia proveedor y unidad. Incluye los códigos de barras de intercambio y movimiento en cada página, y página actual/total. No se divide en documentos independientes por KARDEX y SGA. La distribución añade páginas para conservar todas las descripciones y materiales.
- Si un artículo aparece en KARDEX y SGA, se muestra **una sola vez** con procedencia **KARDEX / SGA** y la cantidad servida sumada. La solicitada es la cantidad total del artículo en el pedido y se toma una vez; no se suma de nuevo por cada procedencia. Esto se aplica también al detalle por artículo.
- En distintos movimientos parciales del mismo pedido, «solicitada» sigue siendo el total del artículo del pedido y «servida» corresponde al movimiento. No sumar solicitadas de distintos movimientos como si fueran pedidos diferentes.

Ejemplo: solicitado 12; preparado 5 por Kardex y 3 por SGA → una fila, procedencia KARDEX / SGA, solicitada 12, servida 8. El packing y el detalle se imprimen en el mismo tamaño.

## Configuración y generación automática

En **Parámetros → Etiquetas por movimiento → Pedidos de intercambio**, configura copias generales (1 por defecto) y habilitación/generación automática por empresa, delegación de origen y **formato: Detalle por material / Packing**. Cada formato tiene su botón Guardar. Ya no se configura la separación de documentos por zona SGA/Kardex. El tamaño es fijo y este packing no incluye imágenes.

La configuración antigua de habilitación/automatismo por KARDEX/SGA se conserva como valor inicial para los nuevos formatos mientras no tengan configuración explícita. Si alguno de los tipos antiguos tenía generación automática habilitada, se ofrece inicialmente generación de ambos formatos, con todos los materiales. Una configuración explícita de Detalle o Packing prevalece sobre la antigua. Las instalaciones nuevas siguen teniendo automatismo desactivado por defecto.

El servicio `interchange-label-worker` consulta EXIT cada 10 segundos. El único estado disparador es **`PedidoIntercambioCabecera.EX_EstadoMovA = 'Preparación'`**. **Tránsito** y **Recibido** no generan etiquetas automáticas. Ni `MovimientoAlmacenLineas.EX_EstadoMovA` ni `EX_FechaPreparacion` disparan la generación.

Debe existir la cabecera de movimiento vinculada al pedido y sus líneas. Si el movimiento aún no existe cuando cambia el pedido, se recogerá en una revisión posterior mientras siga en Preparación. Una transición que comience y termine entre dos consultas puede no detectarse; para garantía de eventos se necesita un aviso/API desde EXIT. Este desarrollo solo lee EXIT.

La generación crea **un PDF por movimiento**, con los formatos automáticos habilitados. Cada identidad completa de movimiento se genera una sola vez en esta versión del formato, incluso tras reinicios o después de archivar el PDF. Cambios posteriores de cantidades/formato o una reimpresión se solicitan manualmente. El PDF es una captura del momento de generación. La primera revisión con este nuevo formato también recoge movimientos que ya estén en Preparación; los PDF anteriores separados por zona se conservan y no se modifican. Se pueden quitar de pendientes.

Los PDF aparecen en **Pendientes de impresión**, que se actualiza cada 15 segundos en la pantalla de Intercambios. Se pueden abrir/imprimir con el navegador. La generación es automática; la impresión física requiere confirmar la ventana del navegador. «Quitar de pendientes» archiva el trabajo y no afirma que la impresora haya terminado.

## Consulta de EXIT

- Cabeceras: `mac.CodigoEmpresa = pic.CodigoEmpresa`, `mac.EjercicioPedidoIntercambio = pic.EjercicioPedido`, `mac.NumeroPedidoIntercambio = pic.NumeroPedido`, tipo de movimiento `mac.TipoMovimientoAlmacen = 'T'`.
- Líneas de movimiento: empresa, ejercicio, número y serie cuando existe. Se consulta `mal.EX_TipoMovALinKARDEX` y se suman `mal.Unidades` por artículo/tipo. Antes de imprimir, se reúnen los tipos de cada artículo.
- Líneas del pedido: empresa, ejercicio de pedido, número y serie cuando existe. Primero `SUM(pil.Unidades) GROUP BY pil.CodigoArticulo`, y después se busca el artículo del movimiento en ese resultado. No hay un cruce de todas las líneas de ambas tablas. Si falta artículo en el pedido se indica «Sin línea en pedido», sin inventar cero.
- Artículos: `a.CodigoEmpresa = mal.CodigoEmpresa AND a.CodigoArticulo = mal.CodigoArticulo`; descripción `DescripcionArticulo`, referencia proveedor `CodigoAlternativo2`, unidad `EX_TipoUnidad`.
- Origen/destino: `mac.CodigoAlmacen` y `mac.AlmacenContrapartida`. La tabla local de relaciones delegación/almacén prevalece sobre el principal de EXIT si existe configuración para esa delegación. Para etiquetas se requieren relaciones activas; no se exige «Usar para stock». Sin configuración local se utiliza el principal de `delegaciones`. No se interpreta el código de almacén como código de delegación. Si varias delegaciones reclaman el mismo almacén, no se elige arbitrariamente.
- Usuario creador: `pic.CodigoUsuario` / `pic.NombreCorto`. Solicitud: `pic.FechaPedido`. Atención: `mac.EX_FechaPreparacion`; nula se muestra como pendiente.

La metadata de SQL Server detecta las series (`Serie`, `SerieMovimiento`, `SerieMovimientoAlmacen`; `SeriePedido` / `Serie`; vínculo `SeriePedidoIntercambio` / `SerieIntercambio`). Si falta la contraparte necesaria, se bloquea la consulta con un aviso en vez de omitir la serie. Es necesario verificar estos nombres contra el esquema real de EXIT en el piloto.

## Códigos de barras

Se conserva el formato anterior, con números legibles centrados debajo:

- Pedido: `I{CodigoEmpresa}/{EjercicioPedido}/{SeriePedido si existe}/{NumeroPedido}`.
- Movimiento: `M{CodigoEmpresa}/{Ejercicio}/{Serie si existe}/{Numero}`.
- Material (etiqueta de detalle): código original de artículo, conservando ceros iniciales.

Ejemplos: `I1/2026/1234`, `M1/2026/10914`, `03283`. Los títulos legibles muestran el documento sin el prefijo interno. Los prefijos distinguen pedido/movimiento y la empresa evita confundir documentos de empresas distintas. Es un contrato interno de la aplicación, no GS1 ni un formato supuesto de lectura nativa en EXIT. El futuro SGA/PDA deberá interpretarlo.

## Operación y despliegue

El despliegue Compose normal arranca `interchange-label-worker` con la imagen API. El arranque API crea las tablas locales nuevas mediante el bootstrap existente. Para diagnóstico, revisa `docker compose logs --tail=100 interchange-label-worker` desde la carpeta/configuración del despliegue. Los errores de consulta se registran y se reintentan en el siguiente ciclo, sin borrar PDF anteriores. Los errores de contenido de un PDF se muestran en pendientes como fallidos y requieren revisar la causa y preparar de nuevo.

Los PDF se conservan en PostgreSQL (`interchange_label_jobs`); la configuración por delegación/formato, en `interchange_label_policies`. La columna interna `zone` admite ahora DETAIL/PACKING en políticas y DETAIL/PACKING/BOTH en trabajos; las filas antiguas KARDEX/SGA se conservan por compatibilidad y su PDF permanece accesible. Las opciones del PDF se guardan en la captura `document._label_options`, sin migrar ni sobrescribir PDF históricos. La exclusión de múltiples procesos usa un bloqueo de PostgreSQL, y una clave única evita duplicar cada movimiento automático. Los PDF archivados se conservan para trazabilidad; planificar retención según volumen.

## Validación

Pruebas de las tres combinaciones de impresión, cantidades repetidas entre zonas, paginación completa, copias, permisos, compatibilidad de configuración y automatismo sin duplicados. Revisar visualmente el PDF generado y probar lectura física con Zebra ZT410 y Honeywell EDA51. No se han ejecutado consultas en la base real ni pruebas con impresora física durante el desarrollo.
