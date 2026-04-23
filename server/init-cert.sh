#!/usr/bin/env bash
# Obtain the first Let's Encrypt certificate and wire it into nginx.

set -euo pipefail

if [[ $# -lt 2 ]]; then
  echo "Usage: $0 <domain> <email>"
  echo "Example: $0 ch-mcp.example.com admin@example.com"
  exit 1
fi

DOMAIN="$1"
EMAIL="$2"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo ">>> Stopping nginx (if running)…"
docker compose -f "$SCRIPT_DIR/docker-compose.yml" stop nginx 2>/dev/null || true

echo ">>> Requesting certificate for $DOMAIN…"
docker run --rm \
  -v "$SCRIPT_DIR/certbot/www:/var/www/certbot" \
  -v "$SCRIPT_DIR/certbot/conf:/etc/letsencrypt" \
  -p 80:80 \
  certbot/certbot certonly \
    --standalone \
    --non-interactive \
    --agree-tos \
    --email "$EMAIL" \
    -d "$DOMAIN"

echo ">>> Symlinking certificates…"
mkdir -p "$SCRIPT_DIR/certs"
ln -sf "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" "$SCRIPT_DIR/certs/fullchain.pem" 2>/dev/null || \
  cp "$SCRIPT_DIR/certbot/conf/live/$DOMAIN/fullchain.pem" "$SCRIPT_DIR/certs/fullchain.pem"
ln -sf "/etc/letsencrypt/live/$DOMAIN/privkey.pem"  "$SCRIPT_DIR/certs/privkey.pem"  2>/dev/null || \
  cp "$SCRIPT_DIR/certbot/conf/live/$DOMAIN/privkey.pem"  "$SCRIPT_DIR/certs/privkey.pem"

echo ">>> Updating nginx.conf server_name…"
sed -i "s/server_name _;/server_name $DOMAIN;/g" "$SCRIPT_DIR/nginx.conf"

echo ">>> Starting all services…"
docker compose -f "$SCRIPT_DIR/docker-compose.yml" up -d

echo ""
echo "Done! ClickHouse MCP is live at:"
echo "  https://$DOMAIN:19001/mcp"
echo ""
echo "Add to .mcp.json:"
echo '  "ch-mcp": {'
echo '    "command": "npx",'
echo '    "args": ["-y", "mcp-remote", "https://'"$DOMAIN"':19001/mcp"]'
echo '  }'
