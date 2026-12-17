#!/usr/bin/env bash
# Aplica una versión ya extraída en /opt/data-lens/releases/<sha> (lo invoca
# stage.sh con el bloqueo de despliegue tomado).
#
#   apply.sh SHA
#
# 1. Valida los ajustes recibidos (antes de tocar nada).
# 2. Si la instancia no está inicializada, ejecuta bootstrap.sh.
# 3. Actualiza configuración y secretos conservando los existentes.
# 4. Carga con `docker load` las imágenes que GitHub Actions ya compiló (la instancia
#    no compila nada) mientras la versión anterior sigue en servicio.
# 5. Cambia los contenedores, asegura el certificado y verifica el resultado.
#    Si algo falla, vuelve a la versión anterior.
# 6. Solo con la versión nueva verificada: actualiza current/previous y limpia.
set -Eeuo pipefail
umask 027

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=lib.sh
source "$HERE/lib.sh"
DL_STEP=apply
require_root

sha=${1:-}
[[ $sha =~ ^[0-9a-f]{40}$ ]] || die "Uso: apply.sh <sha de 40 caracteres hexadecimales>"
rid=$(release_id "$sha")
release_dir=$DL_RELEASES/$sha
[[ $HERE == "$release_dir/deploy/remote" ]] || die "apply.sh debe ejecutarse desde su propia versión en $release_dir."

diagnostics() {
    warn "Estado de los contenedores y últimas líneas de sus registros:"
    docker ps -a --filter "label=com.docker.compose.project=$DL_PROJECT" \
        --format 'table {{.Names}}\t{{.Image}}\t{{.Status}}' >&2 || true
    local svc id
    for svc in nginx backend mongo; do
        id=$(docker ps -aq --filter "label=com.docker.compose.project=$DL_PROJECT" \
            --filter "label=com.docker.compose.service=$svc" | sed -n '1p')
        [[ -n $id ]] || continue
        printf -- '--- %s ---\n' "$svc" >&2
        docker logs --tail 40 "$id" >&2 2>&1 || true
    done
}

# remove_stale_images ID...: elimina las imágenes data-lens-backend|nginx cuya etiqueta
# no esté en la lista. Las que usa un contenedor en ejecución no se pueden borrar.
remove_stale_images() {
    local ref tag keep
    while IFS= read -r ref; do
        tag=${ref##*:}
        for keep in "$@"; do
            [[ -n $keep && $tag == "$keep" ]] && continue 2
        done
        docker image rm "$ref" >/dev/null 2>&1 && log "Imagen eliminada: $ref" || true
    done < <(docker image ls --format '{{.Repository}}:{{.Tag}}' | grep -E '^data-lens-(backend|nginx):' || true)
}

linked_release_id() { # current|previous -> sha12 o vacío
    local target
    target=$(link_target_sha "$1" || true)
    [[ -z $target ]] || release_id "$target"
}

# --- 1. Ajustes ------------------------------------------------------------------
log "Despliegue de la versión $sha"
settings_file=${DL_INCOMING_ENV:-}
[[ -n $settings_file ]] || die "Falta DL_INCOMING_ENV (archivo de ajustes recibido)."
load_settings "$settings_file" "$release_dir/deploy/settings.list"
log "Ajustes validados para https://${DL_SETTINGS[DATA_LENS_PUBLIC_IPV4]}/."

# --- 2. Inicialización -----------------------------------------------------------
first_run=false
if is_initialized; then
    log "Instancia inicializada (bootstrap v$DL_BOOTSTRAP_VERSION): se actualizan los contenedores."
else
    first_run=true
    log "Instancia no inicializada: instalando dependencias y preparando directorios."
    bash "$HERE/bootstrap.sh"
fi

# --- 3. Configuración ------------------------------------------------------------
install -d -m 0700 "$DL_CONFIG" "$DL_CONFIG/mongo-init"
if [[ ${DL_SETTINGS[DATA_LENS_REQUIRE_DATA_MOUNT]:-false} == true ]]; then
    mountpoint -q "$DL_DATA" || die "DATA_LENS_REQUIRE_DATA_MOUNT=true pero $DL_DATA no es un punto de montaje."
fi

ensure_secrets
write_compose_env
rm -f -- "$settings_file"
install -m 0644 "$release_dir/deploy/mongo/init-app-user.js" "$DL_CONFIG/mongo-init/init-app-user.js"
bash "$HERE/certs.sh" prepare
compose "$sha" config --quiet || die "docker-compose.yml no es válido con la configuración recibida."

previous_sha=$(link_target_sha current || true)
[[ -z $previous_sha || -d $DL_RELEASES/$previous_sha ]] || previous_sha=

# --- 4. Imágenes precompiladas (el servicio actual sigue intacto) -------------------
# Antes de cargar, se liberan las imágenes que no son ni la activa ni la anterior
# (restos de despliegues fallidos): el disco es de solo 20 GB.
remove_stale_images "$(linked_release_id current)" "$(linked_release_id previous)"

backend_image=data-lens-backend:$rid
nginx_image=data-lens-nginx:$rid
images_tar=${DL_INCOMING_IMAGES:-}
if [[ -n $images_tar ]]; then
    [[ -f $images_tar ]] || die "No se encuentra el paquete de imágenes $images_tar."
    tar_kb=$(($(stat -c %s "$images_tar") / 1024))
    free_kb=$(df -Pk "$DL_ROOT" | awk 'NR==2 {print $4}')
    # Las capas descomprimidas ocupan unas 2-3 veces el paquete, más un margen.
    needed_kb=$((tar_kb * 3 + ${DL_MIN_FREE_KB:-1048576}))
    ((free_kb >= needed_kb)) \
        || die "Espacio insuficiente para cargar las imágenes: libres $((free_kb / 1024)) MiB, necesarios $((needed_kb / 1024)) MiB."
    log "Cargando las imágenes de $rid ($((tar_kb / 1024)) MiB comprimidas); la instancia no compila."
    gzip -dc "$images_tar" | docker load >/dev/null \
        || die "docker load falló. La versión en servicio no se modificó."
    rm -f -- "$images_tar"
else
    warn "No se recibió el paquete de imágenes; se usan las que ya existen en la instancia."
fi
docker image inspect "$backend_image" "$nginx_image" >/dev/null 2>&1 \
    || die "Faltan las imágenes $backend_image y $nginx_image. La versión en servicio no se modificó."
case $(uname -m) in
    x86_64) want_arch=amd64 ;;
    aarch64|arm64) want_arch=arm64 ;;
    *) want_arch=$(uname -m) ;;
esac
for image in "$backend_image" "$nginx_image"; do
    image_arch=$(docker image inspect --format '{{.Architecture}}' "$image")
    [[ $image_arch == "$want_arch" ]] \
        || die "$image es $image_arch y la instancia es $want_arch (DL_IMAGE_PLATFORM del runner). La versión en servicio no se modificó."
done

# --- 5. Cambio y verificación -----------------------------------------------------
activate() { # SHA
    compose "$1" up -d --no-build --remove-orphans --wait --wait-timeout 300 || return 1
    bash "$HERE/certs.sh" ensure || return 1
    bash "$HERE/verify.sh" "$1" || return 1
}

rollback() {
    if [[ -z $previous_sha || $previous_sha == "$sha" ]]; then
        warn "No hay una versión anterior distinta a la que revertir; se deja el estado actual para diagnóstico."
        return 1
    fi
    local prev_id
    prev_id=$(release_id "$previous_sha")
    if ! docker image inspect "data-lens-backend:$prev_id" "data-lens-nginx:$prev_id" >/dev/null 2>&1; then
        warn "Faltan las imágenes de la versión anterior ($prev_id); no se puede revertir automáticamente."
        return 1
    fi
    warn "Volviendo a la versión anterior $prev_id."
    activate "$previous_sha"
}

log "Cambiando a la versión $rid."
if ! activate "$sha"; then
    warn "La versión $rid no superó la verificación."
    diagnostics
    if rollback; then
        record_history "$sha" "failed-rolled-back-to-$previous_sha"
        # La versión fallida ya no sirve: se libera su espacio (sigue el registro impreso arriba).
        remove_stale_images "$(linked_release_id current)" "$(linked_release_id previous)"
        [[ $sha == "$(link_target_sha current || true)" || $sha == "$(link_target_sha previous || true)" ]] \
            || rm -rf -- "$release_dir"
        die "Despliegue fallido. Se restauró la versión anterior $(release_id "$previous_sha"); revisa el diagnóstico anterior."
    fi
    record_history "$sha" "failed"
    die "Despliegue fallido y sin versión anterior que restaurar."
fi

# --- 6. Versión confirmada -------------------------------------------------------
if [[ -n $previous_sha && $previous_sha != "$sha" ]]; then
    set_release_link previous "$previous_sha"
fi
set_release_link current "$sha"
record_history "$sha" ok

# --- Limpieza controlada (nunca borra volúmenes, datos ni certificados) -------------
cleanup() {
    local keep_current=$sha keep_previous name id dir incoming_root
    keep_previous=$(link_target_sha previous || true)
    if [[ -n $keep_previous ]]; then
        log "Limpiando versiones, imágenes y cachés obsoletos (se conservan $rid y la anterior $(release_id "$keep_previous"))."
    else
        log "Limpiando versiones, imágenes y cachés obsoletos (se conserva $rid; no hay versión anterior)."
    fi
    for dir in "$DL_RELEASES"/*; do
        [[ -e $dir ]] || continue
        name=${dir##*/}
        [[ $name == "$keep_current" || $name == "$keep_previous" ]] || rm -rf -- "$dir"
    done
    remove_stale_images "$rid" "${keep_previous:+$(release_id "$keep_previous")}"
    docker ps -aq --filter "label=com.docker.compose.project=$DL_PROJECT" \
        --filter status=exited --filter status=dead --filter status=created \
        | while IFS= read -r id; do docker rm "$id" >/dev/null && log "Contenedor detenido eliminado: $id"; done
    docker image prune -f >/dev/null
    # Paquetes de imágenes y ajustes que quedaron de ejecuciones interrumpidas.
    find "$DL_STATE" -maxdepth 1 \( -name 'images-*.tar.gz' -o -name 'incoming-*.env' \) -mtime +0 -delete 2>/dev/null || true
    # Paquetes recibidos de ejecuciones antiguas que no terminaron.
    incoming_root=$(dirname "${DL_INCOMING_DIR:-/}")
    if [[ ${incoming_root##*/} == data-lens-incoming ]]; then
        find "$incoming_root" -mindepth 1 -maxdepth 1 -type d -mtime +2 -exec rm -rf -- {} + 2>/dev/null || true
    fi
}
cleanup || warn "La limpieza terminó con errores; el despliegue ya está confirmado."

if [[ -n ${DL_INCOMING_DIR:-} && -d $DL_INCOMING_DIR ]]; then
    rm -rf -- "$DL_INCOMING_DIR"
fi
log "Despliegue completado: $sha (primera ejecución: $first_run). Versión anterior conservada para rollback: $(link_target_sha previous || echo ninguna)."
