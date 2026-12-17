#!/usr/bin/env bash
# Comprueba que la versión indicada atiende tráfico real antes de dar por buena
# una actualización o un rollback.
#   verify.sh SHA
# Contenedores sanos y de esa versión; HTTPS válido con certificado de confianza
# para la IP (salvo staging); frontend; API protegida; Host y Origin ajenos
# rechazados; HTTP redirige a HTTPS. Reintenta hasta DL_VERIFY_TIMEOUT segundos.
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=lib.sh
source "$HERE/lib.sh"
DL_STEP=verify

sha=${1:?Uso: verify.sh SHA}
rid=$(release_id "$sha")
IP=$(env_file_value "$DL_CONFIG/compose.env" DATA_LENS_PUBLIC_IPV4) || die "Falta DATA_LENS_PUBLIC_IPV4."
STAGING=$(env_file_value "$DL_CONFIG/compose.env" DATA_LENS_LETSENCRYPT_STAGING || true)
TIMEOUT=${DL_VERIFY_TIMEOUT:-180}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

tls_flags=()
if [[ $STAGING == true ]]; then
    warn "Certificado de staging: no se valida la cadena de confianza (solo para pruebas)."
    tls_flags=(--insecure)
fi

# Conecta al propio host conservando IP, SNI y validación del certificado.
https() { curl -sS --max-time 15 --connect-to "$IP:443:127.0.0.1:443" "${tls_flags[@]}" "$@"; }

failure=""
fail() { failure=$1; return 1; }

check_containers() {
    local svc id info image health
    for svc in mongo backend nginx; do
        id=$(container_id "$svc")
        [[ -n $id ]] || fail "el contenedor $svc no está en ejecución" || return 1
        info=$(docker inspect -f '{{.Config.Image}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$id")
        image=${info% *}
        health=${info##* }
        [[ $health == healthy ]] || fail "el contenedor $svc no está sano ($health)" || return 1
        if [[ $svc != mongo && $image != *":$rid" ]]; then
            fail "el contenedor $svc usa $image y no la versión $rid" || return 1
        fi
    done
}

check_frontend() {
    local code
    code=$(https -D "$tmp/headers" -o "$tmp/index.html" -w '%{http_code}' "https://$IP/") \
        || fail "HTTPS en https://$IP/ falló (certificado no válido o puerto 443 inaccesible)" || return 1
    [[ $code == 200 ]] || fail "el frontend respondió HTTP $code" || return 1
    grep -q 'id="root"' "$tmp/index.html" || fail "el frontend no devolvió index.html" || return 1
    grep -iq '^content-security-policy:.*connect-src' "$tmp/headers" \
        || fail "falta la política CSP del frontend" || return 1
}

check_api() {
    local code
    code=$(https -o "$tmp/api.json" -w '%{http_code}' "https://$IP/api/v1/scans") \
        || fail "la API no respondió por HTTPS" || return 1
    [[ $code == 401 ]] || fail "la API sin sesión respondió HTTP $code (se esperaba 401)" || return 1
    grep -q AuthenticationRequired "$tmp/api.json" || fail "la API no devolvió el error de autenticación esperado" || return 1
    code=$(https -H 'Origin: https://invalid.example' -o "$tmp/origin.json" -w '%{http_code}' "https://$IP/api/v1/scans") \
        || fail "la API no respondió a un Origin ajeno" || return 1
    [[ $code == 403 ]] || fail "un Origin ajeno respondió HTTP $code (se esperaba 403)" || return 1
}

check_foreign_host() {
    local code
    code=$(https -H 'Host: invalid.example' -o /dev/null -w '%{http_code}' "https://$IP/" 2>/dev/null) || code=000
    case $code in
        000|403|404|421|444) ;;
        *) fail "un Host ajeno fue atendido (HTTP $code)" || return 1 ;;
    esac
}

check_redirect() {
    local out
    out=$(curl -sS --max-time 10 -o /dev/null -w '%{http_code} %{redirect_url}' -H "Host: $IP" http://127.0.0.1/) \
        || fail "el puerto 80 no responde" || return 1
    [[ $out == "301 https://$IP/" ]] || fail "HTTP no redirige a https://$IP/ ($out)" || return 1
}

run_checks() {
    check_containers && check_frontend && check_api && check_foreign_host && check_redirect
}

log "Verificando la versión $rid en https://$IP/ (máximo ${TIMEOUT}s)."
elapsed=0
until run_checks; do
    if ((elapsed >= TIMEOUT)); then
        warn "Verificación fallida: ${failure:-motivo desconocido}"
        exit 1
    fi
    sleep 5
    elapsed=$((elapsed + 5))
done
log "Verificación correcta: contenedores sanos, HTTPS, frontend, API y filtros de Host/Origin."
