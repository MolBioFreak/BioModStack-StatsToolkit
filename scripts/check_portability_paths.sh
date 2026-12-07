#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_ROOT}"

failed=0

check_tracked_pattern() {
  local description="$1"
  local pattern="$2"
  shift 2
  local matches
  matches="$(git grep -I -n -P -e "${pattern}" -- . ':!scripts/check_portability_paths.sh' "$@" || true)"
  if [[ -n "${matches}" ]]; then
    echo "FAIL: ${description}"
    echo "${matches}"
    echo
    return 1
  fi
  return 0
}

if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  check_tracked_pattern "Home directory of a real account (use \$HOME or /home/example)." \
    '(?<!://)(?<![A-Za-z0-9._-])/home/(?!(?:example|ubuntu|user|runner|private|framework|fixture|secret|operator|biomodstack|reference|john|attacker)(?![a-z0-9_-]))[a-z_][a-z0-9_-]*+(?=/|[\x27"\s;:,)}\]]|$)' || failed=1
  check_tracked_pattern "macOS home directory of a real account (use \$HOME or /Users/example)." \
    '(?<!://)(?<![A-Za-z0-9._-])/Users/(?!(?:example|user|runner|shared)(?![A-Za-z0-9_.-]))[A-Za-z_][A-Za-z0-9_.-]*+/' || failed=1
  check_tracked_pattern "Site mount point (use neutral container/data mount paths)." \
    '/mnt/(?!(seed|private)\b)[A-Za-z0-9_-]+' || failed=1
  check_tracked_pattern "Real tailnet name (use node.example.ts.net)." \
    '\b(?!node\.example\.|lab\.tail1234\.)[A-Za-z0-9-]+\.[A-Za-z0-9-]+\.ts\.net\b' || failed=1
  check_tracked_pattern "Real tailnet address (use 100.64.0.x)." \
    '(?<![\d.])100\.(?!64\.0\.|100\.100\.100)(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}(?![\d.])' \
    ':!*.lock' ':!*lock.json' ':!*requirements*.txt' || failed=1
  check_tracked_pattern "Pytest temp path naming a real account." 'pytest-of-(?!user\b)[a-z]' || failed=1
  check_tracked_pattern "Local agent scratch or gateway reference." \
    '/\.hermes/|hermes-gateway\.service' || failed=1
  check_tracked_pattern "Tracked private key or provider token." \
    '-----BEGIN (?:RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----|\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,}|(?:AKIA|ASIA)[A-Z0-9]{16})\b' || failed=1

  # Reject tracked .hermes files, local DBs, or private .env files
  bad_paths="$(git ls-files | grep -P '(^|/)\.hermes/|(^|/)\.env($|\.(?!example$|sample$|template$))|\.(db|sqlite|sqlite3|duckdb)(-(shm|wal|journal))?$' || true)"
  if [[ -n "${bad_paths}" ]]; then
    echo "FAIL: Forbidden local state/environment/database paths tracked in git:"
    echo "${bad_paths}"
    echo
    failed=1
  fi
fi

if [[ "${failed}" -ne 0 ]]; then
  echo "Portability and hygiene check failed."
  exit 1
fi

echo "Portability and hygiene check passed."
