# Verificación de Data Lens para la entrega

El candidato deriva de `fd99c1fd91374d2621be293afe8f77d70489c111` en
`experiment/strands-autonomous-optimized`. El `main` previo era
`cd25130c114d688264c31c996369e72706bb03ac` y figura entre sus ancestros. La
comparación dio 119 commits del lado del candidato y cero exclusivos de
`main`. La versión entregable conserva esos commits y distingue el flujo
vigente de las modalidades archivadas.

## Alcance funcional

- Descubrimiento y selección de recursos, diagnóstico E6 con 18 mediciones,
  permisos de lectura, pilares, topología y mapa de activos.
- Entrada saneada, recomendaciones autónomas con MCP, recuperación de
  evidencias, validación por propuesta, correcciones localizadas y revisión
  opcional.
- Historial de diagnósticos y ejecuciones, seguimiento, cancelación,
  telemetría de tiempos, tokens y costo estimado, descargas y exportación
  automática. La exportación reconoce el identificador del motor autónomo
  actual y conserva el nombre de las modalidades históricas.
- La interfaz conectada usa **Historial** para operar sobre diagnósticos
  guardados. Se retiró el acceso duplicado a Laboratorio y el componente
  React sin referencias `RecommendationLab.tsx`. Las rutas de laboratorio,
  los escenarios controlados y el laboratorio visual siguen disponibles.

Se revisaron los blobs versionados alcanzables desde la rama candidata con
patrones de credenciales, claves privadas, tokens y URI de autenticación.
Las coincidencias de credenciales correspondían a señuelos de pruebas. Las
referencias de cuentas detectadas pertenecían a fixtures, ejemplos o
políticas de referencia. Se reemplazaron rutas absolutas personales en
documentos históricos del árbol vigente por rutas relativas al proyecto.
El historial conserva su procedencia.

## Comprobaciones

- Backend con Python 3.14 y MongoDB 7.0 temporal. Se aprobaron 685 de 704
  casos. Se omitieron 19 casos históricos de flujos retirados del
  recomendador IMP-MVP-01. La repetición completa con la configuración
  pública de CLI culminó sin fallos. En una pasada anterior la exportación
  automática agotó el plazo del renderizador de Node bajo carga.

- Frontend con Node.js 22. Se aprobaron 257 de 259 casos. Los dos casos
  omitidos requieren fotografías E6 externas al repositorio.
- Compilaron el frontend conectado y el laboratorio visual. Vite informó
  que el bloque JavaScript principal supera 500 kB antes de comprimir.
- Las dependencias Python instaladas pasaron `pip check`.

- La prueba HTTP sirvió el HTML y los assets de producción, importó
  V2-INT-01 y comprobó dos Knowledge Bases, las 18 mediciones, cinco pilares,
  la fotografía original, el saneado y el historial. La fotografía permaneció
  disponible después de reiniciar FastAPI con MongoDB 7.0 temporal.
- Chrome importó la fotografía, recorrió los cinco pilares y comprobó el
  acceso a las 18 fichas, el mapa de activos y la vista de soberanía. También
  comprobó los valores iniciales del formulario y descargó los JSON
  original y saneado sin iniciar una generación.
- La prueba del configurador envió parámetros del frontend a Converse
  simulado. Incluyó caché, los dos MCP, revisión opcional, límites y registro
  de configuración. Se comprobó también el valor predeterminado de Sonnet
  5.5 Global, esfuerzo alto y Documentation MCP.
- El paquete público de AWS Documentation MCP, versión 1.2.8, arrancó y
  expuso cinco herramientas. Entre ellas se comprobaron `search_documentation`
  y `read_documentation`. La primera instalación agotó el plazo del
  chequeo y la repetición con las dependencias instaladas pasó.
- La validación usó diagnósticos sintéticos, dobles de AWS y una instancia
  MongoDB en un directorio temporal. No se invocó Bedrock ni se modificaron
  recursos AWS.

## Despliegue

El único [workflow versionado](../.github/workflows/pages-demo.yml) publica
el modo visual en GitHub Pages desde `demo-visual`. La revisión de los
workflows de GitHub y de las referencias del repositorio no encontró un
pipeline versionado hacia EC2. No se verificó un despliegue en EC2.
