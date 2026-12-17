# V2-INT-01 · Escenario controlado integral

El diagnóstico reúne dos Knowledge Bases de una cuenta ficticia en `us-east-1`. La KB A usa una fuente S3 y un índice S3 Vectors. La KB B usa otra fuente S3 y el almacenamiento administrado de Bedrock. Su bucket de origen tiene una regla de replicación a un bucket en `us-west-2`. Cada fuente y rol se identifica por separado. CloudTrail, GuardDuty y Macie se observan en el ámbito compartido de cuenta y región que corresponde a cada operación.

## Abrir la fotografía local

En [Data Lens local](http://127.0.0.1:8830/), abre **Historial → Escenario controlado integral → Revisar diagnóstico**. En otra instalación, **Importar E6** admite el [fixture E6](../../tests/scenarios/v2_int_01/e6-report.json), identificado como `V2-INT-01`. La importación guarda ambas Knowledge Bases juntas. El recomendador utiliza la fotografía guardada completa, incluida la procedencia de importación sin verificación AWS.

```bash
DATA_LENS_LOCAL_AUTO_EXPORT=1 bash serve_local.sh
```

## Regenerar y comprobar

Desde la raíz del prototipo, con las dependencias de `requirements.txt` instaladas:

```bash
.venv/bin/python -m scripts.v2_int_01.freeze
(cd tests/scenarios/v2_int_01 && sha256sum -c SHA256SUMS)
.venv/bin/python -m unittest discover -s tests -p 'test_v2_int_01*.py'
```

El [generador](../../scripts/v2_int_01/generator.py) produce la evidencia vía respuestas AWS sintéticas y ejecuta E6 con fecha fija del 1 de diciembre de 2026 a las 00:00 UTC. En el generador, la selección de ampliaciones mantiene `ListVectors` y las consultas de AWS Backup como omisiones explícitas. El [congelado](../../scripts/v2_int_01/freeze.py) utiliza la normalización del importador y el adaptador vigente de recomendaciones. [SHA256SUMS](../../tests/scenarios/v2_int_01/SHA256SUMS) identifica los bytes del diagnóstico importable y los bytes exactos de la [entrada saneada](../../tests/scenarios/v2_int_01/entrada-saneada.json). La exportación de la entrada de una ejecución se contrasta con esa segunda huella. El JSON saneado que ofrece el historial para reportes E6 es una exportación distinta.

La [matriz de comprobación](matriz-comprobacion.md) contrasta el resultado de las 18 mediciones con la hoja **Escenario** del instrumento v0.2. Es material de revisión del estudiante y A0. La entrada del recomendador se genera únicamente a partir de la fotografía importada y las definiciones del catálogo vigente.

## Arquitectura y límites de evidencia

- Los sidecars de ambas fuentes siguen la convención S3 de Bedrock. El conteo mide presencia. El parsing de la KB administrada usa los mecanismos de esa modalidad. [S3 en Managed Knowledge Bases](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-ds-s3.html) · [Procesamiento administrado](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-customize-ingestion.html)
- Los registros de ingesta de la KB B utilizan entrega de logs por recurso. La alarma es una configuración independiente de CloudWatch. El trail compartido filtra los eventos de datos por recursos. [Observabilidad en Managed Knowledge Bases](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-managed-observability.html) · [Eventos de Bedrock en CloudTrail](https://docs.aws.amazon.com/bedrock/latest/userguide/logging-using-cloudtrail.html)
- La fuente S3, S3 Vectors y el almacenamiento administrado son capas de cifrado distintas. Bedrock admite una clave de cliente para datos transitorios e índice de la KB administrada. La matriz indica la cobertura que E6 puede acreditar por capa. [Cifrado de Knowledge Bases](https://docs.aws.amazon.com/bedrock/latest/userguide/encryption-kb.html) · [Cifrado en S3 Vectors](https://docs.aws.amazon.com/AmazonS3/latest/userguide/s3-vectors-data-encryption.html)
- La regla de replicación indica un destino configurado. Evidencia por objeto es necesaria para acreditar la copia efectiva. La política `DELETE` se aplica al eliminar la fuente en Bedrock y se interpreta en su propio ámbito. [Requisitos de replicación](https://docs.aws.amazon.com/AmazonS3/latest/userguide/replication-requirements.html) · [Estado de replicación](https://docs.aws.amazon.com/AmazonS3/latest/userguide/replication-status.html) · [Eliminación de fuentes Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/kb-ds-delete.html)

La proyección AWS de E6 anonimiza la clave de entorno de B. La comprobación en el diagnóstico puede exigir una clave de responsabilidad reconocida, mientras que la existencia de `environment` se verifica en la respuesta sintética original. En auditoría, E6 deja indeterminados los eventos de datos de A porque los selectores avanzados observados solo cubren B. La evaluación debe usar el alcance observado y el estado que expone E6 para cada evento.

## Configuración para el experimento posterior

Tras la aprobación expresa, usar `strands-native-1.1.4`, `us.anthropic.claude-sonnet-5-5`, caché apagada, guías por medición desactivadas y configuración **Sin límites de usuario**. Alternar `A01`, `S01`, `A02`, `S02` hasta `A05`, `S05` sobre la misma fotografía y cotejar el SHA-256 de la entrada saneada en cada ejecución. Las pruebas actuales sustituyen STS, Bedrock y el cliente documental por dobles locales. Las diez ejecuciones quedan pendientes de aprobación.
