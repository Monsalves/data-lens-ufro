#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
umask 077

python=.venv/bin/python
if [[ -z "${DATA_LENS_MONGO_URI:-}" ]]; then
    state_dir="$(pwd -P)/.data-lens-local"
    socket="$state_dir/mongo.sock"
    install -d -m 700 "$state_dir" "$state_dir/mongo"
    DATA_LENS_MONGO_URI="$($python -c 'import sys; from urllib.parse import quote; print("mongodb://" + quote(sys.argv[1], safe=""))' "$socket")"
    export DATA_LENS_MONGO_URI

    if ! "$python" - <<'PY'
import os
from pymongo import MongoClient
from pymongo.errors import PyMongoError

try:
    with MongoClient(os.environ['DATA_LENS_MONGO_URI'], serverSelectionTimeoutMS=800) as client:
        client.admin.command('ping')
except PyMongoError:
    raise SystemExit(1)
PY
    then
        mongod --bind_ip "$socket" --port 27028 --filePermissions 0700 \
            --dbpath "$state_dir/mongo" --logpath "$state_dir/mongod.log" \
            --pidfilepath "$state_dir/mongod.pid" --fork
    fi
fi

export DATA_LENS_LOCAL_PROFILES=1
export DATA_LENS_BEDROCK_ALLOW_SAME_PRINCIPAL_LOCAL="${DATA_LENS_BEDROCK_ALLOW_SAME_PRINCIPAL_LOCAL:-1}"
# El laboratorio experimental solo se habilita si se pasa DATA_LENS_LOCAL_LAB=1 en desarrollo local.
export DATA_LENS_LOCAL_LAB="${DATA_LENS_LOCAL_LAB:-0}"
# Set an empty value to use only Knowledge MCP, or supply an allowlisted stdio configuration.
export DATA_LENS_DOCUMENTATION_MCP_STDIO="${DATA_LENS_DOCUMENTATION_MCP_STDIO-default}"
exec "$python" -m uvicorn backend.api.integration_api:app --host 127.0.0.1 \
    --port "${DATA_LENS_HTTP_PORT:-8830}" --workers 1 --no-proxy-headers --no-access-log
