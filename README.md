# Data Lens — versión académica UFRO 2026

Prototipo para el diagnóstico técnico de la capa de datos en soluciones RAG sobre AWS. Descubre recursos, mide 18 grupos de indicadores, conserva diagnósticos y permite generar recomendaciones fundamentadas mediante Amazon Bedrock, Strands y AWS Documentation MCP.

Esta copia independiente se basa en la revisión `2c14bf74cab1886ef42ac9bbbf7cfaad8d30250b` de `feature/deployment-aws` del repositorio técnico original. Se excluye material histórico que no resulta necesario para ejecutar y verificar el prototipo. No contiene infraestructura de producción ni secretos configurados en GitHub.

## Instalación local

Requisitos: Linux, Python 3.14, Node.js 22, MongoDB 7.0 (local o accesible) y `uvx` en el PATH.

```bash
python3.14 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
npm --prefix frontend-v4 ci
npm --prefix frontend-v4 run build
bash serve_local.sh
```

Abrir http://127.0.0.1:8830/. Si se usa un MongoDB existente, configurar `DATA_LENS_MONGO_URI`. No versionar credenciales ni configuraciones locales.

## Uso y verificación

- [Manual de usuario](docs/MANUAL-USUARIO.md)
- [Entrega académica y reproducibilidad](docs/ENTREGA-UFRO.md)
- [Política de diagnóstico IAM](docs/iam-v0.3-r1/DataLensReadOnlyPolicy-v0.3-r1.json)
- [Configuración de inferencia Bedrock](docs/configuracion-bedrock-inferencia.md)

```bash
cp -n config.example.yaml config.yaml
.venv/bin/python -m unittest discover -s tests -v
npm --prefix frontend-v4 test
npm --prefix frontend-v4 run build
```

Para incluir pruebas de persistencia que lo requieran, definir `DATALENS_TEST_MONGO_URI` con una base de pruebas separada. Las omisiones de pruebas deben distinguirse de las pruebas aprobadas. No es necesario disponer de una cuenta AWS para recorrer el fixture sintético ni para las pruebas con dobles.

## Despliegue en AWS

- [Configuración inicial: EC2, Cognito, IAM, SSH y GitHub Actions](deploy/CONFIGURACION.md)
- [Arquitectura, despliegue, operación y rollback](deploy/README.md)

El despliegue es opcional para revisar el código. No activar los workflows automáticos ni usar infraestructura de clientes sin autorización. La versión académica no comparte los secretos ni la EC2 del repositorio original.
