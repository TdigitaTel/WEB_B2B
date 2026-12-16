# Etiquetas de albaranes de compra

En Etiquetas → Compras, los operadores pueden buscar albaranes por número, proveedor, fecha y delegación autorizada; seleccionar hasta 20 y generar un PDF con detalle por material, packing o ambos. La impresora se elige al imprimir. La configuración de tamaño, copias y miniaturas se gestiona en Parámetros → Etiquetas por movimiento → Albaranes de compra.

Cada etiqueta identifica la delegación y almacén de recepción, proveedor, albarán y pedido vinculado. El detalle incluye material, descripción, referencia del proveedor (`CodigoAlternativo2`), unidades, unidad de medida e imagen opcional. La ubicación se muestra como `NONE` hasta integrar ubicaciones. El packing lista todos los materiales y se divide en páginas si es necesario. Se limita la impresión a 500 etiquetas incluidas las copias.

La lectura utiliza `AlbaranCompraCabecera` y `AlbaranCompraLineas`, relacionadas por empresa, ejercicio, serie y número de albarán; `Proveedores` por empresa y proveedor; y `Articulos` por empresa y código. Los filtros y la consulta de cada documento antes de imprimir se limitan a las delegaciones autorizadas. No se envían precios ni se modifica EXIT. Los códigos de barras incorporan el prefijo `AC` para albarán de compra y `PC` para pedido de compra, seguidos de empresa y referencia.

La pantalla de pedidos de compra es un tipo de movimiento distinto y no está implementada por este cambio. Debe validarse la consulta con un albarán real en EXIT antes de su uso operativo.

El filtro de fechas comienza en el mismo día del mes anterior (o el último día de ese mes, si no existe) y termina hoy. Los albaranes más recientes aparecen primero. Las delegaciones se cargan independientemente del resultado de la búsqueda. El almacén se consulta en cada línea de albarán; si no está informado se muestra como tal y no se sustituye por otro.
