"""scripts/goose_toolchain.sh and the system-package preflight of scripts/goose_tools.sh (loop#512). Nothing here downloads:
the lock file and the URL bases point at local fixtures."""
import hashlib
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASICS = "bash sh sed awk tr mktemp rm mkdir cut grep cat dirname head chmod mv tar sort uname dd sha256sum shasum perl gzip tail tee cp".split()


def tool_dir(path: Path, extra=()):
    """A bin directory holding only the basics (symlinks) and the named stubs."""
    path.mkdir(parents=True, exist_ok=True)
    for c in BASICS:
        real = shutil.which(c)
        if real and not (path / c).exists():
            (path / c).symlink_to(real)
    for name, body in dict(extra).items():
        f = path / name
        f.unlink(missing_ok=True)
        f.write_text("#!/bin/sh\n" + body + "\n")
        f.chmod(0o755)
    return path


class ToolchainTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.tools = self.dir / "tools"
        self.go_tar = self.dir / "go.tar.gz"
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            body = b"#!/bin/sh\necho 'go version go1.27.5 linux/amd64'\n"
            info = tarfile.TarInfo("go/bin/go")
            info.size, info.mode = len(body), 0o755
            t.addfile(info, io.BytesIO(body))
        self.go_tar.write_bytes(buf.getvalue())
        self.go_sha = hashlib.sha256(buf.getvalue()).hexdigest()
        # A stand-in rustup-init: installs stub cargo and rustc under CARGO_HOME, records its arguments.
        self.rustup = self.dir / "rustup-init"
        self.rustup.write_text("#!/bin/sh\nmkdir -p \"$CARGO_HOME/bin\"\necho \"$@\" > \"$CARGO_HOME/args\"\n"
                               "for t in cargo rustc; do printf '#!/bin/sh\\necho \"%s 1.100.1\"\\n' $t > \"$CARGO_HOME/bin/$t\"; "
                               "chmod 755 \"$CARGO_HOME/bin/$t\"; done\n")
        self.rustup_sha = hashlib.sha256(self.rustup.read_bytes()).hexdigest()
        self.write_lock(self.go_sha, self.rustup_sha)
        # The URL bases hold the files under the paths the script builds.
        self.base = self.dir / "dl"
        for plat in ("linux-amd64", "linux-arm64", "darwin-amd64", "darwin-arm64"):
            shutil.copy(self.go_tar, self.base_path(f"go/go1.27.5.{plat}.tar.gz"))
        for triple in ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu", "x86_64-apple-darwin", "aarch64-apple-darwin"):
            shutil.copy(self.rustup, self.base_path(f"rustup/1.29.3/{triple}/rustup-init"))

    def base_path(self, rel):
        p = self.base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    def write_lock(self, go_sha, rustup_sha):
        rows = ["min-go 1.27.0", "min-rust 1.88.0", "go 1.27.5", "rustup 1.29.3", "rust 1.100.1"]
        rows += [f"go-sha256 {p} {go_sha}" for p in ("linux-amd64", "linux-arm64", "darwin-amd64", "darwin-arm64")]
        rows += [f"rustup-sha256 {t} {rustup_sha}" for t in ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu",
                                                              "x86_64-apple-darwin", "aarch64-apple-darwin")]
        self.lock = self.dir / "toolchain.lock"
        self.lock.write_text("\n".join(rows) + "\n")

    def ensure(self, stubs, bases=True):
        """Run goose_toolchain_ensure with only the given stubs on PATH; print the go and cargo it ends up with."""
        bin_ = tool_dir(self.dir / "bin", stubs)
        env = {"PATH": str(bin_), "HOME": str(self.dir), "LOOP_TOOLS": str(self.tools), "LOOP_TOOLCHAIN_LOCK": str(self.lock),
               "LOOP_GO_URL_BASE": f"file://{self.base}/go" if bases else f"file://{self.dir}/nothing",
               "LOOP_RUSTUP_URL_BASE": f"file://{self.base}/rustup" if bases else f"file://{self.dir}/nothing"}
        script = (f'ROOT={ROOT}; . {ROOT}/scripts/goose_toolchain.sh; goose_toolchain_ensure; rc=$?; '
                  'echo "go=$(command -v go) cargo=$(command -v cargo) rustc=$(command -v rustc) home=${CARGO_HOME:-}"; exit $rc')
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)

    GO = {"go": "echo 'go version go1.27.2 linux/amd64'"}
    CARGO = {"cargo": "echo 'cargo 1.100.1 (x)'", "rustc": "echo 'rustc 1.100.1 (x)'"}
    CURL = {"curl": f"exec {shutil.which('curl') or 'false'} \"$@\""}

    def test_a_host_go_and_rust_that_are_new_enough_are_used_and_nothing_is_downloaded(self):
        r = self.ensure({**self.GO, **self.CARGO, **self.CURL})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.splitlines(), ["Using your Go 1.27.2", "Using your Rust 1.100.1"])  # no Installing line
        self.assertFalse((self.tools / "toolchain").exists())
        self.assertIn(f"go={self.dir}/bin/go", r.stdout)

    def test_an_old_go_installs_the_pinned_one_under_the_tools_dir_and_leaves_the_host_go_alone(self):
        host = {"go": "echo 'go version go1.19.8 linux/amd64'"}
        r = self.ensure({**host, **self.CARGO, **self.CURL})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"go={self.tools}/toolchain/go/bin/go", r.stdout)
        # One plain line, said before it is done (loop#547).
        self.assertIn(f"Installing Go 1.27.5 for this demo only (about 300 MB, under {self.tools}/toolchain; your own Go is not "
                      "touched)...", r.stderr)
        self.assertNotIn("file://", r.stderr)
        self.assertIn("go version go1.19.8", subprocess.run([str(self.dir / "bin/go")], capture_output=True, text=True).stdout)

    def test_a_download_whose_sha256_differs_is_refused_before_anything_is_unpacked(self):
        self.write_lock("0" * 64, self.rustup_sha)
        r = self.ensure({**self.CARGO, **self.CURL})
        self.assertEqual(r.returncode, 1)
        self.assertIn(f"has sha256 {self.go_sha}, not the {'0' * 64} this repository pins; not using it", r.stderr)
        self.assertIn("install Go 1.27.0 or newer by hand from https://go.dev/dl/", r.stderr)
        self.assertFalse((self.tools / "toolchain" / "go").exists())

    def test_an_offline_download_says_how_to_install_by_hand(self):
        r = self.ensure({**self.CARGO, **self.CURL}, bases=False)
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot download file://", r.stderr)
        self.assertIn("install Go 1.27.0 or newer by hand from https://go.dev/dl/, put it on PATH, then run this again", r.stderr)

    def test_a_cargo_without_a_new_enough_rustc_gets_the_pinned_rust_under_the_tools_dir(self):
        host = {"cargo": "echo 'cargo 1.100.1 (x)'", "rustc": "echo 'rustc 1.70.0 (x)'"}
        r = self.ensure({**self.GO, **host, **self.CURL})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"cargo={self.tools}/toolchain/cargo/bin/cargo", r.stdout)
        self.assertIn(f"home={self.tools}/toolchain/cargo", r.stdout)
        args = (self.tools / "toolchain/cargo/args").read_text().split()
        self.assertEqual(args, ["-y", "--no-modify-path", "--profile", "minimal", "--default-toolchain", "1.100.1"])
        self.assertIn(f"Installing Rust 1.100.1 for this demo only (about 550 MB, under {self.tools}/toolchain; your own Rust and "
                      "shell settings are not touched)...", r.stderr)

    def use_rustup(self, body):
        """A stand-in rustup-init with this shell body before it installs the stub cargo and rustc, pinned in the lock."""
        noisy = self.dir / "noisy" / "rustup-init"
        noisy.parent.mkdir(exist_ok=True)
        noisy.write_text("#!/bin/sh\n" + body + "\n" + self.rustup.read_text().split("\n", 1)[1])
        for triple in ("x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu", "x86_64-apple-darwin", "aarch64-apple-darwin"):
            shutil.copy(noisy, self.base_path(f"rustup/1.29.3/{triple}/rustup-init"))
        self.write_lock(self.go_sha, hashlib.sha256(noisy.read_bytes()).hexdigest())

    def test_the_rust_installer_s_own_output_goes_to_its_log_not_the_screen(self):
        # What rustup-init 1.29.3 prints on a clean machine (loop#547): advice to change PATH, and build-script lines.
        self.use_rustup("echo 'To get started you need Cargo'\\''s bin directory in your PATH'; "
                        "echo 'cargo:rerun-if-env-changed=CFLAGS' >&2; echo 'CFLAGS = None' >&2")
        r = self.ensure({**self.GO, **self.CURL})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.splitlines(), ["Using your Go 1.27.2", f"Installing Rust 1.100.1 for this demo only (about 550 MB, "
                                                 f"under {self.tools}/toolchain; your own Rust and shell settings are not touched)..."])
        log = (self.tools / "toolchain/rust-install.log").read_text()
        self.assertIn("in your PATH", log)
        self.assertIn("cargo:rerun-if-env-changed=CFLAGS", log)

    def test_a_failed_rust_install_shows_the_end_of_its_log_and_where_the_log_is(self):
        self.use_rustup("echo 'error: could not download component' >&2; exit 1")
        r = self.ensure({**self.GO, **self.CURL})
        self.assertEqual(r.returncode, 1)
        self.assertIn("error: could not download component", r.stderr)
        self.assertIn(f"Install failed while installing Rust; the full log is {self.tools}/toolchain/rust-install.log. Fix what it "
                      "names, then run the command again, or install Rust 1.88.0 or newer yourself from https://rustup.rs.", r.stderr)

    def test_a_rustup_init_with_a_wrong_digest_never_runs(self):
        self.write_lock(self.go_sha, "f" * 64)
        r = self.ensure({**self.GO, **self.CURL})
        self.assertEqual(r.returncode, 1)
        self.assertIn("not using it", r.stderr)
        self.assertIn("Install failed while installing Rust; the full log is", r.stderr)
        self.assertFalse((self.tools / "toolchain/cargo/args").exists())

    def test_the_second_run_finds_the_installed_toolchain_and_downloads_nothing(self):
        stubs = {"go": "echo 'go version go1.19.8 linux/amd64'", "cargo": "exit 1", **self.CURL}
        self.assertEqual(self.ensure(stubs).returncode, 0)
        r = self.ensure(stubs, bases=False)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")

    def test_use_puts_the_installed_toolchain_on_path_for_the_steps_without_installing_anything(self):
        stubs = {"go": "echo 'go version go1.19.8 linux/amd64'", "cargo": "exit 1", **self.CURL}
        self.assertEqual(self.ensure(stubs).returncode, 0)
        bin_ = self.dir / "bin"
        env = {"PATH": str(bin_), "HOME": str(self.dir), "LOOP_TOOLS": str(self.tools), "LOOP_TOOLCHAIN_LOCK": str(self.lock)}
        script = (f'ROOT={ROOT}; . {ROOT}/scripts/goose_toolchain.sh; goose_toolchain_use; '
                  'echo "go=$(command -v go) cargo=$(command -v cargo) rustup=${RUSTUP_HOME:-}"')
        r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertIn(f"go={self.tools}/toolchain/go/bin/go cargo={self.tools}/toolchain/cargo/bin/cargo rustup={self.tools}/toolchain/rustup", r.stdout)
        self.assertEqual(r.stderr, "")
        # With no installed toolchain it changes nothing.
        shutil.rmtree(self.tools / "toolchain")
        r = subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertIn(f"go={bin_}/go cargo={bin_}/cargo rustup=", r.stdout)

    def test_version_compare(self):
        script = (f'ROOT={ROOT}; . {ROOT}/scripts/goose_toolchain.sh; '
                  'for p in "1.27.0 1.27.0" "1.27.5 1.27.0" "1.100.1 1.88.0" "1.28 1.27.9" "1.26.9 1.27.0" "1.9.9 1.88.0" "x 1.0" "1.27.4 1.27.5" "1.27.5 1.27.5"; do '
                  '_tc_ver_ge $p && echo yes || echo no; done')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
        self.assertEqual(r.stdout.split(), ["yes", "yes", "yes", "yes", "no", "no", "no", "no", "yes"])

    def test_the_lock_pins_a_go_and_rust_at_least_the_minimum_and_the_readme_states_them(self):
        get = lambda k: next(l.split()[1] for l in (ROOT / "steps/toolchain.lock").read_text().splitlines() if l.startswith(k + " "))
        script = f'ROOT={ROOT}; . {ROOT}/scripts/goose_toolchain.sh; _tc_ver_ge {get("go")} {get("min-go")} && _tc_ver_ge {get("rust")} {get("min-rust")}'
        self.assertEqual(subprocess.run(["bash", "-c", script]).returncode, 0)
        readme = (ROOT / "README.md").read_text()
        self.assertIn(f"Go {get('min-go').rsplit('.', 1)[0]}", readme)
        self.assertIn(f"Rust {get('min-rust').rsplit('.', 1)[0]}", readme)
        self.assertIn(f"Go {get('min-go')} or later", readme)

    def test_the_nightly_builds_the_tools_with_exactly_the_oldest_admitted_go(self):
        workflow = (ROOT / ".github/workflows/loop.yml").read_text()
        self.assertIn('$1 == "min-go"', workflow)
        self.assertIn("go-version: ${{ steps.go.outputs.min }}", workflow)
        self.assertIn("GOTOOLCHAIN: local", workflow)


class NodeInstallTest(unittest.TestCase):
    """goose_node_ensure (loop#741): the pinned Node.js under $LOOP_TOOLS when the host has none new enough."""

    NODE = {"node": "echo 20.11.0", "npm": "echo 10.2.4"}

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.tools = self.dir / "tools"
        self.base = self.dir / "dl"
        shas = {}
        for plat, name in (("linux-amd64", "linux-x64"), ("linux-arm64", "linux-arm64"),
                           ("darwin-amd64", "darwin-x64"), ("darwin-arm64", "darwin-arm64")):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w:gz") as t:
                for tool, out in (("node", "26.15.1"), ("npm", "11.21.3")):
                    body = f"#!/bin/sh\necho {out}\n".encode()
                    info = tarfile.TarInfo(f"node-v26.15.1-{name}/bin/{tool}")
                    info.size, info.mode = len(body), 0o755
                    t.addfile(info, io.BytesIO(body))
            tar = self.base / "v26.15.1" / f"node-v26.15.1-{name}.tar.gz"
            tar.parent.mkdir(parents=True, exist_ok=True)
            tar.write_bytes(buf.getvalue())
            shas[plat] = hashlib.sha256(buf.getvalue()).hexdigest()
        self.lock = self.dir / "toolchain.lock"
        self.write_lock(shas)

    def write_lock(self, shas):
        self.lock.write_text("min-node 20.0.0\nnode 26.15.1\n" + "".join(f"node-sha256 {p} {s}\n" for p, s in shas.items()))

    def ensure(self, stubs, uname=None):
        bin_ = tool_dir(self.dir / "bin", {"curl": f"exec {shutil.which('curl') or 'false'} \"$@\"", **stubs,
                                           **({"uname": uname} if uname else {})})
        env = {"PATH": str(bin_), "HOME": str(self.dir), "LOOP_TOOLS": str(self.tools), "LOOP_TOOLCHAIN_LOCK": str(self.lock),
               "LOOP_NODE_URL_BASE": f"file://{self.base}"}
        script = f'ROOT={ROOT}; . {ROOT}/scripts/goose_toolchain.sh; goose_node_ensure; rc=$?; echo "node=$(command -v node)"; exit $rc'
        return subprocess.run(["bash", "-c", script], env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)

    def test_a_host_node_20_with_npm_is_used_and_nothing_is_downloaded(self):
        r = self.ensure(self.NODE)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr, "")
        self.assertIn(f"node={self.dir}/bin/node", r.stdout)
        self.assertFalse((self.tools / "toolchain").exists())

    def test_no_node_an_old_one_or_no_npm_installs_the_pinned_one_under_the_tools_dir(self):
        for stubs in ({}, {"node": "echo 18.19.1", "npm": "echo 9.2.0"}, {"node": "echo 20.11.0", "npm": "exit 1"}):
            shutil.rmtree(self.tools, ignore_errors=True)
            shutil.rmtree(self.dir / "bin", ignore_errors=True)
            r = self.ensure(stubs)
            self.assertEqual(r.returncode, 0, (stubs, r.stderr))
            self.assertIn(f"node={self.tools}/toolchain/node/bin/node", r.stdout)
            self.assertIn(f"Installed Node.js 26.15.1 in {self.tools}/toolchain/node", r.stderr)
        r = self.ensure({})  # already there: used, nothing said
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_a_download_whose_sha256_differs_is_not_unpacked(self):
        self.write_lock({p: "0" * 64 for p in ("linux-amd64", "linux-arm64", "darwin-amd64", "darwin-arm64")})
        r = self.ensure({})
        self.assertEqual(r.returncode, 1)
        self.assertIn("this repository pins; not using it", r.stderr)
        self.assertFalse((self.tools / "toolchain" / "node").exists())

    def test_an_npm_that_fails_or_a_lock_with_no_minimum_does_not_accept_the_host_node(self):
        r = self.ensure({"node": "echo 20.11.0", "npm": "echo 10.2.4; exit 1"})
        self.assertIn("Installed Node.js 26.15.1", r.stderr)
        shutil.rmtree(self.tools)
        shutil.rmtree(self.dir / "bin")
        self.lock.write_text(self.lock.read_text().replace("min-node 20.0.0\n", ""))
        r = self.ensure({"node": "echo 18.19.1", "npm": "echo 9.2.0"})
        self.assertEqual(r.returncode, 1)

    def test_the_committed_lock_pins_node_for_every_platform_with_a_digest(self):
        rows = [line.split() for line in (ROOT / "steps/toolchain.lock").read_text().splitlines() if line and line[0] != "#"]
        pins = {r[0]: r[1] for r in rows if len(r) == 2}
        self.assertEqual(sorted(r[1] for r in rows if r[0] == "node-sha256"), ["darwin-amd64", "darwin-arm64", "linux-amd64", "linux-arm64"])
        self.assertTrue(all(len(r[2]) == 64 for r in rows if r[0] == "node-sha256"))
        self.assertGreaterEqual(int(pins["node"].split(".")[0]), int(pins["min-node"].split(".")[0]))

    def test_an_unpinned_machine_downloads_nothing(self):
        r = self.ensure({}, uname='case "$1" in -m) echo riscv64 ;; *) echo Linux ;; esac')
        self.assertEqual(r.returncode, 1)
        self.assertIn("no Node.js 26.15.1 download is pinned for this machine", r.stderr)


class BuildLinesTest(unittest.TestCase):
    """What goose_tools.sh prints while it builds the five tools (loop#547): one plain line each, the setups' own output in a
    log under $LOOP_TOOLS/install-logs, and on a failure the end of that log and where it is. Stub setups, no network."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "root"
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "steps").mkdir()
        for f in ("goose_tools.sh", "goose_toolchain.sh"):
            shutil.copy(ROOT / "scripts" / f, self.root / "scripts" / f)
        shutil.copy(ROOT / "steps/toolchain.lock", self.root / "steps/toolchain.lock")
        self.deps = self.dir / "deps.json"
        self.deps.write_text('{"schema": 1, "dependencies": []}')

    def run_tools(self, setups, preflight_rc=0, extra_env=None):
        for s in ("goose", "01-seal", "12-join", "capsule-cli", "02-book"):
            body = setups.get(s, "echo 'go: downloading example.com/x v1.0.0'")
            # steps/12-join.setup.sh --preflight (node and npm, loop#571) runs before any build; the stub answers it unless a test says otherwise
            (self.root / "steps" / f"{s}.setup.sh").write_text(('[ "${1:-}" = --preflight ] && exit "${PREFLIGHT_RC:-0}"\n' if s == "12-join" else "") + body)
        stubs = {c: "exit 0" for c in ("git", "curl", "flock", "cc", "xcode-select")}
        stubs.update({"openssl": "echo 'OpenSSL 3.0.13'", "go": "echo 'go version go1.27.5 linux/amd64'",
                      "cargo": "echo 'cargo 1.100.1 (x)'", "rustc": "echo 'rustc 1.100.1 (x)'",
                      "python3": f'exec {shutil.which("python3")} "$@"'})
        bin_ = tool_dir(self.dir / "bin", stubs)
        env = {"PATH": str(bin_), "HOME": str(self.dir), "LOOP_TOOLS": str(self.dir / "t"), "LOOP_DEPS": str(self.deps),
               "PREFLIGHT_RC": str(preflight_rc), **(extra_env or {})}
        return subprocess.run(["bash", str(self.root / "scripts/goose_tools.sh")], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, env=env)

    def test_each_tool_gets_one_plain_line_and_its_build_output_goes_to_a_log(self):
        r = self.run_tools({})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stderr.splitlines(), [
            # loop#647: the size and time, before anything is downloaded
            "A first install downloads about 850 MB, uses about 4.5 GB of disk and takes about 4 minutes on a 6-core machine: that is the install alone, and a slower machine or network takes longer.",
            "Using your Go 1.27.5", "Using your Rust 1.100.1",
            "Building the demo's tools, 1 of 5: the Goose node...", "Building the demo's tools, 2 of 5: the record checker...",
            "Building the demo's tools, 3 of 5: the join tool...", "Building the demo's tools, 4 of 5: the history card checker...",
            "Building the demo's tools, 5 of 5: the book checker...",
            f"goose_tools: the Goose tools are installed in {self.dir / 't'}"])
        self.assertIn("go: downloading", (self.dir / "t/install-logs/goose.log").read_text())

    def test_a_failed_build_shows_the_end_of_its_log_and_where_the_log_is(self):
        r = self.run_tools({"12-join": "echo 'internal/deal/x.go:186: not enough arguments'; exit 1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("internal/deal/x.go:186: not enough arguments", r.stderr)
        self.assertIn(f"Install failed while building the join tool; the full log is {self.dir / 't/install-logs/12-join.log'}. "
                      "Fix what it names, then run the command again.", r.stderr)
        self.assertNotIn("4 of 5", r.stderr)

    def test_a_failed_setup_leaves_its_whole_output_where_the_caller_asked(self):
        cause = self.dir / "cause.log"
        r = self.run_tools({"12-join": "echo 'npm ERR! the real cause'; echo 'cannot stage'; exit 1"}, extra_env={"LOOP_INSTALL_CAUSE_LOG": str(cause)})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(cause.read_text(), "npm ERR! the real cause\ncannot stage\n")
        self.assertEqual((self.dir / "t/install-logs/12-join.log").read_text(), cause.read_text())

    def test_a_failed_node_preflight_stops_the_install_before_any_tool_builds(self):
        r = self.run_tools({"12-join": "echo should not run >&2"}, preflight_rc=1)
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("1 of 5", r.stderr)
        self.assertFalse((self.dir / "t/install-logs/goose.log").exists())


class NodeDocsTest(unittest.TestCase):
    def test_the_readme_install_list_names_node_20_and_npm_like_the_preflight(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("**Node.js 20 or later, with npm,**", readme)
        self.assertIn("nodejs.org/en/download", readme)
        self.assertIn("brew install node", readme)
        lock = dict(line.split()[:2] for line in (ROOT / "steps/toolchain.lock").read_text().splitlines()
                    if line.startswith(("node ", "min-node ")))
        self.assertIn(f"Node.js {lock['node']} from nodejs.org", readme)
        self.assertEqual(lock["min-node"].split(".")[0], "20")
        self.assertIn("Node.js 20 or later with npm", (ROOT / "steps/12-join.setup.sh").read_text())


class PreflightTest(unittest.TestCase):
    """The system packages goose_tools.sh names with one install line, per system."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_tools(self, uname, os_release, stubs):
        bin_ = tool_dir(self.dir / "bin", {"uname": f"echo {uname}", **stubs})
        rel = self.dir / "os-release"
        rel.write_text(os_release)
        return subprocess.run(["bash", str(ROOT / "scripts/goose_tools.sh")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env={"PATH": str(bin_), "HOME": str(self.dir), "LOOP_TOOLS": str(self.dir / "t"), "LOOP_OS_RELEASE": str(rel)})

    def test_a_plain_debian_machine_gets_one_apt_line_naming_everything_it_lacks(self):
        r = self.run_tools("Linux", "ID=debian\n", {"python3": "exit 1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("this machine lacks git curl openssl flock cc python3. Install with: apt-get update && apt-get install -y ca-certificates "
                      "git curl openssl util-linux build-essential python3 python3-venv (as root; otherwise put sudo in front of each of the two commands; "
                      "python3 must be 3.10 or later, so on an older release install a newer python3 first); then run this again", r.stderr)
        self.assertNotIn("go cargo", r.stderr)

    def test_ubuntu_is_found_by_id_like_and_a_mac_gets_brew_and_the_command_line_tools(self):
        r = self.run_tools("Linux", 'ID=pop\nID_LIKE="ubuntu debian"\n', {"python3": "exit 1"})
        self.assertIn("apt-get update && apt-get install -y", r.stderr)
        r = self.run_tools("Darwin", "", {"xcode-select": "exit 1", "python3": "exit 1"})
        self.assertIn("xcode-select --install, then brew install git curl openssl@3 flock python3", r.stderr)
        # Only the compiler missing: no brew line, and no unset-array expansion (stock bash 3.2).
        ok = {c: "exit 0" for c in ("git", "curl", "openssl", "flock", "python3")}
        r = self.run_tools("Darwin", "", {**ok, "xcode-select": "exit 1"})
        self.assertIn("Install with: xcode-select --install; then run this again", r.stderr)

    def test_an_old_python_or_one_without_venv_counts_as_missing(self):
        ok = {c: "exit 0" for c in ("git", "curl", "openssl", "flock", "cc")}
        for body in ("[ \"$1\" = -m ] && exit 1; exit 0", "exit 1"):  # venv fails; the version check fails
            r = self.run_tools("Linux", "ID=debian\n", {**ok, "python3": body})
            self.assertIn("this machine lacks python3.", r.stderr)
            self.assertIn("python3 python3-venv", r.stderr)


if __name__ == "__main__":
    unittest.main()
