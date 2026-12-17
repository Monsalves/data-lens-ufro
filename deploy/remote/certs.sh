#!/usr/bin/env bash
# Certificados Let's Encrypt para la IPv4 pública (perfil "shortlived", 6 días).
#
#   certs.sh prepare   crea un certificado provisional si no hay ninguno, para que
#                      Nginx pueda arrancar y responder el desafío HTTP-01
#   certs.sh ensure    emite el certificado real si falta, no coincide con la IP o
#                      el entorno (staging/production), o venció
#   certs.sh check     ensure + renovación si corresponde; lo ejecuta systemd al
#                      arrancar y cada 6 horas (data-lens-certs.timer)
#   certs.sh status    muestra el certificado instalado
#
# Certbot corre en su imagen oficial con el plugin webroot: Nginx (puerto 80)
# sirve $DL_ACME/.well-known/acme-challenge y sigue en marcha durante la emisión.
# Certbot decide cuándo renovar (a la mitad de vida en certificados de menos de
# 10 días); ejecutarlo con frecuencia no consume cupos de Let's Encrypt.
set -Eeuo pipefail

HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
# shellcheck source=lib.sh
source "$HERE/lib.sh"
DL_STEP=certs
mode=${1:-check}

cfg() { env_file_value "$DL_CONFIG/compose.env" "$1" || true; }

require_root
[[ -r $DL_CONFIG/compose.env ]] || die "Falta $DL_CONFIG/compose.env: ejecuta primero un despliegue."
IP=$(cfg DATA_LENS_PUBLIC_IPV4)
STAGING=$(cfg DATA_LENS_LETSENCRYPT_STAGING)
EMAIL=$(cfg DATA_LENS_LETSENCRYPT_EMAIL)
[[ -n $IP ]] || die "DATA_LENS_PUBLIC_IPV4 no está definido."
env_name=production
[[ $STAGING == true ]] && env_name=staging
ISSUER_FILE=$DL_LE/data-lens-issuer
expected_issuer="ip=$IP env=$env_name"

install -d -m 0700 "$DL_TLS" "$DL_LE"
install -d -m 0755 "$DL_ACME"
install -d -m 0750 "$DL_LOGS" "$DL_LOGS/letsencrypt"

# Una sola operación de certificados a la vez (despliegue y temporizador).
exec 8>"$DL_ROOT/.certs.lock"
flock -w 900 8 || die "Otra operación de certificados no terminó a tiempo."

certbot() {
    docker rm -f data-lens-certbot >/dev/null 2>&1 || true
    docker run --rm --name data-lens-certbot \
        -v "$DL_LE:/etc/letsencrypt" \
        -v "$DL_LOGS/letsencrypt:/var/log/letsencrypt" \
        -v "$DL_ACME:/var/www/acme" \
        "$DL_CERTBOT_IMAGE" "$@"
}

make_placeholder() {
    log "Creando certificado provisional autofirmado para $IP (solo para arrancar Nginx)."
    openssl req -x509 -newkey rsa:2048 -nodes -days 30 -subj "/CN=data-lens-placeholder" \
        -addext "subjectAltName=IP:$IP" \
        -keyout "$DL_TLS/privkey.pem" -out "$DL_TLS/fullchain.pem" 2>/dev/null
    chmod 600 "$DL_TLS/privkey.pem" "$DL_TLS/fullchain.pem"
    : >"$DL_TLS/.placeholder"
}

prepare() {
    if [[ ! -s $DL_TLS/fullchain.pem || ! -s $DL_TLS/privkey.pem ]]; then
        make_placeholder
    fi
}

cert_ok() {
    [[ -s $DL_TLS/fullchain.pem && -s $DL_TLS/privkey.pem && ! -e $DL_TLS/.placeholder ]] || return 1
    [[ $(cat "$ISSUER_FILE" 2>/dev/null || true) == "$expected_issuer" ]] || return 1
    openssl x509 -in "$DL_TLS/fullchain.pem" -noout -checkend 3600 >/dev/null || return 1
    local san
    san=$(openssl x509 -in "$DL_TLS/fullchain.pem" -noout -ext subjectAltName 2>/dev/null) || return 1
    [[ $san == *"IP Address:$IP"* ]]
}

# Copia el certificado vigente de Certbot hacia el directorio que lee Nginx.
# Devuelve 0 si instaló algo nuevo, 1 si ya estaba al día, 2 si Certbot no tiene uno.
install_live() {
    local live=$DL_LE/live/$IP
    [[ -r $live/fullchain.pem && -r $live/privkey.pem ]] || return 2
    if [[ -e $DL_TLS/.placeholder ]] \
        || ! cmp -s "$live/fullchain.pem" "$DL_TLS/fullchain.pem" \
        || ! cmp -s "$live/privkey.pem" "$DL_TLS/privkey.pem"; then
        install -m 600 "$live/privkey.pem" "$DL_TLS/privkey.pem.new"
        install -m 600 "$live/fullchain.pem" "$DL_TLS/fullchain.pem.new"
        mv -f "$DL_TLS/privkey.pem.new" "$DL_TLS/privkey.pem"
        mv -f "$DL_TLS/fullchain.pem.new" "$DL_TLS/fullchain.pem"
        rm -f "$DL_TLS/.placeholder"
        return 0
    fi
    return 1
}

wait_for_nginx() {
    local waited=0 limit=${DL_WAIT_NGINX:-120}
    until [[ -n $(container_id nginx) ]]; do
        ((waited < limit)) || die "Nginx no está en ejecución; Let's Encrypt no puede validar el puerto 80."
        sleep 3
        waited=$((waited + 3))
    done
}

ensure() {
    prepare
    if cert_ok; then
        install_live || true
        log "Certificado válido para $IP ($env_name)."
        return 0
    fi
    wait_for_nginx
    if [[ -d $DL_LE/live/$IP && $(cat "$ISSUER_FILE" 2>/dev/null || true) != "$expected_issuer" ]]; then
        log "El certificado existente pertenece a otra IP o entorno; se reemplaza."
        certbot delete --cert-name "$IP" --non-interactive
    fi
    if [[ -d $DL_LE/live/$IP ]]; then
        log "Renovando el certificado vencido o inválido de $IP."
        certbot renew --cert-name "$IP" --force-renewal --non-interactive --no-random-sleep-on-renew
    else
        log "Solicitando certificado Let's Encrypt ($env_name) para la IP $IP."
        local -a args=(certonly --non-interactive --agree-tos --preferred-profile shortlived
                       --webroot --webroot-path /var/www/acme --ip-address "$IP")
        if [[ -n $EMAIL ]]; then args+=(--email "$EMAIL"); else args+=(--register-unsafely-without-email); fi
        [[ $STAGING == true ]] && args+=(--staging)
        certbot "${args[@]}" || die "Let's Encrypt no emitió el certificado. Comprueba que el puerto 80 sea alcanzable desde Internet en $IP y que la IP sea pública."
    fi
    install_live || die "Certbot terminó sin dejar un certificado utilizable para $IP."
    printf '%s\n' "$expected_issuer" >"$ISSUER_FILE"
    cert_ok || die "El certificado instalado no cumple las comprobaciones (vigencia/IP)."
    reload_nginx
    log "Certificado instalado para $IP ($env_name)."
}

renew() {
    [[ -d $DL_LE/live/$IP ]] || return 0
    local status=0
    certbot renew --non-interactive --no-random-sleep-on-renew || status=$?
    if install_live; then
        reload_nginx
    fi
    return "$status"
}

status() {
    [[ -s $DL_TLS/fullchain.pem ]] || die "No hay certificado instalado."
    [[ -e $DL_TLS/.placeholder ]] && warn "El certificado instalado es el provisional autofirmado."
    openssl x509 -in "$DL_TLS/fullchain.pem" -noout -subject -issuer -dates -ext subjectAltName
}

case "$mode" in
    prepare) prepare ;;
    ensure) ensure ;;
    check)
        # Si hay un despliegue en curso, el propio despliegue gestiona el certificado.
        exec 9>"$DL_ROOT/.deploy.lock"
        if ! flock -n 9; then
            log "Hay un despliegue en curso; se omite la comprobación."
            exit 0
        fi
        ensure
        renew
        ;;
    status) status ;;
    *) die "Uso: certs.sh prepare|ensure|check|status" ;;
esac
