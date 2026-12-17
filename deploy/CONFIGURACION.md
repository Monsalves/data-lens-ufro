# Configuración del despliegue: GitHub, SSH, AWS, Cognito e IAM

Todo lo de AWS se crea **a mano**; el pipeline no lo crea ni lo modifica. Cómo funciona el
despliegue: [README.md](README.md).

## 1. Instancia EC2 (manual)

| Requisito | Detalle |
| --- | --- |
| Sistema | Ubuntu 22.04/24.04, Debian 12 o Amazon Linux 2023. En otra distribución, instala antes Docker Engine y el plugin Compose v2; el bootstrap omite lo que ya existe. |
| Tamaño | Diseñado para **t3.small (2 vCPU, 2 GB de RAM)** y un EBS gp3 de **20 GB**. La instancia **no compila nada**: recibe las imágenes ya construidas por GitHub Actions. El bootstrap exige 5 GiB libres y avisa si la RAM es menor de 1,5 GB. La arquitectura debe ser x86_64 (t3); para otra (p. ej. Graviton) el runner debe compilar con `DL_IMAGE_PLATFORM=linux/arm64`. |
| Swap | El bootstrap crea **2 GiB de swap** en `/swapfile`, persistente en `/etc/fstab` y con `vm.swappiness=10`. No hay que configurarlo; repetir el bootstrap no lo duplica ni lo recrea. Si ya hay 2 GiB de swap activo (otro dispositivo), lo respeta. |
| Datos | Con solo 20 GB, los datos de MongoDB comparten el volumen raíz con el sistema, Docker y el swap (ver el presupuesto de disco más abajo). Si esperas crecimiento, monta un volumen EBS cifrado en `/opt/data-lens/data` **antes** del primer despliegue y define `DATA_LENS_REQUIRE_DATA_MOUNT=true` para que el pipeline falle si no está montado. |
| IP pública | Una **Elastic IP**. El certificado de Let's Encrypt queda ligado a la IP y vale 6 días; si la IP cambia, hay que desplegar con la nueva. |
| Metadatos | IMDSv2 obligatorio (`HttpTokens=required`) y **`HttpPutResponseHopLimit=2`**. Con el valor por defecto (1) los contenedores no alcanzan las credenciales del rol y Bedrock falla. |
| Rol | Perfil de instancia con el rol de la sección 4. |
| Salida a Internet | HTTPS saliente hacia Bedrock, Cognito (JWKS), Docker Hub (solo `mongo:7.0` y `certbot/certbot`, públicas; las imágenes de la aplicación no se descargan), Let's Encrypt, `download.docker.com` y los repositorios del sistema (en el bootstrap) y PyPI (el MCP de documentación AWS se instala con `uvx`). No se usa ningún registro de contenedores propio. |

### Memoria y disco con 2 GB y 20 GB

- **Sin compilación en la instancia.** `docker build` y `npm ci` (que necesitan más de 2 GB) corren en el runner de GitHub. La instancia solo ejecuta `docker load` y `docker compose up`.
- **MongoDB** limita su caché de WiredTiger a 0,25 GB (`--wiredTigerCacheSizeGB 0.25` en `docker-compose.yml`). La concurrencia de recomendaciones no cambia (`DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS`, 2 por defecto). Si ves procesos terminados por falta de memoria (`dmesg | grep -i oom`), baja esa variable a `1` antes de pensar en una instancia mayor.
- **Presupuesto de disco** (estimaciones, no mediciones; el registro del workflow imprime el tamaño real de cada imagen):

| Concepto | Orden de magnitud |
| --- | --- |
| Ubuntu 24.04 y Docker Engine | 4-5 GB |
| Swap | 2 GB |
| `mongo:7.0`, `certbot` y las capas base | ~1 GB |
| Backend y Nginx, **dos versiones** (activa + anterior) | ~1-3 GB según el tamaño real de la imagen del backend |
| Pico durante una actualización (versión nueva cargándose + paquete recibido) | +1-3 GB, liberado al terminar |
| Datos de MongoDB | el resto |

  Antes de cargar, `apply.sh` exige libres tres veces el tamaño del paquete más 1 GiB, y retira las imágenes que no sean la activa ni la anterior. Vigila con `df -h /` y `docker system df`.

### Grupo de seguridad

| Puerto | Origen | Motivo |
| --- | --- | --- |
| 443/tcp | `0.0.0.0/0` | Aplicación. |
| 80/tcp | `0.0.0.0/0` | Desafío HTTP-01 de Let's Encrypt (valida desde varios puntos; no hay lista de IP que permitir) y redirección a HTTPS. |
| 22/tcp | Solo el origen del pipeline (sección 3) | SSH de despliegue. |
| 8000, 27017 | Nunca | El backend y MongoDB no publican puertos en el host. |

Docker publica 80 y 443 saltándose el cortafuegos del host: el grupo de seguridad es el
control real.

## 2. Cognito (manual)

1. **User Pool** con dominio de Managed Login/Hosted UI. Su URL completa es
   `DATA_LENS_COGNITO_DOMAIN` (por ejemplo `https://mi-dominio.auth.us-east-1.amazoncognito.com`,
   sin ruta ni puerto). El frontend la incrusta al compilar y la añade a `connect-src` de la CSP.
2. **App client público** (sin secreto de cliente) con *authorization code grant* y PKCE.
   Alcances `openid`, `profile`, `email` (o los de `DATA_LENS_COGNITO_SCOPE`).
3. **URL de callback y de cierre de sesión**: exactamente `https://<IPv4>/` (con la barra
   final). Cognito compara la cadena carácter por carácter. La documentación de Cognito exige
   HTTPS para direcciones que no sean localhost; no encontré una declaración explícita sobre
   IP literales, así que comprueba en la consola que acepta la URL antes del primer despliegue.
4. **Grupo** autorizado (`DATA_LENS_COGNITO_GROUP`) y los usuarios que lo necesiten dentro de
   él. El backend valida en el *access token*: firma RS256, emisor, `token_use=access`,
   `client_id` y la pertenencia al grupo (`cognito:groups`).
5. Los valores `DATA_LENS_COGNITO_USER_POOL_ID` (`<región>_<id>`) y
   `DATA_LENS_COGNITO_CLIENT_ID` salen del User Pool y del app client.

## 3. SSH restringido

La clave del pipeline equivale a **control de la instancia**: el despliegue necesita `sudo`
para instalar paquetes, manejar Docker y escribir en `/opt/data-lens`. Por eso conviene
reducir todo lo demás.

**Usuario y clave dedicados** (en tu equipo y luego en la instancia):

```bash
ssh-keygen -t ed25519 -N '' -C data-lens-github-actions -f ./data-lens-deploy   # no la reutilices en otro sitio
# En la instancia:
sudo useradd --create-home --shell /bin/bash data-lens-deploy
sudo install -d -m 700 -o data-lens-deploy -g data-lens-deploy /home/data-lens-deploy/.ssh
echo "restrict $(cat data-lens-deploy.pub)" | sudo tee /home/data-lens-deploy/.ssh/authorized_keys
sudo chown data-lens-deploy:data-lens-deploy /home/data-lens-deploy/.ssh/authorized_keys
sudo chmod 600 /home/data-lens-deploy/.ssh/authorized_keys
echo 'data-lens-deploy ALL=(root) NOPASSWD: /bin/bash -s -- *, /usr/bin/bash -s -- *' \
  | sudo tee /etc/sudoers.d/data-lens-deploy
sudo chmod 440 /etc/sudoers.d/data-lens-deploy && sudo visudo -cf /etc/sudoers.d/data-lens-deploy
```

- `restrict` desactiva reenvío de puertos, de agente y de X11, el pty y los archivos `rc`.
  Añade `from="<IP o CIDR del runner>"` delante si el origen es fijo.
- El `sudoers` limita el comando a `bash -s -- <argumentos>`; **el guion llega por la entrada
  estándar, así que no limita lo que ejecuta**. Es una barrera de forma, no de contenido.
- Guarda la clave privada solo como secreto `DEPLOY_SSH_KEY`. Bórrala de tu equipo cuando
  termines y rótala si sospechas una filtración.
- `sshd` debe tener `PasswordAuthentication no` (es el valor por defecto de las AMI de EC2).

**Servidor verificado.** El pipeline no usa `ssh-keyscan` ni confía en el primer contacto.
Toma la clave pública del servidor de una fuente que ya consideres de confianza, por ejemplo
en la propia instancia (consola de EC2 o sesión ya autenticada):

```bash
sudo cat /etc/ssh/ssh_host_ed25519_key.pub     # -> variable DEPLOY_SSH_HOST_KEY
sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub   # huella para comprobarla
```

Pega la línea completa (`ssh-ed25519 AAAA… comentario`) en `DEPLOY_SSH_HOST_KEY`. Si recreas
la instancia, la clave cambia y hay que actualizar la variable.

**Quién puede llegar al puerto 22.** Los runners hospedados por GitHub usan rangos de IP muy
numerosos y cambiantes ([`/meta`](https://api.github.com/meta), clave `actions`); no caben de
forma práctica en un grupo de seguridad y abrir el 22 a todo Internet es lo que queremos
evitar. Opciones, de mejor a peor:

1. **Runner propio** con IP fija (otra instancia pequeña o un servidor tuyo) y permitir solo
   esa IP en el puerto 22. Define la variable `DEPLOY_RUNNER` con su etiqueta (por ejemplo
   `data-lens-deploy`). El runner necesita `git`, `python3`, `ssh`, `scp`, `gzip` y **Docker**
   (compila las imágenes; unos 5 GB libres de disco y 4 GB de RAM como mínimo, mucho más que la
   instancia). Debe ser de la misma arquitectura que la instancia o compilar con
   `DL_IMAGE_PLATFORM`. El runner hospedado `ubuntu-latest` ya trae Docker.
2. Abrir el puerto 22 a tu IP solo durante el despliegue y cerrarlo después (manual).
3. Abrirlo a `0.0.0.0/0` con la clave dedicada como único control. No recomendado.

## 4. Rol IAM de la instancia (Bedrock)

El backend usa la cadena de credenciales por defecto, es decir, el rol de la instancia por
IMDSv2. No hay claves estáticas en la configuración ni en GitHub.

- `DATA_LENS_BEDROCK_ROLE_ARN` es el **ARN del rol** (`arn:aws:iam::<cuenta>:role/<nombre>`,
  no del perfil de instancia). El backend consulta su identidad con STS al invocar y rechaza
  cualquier otro rol (`InferenceIdentityChanged`).
- Política mínima del rol, con los ARN **exactos** de los modelos o perfiles de inferencia
  permitidos (sin comodines):

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Sid": "AllowOnlyAuthorizedModelInvocations",
    "Effect": "Allow",
    "Action": "bedrock:InvokeModel",
    "Resource": [
      "arn:aws:bedrock:us-east-1:<cuenta>:inference-profile/<perfil>",
      "arn:aws:bedrock:us-east-1::foundation-model/<modelo>",
      "arn:aws:bedrock:::foundation-model/<modelo>"
    ]
  }]
}
```

  Para un perfil global (`global.*`) hace falta además el ARN sin región
  `arn:aws:bedrock:::foundation-model/<modelo>` y los modelos base de cada región de destino.
  Es la política que ya usaba el despliegue anterior.
- Habilita el acceso a los modelos en la consola de Bedrock de la región elegida.
- `DATA_LENS_BEDROCK_MODEL_ID` debe estar dentro de `DATA_LENS_BEDROCK_ALLOWED_MODELS` y
  todos los modelos permitidos necesitan tarifa en el catálogo para la región, o el backend no
  arranca.
- Relación de confianza del rol: servicio `ec2.amazonaws.com`.

## 5. GitHub

### Entorno `production`

*Settings → Environments → New environment → `production`*. Recomendado: **Required
reviewers** (aprobación antes de cada despliegue) y **Deployment branches** limitado a
`feature/deployment-aws` y `main`.

### Secreto del entorno

| Nombre | Contenido |
| --- | --- |
| `DEPLOY_SSH_KEY` | Clave privada ed25519 dedicada (archivo completo, con su cabecera). |

### Variables del entorno

| Nombre | Obligatoria | Ejemplo / formato |
| --- | --- | --- |
| `DEPLOY_HOST` | Sí | IPv4 o nombre al que se conecta SSH (normalmente la IP pública). |
| `DEPLOY_USER` | Sí | `data-lens-deploy` |
| `DEPLOY_PORT` | No | `22` (por defecto) |
| `DEPLOY_SSH_HOST_KEY` | Sí | `ssh-ed25519 AAAA…` (sección 3) |
| `DEPLOY_RUNNER` | No | Etiqueta de un runner propio; por defecto `ubuntu-latest`. |
| `DATA_LENS_PUBLIC_IPV4` | Sí | IPv4 **pública** (las privadas y reservadas se rechazan). |
| `DATA_LENS_COGNITO_USER_POOL_ID` | Sí | `us-east-1_AbCdEf123` |
| `DATA_LENS_COGNITO_CLIENT_ID` | Sí | `1abc2defghijk` |
| `DATA_LENS_COGNITO_DOMAIN` | Sí | `https://mi-dominio.auth.us-east-1.amazoncognito.com` |
| `DATA_LENS_COGNITO_GROUP` | Sí | `data-lens-users` |
| `DATA_LENS_BEDROCK_INFERENCE_REGION` | Sí | `us-east-1` |
| `DATA_LENS_BEDROCK_MODEL_ID` | Sí | `global.anthropic.claude-sonnet-5-5` |
| `DATA_LENS_BEDROCK_ROLE_ARN` | Sí | `arn:aws:iam::123456789012:role/data-lens-instance-role` |
| `DATA_LENS_BEDROCK_ALLOWED_MODELS` | Sí | IDs o ARN separados por comas, sin espacios. |
| `DATA_LENS_LETSENCRYPT_EMAIL` | No | Correo para avisos de Let's Encrypt. |
| `DATA_LENS_LETSENCRYPT_STAGING` | No | `true` para ensayar sin cupos reales; `false` por defecto. |
| `DATA_LENS_REQUIRE_DATA_MOUNT` | No | `true` si `/opt/data-lens/data` debe ser un volumen montado. |
| `DATA_LENS_COGNITO_SCOPE`, `DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS`, `DATA_LENS_INFERENCE_LIMITS_JSON`, `DATA_LENS_CONNECTION_TTL_SECONDS` | No | Ver `deploy/settings.list` (formatos y valores por defecto). |

Ninguna variable de aplicación es secreta. Las contraseñas de MongoDB no se configuran en
GitHub: se generan en la instancia.

### Variable del repositorio

| Nombre | Efecto |
| --- | --- |
| `DATA_LENS_TEST_DEPLOY` | `true` despliega en cada push a `feature/deployment-aws`. Sin ella (o con otro valor) esa rama no despliega. Está desactivada por defecto. |
| `DATA_LENS_AUTO_DEPLOY` | `true` activa el despliegue automático en cada push a `main`. Sin ella (o con otro valor), `main` no despliega. |

Ambas deben ser del **repositorio**, no del entorno `production`: se evalúan antes de que el job elija entorno. Cada una solo afecta a su rama; `DATA_LENS_TEST_DEPLOY` no activa `main` ni al revés.

Ejemplo con `gh` (los valores salen de tu consola, no los pegues en el historial compartido):

```bash
gh secret set DEPLOY_SSH_KEY --env production < data-lens-deploy
gh variable set DEPLOY_HOST --env production --body 203.0.113.10
gh variable set DEPLOY_SSH_HOST_KEY --env production --body "$(sudo cat /etc/ssh/ssh_host_ed25519_key.pub)"  # desde la instancia
gh variable set DATA_LENS_LETSENCRYPT_STAGING --env production --body true
```

## 6. Primera puesta en marcha

1. Crea la infraestructura (secciones 1 a 4) y las variables y el secreto (sección 5).
2. Empieza con `DATA_LENS_LETSENCRYPT_STAGING=true`.
3. Activa el despliegue de prueba y empuja un commit a `feature/deployment-aws`:
   ```bash
   gh variable set DATA_LENS_TEST_DEPLOY --body true      # variable del repositorio
   git commit --allow-empty -m "Probar despliegue" && git push origin feature/deployment-aws
   ```
   Este camino no necesita que el workflow exista en `main`. El lanzamiento manual
   (*Actions → Run workflow* o `gh workflow run deploy-linux.yml --ref feature/deployment-aws`)
   solo está disponible cuando el archivo esté en la rama por defecto (`main`); GitHub no lo
   ofrece antes. Con el entorno `production` configurado con revisores, el despliegue espera
   su aprobación. **Desactiva la variable** (`gh variable delete DATA_LENS_TEST_DEPLOY`)
   cuando termines las pruebas, o cada push a la rama volverá a desplegar.
4. Comprueba en el registro las fases: compilación de imágenes en el runner (con el tamaño de
   cada imagen), transferencia, bootstrap (swap incluido), carga de imágenes, certificado y
   verificación. El primer despliegue descarga además `mongo:7.0` y la imagen de Certbot.
   El navegador mostrará una advertencia de certificado (staging no es de confianza).
5. Cambia `DATA_LENS_LETSENCRYPT_STAGING` a `false` y vuelve a lanzar. Esta vez se reemplaza
   por el certificado real y la verificación valida la cadena de confianza.
6. Abre `https://<IPv4>/`, inicia sesión con un usuario del grupo y lanza un diagnóstico.
7. Cuando estés conforme y el workflow esté en `main`, define `DATA_LENS_AUTO_DEPLOY=true` para desplegar desde `main`, y elimina `DATA_LENS_TEST_DEPLOY`.

## 7. Problemas frecuentes

| Síntoma | Causa probable |
| --- | --- |
| `Host key verification failed` | `DEPLOY_SSH_HOST_KEY` no corresponde al servidor (instancia recreada) o el puerto no es el de `DEPLOY_PORT`. |
| `sudo: a password is required` | Falta el archivo de `sudoers` o la ruta de `bash` no coincide con la de la regla. |
| `La suma SHA-256 del paquete no coincide` | Transferencia interrumpida; repite el despliegue. |
| `Espacio insuficiente para cargar las imágenes` | Disco lleno: `docker system df`, `df -h /`. Las imágenes que no son la activa ni la anterior se retiran solas en el siguiente despliegue; si no basta, amplía el volumen. |
| `docker load falló` o `Faltan las imágenes` | Paquete dañado o incompleto. La versión en servicio no se tocó; repite el despliegue. |
| `... es arm64 y la instancia es amd64` | El runner compiló para otra arquitectura. Usa un runner x86_64 o ajusta `DL_IMAGE_PLATFORM` a la de la instancia. |
| La instancia se queda sin memoria (OOM) | `dmesg \| grep -i oom`; baja `DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS` a `1` y confirma que el swap está activo (`swapon --show`). |
| Let's Encrypt no emite | Puerto 80 cerrado en el grupo de seguridad, IP no pública o cupo agotado (usa staging para ensayar). |
| `403 ForbiddenHost` / `CrossOriginDenied` | Se accede con otra IP o con un nombre DNS en vez de `https://<IPv4>/`. |
| `redirect_mismatch` al iniciar sesión | La URL de callback de Cognito no es exactamente `https://<IPv4>/`. |
| `BedrockCredentialsUnavailable` | Hop limit de IMDS en 1, rol sin perfil de instancia o modelo fuera de la política. |
| Verificación en rojo y versión anterior restaurada | Lee el diagnóstico que imprime `apply.sh` (estado y últimas líneas de cada contenedor). |
