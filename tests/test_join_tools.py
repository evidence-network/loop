"""join.sh and steps/12-join.setup.sh around the tools themselves, with no real capsulectl.

A capsulectl that refuses its plugin must be quoted by join.sh, not read as a missing
--probe; and the setup leaves the tools and their directory not group-writable under a
umask of 002 (capsulectl refuses a plugin others can write), the already-built path included.
"""
import hashlib
import io
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import test_deps  # noqa: E402
sys.path.insert(0, str(ROOT / "steps"))
import older_reader  # noqa: E402,F401  (test_loop.py reads it from here)

test_deps.ensure()  # a snapshot of made-up commits unless the runner or CI exported LOOP_DEPS


HOLDER = ("import fcntl, os, sys\n"
          "fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT, 0o644)\n"
          "fcntl.flock(fd, fcntl.LOCK_EX)\n"
          "print('held', flush=True)\n"
          "sys.stdin.read()\n")  # releases when the test closes stdin, or when it dies (flock goes with the process)


def pin(name):
    for line in (ROOT / "versions.lock").read_text().splitlines():
        f = line.split()
        if f and f[0] == name:
            return f[1], f[2]
    raise AssertionError(f"{name} is not pinned")


def node20_path(tmp):
    """PATH with a node 20 and npm stub in front: the setup's node check (loop#571) must not depend on the host's node."""
    d = Path(tmp) / "node20"
    d.mkdir(exist_ok=True)
    for name, body in (("node", "echo 20.11.0"), ("npm", "echo 10.2.4")):
        (d / name).write_text("#!/bin/sh\n" + body + "\n")
        (d / name).chmod(0o755)
    return f"{d}:{os.environ['PATH']}"


def write_tool(path, commit, mode):
    """A stand-in binary whose --version names `commit` as the real ones do (the setups rebuild one that does not)."""
    path.write_text(f"#!/bin/sh\necho 'capsulectl v0.0.0-main.x (commit {commit})'\n")
    path.chmod(mode)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)


@unittest.skipUnless(shutil.which("openssl"), "openssl is not installed: join.sh checks its keys with it")
class JoinRefusedPluginTest(Tmp):
    def test_capsulectl_refusal_is_quoted(self):
        fake = self.tmp / "bin" / "capsulectl"
        fake.parent.mkdir()
        fake.write_text("#!/bin/sh\necho 'plugin capsulectl-book refused: group-writable (planted)' >&2\nexit 1\n")
        fake.chmod(0o755)
        keys = []
        for k in ("node", "controller"):
            p = self.tmp / f"{k}.pem"
            subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(p)], check=True,
                           capture_output=True)
            keys.append(p)
        r = subprocess.run(["bash", str(ROOT / "join.sh"), "--name", "lab-1", "--node-key", str(keys[0]),
                            "--controller-key", str(keys[1]), "--out", str(self.tmp / "out"),
                            "--home", str(self.tmp / "home")],
                           capture_output=True, text=True, env=dict(os.environ, CAPSULECTL=str(fake)))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("plugin capsulectl-book refused: group-writable (planted)", r.stderr)
        self.assertIn("chmod go-w", r.stderr)


@unittest.skipUnless(shutil.which("openssl"), "openssl is not installed: join.sh checks its keys with it")
class JoinPackPolicyTest(Tmp):
    def test_a_policy_file_that_is_already_a_pack_is_refused(self):
        fake = self.tmp / "capsulectl"
        fake.write_text("#!/bin/sh\nexit 1\n")
        fake.chmod(0o755)
        r = subprocess.run(["bash", str(ROOT / "join.sh"), "--name", "lab-1", "--node-key", "n.pem",
                            "--controller-key", "c.pem", "--out", str(self.tmp / "out"),
                            "--home", str(self.tmp / "home"), "--policy", str(ROOT / "join-default-pack.json")],
                           capture_output=True, text=True, env=dict(os.environ, CAPSULECTL=str(fake)))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("not a disclosure-pack/0 member", r.stderr)
        self.assertFalse((self.tmp / "out").exists())


def stand_in_reader(case):
    """The fixed older reader already installed, by a list of its own, so the setup downloads nothing."""
    import hashlib
    d = case.tmp / "tools" / "reader"
    d.mkdir(parents=True)
    names = [f"{s}-{a}" for s in ("darwin", "linux") for a in ("arm64", "amd64")]
    listed = case.tmp / "reader.sha256"
    listed.write_text("".join(f"{hashlib.sha256(t.encode()).hexdigest()}  {t}-v0-{n}\n" for t in ("capsulectl", "capsulectl-book") for n in names))
    for t in ("capsulectl", "capsulectl-book"):
        (d / t).write_text(t)
        (d / t).chmod(0o755)
    env = mock.patch.dict(os.environ, {"LOOP_OLDER_READER_DIGESTS": str(listed)})
    env.start()
    case.addCleanup(env.stop)


class SetupPermissionsTest(Tmp):
    """steps/12-join.setup.sh with every tool already built: nothing is fetched or built, so the made-up commits of the test
    snapshot never reach the network. The viewer's tag list is read from a local repository (LOOP_DEPS_BASE), the one lookup the
    already-built check makes."""

    def setUp(self):
        super().setUp()
        sys.path.insert(0, str(ROOT / "steps"))
        import finding
        self.repo, self.tag = finding.need("capsulectl-book")
        self.cli_repo, self.cli = finding.need("capsule-cli")
        self.sr_repo, self.sr = finding.need("staple-reader")
        self.viewer_repo, self.viewer = self.repo, self.tag  # the viewer is evidencebook's report/viewer/ (loop#678)
        self.bin = self.tmp / "tools" / "bin"
        self.bin.mkdir(parents=True)
        for name in ("capsulectl", "capsulectl-book"):
            write_tool(self.bin / name, self.tag, 0o775)  # the version a build made with the right -X flags reports
        (self.bin / "capsulectl.built-from").write_text(f"{self.repo} {self.tag} {self.tag} capsule-cli {self.cli}\n")
        # steps/12-join.setup.sh runs steps/capsule-cli.setup.sh first; with that tool already built at the run's commit nothing is fetched
        # (the snapshot's commits are made up in tests, so a fetch would fail and must never be attempted)
        cli_bin = self.tmp / "tools" / "capsule-cli" / "bin"
        cli_bin.mkdir(parents=True)
        write_tool(cli_bin / "capsulectl", self.sr, 0o755)
        (cli_bin / "capsule-cli.built-from").write_text(f"{self.sr_repo} {self.sr} {self.sr}\n")
        self.remote = self.tmp / "remote"
        self.viewer_git = self.remote / self.viewer_repo
        self.viewer_git.mkdir(parents=True)
        self.git("init", "-q")
        self.git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x")
        self.stamp_it()
        stand_in_reader(self)
        self.bin.chmod(0o775)
        self.bin.parent.chmod(0o775)

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.viewer_git), *args], check=True, capture_output=True)

    def sha(self, path):
        import hashlib
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()

    def tags_digest(self):
        out = subprocess.run(["git", "ls-remote", "--tags", str(self.viewer_git), "refs/tags/ts/v*"], check=True,
                             capture_output=True, text=True).stdout
        import hashlib
        return hashlib.sha256("".join(sorted(out.splitlines(keepends=True))).encode()).hexdigest()

    def stamp_it(self, viewer=None):
        (self.bin / "capsulectl.viewer-built").write_text(
            f"viewer {self.viewer_repo} {viewer or self.viewer}\nbook {self.repo} {self.tag}\ncli {self.cli_repo} {self.cli}\ntags {self.tags_digest()}\nruntime_sha256 {'a' * 64}\n"
            f"runtime_commit {'b' * 40}\nruntime_tag none\ncapsulectl {self.sha(self.bin / 'capsulectl')}\n"
            f"capsulectl-book {self.sha(self.bin / 'capsulectl-book')}\n")

    def setup_run(self):
        return subprocess.run(["bash", "-c", 'umask 002 && exec bash "$0"', str(ROOT / "steps" / "12-join.setup.sh")],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              env=dict(os.environ, PATH=node20_path(self.tmp), LOOP_TOOLS=str(self.tmp / "tools"), LOOP_DEPS_BASE=str(self.remote)))

    def test_already_built_tools_are_made_not_group_writable(self):
        r = self.setup_run()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("with " + self.viewer_repo + " " + self.viewer + " already in", r.stderr)
        self.assertNotIn("fetch_dep", r.stderr)
        for p in (self.bin.parent, self.bin, self.bin / "capsulectl", self.bin / "capsulectl-book"):
            self.assertEqual(p.stat().st_mode & (stat.S_IWGRP | stat.S_IWOTH), 0, p)

    def assert_setup_waits_for(self, lock_path, tools):
        """The real setup, started while another process holds the lock, does nothing until it is released (so the lock this script takes
        is the file the installer takes)."""
        holder = subprocess.Popen([sys.executable, "-c", HOLDER, str(lock_path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.stdin.close)
        self.addCleanup(holder.stdout.close)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        ready = self.tmp / "at-the-lock"
        # a flock wrapper marks the moment the setup asks for the lock, so the wait below starts there and not at a slow start
        wrapper = 'flock() { : > "$READY"; command flock "$@"; }; export -f flock; umask 002; exec bash "$0"'
        p = subprocess.Popen(["bash", "-c", wrapper, str(ROOT / "steps" / "12-join.setup.sh")], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             env=dict(os.environ, LOOP_TOOLS=str(tools), LOOP_DEPS_BASE=str(self.remote), READY=str(ready)))
        deadline = time.time() + 60
        while not ready.exists() and p.poll() is None and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(ready.exists(), "the setup never asked for the lock")
        time.sleep(0.5)
        self.assertIsNone(p.poll(), "the setup did not wait for the lock")
        holder.stdin.close()
        out, err = p.communicate(timeout=60)
        self.assertEqual(p.returncode, 0, err)
        self.assertIn("already in", err)

    def test_the_setup_waits_for_the_lock_an_install_takes(self):
        self.assert_setup_waits_for(self.tmp / "tools" / "bin.setup.lock", self.tmp / "tools")

    def test_a_dotdot_through_a_symlink_names_the_physical_directory(self):
        """`..` after a symlink: bash's logical `cd` and Python's realpath disagree unless the setup resolves with cd -P."""
        (self.tmp / "tools" / "sub").mkdir()
        (self.tmp / "sub-link").symlink_to(self.tmp / "tools" / "sub")
        (self.tmp / "bin").mkdir()  # what a logical `..` would reach (bash falls back to the physical path only when the logical one is missing)
        self.assert_setup_waits_for(self.tmp / "tools" / "bin.setup.lock", f"{self.tmp}/sub-link/..")

    def test_a_symlinked_bin_whose_name_ends_in_a_newline_takes_the_lock_of_that_directory(self):
        real = self.tmp / "tools" / "real-bin\n"
        self.bin.rename(real)
        self.bin.symlink_to(real)
        self.assert_setup_waits_for(self.tmp / "tools" / "real-bin\n.setup.lock", self.tmp / "tools")

    def test_a_symlinked_bin_takes_the_lock_of_the_directory_it_names(self):
        real = self.tmp / "tools" / "real-bin"
        self.bin.rename(real)
        self.bin.symlink_to(real)
        self.assert_setup_waits_for(self.tmp / "tools" / "real-bin.setup.lock", self.tmp / "tools")

    def preflight(self, stubs=None, restricted=False, remote=None, node_base=None, lock=None):
        """steps/12-join.setup.sh --preflight with node and npm stubs on PATH, or on a PATH that holds no node at all (loop#571)."""
        stubdir = self.tmp / "stubs"
        stubdir.mkdir(exist_ok=True)
        for name, body in (stubs or {}).items():
            (stubdir / name).write_text("#!/bin/sh\n" + body + "\n")
            (stubdir / name).chmod(0o755)
        path = os.environ["PATH"]
        if restricted:  # only the commands the script and its helpers use, so `command -v node` finds nothing
            only = self.tmp / "only"
            only.mkdir(exist_ok=True)
            for c in "bash sh env sed cut head cat dirname mkdir chmod git flock shasum sort python3 uname tr rm mktemp basename grep".split():
                real = shutil.which(c)
                if real and not (only / c).exists():
                    (only / c).symlink_to(real)
            path = f"{stubdir}:{only}"
        else:
            path = f"{stubdir}:{path}"
        return subprocess.run(["bash", str(ROOT / "steps" / "12-join.setup.sh"), "--preflight"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, env=dict(os.environ, PATH=path, LOOP_TOOLS=str(self.tmp / "tools"),
                                                                 LOOP_DEPS_BASE=str(remote or self.remote),
                                                                 LOOP_NODE_URL_BASE=node_base or f"file://{self.tmp}/no-node-here",  # no download
                                                                 **({"LOOP_TOOLCHAIN_LOCK": str(lock)} if lock else {})))

    NODE18 = {"node": "echo 18.19.1", "npm": "echo 9.2.0"}
    NODE20 = {"node": "echo 20.11.0", "npm": "echo 10.2.4"}

    def test_preflight_reuses_a_valid_build_without_asking_for_node(self):
        r = self.preflight(self.NODE18)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already in", r.stderr)
        self.assertEqual(self.preflight(restricted=True).returncode, 0)  # no node at all, valid build: nothing to ask

    def test_preflight_with_a_stale_build_and_an_old_node_says_what_to_install_in_one_line(self):
        self.stamp_it(viewer="f" * 40)  # a stamp for another viewer commit: a rebuild is needed
        r = self.preflight({**self.NODE18, "uname": 'case "$1" in -m) echo aarch64 ;; *) echo Linux ;; esac'})
        self.assertEqual(r.returncode, 1, r.stderr)
        lines = r.stderr.strip().splitlines()[-1:]  # one line, the last, so the closing line of a failed install quotes all of it
        self.assertIn("needs Node.js 20 or later with npm", lines[0])
        self.assertIn("is version 18.19.1", lines[0])
        self.assertIn("https://nodejs.org/en/download", lines[0])
        self.assertIn("Linux ARM64 binaries", lines[0])
        self.assertIn("tar -xJf FILENAME", lines[0])
        self.assertIn("FULLPATH/bin", lines[0])
        self.assertIn("lasts only in this terminal", lines[0])
        self.assertIn("export PATH=", lines[0])
        self.assertIn("from that terminal", lines[0])
        self.assertNotIn("apt", lines[0])

    def test_preflight_installs_the_pinned_node_when_the_host_has_none_new_enough(self):
        self.stamp_it(viewer="f" * 40)
        base, rows = self.tmp / "dl", ["min-node 20.0.0", "node 26.15.1"]
        (base / "v26.15.1").mkdir(parents=True)
        for plat, name in (("linux-amd64", "linux-x64"), ("linux-arm64", "linux-arm64"),
                           ("darwin-amd64", "darwin-x64"), ("darwin-arm64", "darwin-arm64")):
            tar = base / "v26.15.1" / f"node-v26.15.1-{name}.tar.gz"
            with tarfile.open(tar, "w:gz") as t:
                for tool, out in (("node", "26.15.1"), ("npm", "11.21.3")):
                    body = f"#!/bin/sh\necho {out}\n".encode()
                    info = tarfile.TarInfo(f"node-v26.15.1-{name}/bin/{tool}")
                    info.size, info.mode = len(body), 0o755
                    t.addfile(info, io.BytesIO(body))
            rows.append(f"node-sha256 {plat} {hashlib.sha256(tar.read_bytes()).hexdigest()}")
        lock = self.tmp / "toolchain.lock"
        lock.write_text("\n".join(rows) + "\n")
        r = self.preflight(self.NODE18, node_base=f"file://{base}", lock=lock)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"Installed Node.js 26.15.1 in {self.tmp}/tools/toolchain/node", r.stderr)

    def test_preflight_names_each_way_node_can_be_missing(self):
        self.stamp_it(viewer="f" * 40)
        r = self.preflight({"uname": "echo Linux"}, restricted=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("node is not installed", r.stderr)
        r = self.preflight({"node": "echo 20.11.0", "npm": "exit 1"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("npm is missing or does not run", r.stderr)
        r = self.preflight({**self.NODE20, "uname": "echo Darwin"})
        self.assertEqual(r.returncode, 0, r.stderr)  # node 20 with npm passes whatever the system
        r = self.preflight({**self.NODE18, "uname": "echo Darwin"})
        self.assertIn("brew install node", r.stderr)
        self.assertIn("macOS installer (.pkg", r.stderr)
        self.assertIn("open a new terminal window", r.stderr)

    def test_preflight_passes_once_node_20_and_npm_are_there_and_builds_nothing(self):
        self.stamp_it(viewer="f" * 40)
        r = self.preflight(self.NODE20)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("fetch_dep", r.stderr)

    def test_preflight_names_no_download_for_an_architecture_it_does_not_know(self):
        self.stamp_it(viewer="f" * 40)
        r = self.preflight({**self.NODE18, "uname": 'case "$1" in -m) echo riscv64 ;; *) echo Linux ;; esac'})
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("linux-x64", r.stderr)
        self.assertIn("for this computer's processor (riscv64)", r.stderr)

    def test_preflight_stops_with_the_error_when_the_tag_listing_fails(self):
        r = self.preflight(self.NODE20, remote=self.tmp / "no-such-remote")
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot list", r.stderr)

    def assert_rebuilds(self, r):
        """Not reused: the setup went on to fetch (the made-up commits cannot be fetched) instead of reporting `already in`."""
        self.assertNotIn("capsulectl and capsulectl-book from", r.stderr)
        self.assertIn("fetch_dep: cannot fetch", r.stderr)
        self.assertNotEqual(r.returncode, 0)

    def test_a_viewer_commit_other_than_the_runs_is_rebuilt_not_reused(self):
        self.stamp_it(viewer="0" * 40)
        self.assert_rebuilds(self.setup_run())

    def test_a_build_that_reports_no_commit_is_rebuilt_not_reused(self):
        """A binary built before the -X flags named the capsule-evidence core reports `0.1.0-dev (commit unknown)` under matching stamps."""
        write_tool(self.bin / "capsulectl-book", "unknown", 0o775)
        self.stamp_it()  # its digest matches: only the reported commit differs
        self.assert_rebuilds(self.setup_run())

    def test_a_missing_stamp_is_rebuilt_not_reused(self):
        (self.bin / "capsulectl.viewer-built").unlink()
        self.assert_rebuilds(self.setup_run())

    def test_a_replaced_binary_is_rebuilt_not_reused(self):
        with (self.bin / "capsulectl-book").open("ab") as f:  # an interrupted or concurrent build left other bytes under the stamp
            f.write(b"#")
        self.assert_rebuilds(self.setup_run())

    def test_a_viewer_release_tag_that_arrives_later_is_rebuilt_not_reused(self):
        """The tag is a build input of the staged runtime (the page's "released" marker), and can be pushed after the merge."""
        self.git("tag", "ts/v0.1.0")
        self.assert_rebuilds(self.setup_run())


@unittest.skipUnless(shutil.which("go") and shutil.which("flock"), "the setup needs go and flock before it fetches the viewer (node and npm are stubbed)")
class ViewerFetchTest(Tmp):
    """The setup's viewer fetch with local fixture repositories at real commits: the viewer's release tags reach the staging script
    (a depth-1 fetch without them stages another runtime), and the setup stops at the Go build, which the fixtures do not have."""

    def repo(self, name, files, tag=None):
        path = self.tmp / "remote" / name
        path.mkdir(parents=True)
        run = lambda *a: subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.com", *a],
                                        check=True, capture_output=True, text=True).stdout.strip()
        run("init", "-q", "-b", "main")
        for rel, body in files.items():
            (path / rel).parent.mkdir(parents=True, exist_ok=True)
            (path / rel).write_text(body)
            (path / rel).chmod(0o755 if rel.endswith(".sh") else 0o644)
        run("add", "-A")
        run("commit", "-q", "-m", "first")
        if tag:
            run("tag", tag)
        (path / "later.txt").write_text("later\n")
        run("add", "-A")
        run("commit", "-q", "-m", "second")
        return run("rev-parse", "HEAD"), run("rev-parse", "HEAD~1")

    def viewer_setup(self, go_mod):
        """The setup on a fixture evidencebook whose report/viewer stages a stub runtime; (result, stub output, parent commit)."""
        out = self.tmp / "stub.out"
        stub = ("#!/bin/sh\n"
                f"git rev-parse -q --verify 'ts/v0.1.0^{{commit}}' >> {out} || echo no-tag >> {out}\n"
                "mkdir -p go/pageruntime\n: > go/pageruntime/evidence-graph.iife.js\n"
                "echo 'const Commit = \"0000000000000000000000000000000000000000\"' > go/pageruntime/pageruntime.go\n")
        book, parent = self.repo("action-state-group/actionstate", {
            "report/go/go.mod": go_mod, "report/go/go.sum": "", "report/go/cmd/capsulectl-book/main.go": "package broken(\n",
            "report/viewer/scripts/pageruntime.sh": stub}, tag="ts/v0.1.0")
        cli, _ = self.repo("action-state-group/capsule-cli", {"README": "x\n"})
        sys.path.insert(0, str(ROOT / "scripts"))
        import json
        snap = test_deps.snapshot(ROOT / "versions.lock")
        for d in snap["dependencies"]:
            d["sha"] = {"capsulectl": book, "capsulectl-book": book, "capsule-cli": cli, "staple-reader": cli}.get(d["name"], d["sha"])
        deps = self.tmp / "deps.json"
        deps.write_text(json.dumps(snap))
        cli_bin = self.tmp / "tools" / "capsule-cli" / "bin"
        cli_bin.mkdir(parents=True)
        write_tool(cli_bin / "capsulectl", cli, 0o755)
        (cli_bin / "capsule-cli.built-from").write_text(f"action-state-group/capsule-evidence {cli} {cli}\n")
        stand_in_reader(self)
        r = subprocess.run(["bash", str(ROOT / "steps" / "12-join.setup.sh")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env=dict(os.environ, PATH=node20_path(self.tmp), LOOP_TOOLS=str(self.tmp / "tools"), LOOP_DEPS=str(deps),
                                    LOOP_DEPS_BASE=str(self.tmp / "remote")))
        self.assertTrue(out.exists(), r.stderr)
        self.assertNotEqual(r.returncode, 0)  # the fixtures hold no Go module to build
        self.assertFalse((self.tmp / "tools" / "bin" / "capsulectl.viewer-built").exists())
        return r, out.read_text().strip(), parent

    def test_the_viewers_release_tags_are_fetched_for_the_staging_script(self):
        r, said, parent = self.viewer_setup("module example.com/x\n\ngo 1.21\n\n"
                                            "require github.com/action-state-group/actionstate/report/viewer/go v0.0.0\n")
        self.assertEqual(said, parent, "the tag's commit reached the shallow clone the staging script ran in")
        self.assertNotIn("does not require", r.stderr)

    def test_a_viewer_module_nothing_requires_stops_the_setup(self):
        m = "github.com/action-state-group/actionstate/report/viewer/go"
        for extra in ("", f"// {m}\n", f"replace {m} => ./x\n"):
            with self.subTest(extra=extra):
                shutil.rmtree(self.tmp / "remote", ignore_errors=True)
                shutil.rmtree(self.tmp / "tools", ignore_errors=True)
                r, _, _ = self.viewer_setup(f"module example.com/x\n\ngo 1.21\n\n{extra}")
                self.assertIn(f"does not require {m}", r.stderr)


if __name__ == "__main__":
    unittest.main()
