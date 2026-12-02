# Etiquetas de ubicaciones de EXIT

En «Albaranes y etiquetas», la pestaña «Ubicaciones» lista las ubicaciones de EXIT por almacén y permite buscar por código o descripción. La selección de la página puede imprimirse completa o por filas. Cada búsqueda o cambio de almacén descarta la selección y la vista previa anterior.

## Origen de datos

La identidad de una ubicación es `CodigoEmpresa + CodigoAlmacen + Ubicacion`. El nombre del almacén se consulta usando ambas columnas de su llave. La lectura no crea ni modifica ubicaciones en EXIT.

```sql
SELECT u.CodigoEmpresa, u.CodigoAlmacen, a.Almacen AS DescripcionAlmacen,
       u.Ubicacion, u.DescripcionUbicacion, u.OrdenAlmacen
FROM dbo.Ubicaciones u
LEFT JOIN dbo.almacenes a
  ON a.CodigoEmpresa = u.CodigoEmpresa
 AND a.CodigoAlmacen = u.CodigoAlmacen
WHERE u.CodigoEmpresa = 1
  AND u.CodigoAlmacen = '00'
ORDER BY u.OrdenAlmacen, u.Ubicacion;
```

La consulta de aplicación parametriza los filtros y pagina de 50 en 50, consultando una fila adicional para detectar la siguiente página. Al generar el PDF se vuelve a leer cada ubicación seleccionada: las descripciones del navegador no son aceptadas como origen de datos.

## Diseño

- Formatos: 101,6 × 76,2 mm y 101,6 × 152,4 mm.
- Cabecera: código y descripción del almacén.
- Centro: pasillo, rack, nivel/fila y posición/columna en negro y con tamaño grande.
- Descripción de ubicación: `DescripcionUbicacion`; si está vacía se imprime «Sin descripción», sin escribir ese texto en EXIT.
- Base: Code 128 vectorial con márgenes blancos, código original legible debajo y valor completo escaneado al pie.

Se reconocen los patrones `PL…RK…NV…P…` y `PL…RK…NV…PO…`. No se sustituye `P01` por `PO01`, no se pierden ceros iniciales ni se reconstruye el código original. Si una ubicación tiene otro formato, se imprime su código completo sin asignar componentes inventados.

El valor del código de barras es un identificador interno, por ejemplo `U1/00/PL01RK39NV01P01`: prefijo U y empresa, almacén, ubicación. Los componentes se codifican con escape porcentual si contienen separadores o caracteres especiales. El futuro SGA debe reconocer este formato; no se presupone que una pantalla existente de EXIT acepte este identificador compuesto como si fuera el campo Ubicacion. No es una etiqueta GS1.

## Parámetros y permisos

En «Parámetros → Etiquetas por movimiento → Ubicaciones de almacén» se guardan tamaño y copias por ubicación (1 por defecto). Este tipo no utiliza miniaturas. Máximo 100 ubicaciones seleccionadas y 500 etiquetas incluidas las copias. Se rechazan selecciones repetidas, ubicaciones desaparecidas y códigos que no quepan en un Code 128 legible.

El permiso `labels` controla las opciones, listado y PDF. Los operadores solo pueden consultar almacenes vinculados activamente a sus delegaciones autorizadas, aunque no estén marcados para stock. Cuando todavía no existe configuración local para una delegación se usa su almacén principal de EXIT. Las relaciones inactivas o eliminadas no se utilizan. Los administradores pueden consultar todos los almacenes de EXIT.

La impresión sigue el mismo flujo de albaranes e intercambios: **Generar PDF → Abrir PDF para imprimir → icono de impresora del visor**. También se ofrece Descargar PDF. No utiliza QZ Tray ni impresión directa desde un iframe. Seleccionar la impresora instalada, el tamaño físico correspondiente, 100 % y una copia en el diálogo: las copias generales ya están incluidas en el archivo. Verificar lectura con la EDA51 en un piloto físico antes de colocar etiquetas de forma masiva.
