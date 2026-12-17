# Configuración de inferencia con Amazon Bedrock y preflight

Este documento detalla los controles de separación de identidades, permisos mínimos IAM, variables de entorno y comandos locales para operar [`recommendations/inference.py`](../backend/recommendations/inference.py) y [`recommendations/cli.py`](../backend/recommendations/cli.py).

---

## 1. Principio de separación de identidades

El diseño impide de forma estricta mezclar la sesión de diagnóstico de solo lectura con la sesión que invoca Amazon Bedrock:

1. **`DataLensReadOnlyRole` nunca invoca Bedrock**: [`is_diagnostic_readonly_role`](../backend/recommendations/inference.py#L237-L250) rechaza cualquier ARN cuyo principal canónico corresponda al rol `DataLensReadOnlyRole` o `assumed-role/DataLensReadOnlyRole` con error `403 InferenceDiagnosticRoleForbidden`.
2. **Prohibición de fallback a credenciales de diagnóstico**: Si la configuración de inferencia está incompleta (`InferenceConfig.from_env() is None`) o la identidad STS de inferencia no puede verificarse, el sistema responde `503 RecommendationsDisabled` o `503 InferenceIdentityUnavailable` sin reutilizar la sesión del diagnóstico.
3. **Comparación por principal canónico**: [`canonical_principal`](../backend/recommendations/inference.py#L214-L234) normaliza `arn:aws:sts::<cuenta>:assumed-role/<rol>/<nombre_sesion>` a `arn:aws:sts::<cuenta>:assumed-role/<rol>`. **Dos sesiones STS del mismo rol se consideran la misma identidad**, independientemente del nombre de sesión.
4. **Regla entre cuenta evaluada y cuenta de inferencia** ([`validate_inference_identity`](../backend/recommendations/inference.py)):
   - Por defecto (`DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL=false`), si la cuenta de inferencia coincide con `evaluated_account`, la invocación se rechaza con `409 InferenceAccountConflict`.
   - Solo para pruebas locales explícitas (`DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL=true`), se admite la misma cuenta **únicamente** si se conoce `diagnostic_identity_arn` y su principal canónico es distinto al de inferencia; en caso contrario, se rechaza con `409 InferenceIdentityConflict`.
5. **Procedencia verificable del diagnóstico (R10)** ([`validate_diagnostic_provenance`](../backend/recommendations/inference.py)):
   - `DiagnosticProvenance` distingue tres categorías (`provenance_category`): `verified` (`live_connection`, `stored_scan`, `synthetic_scenario`), `operator_declared` (`operator_declared`, `verified_test_config`) y `historical_unverified` (`unverified_historical`).
   - Los JSON E6 sanitizados con identificadores seudonimizados (`000000000001`, `900000000001`, etc.) **nunca** se utilizan como ID de cuenta AWS real para autorizar la separación de cuentas y devuelven `409 DiagnosticProvenanceUnverified`, exigiendo usar un diagnóstico almacenado en MongoDB, un escenario sintético o una declaración de operador (`--evaluated-account` / `--provenance-source operator_declared` / `verified_test_config=True` en Laboratorio).
   - Cualquier inconsistencia entre `diagnostic_identity_arn` y `evaluated_account`, ARN malformado o intento de sustituir la cuenta de un `stored_scan` se rechaza con `409/422 DiagnosticProvenanceInconsistent`.
6. **Autenticación SigV4, reintentos SDK y compatibilidad de parámetros Converse (R15)**:
   - [`_inference_client_config`](../backend/recommendations/inference.py) fija `signature_version="v4"`, `auth_scheme_preference="sigv4"` y `retries={"mode": "standard", "total_max_attempts": 1}` para asegurar que la sesión STS verificada sea siempre la identidad llamadora y evitar reintentos ocultos en botocore fuera del control presupuestado de [`engine.py`](../backend/recommendations/engine.py).
   - [`describe_model_capabilities`](../backend/recommendations/inference.py) valida la compatibilidad de `effort` y `textFormat` (`json_schema`): si se solicita `effort` en un modelo no compatible (por ejemplo `amazon.nova-lite-v1:0` o `anthropic.claude-3-5-haiku-20241022-v1:0`), la invocación se rechaza antes de llamar a AWS con `422 IncompatibleInferenceParameter`. En modelos compatibles, si `effort` está activo, `temperature` se omite automáticamente de `inferenceConfig`.

---

## 2. Política IAM mínima recomendada para la identidad de inferencia

La identidad de inferencia (rol o usuario dedicado, separado de `DataLensReadOnlyRole`) debe contar únicamente con permisos de verificación STS, consulta de disponibilidad para `--preflight` e invocación de modelo/perfil autorizado. **No debe tener permisos de lectura sobre S3, KMS, IAM, CloudTrail, Macie, GuardDuty, AWS Backup, OpenSearch Serverless, S3 Vectors ni Knowledge Bases de la cuenta evaluada.**

Acciones requeridas por [`recommendations/inference.py`](../backend/recommendations/inference.py):

- `sts:GetCallerIdentity` — verificación de cuenta y ARN canónico en [`_connect_inference_raw`](../backend/recommendations/inference.py).
- `bedrock:InvokeModel` — invocación `bedrock-runtime:Converse` en [`invoke_converse`](../backend/recommendations/inference.py).
- `bedrock:GetFoundationModel` y/o `bedrock:GetInferenceProfile` — verificación de disponibilidad en [`check_model_availability`](../backend/recommendations/inference.py) según si `DATA_LENS_BEDROCK_MODEL_ID` es un modelo fundacional o un perfil de inferencia (`us.`, `eu.`, `global.`, o ARN `inference-profile/`).

Ejemplo de política IAM mínima (ajustar `<REGION>`, `<INFERENCE_ACCOUNT_ID>` y los recursos autorizados):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "VerifyInferenceIdentity",
      "Effect": "Allow",
      "Action": "sts:GetCallerIdentity",
      "Resource": "*"
    },
    {
      "Sid": "PreflightModelAvailability",
      "Effect": "Allow",
      "Action": [
        "bedrock:GetFoundationModel",
        "bedrock:GetInferenceProfile"
      ],
      "Resource": "*"
    },
    {
      "Sid": "InvokeAuthorizedBedrockModel",
      "Effect": "Allow",
      "Action": "bedrock:InvokeModel",
      "Resource": [
        "arn:aws:bedrock:*::foundation-model/*",
        "arn:aws:bedrock:<REGION>:<INFERENCE_ACCOUNT_ID>:inference-profile/*"
      ]
    }
  ]
}
```

> **Nota de menor privilegio:** En entornos controlados, acota `Resource` de `bedrock:InvokeModel` y `bedrock:GetInferenceProfile` exclusivamente al ARN exacto del perfil de inferencia y modelos autorizados conforme a ADR-005.

---

## 3. Variables de entorno y ejemplos de configuración local

Variables leídas por [`InferenceConfig.from_env`](../backend/recommendations/inference.py) y [`backend/api/integration_api.py`](../backend/api/integration_api.py):

| Variable | Obligatoria | Valores válidos / rango | Descripción |
| --- | --- | --- | --- |
| `DATA_LENS_BEDROCK_INFERENCE_PROFILE` | Sí (si `credential_source=profile`) | Nombre de perfil AWS (`[A-Za-z0-9_.@+-]{1,128}`) | Perfil local exclusivo para inferencia en Bedrock. |
| `DATA_LENS_BEDROCK_INFERENCE_REGION` | Sí | Región comercial AWS válida | Región del cliente `bedrock` y `bedrock-runtime`. |
| `DATA_LENS_BEDROCK_MODEL_ID` | Sí | ID o ARN (`<= 512` caracteres, sin espacios) | Modelo o perfil de inferencia para `Converse`. |
| `DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL` | No (`false`) | `true`/`1` o `false`/`0` | Habilita pruebas locales en la misma cuenta con **dos identidades distintas**. |
| `DATA_LENS_BEDROCK_EFFORT` | No (`None`) | `low`, `medium`, `high`, `xhigh`, `max` | Nivel de esfuerzo de razonamiento en `outputConfig.effort` (solo modelos compatibles). |
| `DATA_LENS_BEDROCK_MAX_TOKENS` | No (`4096`) | Entero `256`–`16384` | Límite máximo de tokens de salida (`inferenceConfig.maxTokens`). |
| `DATA_LENS_BEDROCK_TEMPERATURE` | No (`None`) | Decimal `0.0`–`1.0` | Solo se envía si `DATA_LENS_BEDROCK_EFFORT` no está definido (Bedrock rechaza temperatura no por defecto junto con `effort`). |
| `DATA_LENS_BEDROCK_CREDENTIAL_SOURCE` | No (`profile`) | `profile` o `default_chain` | Origen de credenciales para la sesión de inferencia. |
| `DATA_LENS_BEDROCK_READ_TIMEOUT` | No (`120`) | Entero `5`–`600` (segundos) | Timeout de lectura HTTP para Bedrock. |
| `DATA_LENS_LOCAL_LAB` | No (`0`) | `1` o `0` | Habilita las rutas `/api/v1/lab/*` en desarrollo local por loopback. |

### Ejemplo A: Operación estándar con cuenta de inferencia separada

```bash
export DATA_LENS_BEDROCK_INFERENCE_PROFILE="datalens-bedrock-inference"
export DATA_LENS_BEDROCK_INFERENCE_REGION="us-east-1"
export DATA_LENS_BEDROCK_MODEL_ID="us.anthropic.claude-sonnet-4-20250514-v1:0"
export DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL="false"
export DATA_LENS_BEDROCK_EFFORT="high"
export DATA_LENS_BEDROCK_MAX_TOKENS="4096"
```

### Ejemplo B: Prueba local en la misma cuenta con dos identidades distintas

Supone que el diagnóstico E6 se ejecutó con un perfil asociado a `DataLensReadOnlyRole` y la inferencia se ejecuta con un perfil distinto (por ejemplo `datalens-local-llm-tester`) que apunta a otro rol o usuario IAM sin permisos de diagnóstico:

```bash
export DATA_LENS_BEDROCK_INFERENCE_PROFILE="datalens-local-llm-tester"
export DATA_LENS_BEDROCK_INFERENCE_REGION="us-east-1"
export DATA_LENS_BEDROCK_MODEL_ID="us.anthropic.claude-sonnet-4-20250514-v1:0"
export DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL="true"
export DATA_LENS_BEDROCK_EFFORT="high"
export DATA_LENS_BEDROCK_MAX_TOKENS="4096"
```

> Si deseas ajustar temperatura manualmente (`DATA_LENS_BEDROCK_TEMPERATURE=0.0`), omite `DATA_LENS_BEDROCK_EFFORT`.

---

## 4. Guía paso a paso (CLI local), Laboratorio y notas sobre ADR-005

Para un recorrido rápido orientado a tu primera invocación, consulta [`docs/guia-primera-inferencia-bedrock.md`](guia-primera-inferencia-bedrock.md).

### Paso 1: `--dry-run` sin llamar a AWS

Ejecuta las etapas deterministas 1–4 (carga de corpus `v0.6`, adaptación sanitizada E6, recuperación ADR-003, ensamblado del prompt, verificación de presupuesto y estimación referencial previa de costo si se indican modelo y región) sin requerir credenciales Bedrock:

```bash
python -m recommendations.cli \
  --dry-run \
  --scenario V2-08-ARCHITECTURE-INCOMPATIBILITY
```

También puedes cargar diagnósticos históricos desde MongoDB (`--stored-scan-id <ID> --stored-account-id <12 dígitos>`) o archivos locales (`--input reporte.json`), y guardar la traza completa con `--output salida-dry-run.json` (y `--include-raw-prompt` en escenarios sintéticos).

### Paso 2: `--preflight` para verificar identidad, procedencia y disponibilidad del modelo

Verifica la sesión STS independiente (sin usar `DataLensReadOnlyRole`), propaga `--diagnostic-identity-arn` / procedencia cuando corresponda y consulta `GetInferenceProfile` o `GetFoundationModel` en el plano de control de Bedrock sin enviar datos de ningún diagnóstico:

```bash
python -m recommendations.cli --preflight --scenario V2-07-INGESTION-FAILURES-NO-ALARMS
```

Código de salida `0` indica `"available": true`; código `1` devuelve el `error_code` tipado (`RecommendationsDisabled`, `InferenceCredentialsUnavailable`, `BedrockAccessDenied`, `BedrockModelUnavailable`, `DiagnosticProvenanceUnverified`, etc.).

### Paso 3: Primera inferencia controlada sobre escenario sintético o diagnóstico almacenado

Requiere confirmación explícita mediante `--confirm-synthetic-or-authorized` para evitar envíos accidentales a Amazon Bedrock y acepta guardrails experimentales (`--max-output-tokens`, `--max-invocations`, `--max-estimated-cost-usd`, `--max-context-tokens`, `--max-retries`):

```bash
python -m recommendations.cli \
  --invoke \
  --scenario V2-07-INGESTION-FAILURES-NO-ALARMS \
  --max-output-tokens 4096 \
  --max-invocations 2 \
  --max-estimated-cost-usd 0.25 \
  --confirm-synthetic-or-authorized \
  --output salida-v2-07.json
```

Cuando `--max-estimated-cost-usd` está activo, el motor evalúa el presupuesto antes del primer intento **y antes de cada reintento**: bloquea con `EstimatedBudgetPricingUnavailable` si el modelo/región/modalidad carece de tarifa oficial conocida en `bedrock_pricing_v1.0.json`, y bloquea con `EstimatedBudgetExceeded` si el consumo acumulado previo no pudo medirse (`usage_status="unknown"`) o si `acumulado + estimación_siguiente_intento` supera el límite (preservando `attempts`, tokens, `stop_reason` y `cost_estimate`, incluida telemetría recuperada en respuestas truncadas/filtradas como `max_tokens` o `content_filtered`). El presupuesto estimado es referencial y **no equivale a la facturación real de AWS**.

### Modo Laboratorio Local (`DATA_LENS_LOCAL_LAB=1`)

En desarrollo local sobre loopback (`127.0.0.1`), `DATA_LENS_LOCAL_LAB=1 bash serve_local.sh` habilita los endpoints `/api/v1/lab/*` y la pestaña **Laboratorio** para probar los 6 escenarios V2, diagnósticos almacenados en MongoDB (sin conexión activa ni sustitución de cuenta) o reportes E6 importados (`1.0 / 2026-11-28`, `1.1 / 2026-12-03`, `1.1 / 2026-12-04`, admitiendo `verified_test_config=True` como `operator_declared`), comparar experimentos y exportarlos en JSON/CSV sin credenciales ni prompts crudos. En producción (`DATA_LENS_LOCAL_LAB=0`), estas rutas devuelven `403 LabDisabled`.

### Notas de gobernanza y selección de modelo (ADR-005)

Conforme a [`data_lens_prompt_v1.0.json`](../backend/recommendations/artifacts/data_lens_prompt_v1.0.json#L13-L19) y ADR-005:

- **Modelo principal:** Claude Sonnet 5.5 (configuración inicial prevista con `effort: "high"` sobre `Bedrock Converse`).
- **Modelo de respaldo:** GPT-6.1 Terra, autorizado y aceptado explícitamente por separado. **Nunca existe fallback automático** entre modelos en tiempo de ejecución.
- **Trazabilidad de pruebas:** Todas las pruebas automatizadas del repositorio se ejecutan con sesiones simuladas locales sin llamadas reales a AWS ni consumo de créditos.
- **Controles obligatorios antes de usar datos reales:**
  1. Verificar que `DATA_LENS_BEDROCK_INFERENCE_REGION` corresponda a una región comercial aprobada y habilitada en la cuenta de inferencia.
  2. Confirmar las condiciones de retención y no entrenamiento de Amazon Bedrock vigentes en la cuenta utilizada.
  3. Obtener autorización explícita del responsable antes de enviar cualquier diagnóstico E6 real (incluso saneado) fuera de escenarios sintéticos V2.
