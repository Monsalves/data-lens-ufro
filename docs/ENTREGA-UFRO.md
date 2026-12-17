# Data Lens — entrega académica UFRO 2026

## Procedencia de la versión

- Repositorio técnico de origen: `Monsalves/data-lens-prototipo`.
- Rama utilizada para el despliegue: `feature/deployment-aws`.
- Commit de referencia: `2c14bf74cab1886ef42ac9bbbf7cfaad8d30250b`.
- [Ejecución de despliegue exitosa](https://github.com/Monsalves/data-lens-prototipo/actions/runs/49968889973) (17/12/2026 UTC).

Este repositorio privado se destina a conservar una copia independiente de esa revisión para la comisión evaluadora. No es un entorno adicional de producción ni comparte automáticamente los secretos del repositorio original. La documentación de despliegue ya se incorporó; la transferencia del código y las pruebas debe completarse y comprobarse antes de declarar congelada la entrega.

## Documentación

- [Manual de despliegue y operación](../deploy/README.md).
- [Configuración de EC2, Cognito, IAM y GitHub Actions](../deploy/CONFIGURACION.md).
- Una vez importado el snapshot, consultar el README principal para instalación local y las pruebas.

## Reproducción y verificación

La arquitectura desplegada usa una instancia EC2 con Docker Compose: Nginx sirve la aplicación React y actúa como proxy del backend FastAPI; MongoDB permanece en la instancia. Cognito proporciona autenticación, y el perfil IAM de la instancia autoriza la inferencia Bedrock según su política. El diagnóstico de las cuentas evaluadas se realiza con las autorizaciones de solo lectura correspondientes.

Tras importar el código, instalar las dependencias siguiendo el README y ejecutar, desde la raíz:

```bash
cp -n config.example.yaml config.yaml
python -m unittest discover -s tests
npm --prefix frontend-v4 ci
npm --prefix frontend-v4 test
npm --prefix frontend-v4 run build
```

Los comandos deben ejecutarse en un entorno compatible con las versiones de Python y Node especificadas por el pipeline. Registrar las salidas reales, sin presentar la ejecución histórica como una prueba repetida en este repositorio.

El despliegue es opcional para la revisión del código y las pruebas. Para reproducirlo, seguir los dos manuales en orden, utilizando una cuenta AWS autorizada, recursos propios y credenciales independientes. El workflow de despliegue automático debe permanecer desactivado salvo decisión expresa. No copiar secretos, variables de producción, claves SSH, archivos de configuración locales, bases MongoDB ni datos de clientes.

## Criterio de cierre

- [ ] Transferir el árbol de archivos del commit indicado, sin historial de desarrollo.
- [ ] Revisar archivos, evidencias y configuraciones para descartar secretos o datos no autorizados.
- [ ] Comprobar la integridad del snapshot y documentar cualquier exclusión.
- [ ] Ejecutar las pruebas y el build en la copia académica.
- [ ] Etiquetar la revisión académica definitiva.
- [ ] Autorizar el acceso de lectura a la comisión y referenciar el repositorio en el informe.

La entrega no requiere mantener encendida una segunda instancia EC2.
