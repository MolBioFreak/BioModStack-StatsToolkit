#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'EOF'
Usage: deploy-stats-toolkit.sh --execute [--project NAME] [--api-port PORT] [--api-only] [--compose-override FILE]

Builds the reviewed clean checkout with its exact source revision embedded in the
API image, inspects the exact image ID, starts only that immutable image, and
verifies running-container and API-reported deployment identity. The default
starts the full Compose stack (API and web UI); --api-only is for isolated API use.
EOF
}

execute=0
project=""
api_port=18181
api_only=0
compose_override=""
while (($#)); do
  case "$1" in
    --execute) execute=1; shift ;;
    --project) project="${2:-}"; shift 2 ;;
    --api-port) api_port="${2:-}"; shift 2 ;;
    --api-only) api_only=1; shift ;;
    --compose-override) compose_override="${2:?missing override file}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

[[ "$execute" == 1 ]] || { echo "refusing side effects without --execute" >&2; exit 2; }
[[ -z "$project" || "$project" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || {
  echo "project must use lowercase Compose-safe characters" >&2
  exit 2
}
[[ "$api_port" =~ ^[0-9]{2,5}$ ]] && ((api_port >= 1024 && api_port <= 65535)) || {
  echo "API port must be an unprivileged TCP port" >&2
  exit 2
}

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
compose_file="$root/compose.stats-toolkit.yml"
if ! candidate_status=$(git -C "$root" status --porcelain --untracked-files=all); then
  echo "unable to establish deployment candidate cleanliness" >&2
  exit 1
fi
if [[ -n "$candidate_status" ]]; then
  echo "refusing a dirty deployment candidate" >&2
  exit 1
fi
source_revision=$(git -C "$root" rev-parse --verify 'HEAD^{commit}')
[[ "$source_revision" =~ ^[0-9a-f]{40}$ ]] || {
  echo "source revision is not exact lowercase 40-hex" >&2
  exit 1
}

compose=(docker compose)
if [[ -n "$project" ]]; then
  compose+=(-p "$project")
fi
compose+=(-f "$compose_file")
if [[ -n "$compose_override" ]]; then
  [[ -f "$compose_override" ]] || { echo "missing Compose override" >&2; exit 2; }
  compose+=(-f "$compose_override")
fi
image_tag=bms-stats-toolkit-api:local
export BMS_STATS_SOURCE_REVISION="$source_revision"
export BMS_STATS_IMAGE_REFERENCE="$image_tag"
export BMS_STATS_API_PORT="$api_port"

# Compose cannot render before the exact runtime digest exists. Build the API
# directly, then render Compose with the inspected digest (never a placeholder).
docker build --build-arg BMS_STATS_SOURCE_REVISION -f "$root/docker/stats-toolkit-api.Dockerfile" -t "$image_tag" "$root"
if ((!api_only)); then
  docker build -f "$root/docker/stats-toolkit-web.Dockerfile" -t bms-stats-toolkit-web:local "$root"
fi

image_id=$(docker image inspect --format '{{.Id}}' "$image_tag")
[[ "$image_id" =~ ^sha256:[0-9a-f]{64}$ ]] || {
  echo "built API image identity is not exact lowercase sha256" >&2
  exit 1
}
image_source=$(docker image inspect \
  --format '{{ index .Config.Labels "org.opencontainers.image.revision" }}' \
  "$image_id")
[[ "$image_source" == "$source_revision" ]] || {
  echo "built API image source label mismatch" >&2
  exit 1
}

export BMS_STATS_IMAGE_REFERENCE="$image_id"
export BMS_STATS_IMAGE_DIGEST="$image_id"
"${compose[@]}" config --quiet
if ((api_only)); then
  "${compose[@]}" up -d --no-build bms-stats-toolkit-api
else
  "${compose[@]}" up -d --no-build
fi

container_id=$("${compose[@]}" ps -q bms-stats-toolkit-api)
[[ -n "$container_id" ]] || {
  echo "running API container identity missing" >&2
  exit 1
}
running_image=$(docker inspect --format '{{.Image}}' "$container_id")
[[ "$running_image" == "$image_id" ]] || {
  echo "running container image identity mismatch" >&2
  exit 1
}

api_base="http://127.0.0.1:${api_port}"
ready=0
for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
  if curl -fsS --max-time 3 "$api_base/health/ready" >/dev/null; then
    ready=1
    break
  fi
  sleep 1
done
((ready == 1)) || {
  echo "API readiness did not converge" >&2
  exit 1
}

capabilities=$(curl -fsS --max-time 5 "$api_base/api/v1/capabilities")
printf '%s' "$capabilities" | python3 -c '
import json
import sys
payload = json.load(sys.stdin)
expected = {"source_revision": sys.argv[1], "image_digest": sys.argv[2]}
if payload.get("deployment") != expected:
    raise SystemExit("API deployment identity mismatch")
' "$source_revision" "$image_id"

printf 'deployment passed: source=%s image=%s container=%s\n' \
  "$source_revision" "$image_id" "$container_id"
