# Pedidos web mediante la nueva API EXIT

El modo API se activa en «Parámetros → Pedidos → Integración EXIT». Mientras está desactivado, los pedidos nuevos siguen el circuito del robot externo. Configura primero una serie PedV activa por empresa y delegación en «Parámetros → Series de pedidos».

En el archivo privado de configuración del entorno (no en Git):

```dotenv
EXIT_API_URL=https://websuite.bermudezulloa.es:9443
EXIT_API_HOST_IP=192.168.0.101
EXIT_API_CLIENT_ID=<numero de instalacion>
EXIT_API_KEY=<clave de Configurar API en EXIT>
EXIT_API_USERNAME=<usuario de EXIT>
EXIT_API_PASSWORD=<contrasena del usuario de EXIT>
```

La nueva dirección no lleva `/ExitAPI`. El trabajador obtiene un token con `/api/Token` y envía el pedido a `/api/PedV` mediante HTTPS. Comparte las variables de la API; después de modificar el entorno hay que recrear los contenedores con el despliegue habitual. No se registran el token ni las credenciales.

Se envía `SeriePedido` desde la asociación activa de la empresa y delegación. La delegación se conserva en la web y se envía en `IdDelegacion` y en `Observaciones`. Debe verificarse en una prueba que EXIT acepte y grabe el campo. También se envían `CodigoCliente`, `Lineas` y `FechaEntrega`. El número web figura en `Observaciones`. No se envía `EX_CreadoPideFacil` hasta confirmar con el proveedor qué valor numérico identifica el canal web. EXIT calcula precios, descuentos e impuestos según su configuración. La fecha es la programada o, en su defecto, la calculada por la web en horario de Madrid.

Un HTTP 201 puede indicar un pedido creado parcialmente. Se conserva su identidad y queda para revisión cuando faltan líneas, las cantidades no coinciden o EXIT devuelve avisos. Nunca se reenvía automáticamente un pedido cuya creación pueda haber ocurrido. Si no hay serie o credenciales configuradas, no se envía. Para un pedido completo, la web verifica la identidad, cliente, delegación y líneas mediante SQL Server antes de vincularlo; si no coincide, queda para revisión.

Cada llamada de creación se registra en `exit_api_call_log`, accesible para administrador y RPA desde la configuración. Las respuestas se limpian de credenciales. No se registra el cuerpo de la petición de token.
