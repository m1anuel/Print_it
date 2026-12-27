#!/bin/bash
# Installer/updater for the container and its deployment template.
set -euo pipefail

IMAGE="${IMAGE:-ghcr.io/m1anuel/print_it:latest}"
TEMPLATE_URL="${TEMPLATE_URL:-https://raw.githubusercontent.com/m1anuel/Print_it/main/print_it.xml}"
TEMPLATE_DIR="${TEMPLATE_DIR:-/boot/config/plugins/dockerMan/templates-user}"
NAME="${NAME:-Print_it}"
INBOX_DIR="${INBOX_DIR:-/mnt/user/Print}"
WEBUI_PORT="${WEBUI_PORT:-8080}"

# Install or update the deployment template when the host provides a template directory.
if mkdir -p "$TEMPLATE_DIR" 2>/dev/null && curl -fsSL "$TEMPLATE_URL" -o "$TEMPLATE_DIR/my-${NAME}.xml" 2>/dev/null; then
  tmp="$TEMPLATE_DIR/my-${NAME}.xml.tmp"
  sed -E \
    -e "/<WebUI>/ s#:[0-9]+/#:${WEBUI_PORT}/#" \
    -e "/Target=\"WEBUI_PORT\"/ s#>([0-9]+)<#>${WEBUI_PORT}<#" \
    "$TEMPLATE_DIR/my-${NAME}.xml" > "$tmp" && mv "$tmp" "$TEMPLATE_DIR/my-${NAME}.xml"
  echo "Deployment template installed: $TEMPLATE_DIR/my-${NAME}.xml"
else
  echo "Deployment template not installed (template directory unavailable)."
fi

mkdir -p "$INBOX_DIR"
docker pull "$IMAGE"
docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d \
  --name "$NAME" \
  --restart unless-stopped \
  --network host \
  --label "net.unraid.docker.managed=dockerman" \
  --label "net.unraid.docker.webui=http://[IP]:${WEBUI_PORT}/" \
  --label "net.unraid.docker.icon=https://raw.githubusercontent.com/m1anuel/Print_it/main/icon.png" \
  -e "WEBUI_PORT=${WEBUI_PORT}" \
  -v "${INBOX_DIR}:/inbox" \
  "$IMAGE"
echo "Container updated from ${IMAGE}."
echo "Web UI: http://<host-ip>:${WEBUI_PORT}/"
