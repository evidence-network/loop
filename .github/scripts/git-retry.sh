#!/usr/bin/env bash
# git-retry.sh <command...>: run a command that reaches github.com with bounded retries (loop#648).
#
# loop's CI failed on transient github.com timeouts in `git ls-remote` (scripts/resolve_deps.py) and in the
# tool builds' `git fetch`. This runs the same command up to three times, sleeping 15 s then 45 s between
# attempts, and exits with the last attempt's status. It retries any nonzero status, so a permanent error
# (a bad pin, a missing ref) still fails, after three attempts. The arguments are passed through unchanged,
# so what is resolved and fetched is exactly what the command asks for. The pattern is evidencebook's
# .github/scripts/pip-install-retry.sh (action-state-group/evidencebook#2144), generic instead of pip.
#
# GIT_HTTP_LOW_SPEED_LIMIT/TIME make git give up on a transfer that moves under 1000 bytes/s for 60 s, so a
# stalled attempt costs about a minute instead of five.
#
# GIT_RETRY_SLEEPS (space-separated seconds between attempts, default "15 45") lets the tests run without
# waiting. GIT_RETRY_BUFFER_STDOUT=1 holds each attempt's stdout and writes only the last attempt's, so a
# failed attempt's partial output never reaches the caller (the git shim sets it).
set -euo pipefail

read -r -a sleeps <<<"${GIT_RETRY_SLEEPS:-15 45}"
export GIT_HTTP_LOW_SPEED_LIMIT=${GIT_HTTP_LOW_SPEED_LIMIT:-1000}
export GIT_HTTP_LOW_SPEED_TIME=${GIT_HTTP_LOW_SPEED_TIME:-60}

buf=""
if [ "${GIT_RETRY_BUFFER_STDOUT:-}" = 1 ]; then
  buf=$(mktemp)
  trap 'rm -f "$buf"' EXIT
fi

attempts=$((${#sleeps[@]} + 1))
status=0
for ((i = 1; i <= attempts; i++)); do
  status=0
  if [ -n "$buf" ]; then
    "$@" >"$buf" || status=$?
    # Only the attempt that ends the loop (it passed, or it was the last) is written out.
    if ((status == 0 || i == attempts)); then cat "$buf"; fi
  else
    "$@" || status=$?
  fi
  if ((status == 0)); then
    exit 0
  fi
  echo "git-retry: attempt $i of $attempts failed with status $status: $*" >&2
  if ((i < attempts)); then
    echo "git-retry: retrying in ${sleeps[i - 1]} s" >&2
    sleep "${sleeps[i - 1]}"
  fi
done
exit "$status"
