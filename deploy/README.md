# Despliegue de Data Lens en una instancia Linux

Despliegue monolítico: una instancia Linux creada **a mano** (pensada para una t3.small de
2 GB de RAM y 20 GB de disco) ejecuta Nginx, FastAPI y MongoDB con Docker Compose. GitHub
Actions prueba el código, **compila las imágenes Docker**, transfiere el commit exacto y las
imágenes por SSH/SCP y ordena el despliegue. La instancia no compila: carga las imágenes con
`docker load`. El pipeline **no crea ni modifica recursos AWS** y no
usa credenciales AWS (ni CloudFormation, S3, CloudFront, SSM u OIDC).

La configuración de GitHub, SSH, AWS, Cognito e IAM está en
[CONFIGURACION.md](CONFIGURACION.md). Este documento describe cómo funciona.

## Arquitectura

```
Internet ──443──▶ Nginx ──/api/*──▶ FastAPI (uvicorn, 1 proceso) ──▶ MongoDB (--auth, red interna)
          ──80───▶ (desafío ACME y redirección a HTTPS)      │
                   └─ sirve el frontend React                └─▶ Bedrock (rol IAM de la instancia, IMDSv2)
                                                             └─▶ JWKS de Cognito (verificación de JWT)
```

- **Acceso por IPv4 pública.** El navegador usa `https://<IPv4>/`. El backend exige que el
  `Host` sea esa IPv4 y que el `Origin` (si viene) sea `https://<IPv4>`
  (`backend/security/integration_security.py` acepta DNS o IPv4 canónica pública). Las demás validaciones no
  cambian: JWT de Cognito (RS256, emisor, `client_id`, grupo), CSP, límites de cuerpo, MCP e
  inferencia Bedrock con el rol de la instancia.
- **HTTPS con Let's Encrypt para la IP.** Certbot (imagen oficial, plugin webroot) pide un
  certificado del perfil `shortlived` (6 días, el único que Let's Encrypt emite para IP) con
  desafío HTTP-01 por el puerto 80. Un temporizador de systemd lo renueva y lo comprueba
  también al arrancar la instancia.
- **MongoDB** autenticado, sin puerto publicado, en una red Docker interna. Sus datos viven
  en `/opt/data-lens/data/mongo` (bind mount, puede ser un volumen EBS dedicado). Las
  contraseñas se generan una vez en la instancia y no salen de ella.
- **Modos local y visual intactos.** `serve_local.sh` y la compilación `--mode visual` no usan
  nada de esta carpeta. Los motores de diagnóstico y recomendaciones no se modificaron.

## Archivos

| Ruta | Función |
| --- | --- |
| `.github/workflows/deploy-linux.yml` | Pruebas, paquete del commit exacto, SCP y ejecución remota. |
| `docker-compose.yml` | `mongo`, `backend` y `nginx`; imágenes etiquetadas por commit (`data-lens-backend:<sha12>`), sin `build:` y con `pull_policy: never`. Caché de MongoDB acotada a 0,25 GB. |
| `deploy/build_images.sh` | En el runner: compila las dos imágenes (con los valores públicos de Cognito) y las guarda en `images.tar.gz`. |
| `deploy/backend.Dockerfile` | Imagen del backend (Python 3.14, un solo proceso Uvicorn, `uvx` para el MCP de documentación AWS). |
| `deploy/frontend.Dockerfile` | Compila `frontend-v4` y produce la imagen Nginx (`--target web`). |
| `deploy/nginx/` | Plantillas de Nginx (HTTPS, ACME, SPA, proxy `/api/`, CSP) y validación de variables. |
| `deploy/mongo/init-app-user.js` | Crea el usuario de aplicación con rol `readWrite` solo sobre `data_lens`. |
| `deploy/settings.list` | Lista única de ajustes (nombre, obligatoriedad, formato, valor por defecto). La leen `render_env.py` y `lib.sh`. |
| `deploy/render_env.py` | En el runner: valida las variables de GitHub y genera `deploy.env`. |
| `deploy/remote/stage.sh` | Entrada en la instancia: bloqueo, sumas SHA-256 del código y de las imágenes, extracción y traspaso a `apply.sh`. |
| `deploy/remote/apply.sh` | Orquesta primera ejecución o actualización, verificación, rollback y limpieza. |
| `deploy/remote/bootstrap.sh` | Instala Docker/Compose (sin buildx) y prepara swap, directorios, persistencia y systemd (solo en instancias nuevas). |
| `deploy/remote/swap.sh` | 2 GiB de swap persistente e idempotente (`/swapfile`, `/etc/fstab`, `vm.swappiness=10`). |
| `deploy/remote/certs.sh` | Emisión, instalación y renovación del certificado; recarga Nginx. |
| `deploy/remote/verify.sh` | Comprobaciones previas a dar por buena una versión. |
| `deploy/remote/rollback.sh` | Vuelve manualmente a la versión anterior conservada. |
| `deploy/systemd/` | Servicio y temporizador de certificados (arranque y cada 6 horas). |
| `deploy/config.example.env` | Ejemplo de ajustes, sin secretos. |

## Cuándo se ejecuta

Todo está desactivado por defecto. Las variables son del **repositorio**:

| Disparador | Condición |
| --- | --- |
| Push a `feature/deployment-aws` | `DATA_LENS_TEST_DEPLOY=true` |
| Push a `main` | `DATA_LENS_AUTO_DEPLOY=true` |
| Manual (`workflow_dispatch`) | Desde `feature/deployment-aws` o `main`; GitHub solo lo ofrece si el archivo está en `main`. |

Cada variable afecta solo a su rama. Más detalle en [CONFIGURACION.md](CONFIGURACION.md#6-primera-puesta-en-marcha).

## Qué hace cada ejecución

1. **Pruebas** (`test`): suite completa de Python (`unittest`) y, en el frontend, `npm test` y
   `npm run build`.
2. **Paquete** (`deploy`): los ajustes se validan con `deploy/render_env.py`; `git archive`
   del commit exacto (`github.sha`); `deploy/build_images.sh` compila `data-lens-backend` y
   `data-lens-nginx` y las empaqueta en `images.tar.gz`; SHA-256 de ambos paquetes. Todo
   ocurre antes de abrir ninguna conexión con la instancia.
3. **SSH con servidor verificado**: clave dedicada, `StrictHostKeyChecking yes` y la clave
   pública del servidor fijada de antemano (`DEPLOY_SSH_HOST_KEY`). No hay confianza en el
   primer uso: si la clave no coincide, el pipeline se detiene.
4. **SCP** de `release.tar.gz`, `images.tar.gz`, `release.sha256` y `deploy.env` a
   `~/data-lens-incoming/<sha>/`.
5. **`stage.sh` por SSH** (`sudo -n /bin/bash -s -- <sha> < stage.sh`): toma el bloqueo
   `/opt/data-lens/.deploy.lock` (espera hasta 30 min si hay otro despliegue), verifica la
   sumas, mueve el paquete de imágenes sin copiarlo (el disco es pequeño), extrae el código
   en `/opt/data-lens/releases/<sha>` y ejecuta **el `apply.sh` de esa versión**.
6. **`apply.sh`**:
   - valida los ajustes (`settings.list`);
   - **detecta si la instancia está inicializada** (`state/initialized` con la versión del
     bootstrap y Docker Compose disponible). Si no lo está, ejecuta `bootstrap.sh`;
   - conserva secretos, certificados y datos; regenera `config/compose.env` con los ajustes
     recibidos;
   - retira las imágenes que no son ni la activa ni la anterior, comprueba el espacio libre,
     carga las de la versión nueva con `gzip -dc | docker load` (y borra el paquete) y
     comprueba que existan y que su arquitectura sea la de la instancia, mientras la anterior
     sigue sirviendo;
   - cambia los contenedores (`up --wait`), asegura el certificado y ejecuta `verify.sh`;
   - **solo si la verificación pasa** mueve los enlaces `current` y `previous` y limpia.

### Primera ejecución frente a ejecuciones posteriores

| | Primera ejecución | Posteriores |
| --- | --- | --- |
| Dependencias | Instala Docker Engine, Compose v2, `openssl`, `curl`… si faltan | No instala nada |
| Swap | Crea 2 GiB persistentes | Reutiliza |
| Directorios y persistencia | Crea `/opt/data-lens/*` con permisos restringidos | Reutiliza |
| Secretos de MongoDB | Genera `config/secrets.env` (0600) | Reutiliza; nunca se rotan solos |
| Certificado | Provisional autofirmado → Let's Encrypt real | Reutiliza; renueva el temporizador |
| MongoDB | Se crea y se inicializa el usuario de aplicación | No se recrea ni se reinicia (rutas y configuración estables) |
| systemd | Instala y activa servicio y temporizador | Reutiliza |

### Verificación (`verify.sh`)

Hasta `DL_VERIFY_TIMEOUT` (180 s por defecto) reintenta: contenedores `mongo`, `backend` y
`nginx` sanos y con la imagen de la versión; `https://<IPv4>/` con certificado de confianza
(se conecta a la propia máquina conservando IP y validación TLS); frontend con `id="root"` y
CSP; `GET /api/v1/scans` sin sesión devuelve `401 AuthenticationRequired`; un `Origin` ajeno
devuelve `403`; un `Host` ajeno no se atiende; `http://` redirige a `https://<IPv4>/`. Con
certificado de staging no se valida la cadena (solo para ensayos).

### Rollback automático y manual

- Si la carga de imágenes falla (paquete dañado, sin espacio, arquitectura distinta), el
  servicio en marcha **no se toca**.
- Si falla al arrancar o verificar, `apply.sh` vuelve a las imágenes anteriores (ya
  cargadas), las verifica, libera las imágenes y el directorio de la versión fallida y
  termina con error para que el pipeline quede en rojo. Con una
  primera ejecución fallida no hay a qué volver y se deja el estado para diagnóstico.
- Manual: `sudo /opt/data-lens/current/deploy/remote/rollback.sh` intercambia `current` y
  `previous`; repetirlo restaura la versión nueva. Solo cambia backend y Nginx. **No toca los
  datos de MongoDB**: si la versión nueva modificó el formato de los datos, la anterior podría
  no leerlos.

### Limpieza controlada

Solo después de confirmar la versión nueva se eliminan: directorios de `releases/` salvo
`current` y `previous`; imágenes `data-lens-backend|nginx:<sha12>` de otras versiones;
contenedores detenidos del proyecto `data-lens`; imágenes huérfanas; paquetes de imágenes y
ajustes recibidos que quedaron de ejecuciones interrumpidas (más de un día) y paquetes en el
directorio personal con más de 2 días. No hay caché de compilación que limpiar: la instancia no
compila. Los scripts **nunca** ejecutan
`docker volume`, `docker system prune`, `compose down` ni borran `data/`, `letsencrypt/` o
`tls/`. La limpieza no hace fallar un despliegue ya confirmado.

### Un despliegue a la vez

Tres capas: `concurrency` del workflow (los despliegues se encolan y no se cancelan),
`flock` en `/opt/data-lens/.deploy.lock` dentro de la instancia (también protege frente a una
ejecución manual del rollback) y una cerradura propia para las operaciones de certificados.

## Disposición en la instancia

```
/opt/data-lens/
├── current -> releases/<sha>        # versión activa verificada
├── previous -> releases/<sha>       # versión anterior (rollback)
├── releases/<sha>/                  # commit extraído (solo current y previous)
├── config/    compose.env  secrets.env  mongo-init/     # 0700, solo root
├── data/mongo/                      # datos de MongoDB (punto de montaje opcional)
├── tls/       fullchain.pem  privkey.pem                  # lo que lee Nginx
├── letsencrypt/                     # cuenta y linajes de Certbot
├── acme-webroot/                    # desafíos HTTP-01
├── log/letsencrypt/
└── state/     initialized  history.log
```

## Certificados para IPv4

- Let's Encrypt emite certificados de IP solo con el perfil `shortlived` y validación
  HTTP-01 o TLS-ALPN-01; no hay DNS-01 para IP. Certbot ≥ 5.4 con `--ip-address` y `--webroot`
  ([anuncio de Let's Encrypt](https://letsencrypt.org/2026/03/11/shorter-certs-certbot.html)).
- El certificado está ligado a la IP: si la instancia la pierde (sin Elastic IP, tras un
  stop/start), el certificado deja de valer y hay que desplegar con la IP nueva.
- Certbot renueva cuando queda la mitad de la vida del certificado (para vidas de menos de
  10 días); `certs.sh check` se ejecuta cada 6 horas con retraso aleatorio y al arrancar. Si
  hay un despliegue en curso se omite, porque el despliegue ya asegura el certificado.
- `DATA_LENS_LETSENCRYPT_STAGING=true` emite un certificado de prueba (no confiable) sin
  gastar cupos. Al cambiarlo a `false`, el siguiente despliegue reemplaza el linaje.
- El puerto 80 debe ser alcanzable desde Internet: Let's Encrypt valida desde varios puntos
  y no hay lista de IP origen que permitir.

## Operación

```bash
sudo docker compose -p data-lens ps                                  # estado
sudo docker logs --tail 100 $(sudo docker ps -q -f label=com.docker.compose.service=backend)
sudo cat /opt/data-lens/state/history.log                            # historial de despliegues
sudo /opt/data-lens/current/deploy/remote/certs.sh status            # certificado instalado
sudo systemctl list-timers data-lens-certs.timer                     # próxima renovación
sudo /opt/data-lens/current/deploy/remote/rollback.sh                # volver a la versión anterior
```

**Copias de seguridad.** El pipeline no las hace. Programa instantáneas del volumen EBS que
contiene `/opt/data-lens/data`, o un `mongodump` periódico. Los datos que se conservan en
cada despliegue no sustituyen una copia.

## Pruebas del despliegue

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_deployment.py' -v
.venv/bin/python -m unittest discover -s tests -p 'test_production_api.py' -v
```

`tests/test_deployment.py` ejecuta los scripts reales en un directorio temporal con `docker`,
`curl` y las herramientas de swap simulados (`tests/deploy_fakes/`): primera ejecución,
actualización, carga de imágenes y sus fallos, rollback, limpieza, bloqueo concurrente,
swap idempotente, `build_images.sh` y validación de ajustes. El `docker` simulado falla si
algo intenta compilar en la instancia. No sustituye la primera
ejecución en una instancia real (paquetes de la distribución, demonio Docker, Let's Encrypt).
Para revisar los scripts y el workflow: `shellcheck deploy/remote/*.sh` y `actionlint`.

## Cambios en el bootstrap

`bootstrap.sh` solo corre en instancias nuevas o cuando cambia `DL_BOOTSTRAP_VERSION`
(`deploy/remote/lib.sh`). Si modificas ese script o los archivos de `deploy/systemd/`, sube
ese número para que las instancias existentes lo repitan en el siguiente despliegue.
