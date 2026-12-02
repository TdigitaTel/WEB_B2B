# Etiquetas de intercambios

## Uso

En **Albaranes y etiquetas → Intercambios**:

1. Busca por almacén autorizado, número de intercambio o movimiento y año.
2. Marca **Packing**, **Detalle por material** o ambas casillas.
3. Pulsa **Generar PDF** en el movimiento que quieras imprimir.
4. Pulsa **Abrir PDF para imprimir** y utiliza el icono de impresora del visor. Elige la impresora, papel **101,6 × 76,2 mm**, escala 100 % y **1 copia**: las copias generales ya están incluidas en el PDF.

No hay habilitación ni generación automática por delegación/formato. Las configuraciones antiguas no bloquean la impresión. No se generan trabajos cuando cambia el estado de EXIT. Los permisos de acceso a almacenes/delegaciones se siguen comprobando en cada consulta y al abrir el PDF.

Las copias generales se mantienen en **Parámetros → Etiquetas por movimiento → Pedidos de intercambio**, con valor inicial 1. La pantalla de albaranes de venta conserva su funcionamiento; es la referencia para las dos casillas de impresión.

## Diseño

**Detalle:** una etiqueta por artículo, con intercambio, movimiento y artículo en Code 128 vectorial; descripción, referencia del proveedor, fechas, usuario, almacenes, delegaciones, cantidades, tipo SGA/Kardex y miniatura opcional del catálogo. La marca, el bloque de material, la referencia, la imagen y los tres códigos de barras usan las mismas posiciones que el detalle de venta.

**Packing:** listado conjunto de materiales con columnas de material, **Tipo (SGA/Kardex)**, solicitada y servida, referencia proveedor y unidad. Incluye los códigos de barras de intercambio y movimiento en cada página y la numeración página/total. No se divide en documentos independientes por KARDEX y SGA. Comparte tabla, tipografía y posiciones con el packing de venta. En 101,6 × 76,2 mm caben cinco materiales con descripción y referencia habituales; los textos largos se miden y generan páginas adicionales sin perder contenido. Origen/destino y almacenes comparten fila; solicitud y atención solo muestran fecha, junto al usuario.

Si un artículo sale de KARDEX y SGA, aparece **una sola vez** con tipo **KARDEX / SGA** y la cantidad servida sumada. La solicitada es el total del artículo en el pedido y se toma una vez. Ejemplo: solicitado 12; servido 5 desde Kardex y 3 desde SGA → solicitada 12, servida 8. En movimientos parciales diferentes, la solicitada sigue siendo la del pedido completo; no sumar solicitadas de distintos PDF como pedidos distintos.

Al marcar ambas casillas, primero se imprimen las etiquetas de detalle y después el packing. Se utiliza el mismo visor compartido que en albaranes y ubicaciones. No se llama a la impresión directa de un iframe ni se utiliza QZ Tray; la impresión física se confirma desde el visor del PDF.

Las miniaturas se activan o desactivan en **Parámetros → Etiquetas por movimiento → Pedidos de intercambio → Mostrar miniatura del material en las etiquetas**. Se usa la misma fuente de imágenes que en ventas, se conservan los píxeles originales y se recortan los márgenes blancos. Si no hay imagen se muestra «Sin miniatura». El packing no consulta imágenes.

## Datos de EXIT

- Cabeceras vinculadas por empresa, ejercicio/número de pedido de intercambio y serie cuando existe. Tipo de movimiento `mac.TipoMovimientoAlmacen = 'T'`.
- Líneas de movimiento por empresa, ejercicio, número y serie: servida desde `mal.Unidades` y tipo desde `mal.EX_TipoMovALinKARDEX`.
- Solicitada: primero se agrupa `SUM(pil.Unidades)` por código de artículo dentro del pedido completo, identificado por empresa, ejercicio, número y serie. Después se busca cada artículo del movimiento; así no se multiplican líneas repetidas. Si falta artículo en el pedido no se inventa una cantidad cero.
- Descripción, referencia proveedor y unidad: `Articulos.DescripcionArticulo`, `CodigoAlternativo2` y `EX_TipoUnidad`, vinculando empresa y artículo.
- Almacén origen/destino: `mac.CodigoAlmacen` / `mac.AlmacenContrapartida`. Las delegaciones se resuelven mediante relaciones locales activas; si una delegación no tiene configuración local, se usa su principal de EXIT. No se interpreta el código de almacén como código de delegación.
- Usuario: `pic.CodigoUsuario` / `pic.NombreCorto`. Solicitud: `pic.FechaPedido`. Atención: `mac.EX_FechaPreparacion` (pendiente si está vacía). Estado mostrado: `pic.EX_EstadoMovA`; no dispara generación automática.

Las series se detectan en la metadata SQL Server y se exige la contraparte para completar cada identidad. Es necesario verificar los nombres contra el esquema real en el piloto.

## Códigos de barras y conservación

Se conserva el formato y las leyendas centradas: pedido `I{empresa}/{ejercicio}/{serie si existe}/{número}`, movimiento `M{empresa}/{ejercicio}/{serie si existe}/{número}`, material con su código original, incluyendo ceros iniciales. Ejemplos: `I1/2026/1234`, `M1/2026/10914`, `03283`. Es un contrato interno, no GS1 ni un formato supuesto de lectura nativa en EXIT.

Los PDF existentes se conservan y mantienen sus controles de acceso. Las tablas históricas de configuración y trabajos no se borran, pero las políticas antiguas no se consultan para generar etiquetas. Se elimina el componente y la API de parametrización por delegación y el servicio `interchange-label-worker`. El despliegue habitual usa `--remove-orphans` para retirar ese contenedor anterior. No hay migración destructiva de datos.

Validación: tres combinaciones de impresión, ausencia de parametrización/polling en pantalla, políticas antiguas deshabilitadas sin efecto, permisos, cantidades repetidas, paginación, copias y PDF. La prueba con EXIT y la Zebra reales sigue pendiente.
