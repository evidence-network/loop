#!/usr/bin/env bash
# chrome_screenshot.sh OUT CHROME ARGS...: run a headless CHROME that writes its screenshot to OUT, and judge it by the
# file. Headless Chrome on macOS can write the whole screenshot and then exit non-zero from its teardown watchdog
# (loop#722): a PNG that ends in its IEND chunk and is over 20000 bytes passes whatever Chrome's exit code; any other
# file fails, a zero exit included.
set -uo pipefail
out=$1 chrome=$2
shift 2
rm -f "$out" || exit 1 # an old file that stays would pass for this run's
rc=0
"$chrome" "$@" --screenshot="$out" || rc=$?
if [ -f "$out" ] && [ "$(wc -c < "$out")" -gt 20000 ] &&
  [ "$(head -c 8 "$out" | od -An -tx1 | tr -d ' \n')" = 89504e470d0a1a0a ] &&
  [ "$(tail -c 12 "$out" | od -An -tx1 | tr -d ' \n')" = 0000000049454e44ae426082 ]; then
  [ "$rc" = 0 ] || echo "chrome_screenshot: Chrome exited $rc after writing a complete screenshot: $out" >&2
  exit 0
fi
echo "chrome_screenshot: no complete screenshot at $out (Chrome exited $rc)" >&2
exit 1
