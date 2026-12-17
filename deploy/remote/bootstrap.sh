#!/usr/bin/env bash
# Prepara una instancia nueva. apply.sh lo invoca solo cuando la instancia no
# está inicializada (falta state/initialized, cambió la versión del bootstrap o
# no hay Docker Compose). Es idempotente: si se interrumpe, se repite sin riesgo.
#
# Pensado para una instancia pequeña (t3.small: 2 vCPU, 2 GB de RAM, 20 GB de disco):
# no instala buildx ni compila nada (las imágenes llegan precompiladas) y crea 2 GiB
# de swap persistente (swap.sh).
#
# Soporta Ubuntu/Debian (repositorio oficial de Docker) y Amazon Linux 2023
# (paquete docker + plugin Compose con SHA-256 fijado). En otra
# distribución, instala Docker Engine y el plugin Compose v2 manualmente y
# vuelve a ejecutar el despliegue: el bootstrap omite lo que ya existe.
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=lib.sh
source "$HERE/lib.sh"
DL_STEP=bootstrap
require_root

[[ -r /etc/os-release ]] || die "No se puede identificar la distribución (/etc/os-release)."
# shellcheck disable=SC1091
. /etc/os-release
os_id=${ID:-unknown}
os_version=${VERSION_ID:-}
arch=$(uname -m)
log "Distribución: $os_id $os_version ($arch)."

pkg_family=
case "$os_id" in
    ubuntu|debian) pkg_family=apt ;;
    amzn) [[ $os_version == 2023* ]] && pkg_family=dnf ;;
esac

preflight() {
    local free_kb mem_kb
    free_kb=$(df -Pk "$(dirname "$DL_ROOT")" | awk 'NR==2 {print $4}')
    # Docker (~0,5 GB), imágenes de MongoDB/backend/Nginx de dos versiones (~3-4 GB) y datos.
    ((free_kb >= 5 * 1024 * 1024)) \
        || die "Hay menos de 5 GiB libres para Docker, las imágenes y MongoDB. Amplía el volumen raíz."
    mem_kb=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)
    ((mem_kb >= 1500000)) \
        || warn "Hay menos de 1,5 GB de RAM: MongoDB, el backend y Nginx pueden quedarse sin memoria."
}

# 2 GiB de swap persistente e idempotente (ver swap.sh).
ensure_swap() { bash "$HERE/swap.sh"; }

need_command() { command -v "$1" >/dev/null 2>&1; }

install_base_packages() {
    local missing=() cmd
    for cmd in curl openssl tar gzip flock sha256sum; do
        need_command "$cmd" || missing+=("$cmd")
    done
    ((${#missing[@]})) || { log "Dependencias base presentes."; return 0; }
    log "Instalando dependencias base: ${missing[*]}"
    case "$pkg_family" in
        apt)
            export DEBIAN_FRONTEND=noninteractive
            apt-get update -y
            apt-get install -y --no-install-recommends ca-certificates curl openssl tar gzip util-linux coreutils
            ;;
        dnf)
            local -a packages=(ca-certificates openssl tar gzip util-linux coreutils)
            need_command curl || packages+=(curl-minimal)
            dnf install -y --setopt=install_weak_deps=False "${packages[@]}"
            ;;
        *) die "Faltan ${missing[*]} y la distribución $os_id no está soportada para instalarlos." ;;
    esac
}

download_verified() { # URL DESTINO SHA256
    local url=$1 dest=$2 expected=$3 tmp
    tmp=$(mktemp)
    curl -fsSL --retry 3 --connect-timeout 15 -o "$tmp" "$url"
    if [[ $(sha256sum "$tmp" | awk '{print $1}') != "$expected" ]]; then
        rm -f "$tmp"
        die "La suma SHA-256 de $url no coincide con la fijada en el repositorio."
    fi
    install -D -m 0755 "$tmp" "$dest"
    rm -f "$tmp"
}

install_docker_apt() {
    local codename=${VERSION_CODENAME:-${UBUNTU_CODENAME:-}}
    [[ -n $codename ]] || die "No se pudo determinar el nombre de versión de $os_id."
    install -m 0755 -d /etc/apt/keyrings
    curl -fsSL --retry 3 "https://download.docker.com/linux/$os_id/gpg" -o /etc/apt/keyrings/docker.asc
    chmod a+r /etc/apt/keyrings/docker.asc
    printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/%s %s stable\n' \
        "$(dpkg --print-architecture)" "$os_id" "$codename" >/etc/apt/sources.list.d/docker.list
    export DEBIAN_FRONTEND=noninteractive
    apt-get update -y
    apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
    apt-get clean  # el disco es pequeño: no se conserva la caché de paquetes
}

install_docker_dnf() {
    local compose_arch compose_sha plugins=/usr/local/lib/docker/cli-plugins
    case "$arch" in
        x86_64) compose_arch=x86_64 compose_sha=$DL_COMPOSE_SHA256_X86_64 ;;
        aarch64) compose_arch=aarch64 compose_sha=$DL_COMPOSE_SHA256_AARCH64 ;;
        *) die "Arquitectura no soportada para los plugins de Docker: $arch" ;;
    esac
    need_command docker || dnf install -y docker
    download_verified \
        "https://github.com/docker/compose/releases/download/$DL_COMPOSE_VERSION/docker-compose-linux-$compose_arch" \
        "$plugins/docker-compose" "$compose_sha"
}

install_docker() {
    if need_command docker && docker compose version >/dev/null 2>&1; then
        log "Docker y Compose ya están instalados: $(docker --version); $(docker compose version --short)."
    else
        case "$pkg_family" in
            apt) install_docker_apt ;;
            dnf) install_docker_dnf ;;
            *) die "Distribución $os_id no soportada para instalar Docker. Instala Docker Engine y el plugin Compose v2 y repite el despliegue." ;;
        esac
    fi
    if need_command systemctl; then
        systemctl enable --now docker
    fi
    docker info >/dev/null 2>&1 || die "El demonio de Docker no responde."
    docker compose version >/dev/null 2>&1 || die "Falta el plugin Docker Compose v2."
}

prepare_directories() {
    log "Preparando directorios y persistencia en $DL_ROOT."
    install -d -m 0755 "$DL_ROOT" "$DL_RELEASES" "$DL_ACME"
    install -d -m 0700 "$DL_CONFIG" "$DL_CONFIG/mongo-init" "$DL_TLS" "$DL_LE"
    install -d -m 0750 "$DL_STATE" "$DL_LOGS" "$DL_LOGS/letsencrypt"
    # El directorio de datos puede ser el punto de montaje de un volumen EBS dedicado.
    install -d -m 0755 "$DL_DATA"
    install -d -m 0750 "$DL_DATA/mongo"
}

install_systemd_units() {
    if [[ ${DL_SKIP_SYSTEMD:-0} == 1 ]] || ! need_command systemctl; then
        warn "systemd no disponible: la renovación automática de certificados no se programó."
        return 0
    fi
    log "Instalando la comprobación de certificados (al arrancar y cada 6 horas)."
    install -m 0644 "$HERE/../systemd/data-lens-certs.service" /etc/systemd/system/data-lens-certs.service
    install -m 0644 "$HERE/../systemd/data-lens-certs.timer" /etc/systemd/system/data-lens-certs.timer
    systemctl daemon-reload
    systemctl enable data-lens-certs.service
    systemctl enable --now data-lens-certs.timer
}

mark_initialized() {
    install -d -m 0750 "$DL_STATE"
    {
        printf 'bootstrap_version=%s\n' "$DL_BOOTSTRAP_VERSION"
        printf 'initialized_at=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        printf 'os=%s %s\n' "$os_id" "$os_version"
    } >"$DL_STATE/initialized.tmp"
    mv -f "$DL_STATE/initialized.tmp" "$DL_STATE/initialized"
}

preflight
ensure_swap
install_base_packages
install_docker
prepare_directories
install_systemd_units
mark_initialized
log "Instancia inicializada."
