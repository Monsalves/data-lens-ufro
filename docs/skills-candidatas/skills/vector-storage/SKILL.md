---
name: vector-storage
description: Interpreta visibilidad, configuración, métricas o controles del almacén vectorial de una KB identificada. Distingue S3 Vectors, OpenSearch Serverless e indicadores indirectos de Managed KB.
---

# Interpretar el índice en su propio contexto

Comprueba el vínculo de la KB con el almacén y la granularidad de la señal en CAL-08. Contrasta el tipo normalizado del recurso con los hechos de la unidad y su visibilidad directa. Un bucket documental, un nombre de métrica suelto o la palabra «administrado» no identifican el motor.

- **MANAGED.** Delimita las señales indirectas de Bedrock. El estado de la KB no describe la salud interna del índice. Evita investigar parámetros de clúster o atribuir a un motor concreto lo que el servicio no expone.
- **S3_VECTORS.** Distingue bucket vectorial, índice y objeto fuente. La prueba de presencia de Data Lens inspecciona hasta una clave. No la extrapoles a cardinalidad o cobertura. Si el hallazgo depende de filtros, comprueba qué claves admiten filtrado y qué operadores soporta la integración. Distingue el contrato del índice del archivo de metadatos de origen.
- **AOSS.** Prioriza OpenSearch Serverless. Verifica colección, índice, generación si consta, dimensiones de la serie, período y estadístico. Un valor de `SearchableDocuments` con alcance de colección no cuenta vectores de una KB. Descarta alarmas por dominio o nodo. Para exposición, distingue alcance de red, política de acceso a datos y autorización IAM.
- **Otro tipo o conflicto.** Limítate a documentación específica del tipo confirmado o a lo común demostrable. No sustituyas un motor desconocido por OpenSearch.

Cuando proceda, compara dimensión y tipo esperados con los observados para el mismo modelo e índice. Una serie vacía no equivale a cero. Lee la definición exacta si el extracto omite unidad, granularidad, restricciones o aplicabilidad a Serverless. Cierra al poder expresar qué mide la señal y qué queda fuera, sin importar umbrales de otra arquitectura.
