# Procesamiento de E-mails: facturas y albaranes

El contenedor del agente se configura únicamente en desarrollo y utiliza la base PostgreSQL del B2B en el esquema `bu_pipeline`. El editor se integra en **Agentes** y solo está disponible para usuarios autorizados del B2B. El contenedor no publica puertos hacia la red.

La ejecución manual y la programación están en Parámetros → Agentes, restringidas a administrador o RPA con permiso de parámetros. La ejecución periódica está desactivada por defecto y su frecuencia se configura en horas o días. Ejecutar el proceso requiere que `SHAREPOINT_PUBLICAR=true` esté configurado en el archivo de entorno de desarrollo; no se inicia ninguna recepción ni sincronización en el arranque. Cuando se habilita la programación, la primera ejecución puede comenzar inmediatamente. La ejecución manual sin fechas utiliza los correos del día anterior; la programación exige y conserva un rango de fechas, que se usa en cada ejecución. Una programación anterior sin rango no se ejecutará hasta que se guarde uno.

`BU_REPOSITORIO` identifica el historial consolidado migrado y debe conservar su valor para que se muestre la misma información. Las credenciales se obtienen del mismo archivo de entorno del B2B; no se guardan en este repositorio. Los archivos de salida y registros nuevos se conservan en el volumen de desarrollo del agente. Cada ejecución inicia un registro visible nuevo; el anterior se conserva en `historial_registros` dentro del volumen.

Las utilidades heredadas de `scripts/` corresponden al agente original y no forman parte del despliegue. El procedimiento de migración a desarrollo se encuentra en `ops/migrar-agente-desarrollo.sh`.
