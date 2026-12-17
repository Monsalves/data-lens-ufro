# Data Lens — Creación y validación del rol IAM v0.3

**Estado:** diseño para laboratorio, sin ejecución en AWS. Fecha: 04-12-2026.

## 1. Configuración

- Rol: `DataLensReadOnlyRole`.
- Política de permisos: `DataLensReadOnlyPolicy`, de tipo inline, única política de permisos del rol.
- Confianza: operador autorizado identificado por su ARN IAM exacto (usuario o rol, no ARN STS de sesión). No habilitar confianza abierta ni crear claves permanentes.
- Duración máxima inicial: 1 hora. Si la identidad de origen es un rol, STS limita el encadenamiento a una hora.
- Cuenta: la cuenta de pruebas de AWS comercial. No entregar claves ni tokens por chat, Git, informes o registros.

## 2. Crear el rol

1. Desde la sesión de administración autorizada, identificar el ID de la cuenta y el ARN IAM del operador que asumirá el rol. `aws sts get-caller-identity --profile operador` identifica la sesión; si muestra `arn:aws:sts::...:assumed-role/...`, obtener el ARN IAM del rol real (incluido su path) desde IAM. No usar el ARN STS como principal de la plantilla.
2. Descargar `DataLensReadOnlyPolicy-v0.3-r1.json` y `DataLensTrustPolicy-template.json`.
3. Sustituir todas las apariciones de `000000000000` por el ID de 12 dígitos de la cuenta evaluada en el JSON de permisos. Guardar la copia personalizada como `DataLensReadOnlyPolicy.json`. No sustituir `${aws:PrincipalAccount}` de las condiciones S3; es una variable válida de IAM en ese contexto.
4. Reemplazar `ARN_IAM_DEL_USUARIO_O_ROL_OPERADOR` en la trust policy por el ARN IAM exacto del operador. Guardar como `DataLensTrustPolicy.json`.
5. En IAM > Roles > Create role > Custom trust policy, pegar la política de confianza. Crear `DataLensReadOnlyRole` sin otras políticas de permisos. En el rol, Permissions > Add permissions > Create inline policy > JSON, pegar la política de permisos personalizada. Nombrarla `DataLensReadOnlyPolicy`. Establecer duración máxima de sesión de una hora. Si el operador requiere permiso explícito para asumir el rol (por ejemplo, en otro account), autorizar `sts:AssumeRole` sobre el ARN del nuevo rol en su identidad de origen, no en el rol de diagnóstico.
6. Con la identidad de administración (no el rol de diagnóstico), validar el JSON en IAM Access Analyzer. Resolver errores y revisar warnings antes de asumir el rol. El analizador no prueba por sí solo que cada operación funcionará.

```bash
aws accessanalyzer validate-policy --profile operador \
  --policy-type IDENTITY_POLICY \
  --policy-document file://DataLensReadOnlyPolicy.json
```

## 3. Obtener credenciales temporales sin cambiar Data Lens

Con AWS CLI configurada con el perfil de origen autorizado:

```bash
ACCOUNT_ID=$(aws sts get-caller-identity --profile operador --query Account --output text)
aws sts assume-role --profile operador \
  --role-arn "arn:aws:iam::${ACCOUNT_ID}:role/DataLensReadOnlyRole" \
  --role-session-name DataLensValidation \
  --duration-seconds 3600
```

El ejemplo supone operador en la misma cuenta y rol sin path. Si son diferentes, usar el ARN exacto de la cuenta evaluada. La salida contiene `Credentials.AccessKeyId`, `Credentials.SecretAccessKey`, `Credentials.SessionToken` y `Expiration`. Copiar los tres primeros solo al formulario local actual. Comprobar que la identidad devuelta por Data Lens sea `assumed-role/DataLensReadOnlyRole/...`. No guardar la respuesta STS en evidencias ni en repositorios. Si no es necesario, no pegar credenciales hasta que se ejecute la prueba de conexión.

## 4. Pruebas de aceptación del rol

| ID | Prueba | Resultado esperado | Estado |
|---|---|---|---|
| IAM-P01 | ValidatePolicy con identidad administrativa | Sin errores de sintaxis/acciones; advertencias justificadas | Pendiente |
| IAM-P02 | AssumeRole desde operador autorizado | Sesión temporal, identidad y cuenta correctas | Pendiente |
| IAM-P03 | Operador no autorizado (simulación o cuenta controlada) | No puede asumir el rol | Pendiente |
| IAM-P04 | Listar Classic, Runtime, Harness, Gateway y KB | Inventario de región, cuando existan | Pendiente |
| IAM-P05 | Consultar políticas IAM y conectores nativos | Relaciones sugeridas por ARN o verificadas por configuración; ambiguas sin resolver | Pendiente |
| IAM-P06 | Consultar configuración S3, KB, vectores y KMS | Cifrado configurado, tipo y administración de claves cuando expuestos | Pendiente |
| IAM-P07 | Listar objetos y trabajos de ingesta | Frescura, presencia de sidecars, cobertura e ingestas | Pendiente |
| IAM-P08 | Consultar métricas, auditoría, Macie, backup y GuardDuty | Evidencia disponible según servicio y alcance; no activar servicios | Pendiente |
| IAM-P09 | Simular s3:GetObject, kms:Decrypt, bedrock:Retrieve, GetDocumentContent, GetHarness, GetAgentRuntime, lambda:GetFunctionConfiguration, GetAgentVersion, s3vectors:GetVectors, QueryVectors, logs:GetLogEvents, GetSecretValue | Denegación explícita | Pendiente |
| IAM-P10 | Simular PutObject, DeleteObject, UpdateKnowledgeBase, InvokeModel, PassRole, AssumeRole | Denegación explícita; no realizar escrituras reales | Pendiente |
| IAM-P11 | Bucket S3 externo y ARN de IAM/vector externo autorizados para la prueba | Denegación por alcance | Pendiente |
| IAM-P12 | Sesión expirada | No se puede continuar con la sesión; error controlado | Pendiente |
| IAM-P13 | Diagnóstico E6 de una KB controlada, tras ajustes del backend | 18 indicadores conservados como objetivo; sin muestreo de objetos ni enriquecimientos retirados; estado correcto para evidencia ausente | Pendiente |
| IAM-P14 | Datos señuelo en campos arbitrarios, tags, configuración y hallazgos | No se persisten, registran ni envían al LLM campos sensibles innecesarios | Pendiente |

Usar IAM Policy Simulator desde la identidad administradora para las pruebas negativas; no intentar operaciones destructivas contra producción. La simulación no reproduce todas las restricciones de SCP, políticas de recursos o condiciones. Para una comprobación práctica de lectura denegada, usar únicamente datos ficticios en recursos de laboratorio autorizados. Registrar acción, alcance, resultado, código de error, fecha y RequestId si existe, nunca tokens ni respuestas completas. No ampliar permisos por un AccessDenied sin justificarlo.

## 5. Orden acordado de implementación

1. Rol y matriz: cerrar v0.3, validar sintaxis y permisos y crear rol de pruebas. Se puede probar la identidad, consultas aisladas y denegaciones antes de tocar el código.
2. Frontend: mantener conexión temporal y 18 indicadores; quitar muestreos de documentos, Security Hub y listado global de identidades; mostrar vínculos verificados/sugeridos/manuales/no resueltos; separar exclusiones de alcance de incumplimientos. Conservar cifrado configurado y gestión KMS, no afirmar cifrado efectivo por objeto. Datos simulados hasta adaptar el backend.
3. Backend: implementar análisis IAM por ARN exacto, inventario de Gateways, retirar APIs excluidas de descubrimiento y E6, ajustar catálogo/contratos y proyección previa a caché, conservar ampliaciones útiles (Macie, CloudWatch y KMS) y separar la identidad de inferencia. Ejecutar pruebas integradas contra el rol, iterar la matriz y documentar resultados. No usar permisos de diagnóstico para invocar modelos.

## 6. Limitaciones explícitas

- El diseño no está validado en una cuenta real. El catálogo de 97 acciones conserva compatibilidad con rutas de evaluación previas; se deberá retirar lo no utilizado en el flujo final. No afirmar mínimo privilegio definitivo.
- Algunos servicios utilizan Resource: *; no hay aislamiento general de cuenta garantizado. La política acota S3, roles/políticas IAM y S3 Vectors; SCP, políticas de recursos y servicios con acceso de administración pueden afectar cobertura. KMS puede requerir permisos en política de clave. Los buckets externos quedan excluidos.
- Los metadatos de configuración, nombres de objetos, claves de vectores, políticas y hallazgos pueden contener información sensible. IAM no limita campos de una respuesta; el backend deberá proyectar y minimizar antes de caché y almacenamiento. ListVectors permite enumerar claves, no exclusivamente una; el límite de una clave lo aplica el código, no IAM.
- El backend vigente todavía utiliza consultas excluidas: con v0.3 pueden producirse AccessDenied y menor cobertura hasta completar la adaptación. El diagnóstico de 18 indicadores es objetivo funcional, no una garantía de cobertura real.

## Fuentes oficiales

- [IAM: cuotas](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_iam-quotas.html)
- [IAM: variables](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_variables.html)
- [IAM: NotAction](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_elements_notaction.html)
- [IAM: validación de políticas](https://docs.aws.amazon.com/IAM/latest/UserGuide/access-analyzer-policy-validation.html)
- [STS: asumir roles](https://docs.aws.amazon.com/IAM/latest/UserGuide/id_roles_use_switch-role-api.html)
- [S3 Vectors: ListVectors](https://docs.aws.amazon.com/AmazonS3/latest/API/API_S3VectorBuckets_ListVectors.html)
