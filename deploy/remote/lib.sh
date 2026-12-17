#!/usr/bin/env bash
# Funciones compartidas por los scripts de despliegue que corren en la instancia.
# Se carga con `source`; no ejecuta nada al cargarse. Requiere Bash >= 4.2.
#
# DL_ROOT, DL_ALLOW_NONROOT y DL_SKIP_SYSTEMD existen para poder probar los
# scripts en un directorio temporal; en la instancia se usan los valores por defecto.

DL_ROOT=${DL_ROOT:-/opt/data-lens}
DL_PROJECT=data-lens
DL_BOOTSTRAP_VERSION=2
DL_CERTBOT_IMAGE=${DL_CERTBOT_IMAGE:-certbot/certbot:v5.12.0}
# Plugin Compose para distribuciones cuyo repositorio de Docker no lo incluye (Amazon Linux 2023).
# No se instala buildx: la instancia no compila imágenes.
DL_COMPOSE_VERSION=v5.8.1
DL_COMPOSE_SHA256_X86_64=cf2713394ca63900da5d00e0be12045634cea93a504e1ab2f2ae24eed7f2d359
DL_COMPOSE_SHA256_AARCH64=e169103deb35aa6633a78eca0a2a0658275d573dd689a33c839c71badfa00cce

dl_paths() {
    DL_RELEASES=$DL_ROOT/releases
    DL_CONFIG=$DL_ROOT/config
    DL_DATA=$DL_ROOT/data
    DL_TLS=$DL_ROOT/tls
    DL_LE=$DL_ROOT/letsencrypt
    DL_ACME=$DL_ROOT/acme-webroot
    DL_LOGS=$DL_ROOT/log
    DL_STATE=$DL_ROOT/state
}
dl_paths

log() { printf '%s [%s] %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${DL_STEP:-deploy}" "$*"; }
warn() { printf '%s [%s] ADVERTENCIA: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${DL_STEP:-deploy}" "$*" >&2; }
die() { printf '%s [%s] ERROR: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "${DL_STEP:-deploy}" "$*" >&2; exit 1; }

require_root() {
    [[ ${DL_ALLOW_NONROOT:-0} == 1 || $EUID -eq 0 ]] || die "Este script debe ejecutarse como root (sudo)."
}

release_id() { printf '%s' "${1:0:12}"; }

# --- Ajustes validados ----------------------------------------------------------

# Carga deploy/settings.list en tres arreglos asociativos globales.
declare -gA DL_RULE_RE=() DL_RULE_REQ=() DL_RULE_DEF=()
declare -ga DL_RULE_ORDER=()
load_schema() {
    local schema=$1 line name req rest
    DL_RULE_RE=() DL_RULE_REQ=() DL_RULE_DEF=() DL_RULE_ORDER=()
    [[ -r $schema ]] || die "No se encuentra el esquema de ajustes: $schema"
    while IFS= read -r line || [[ -n $line ]]; do
        [[ -z ${line//[[:space:]]/} || $line =~ ^[[:space:]]*# ]] && continue
        read -r name req rest <<<"$line"
        [[ $req == required || $req == optional ]] || die "Esquema inválido en la línea: $name"
        DL_RULE_ORDER+=("$name")
        DL_RULE_REQ[$name]=$req
        if [[ $rest == *' => '* ]]; then
            DL_RULE_RE[$name]=${rest%' => '*}
            DL_RULE_DEF[$name]=${rest##* => }
        else
            DL_RULE_RE[$name]=$rest
        fi
    done <"$schema"
}

# Rechaza IPv4 no públicas con la misma intención que render_env.py.
check_public_ipv4() {
    local ip=$1 a b c d
    [[ $ip =~ ^([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})\.([0-9]{1,3})$ ]] || return 1
    a=${BASH_REMATCH[1]} b=${BASH_REMATCH[2]} c=${BASH_REMATCH[3]} d=${BASH_REMATCH[4]}
    local octet
    for octet in "$a" "$b" "$c" "$d"; do
        [[ $octet == 0 || $octet != 0* ]] || return 1
        ((10#$octet <= 255)) || return 1
    done
    ((a == 0 || a == 10 || a == 127 || a >= 224)) && return 1
    ((a == 100 && b >= 64 && b <= 127)) && return 1
    ((a == 169 && b == 254)) && return 1
    ((a == 172 && b >= 16 && b <= 31)) && return 1
    ((a == 192 && b == 168)) && return 1
    ((a == 192 && b == 0 && c == 0)) && return 1
    ((a == 192 && b == 0 && c == 2)) && return 1
    ((a == 198 && (b == 18 || b == 19))) && return 1
    ((a == 198 && b == 51 && c == 100)) && return 1
    ((a == 203 && b == 0 && c == 113)) && return 1
    return 0
}

# load_settings ARCHIVO ESQUEMA -> DL_SETTINGS. Nunca hace `source` del archivo.
declare -gA DL_SETTINGS=()
load_settings() {
    local file=$1 schema=$2 line name value
    load_schema "$schema"
    DL_SETTINGS=()
    [[ -r $file ]] || die "No se encuentra el archivo de ajustes: $file"
    while IFS= read -r line || [[ -n $line ]]; do
        [[ -z $line ]] && continue
        [[ $line == *=* ]] || die "Línea de ajustes inválida."
        name=${line%%=*}
        value=${line#*=}
        [[ -n ${DL_RULE_REQ[$name]:-} ]] || die "Ajuste desconocido: $name"
        [[ -z ${DL_SETTINGS[$name]+x} ]] || die "Ajuste repetido: $name"
        [[ $value != *"'"* ]] || die "$name: contiene comillas simples."
        [[ $value =~ ^(${DL_RULE_RE[$name]})$ ]] || die "$name: el valor no cumple el formato esperado."
        DL_SETTINGS[$name]=$value
    done <"$file"
    for name in "${DL_RULE_ORDER[@]}"; do
        if [[ -z ${DL_SETTINGS[$name]+x} ]]; then
            if [[ ${DL_RULE_REQ[$name]} == required ]]; then
                die "$name: falta el ajuste obligatorio."
            elif [[ -n ${DL_RULE_DEF[$name]+x} ]]; then
                DL_SETTINGS[$name]=${DL_RULE_DEF[$name]}
            fi
        fi
    done
    check_public_ipv4 "${DL_SETTINGS[DATA_LENS_PUBLIC_IPV4]}" \
        || die "DATA_LENS_PUBLIC_IPV4 debe ser una IPv4 pública canónica."
}

# Escribe NOMBRE='valor' (formato dotenv de Compose, sin interpolación) de forma atómica.
write_env_file() {
    local path=$1 tmp name
    shift
    tmp=$(mktemp "$path.XXXXXX")
    chmod 600 "$tmp"
    for name in "$@"; do
        printf "%s='%s'\n" "$name" "${!name}"
    done >"$tmp"
    mv -f "$tmp" "$path"
}

secret_hex() {
    local bytes=${1:-24}
    head -c "$bytes" /dev/urandom | od -An -vtx1 | tr -d ' \n'
}

# Contraseñas de MongoDB: se generan una vez en la instancia y no vuelven a cambiar.
ensure_secrets() {
    local file=$DL_CONFIG/secrets.env
    if [[ ! -s $file ]]; then
        log "Generando credenciales de MongoDB en la instancia (no salen de ella)."
        local DATA_LENS_MONGO_ROOT_USER=datalens_admin DATA_LENS_MONGO_APP_USER=datalens_app
        local DATA_LENS_MONGO_ROOT_PASSWORD DATA_LENS_MONGO_APP_PASSWORD
        DATA_LENS_MONGO_ROOT_PASSWORD=$(secret_hex 24)
        DATA_LENS_MONGO_APP_PASSWORD=$(secret_hex 24)
        write_env_file "$file" DATA_LENS_MONGO_ROOT_USER DATA_LENS_MONGO_ROOT_PASSWORD \
            DATA_LENS_MONGO_APP_USER DATA_LENS_MONGO_APP_PASSWORD
    fi
    chmod 600 "$file"
}

# Lee un valor de un archivo NOMBRE='valor' generado por write_env_file.
env_file_value() {
    local file=$1 name=$2 line
    line=$(grep -m1 "^$name='" "$file" 2>/dev/null) || return 1
    line=${line#*=\'}
    printf '%s' "${line%\'}"
}

# Combina ajustes validados, secretos y rutas estables en el archivo que usa Compose.
write_compose_env() {
    local name
    local -a names=()
    for name in "${!DL_SETTINGS[@]}"; do
        printf -v "$name" '%s' "${DL_SETTINGS[$name]}"
        names+=("$name")
    done
    DATA_LENS_MONGO_DATABASE=data_lens
    DATA_LENS_MONGO_DATA_DIR=$DL_DATA/mongo
    DATA_LENS_MONGO_INIT_DIR=$DL_CONFIG/mongo-init
    DATA_LENS_TLS_DIR=$DL_TLS
    DATA_LENS_ACME_WEBROOT=$DL_ACME
    DATA_LENS_EDGE_BIND=${DL_EDGE_BIND:-0.0.0.0}
    for name in DATA_LENS_MONGO_ROOT_USER DATA_LENS_MONGO_ROOT_PASSWORD \
                DATA_LENS_MONGO_APP_USER DATA_LENS_MONGO_APP_PASSWORD; do
        printf -v "$name" '%s' "$(env_file_value "$DL_CONFIG/secrets.env" "$name")"
        [[ -n ${!name} ]] || die "Falta $name en secrets.env."
        names+=("$name")
    done
    names+=(DATA_LENS_MONGO_DATABASE DATA_LENS_MONGO_DATA_DIR \
            DATA_LENS_MONGO_INIT_DIR DATA_LENS_TLS_DIR DATA_LENS_ACME_WEBROOT DATA_LENS_EDGE_BIND)
    local -a sorted
    mapfile -t sorted < <(printf '%s\n' "${names[@]}" | sort -u)
    write_env_file "$DL_CONFIG/compose.env" "${sorted[@]}"
}

# --- Docker Compose y contenedores ---------------------------------------------

# compose SHA ARGS... ejecuta Compose con el archivo de esa versión y su etiqueta de imagen.
compose() {
    local sha=$1
    shift
    DATA_LENS_RELEASE=$(release_id "$sha") docker compose \
        --project-name "$DL_PROJECT" \
        --project-directory "$DL_RELEASES/$sha" \
        --file "$DL_RELEASES/$sha/docker-compose.yml" \
        --env-file "$DL_CONFIG/compose.env" "$@"
}

container_id() {
    docker ps -q \
        --filter "label=com.docker.compose.project=$DL_PROJECT" \
        --filter "label=com.docker.compose.service=$1" \
        --filter status=running | sed -n '1p'
}

reload_nginx() {
    local id
    id=$(container_id nginx)
    if [[ -n $id ]]; then
        docker exec "$id" nginx -s reload >/dev/null && log "Nginx recargado."
    else
        log "Nginx no está en ejecución; leerá el certificado al arrancar."
    fi
}

# --- Estado de la instancia ------------------------------------------------------

is_initialized() {
    local marker=$DL_STATE/initialized
    [[ -f $marker ]] || return 1
    [[ $(sed -n 's/^bootstrap_version=//p' "$marker") == "$DL_BOOTSTRAP_VERSION" ]] || return 1
    command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1
}

link_target_sha() {
    local link=$DL_ROOT/$1 target
    [[ -L $link ]] || return 1
    target=$(readlink "$link")
    printf '%s' "${target##*/}"
}

set_release_link() { # NOMBRE SHA
    ln -sfn "$DL_RELEASES/$2" "$DL_ROOT/$1.tmp"
    mv -Tf "$DL_ROOT/$1.tmp" "$DL_ROOT/$1"
}

record_history() { # SHA RESULTADO
    install -d -m 0750 "$DL_STATE"
    printf '%s %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$1" "$2" >>"$DL_STATE/history.log"
}
