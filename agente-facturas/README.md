# Agente de facturas y albaranes

Integración en curso para la rama de desarrollo del B2B. El código procede del proyecto actual del agente.

El menú todavía es informativo. Están pendientes la conexión segura de la interfaz, el contenedor independiente, la programación configurable y el procedimiento validado para migrar el historial a `bu_pipeline` en PostgreSQL del B2B. No ejecutar las utilidades heredadas de `scripts/` contra desarrollo o producción sin revisar y adaptar.

La migración se preparará sin modificar SharePoint y sin guardar credenciales ni datos de documentos en Git. La ejecución automática debe quedar desactivada inicialmente.
