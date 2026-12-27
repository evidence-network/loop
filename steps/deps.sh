# Sourced by the step setups: where a dependency's repository and ref come from.
#
#   dep NAME      prints "<repository> <ref>": versions.lock's row, a floating row (ref `main`) as the commit the run's
#                 dependency snapshot ($LOOP_DEPS, made once per run by scripts/resolve_deps.py) resolved it to.
#                 A floating row with no snapshot fails, naming it: a setup never falls back to an old pin.
#   dep_ref NAME  the ref alone.
#   fetch_dep REPO REF DIR   a checkout of exactly REF (a full commit, or a release tag) in DIR, kept when it is already there.
#   dep_version REF          the version a tool built from REF reports.
#
# Set ROOT before sourcing. Nothing here resolves main again: one run builds from one set of commits.
#   go_asg CMD...    a `go build` or `go install`, with ASG modules from the Go module proxy and, only for one the proxy
#                    does not have, from its repository, saying so.
dep() { python3 -B "$ROOT/steps/finding.py" pin "$1"; }
dep_ref() { local line; line=$(dep "$1") || return 1; echo "${line#* }"; }
fetch_dep() {
  local repo=$1 ref=$2 dir=$3
  command -v flock > /dev/null || { echo "fetch_dep: flock is not installed (macOS: brew install flock); the setups lock a shared checkout while they fetch it" >&2; return 1; }
  mkdir -p "$(dirname "$dir")" || return 1
  # One creation per destination at a time (builds of different drivers share these checkouts); the lock file sits beside the directory.
  (
    flock 7 || exit 1
    local spec want
    if [[ "$ref" =~ ^[0-9a-f]{40}$ ]]; then
      spec="$ref"; want="$ref"
    else  # a release tag (a fixed lock row may name one): kept as refs/tags/<tag>
      spec="+refs/tags/$ref:refs/tags/$ref"; want=$(git -C "$dir" rev-parse -q --verify "refs/tags/$ref^{commit}" 2>/dev/null || true)
    fi
    # Reused only as it was fetched: HEAD at the commit and nothing changed or added (a modified tracked file, or an untracked build.rs
    # or .cargo/config.toml, would reach the build under a commit that does not hold it). Ignored files (build outputs) do not count.
    if [ -n "$want" ] && [ "$(git -C "$dir" rev-parse HEAD 2>/dev/null || true)" = "$want" ] \
       && [ -z "$(git -C "$dir" status --porcelain 2>/dev/null)" ]; then exit 0; fi
    rm -rf "$dir"; mkdir -p "$dir"
    git -C "$dir" init -q
    git -C "$dir" fetch -q --no-tags --depth 1 "${LOOP_DEPS_BASE:-https://github.com}/$repo" "$spec" || { echo "fetch_dep: cannot fetch $repo $ref" >&2; exit 1; }
    git -C "$dir" -c advice.detachedHead=false checkout -q "FETCH_HEAD^{commit}"
  ) 7> "$dir.lock"
}
# go_asg CMD...: run a go command. The ASG repositories are public, so their modules come from the Go module proxy, under
# the checksum database, like any other: fetching actionstate from its repository instead is a clone of 3.4 GB (loop#647).
# The proxy can lag a push by minutes, or time out on a large repository, and then answers 404. Go would fall back to the
# repository without a word, so the first try leaves `direct` out of the proxy list; only when the proxy says it lacks an
# ASG module is that one repository fetched directly, with a line saying so (also on fd $LOOP_NOTICE_FD, which a caller that
# keeps this output in a log opens to the person). The checksum database cannot know a commit the proxy lacks: when it says
# so too, that repository alone goes without it (go.sum still checks what a build lists), with a line saying so. Settings are read with `go env`, so `go env -w`
# ones count, the user's are added to and never dropped, and a proxy list with no `direct` in it is left as it is.
# The module the proxy of `$2` (the list tried) said it lacks in the log `$1`: an ASG one as its repository, any other as
# its path (Go writes a capital as `!` and the small letter). Nothing when the answer is not from that list.
_go_asg_lacked() {
  local url p
  url=$(sed -nE 's#.*reading ([^ ]*)/@v/[^ ]*: (404 Not Found|410 Gone).*#\1#p' "$1" | head -n 1)
  for p in $(printf '%s' "$2" | tr ',|' '  '); do
    case $url in
      "${p%/}/"*) printf '%s\n' "${url#"${p%/}/"}" | sed 's/%21/!/g' |  # Go may print the `!` percent-encoded
        awk '{ o = ""; for (i = 1; i <= length($0); i++) { c = substr($0, i, 1); if (c == "!") c = toupper(substr($0, ++i, 1)); o = o c } print o }' |
        sed -E 's#^(github\.com/action-state-group/[^/]+)/.*#\1#'
        return 0 ;;
    esac
  done
}
go_asg() {
  local proxy first noproxy nosum missing log rc
  proxy=$(go env GOPROXY) && noproxy=$(go env GONOPROXY) && nosum=$(go env GONOSUMDB) || return 1
  first=$(printf '%s' "$proxy" | sed -E 's/[,|]direct([,|]|$)/\1/g')
  if [ "$first" = "$proxy" ] || [ -z "$first" ]; then "$@"; return; fi
  log=$(mktemp) || return 1
  while :; do
    rc=0; GOPROXY=$first GONOPROXY=$noproxy GONOSUMDB=$nosum "$@" 2> "$log" || rc=$?
    cat "$log" >&2
    [ "$rc" -ne 0 ] || break
    missing=$(_go_asg_lacked "$log" "$first")
    if [ -n "$missing" ] && case ",$noproxy," in *",$missing,"*) false ;; esac; then
      noproxy="${noproxy:+$noproxy,}$missing"
      case $missing in
        github.com/action-state-group/*) _go_asg_say "The Go module proxy does not have a part of ${missing#github.com/} yet, so it is fetched from its repository instead (a large download, up to a few GB)." ;;
        *) _go_asg_say "The Go module proxy does not have $missing, so it is fetched from its repository instead." ;;
      esac
      continue
    fi
    missing=$(sed -nE 's#.*(github\.com/action-state-group/[^/@ ]+)[^@ ]*@[^ ]*: verifying .*#\1#p; s#.*verifying (github\.com/action-state-group/[^/@ ]+)[^@ ]*@.*#\1#p' "$log" | head -n 1)
    # The database's answer must be about this module: on the line that names it or the indented `server response:` line under it,
    # never on any other line, which is about something else.
    if [ -n "$missing" ] && awk -v m="$missing" '/^[[:space:]]+server response:/ { if (on) print; next } { on = index($0, "verifying ") && (index($0, m "@") || index($0, m "/")); if (on) print }' "$log" |
       grep -qE 'server response: not found|404 Not Found|410 Gone' &&
       case ",$noproxy," in *",$missing,"*) true ;; *) false ;; esac && case ",$nosum," in *",$missing,"*) false ;; esac; then
      nosum="${nosum:+$nosum,}$missing"
      _go_asg_say "The Go checksum database does not have that part of ${missing#github.com/} yet either, so it is taken at the exact commit from its repository without that check (go.sum still applies where the build lists it)."
      continue
    fi
    break # something else failed: returned as it is
  done
  rm -f "$log"
  return "$rc"
}
_go_asg_say() {
  echo "$1" >&2
  if [ -n "${LOOP_NOTICE_FD:-}" ]; then echo "$1" >&"$LOOP_NOTICE_FD"; fi
}
# dep_version REF: the version string a tool built from REF reports: a release tag's own (v0.1.3), and for a main build
# (REF is the commit) v0.0.0-main.<12 hex of the commit>.
dep_version() { if [[ "$1" =~ ^[0-9a-f]{40}$ ]]; then echo "v0.0.0-main.${1:0:12}"; else echo "${1##*/}"; fi; }

# build_rust_driver DRIVER_DIR TOOLS BIN: build a step's Rust driver (steps/02-book.d, 05-deal.d, ledger-check.d) against the
# ASG crates' main checkouts at the run's snapshot commits (steps/rust_main_deps.py), not their crates.io releases. Set
# RUST_CRATES to the "<lock row>:<crate>:<subdirectory in the repository>" triples the driver's graph names and RUST_REQUIRE to
# the crates the driver depends on directly (these must resolve to the checkout; the others are recorded as `checkout` or
# `registry <version>` when another crate's own requirement keeps a release). The record is TOOLS/bin/BIN.deps.json.
build_rust_driver() {
  local driver=$1 tools=$2 bin=$3 depsdir spec row crate sub line repo sha work KEY_EXTRA=""
  local -a args=() req=()
  depsdir="${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/deps"
  for spec in $RUST_CRATES; do
    IFS=: read -r row crate sub <<<"$spec"
    line=$(dep "$row") || return 1
    repo=${line% *} sha=${line#* }
    fetch_dep "$repo" "$sha" "$depsdir/${repo//\//-}-$sha" || return 1
    args+=(--crate "$crate=$depsdir/${repo//\//-}-$sha/$sub")
    KEY_EXTRA+="$row=$sha "
  done
  for crate in $RUST_REQUIRE; do req+=(--require "$crate"); done
  work="$tools/work-$bin"
  # One preparation, build and record per tools directory at a time: two runs sharing LOOP_TOOLS must not replace each other's work dir.
  mkdir -p "$tools"
  exec 8> "$tools/.prepare.lock"
  flock 8 || return 1
  python3 -B "$ROOT/steps/rust_main_deps.py" prepare --driver "$driver" --work "$work" "${args[@]}" || return 1
  # The drivers name the store crate's commit in their verify.json (option_env!); the cache key carries it (KEY_EXTRA).
  LOOP_STORE_COMMIT=$(dep_ref capsule-evidence-store) CARGO_LOCKED=0 CARGO_KEY_EXTRA="$KEY_EXTRA" cargo_build_cached "$work" "$tools" "$bin" || return 1
  mkdir -p "$tools/bin"
  python3 -B "$ROOT/steps/rust_main_deps.py" check --work "$work" "${args[@]}" "${req[@]}" --out "$tools/bin/$bin.deps.json" || return 1
  # The commits this binary was built from: steps compare them with the run's snapshot (finding.py driver_current), so a binary left by an
  # earlier run is never taken for today's.
  printf '%s\n' "${KEY_EXTRA// /$'\n'}" | sed -E 's/=/ /; /^$/d' > "$tools/bin/$bin.commits"
}
