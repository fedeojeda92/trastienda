#!/usr/bin/env bash
# Public demo from this machine (no hosting needed):
#   1. builds and starts db + erp + api with the production images,
#   2. waits until the API is ready,
#   3. opens a Cloudflare Quick Tunnel to the API only (port 8000).
# Ctrl+C closes the tunnel (the URL stops working). `make down` stops the containers.
set -euo pipefail
cd "$(dirname "$0")/.."

[ -f .env ] || { echo "Falta .env (cp .env.example .env y completa los secretos)"; exit 1; }
if grep -qE '^(DEMO_PASSWORD=demo-password|SESSION_SECRET=change-me|DEMO_CHANNEL_KEY_SUMINISTROS_BAHIA=dev-channel-bahia)$' .env; then
  echo "Hay secretos de ejemplo en .env: genera valores reales antes de exponer la demo."; exit 1
fi
command -v cloudflared >/dev/null || { echo "Instala cloudflared: https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/"; exit 1; }

docker compose --profile all up -d --build --wait
for _ in $(seq 1 30); do
  curl -sf localhost:8000/ready >/dev/null && break
  sleep 1
done
curl -sf localhost:8000/ready >/dev/null || { echo "La API no está lista: docker compose logs api"; exit 1; }

echo "Abriendo el túnel. Busca la línea https://….trycloudflare.com y entra a /panel"
exec cloudflared tunnel --no-autoupdate --url http://localhost:8000
