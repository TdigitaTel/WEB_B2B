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
- Ubicaciones de almacén (`LOCATION`).

Está implementada la impresión de albaranes de venta, intercambios y ubicaciones. En los demás tipos se pueden preparar parámetros; la interfaz avisa de que aún no tienen impresión.

Cada movimiento configura tamaño de etiqueta (101,6 × 76,2 mm o 101,6 × 152,4 mm), copias por documento (1 por defecto, máximo 20) y presencia de miniaturas en etiquetas. La impresora y la resolución se seleccionan en el diálogo del navegador o del controlador, no en la web. No existe una configuración universal de copias para todos los movimientos: cada uno tiene sus propios valores generales.

Las copias se aplican de manera uniforme a todas las etiquetas de material y a todas las páginas del packing. Por ejemplo: 4 materiales y 1 etiqueta de packing con 2 copias generan 10 etiquetas. No se divide ni modifica la cantidad de mercancía. La API toma copias, tamaño e imágenes de los parámetros guardados; no admite copias por línea enviadas por el navegador. Los cambios generales llevan versión para evitar sobrescribir cambios concurrentes.

## Impresión con el navegador

Seleccionar albaranes, marcar detalle y/o packing y pulsar «Generar PDF». La vista previa muestra el PDF generado. «Abrir PDF para imprimir» lo abre en una pestaña; desde el icono de impresora del visor se elige la Zebra o cualquier impresora instalada. También se puede descargar el PDF. Es el mismo recorrido para albaranes, intercambios y ubicaciones. No se listan dispositivos desde la web, no hay impresión directa del iframe y no se requieren programas adicionales.

Seleccionar en el controlador el tamaño mostrado, tamaño real / 100 % y una copia. Las copias configuradas por movimiento ya están repetidas dentro del archivo: aumentar las copias del diálogo las multiplicaría otra vez. El navegador no permite imponer una impresora ni guardar una selección por usuario desde la web.

Se retira la dependencia de QZ Tray y sus controles de búsqueda e impresión. Los datos antiguos de impresoras y las API de preferencias se conservan para no perder configuración, pero no se utilizan para enviar trabajos. La preferencia de miniaturas de pantalla sigue funcionando.

## Etiquetas

Primero salen todas las etiquetas de material del albarán y después sus packings. Un lote conserva agrupados los documentos. Hasta 20 albaranes y 500 etiquetas por generación, incluidas todas las copias. Ambos tamaños mantienen fuentes y barras sin estirarlas; el formato alto distribuye verticalmente los campos. El packing comparte la tabla compacta de intercambios: cabecera en tres filas, cinco materiales con descripciones habituales por etiqueta de 101,6 × 76,2 mm y códigos de barras al pie. Se miden las líneas completas de descripción, referencia y delegación de salida antes de paginar; los textos largos ocupan más espacio y continúan sin recortarse en páginas adicionales. El recuento y el límite de 500 usan esa misma paginación.

Detalle individual: Bermúdez Ulloa y delegación de despacho arriba; código y referencia de proveedor, descripción, cantidad y miniatura opcional; cliente bajo el bloque del material, separado de la marca. Material, pedido vinculado y albarán llevan códigos de barras con sus identificadores completos centrados debajo. No se imprime número de serie de producto. Packing: cliente, NIF (o «No informado»), delegación, pedido y albarán con sus fechas, materiales y cantidades. Sin dirección del cliente. Los números bajo códigos de barras van centrados.

Albaranes e intercambios comparten tipografía, posiciones del bloque individual, miniatura y tabla de packing; conservan sus datos diferenciales. La cabecera es compacta para dar prioridad al material. La etiqueta individual amplía código, descripción, cantidad e imagen. Las imágenes conservan los píxeles de origen, corrigen la orientación y recortan márgenes blancos; no se inventa detalle de originales de baja resolución.

PDF con fuentes incrustadas y Code 128 vectorial. Identificador de albarán `A{empresa}/{año}/{serie}/{número}`; pedido `P{empresa}/{año}/{serie}/{número}`; material: SKU. Identificadores internos, no SSCC/GS1 ni bulto único. Una copia repite la etiqueta. Se rechazan identificadores que no quepan en un código legible.

Si la miniatura impresa está activada se aplica `PRODUCT_IMAGE_SOURCE` (catálogo local o EXIT según configuración). Si falta se indica «Sin miniatura». Si la miniatura está desactivada, no se consulta ni se imprime la imagen o ese mensaje y la descripción aprovecha todo el ancho.

## Despliegue

Reconstruir backend/frontend y ejecutar el bootstrap habitual, que crea `label_movement_settings` y `label_user_printers`. La tabla antigua de impresoras se conserva. No se escriben datos en EXIT. Habilitar permisos, configurar parámetros generales y verificar impresión/lectura en la Zebra física del puesto. Las pruebas automatizadas no sustituyen esa comprobación.
