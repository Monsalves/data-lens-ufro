#!/usr/bin/env bash
# Punto de entrada del despliegue en la instancia. GitHub Actions lo envía por
# SSH sin copiarlo antes, para que no dependa de nada instalado en el host:
#
#   ssh ... "sudo -n /bin/bash -s -- <sha>" < deploy/remote/stage.sh
#
# Espera en ~/data-lens-incoming/<sha>/ (home de quien entra por SSH) los cuatro
# archivos que subió scp: release.tar.gz (git archive del commit exacto),
# images.tar.gz (imágenes ya compiladas por GitHub Actions), release.sha256 (suma de
# ambos) y deploy.env (ajustes validados). Toma el bloqueo de despliegue, comprueba
# las sumas, extrae la versión y cede el control al apply.sh de ESA versión, que
# carga las imágenes con `docker load`. La instancia no compila nada.
set -Eeuo pipefail
umask 027

DL_ROOT=${DL_ROOT:-/opt/data-lens}
stage_die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

sha=${1:-}
[[ $sha =~ ^[0-9a-f]{40}$ ]] || stage_die "Uso: stage.sh <sha de 40 caracteres hexadecimales>"
[[ ${DL_ALLOW_NONROOT:-0} == 1 || $EUID -eq 0 ]] || stage_die "Debe ejecutarse con sudo."

ssh_user=${SUDO_USER:-root}
home=$(getent passwd "$ssh_user" | cut -d: -f6)
[[ -n $home && -d $home ]] || stage_die "No se encontró el directorio personal de $ssh_user."
incoming=${DL_INCOMING_DIR_OVERRIDE:-$home/data-lens-incoming/$sha}
for name in release.tar.gz images.tar.gz release.sha256 deploy.env; do
    [[ -f $incoming/$name && ! -L $incoming/$name ]] || stage_die "Falta $incoming/$name."
done

install -d -m 0755 "$DL_ROOT" "$DL_ROOT/releases"
install -d -m 0750 "$DL_ROOT/state"

# Un solo despliegue a la vez. El descriptor 9 se hereda por apply.sh (exec), de
# modo que el bloqueo dura hasta el final del despliegue.
exec 9>"$DL_ROOT/.deploy.lock"
if ! flock -n 9; then
    echo "Hay otro despliegue en curso; esperando hasta 30 minutos..."
    flock -w 1800 9 || stage_die "Otro despliegue sigue en curso. Reintenta más tarde."
fi

# Copia a un directorio de root antes de verificar, para validar lo mismo que se usa.
work=$(mktemp -d "$DL_ROOT/state/stage.XXXXXX")
trap 'rm -rf "$work"' EXIT
install -m 0600 "$incoming/release.tar.gz" "$work/release.tar.gz"
install -m 0600 "$incoming/release.sha256" "$work/release.sha256"
install -m 0600 "$incoming/deploy.env" "$work/deploy.env"
# Las imágenes pesan cientos de MB y el disco es pequeño: se mueve (renombrado, sin
# duplicar espacio) en vez de copiar.
mv -f "$incoming/images.tar.gz" "$work/images.tar.gz"
chmod 600 "$work/images.tar.gz"
[[ $EUID -ne 0 ]] || chown root:root "$work/images.tar.gz"

(cd "$work" && sha256sum --check --strict --status release.sha256) \
    || stage_die "La suma SHA-256 del paquete no coincide: transferencia dañada o alterada."

release=$DL_ROOT/releases/$sha
rm -rf "$release.new"
install -d -m 0755 "$release.new"
tar -xzf "$work/release.tar.gz" -C "$release.new" --no-same-owner
for required in deploy/remote/apply.sh deploy/remote/lib.sh deploy/settings.list docker-compose.yml; do
    [[ -f $release.new/$required ]] || stage_die "El paquete no contiene $required."
done
printf '%s\n' "$sha" >"$release.new/.release-sha"
rm -rf "$release"
mv "$release.new" "$release"

# apply.sh lee los ajustes y el directorio del paquete; deploy.env pasa a un
# archivo de root que sobrevive a la limpieza de $work.
settings=$DL_ROOT/state/incoming-$sha.env
install -m 0600 "$work/deploy.env" "$settings"
images=$DL_ROOT/state/images-$sha.tar.gz
mv -f "$work/images.tar.gz" "$images"

export DL_INCOMING_ENV=$settings
export DL_INCOMING_IMAGES=$images
export DL_INCOMING_DIR=$incoming
trap - EXIT
rm -rf "$work"
exec /bin/bash "$release/deploy/remote/apply.sh" "$sha" </dev/null
