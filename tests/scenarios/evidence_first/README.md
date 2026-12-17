# Casos sintéticos para verificación de recomendaciones

`verifier-cases.jsonl` contiene 40 pares sintéticos afirmación-evidencia para preparar la evaluación de verificadores Evidence-First. No son recomendaciones producidas por un modelo, respuestas evaluadas ni resultados de Bedrock.

## Fuente y trazabilidad

Los `finding_ref` se tomaron de la proyección generada por `prepare_e6_input` sobre la fotografía congelada `tests/scenarios/v2_int_01/e6-report.json`, en orientación `evidence_first`. El archivo congelado y su manifiesto SHA-256 permanecen intactos. Las rutas opcionales `evidence_paths` son relativas al objeto de hallazgo `F-nnn` de esa proyección.

Las etiquetas se justificaron manualmente con los hechos, indicadores, estados, limitaciones y reglas de interpretación de [la matriz V2-INT-01](../../../docs/v2-int-01/matriz-comprobacion.md). En particular, se mantuvieron separadas configuración y operación efectiva, ausencia confirmada y desconocimiento, y las modalidades VECTOR y MANAGED.

Ocho casos adicionales incluyen pasajes literales cortos de documentación oficial AWS para probar afirmaciones sobre cifrado S3, replicación de delete markers, `ListKnowledgeBaseDocuments`, selectores de CloudTrail, sesión Macie y escaneo de malware GuardDuty. En casos documentales sin respaldo suficiente, el veredicto esperado es `INSUFFICIENT`; la mera referencia temática no sustituye documentación primaria. Cada pasaje incluye URL directa y título. Las citas se conservaron bajo 25 palabras acumuladas por fuente distinta. El corpus no pretende comprobar compatibilidad normativa.

## Etiquetas y límites

Cada registro expresa un caso de prueba, no una conclusión sobre una infraestructura real. `label_basis` deja explícita la razón manual de la etiqueta esperada. `severity=grave` identifica errores cuya aceptación podría cambiar una conclusión de seguridad, privacidad, operación o aplicabilidad; `regular` identifica errores de fidelidad y cifras sin ese impacto directo.

Los veredictos usan el contrato del verificador:

- `SUPPORTED`: el contenido de la afirmación está respaldado directamente por los datos indicados.
- `CONTRADICTED`: los datos indicados contradicen la afirmación.
- `INSUFFICIENT`: falta evidencia para sostener la afirmación o resolver el dato.
- `UNCERTAIN`: el diagnóstico señala expresamente un estado no resuelto.

Este conjunto es deliberadamente pequeño y controlado; sus etiquetas no representan una evaluación estadística ni certifican la calidad de ningún modelo. Antes de añadir más filas, hay que poder vincularlas a referencias y condiciones observables sin inventar fuentes ni convertir limitaciones en hechos.
