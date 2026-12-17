# Integración de Data Lens

> La [guía IMP-MVP-01](imp-mvp-01-cierre.md) describe el arranque y la validación de la rama MCP. Esta página documenta la integración I0–I5 y sus resultados históricos.

## Alcance

I0 revisa la compatibilidad del prototipo. I1 incorpora React v4.15.1 como visor de fotografías E6 v1.0. La fuente visual es el [commit aprobado de `Monsalves/data-lens`](https://github.com/Monsalves/data-lens/commit/116b01a55193e11dfa4999a1edc1182a5df0300c), directorio `prototipo/frontend-v4/`. Se integró en `frontend-v4/` de la copia local vinculada a `Monsalves/data-lens-prototipo`. La auditoría usó el backend local, incluidas las modificaciones de E6 que ya estaban en el espacio de trabajo.

I2 conecta el asistente React con las operaciones de identidad, descubrimiento, revisión de vínculos, topología y evaluación E6. FastAPI sirve React y la API en el mismo origen de loopback.

I3 incorpora PyMongo y MongoDB al flujo conectado. Los diagnósticos, el historial por cuenta y las decisiones de revisión se recuperan tras reiniciar FastAPI.

I5 añade recomendaciones opcionales mediante Amazon Bedrock sobre fotografías E6 archivadas. La evaluación funciona con la generación desactivada.

## Modos del frontend (consolidación visual, 03/12/2026)

- Aplicación conectada: `npm run build --prefix frontend-v4` (modo predeterminado). Conserva los selectores de cuenta y diagnóstico, la importación E6 y el recorrido de conexión a la API.
- Laboratorio aislado: desde `frontend-v4`, `npm run dev -- --mode visual` o `npm run build -- --mode visual`. Usa escenarios sintéticos y no conecta con AWS. GitHub Pages publica exclusivamente este modo desde `demo-visual`.
- El pipeline compila ambos modos y ejecuta las pruebas del frontend. Estos controles no sustituyen la validación de la API ni una ejecución AWS real.
- No se cambian las mediciones, el contrato E6 ni la lógica del backend durante esta consolidación. Los pendientes BE-VIS-001 y BE-DOC-002 se gestionan por separado en `data-lens-workspace`.

## Arquitectura

| Componente | Responsabilidad en I1 |
| --- | --- |
| Python E0–E7 | Descubrimiento, revisión, topología y evaluación. El comando `backend/main.py scan` genera evidencia E6 v1.1. La evaluación histórica continúa disponible en `scan --legacy` y E7. |
| Contrato E6 | Esquema `1.1`, catálogo `2026-12-03` y cinco pilares. También se abren reportes PDF `1.0 / 2026-11-28`. `assessment/e6_catalog.py` define las 18 mediciones y los dos enriquecimientos condicionales. `assessment/e6_model.py` construye el reporte y `assessment/e6_html.py` verifica su coherencia. |
| React, TypeScript y Vite | Vite sirve la aplicación en loopback. El selector de archivos entrega el texto a `importE6`, el adaptador valida la fotografía y las vistas consumen el contrato. Exportar desde Historial recupera la fotografía completa. |
| Datos locales | Las fotografías abiertas y sus cuentas están en memoria durante la sesión. El navegador guarda preferencias de orden visual. El laboratorio visual se activa exclusivamente mediante el modo de compilación Vite `visual`; la compilación predeterminada utiliza la API local. |

El flujo de I1 es **JSON E6 local → constructor de vista → resumen, diagnóstico, explorador, fichas e historial de sesión**. En I2, la API usa el mismo visor para las fotografías generadas por el motor.

### Persistencia I3

| Datos | Almacenamiento y alcance |
| --- | --- |
| Cuenta y conexión | MongoDB conserva el ID de cuenta, región, alias, identidad y última verificación. Las conexiones restauradas requieren una nueva verificación para iniciar diagnósticos. |
| Revisiones E4 | Cada revisión registra sus nuevas decisiones identificadas por cuenta, conexión, descubrimiento y revisión. Las decisiones vigentes al resolver la topología se adjuntan a la fotografía del diagnóstico. |
| Diagnóstico E6 | GridFS conserva el JSON original y el resumen de historial con una clave única por cuenta e ID de escaneo. La API confirma la ejecución cuando el almacenamiento acepta la fotografía. Los reintentos idénticos son idempotentes y una fotografía distinta con la misma clave se rechaza. |
| Recomendaciones | I5 guarda el resultado, las referencias y el consumo en una colección separada por cuenta e ID de escaneo. La fotografía E6 original permanece íntegra. |
| Credenciales y ejecución en curso | Los proveedores AWS, los descubrimientos interactivos y la cola viven en memoria de FastAPI. Consultar una fotografía o el historial solo lee MongoDB. |

La instancia local usa un socket Unix privado bajo `.data-lens-local/`, con acceso del usuario del proceso. La carpeta está excluida de Git. El almacenamiento de fotografías usa GridFS para admitir reportes de más de 16 MiB. [MongoDB y sockets Unix](https://www.mongodb.com/docs/manual/reference/program/mongod/#std-option-mongod.--bind_ip) · [GridFS en PyMongo](https://www.mongodb.com/docs/languages/python/pymongo-driver/current/crud/gridfs/)

La versión aprobada cargaba escenarios de revisión al abrir el visor. Su asistente usaba un temporizador para copiar una fotografía de ejemplo. `DataLensService` declaraba operaciones sin implementación. La auditoría identificó diferencias de contrato para las credenciales, la respuesta de descubrimiento, las decisiones E4 y el inicio y seguimiento de la evaluación.

## Matriz de compatibilidad

| Flujo de React | Operación disponible en el backend | Cómo se resuelve en I1 |
| --- | --- | --- |
| `verifyConnection` | `main.connect` / `connect_session`, E0. La identidad estándar sale de STS. | La pestaña Conexiones lista cuentas identificadas en los reportes abiertos. La verificación desde React queda pendiente. |
| `discover` | `main.discover`, E1–E3. `collect_inventory` reúne recursos, `relationship_report` obtiene relaciones explícitas y `candidate_report` registra candidatos. | El explorador lee el inventario y las relaciones de la fotografía E6. |
| Revisar vínculos y escoger casos RAG o KB | `Review` y `apply_batch`, E4. `select_bases`, `resolve_snapshot` y `resolve_topology`, E5. Se preservan decisiones y evidencia. | El filtro usa relaciones verificadas y configuradas para localizar unidades del caso. Los destinos de relaciones potenciales quedan visibles con su certeza. Si falta un destino, la ficha conserva la relación y su motivo. |
| Inicio y progreso de evaluación | `assessment.e6.select` y `assessment.e6.run` ejecutan el catálogo vigente. `main.assess_snapshot` ejecuta la versión histórica. Ambos son síncronos. | El asistente mantiene sus cuatro etapas y permite revisar una configuración con el reporte abierto. El botón de ejecución queda desactivado. |
| `getScan` y `listScans` | La CLI escribe `scan.json` y `scan-report.html`. El historial E7 usa IndexedDB. | Importación, cambio de cuenta, apertura histórica y exportación en React. Se identifica una fotografía mediante su cuenta y su `scan_id`. |
| Resumen y diagnóstico | `measurements`, `units`, `indicators`, `summary`. | Las tarjetas usan los estados del E6 para la fotografía completa. Los filtros de caso calculan cobertura sobre sus unidades. Un reporte filtrado en origen puede contener un subconjunto del catálogo. |
| Inventario, mapa y soberanía | `resources`, `relationships`, `CUM-02` y consultas referenciadas. | Se reutilizan el explorador inmersivo, siluetas, filtros, panel y mapamundi. Se incluyen activos aislados. El rol IAM se consulta en la ficha del recurso asociado. La vista territorial usa las ubicaciones de CUM-02 y ofrece un listado para recursos sin región identificada. |
| Observaciones y fichas | `facts`, `indicators`, `reason_codes`, `evidence_refs`, `limitations`, `enrichments`. | Detalles técnicos, motivos y consultas en las fichas. Resumen de limitaciones y enriquecimientos con el alcance del diagnóstico completo. |
| Recomendaciones | La salida canónica E6 entrega evidencia. La generación está prevista con Bedrock en I5. | Un JSON importado abre con recomendaciones desactivadas. |

## Decisiones del adaptador E6

- Validar versión, catálogo, forma, tipos, estados y referencias antes de incorporar una fotografía. El formato E6 6.1 de `scan --legacy` usa el visor E7. La validación preserva el JSON de origen, incluido el detalle de los indicadores.
- Conservar `0` como valor observado. Una ausencia confirmada se identifica con `ABSENT_CONFIRMED`. Un indicador con denominador cero conserva `NOT_APPLICABLE` y `ZERO_DENOMINATOR`. `NOT_MEASURED` y `PARTIALLY_MEASURED` se acompañan de los motivos y limitaciones disponibles.
- Los porcentajes se presentan con el universo y las limitaciones de la medición correspondiente. La cobertura ejecutiva indica disponibilidad de evidencia y los cuatro estados registran disponibilidad de medición.
- Los nombres del catálogo de presentación enlazan con los identificadores canónicos del backend. Las fichas técnicas ofrecen los hechos, indicadores y evidencia registrados, incluidos los vínculos de recurso con su procedencia, certeza y motivo.
- La aplicación abre sin fotografías por defecto. El JSON se procesa en el navegador. Las pruebas usan reportes sintéticos o saneados y el arranque Vite deshabilita la carga de archivos de entorno. Las copias de `scan-output/` están excluidas del control de versiones.

## Contrato HTTP de I2

La [especificación OpenAPI local](http://127.0.0.1:8830/openapi.json) describe las entradas y salidas Pydantic. Las solicitudes JSON usan el prefijo `/api/v1`.

| Método y ruta | Entrada principal | Resultado |
| --- | --- | --- |
| `GET /connections` | Sin cuerpo. | Conexiones locales verificadas y su estado. |
| `GET /connections/profiles` | Lanzamiento local autorizado. | Nombres de perfiles AWS detectados por el SDK. |
| `POST /connections` | `profile`, `region`, `alias` opcional. | ID de conexión, cuenta, región e identidad verificada con STS. |
| `POST /connections/temporary` | Access Key ID, Secret Access Key, token de sesión, región y alias opcional. | Metadatos de la conexión verificada con STS. |
| `POST /connections/{cid}/discoveries` | `{}`. | Inventario, ámbitos de agente, vínculos, KB independientes, evidencia y revisión inicial. |
| `POST /connections/{cid}/discoveries/{did}/review` | Revisión vigente, acción, identificadores pertinentes y motivo. | Nueva revisión con decisiones y elegibilidad de vínculos. |
| `POST /connections/{cid}/discoveries/{did}/topologies` | Revisión vigente, IDs de KB directas y de vínculos elegibles. | Topología E5 y estado de resolución por KB. |
| `POST /connections/{cid}/runs` | ID de topología, nombre, `history_days` opcional y `opt_in` opcional. | ID y estado de la ejecución aceptada con HTTP 202. |
| `GET /connections/{cid}/runs/{rid}` | Sin cuerpo. | Estado, fase, ID de fotografía disponible y error si corresponde. |
| `GET /accounts/{account_id}/scans` | Sin cuerpo. | Resúmenes de fotografías de la cuenta. |
| `GET /accounts/{account_id}/scans/{scan_id}` | Sin cuerpo. | Nombre y reporte E6 completo. |
| `GET /accounts/{account_id}/scans/{scan_id}/sanitized` | Sin cuerpo. | Copia saneada del reporte E6 archivado. |
| `POST /scans/sanitize` | Fotografía E6 1.0 o 1.1 importada, hasta 16 MiB. | Copia saneada para descargar. |
| `GET /accounts/{account_id}/scans/{scan_id}/recommendations` | Sin cuerpo. | Estado y recomendaciones guardadas. |
| `POST /accounts/{account_id}/scans/{scan_id}/recommendations` | `connection_id` y `confirm: true`. | Recomendaciones fundamentadas o constancia de que no hay candidatos elegibles. |

Las mutaciones requieren JSON. Los errores tienen la forma `{"error":{"code":"…","message":"…"}}`. Una revisión desactualizada devuelve HTTP 409. El adaptador AWS vuelve a comprobar cuenta, región y partición con STS antes de las lecturas y mantiene las rutas de agente y las selecciones directas de KB. Los perfiles se resuelven en el equipo. Las credenciales temporales introducidas en la web se mantienen en memoria del servidor local y se descartan cuando AWS rechaza la sesión por credenciales o el proceso termina. Los campos del formulario se limpian al enviar.

Una ejecución pasa por cola, validación de identidad, evaluación y registro de la fotografía. React consulta el estado hasta recibir un resultado completo, parcial o fallido. La API separa las fotografías por cuenta e identificador de evaluación. Consultar el historial solo lee las fotografías archivadas. Los diagnósticos importados desde archivos siguen en memoria del navegador.

### Referencia E7

E7 sirve en loopback y valida `Host`, `Origin` y el cuerpo recibido. Sus operaciones actuales sirven de referencia para I2.

| Método y ruta E7 | Entrada principal | Salida |
| --- | --- | --- |
| `GET /api/config` | Sin cuerpo. | Parámetros públicos de conexión y catálogo histórico 6.1. |
| `POST /api/connect` | `settings`. | Identidad y región, E0. |
| `POST /api/discover` | `settings`. | Inventario y relaciones, E1–E3. |
| `POST /api/review` | `report`, `decisions`, `actor` opcional. | Selección y decisiones de vínculos, E4. |
| `POST /api/resolve` | `report`, `settings`, `knowledge_base`. | Topología y alcance de las bases, E5. |
| `POST /api/scan` | `report`, `settings`, `knowledge_base` y opciones de evaluación. | Salida E6 histórica con `assessment.rows`. |

E7 puede devolver errores de una consulta dentro del reporte con HTTP 200. Las solicitudes inválidas devuelven HTTP 400 y los fallos de servidor HTTP 500.

## Ejecutar localmente

### Asistente conectado con historial persistente

Desde la raíz de `data-lens-backend`, con Node.js 22, Python 3.14 y el ejecutable `mongod` disponible en Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm ci --prefix frontend-v4
npm run build --prefix frontend-v4
bash serve_local.sh
```

Abre [Data Lens en 127.0.0.1:8830](http://127.0.0.1:8830/). En **Conexiones**, verifica un perfil AWS guardado y elige su región. En **Nuevo diagnóstico**, selecciona esa conexión, descubre los recursos, revisa los vínculos y elige los casos RAG confirmados o las KB directas. Resuelve la topología y ejecuta el diagnóstico. La casilla de autorización activa las lecturas ampliadas de `--opt-in`, incluidos ambos enriquecimientos condicionales. El perfil debe tener los [permisos de lectura descritos por el backend](../README.md#7-escanear-evidencia-con-e6-v10).

**Historial** permite reabrir y exportar diagnósticos, además de consultar las decisiones que se guardaron con cada fotografía nueva. Luego de reiniciar puedes abrir resultados anteriores de inmediato. Para iniciar una evaluación nueva, vuelve a verificar la conexión AWS.

`serve_local.sh` reutiliza la instancia privada de MongoDB cuando ya está iniciada. Si quieres usar una instancia propia, configura `DATA_LENS_MONGO_URI` en la terminal y, si corresponde, `DATA_LENS_MONGO_DATABASE` (por defecto `data_lens`). Un error al iniciar el almacenamiento detiene el arranque. Detener FastAPI conserva los archivos y la instancia local de MongoDB. Para una sesión temporal de I2 puedes iniciar Uvicorn directamente con ambas variables sin definir.

### Habilitar recomendaciones con Amazon Bedrock

La generación queda desactivada mientras falte cualquiera de las variables de configuración de inferencia. Por contrato IAM v0.3-r1, **la inferencia está estrictamente separada del rol de diagnóstico (`DataLensReadOnlyRole`) y nunca hace fallback hacia la sesión evaluada**:

- `DATA_LENS_BEDROCK_MODEL_ID`: modelo o perfil de inferencia autorizado que acepte `Converse` con instrucciones de sistema y salida de texto.
- `DATA_LENS_BEDROCK_INFERENCE_PROFILE`: perfil AWS local dedicado exclusivamente a la cuenta de inferencia.
- `DATA_LENS_BEDROCK_INFERENCE_REGION`: región comercial AWS donde se ejecuta `Converse`.

La identidad de inferencia necesita `bedrock:InvokeModel` en el destino aplicable y debe pertenecer a una **cuenta AWS distinta** de la evaluada. Si faltan variables o no puede verificarse la identidad de inferencia, el backend responde `503 RecommendationsDisabled` o `503 InferenceIdentityUnavailable`; si la cuenta de inferencia coincide con la cuenta evaluada, rechaza la solicitud con `409 InferenceAccountConflict`. [Ficha de modelos de AWS](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html) · [Permisos de Converse](https://docs.aws.amazon.com/bedrock/latest/APIReference/API_runtime_Converse.html) · [Cierre IAM v0.3-r1](IAM_DIAGNOSTICO_ENTREGA_v0.3-r1.md)

Para probarlo en una instancia local adicional sin detener la que ya está en uso, ejecuta desde la raíz del proyecto con un modelo y un perfil de inferencia de una cuenta separada:

```bash
DATA_LENS_BEDROCK_MODEL_ID='ID_DEL_MODELO_O_PERFIL_AUTORIZADO' \
DATA_LENS_BEDROCK_INFERENCE_PROFILE='perfil-inferencia-separado' \
DATA_LENS_BEDROCK_INFERENCE_REGION='us-east-1' \
DATA_LENS_HTTP_PORT=8833 bash serve_local.sh
```

Abre [Data Lens en el puerto de prueba](http://127.0.0.1:8833/). Verifica una conexión de diagnóstico correspondiente a la cuenta y región de la evaluación en **Conexiones** (el servidor usa esa conexión únicamente para validar el alcance del diagnóstico, mientras que la llamada `Converse` usa exclusivamente `DATA_LENS_BEDROCK_INFERENCE_PROFILE` y `DATA_LENS_BEDROCK_INFERENCE_REGION`). Reabre el diagnóstico en **Historial**, entra a **Recomendaciones**, confirma el envío de evidencia elegible y pulsa **Generar recomendaciones**. La invocación puede tener cargos. Un perfil de inferencia multirregional puede procesar la solicitud en regiones habilitadas por el perfil. [Precios de Amazon Bedrock](https://aws.amazon.com/bedrock/pricing/) · [Inferencia multirregional](https://docs.aws.amazon.com/bedrock/latest/userguide/cross-region-inference.html)

El backend proyecta observaciones E6 con nueve reglas verificables y asigna identificadores temporales para la solicitud. El modelo selecciona y ordena acciones documentadas. El servidor reconstruye el texto con mediciones, unidades, recursos, consultas y referencias AWS de origen. El modelo recibe clases de hallazgo, rangos de cantidades observadas, prioridades sugeridas y prácticas. Se excluyen nombres, ARN, documentos, credenciales e identificadores locales del escaneo.

| Pilar | Observaciones elegibles en esta versión |
| --- | --- |
| Responsabilidad | Claves de etiquetado observadas sin indicios de responsabilidad. |
| Visibilidad | PDF elegibles sin archivo de metadatos asociado y ausencia observada de un destino de logs de ingesta. |
| Calidad | Cambios posteriores a una ingesta completa, ejecuciones fallidas y documentos con errores de ingesta. |
| Seguridad | Políticas de bucket reportadas como públicas y ausencia observada de una denegación explícita de transporte inseguro. |
| Cumplimiento y privacidad | Ausencia comprobada de reglas de ciclo de vida S3. |

Solo una confirmación explícita inicia el proceso. Se admite una invocación en curso por servidor, hasta 12.000 bytes de entrada, hasta 512 tokens de salida y un máximo de cinco recomendaciones por diagnóstico. El SDK hace un solo intento. El resultado guardado se reutiliza al consultar o repetir la generación para la misma fotografía. Una respuesta incompatible se descarta. Los tokens que devuelve el servicio se conservan como conteos de uso. Sin candidatos elegibles, el servidor registra el resultado localmente sin invocar el modelo.

#### Credenciales temporales

En **Conexiones → Agregar conexión**, elige **Credenciales temporales** en **Método de conexión**. Ingresa el Access Key ID, la clave secreta y el token de la misma sesión. Elige la región donde están los recursos y pulsa **Verificar y registrar conexión**. Si la sesión vence, registra una conexión con los tres valores renovados.

También puedes registrar estos valores mediante un perfil local.

Agrega una sección nueva en `~/.aws/credentials` y completa los tres valores de la misma sesión AWS en un editor local. La sección del archivo `credentials` usa el nombre entre corchetes. [Configuración de credenciales temporales en AWS](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-files.html#cli-configure-files-format)

```ini
[data-lens-temporal]
aws_access_key_id = TU_ACCESS_KEY_ID
aws_secret_access_key = TU_SECRET_ACCESS_KEY
aws_session_token = TU_SESSION_TOKEN
```

En **Conexiones**, indica `data-lens-temporal` como **Perfil AWS del servidor** y elige la región donde están los recursos. Si vence la sesión, actualiza los tres valores y vuelve a verificar.

### Visor de archivos E6 de I1

Desde la raíz de `data-lens-backend`, con Node.js 22:

```bash
cd frontend-v4
npm ci
npm run build
npm run preview -- --port 4174 --strictPort
```

Abre [Data Lens en 127.0.0.1:4174](http://127.0.0.1:4174/) y usa **Importar E6**. Los informes usados en la validación se guardaron localmente en `scan-output/integracion-i1/`, una carpeta excluida de Git. Si conservas esos archivos, elige `real-saneado.json` para el resultado observado con 12 mediciones completas, cinco parciales y una sin medir. Elige `simulado-existente.json` para el escenario sintético de referencia con 17 completas y una parcial. Los archivos `simulado-cero.json`, `simulado-denegacion.json` y `simulado-no-aplica.json` permiten revisar los estados límite. Las copias se pueden abrir sucesivamente para probar el historial y el cambio de cuenta.

Para generar un reporte sintético en una copia limpia, prepara las dependencias Python según el [README del backend](../README.md) y ejecuta desde su raíz:

```bash
PYTHONPATH=tests .venv/bin/python - <<'PY'
import json
from pathlib import Path
from test_e6_evidence import fixture_scan

report, _ = fixture_scan()
Path('/tmp/data-lens-e6-simulado.json').write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8'
)
PY
```

`fixture_scan` utiliza la sesión sintética de la suite. Para revisar un resultado AWS propio, importa en loopback el `scan.json` de un escaneo E6 ejecutado previamente en el entorno autorizado. Mantén los archivos identificables en almacenamiento privado.

## Validación y pendientes

### I0 — Auditoría

- Se contrastaron los contratos de React y E0–E7. Se confirmó la diferencia entre el E6 histórico de E7 y E6 v1.0.
- Se validaron 89 pruebas Python con configuración y proveedores sintéticos en una copia temporal. La primera ejecución pasó 88 y omitió la comprobación HTTP por la restricción de sockets del entorno. La repetición autorizada de las ocho pruebas E7 confirmó también la prueba HTTP de loopback.

### I1 — Visor de fotografías

- `npm run build` pasó con TypeScript estricto y Vite. Pasaron seis pruebas del adaptador, incluidas las importaciones del real saneado y el simulado, la preservación de `0` y `null`, la selección por relaciones y el rechazo del formato histórico y referencias rotas.
- Se contrastaron las 18 mediciones de los reportes real saneado y simulado con las funciones de presentación. Se revisaron los universos de cobertura, los motivos del valor no calculable, el detalle de CloudTrail e IAM y la atribución de unidades a su origen.
- Chrome verificó seis reportes en loopback, los conteos por pilar, 36 aperturas de detalle, el grafo, IAM en la ficha, el mapamundi, el cambio de cuenta, el historial, la exportación íntegra y el rechazo de JSON inválido. La prueba registró cero errores de JavaScript y cero solicitudes externas.
- Se revisaron las vistas a 1440 × 1030. La hoja de estilos y la cartografía coinciden con v4.15.1. El panel lateral se superpone al extremo derecho del lienzo cuando está abierto. El lienzo se puede desplazar y el panel se puede plegar.

### I2 — Flujo conectado

- Pasaron 98 pruebas Python, incluidas las existentes de E0–E7 y las nuevas del adaptador y del contrato HTTP. Las pruebas usaron una copia temporal y un proveedor AWS sintético.
- La prueba de API observó la etapa de evaluación mientras una lectura sintética estaba en curso. Verificó selección mixta, dos KB, denegación de permisos, credenciales vencidas, revisiones obsoletas, aislamiento del historial por cuenta y recuperación sin consultas AWS.
- Chrome verificó el asistente de cuatro etapas con dos cuentas, incluyendo revisión con evidencia, confirmación y rechazo de vínculos, dos KB en un caso mixto, una KB independiente y exposición de las fotografías E6 al visor. Se comprobó la exportación íntegra desde Historial. El navegador registró cero errores JavaScript y cero solicitudes externas.
- En el servidor local de FastAPI se repitieron la importación de seis reportes, las 36 aperturas de detalle y la exportación de la fotografía original. Se verificó el arranque en loopback sin registrar ninguna cuenta AWS real.
- Chrome verificó la conexión con credenciales temporales sintéticas, la limpieza de los tres campos al enviar y la ausencia de sus valores en la respuesta y el almacenamiento web.
- El 2 de diciembre de 2026, el responsable confirmó que conectó su cuenta AWS con credenciales temporales desde la web y ejecutó un escaneo. Esta confirmación acredita el recorrido y no identifica el contenido ni el estado de las mediciones.

### I3 — Historial de MongoDB

- Pasaron 108 pruebas Python con respuestas AWS sintéticas y bases de ensayo en MongoDB 7.0. Las pruebas comprobaron una fotografía de 17 MiB, escrituras duplicadas concurrentes, aislamiento entre cuentas e inmutabilidad del JSON archivado.
- Chrome recuperó dos diagnósticos de prueba y sus decisiones después de reiniciar FastAPI. Las conexiones aparecieron como pendientes de verificación y el historial se abrió solo con lecturas locales.
- Se migró el diagnóstico que ya existía en el servidor I2. Tras activar I3, la API local devolvió el mismo JSON byte por byte. El reporte conserva la evidencia incluida originalmente. Los eventos de revisión separados se guardan en las evaluaciones creadas con I3.

### I4 — Validación del recorrido completo

La suite pasó **110 pruebas Python** con AWS simulado y bases MongoDB aisladas. Pasaron la compilación estricta de TypeScript y las seis pruebas del contrato E6. La navegación se verificó en Chrome contra una instancia separada.

| Caso | Resultado observado |
| --- | --- |
| Knowledge Base independiente | Se seleccionó, resolvió y archivó una sola KB. Las mediciones fuera de su alcance conservaron el estado no aplicable. |
| RAG y varias KB | Se confirmó un vínculo con configuración observada y se rechazó uno sugerido. Una evaluación mixta conservó los dos casos, el vínculo respaldado por evidencia y las decisiones en Historial. |
| Permiso denegado e inventario vacío | El descubrimiento parcial mostró la operación y `AccessDeniedException`. Una consulta completa sin bases mostró un listado vacío. En ambos casos sin bases seleccionables, la opción de resolver quedó desactivada. |
| Resultados parciales | El backend conservó la fuente observada al fallar una página posterior. El diagnóstico parcial se abrió en el visor y se guardó en MongoDB. |
| Credenciales vencidas | Al vencer la sesión en la etapa de identidad, la ejecución terminó con error y ofreció verificar la conexión. El historial de esa cuenta siguió vacío. |
| Activos aislados y región desconocida | Se abrió la ficha de una KB aislada. Un bucket con ambas lecturas de ubicación denegadas conservó `region: null` y se abrió en **Sin región identificada**. |
| Cambio de cuenta e historial | Tras reiniciar FastAPI se recuperaron ambos diagnósticos y sus decisiones de revisión. La reapertura solo hizo lecturas locales y la exportación coincidió con el reporte archivado. |

Se incorporaron señales de estado y consultas fallidas en el asistente, y un acceso directo a Conexiones cuando vence la sesión. Se verificaron el mapa y las fichas a 1440 × 1030. Con el panel lateral abierto, los nodos del extremo derecho se pueden alcanzar desplazando el mapa o plegando el panel.

### I5 — Recomendaciones fundamentadas

- Pasaron 122 pruebas Python con proveedores AWS simulados y bases MongoDB aisladas. Se comprobó el consentimiento, la falta de candidatos, el rechazo de respuestas inválidas, el acceso denegado, la separación por cuenta y región, y la deduplicación de solicitudes concurrentes.
- Chrome verificó la generación explícita y la navegación de la recomendación a sus unidades, evidencia E6 y prácticas de AWS. Tras reiniciar con Bedrock deshabilitado, recuperó el resultado guardado sin invocar el modelo. La respuesta del reporte E6 permaneció idéntica byte por byte.
- Por decisión del responsable, el cierre local omite la activación y la prueba real de Bedrock. Las recomendaciones quedan desactivadas.

### Revisión del responsable

1. Importa `real-saneado.json` y verifica el resumen de 18 mediciones con distribución 12, 5, 1 y 0. Abre **Metadatos de documentos** y revisa el universo de cero PDF. Usa **Evidencia técnica y limitaciones** de una ficha para consultar indicadores y motivos.
2. En **Explorador**, abre la ficha de la Knowledge Base desde el mapa. Revisa **Identidad y acceso** y luego **Soberanía digital** y **Sin región identificada**.
3. Importa `simulado-existente.json` y `simulado-no-aplica.json`. Comprueba la selección de cuentas y vuelve al reporte real saneado desde **Historial**. Las fotografías importadas viven durante la sesión del navegador.

### Prueba integral con AWS real

1. Abre [Data Lens local](http://127.0.0.1:8830/) y reabre tu diagnóstico anterior en **Historial**. Para un escaneo nuevo, verifica en **Conexiones** un perfil de lectura o tus credenciales temporales vigentes. Usa la región donde están las Knowledge Bases.
2. En **Nuevo diagnóstico**, pon un nombre identificable y ejecuta **Descubrir**. Revisa el estado del descubrimiento. Si el listado de Knowledge Bases queda indisponible, consulta **Consultas con errores** y conserva el código y la operación para el diagnóstico de permisos.
3. Elige una Knowledge Base independiente y resuelve la topología. Si dispones de un agente RAG vinculado a una base, prueba un diagnóstico separado con ese vínculo. Abre **Detalles del vínculo** y revisa las consultas antes de confirmar. Si aparecen dos bases distintas, prueba una selección de ambas y comprueba la fila de cada base en la topología.
4. Inicia el diagnóstico y espera el estado terminal. Abre el resultado completo o parcial. Comprueba el resumen de los cinco pilares, las 18 mediciones y las razones de las unidades parciales o sin medir. Desde **Explorador**, abre la ficha de un activo y revisa las relaciones y la localización en **Soberanía digital**. Si hay activos sin región comprobada, ábrelos desde **Sin región identificada**.
5. Abre el resultado desde **Historial**, comprueba la cuenta, el nombre y las decisiones guardadas. Exporta el JSON si quieres comparar la fotografía antes y después de recargar. Si tienes otra cuenta autorizada, cambia el selector de cuenta y vuelve a la anterior para comprobar su historial independiente.

Usa credenciales vigentes para el recorrido real. Los casos de expiración, denegación, paginación parcial e inventario vacío se reproducen con los proveedores sintéticos de la suite.


## Conectar un perfil AWS del equipo

Ejecuta [el arranque conectado con MongoDB](../README.md#abrir-data-lens-en-el-navegador)
y abre **Conexiones → Agregar conexión → Perfil AWS local**. El lanzador
`serve_local.sh` habilita el selector y escucha en loopback. Un arranque
directo de la API con la configuración predeterminada deja deshabilitadas
la detección y la selección de perfiles. Las rutas de perfil requieren
también que el cliente sea de loopback. Conserva el lanzador como servicio
local si usas la configuración AWS de tu equipo.

1. Selecciona el perfil `default` o un perfil nombrado, elige la región de
   la KB y pulsa **Verificar y registrar conexión**. La lista de perfiles
   proviene de la configuración que conoce el SDK y su consulta es local.
2. Confirma la cuenta y el estado de identidad verificada. Para un perfil de
   IAM Identity Center con sesión vencida, usa `aws sso login --profile NOMBRE`
   en tu terminal y verifica de nuevo el mismo perfil. Si el perfil usa
   credenciales temporales, renúevalas mediante su proveedor de origen.
3. Abre **Nuevo diagnóstico** desde esa conexión. Ejecuta el descubrimiento,
   selecciona KB o vínculos confirmados, resuelve la topología y ejecuta el
   escaneo. Puedes dejar apagadas las recomendaciones. La cuenta, región y
   partición se vuelven a verificar antes de las lecturas AWS.
4. Revisa las 18 mediciones. El diagnóstico persistido aparece en **Historial**
   dentro de la cuenta verificada.

La cadena de Boto3 resuelve el perfil explícito y sus proveedores
configurados, incluidos SSO y roles asumidos. Si falla, se informa la causa
sin elegir automáticamente otro perfil ni recurrir a credenciales de la
máquina. Los nombres de perfil y las credenciales se separan de los
metadatos persistidos. El formulario **Credenciales temporales** mantiene
el flujo de tres campos y sus claves se usan en memoria del backend.
[Boto3 y credenciales](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html) ·
[Inicio de sesión de IAM Identity Center](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sso.html)

## Exportar y volver a abrir una copia saneada

1. Abre **Historial**, elige el diagnóstico y pulsa **Exportar JSON saneado**.
   El archivo se descarga con el sufijo `-saneado.json`.
2. Abre el archivo descargado desde **Importar E6**. Verifica la versión,
   los cinco pilares, las mediciones y las asociaciones entre activos.
3. Usa **Exportar JSON original** para una copia completa de la fotografía
   E6. Ese archivo conserva las referencias identificables y requiere
   almacenamiento privado.

La exportación saneada proyecta el JSON con Python en el backend local.
Los alias se asignan por reporte. La huella que identifica el archivo se
calcula sobre la proyección ya saneada. Los hechos cuantitativos, estados,
versiones, regiones, tipos, relaciones y referencias preservan el contrato
de importación. La copia conserva códigos de error conocidos y
limitaciones del catálogo reconocidas. Los parámetros de consulta, texto
libre, valores de etiquetas, nombres privados y campos fuera del conjunto
conocido se omiten o se sustituyen. Revisa las limitaciones del archivo
antes de compartirlo. El original de MongoDB queda disponible en
**Historial**. La reexportación de una fotografía importada acepta hasta
16 MiB. El saneamiento de una fotografía archivada ocurre directamente en
el backend sobre la lectura de GridFS.

## Validación de E6 v1.1

Desde la raíz del prototipo, prepara el entorno Python y la configuración
local siguiendo el [README](../README.md#abrir-data-lens-en-el-navegador).
Después ejecuta las comprobaciones locales.

```bash
.venv/bin/python -m unittest discover -s tests -v
cd frontend-v4
npm ci
npm test
npm run build
npm run build -- --mode visual --outDir dist/visual
```

`dist` contiene la aplicación conectada que sirve FastAPI. `dist/visual`
contiene el laboratorio visual local y conserva la compilación conectada de
la misma ejecución. Para revisar el laboratorio durante el desarrollo,
ejecuta `npm run dev -- --mode visual` desde `frontend-v4`.

### Protocolo en una cuenta AWS autorizada

1. Usa el [flujo integral](#prueba-integral-con-aws-real) con un perfil de
   solo lectura sobre una cuenta de prueba y una KB ya sincronizada. Selecciona,
   si están disponibles, una KB customer-managed y una Managed KB, con una
   fuente S3 multiformato cada una, y una KB con dos orígenes.
2. Deja el enriquecimiento de recomendaciones desactivado. Usa primero el
   escaneo base sobre recursos existentes. Añade las lecturas opcionales de
   HeadObject y Macie únicamente con autorización previa y cuando Macie
   ya esté habilitado en esa cuenta. Esta prueba usa el estado de ingesta
   existente y consulta metadatos.
3. Confronta el inventario S3 con el `GetDataSource` observado. Registra
   formato, modalidad, límites, prefijos, existencia del sidecar y estado
   documental de Bedrock para casos representativos. Usa un inventario de
   referencia custodiado por el operador. Incluye prefijos vacíos y formatos
   fuera de alcance si ya están disponibles. Los errores se pueden comprobar
   con un perfil de lectura restringido ya autorizado.
4. Exporta el resultado a un destino privado. Compara las unidades de
   VIS-02-M01, VIS-02-M02, VIS-04-M01, CAL-02, CAL-04 y CUM-01 con el JSON
   y HTML. Conserva la versión, operación, código de error, conteos y
   denominadores. Para difundir la evidencia usa una copia saneada.
5. Reabre el historial tras reiniciar el servidor y confirma la igualdad del
   reporte exportado. Importa un E6 v1.0 PDF y uno v1.1 multiformato en la
   misma sesión para verificar etiquetas, estados y alcance por reporte.

Registra para cada paso fecha, región, modalidad, operaciones observadas,
resultado esperado, resultado obtenido y desviaciones. El protocolo queda
pendiente de ejecución en AWS para E6 v1.1.

#### Saneamiento E6 2.0

Los dos endpoints de exportación validan el contrato E6 1.0 o 1.1 antes y después
de proyectar la fotografía. Las operaciones públicas se muestran con el nombre
del modelo local de Botocore. El catálogo IAM empaquetado autoriza acciones
exactas, patrones que coinciden con acciones conocidas y claves de condición
documentadas. El catálogo de Bedrock conserva los IDs públicos de modelos base
y sus ARN de fundación sin cuenta. Los modelos personalizados y perfiles
privados usan referencias ficticias.

La extensión opcional `sanitization` indica la versión, las intervenciones por
categoría y las omisiones por ruta JSON. Una ruta de omisión que apunta a un
objeto o diccionario puede representar claves protegidas o desconocidas dentro
de ese contenedor. Los nulos existentes conservan su significado en el contexto
de los estados de medición. Los alias se asignan de forma coherente dentro del
reporte. Las sentencias IAM se identifican por entidad, política y referencia de
sentencia. El nombre del archivo deriva del contenido ya proyectado.

Las comprobaciones de privacidad e integridad bloquean la descarga con HTTP 422
si fallan. El mensaje usa un motivo fijo y la fotografía de Historial queda
intacta. El material de entrada de una consulta se omite. `NOT_AUTHORIZED`
conserva el motivo del motor en las observaciones opcionales. `access_denied`
identifica una denegación registrada en la evidencia de consulta.

Los catálogos se construyeron con la referencia programática de IAM y el
listado de modelos base y embeddings de Bedrock. El tiempo de ejecución usa
estos archivos locales y el SDK instalado. La cobertura de nuevas acciones,
claves, modelos y regiones depende de actualizar esas fuentes.
[Referencia IAM](https://docs.aws.amazon.com/service-authorization/latest/reference/service-reference.html) ·
[Operadores IAM](https://docs.aws.amazon.com/IAM/latest/UserGuide/reference_policies_elements_condition_operators.html) ·
[Modelos de Bedrock](https://docs.aws.amazon.com/bedrock/latest/userguide/model-cards.html) ·
[Embeddings de Knowledge Bases](https://docs.aws.amazon.com/bedrock/latest/userguide/knowledge-base-supported.html)

#### Saneamiento E6 2.1

La exportación conserva los identificadores del catálogo en enlaces internos
y valida que cada unidad referenciada pertenezca a la medición indicada. Si
una selección parcial excluye CAL-07 o CAL-02, los enlaces opcionales del
colector a esos destinos se registran como fuera de alcance. Una referencia
a una medición inválida o a una unidad ajena bloquea la exportación.

La ficha de metadatos conserva la clave técnica `description` y protege su
contenido. `location_basis` conserva únicamente etiquetas exactas del
colector de residencia. El vocabulario IAM admite las dos claves públicas
de contexto KMS verificadas para el gateway y el motor de políticas de
AgentCore. Los valores sensibles de condiciones conservan su protección.
[Contexto KMS del gateway](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/gateway-encryption.html) ·
[Contexto KMS del motor de políticas](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/policy-encryption.html)
