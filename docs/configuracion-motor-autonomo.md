# Configuración del motor autónomo de recomendaciones

## Uso en Data Lens

En **Nuevo diagnóstico**, activa las recomendaciones en Configuración. Para
usar una fotografía guardada, abre Recomendaciones desde Historial. Ambos
recorridos usan la misma configuración y guardan cada ejecución por separado.

| Opción | Valor inicial |
| --- | --- |
| Modelo principal | Claude Sonnet 5.5 Global · `global.anthropic.claude-sonnet-5-5` |
| Esfuerzo del modelo principal | Alto (`high`) |
| Modo | Autónomo (`autonomous_optimized`) |
| Fuente documental | AWS Documentation MCP |
| Revisión técnica independiente | Desactivada |
| Modelo al activar la revisión | Amazon Nova Lite · `us.amazon.nova-lite-v1:0` |
| Caché de prompts | Activada para el agente principal cuando el modelo la admite |
| Presupuesto máximo estimado | USD 0,50 |

Las solicitudes de la interfaz envían `orientation: "autonomous_optimized"`.
Los clientes directos de la API pueden enviar esa orientación para usar los
valores iniciales de la versión consolidada.

Para comparar con y sin Nova Lite, conserva la misma conexión, modelo
principal, esfuerzo, fuente y límites. Cambia solo **Revisión técnica
independiente**. Nova Lite v1 usa Converse y el motor omite el esfuerzo
para ese modelo. Los modelos revisores con esfuerzo configurable muestran
su propio selector. El perfil de Nova Lite de la tabla corresponde a EE. UU.

En **Configuración avanzada**, los valores iniciales son 12 rondas, 10
consultas, 600 s por ejecución, 120 s por llamada a Bedrock, 256.000 tokens
totales y 8.192 tokens de salida por llamada. El modo **Ejecutar sin límites
de usuario** deja operativas las restricciones del proveedor, el tiempo
técnico de MCP y las protecciones locales. El historial técnico conserva
el presupuesto, los límites solicitados y efectivos, el esfuerzo, la fuente,
el revisor y las decisiones de caché de cada ejecución.

Ejecuta `bash serve_local.sh` con `uvx` disponible. El lanzador configura
Documentation MCP con la versión fijada en el adaptador. En el navegador
puedes importar [la fotografía V2-INT-01](../tests/scenarios/v2_int_01/e6-report.json).
Iniciar el servicio y consultar Historial no genera inferencias.

## Arquitectura y componentes reutilizados

| Referencia | Componente empleado |
| --- | --- |
| Autónomo de Strands en `9924232b` | El agente decide qué investigar, conserva el contexto entre rondas y emite las recomendaciones en la misma sesión. |
| `experiment/strands-grounded-recommendations` | Índice compacto, consulta de evidencia diagnóstica bajo demanda y registro de pasajes. |
| `experiment/strands-grounding-resilience` | Validación por propuesta, correcciones localizadas y conservación de las propuestas válidas. |
| `5d97e6a` | Adaptadores de los dos MCP, comprobación previa, caché, tarifas por tamaño de contexto, telemetría y archivo compatible con las modalidades anteriores. |

El motor resuelve las referencias de hallazgos, evidencias y fuentes con los
identificadores de observaciones y pasajes devueltos por el agente. Valida
los offsets de las citas contra el texto original. La revisión opcional usa
tandas de hasta cuatro recomendaciones e incluye solo las observaciones y
pasajes pertinentes. Registra cada veredicto como respaldado, cuestionado o
no verificado. Las rondas de revisión comparten el presupuesto y los límites
de toda la ejecución.

Converse recibe el esfuerzo de Claude en
`additionalModelRequestFields.output_config.effort` con pensamiento
adaptativo. El perfil de capacidades también admite el formato
`reasoningConfig` para los modelos Nova compatibles.
[Claude en Converse](https://docs.aws.amazon.com/bedrock/latest/userguide/claude-messages-adaptive-thinking.html) ·
[Nova 2 en Converse](https://docs.aws.amazon.com/nova/latest/nova2-userguide/using-converse-api.html) ·
[Modelo Nova Lite](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-nova-lite.html).

### Prompts del motor autónomo

La versión `autonomous-prompt-2.0` queda registrada en `versions.prompt_version`.
La generación combina el prompt principal con el bloque de evidencia. La
corrección localizada combina su propio prompt con ese bloque de evidencia. La
revisión técnica opcional tiene un prompt independiente. El agente puede citar
un pasaje de búsqueda suficiente, agrupa hallazgos por acción correctiva y cita
campos de indicadores existentes con valores escalares. [Textos aprobados y
evaluación](propuesta-prompts-motor-autonomo.md).

La versión anterior se conserva en el [commit `c0f2063`](https://github.com/Monsalves/data-lens-prototipo/commit/c0f2063644f36cf55e086288555878c020d0bb52).

### Tamaño de los contratos

Medición en bytes UTF-8 sobre la misma fotografía V2-INT-01, sin herramientas
ni historial en el tamaño del índice y con el JSON del esquema compacto.

| Componente | Autónomo `9924232b` | Línea base `c0f2063` | `autonomous-prompt-2.0` |
| --- | ---: | ---: | ---: |
| Diagnóstico inicial | 145.285 | 58.496 | 58.496 |
| Instrucciones del sistema para la generación | 5.183 | 2.485 | 4.674 |
| Esquema de salida | 982 | 1.811 | 1.811 |

El esquema actual incorpora observaciones y pasajes al contrato original.
La variante fundamentada anterior ocupaba 3.665 bytes de esquema.

## Verificación histórica en la rama de origen

- `autonomous-prompt-2.0` pasó 124 pruebas automatizadas con Bedrock y MCP
  simulados. La integración comprobó los bloques efectivos de generación,
  corrección y revisión, el registro de la versión y las citas de pasajes de
  búsqueda de ambos MCP. La regresión cubrió V2-INT-01, los recorridos Strands,
  la evidencia local y el validador de salida. Queda pendiente comparar el
  comportamiento y consumo con modelos reales. [Pruebas del motor autónomo](../tests/test_autonomous_configuration.py).
- La integración de V2-INT-01 comprobó los campos que envía el frontend,
  las solicitudes Converse con botocore simulado, la procedencia de las citas
  de ambos MCP, la deduplicación de pasajes, la exclusión de referencias
  inexistentes, el archivo de un resultado parcial, la interrupción de la
  revisión y el agotamiento del presupuesto.
- Chrome comprobó el esfuerzo inicial, la caché, el desplegable cerrado,
  la activación del revisor, la ausencia de esfuerzo para Nova Lite y la
  solicitud que produce el modo sin límites de usuario. Pasaron los builds
  conectado y Pages. Pasaron 32 archivos de pruebas de frontend.
  El laboratorio sirvió la aplicación y las capacidades
  de Haiku 5.5 con V2-INT-01 en MongoDB temporal.
- Se verificaron 685 pruebas de backend entre la regresión general, la
  repetición de tres casos con la configuración pública de ejemplo y la
  suite de persistencia en MongoDB. Se mantuvieron 19 omisiones históricas.
- La comprobación pública completó 10 casos por MCP. Documentation MCP
  recuperó la consulta de marcadores de eliminación de S3 en un reintento. En `ListIngestionJobs`, Knowledge recuperó la página
  con `aws___read_documentation` y Documentation recuperó una sección con
  `read_sections`. Esta comprobación pública es independiente de las citas
  probadas en V2-INT-01 con dobles.
  [Referencia pública de ListIngestionJobs](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_agent_ListIngestionJobs.html).

### Estimación histórica de Haiku 5.5 y trabajo pendiente

USD 0,50 es el tope estimado configurado. Con la tarifa de referencia global
del catálogo, diez llamadas de 25.000 tokens de entrada sin caché y 2.000
tokens de salida cada una se estiman en USD 0,035. Una revisión Nova Lite en
EE. UU. de 10.000 tokens de entrada y 1.000 de salida añade USD 0,00084 bajo
las mismas hipótesis. Las tarifas de Haiku cambian con el tamaño del
contexto. La caché, las respuestas extendidas y las correcciones cambian
el consumo observado. La calidad, la latencia y el costo reales quedan
pendientes de la ejecución manual.
[Catálogo usado por el cálculo](../backend/recommendations/artifacts/bedrock_pricing_v1.0.json) ·
[Tarifas de Amazon Bedrock](https://aws.amazon.com/bedrock/pricing/).

[Verificación de la versión consolidada](verificacion-consolidacion.md).
