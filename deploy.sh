#!/usr/bin/env bash
# Pull latest code and (re)deploy via docker compose.
# Usage: ./deploy.sh   (run on the server, inside the repo)
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

echo "==> Pulling latest code"
git pull --ff-only

if [ ! -f .env ]; then
    echo "==> ERROR: .env not found in $(pwd) — copy .env.example and fill it in." >&2
    exit 1
fi

echo "==> Building new image"
docker compose build

echo "==> Restarting"
docker compose up -d --remove-orphans

echo "==> Cleaning up dangling images"
docker image prune -f

echo "==> Done. Current status:"
docker compose ps
