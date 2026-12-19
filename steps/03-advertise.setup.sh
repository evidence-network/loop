#!/usr/bin/env bash
# Step 03 Advertise signs and verifies with the openssl command (Ed25519, 3.0
# or later) and publishes with git, both from the runner's base image; this
# checks they are there. It verifies the stapled history_card/1 with the
# capsule-cli versions.lock pins, which steps/capsule-cli.setup.sh builds. capsule-cli has no built-in Standard History check, so a
# standard_history/1 staple is verified with the capsulectl-book plugin it finds in a user plugin root of the run's own HOME (scripts/staple_verify.py,
# loop#650): steps/12-join.setup.sh builds it into $LOOP_TOOLS/bin (with 01-seal.setup.sh's cross_language, which the step 12 tests that then run need, as step 04 does).
set -euo pipefail
command -v git >/dev/null || { echo "03-advertise: git is missing" >&2; exit 1; }
command -v openssl >/dev/null || { echo "03-advertise: openssl is missing" >&2; exit 1; }
v=$(openssl version | awk '{print $2}')
case "$v" in
  [3-9].*) ;;
  *) echo "03-advertise: openssl $v has no Ed25519 pkeyutl -rawin; 3.0 or later is needed" >&2; exit 1 ;;
esac
echo "03-advertise: openssl $v, $(git --version)"
here="$(cd "$(dirname "$0")" && pwd)"
"$here/capsule-cli.setup.sh"
"$here/12-join.setup.sh"
exec "$here/01-seal.setup.sh"
