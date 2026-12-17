# Entrega académica y reproducibilidad

Commit técnico de referencia: `2c14bf74cab1886ef42ac9bbbf7cfaad8d30250b`, rama `feature/deployment-aws`. [Despliegue histórico exitoso](https://github.com/Monsalves/data-lens-prototipo/actions/runs/49968889973).

El repositorio académico conserva una copia curada del código, pruebas, fixtures, configuración de ejemplo, políticas IAM, scripts y manuales. Se excluyen instrucciones internas de agentes, GitHub Pages, exportaciones históricas y documentos de trabajo no necesarios. Se conservan las skills aprobadas y sus atribuciones porque forman parte de una dependencia del recomendador. No se copia el historial Git del origen.

## Reorganización estructural

La revisión académica reorganizada reproduce los archivos técnicos seleccionados de `bbff4e45bdb3b58e5fdd8cd818f107dd11722266`, rama `refactor/backend-architecture`, sin cambiar la lógica del prototipo. Se conserva la selección académica, sus manuales y la etiqueta anterior `v1.0.0-academic`. Las pruebas del backend y frontend y la compilación local se validaron en la rama técnica; la construcción de imágenes Docker de esta revisión no ha sido comprobada aquí.

## Reproducción

Consultar el [README](../README.md), el [manual de usuario](MANUAL-USUARIO.md), la [configuración AWS](../deploy/CONFIGURACION.md) y el [manual de despliegue](../deploy/README.md). El fixture sintético permite inspeccionar resultados sin cuenta AWS. Para ejecución real se requieren recursos y permisos propios y autorizados.

Las pruebas de esta copia deben ejecutarse en el entorno indicado por el README. La ejecución histórica de despliegue no constituye evidencia de una segunda ejecución en la copia académica. No se requiere una segunda instancia EC2 para revisar el código.
