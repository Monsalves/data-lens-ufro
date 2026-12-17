#!/usr/bin/env bash
# Construye en el runner las imágenes de una versión y las empaqueta para SCP.
# La instancia no compila nada: recibe images.tar.gz y lo carga con `docker load`.
#
#   deploy/build_images.sh <sha> <deploy.env> <directorio-de-salida>
#
# <deploy.env> es el archivo que genera deploy/render_env.py (ya validado). De él
# salen solo los valores PÚBLICOS que el frontend incrusta al compilar (dominio,
# cliente y pool de Cognito). Genera:
#   <salida>/images.tar.gz   docker save de data-lens-backend:<sha12> y data-lens-nginx:<sha12>
# El etiquetado coincide con docker-compose.yml (DATA_LENS_RELEASE = 12 primeros caracteres).
#
# DL_IMAGE_PLATFORM (por defecto linux/amd64, la arquitectura de t3.*) debe coincidir con
# la de la instancia; apply.sh lo comprueba antes de arrancar nada.
set -Eeuo pipefail

die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

sha=${1:-}
env_file=${2:-}
out=${3:-}
[[ $sha =~ ^[0-9a-f]{40}$ ]] || die "Uso: build_images.sh <sha de 40 hexadecimales> <deploy.env> <salida>"
[[ -r $env_file ]] || die "No se puede leer $env_file."
[[ -d $out ]] || die "No existe el directorio de salida $out."

rid=${sha:0:12}
platform=${DL_IMAGE_PLATFORM:-linux/amd64}
cd "$(dirname "${BASH_SOURCE[0]}")/.."

setting() { # NOMBRE -> valor (primera coincidencia; el archivo ya está validado)
    grep -m1 "^$1=" "$env_file" | cut -d= -f2- || true
}
domain=$(setting DATA_LENS_COGNITO_DOMAIN)
client=$(setting DATA_LENS_COGNITO_CLIENT_ID)
pool=$(setting DATA_LENS_COGNITO_USER_POOL_ID)
scope=$(setting DATA_LENS_COGNITO_SCOPE)
[[ -n $domain && -n $client && -n $pool ]] || die "Faltan los ajustes de Cognito en $env_file."
region=${pool%%_*}

backend=data-lens-backend:$rid
nginx=data-lens-nginx:$rid

echo "Construyendo $backend ($platform)"
DOCKER_BUILDKIT=1 docker build --platform "$platform" \
    --file deploy/backend.Dockerfile \
    --label org.datalens.managed=true --label "org.datalens.release=$rid" \
    --tag "$backend" .

echo "Construyendo $nginx ($platform)"
DOCKER_BUILDKIT=1 docker build --platform "$platform" \
    --file deploy/frontend.Dockerfile --target web \
    --build-arg VITE_DATA_LENS_MODE=production \
    --build-arg "VITE_DATA_LENS_COGNITO_DOMAIN=$domain" \
    --build-arg "VITE_DATA_LENS_COGNITO_CLIENT_ID=$client" \
    --build-arg "VITE_DATA_LENS_COGNITO_USER_POOL_ID=$pool" \
    --build-arg "VITE_DATA_LENS_COGNITO_REGION=$region" \
    --build-arg "VITE_DATA_LENS_COGNITO_SCOPE=${scope:-openid profile email}" \
    --label org.datalens.managed=true --label "org.datalens.release=$rid" \
    --tag "$nginx" .

echo "Empaquetando las imágenes"
docker save "$backend" "$nginx" | gzip -6 >"$out/images.tar.gz"

for image in "$backend" "$nginx"; do
    size=$(docker image inspect --format '{{.Size}}' "$image")
    printf '%s: %d MiB sin comprimir\n' "$image" "$((size / 1048576))"
done
printf 'images.tar.gz: %d MiB comprimido\n' "$(($(stat -c %s "$out/images.tar.gz") / 1048576))"
