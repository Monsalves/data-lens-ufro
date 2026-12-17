#!/usr/bin/env bash
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.."
umask 077

if [[ ! -f frontend-v4/dist/index.html ]]; then
    printf '%s\n' 'Compila el frontend conectado con npm --prefix frontend-v4 run build.' >&2
    exit 1
fi

lab_dir="$(pwd -P)/.data-lens-local/8836"
lab_socket="$lab_dir/mongo.sock"
install -d -m 700 "$lab_dir" "$lab_dir/mongo"
export DATA_LENS_MONGO_URI="$(.venv/bin/python -c 'import sys; from urllib.parse import quote; print("mongodb://" + quote(sys.argv[1], safe=""))' "$lab_socket")"
export DATA_LENS_MONGO_DATABASE=data_lens_evidence_first

if ! .venv/bin/python - <<'PY'
import os
from pymongo import MongoClient
from pymongo.errors import PyMongoError

try:
    with MongoClient(os.environ["DATA_LENS_MONGO_URI"], serverSelectionTimeoutMS=800) as client:
        client.admin.command("ping")
except PyMongoError:
    raise SystemExit(1)
PY
then
    mongod --bind_ip "$lab_socket" --port 27037 --filePermissions 0700 \
        --dbpath "$lab_dir/mongo" --logpath "$lab_dir/mongod.log" \
        --pidfilepath "$lab_dir/mongod.pid" --fork
fi

.venv/bin/python -m scripts.evidence_first.seed_lab
export DATA_LENS_HTTP_PORT=8836
export DATA_LENS_LOCAL_LAB=1
export DATA_LENS_LOCAL_AUTO_EXPORT="${DATA_LENS_LOCAL_AUTO_EXPORT:-1}"
export AWS_EC2_METADATA_DISABLED="${AWS_EC2_METADATA_DISABLED:-true}"
exec bash serve_local.sh
