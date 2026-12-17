#!/usr/bin/env bash
# Garantiza 2 GiB de swap persistente. La instancia tiene 2 GB de RAM y ejecuta
# MongoDB, el backend y Nginx; el swap evita que el kernel mate procesos ante un pico.
# Idempotente: si ya hay swap suficiente no hace nada, y repetirlo no duplica la
# entrada de /etc/fstab ni recrea el archivo.
#
#   swap.sh
#
# Ganchos para pruebas (en la instancia se usan los valores por defecto):
#   DL_SWAPFILE=/swapfile  DL_SWAP_MB=2048  DL_FSTAB=/etc/fstab
#   DL_PROC_SWAPS=/proc/swaps  DL_SYSCTL_DIR=/etc/sysctl.d
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=lib.sh
source "$HERE/lib.sh"
DL_STEP=swap
require_root

swapfile=${DL_SWAPFILE:-/swapfile}
size_mb=${DL_SWAP_MB:-2048}
fstab=${DL_FSTAB:-/etc/fstab}
proc_swaps=${DL_PROC_SWAPS:-/proc/swaps}
sysctl_dir=${DL_SYSCTL_DIR:-/etc/sysctl.d}
need_kb=$((size_mb * 1024))

total_swap_kb() { awk 'NR > 1 {total += $3} END {print total + 0}' "$proc_swaps"; }
swapfile_active() { awk -v path="$swapfile" 'NR > 1 && $1 == path {found = 1} END {exit !found}' "$proc_swaps"; }

create_swapfile() {
    log "Creando $swapfile de ${size_mb} MiB."
    if ! fallocate -l "${size_mb}M" "$swapfile" 2>/dev/null; then
        # Sistemas de archivos sin fallocate para swap: se escribe el archivo completo.
        dd if=/dev/zero of="$swapfile" bs=1M count="$size_mb" status=none
    fi
    chmod 600 "$swapfile"
    mkswap "$swapfile" >/dev/null
}

if swapfile_active; then
    log "$swapfile ya está activo."
elif (($(total_swap_kb) >= need_kb)); then
    log "Ya hay $(($(total_swap_kb) / 1024)) MiB de swap activo; no se crea otro."
    exit 0
else
    # Un archivo menor al necesario (p. ej. una ejecución interrumpida) se recrea.
    if [[ -e $swapfile && $(stat -c %s "$swapfile") -lt $((size_mb * 1048576)) ]]; then
        warn "$swapfile existe pero es más pequeño de lo necesario; se recrea."
        rm -f -- "$swapfile"
    fi
    [[ -e $swapfile ]] || create_swapfile
    chmod 600 "$swapfile"
    # Tras un reinicio sin fstab el archivo existe pero no está activo; si falta la
    # firma de swap (creación interrumpida), se vuelve a formatear una vez.
    swapon "$swapfile" 2>/dev/null || { mkswap "$swapfile" >/dev/null && swapon "$swapfile"; }
    log "Swap activado: $(($(total_swap_kb) / 1024)) MiB en total."
fi

# Persistencia: se activa en cada arranque.
entry="$swapfile none swap sw 0 0"
if ! grep -Eq "^[[:space:]]*${swapfile}[[:space:]]+none[[:space:]]+swap([[:space:]]|$)" "$fstab" 2>/dev/null; then
    printf '%s\n' "$entry" >>"$fstab"
    log "Entrada añadida a $fstab."
fi

# El swap solo debe absorber picos, no sustituir a la RAM.
install -d -m 0755 "$sysctl_dir"
printf 'vm.swappiness=10\n' >"$sysctl_dir/99-data-lens.conf"
sysctl -q -p "$sysctl_dir/99-data-lens.conf" >/dev/null 2>&1 || warn "No se pudo aplicar vm.swappiness ahora; se aplicará en el próximo arranque."
