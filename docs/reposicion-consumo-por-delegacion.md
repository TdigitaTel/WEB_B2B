# Comparación de consumo por delegación

En el resultado de reposición, el botón **Ver** junto a **Cons./mes** abre una ventana para el material de esa línea. Incluye Almeiras, San Diego / A Coruña, Ferrol, Santiago y Sanxenxo, independientemente de los filtros del listado. No ejecuta un cálculo nuevo ni consulta EXIT en vivo.

La tabla compara ventas brutas, devoluciones, neto del periodo, media mensual, días con ventas, stock y disponible capturados. El detalle por mes muestra los netos reales y los días incluidos, sin extrapolar meses incompletos.

Se usa la misma ventana efectiva de la línea elegida para todas las delegaciones: respeta los días de histórico seleccionados y la fecha de alta del artículo. La referencia mensual es `(vendido − devuelto) / días reales × 30`, manteniendo los netos negativos. Es una comparación de ventas, también al seleccionar mediana o moda para reponer; no modifica la fórmula ni las propuestas guardadas. Si una captura antigua no garantiza el histórico de una delegación, se muestra **Sin datos**, no cero.

## Disponibilidad y lectura

Disponible capturado = `max(0, stock − pendiente de servir)`, incluyendo los tránsitos salientes ya incorporados a la captura. No suma entradas futuras ni resta reservas propias. Se conserva la fecha de extracción, que puede ser posterior al periodo de ventas.

- Sin ventas y sin disponible en la captura: se destaca para revisión.
- Sin ventas con disponible: se indica el hecho observado.
- Con ventas: se conserva esa clasificación aunque las devoluciones igualen o superen lo vendido.
- Sin histórico o stock capturados: no se inventan cifras ni disponibilidad.

**La captura de stock no es un histórico diario.** Ninguno de estos casos confirma ventas perdidas ni ausencia de demanda. Para distinguir una falta de demanda de un periodo sin existencias hacen falta existencias/disponibilidad por fecha (o un saldo inicial fiable y todos los movimientos para reconstruirlas); eso no forma parte de las fuentes actuales. Tener stock en la captura tampoco prueba que lo hubiera durante el periodo.

## API y comprobaciones

`GET /api/v1/store/replenishment/simulations/{scenario_id}/results/{result_id}/delegation-consumption?consumption_basis=MEAN`

Conserva el control de acceso de reposición, exige una simulación publicada y comprueba la pertenencia de la línea. Usa el bloque guardado del material cuando el cálculo está dividido en lotes. La respuesta incluye `stock_history_available: false` para mantener explícito el alcance de la evidencia.

Pruebas: ventana común, devoluciones y netos negativos, agregación diaria, stock comprometido y entradas futuras, datos ausentes, fuentes antiguas, captura guardada, cálculo por bloques, permisos, apertura junto al consumo, cierre y recuperación de errores. No altera datos de EXIT ni requiere cambios de esquema.
