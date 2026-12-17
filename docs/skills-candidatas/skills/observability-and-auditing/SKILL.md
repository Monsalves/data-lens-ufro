---
name: observability-and-auditing
description: Investiga registros, su retención, alarmas de ingesta, interpretación de métricas y cobertura de CloudTrail. Úsala para distinguir telemetría operativa, notificación y auditoría por recurso.
---

# Reconstruir la cobertura de una señal

Delimita servicio, modalidad, operación, recurso y ventana observados. Pregunta primero si interesa un fallo de ingesta, su detección o la trazabilidad de una acción. Una misma referencia rara vez demuestra las tres cosas.

## Operación y alarmas

Cruza la fuente de registros, el vínculo de entrega, el destino y la actividad observada. Distingue una consulta de entrega omitida o denegada de una búsqueda completa sin coincidencias. Si el diagnóstico solo identifica registros, deja abierta la existencia de una alarma.

Para residencia y retención, sigue el destino configurado de cada entrega. En un grupo de CloudWatch Logs vinculado, distingue plazo explícito, retención indefinida observada y modo desconocido. Un valor nulo por sí solo no decide entre los dos últimos. No proyectes ese plazo sobre S3 o Firehose.

Para una alarma, contrasta métrica o expresión, dimensiones, período, estadístico, evaluación y tratamiento de puntos ausentes. ¿Representan la fuente y la ventana del fallo? Distingue estado de alarma, acciones habilitadas y recepción de una notificación. No equipares silencio con éxito ni atribuyas un fallo a la falta de alerta. Para CAL-07 separa la cronología observada de la causa sospechada.

## Auditoría

Identifica la operación en la guía de integración del servicio con CloudTrail. Distingue eventos de administración y de datos. Contrasta la clase y el tipo de recurso con selectores, inclusiones y exclusiones, ámbito regional, estado de registro y destino. Un trail multirregional no prueba cobertura de una operación de datos. Un destino configurado tampoco prueba entrega, actividad o plazo de retención.

Prioriza la definición de la señal para esa modalidad sobre ejemplos generales de CloudWatch. Lee la sección específica si faltan las dimensiones disponibles, la semántica de datos ausentes o la lista de eventos admitidos. Detente al identificar qué es observable y qué eslabón sigue sin evidencia, sin extender la búsqueda a otros servicios por analogía.
