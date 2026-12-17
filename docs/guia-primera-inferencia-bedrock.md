# Guía rápida para tu primera inferencia controlada en Amazon Bedrock

Esta guía práctica explica cómo preparar tu perfil AWS independiente, validar el caso sin consumir créditos (`--dry-run` y `--preflight`), ejecutar tu primera inferencia controlada sobre un escenario sintético V2 (vía CLI o Laboratorio Local) e interpretar la telemetría y el costo estimado.

> **Importante:** Todas las pruebas automatizadas del repositorio se ejecutan con simuladores locales sin llamadas reales a AWS ni consumo de créditos. La ejecución real en Amazon Bedrock requiere credenciales válidas, autorización explícita y genera cargos facturados por AWS según tu cuenta.

---

## 1. Configurar el perfil AWS independiente de inferencia

Data Lens **nunca** reutiliza el rol `DataLensReadOnlyRole` ni la sesión del diagnóstico para invocar modelos. Debes configurar un perfil AWS exclusivo para inferencia con permisos mínimos (`sts:GetCallerIdentity`, `bedrock:GetFoundationModel`, `bedrock:GetInferenceProfile` y `bedrock:InvokeModel`).

Consulta el detalle de política IAM mínima en [`docs/configuracion-bedrock-inferencia.md`](configuracion-bedrock-inferencia.md).

### Opción A: Cuenta AWS separada (recomendada)

```bash
export DATA_LENS_BEDROCK_INFERENCE_PROFILE="datalens-bedrock-inference"
export DATA_LENS_BEDROCK_INFERENCE_REGION="us-east-1"
export DATA_LENS_BEDROCK_MODEL_ID="us.anthropic.claude-sonnet-4-20250514-v1:0"
export DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL="false"
export DATA_LENS_BEDROCK_EFFORT="high"
export DATA_LENS_BEDROCK_MAX_TOKENS="4096"
```

### Opción B: Misma cuenta en pruebas locales (dos identidades distintas)

Solo para pruebas locales cuando el diagnóstico se realizó con `DataLensReadOnlyRole` y la inferencia usa **otro usuario o rol IAM distinto**:

```bash
export DATA_LENS_BEDROCK_INFERENCE_PROFILE="datalens-local-llm-tester"
export DATA_LENS_BEDROCK_INFERENCE_REGION="us-east-1"
export DATA_LENS_BEDROCK_MODEL_ID="us.anthropic.claude-sonnet-4-20250514-v1:0"
export DATA_LENS_BEDROCK_ALLOW_SAME_ACCOUNT_LOCAL="true"
export DATA_LENS_BEDROCK_EFFORT="high"
export DATA_LENS_BEDROCK_MAX_TOKENS="4096"
```

En este modo debes pasar `--diagnostic-identity-arn` (y `--evaluated-account` si aplica) para verificar que el principal canónico de inferencia sea distinto del principal de diagnóstico; de lo contrario, se bloqueará con `InferenceIdentityConflict` (`409`).

---

## 2. Validar contexto y conectividad sin consumir inferencia (`--dry-run` y `--preflight`)

### Paso 2.1: `--dry-run` (sin llamadas a AWS)

Prepara el payload saneado, recupera fichas BP del corpus aprobado (`v0.6`), estima los tokens de entrada y calcula la cota superior de costo previo usando el catálogo [`bedrock_pricing_v1.0.json`](../backend/recommendations/artifacts/bedrock_pricing_v1.0.json):

```bash
.venv/bin/python -m recommendations.cli \
  --dry-run \
  --scenario V2-07-INGESTION-FAILURES-NO-ALARMS \
  --output salida-dry-run-v2-07.json \
  --include-raw-prompt
```

Verifica en el resumen JSON:
- `estimated_input_tokens` y `prompt_bytes` dentro del presupuesto (`180000` tokens / `600000` bytes).
- `selected_knowledge_ids` (para `V2-07`, debe incluir `BP-011` y `BP-012` y excluir `BP-013`/`BP-015`).
- `uses_unapproved_artifacts: false` (corpus aprobado `0.6`).
- `pre_invocation_cost_estimate` (cuando se especifican `--model-id` y `--region`).

### Paso 2.2: `--preflight` (sin enviar datos de diagnóstico)

Verifica la identidad STS de inferencia y consulta el plano de control de Bedrock (`GetInferenceProfile` o `GetFoundationModel`) sin enviar ningún reporte:

```bash
.venv/bin/python -m recommendations.cli \
  --preflight \
  --scenario V2-07-INGESTION-FAILURES-NO-ALARMS
```

- Código de salida `0` y `"available": true` confirman identidad válida y modelo/perfil activo.
- También revisa `capabilities` (`supports_effort`, `supports_json_schema_output_format`, `inference_mode`). Recuerda que modelos como `amazon.nova-lite-v1:0` o `anthropic.claude-3-5-haiku-20241022-v1:0` rechazan `effort` con `IncompatibleInferenceParameter` (`422`), y en modelos compatibles `temperature` se omite automáticamente cuando `effort` está activo.

---

## 3. Ejecutar la primera inferencia controlada

### Opción 3A: Vía CLI (`--invoke`)

```bash
.venv/bin/python -m recommendations.cli \
  --invoke \
  --scenario V2-07-INGESTION-FAILURES-NO-ALARMS \
  --max-output-tokens 4096 \
  --max-invocations 2 \
  --max-estimated-cost-usd 0.25 \
  --confirm-synthetic-or-authorized \
  --output salida-v2-07.json
```

> **Sobre JSON E6 sanitizados y procedencia:** Si usas `--input archivo-saneado.json` con cuenta seudonimizada (`000000000001`, `900000000001`, etc.), el sistema bloqueará la inferencia con `DiagnosticProvenanceUnverified` porque no puede usar IDs ficticios para autorizar la separación de cuentas. En ese caso, utiliza un diagnóstico guardado en MongoDB (`--stored-scan-id` + `--stored-account-id`, sin intentar sustituir su cuenta evaluada o devolverá `409 DiagnosticProvenanceInconsistent`), un escenario sintético (`--scenario`) o declara explícitamente `--evaluated-account` / `--provenance-source operator_declared` (o `verified_test_config=True` en Laboratorio) bajo categoría `operator_declared` sin re-escanear AWS.

### Opción 3B: Vía Laboratorio Experimental Local (UI + API)

El laboratorio está desactivado por defecto en producción (`DATA_LENS_LOCAL_LAB=0`). Para habilitarlo en desarrollo local sobre loopback (`127.0.0.1`):

```bash
DATA_LENS_LOCAL_LAB=1 bash serve_local.sh
```

Luego abre `http://127.0.0.1:8830/` y entra a la pestaña **Laboratorio**:
1. Elige el origen: **Escenario sintético V2** (`V2-07-INGESTION-FAILURES-NO-ALARMS`), **Diagnóstico almacenado** en MongoDB (sin necesitar conexión activa de diagnóstico ni cambiar su cuenta) o **Importar E6** (`1.0 / 2026-11-28`, `1.1 / 2026-12-03` o `1.1 / 2026-12-04`, con `verified_test_config=True` como `operator_declared` si el archivo está sanitizado).
2. Selecciona modelo, región, perfil de inferencia, límites de presupuesto (`ExperimentLimits`) y corpus (`0.6` aprobado por defecto; `0.7-rc` requiere opt-in explícito y marca `uses_unapproved_artifacts: true`).
3. Ejecuta primero **Dry-run** (no llama a Bedrock) y luego **Invocar Bedrock** con confirmación explícita (`confirm: true`).
4. Consulta el historial comparativo de experimentos sin sobrescribir recomendaciones normales y exporta los resultados saneados en JSON o CSV desde **Exportar JSON / Exportar CSV** (`GET /api/v1/lab/experiments/export?format=json|csv`, sin credenciales ni prompts crudos).

---

## 4. Interpretar telemetría por intento, tokens y costo estimado

En la salida JSON (`salida-v2-07.json` o registro del laboratorio), revisa los siguientes campos:

- **`attempts` (telemetría por intento)**: lista cronológica con cada invocación realizada (`attempt_number`, `status`: `succeeded` | `validation_failed` | `invocation_failed`, `is_retry`, `input_tokens`, `output_tokens`, `total_tokens`, `cache_read_input_tokens`, `cache_write_input_tokens`, `usage_status`, `latency_ms`, `stop_reason`, `error_code`). Incluso cuando Bedrock devuelve una respuesta truncada (`stop_reason="max_tokens"`) o filtrada (`"content_filtered"`) que se rechaza en `_parse_converse_response`, se preservan el `stop_reason` real y los tokens reportados en `OperationError.telemetry` (con `total_max_attempts=1` en el cliente botocore para evitar reintentos ocultos del SDK).
- **Tokens estimados vs reales y acumulación**:
  - `estimated_input_tokens` es la estimación previa al envío calculada localmente por el constructor de prompts.
  - `usage` (`input_tokens`, `output_tokens`) y `latency_ms` representan la **suma acumulada de todos los intentos** (incluyendo respuestas rechazadas o intentos previos descartados por validación en reintentos).
  - Si Bedrock no devuelve métricas en un intento, se registra `usage_status: "unknown"` y `usage: null` (o `"partial"` si faltan solo en algún intento). **Nunca se asume `0` ante métricas faltantes.**
- **Costo estimado (`cost_estimate`) y presupuesto acumulado (`--max-estimated-cost-usd`)**:
  - Calculado con el catálogo versionado [`bedrock_pricing_v1.0.json`](../backend/recommendations/artifacts/bedrock_pricing_v1.0.json) (`input + output + cache_read + cache_write`) cuando existe tarifa explícita para `(model_id, region, inference_mode)`.
  - Incluye `currency`, `effective_date`, `source_url`, `pricing_version` y `rate_card`.
  - Si el modelo, región o modalidad no figura en el catálogo, devuelve `status: "not_calculated"` y `estimated_cost_usd: null` (nunca inventa tarifas); si hay límite presupuestario configurado, la invocación se bloquea antes de llamar a AWS con `EstimatedBudgetPricingUnavailable`.
  - Antes del primer intento y antes de cada reintento, el motor verifica `consumo_acumulado + estimación_siguiente_intento <= max_estimated_cost_usd` (y bloquea también si algún intento previo tiene `usage_status="unknown"`), devolviendo `EstimatedBudgetExceeded` y conservando `attempts`, tokens y `cost_estimate` acumulados.
  - **Aviso obligatorio:** El presupuesto y costo calculados son una **estimación referencial basada en tarifas públicas de Amazon Bedrock y no equivalen ni garantizan el costo facturado por AWS**.
