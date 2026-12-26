#!/usr/bin/env bash
# Source this (scripts/goose_tools.sh and steps/12-join.setup.sh do): it gives the Goose set-up a Go, a Rust and a Node.js
# new enough for the tools it builds, when the host has none. Functions only; sourcing it runs nothing.
#
#   goose_toolchain_ensure   makes `go`, `cargo` and `rustc` on PATH at least the versions steps/toolchain.lock names
#                            (min-go, min-rust), for this process only. A host Go or Rust that is new enough is used as it
#                            is and never touched. Otherwise the pinned release is downloaded (steps/toolchain.lock: exact
#                            version, the sha256 checked before anything is unpacked or run) into
#                            ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/toolchain, and nowhere else: no system path, no
#                            shell profile, no other Go or Rust. Returns 1 with the way to install by hand when it cannot.
#   goose_node_ensure        the same for Node.js with npm (min-node), for steps/12-join.setup.sh only, when step 12's
#                            build is not in place. Returns 1 when it cannot (that setup then says how to install by hand).
#
# Tests point LOOP_TOOLCHAIN_LOCK at a lock file of their own and LOOP_GO_URL_BASE / LOOP_RUSTUP_URL_BASE at a local
# directory (file:// URLs), LOOP_NODE_URL_BASE too, so they download nothing.

_tc_lock() { printf '%s\n' "${LOOP_TOOLCHAIN_LOCK:-$ROOT/steps/toolchain.lock}"; }
# _tc_get KEY [SUBKEY]: the lock's value for KEY (the row's SUBKEY, for a digest row).
_tc_get() {
  if [ $# -eq 2 ]; then awk -v k="$1" -v s="$2" '$1 == k && $2 == s { print $3; exit }' "$(_tc_lock)"
  else awk -v k="$1" '$1 == k { print $2; exit }' "$(_tc_lock)"; fi
}

# _tc_ver_ge A B: dotted version A is at least B.
_tc_ver_ge() {
  local i x y
  local -a a b
  IFS=. read -ra a <<< "$1"; IFS=. read -ra b <<< "$2"
  for i in 0 1 2; do
    x=${a[i]:-0}; y=${b[i]:-0}
    [[ $x =~ ^[0-9]+$ && $y =~ ^[0-9]+$ ]] || return 1
    ((10#$x > 10#$y)) && return 0
    ((10#$x < 10#$y)) && return 1
  done
  return 0
}

# The version `go`, `cargo` or `rustc` on PATH reports, empty when there is none or it prints no version.
_tc_go_version() { command -v go > /dev/null && go version 2> /dev/null | sed -n 's/^go version go\([0-9][0-9.]*\).*/\1/p'; }
_tc_rust_version() { command -v "$1" > /dev/null && "$1" --version 2> /dev/null | sed -n 's/^[a-z]* \([0-9][0-9.]*\).*/\1/p'; }
_tc_go_ok() { local v; v=$(_tc_go_version); [ -n "$v" ] && _tc_ver_ge "$v" "$(_tc_get min-go)"; }
_tc_rust_ok() {
  local c r; c=$(_tc_rust_version cargo); r=$(_tc_rust_version rustc)
  [ -n "$c" ] && [ -n "$r" ] && _tc_ver_ge "$c" "$(_tc_get min-rust)" && _tc_ver_ge "$r" "$(_tc_get min-rust)"
}

_tc_sha256() { if command -v sha256sum > /dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

# _tc_fetch URL FILE SHA256: download, then refuse a file whose digest is not the committed one.
_tc_fetch() {
  local got
  if ! curl -fsSL --retry 2 --connect-timeout 20 -o "$2" "$1"; then
    echo "goose_tools: cannot download $1 (offline, or blocked?)" >&2; return 1
  fi
  got=$(_tc_sha256 "$2")
  if [ "$got" != "$3" ]; then
    echo "goose_tools: $1 has sha256 $got, not the $3 this repository pins; not using it" >&2; return 1
  fi
}

_tc_platform() {
  local os arch
  os=$(uname -s | tr '[:upper:]' '[:lower:]'); arch=$(uname -m)
  case $arch in x86_64 | amd64) arch=amd64 ;; arm64 | aarch64) arch=arm64 ;; *) return 1 ;; esac
  case $os in linux | darwin) ;; *) return 1 ;; esac
  # The Go platform, then the Rust triple.
  GO_PLATFORM=$os-$arch
  case $os-$arch in
    linux-amd64) RUST_TRIPLE=x86_64-unknown-linux-gnu ;;
    linux-arm64) RUST_TRIPLE=aarch64-unknown-linux-gnu ;;
    darwin-amd64) RUST_TRIPLE=x86_64-apple-darwin ;;
    darwin-arm64) RUST_TRIPLE=aarch64-apple-darwin ;;
  esac
}

_tc_ensure_go() {
  local tc=$1 want min sha url tmp
  _tc_go_ok && { echo "Using your Go $(_tc_go_version)" >&2; return 0; }
  if [ -x "$tc/go/bin/go" ]; then PATH=$tc/go/bin:$PATH; _tc_go_ok && return 0; fi
  want=$(_tc_get go); min=$(_tc_get min-go)
  _tc_platform && sha=$(_tc_get go-sha256 "$GO_PLATFORM") && [ -n "$sha" ] || {
    echo "goose_tools: no Go $want download is pinned for this machine ($(uname -s) $(uname -m)); install Go $min or newer from https://go.dev/dl/, put it on PATH, then run this again" >&2
    return 1; }
  url="${LOOP_GO_URL_BASE:-https://go.dev/dl}/go$want.$GO_PLATFORM.tar.gz"
  # Sizes on disk, measured on a clean $LOOP_TOOLS (linux-arm64, 2026-12-01: Go 278 MB, Rust 525 MB), loop#547.
  echo "Installing Go $want for this demo only (about 300 MB, under $tc; your own Go is not touched)..." >&2
  mkdir -p "$tc" && tmp=$(mktemp -d "$tc/go-download.XXXXXX") || return 1
  if _tc_fetch "$url" "$tmp/go.tar.gz" "$sha" && tar -xzf "$tmp/go.tar.gz" -C "$tmp"; then
    rm -rf "$tc/go" && mv "$tmp/go" "$tc/go"
  fi
  rm -rf "$tmp"
  PATH=$tc/go/bin:$PATH
  _tc_go_ok || { echo "goose_tools: Go was not installed; install Go $min or newer by hand from https://go.dev/dl/, put it on PATH, then run this again" >&2; return 1; }
}

_tc_ensure_rust() {
  local tc=$1 want min sha url tmp rustup log
  _tc_rust_ok && { echo "Using your Rust $(_tc_rust_version rustc)" >&2; return 0; }
  if [ -x "$tc/cargo/bin/cargo" ]; then
    export RUSTUP_HOME=$tc/rustup CARGO_HOME=$tc/cargo; PATH=$tc/cargo/bin:$PATH
    _tc_rust_ok && return 0
  fi
  want=$(_tc_get rust); min=$(_tc_get min-rust); rustup=$(_tc_get rustup)
  _tc_platform && sha=$(_tc_get rustup-sha256 "$RUST_TRIPLE") && [ -n "$sha" ] || {
    echo "goose_tools: no Rust $want download is pinned for this machine ($(uname -s) $(uname -m)); install Rust $min or newer from https://rustup.rs, put cargo on PATH, then run this again" >&2
    return 1; }
  url="${LOOP_RUSTUP_URL_BASE:-https://static.rust-lang.org/rustup/archive}/$rustup/$RUST_TRIPLE/rustup-init"
  echo "Installing Rust $want for this demo only (about 550 MB, under $tc; your own Rust and shell settings are not touched)..." >&2
  mkdir -p "$tc" && tmp=$(mktemp -d "$tc/rustup-download.XXXXXX") || return 1
  log=$tc/rust-install.log
  echo "Rust $min or newer (cargo and rustc) is not on PATH; downloading the official rustup installer $rustup from $url, which then downloads Rust $want from static.rust-lang.org into $tc/cargo and $tc/rustup" > "$log"
  if _tc_fetch "$url" "$tmp/rustup-init" "$sha"; then
    chmod 755 "$tmp/rustup-init"
    # The installer's own output (its advice to change PATH, which this run does for itself; its build lines) goes to the
    # log only: a person sees it when the install fails (loop#547).
    RUSTUP_HOME=$tc/rustup CARGO_HOME=$tc/cargo "$tmp/rustup-init" -y --no-modify-path --profile minimal --default-toolchain "$want" < /dev/null >> "$log" 2>&1
  fi
  rm -rf "$tmp"
  export RUSTUP_HOME=$tc/rustup CARGO_HOME=$tc/cargo; PATH=$tc/cargo/bin:$PATH
  _tc_rust_ok || {
    tail -n 20 "$log" >&2
    echo "Install failed while installing Rust; the full log is $log. Fix what it names, then run the command again, or install Rust $min or newer yourself from https://rustup.rs." >&2
    return 1; }
}

_tc_node_ok() {
  local v n min
  min=$(_tc_get min-node) && [ -n "$min" ] && command -v node > /dev/null && v=$(node -p 'process.versions.node' 2> /dev/null) && [ -n "$v" ] \
    && _tc_ver_ge "$v" "$min" && command -v npm > /dev/null && n=$(npm --version 2> /dev/null) && [ -n "$n" ]
}

goose_node_ensure() {
  local tc=${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/toolchain want sha url tmp name
  _tc_node_ok && return 0
  if [ -x "$tc/node/bin/node" ]; then PATH=$tc/node/bin:$PATH; _tc_node_ok && return 0; fi
  want=$(_tc_get node)
  _tc_platform && sha=$(_tc_get node-sha256 "$GO_PLATFORM") && [ -n "$sha" ] || {
    echo "goose_tools: no Node.js $want download is pinned for this machine ($(uname -s) $(uname -m))" >&2; return 1; }
  name=node-v$want-${GO_PLATFORM/amd64/x64}  # nodejs.org names the x86-64 builds x64
  url="${LOOP_NODE_URL_BASE:-https://nodejs.org/dist}/v$want/$name.tar.gz"
  echo "Installing Node.js $want with npm (about 300 MB, under $tc/node only; your own Node.js is not touched)..." >&2
  mkdir -p "$tc" && tmp=$(mktemp -d "$tc/node-download.XXXXXX") || return 1
  if _tc_fetch "$url" "$tmp/node.tar.gz" "$sha" && tar -xzf "$tmp/node.tar.gz" -C "$tmp"; then
    rm -rf "$tc/node" && mv "$tmp/$name" "$tc/node"
  fi
  rm -rf "$tmp"
  PATH=$tc/node/bin:$PATH
  _tc_node_ok || { echo "goose_tools: Node.js was not installed under $tc/node" >&2; return 1; }
  echo "Installed Node.js $want in $tc/node" >&2
}

goose_toolchain_ensure() {
  local tc=${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/toolchain
  _tc_ensure_go "$tc" && _tc_ensure_rust "$tc"
}

# goose_toolchain_use: puts the Go and Rust goose_toolchain_ensure installed on PATH, when they are there and the host's are not
# new enough. Installs nothing. loop.sh calls it so the steps (step 01 reads the Go the verifier was built with) find the same
# toolchain the set-up built the tools with.
goose_toolchain_use() {
  local tc=${LOOP_TOOLS:-$HOME/.cache/evidence-network-loop}/toolchain
  _tc_go_ok || { [ -x "$tc/go/bin/go" ] && export PATH=$tc/go/bin:$PATH; }
  _tc_rust_ok || { [ -x "$tc/cargo/bin/cargo" ] && export RUSTUP_HOME=$tc/rustup CARGO_HOME=$tc/cargo PATH=$tc/cargo/bin:$PATH; }
  return 0
}
