# Packing de intercambios

## Acceso y configuración

En **Albaranes y etiquetas → Intercambios**, filtra por almacén de origen autorizado, número de movimiento o número de pedido de intercambio y año. Cada fila es un movimiento real de EXIT; un pedido puede tener varios movimientos parciales. «Preparar packing» genera los tipos seleccionados que estén habilitados para la delegación que sirve. Un documento histórico también puede prepararse manualmente.

En **Parámetros → Etiquetas por movimiento → Pedidos de intercambio**, configura copias generales (1 por defecto) y habilitación/generación automática por empresa, delegación de origen y tipo KARDEX / SGA. La generación automática está desactivada por defecto. Desactiva KARDEX en las delegaciones que no lo utilicen, o SGA en Almeiras si no se necesita. Cada fila tiene su propio botón Guardar. Formato fijo **101,6 × 76,2 mm**; este packing no incluye imágenes.

Al activar la opción automática, también se recogerán los movimientos que ya estén en Preparación. Se genera una sola vez por identidad completa de movimiento y tipo, incluso tras reinicios o después de archivar el PDF. Volver de otro estado a Preparación no duplica el mismo movimiento. Las nuevas líneas/cambios posteriores requieren preparar de nuevo manualmente: el PDF es una captura del momento de generación.

## Momento de generación y despliegue

El servicio `interchange-label-worker` consulta EXIT cada 10 segundos. El único estado disparador es **`PedidoIntercambioCabecera.EX_EstadoMovA = 'Preparación'`**. **Tránsito** y **Recibido** no generan etiquetas automáticas. `MovimientoAlmacenLineas.EX_EstadoMovA` y `EX_FechaPreparacion` no disparan la generación.

Debe existir la cabecera de movimiento vinculada al pedido y sus líneas. Si el movimiento aún no existe cuando cambia el pedido, se recogerá en una revisión posterior mientras siga en Preparación. Una transición que comience y termine entre dos consultas puede no detectarse; para garantía de eventos se necesita un aviso/API desde EXIT. Este desarrollo solo lee EXIT: no cambia sus estados ni sus documentos.

El despliegue Compose normal arranca el nuevo servicio con la imagen API. El arranque API crea las tablas locales nuevas mediante el bootstrap existente. Para diagnóstico, revisa `docker compose logs --tail=100 interchange-label-worker` desde la carpeta/configuración del despliegue. Los errores de consulta se registran y se reintentan en el siguiente ciclo, sin borrar PDF anteriores. Los errores de contenido de un PDF (p. ej., código demasiado largo) se muestran en pendientes como fallidos y requieren revisar la causa y preparar de nuevo. Configuración inicial requiere que el servicio esté en ejecución y credenciales de lectura de EXIT con acceso a las cuatro tablas y su metadata.

Los PDF se conservan en PostgreSQL (`interchange_label_jobs`); la configuración por delegación/tipo, en `interchange_label_policies`. La exclusión de múltiples procesos usa un bloqueo de PostgreSQL, y una clave única evita duplicar cada movimiento/tipo automático. Los PDF archivados se conservan para trazabilidad; planificar retención según volumen.

## Impresión

Los PDF aparecen en **Pendientes de impresión**, que se actualiza cada 15 segundos en la pantalla de Intercambios. Se pueden abrir/imprimir con el navegador. Seleccionar impresora, papel 101,6 × 76,2, escala 100 % y **1 copia**: las copias configuradas ya van en el PDF. No utiliza QZ Tray. La generación es automática; la impresión física requiere confirmar la ventana del navegador. «Quitar de pendientes» archiva el trabajo y no afirma que la impresora haya terminado.

Cada grupo contiene **una página por material**, con la cabecera repetida y tres Code 128 vectoriales. No se limitan todos los materiales de un intercambio a dos etiquetas: así se conserva el tamaño de letra en este formato pequeño. Texto y barras se mantienen vectoriales; falta validar lectura y salida física con la Zebra ZT410 real.

## Consulta de EXIT y cantidades

- Cabeceras: `mac.CodigoEmpresa = pic.CodigoEmpresa`, `mac.EjercicioPedidoIntercambio = pic.EjercicioPedido`, `mac.NumeroPedidoIntercambio = pic.NumeroPedido`, tipo de movimiento `mac.TipoMovimientoAlmacen = 'T'`.
- Líneas de movimiento: empresa, ejercicio, número y serie cuando existe. Se consulta `mal.EX_TipoMovALinKARDEX` y se suman `mal.Unidades` por artículo/tipo.
- Líneas del pedido: empresa, ejercicio de pedido, número y serie cuando existe. Primero `SUM(pil.Unidades) GROUP BY pil.CodigoArticulo`, y después se busca el artículo del movimiento en ese resultado. No hay un cruce de todas las líneas de ambas tablas. Si falta artículo en el pedido se indica «Sin línea en pedido», sin inventar cero.
- Un mismo artículo repetido dentro del pedido se totaliza. Si se sirve desde varios movimientos o tipos, «Solicitada (pedido)» es la cantidad total del artículo en el pedido, mientras «Servida» es la del movimiento/tipo de esa etiqueta. Las cantidades solicitadas de distintos PDF no se deben sumar como cantidades independientes.
- Artículos: `a.CodigoEmpresa = mal.CodigoEmpresa AND a.CodigoArticulo = mal.CodigoArticulo`; descripción `DescripcionArticulo`, referencia proveedor `CodigoAlternativo2`, unidad `EX_TipoUnidad`.
- Origen/destino: `mac.CodigoAlmacen` y `mac.AlmacenContrapartida`. La tabla local de relaciones delegación/almacén prevalece sobre el principal de EXIT si existe configuración para esa delegación. Para etiquetas se requieren relaciones activas; no se exige «Usar para stock». Sin configuración local se utiliza el principal de `delegaciones`. No se interpreta el código de almacén como código de delegación. Si varias delegaciones reclaman el mismo almacén, no se elige arbitrariamente.
- Usuario creador: `pic.CodigoUsuario` / `pic.NombreCorto`. Solicitud: `pic.FechaPedido`. Atención: `mac.EX_FechaPreparacion`; nula se muestra como pendiente.

La metadata de SQL Server detecta las series (`Serie`, `SerieMovimiento`, `SerieMovimientoAlmacen`; `SeriePedido` / `Serie`; vínculo `SeriePedidoIntercambio` / `SerieIntercambio`). Si falta la contraparte necesaria, se bloquea la consulta con un aviso en vez de omitir la serie. Es necesario verificar estos nombres contra el esquema real de EXIT en el piloto.

## Contenido de los códigos de barras

- Pedido: `I{CodigoEmpresa}/{EjercicioPedido}/{SeriePedido si existe}/{NumeroPedido}`.
- Movimiento: `M{CodigoEmpresa}/{Ejercicio}/{Serie si existe}/{Numero}`.
- Material: código original de artículo, conservando ceros iniciales.

Ejemplos: `I1/2026/1234`, `M1/2026/10914`, `03283`. Los títulos legibles muestran el documento sin el prefijo interno. Los prefijos distinguen pedido/movimiento y la empresa evita confundir documentos de empresas distintas. Es un contrato interno de la aplicación, no GS1 ni un formato supuesto de lectura nativa en EXIT. El futuro SGA/PDA deberá interpretarlo.

## Comprobaciones antes de activar

Validar un movimiento real con varias líneas repetidas, uno parcial y uno por tipo; comparar solicitadas/servidas con EXIT, comprobar delegaciones adicionales y probar lectura de los tres códigos con Honeywell EDA51. No se han ejecutado consultas en la base real ni pruebas con impresora física durante el desarrollo.
