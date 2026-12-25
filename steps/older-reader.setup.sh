#!/usr/bin/env bash
# Install the released capsulectl and capsulectl-book that check answers under evidence-interop/0 and /1 (steps/older_reader.py)
# into $LOOP_TOOLS/reader: the release of versions.lock's `older-reader` row, each file by the sha256 in steps/older-reader.sha256.
set -euo pipefail
exec python3 -B "$(cd "$(dirname "$0")/.." && pwd)/scripts/get_older_reader.py"
