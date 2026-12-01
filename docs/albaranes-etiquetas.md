# Albaranes y etiquetas de operadores

La opción «Albaranes y etiquetas» usa `fetch_customer_delivery_notes`, la misma consulta EXIT utilizada por clientes: `dbo.AlbaranVentaCabecera` y `dbo.AlbaranVentaLineas`. Las relaciones incluyen empresa, ejercicio, serie y número. La fecha del pedido se consulta por la llave completa en `PedidoVentaCabecera`. `CodigoAlternativo2` de la línea es la referencia de proveedor.

## Acceso y consulta

El permiso `labels` habilita «Albaranes y etiquetas». Los administradores lo tienen; los operadores con acceso configurado deben tenerlo marcado. Se aplican las delegaciones asignadas, la sede propia y el permiso «Operar en todas las delegaciones». Tanto el listado como el detalle y la generación vuelven a aplicar el alcance por empresa/delegación de cabecera en el servidor. «Empresa 1» no se muestra en el listado; la empresa se conserva internamente como parte de la identidad del documento.

Filtros por número (o año/serie/número), fechas inclusivas y delegaciones autorizadas. Página de 25 documentos, sin truncamiento a los primeros 1.000. El listado inicial cubre 30 días. «Ver albarán» abre el detalle compartido con la pantalla del cliente: delegación, cantidades, precios, descuentos, importes, totales y factura vinculada según los permisos. Ambos usan `DocumentDetail` y `MaterialThumbnail`, evitando dos variantes de la presentación de líneas. El enlace al PDF comercial y la navegación a factura siguen siendo acciones de la pantalla de cliente, que dispone de sus rutas comerciales autorizadas.

El detalle de operador solo vuelve a consultar un documento autorizado. Los precios se protegen en el servidor y en la presentación. Las miniaturas en pantalla reutilizan la preferencia del usuario `show_delivery_note_images`; se pueden activar en el listado de albaranes. Son independientes de las imágenes impresas. No hay un desplegable de materiales con copias por línea.

## Parámetros generales por movimiento

En **Parámetros → Etiquetas por movimiento**, con el permiso `settings`, se guardan los valores generales de:

- Pedidos de venta (`SALE_ORDER`).
- Pedidos de intercambio (`INTERCHANGE_ORDER`).
- Albaranes de venta (`SALE_DELIVERY`).
- Pedidos de compra (`PURCHASE_ORDER`).
- Albaranes de compra (`PURCHASE_DELIVERY`).

Solo está implementada la impresión de albaranes de venta. En los demás tipos se pueden preparar parámetros; la interfaz avisa de que aún no tienen impresión.

Cada movimiento configura tamaño de etiqueta (101,6 × 76,2 mm o 101,6 × 152,4 mm), impresora general, resolución 203/300/600 dpi, copias por documento (1 por defecto, máximo 20) y presencia de miniaturas en etiquetas. No existe una configuración universal de copias para todos los movimientos: cada uno tiene sus propios valores generales.

Las copias se aplican de manera uniforme a todas las etiquetas de material y a todas las páginas del packing. Por ejemplo: 4 materiales y 2 etiquetas de packing con 2 copias generan 12 etiquetas. No se divide ni modifica la cantidad de mercancía. La API toma copias, tamaño e imágenes de los parámetros guardados; no admite copias por línea enviadas por el navegador. Los cambios generales llevan versión para evitar sobrescribir cambios concurrentes.

## Impresoras por usuario

En «Mi impresora» el usuario puede heredar la impresora general del movimiento o seleccionar una propia. La resolución se hereda de la configuración general cuando no hay una impresora personal. El tamaño, copias e imágenes siempre son generales. La API admite preferencias de impresora separadas por usuario y tipo de movimiento; la pantalla actual permite editar las de albaranes de venta.

Se conservan las impresoras personales anteriores guardadas en `label_printer_preferences`: se usan como respaldo para albaranes de venta hasta que el usuario guarde una preferencia por movimiento. Guardar una impresora vacía selecciona explícitamente la general y no reactiva después la preferencia antigua.

La impresión directa requiere [QZ Tray](https://qz.io/download/) instalado y abierto en el ordenador del usuario. Lista impresoras instaladas en ese equipo, incluidas las impresoras de red añadidas por IP en Windows. No explora automáticamente todos los dispositivos de la red. Cada puesto debe tener instalado su controlador y configurada la impresora correspondiente.

QZ envía el PDF con el tamaño real capturado al generar la vista previa, sin escalado, usando el controlador instalado y su resolución configurada. Puede pedir autorización para conectar e imprimir: esta versión no añade certificados ni firmas para impresión silenciosa ni desactiva la seguridad. La confirmación indica envío a la cola, no salida física. El PDF puede descargarse e imprimirse al 100 %.

## Etiquetas

Primero salen todas las etiquetas de material del albarán y después sus packings. Un lote conserva agrupados los documentos. Hasta 20 albaranes y 500 etiquetas por generación, incluidas todas las copias. Ambos tamaños mantienen fuentes y barras sin estirarlas; el formato alto distribuye verticalmente los campos. El packing continúa en etiquetas de tres materiales, repitiendo cabecera y referencias.

Detalle individual: Bermúdez Ulloa y delegación de despacho arriba; código y referencia de proveedor, descripción, cantidad y miniatura opcional; cliente al pie. No se imprime número de serie de producto. Packing: cliente, NIF (o «No informado»), delegación, pedido y albarán con sus fechas, materiales y cantidades. Sin dirección del cliente. Los números bajo códigos de barras van centrados.

PDF con fuentes incrustadas y Code 128 vectorial. Identificador de albarán `A{empresa}/{año}/{serie}/{número}`; pedido `P{empresa}/{año}/{serie}/{número}`; material: SKU. Identificadores internos, no SSCC/GS1 ni bulto único. Una copia repite la etiqueta. Se rechazan identificadores que no quepan en un código legible.

Si la miniatura impresa está activada se aplica `PRODUCT_IMAGE_SOURCE` (catálogo local o EXIT según configuración). Si falta se indica «Sin miniatura». Si la miniatura está desactivada, no se consulta ni se imprime la imagen o ese mensaje y la descripción aprovecha todo el ancho.

## Despliegue

Reconstruir backend/frontend y ejecutar el bootstrap habitual, que crea `label_movement_settings` y `label_user_printers`. La tabla antigua de impresoras se conserva. No se escriben datos en EXIT. Habilitar permisos, configurar parámetros generales y verificar impresión/lectura en la Zebra física del puesto. Las pruebas automatizadas no sustituyen esa comprobación.
