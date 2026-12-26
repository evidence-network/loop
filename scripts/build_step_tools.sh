#!/usr/bin/env bash
# Build every step's tools (steps/*.setup.sh) at the commits LOOP_DEPS names; loop.yml and drivers.yml both run this.
# Every setup runs, so one run names all the broken ones; the exit is 1 when any failed.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
failed=()
for s in steps/*.setup.sh; do
  [ -e "$s" ] || continue
  echo "::group::$s"
  bash "$s" || failed+=("$s")
  echo "::endgroup::"
done
[ "${#failed[@]}" = 0 ] || { echo "build_step_tools: failed: ${failed[*]}" >&2; exit 1; }
