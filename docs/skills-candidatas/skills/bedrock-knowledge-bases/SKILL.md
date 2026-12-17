---
name: bedrock-knowledge-bases
description: Investiga modalidad de Bedrock Knowledge Bases, procesamiento, archivos de metadatos, sincronización, ingestas y regiones de procesamiento. Úsala cuando la validez de una fuente dependa del tipo de KB o del conector.
---

# Identificar la ruta documental por Knowledge Base

Ubica la KB asociada a la unidad mediante las relaciones y el alcance. Compara `resources[].attributes.kb_modality` y `vector_store_type` con el tipo de fuente, `kb_type` y `storage_type` disponibles en los hechos de esa misma KB. El perfil puede derivarse de esos hechos. No lo cuentes como confirmación independiente.

- Para `MANAGED`, busca la operación del conector o de la KB administrada y qué expone Bedrock. Un ajuste interno invisible no demuestra una omisión. Descarta instrucciones que exijan elegir el índice del cliente o configurar una fuente de otra modalidad.
- Para `VECTOR`, identifica por separado el almacén vinculado. S3 como origen de documentos no identifica S3 Vectors. Investiga el índice solo si la duda depende de él.
- Separa `SQL` y `KENDRA` del flujo vectorial. Ante perfiles desconocidos o incompatibles, limita el análisis a semántica común confirmada. Evita elegir una modalidad por defecto o tomarla de otra KB.

## Acotar la pregunta

- En procesamiento, distingue ajustes explícitos, valores predeterminados documentados y etapas delegadas. Para archivos auxiliares, coteja conector, formato elegible, asociación con el documento y alcance observado. Una guía de filtros de recuperación no demuestra que exista un archivo válido.
- En residencia, separa por operación los perfiles de inferencia vinculados y sus regiones posibles. Una ruta potencial no acredita tránsito efectivo. Contrasta por separado los destinos configurados de registros.
- En frescura, contrasta el corte, los cambios candidatos y el último trabajo completo comparable. Para indexación, distingue documentos elegibles, omitidos, parciales y fallidos según el denominador recibido. El estado global del trabajo no certifica cada documento.
- En fiabilidad, distingue detenciones, fallos de trabajo y errores por documento en la ventana. Vincula una causa solo si el diagnóstico aporta una señal discriminante. Separa la pregunta por errores de la pregunta por alarmas.

Prioriza la guía de la modalidad y la referencia de la operación observada. Lee el detalle si faltan requisitos del conector, alcance de un estado o diferencias entre ingesta y recuperación. Termina cuando quede claro qué etapa explica la fuente y qué parte del hallazgo permanece sin observar.
