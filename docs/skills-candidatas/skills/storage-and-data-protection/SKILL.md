---
name: storage-and-data-protection
description: Investiga controles por capa en fuentes S3, cifrado y claves, transporte, exposición, malware, réplicas y ciclo de vida. Úsala si el alcance de la configuración cambia la interpretación.
---

# Separar mecanismos y activos protegidos

Identifica qué unidad representa el origen, la ingesta, el almacén, una clave o una copia. Sigue solo las relaciones observadas. Elige la pregunta pendiente para esa capa.

- **Cifrado.** Distingue configuración predeterminada, algoritmo observado y control de la clave. ¿Se conoce su tipo, quién la administra, su estado y si admite la modalidad de rotación analizada? Un ajuste del bucket no prueba el cifrado de cada versión previa, del índice ni de datos temporales de ingesta.
- **Tránsito y exposición.** Separa uso de TLS, exigencia mediante política y alcance de red. Para S3 considera bloqueo público de cuenta y bucket, titularidad, vigencia de ACL y alcance de las concesiones. Una política parcial o una ruta privada por sí solas no resuelven acceso efectivo ni cifrado en tránsito.
- **Malware.** Distingue monitoreo de actividad S3, detector de GuardDuty y plan de Malware Protection for S3. Contrasta localmente el estado del plan, el vínculo opaco con el recurso y la cobertura de prefijos ya informada (`prefix_coverage`). Busca solo la semántica pública del control. Un detector activo no acredita el plan y un plan activo no acredita el examen de cada objeto.
- **Destino y permanencia.** Distingue ubicación observada de destinos posibles. Revisa alcance y filtros de reglas, versiones vigentes y anteriores, marcadores de borrado, réplica, copias y política de eliminación de la fuente en Bedrock. Transición de clase y eliminación son operaciones diferentes. Una región de origen no determina dónde se procesa o conserva cada copia.

Busca la guía del servicio responsable y la referencia del ajuste concreto. Profundiza si el extracto omite precedencia, excepciones, tipo de clave o efecto sobre versiones existentes. Cierra por capa cuando puedas delimitar población y vigencia. Sin plazos o regiones permitidas explícitos, deja abierta la adecuación a requisitos internos.
