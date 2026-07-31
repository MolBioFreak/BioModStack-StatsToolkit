#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'EOF'
Usage: accept-stats-toolkit-recovery.sh --execute --image sha256:<64hex> \
  --source-revision <40hex> --api-port <port> --restore-port <port>

Runs an isolated force-replacement persistence check, creates a sealed backup,
restores it through a separate Compose project, and verifies the restored API.
Both projects and every acceptance volume are removed on success or failure.
EOF
}

execute=0
image=""
source_revision=""
api_port=""
restore_port=""
while (($#)); do
  case "$1" in
    --execute) execute=1; shift ;;
    --image) image="${2:-}"; shift 2 ;;
    --source-revision) source_revision="${2:-}"; shift 2 ;;
    --api-port) api_port="${2:-}"; shift 2 ;;
    --restore-port) restore_port="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
done

[[ "$execute" == 1 ]] || { echo "refusing side effects without --execute" >&2; exit 2; }
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]] || { echo "image must be an exact lowercase sha256 ID" >&2; exit 2; }
[[ "$source_revision" =~ ^[0-9a-f]{40}$ ]] || { echo "source revision must be exact lowercase 40-hex" >&2; exit 2; }
[[ "$api_port" =~ ^[0-9]{2,5}$ && "$restore_port" =~ ^[0-9]{2,5}$ ]] || { echo "bounded loopback ports are required" >&2; exit 2; }
((api_port >= 1024 && api_port <= 65535 && restore_port >= 1024 && restore_port <= 65535 && api_port != restore_port)) || { echo "ports must be distinct unprivileged ports" >&2; exit 2; }

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)
base_file="$root/compose.stats-toolkit.yml"
restore_file="$root/compose.stats-toolkit.recovery-acceptance.yml"
run_id="${BMS_STATS_ACCEPT_RUN_ID:-$(date -u +%Y%m%d%H%M%S)-$$}"
[[ "$run_id" =~ ^[a-zA-Z0-9_-]+$ ]] || { echo "invalid acceptance run ID" >&2; exit 2; }
project="bms-stats-accept-${run_id}"
restore_project="${project}-restore"
backup_volume="${project}_bms_stats_toolkit_backups"
active_volume="${project}_bms_stats_toolkit_state"
restore_volume="${restore_project}_restore_state"
api_base="http://127.0.0.1:${api_port}"
restore_base="http://127.0.0.1:${restore_port}"

export BMS_STATS_IMAGE_REFERENCE="$image"
export BMS_STATS_SOURCE_REVISION="$source_revision"
export BMS_STATS_IMAGE_DIGEST="$image"
export BMS_STATS_API_PORT="$api_port"
export BMS_STATS_BACKUP_VOLUME="$backup_volume"
export BMS_STATS_RESTORE_VOLUME="$restore_volume"
export BMS_STATS_RESTORE_PORT="$restore_port"
export BMS_STATS_RESTORE_BIND_ADDRESS=127.0.0.1

base=(docker compose -p "$project" -f "$base_file")
restore=(docker compose -p "$restore_project" -f "$restore_file")

cleanup() {
  local status=$?
  trap - EXIT INT TERM
  "${restore[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
  "${base[@]}" down --volumes --remove-orphans >/dev/null 2>&1 || true
  exit "$status"
}
trap cleanup EXIT INT TERM

wait_ready() {
  local endpoint=$1
  local attempt
  for attempt in 1 2 3 4 5 6 7 8 9 10; do
    if curl -fsS --max-time 3 "$endpoint/health/ready" >/dev/null; then
      return 0
    fi
    sleep 1
  done
  echo "readiness did not converge at bounded loopback endpoint" >&2
  return 1
}

json_field() {
  python3 -c 'import json,sys; value=json.load(sys.stdin).get(sys.argv[1]); assert isinstance(value,str) and value; print(value)' "$1"
}

"${base[@]}" config --quiet
if docker volume inspect "$restore_volume" >/dev/null 2>&1; then
  echo "restore volume already exists; refusing non-fresh target" >&2
  exit 1
fi

"${base[@]}" up -d --no-build bms-stats-toolkit-api
wait_ready "$api_base"
before_container=$("${base[@]}" ps -q bms-stats-toolkit-api)
[[ -n "$before_container" ]] || { echo "isolated API container identity missing" >&2; exit 1; }

marker_json=$(curl -fsS --max-time 5 -X POST -H 'Content-Type: application/json' \
  -d '{"name":"recovery-acceptance-marker"}' "$api_base/api/v1/workspaces")
marker_id=$(printf '%s' "$marker_json" | json_field workspace_id)

"${base[@]}" up -d --no-build --force-recreate bms-stats-toolkit-api
wait_ready "$api_base"
after_container=$("${base[@]}" ps -q bms-stats-toolkit-api)
[[ -n "$after_container" && "$after_container" != "$before_container" ]] || {
  echo "force replacement did not produce a new container identity" >&2
  exit 1
}

persisted=$(curl -fsS --max-time 5 "$api_base/api/v1/workspaces/$marker_id")
printf '%s' "$persisted" | python3 -c '
import json,sys
row=json.load(sys.stdin)
assert row["workspace_id"]==sys.argv[1]
assert row["name"]=="recovery-acceptance-marker"
' "$marker_id"

backup_json=$(curl -fsS --max-time 30 -X POST "$api_base/api/v1/admin/backups")
export BMS_STATS_BACKUP_ID
BMS_STATS_BACKUP_ID=$(printf '%s' "$backup_json" | json_field backup_id)
"${base[@]}" stop bms-stats-toolkit-api

"${restore[@]}" config --quiet
"${restore[@]}" up --abort-on-container-exit --exit-code-from recovery-restore recovery-restore
mounts=$(docker inspect --format '{{json .Mounts}}' "${restore_project}-recovery-restore-1")
printf '%s' "$mounts" | python3 -c '
import json,sys
mounts=json.load(sys.stdin)
by_target={item["Destination"]:item for item in mounts}
assert by_target["/backup"]["RW"] is False
assert by_target["/restore"]["RW"] is True
assert all(item.get("Name")!=sys.argv[1] for item in mounts)
assert by_target["/backup"].get("Name")==sys.argv[2]
assert by_target["/restore"].get("Name")==sys.argv[3]
' "$active_volume" "$backup_volume" "$restore_volume"

"${restore[@]}" up -d --no-deps recovery-api
wait_ready "$restore_base"
restored=$(curl -fsS --max-time 5 "$restore_base/api/v1/workspaces/$marker_id")
printf '%s' "$restored" | python3 -c '
import json,sys
row=json.load(sys.stdin)
assert row["workspace_id"]==sys.argv[1]
assert row["name"]=="recovery-acceptance-marker"
' "$marker_id"

echo "acceptance passed: force replacement persisted and isolated restore served verified state"
