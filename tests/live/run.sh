#!/usr/bin/env bash
# The bridge image against a real homeserver (tuwunel). Only Discord is a stand-in, inside live.py.
# Usage: tests/live/run.sh <bridge image>
set -euo pipefail
IMAGE="${1:?usage: run.sh <bridge image>}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
N="bridge-live-$$"
HOMESERVER="${HOMESERVER_IMAGE:-ghcr.io/matrix-construct/tuwunel:v1.7.0}"
T="$(mktemp -d)"
trap 'docker rm -f "$N-hs" "$N-br" >/dev/null 2>&1 || true; docker network rm "$N" >/dev/null 2>&1 || true; rm -rf "$T"' EXIT
mkdir "$T/appservices"; chmod 755 "$T" "$T/appservices"
python3 "$HERE/../../scripts/registration.py" http://hugmesh-discord-bridge:8080 discordbridge live-as-token live-hs-token > "$T/appservices/bridge.yaml"
docker network create "$N" >/dev/null
docker run -d --name "$N-hs" --network "$N" --network-alias tuwunel --tmpfs /var/lib/tuwunel -v "$T/appservices:/appservices:ro" \
  -e TUWUNEL_SERVER_NAME=live.test -e TUWUNEL_DATABASE_PATH=/var/lib/tuwunel -e TUWUNEL_ADDRESS=0.0.0.0 -e TUWUNEL_PORT=8008 \
  -e TUWUNEL_NEW_USER_DISPLAYNAME_SUFFIX= -e TUWUNEL_APPSERVICE_DIR=/appservices -e TUWUNEL_ALLOW_FEDERATION=false -e TUWUNEL_ALLOW_REGISTRATION=true \
  -e TUWUNEL_YES_I_AM_VERY_VERY_SURE_I_WANT_AN_OPEN_REGISTRATION_SERVER_PRONE_TO_ABUSE=true "$HOMESERVER" >/dev/null
rc=0
docker run --name "$N-br" --network "$N" --network-alias hugmesh-discord-bridge -v "$HERE:/live:ro" --entrypoint python "$IMAGE" /live/live.py || rc=$?
[ "$rc" = 0 ] || docker logs --tail 40 "$N-hs"
exit "$rc"
