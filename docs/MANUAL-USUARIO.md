# Manual de usuario

## Acceso

Para instalación local, seguir el README y abrir la dirección indicada. En un despliegue AWS, acceder a la URL HTTPS configurada por el administrador e iniciar sesión mediante Cognito con un usuario autorizado.

## Recorrer el prototipo sin cuenta AWS

1. Iniciar la aplicación siguiendo el README.
2. En Historial, importar `tests/scenarios/v2_int_01/e6-report.json`. Es un escenario sintético, no un diagnóstico de cliente.
3. Abrir el diagnóstico guardado y revisar sus indicadores, evidencias, mapa de activos y vistas de resumen y soberanía digital.

## Diagnóstico de una cuenta AWS autorizada

1. En Conexiones, registrar una identidad de diagnóstico autorizada con la política específica de solo lectura. No introducir credenciales en archivos versionados.
2. En Nuevo diagnóstico, descubrir los recursos, revisar los vínculos y seleccionar agentes o bases de conocimiento evaluables.
3. Ejecutar el diagnóstico y revisar indicadores, estados de evidencia y limitaciones. La ausencia de información no equivale necesariamente a incumplimiento.
4. Revisar los resultados por ámbito y los recursos asociados mediante el mapa de activos.

## Recomendaciones y reportes

Registrar o configurar una identidad de inferencia Bedrock autorizada, según el modo de instalación. Seleccionar el modelo, esfuerzo, fuente documental y límites disponibles. Las recomendaciones pueden generarse durante el diagnóstico o posteriormente desde Historial. La inferencia puede generar costos; cancelar una ejecución no garantiza que se interrumpan solicitudes ya enviadas. Revisar las recomendaciones y las evidencias antes de aplicar cambios externos.

Resumen e Historial permiten consultar y exportar diagnósticos, incluidas las opciones de impresión A4 y descarga disponibles. No compartir fotografías de diagnóstico que contengan información no autorizada.
