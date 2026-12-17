#!/usr/bin/env bash
# Vuelve a la versión anterior que conserva la instancia (enlace "previous").
#   sudo /opt/data-lens/current/deploy/remote/rollback.sh
#
# Solo cambia los contenedores del backend y de Nginx a las imágenes anteriores
# (ya construidas). No toca MongoDB, sus datos ni los certificados. Si la versión
# nueva cambió el formato de los datos, la anterior podría no entenderlo: revisa
# las notas de la versión antes de revertir. Tras revertir, "previous" apunta a la
# versión que se acaba de abandonar, de modo que repetir el comando la restaura.
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=lib.sh
source "$HERE/lib.sh"
DL_STEP=rollback
require_root

exec 9>"$DL_ROOT/.deploy.lock"
flock -w 1800 9 || die "Hay un despliegue en curso; reintenta más tarde."

current=$(link_target_sha current) || die "No hay una versión activa registrada."
previous=$(link_target_sha previous) || die "No hay una versión anterior conservada."
[[ -d $DL_RELEASES/$previous && -d $DL_RELEASES/$current ]] || die "Faltan los directorios de las versiones."
prev_id=$(release_id "$previous")
docker image inspect "data-lens-backend:$prev_id" "data-lens-nginx:$prev_id" >/dev/null 2>&1 \
    || die "Faltan las imágenes de la versión anterior ($prev_id)."

log "Revirtiendo de $(release_id "$current") a $prev_id."
compose "$previous" up -d --no-build --remove-orphans --wait --wait-timeout 300 \
    || die "No se pudieron iniciar los contenedores de la versión anterior."
bash "$HERE/certs.sh" ensure
bash "$HERE/verify.sh" "$previous" || die "La versión anterior no superó la verificación."

set_release_link current "$previous"
set_release_link previous "$current"
record_history "$previous" "rollback-from-$current"
log "Rollback completado: versión activa $prev_id."
