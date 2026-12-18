# Pedidos web mediante la API EXIT

La configuración «Parámetros → Pedidos → Integración EXIT» viene desactivada. Al activarla, únicamente los pedidos que se envíen después se guardan en la web y pasan automáticamente al procesador de la API. Los pedidos existentes siguen en su circuito original. Los pedidos procesados por API quedan fuera de la consulta `PENDIENTE` del robot.

La aplicación usa HTTP Basic y verifica el certificado TLS. El contenedor resuelve `websuite.bermudezulloa.es` a `192.168.0.101` por defecto. En el archivo privado de configuración del despliegue (no en Git) configurar:

```dotenv
EXIT_API_URL=https://websuite.bermudezulloa.es:9443/ExitAPI
EXIT_API_USERNAME=API
EXIT_API_PASSWORD=<contraseña proporcionada por EXIT>
EXIT_API_HOST_IP=192.168.0.101
```

La contraseña debe mantenerse fuera del repositorio y no debe enviarse al navegador. Tras modificarla hay que recrear los contenedores con el procedimiento habitual de despliegue. El procesador `exit-order-worker` comparte las variables de la API.

La aplicación envía cantidades enteras y decimales como números JSON, con punto decimal cuando corresponde, según la confirmación del proveedor. Si no puede confirmar si el POST creó el pedido, no vuelve a enviarlo ni lo pasa al robot. Si EXIT devuelve un número, se consulta SQL Server para comprobar empresa, cliente, delegación y detalle completo antes de vincularlo. Las incidencias quedan en el historial del pedido; se debe revisar EXIT antes de cualquier gestión manual.

El proveedor ha confirmado que EXIT aplica precios, descuentos e impuestos de la ficha del cliente, y que `fechaEntrega` es la fecha prevista de entrega. Se envía `idDelegacion` como texto conservando los ceros iniciales y `EX_CreadoPideFacil` con el texto `Pedido B2B`, de acuerdo con la indicación recibida. Como no figuran todavía en Swagger, se debe confirmar su aceptación y asignación durante una prueba con EXIT. La dirección que utiliza EXIT procede de la ficha del cliente; falta confirmar cómo indicar la modalidad y, si se necesita, otra dirección existente en la tabla de direcciones.

## Consultas pendientes al proveedor

- Confirmar cómo indicar el formato de venta y si EXIT convierte unidades.
- Confirmar que EXIT acepta los campos de delegación y canal, y cómo indicar empresa, tipo de entrega y dirección.
- Confirmar cómo enviar número web, referencia de cliente y obra en campos estructurados.
- Facilitar consulta por empresa, ejercicio, serie y número que devuelva cabecera y líneas completas, precios, impuestos, delegación y estado.
- Confirmar si existe una clave de idempotencia o una consulta por referencia web para resolver cortes o tiempos de espera sin crear duplicados.
- Confirmar el significado de todos los códigos de error y de la respuesta exitosa del POST.

## Registro de llamadas

Cada POST se registra antes del envío en la tabla `exit_api_call_log`, junto con el pedido web, la petición, las fechas, el código HTTP y la respuesta o el tipo de error de comunicación. Si el proceso termina durante la llamada, el registro permanece como `INICIADA`, con resultado sin confirmar. Nunca se almacenan las cabeceras de autenticación; se ocultan credenciales en las respuestas y se limitan las respuestas superiores a un millón de caracteres.

Los usuarios de EXIT «administrador» y «RPA» pueden activar o desactivar la integración y consultar las últimas 100 llamadas en «Parámetros → Pedidos → Integración EXIT → Ver registro». El registro se conserva en la base de datos aunque se elimine el pedido web. La consulta de comprobación posterior se realiza mediante SQL Server, no mediante la API HTTP, y no aparece como llamada HTTP.

El campo `fechaEntrega` se envía en cada nuevo pedido. Se usa primero la fecha de recogida programada; si no existe, la fecha de la preparación probable calculada por la web en horario de Madrid; y, si tampoco hay cálculo, la fecha actual de Madrid. Se envía a medianoche (`AAAA-MM-DDT00:00:00`), sin representar una hora de entrega acordada. El cambio no reenvía pedidos anteriores.
