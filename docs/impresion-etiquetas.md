# Impresión de etiquetas: un único flujo

Albaranes de venta, intercambios y ubicaciones utilizan la misma forma de imprimir:

1. Seleccionar documentos/ubicaciones y, si corresponde, Packing y/o Detalle.
2. Pulsar **Generar PDF**. Solo se muestra una vista previa cuando se ha descargado y comprobado un PDF válido.
3. Pulsar **Abrir PDF para imprimir**. El archivo se abre en una pestaña del visor PDF. Se puede usar **Descargar PDF** si se prefiere abrirlo desde el equipo.
4. Pulsar el icono de impresora del visor y seleccionar la impresora instalada. Usar el papel indicado, tamaño real / 100 % y **1 copia**: las copias generales ya están incluidas en el archivo.

No se llama a `iframe.contentWindow.print()`, no se envía el documento directamente a una impresora y no se utiliza QZ Tray. El iframe de la página es solo una vista previa. El enlace al visor es una acción explícita del usuario, sin abrir ventanas después de una petición asíncrona.

`frontend/app/LabelPdfPreview.tsx` mantiene las mismas acciones e instrucciones en las tres pantallas. `fetchLabelPdf` en `label-printing.ts` conserva los errores HTTP, verifica la cabecera `%PDF-` y normaliza el tipo del Blob a `application/pdf`. Así no se presenta una página de inicio de sesión o un error HTML/JSON como si fuera un PDF. Los enlaces de abrir, descargar y vista previa utilizan el mismo Blob. En intercambios también se descarga el archivo protegido antes de mostrarlo.

Los Blob URL se liberan al cerrar/sustituir la vista previa o salir de la pantalla. Las autorizaciones del servidor se mantienen. No se han modificado los diseños, códigos de barras ni cálculos de cantidades de los PDF.

Intercambios no muestra **Actualizar pendientes**, cola ni parametrización por delegación. La selección de Packing/Detalle se hace directamente en la lista.

Validación: las tres pantallas generan un PDF y ofrecen abrir/descargar con el mismo flujo; no hay botón de impresión directa; se conservan filtros y selección de formatos. Se prueba el rechazo de una respuesta HTTP 200 que contiene HTML y la recuperación al volver a generar. La selección de impresora y la impresión física se validan en el equipo del operador.
