---
name: data-governance
description: Interpreta responsabilidad, etiquetas, descripciones, metadatos de negocio y señales de sensibilidad por activo. Úsala ante dudas de herencia, cobertura de clasificación o alcance de un catálogo.
---

# Distinguir la declaración de la observación

1. Identifica la unidad y el nivel de cada señal. Separa etiquetas de recurso, etiquetas y metadatos de objeto, archivos auxiliares de recuperación y atributos de catálogo. ¿Existe una relación que permita trasladar el valor entre niveles? La presencia de una clave no acredita valor válido, responsable efectivo ni herencia.
2. En VIS-02-M01 verifica si el recurso admite descripción y si se observó su presencia. Distingue campo no admitido, desconocido y ausente. El texto se omite y su calidad queda sin evaluar.
3. Usa los requisitos de negocio disponibles para interpretar claves, excepciones y valores esperados. Si el saneamiento preservó solo presencia o cantidad, limita la conclusión a esa señal. Sin una convención declarada, una etiqueta de ejemplo de AWS no define el estándar del cliente.
4. Si consta un catálogo, distingue metadatos técnicos importados de descripciones, formularios y términos de glosario asignados al activo o la columna. Si consta inventario S3, separa la granularidad de objeto de los agregados y comprueba el corte. No introduzcas un catálogo o inventario para explicar una etiqueta aislada.
5. En sensibilidad, contrasta clasificación declarada con alcance de descubrimiento de Macie, trabajos, exclusiones y hallazgos disponibles. Distingue servicio habilitado, población examinada y resultado. La ausencia de hallazgos no demuestra ausencia de datos sensibles.

Consulta la documentación del mecanismo observado. Lee más si la fuente no precisa granularidad, actualización, herencia o qué objetos entran en el análisis. Cierra al delimitar qué propiedad se observó y para qué población. Cuando falte la taxonomía interna, registra esa incertidumbre sin inferir una obligación legal.
