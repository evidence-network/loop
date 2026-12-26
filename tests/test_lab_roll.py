"""Tests for `lab/lab.sh roll` (loop#535) and lab/roll.py: rolling the lab nodes onto a staged build.

Run: python3 -B -m unittest tests.test_lab_roll -v
Nothing here touches a real lab. A throwaway LAB_DIR is brought up by `lab.sh start` with fake nodes (copies of bash that run
tests/lab_roll_fake_node.py as their console and API, so /proc/<pid>/exe carries each build's own sha256) in a tmux
server of its own, then rolled onto a second staged dir with a fake asg-live-env. The live lab-1..4 are never named.
The rolled-lab tests read /proc and skip loudly where there is none.
"""
import atexit
import hashlib
import json
import os
import sqlite3
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAB = ROOT / "lab" / "lab.sh"

# lab.sh starts and kills tmux sessions. Every tmux call this module makes, its cleanups included, goes to a private
# tmux server, never the one the person (or agent) running the tests works in: drop TMUX and TMUX_PANE, point
# TMUX_TMPDIR at a directory of our own, and stop that server when the run ends (loop#490). tests/test_lab_bringup.py
# checks every module that runs lab/lab.sh holds this block.
if not os.environ.get("LOOP_TEST_TMUX_TMPDIR"):
    # Under /tmp, not $TMPDIR: tmux's socket path must stay under the 104-byte limit of a Unix socket name.
    os.environ["LOOP_TEST_TMUX_TMPDIR"] = tempfile.mkdtemp(prefix="loop-test-tmux-", dir="/tmp")
    atexit.register(lambda d=os.environ["LOOP_TEST_TMUX_TMPDIR"]: (
        shutil.which("tmux") and subprocess.run(["tmux", "kill-server"], capture_output=True,
                                                 env={**os.environ, "TMUX_TMPDIR": d}),
        shutil.rmtree(d, ignore_errors=True)))
os.environ.pop("TMUX", None)
os.environ.pop("TMUX_PANE", None)
os.environ["TMUX_TMPDIR"] = os.environ["LOOP_TEST_TMUX_TMPDIR"]
sys.path.insert(0, str(ROOT / "tests"))
sys.path.insert(0, str(ROOT / "lab"))
import roll  # noqa: E402
from lab_ports import hold_ports  # noqa: E402
from test_lab_bringup import BUILD, LabRoot, make_capsules_archive, new_tree  # noqa: E402

HAS_PROC = Path("/proc/self/exe").exists()
NODES = ("lab-1", "lab-2", "lab-3")
POLICY = {"lab-1": 20000, "lab-2": 9000, "lab-3": 20000}  # lab.sh start's default LAB_PAY_POLICY

SERVE = r'''# the fake node: run by a copy of bash as `mesh-llm serve --config ...` (this file is ./serve)
cfg= console= api=
while [ $# -gt 0 ]; do case $1 in --config) cfg=$2; shift 2 ;; --console) console=$2; shift 2 ;; --port) api=$2; shift 2 ;; *) shift ;; esac; done
home=$(dirname "$cfg"); name=$(basename "$home"); stage=$(dirname "$MESH_LLM_NATIVE_RUNTIME_BUNDLE_DIR")
grep -q "^$name: exit" "$stage/behave" 2> /dev/null && { echo "planted failure: $name exits" >&2; exit 1; }
mkdir -p "$home/.local/share/capsules" "$home/.mesh-llm"
printf '%064d\n' 7 > "$home/.local/share/capsules/self-peer-id"
[ -f "$home/.mesh-llm/key" ] || echo "key-$name-$RANDOM$RANDOM" > "$home/.mesh-llm/key"
caps=$(sed -n 's/^command = "\(.*\)"$/\1/p' "$cfg")
# A newer payment plugin migrates its ledger at start (schema 6 to 7) and holds it open in WAL mode until it is stopped (loop#565).
if grep -q "^$name: migrate" "$stage/behave" 2> /dev/null && [ -f "$home/payments/payments.sqlite3" ]; then
  python3 -c 'import sqlite3, sys, time
c = sqlite3.connect(sys.argv[1]); c.execute("PRAGMA journal_mode=WAL"); c.execute("PRAGMA wal_autocheckpoint=0")
c.execute("INSERT INTO settled VALUES (2)"); c.execute("PRAGMA user_version=7"); c.commit(); time.sleep(120)' "$home/payments/payments.sqlite3" &
fi
"$caps" -c 'sleep 60; :' &
"$home/.mesh-llm/plugins/installed/pay-lightning/pay-lightning" -c 'sleep 60; :' &
"$home/.mesh-llm/plugins/installed/lexe-wallet/lexe-wallet" -c 'sleep 60; :' &
python3 -B "$FAKE_NODE" "$console" "$api" "$name" "$home" "$stage/behave" &
trap 'pkill -P $$ 2> /dev/null; exit 0' TERM
wait
'''

PLUGINS = r'''# the fake `mesh-llm plugins install --name N --version V --archive A` and `plugins enable N` (this file is ./plugins)
verb=$1; shift
case $verb in enable) exit 0 ;; install) ;; *) exit 2 ;; esac
while [ $# -gt 0 ]; do case $1 in --name) name=$2; shift 2 ;; --version) ver=$2; shift 2 ;; --archive) a=$2; shift 2 ;; *) shift ;; esac; done
fail=0
case " ${PLUGINS_FAIL:-} " in *" $(basename "$HOME") "*) fail=1 ;; esac
[ -z "${PLUGINS_FAIL_PLUGIN:-}" ] || [ "$PLUGINS_FAIL_PLUGIN" = "$name" ] || fail=0
if [ $fail = 1 ]; then
  [ -z "${PLUGINS_PARTIAL:-}" ] || rm -rf "$HOME/.mesh-llm/plugins/installed/$name"  # a half-done install: the old package already gone
  echo "planted install failure" >&2; exit 1
fi
t=$(mktemp -d) && tar -xzf "$a" -C "$t" || exit 1
rm -rf "$HOME/.mesh-llm/plugins/installed/$name" && mkdir -p "$HOME/.mesh-llm/plugins/installed" "$HOME/.mesh-llm/plugins/$name" || exit 1
mv "$t/$name" "$HOME/.mesh-llm/plugins/installed/$name" && rm -rf "$t"
inst="$HOME/.mesh-llm/plugins/installed/$name"
python3 -c 'import json, sys, os
n, v, path, out = sys.argv[1:]
m = json.load(open(path + "/plugin-manifest.json"))
w = m.get("web_ui")
if isinstance(w, dict):  # what the host adds at install (archive.rs validate_web_ui_assets)
    ok = os.path.isdir(path + "/bundle")
    w["asset_root"] = "bundle" if ok else None
    w["validation"] = {"status": "valid" if ok else "invalid"}
json.dump({"name": n, "installed_version": v, "install_path": path, "enabled": True, "manifest": m}, open(out, "w"))' \
  "$name" "$ver" "$inst" "$HOME/.mesh-llm/plugins/$name/plugin-install.json"
'''

REPOINT = r'''#!/bin/bash
echo "$*" >> "$REPOINT_LOG"
echo "keys: $LAB_REPOINT_KEYS" >> "$REPOINT_LOG.keys"
case "${REPOINT_MODE:-ok}" in
  ok) echo "LIVE_ENV /home/looplab/env now abc123 (was backed up to /home/looplab/env.pre-1; rollback: mv /home/looplab/env.pre-1 /home/looplab/env)" ;;
  fail) echo "refused: LIVE_RUN exists"; exit 3 ;;
  touched-fail) echo "LIVE_ENV /home/looplab/env now abc123 (was backed up to /home/looplab/env.pre-1; rollback: mv /home/looplab/env.pre-1 /home/looplab/env)"; echo "check failed"; exit 1 ;;
  break-old) rm -f "$REPOINT_BREAK"; echo "refused"; exit 3 ;;
  replace-old) printf x >> "$REPOINT_BREAK"; echo "refused"; exit 3 ;;
  break-kit) rm -f $REPOINT_BREAK/lab-2.sh; echo "refused"; exit 3 ;;
  break-paykit) rm -rf $REPOINT_BREAK/pay.lab-2/installed; echo "refused"; exit 3 ;;
  break-capkit) rm -rf $REPOINT_BREAK/cap.lab-2/installed; echo "refused"; exit 3 ;;
  break-capsaved) rm -f $REPOINT_BREAK/cap.lab-2/saved; echo "refused"; exit 3 ;;
esac
'''


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def read_policy(console_port):
    req = urllib.request.Request(f"http://127.0.0.1:{console_port}/api/plugins/pay-lightning/tools/control",
                                 data=b'{"command":"policy"}', headers={"Content-Type": "application/json"})
    return roll.policy(urllib.request.urlopen(req, timeout=10).read().decode())


class RollUnitTest(unittest.TestCase):
    """lab/roll.py: reading and rewriting a saved launcher and config, and reading a policy."""


    def test_stage_runs_the_runtime_recipe_only_when_the_mesh_llm_justfile_has_one(self):
        # loop#543: at mesh-llm 3f8da458 `just runtime` is gone (release-build builds the runtime), and stage died on it after a 16 minute build.
        fn = next(l for l in LAB.read_text().splitlines() if l.startswith("just_has()"))
        with tempfile.TemporaryDirectory() as d:
            for name, summary, want in (("old", "build default runtime smoke", 0), ("new", "build default release-build release-runtime-build", 1), ("runtime-first", "runtime " + "x " * 5000, 0)):
                just = Path(d) / name / "just"
                just.parent.mkdir()
                just.write_text(f"#!/bin/sh\n[ \"$1\" = --summary ] && echo '{summary}'\n")
                just.chmod(0o755)
                r = subprocess.run(["bash", "-c", fn + "\njust_has runtime"], env={"PATH": f"{just.parent}:/usr/bin:/bin"})
                self.assertEqual(r.returncode, want, name)
            # Just fails (no justfile, an error).
            bad = Path(d) / "bad" / "just"
            bad.parent.mkdir()
            bad.write_text("#!/bin/sh\nexit 1\n")
            bad.chmod(0o755)
            # A failing `just --summary` is "could not tell" (2), never "no recipe".
            self.assertEqual(subprocess.run(["bash", "-c", "set -euo pipefail\n" + fn + "\njust_has runtime || exit $?"], env={"PATH": f"{bad.parent}:/usr/bin:/bin"}).returncode, 2)
    def files(self):
        t = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, t)
        launcher, config = t / "lab-1.sh", t / "config.toml"
        launcher.write_text("#!/usr/bin/env bash\n# lab-1: started by lab/lab.sh. No relay, never --publish.\necho $$ > /l/run/lab-1.pid\n"
                            "exec env -u CAPSULES_PEER_KEYS HOME=/l/nodes/lab-1 MESH_LLM_NATIVE_RUNTIME_BUNDLE_DIR=/old\\ dir/native-runtimes "
                            "CAPSULES_HOST_CONSOLE_URL=http://127.0.0.1:9811 /old\\ dir/mesh-llm serve --config /l/nodes/lab-1/config.toml "
                            "--port 9801 --headless < /dev/null >> /l/logs/lab-1.log 2>&1\n")
        config.write_text('version = 1\n\n[[plugin]]\nname = "capsules"\nenabled = true\ncommand = "/old dir/capsules"\nargs = []\n')
        return launcher, config

    def test_paths_reads_the_old_build_through_bash_escapes(self):
        launcher, config = self.files()
        self.assertEqual(roll.paths(launcher, config), ("/old dir/mesh-llm", "/old dir/native-runtimes", "/old dir/capsules"))

    def test_apply_changes_the_three_build_paths_and_nothing_else(self):
        launcher, config = self.files()
        before_l, before_c = launcher.read_text(), config.read_text()
        launcher.chmod(0o700)
        roll.apply(str(launcher), str(config), "/s/ml-1/mesh-llm", "/s/ml-1/native-runtimes", "/s/ml-1/capsules")
        self.assertEqual(roll.paths(launcher, config), ("/s/ml-1/mesh-llm", "/s/ml-1/native-runtimes", "/s/ml-1/capsules"))
        self.assertEqual(launcher.read_text().replace("/s/ml-1/mesh-llm", "/old\\ dir/mesh-llm").replace("/s/ml-1/native-runtimes", "/old\\ dir/native-runtimes"), before_l)
        self.assertEqual(config.read_text().replace("/s/ml-1/capsules", "/old dir/capsules"), before_c)
        self.assertEqual(launcher.stat().st_mode & 0o777, 0o700)

    def test_apply_keeps_a_node_on_its_installed_capsules_command(self):
        # loop#652: the caller names the installed copy as the command; the staged dir's capsules never enters the config.
        launcher, config = self.files()
        inst = "/l/nodes/lab-1/.mesh-llm/plugins/installed/capsules/capsules"
        roll.apply(str(launcher), str(config), "/s/ml-1/mesh-llm", "/s/ml-1/native-runtimes", inst)
        self.assertEqual(roll.paths(launcher, config)[2], inst)
        self.assertNotIn("/s/ml-1/capsules", config.read_text())

    def test_apply_adds_the_runtime_a_launcher_lacked_and_refuses_an_unsafe_path(self):
        launcher, config = self.files()
        launcher.write_text(launcher.read_text().replace(" MESH_LLM_NATIVE_RUNTIME_BUNDLE_DIR=/old\\ dir/native-runtimes", ""))
        roll.apply(str(launcher), str(config), "/s/m", "/s/rt", "/s/c")
        self.assertEqual(roll.paths(launcher, config)[1], "/s/rt")
        with self.assertRaises(SystemExit):
            roll.apply(str(launcher), str(config), "/s/m x", "/s/rt", "/s/c")

    def test_a_policy_is_found_at_any_depth_and_a_missing_one_is_refused(self):
        want = {"mode": "automatic", "daily_budget_msat": 9000}
        self.assertEqual(roll.policy(json.dumps(want)), want)
        self.assertEqual(roll.policy(json.dumps({"ok": True, "result": {**want, "extra": 1}})), want)
        self.assertEqual(roll.policy(json.dumps({"content": [{"text": json.dumps(want)}]})), want)
        for bad in ("not json", json.dumps({"ok": True}), json.dumps({"mode": 3}), json.dumps({"mode": "x", "daily_budget_msat": "9"})):
            with self.assertRaises(SystemExit):
                roll.policy(bad)


class RollDryRunTest(LabRoot):
    def test_the_plan_names_every_step_and_changes_nothing(self):
        before = sorted(p.name for p in self.tmp.rglob("*"))
        r = self.run_lab("--dry-run", "roll", "/stage/ml-aaaaaaaaaaaa-capbbbbbbbbbbbb", "labenv-1129.sh", LAB_PAYMENTS="lab-1 lab-2",
                         LAB_PAY_PLUGIN="pay-lightning", PAY_LIGHTNING_BIN="/p", LEXE_PLUGIN="/l")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        for text in ("verify /stage/ml-aaaaaaaaaaaa-capbbbbbbbbbbbb against its marker", "kit " + str(self.lab / "roll"),
                     'kill -TERM', "the witness, the relay and the tunnel are not touched", "build paths only",
                     "lab-1's invite token must hash to the recorded sha256", "asg-live-env repoint labenv-1129.sh",
                     "on any failure after the first change"):
            self.assertIn(text, out)
        self.assertEqual(out.count("/api/plugins/pay-lightning/tools/control"), 4)  # a read and a restore for each of two nodes
        self.assertIn("/stage/ml-aaaaaaaaaaaa-capbbbbbbbbbbbb/mesh-llm", out)
        self.assertNotIn("--join-file", out)  # the nodes start from their saved launchers: no new mesh, no new token
        self.assertNotIn("invite.token.tmp", out)
        self.assertFalse(self.lab.exists())  # nothing written, no tmux session
        self.assertEqual(before, sorted(p.name for p in self.tmp.rglob("*")))

    def test_it_needs_a_staged_dir_and_an_env_file_and_refuses_unsafe_names(self):
        for args in ((), ("/stage/x",), ("relative", "labenv.sh"), ("/stage/a b", "labenv.sh"), ("/stage/x", "a;b")):
            r = self.run_lab("--dry-run", "roll", *args)
            self.assertEqual(r.returncode, 2, args)
        self.assertIn("usage: lab.sh", self.run_lab("--dry-run", "roll").stderr)

    def test_tmux_isolation_block_is_present(self):
        self.assertIn('os.environ["TMUX_TMPDIR"] = os.environ["LOOP_TEST_TMUX_TMPDIR"]', Path(__file__).read_text())


@unittest.skipUnless(HAS_PROC and shutil.which("tmux"), "SKIPPED LOUDLY: the rolled-lab tests read /proc and need tmux: Linux only")
class RollTest(LabRoot):
    """A throwaway lab of three fake nodes, started by `lab.sh start` on the old build, rolled onto a staged one."""

    def bash_copy(self, path, tail):
        path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(shutil.which("bash"), path)
        path.write_bytes(path.read_bytes() + tail)  # the same program, another sha256
        path.chmod(0o755)
        return path

    def stage_dir(self, name, tail):
        d = self.tmp / "stage" / name
        self.bash_copy(d / "mesh-llm", b"mesh" + tail)
        self.bash_copy(d / "capsules", b"caps" + tail)
        (d / "native-runtimes").mkdir(exist_ok=True)
        (d / "native-runtimes" / "libfake.so").write_text("x")
        (d / "mesh-llm.commit").write_text(self.mesh[1] + "\n")
        (d / "capsules.commit").write_text(self.cap[0] + "\n")
        make_capsules_archive(d)
        self.mark(d)
        return d

    def mark(self, d):
        lines = []
        for p in sorted(f"./{f.relative_to(d).as_posix()}" for f in d.rglob("*") if f.is_file() and f.name != ".asg-lab-rebuild"):
            lines.append(f"{sha(d / p)}  {p}")
        (d / ".asg-lab-rebuild").write_text("\n".join(lines) + "\n")

    def setUp(self):
        super().setUp()
        self.port = hold_ports(self)[0]
        self.session = f"loop-lab-test-{os.getpid()}-{abs(hash(self.id())) % 100000}"
        self.addCleanup(subprocess.run, ["tmux", "kill-session", "-t", f"={self.session}"], capture_output=True)
        # The old build: bash copies standing in for mesh-llm and the capsules plugin; the new build's source trees sit beside it.
        self.old = self.stage_dir("old-build", b"old")
        self.new = self.stage_dir(f"ml-{self.mesh[1][:12]}-cap{self.cap[0][:12]}", b"new")
        (self.tmp / "stage" / "src").mkdir()
        (self.tmp / "stage" / "src" / f"mesh-llm-{self.mesh[1]}").symlink_to(self.tmp / "mesh-llm")
        (self.tmp / "stage" / "src" / f"capsules-{self.cap[0]}").symlink_to(self.tmp / "capsules")
        self.pay = self.bash_copy(self.tmp / "bin" / "pay-lightning", b"pay")
        self.lexe = self.bash_copy(self.tmp / "bin" / "lexe-wallet", b"lexe")
        (self.root / "serve").write_text(SERVE)  # the tmux windows run in this directory: `mesh-llm serve` runs it
        (self.root / "plugins").write_text(PLUGINS)  # and lab.sh runs here: `mesh-llm plugins install` runs this one
        repoint = self.tmp / "bin" / "asg-live-env"
        repoint.write_text(REPOINT)
        repoint.chmod(0o755)
        self.repoint_log = self.tmp / "repoint.log"
        self.lab.mkdir()
        (self.lab / "build.json").write_text(json.dumps(BUILD))
        for n in NODES:
            for plug, src in (("pay-lightning", self.pay), ("lexe-wallet", self.lexe)):
                f = self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "installed" / plug / plug
                f.parent.mkdir(parents=True)
                shutil.copy(src, f)
        self.env.update({"MESH_LLM_BIN": str(self.old / "mesh-llm"), "CAPSULES_BIN": str(self.old / "capsules"),
                         "MESH_LLM_RUNTIME": str(self.old / "native-runtimes"), "LAB_MODEL": str(self.tmp / "m.gguf"),
                         "LAB_PAYMENTS": "lab-1 lab-2 lab-3", "LAB_PAY_PLUGIN": "pay-lightning", "PAY_LIGHTNING_BIN": str(self.pay),
                         "LEXE_PLUGIN": str(self.lexe), "LAB_KEY_SETTLE": "0", "LAB_UP_SECONDS": "1", "LAB_PORT_BASE": str(self.port),
                         "LAB_TMUX_SESSION": self.session, "FAKE_NODE": str(ROOT / "tests" / "lab_roll_fake_node.py"),
                         "ASG_LIVE_ENV": str(repoint), "REPOINT_LOG": str(self.repoint_log), "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}"})
        r = self.run_lab("start")
        self.addCleanup(lambda: self.run_lab("stop"))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # A witness-like process the roll must leave alone (no run/witness.sh, so `running` ignores it).
        self.witness = subprocess.Popen(["sleep", "300"])
        self.addCleanup(lambda: (self.witness.kill(), self.witness.wait()))
        (self.lab / "run" / "witness.pid").write_text(f"{self.witness.pid}\n")
        self.before = self.state()

    def console(self, n):
        return self.port + 10 + int(n[-1])

    def exe_sha(self, n):
        pid = (self.lab / "run" / f"{n}.pid").read_text().strip()
        return sha(f"/proc/{pid}/exe")

    def state(self):
        return {"token": (self.lab / "run" / "invite.token").read_text(),
                "keys": {n: (self.lab / "nodes" / n / ".mesh-llm" / "key").read_text() for n in NODES},
                "policy": {n: read_policy(self.console(n)) for n in NODES},
                "sha": {n: self.exe_sha(n) for n in NODES}}

    def roll(self, **env):
        return self.run_lab("roll", str(self.new), "labenv-test.sh", **{"REPOINT_MODE": "ok", **env})

    def behave(self, *lines):
        (self.new / "behave").write_text("\n".join(lines) + "\n")
        self.mark(self.new)  # the marker covers every file of the staged dir

    def assert_old_build_with_old_policy(self, r):
        s = self.state()
        self.assertEqual(s["sha"], self.before["sha"], r.stderr)
        self.assertEqual(s["policy"], self.before["policy"], r.stderr)
        self.assertEqual(s["keys"], self.before["keys"])
        self.assertEqual((self.lab / "build.json").read_text(), json.dumps(BUILD))
        self.assertIsNone(self.witness.poll())

    def test_the_routing_wait_uses_the_id_lab_1_lists_not_the_saved_advertised_name(self):
        # loop#543: with an HF ref, /v1/models lists the id with its @revision and run/model-name holds the advertised name
        # without it; a roll that waited for the saved name timed out on lab-2 (live run 46695699472) and on its rollback too.
        # Each build lists its own id; the roll's environment names no model (the live lab names its ref, this one does not).
        (self.old / "model-id").write_text("o/r:q4@old\n")
        (self.new / "model-id").write_text("o/r:q4@new\n")
        self.mark(self.new)
        (self.lab / "run" / "model-name").write_text("o/r:q4\n")
        r = self.roll()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("rolled onto", r.stdout)
        self.assertEqual((self.lab / "run" / "model-name").read_text(), "o/r:q4\n")  # the request name is not changed

    def test_the_rollback_waits_on_the_id_the_old_build_lists(self):
        # The new build's routing passes on its own id, lab-3 then dies: the rollback must wait on the old build's id, not the new one's.
        (self.old / "model-id").write_text("o/r:q4@old\n")
        (self.new / "model-id").write_text("o/r:q4@new\n")
        self.behave("lab-3: exit")
        r = self.roll()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("rolled back", r.stderr)
        self.assert_old_build_with_old_policy(r)

    def test_a_roll_moves_every_node_to_the_staged_build_and_keeps_the_mesh_and_policies(self):
        r = self.roll()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        s = self.state()
        self.assertEqual(set(s["sha"].values()), {sha(self.new / "mesh-llm")})
        self.assertNotEqual(s["sha"], self.before["sha"])
        self.assertEqual(s["policy"], {n: {"mode": "automatic", "daily_budget_msat": b} for n, b in POLICY.items()})
        self.assertEqual((s["token"], s["keys"]), (self.before["token"], self.before["keys"]))  # no new mesh, token or key
        self.assertNotIn("--join-file", (self.lab / "run" / "lab-1.sh").read_text())
        for n in NODES:
            self.assertIn(f'command = "{self.lab}/nodes/{n}/.mesh-llm/plugins/installed/capsules/capsules"', (self.lab / "nodes" / n / "config.toml").read_text())
            self.assertEqual(sha(self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "installed" / "capsules" / "capsules"), sha(self.new / "capsules"))
        self.assertIn("rolled onto", r.stdout)
        self.assertEqual(self.repoint_log.read_text().split("\n").count("repoint labenv-test.sh"), 1)
        kit, = (self.lab / "roll").iterdir()
        self.assertEqual((kit / "state").read_text().strip(), "done")
        self.assertEqual(oct(kit.stat().st_mode & 0o777), "0o700")
        for n in NODES:  # the kit holds the old launcher, config and the recorded policy, and never the token
            self.assertIn(str(self.old / "mesh-llm"), (kit / f"{n}.sh").read_text())
            self.assertEqual(json.loads((kit / f"policy.{n}.json").read_text())["daily_budget_msat"], POLICY[n])
        self.assertNotIn(self.before["token"].strip(), "".join(f.read_text() for f in kit.iterdir() if f.is_file()))
        self.assertIsNone(self.witness.poll())  # the witness is no node: the roll leaves it
        self.assertEqual(self.run_lab("running", MESH_LLM_BIN=str(self.new / "mesh-llm"), CAPSULES_BIN=str(self.new / "capsules")).returncode, 0)

    def test_a_staged_build_that_fails_check_is_refused_before_anything_is_touched(self):
        self.lock(self.mesh[0], "cd" * 20, "v0.1.5")  # a PR pin the new build's tree lacks
        r = self.roll()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("fails lab.sh check", r.stderr)
        self.assertFalse((self.lab / "roll").exists() and any((self.lab / "roll").iterdir()))
        self.assert_old_build_with_old_policy(r)
        self.assertFalse(self.repoint_log.exists())

    def test_refusals_before_the_first_change_leave_the_lab_as_it_was(self):
        for what, mutate, text in (
            ("a dir without a marker", lambda: (self.new / ".asg-lab-rebuild").unlink(), "has no marker"),
            ("a file changed after staging", lambda: (self.new / "native-runtimes" / "libfake.so").write_text("y"), "does not match its marker"),
        ):
            with self.subTest(what):
                mutate()
                r = self.roll()
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertIn(text, r.stderr)
                self.assertFalse(any((self.lab / "roll").iterdir()) if (self.lab / "roll").exists() else False)
                self.assert_old_build_with_old_policy(r)
                self.new = self.stage_dir(self.new.name, b"new")
                (self.new / "behave").unlink(missing_ok=True)

    def test_a_policy_read_that_answers_no_policy_rolls_back(self):
        self.behave("lab-2: garbage")  # the new build's lab-2 answers a policy read with no policy in it
        r = self.roll()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("cannot restore lab-2's pay-lightning policy and read it back", r.stderr)
        self.assert_old_build_with_old_policy(r)

    def test_a_node_that_is_down_refuses_the_roll(self):
        subprocess.run(["kill", "-TERM", (self.lab / "run" / "lab-2.pid").read_text().strip()])
        time.sleep(1.5)
        r = self.roll()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("lab-2's console does not answer", r.stderr)

    def test_a_lab_with_a_saved_lab_4_launcher_refuses_a_roll_that_does_not_know_it(self):
        (self.lab / "run" / "lab-4.sh").write_text("#!/bin/bash\n")
        r = self.roll()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("lab-4 has a saved launcher", r.stderr)

    def test_a_node_that_does_not_start_rolls_every_node_back(self):
        self.behave("lab-2: exit")
        r = self.roll()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("roll FAILED at 'start lab-2'", r.stderr)
        self.assertIn("rolled back", r.stderr)
        self.assert_old_build_with_old_policy(r)
        self.assertFalse(self.repoint_log.exists())
        kit, = (self.lab / "roll").iterdir()
        self.assertIn("failed at 'start lab-2'", (kit / "state").read_text())

    def test_a_policy_that_does_not_read_back_rolls_back(self):
        self.behave("lab-3: nopolicy")
        r = self.roll()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("cannot restore lab-3's pay-lightning policy and read it back", r.stderr)
        self.assert_old_build_with_old_policy(r)

    def test_a_lab_1_that_restarts_into_another_mesh_rolls_back(self):
        self.behave("lab-1: badtoken")
        r = self.roll()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("a different invite token: that is a new mesh", r.stderr)
        self.assert_old_build_with_old_policy(r)

    def test_a_repoint_that_changed_nothing_rolls_the_nodes_back(self):
        r = self.roll(REPOINT_MODE="fail")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("asg-live-env repoint failed", r.stderr)
        self.assertIn("refused: LIVE_RUN exists", r.stderr)
        self.assert_old_build_with_old_policy(r)

    def test_a_repoint_that_replaced_the_live_env_then_failed_rolls_back_and_says_a_person_must_look(self):
        r = self.roll(REPOINT_MODE="touched-fail")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("the live env file WAS repointed and is NOT restored", r.stderr)
        self.assertIn("a person must look", r.stderr)
        self.assert_old_build_with_old_policy(r)  # the nodes themselves are back

    def test_a_rollback_that_cannot_start_the_old_build_exits_3(self):
        r = self.roll(REPOINT_MODE="break-old", REPOINT_BREAK=str(self.old / "mesh-llm"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("ROLL ROLLBACK INCOMPLETE: a person must look", r.stderr)
        self.assertIsNone(self.witness.poll())

    def test_the_old_staged_capsules_is_not_what_the_rolled_back_nodes_run(self):
        # loop#652: a node runs its installed copy, so losing the old staged binary mid-roll does not touch the rollback.
        r = self.roll(REPOINT_MODE="break-old", REPOINT_BREAK=str(self.old / "capsules"))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("rolled back", r.stderr)
        self.assertEqual({n: self.exe_sha(n) for n in NODES}, self.before["sha"])

    def test_a_replaced_old_binary_is_not_certified_as_the_recorded_build(self):
        r = self.roll(REPOINT_MODE="replace-old", REPOINT_BREAK=str(self.old / "mesh-llm"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("not every node runs its recorded build", r.stderr)

    def test_one_node_whose_kit_file_is_lost_does_not_stop_the_others_from_coming_back(self):
        r = self.roll(REPOINT_MODE="break-kit", REPOINT_BREAK=str(self.lab / "roll" / "*"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("cannot restore lab-2's launcher and config", r.stderr)
        s = self.state()
        self.assertEqual((s["sha"]["lab-1"], s["sha"]["lab-3"]), (self.before["sha"]["lab-1"], self.before["sha"]["lab-3"]))
        self.assertEqual(s["policy"]["lab-1"], self.before["policy"]["lab-1"])
        self.assertIsNone(self.witness.poll())

    # --- the payment plugin (loop#565) ---
    def registration(self, n, version="0.1.2-old", manifest=None):
        reg = self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "pay-lightning" / "plugin-install.json"
        reg.parent.mkdir(parents=True, exist_ok=True)
        reg.write_text(json.dumps({"name": "pay-lightning", "installed_version": version, "enabled": True, "manifest": {"old": True} if manifest is None else manifest,
                                   "install_path": str(self.installed(n).parent)}))
        return reg

    def with_pay(self, same=False):
        """A lock with a pay-lightning row, a staged dir that carries its package, and a ledger and wallet in each paying node."""
        tree = new_tree(self.tmp / "pay-lightning", 1)[0]
        lock = self.root / "versions.lock"
        lock.write_text(lock.read_text() + f"pay-lightning Mesh-LLM/ln-payments-plugin {tree}\n")
        (self.tmp / "stage" / "src" / f"pay-lightning-{tree}").symlink_to(self.tmp / "pay-lightning")
        pkg = self.tmp / "pkg"
        if same:
            (pkg / "pay-lightning").mkdir(parents=True)
            shutil.copy(self.pay, pkg / "pay-lightning" / "pay-lightning")  # the binary every node runs already
        else:
            self.bash_copy(pkg / "pay-lightning" / "pay-lightning", b"paynew")
        (pkg / "pay-lightning" / "plugin.toml").write_text('name = "pay-lightning"\nversion = "0.2.0-test"\n')
        (pkg / "pay-lightning" / "plugin-manifest.json").write_text("{}\n")
        subprocess.run(["tar", "-czf", str(self.new / "pay-lightning.tar.gz"), "-C", str(pkg), "pay-lightning"], check=True)
        shutil.copytree(pkg / "pay-lightning", self.new / "pay-lightning")
        (self.new / "pay-lightning" / "pay-lightning.commit").write_text(tree + "\n")
        self.mark(self.new)
        self.ledger = {}
        for n in NODES:
            home = self.lab / "nodes" / n
            (home / "payments" / "wallets").mkdir(parents=True)
            (home / "payments" / "wallets" / "seed").write_text("secret")
            db = sqlite3.connect(home / "payments" / "payments.sqlite3")  # a schema-6 ledger, closed: no WAL
            db.execute("CREATE TABLE settled (n INTEGER)"); db.execute("INSERT INTO settled VALUES (1)"); db.execute("PRAGMA user_version=6")
            db.commit(); db.close()
            (home / "payments" / "payment.json").write_text("{}")
            self.registration(n)
            (home / ".mesh-llm" / "payments").symlink_to("../payments")
            self.ledger[n] = {f.name: f.read_bytes() for f in (home / "payments").iterdir() if f.is_file()}
        self.regs = {n: self.registration_path(n).read_bytes() for n in NODES}
        return sha(self.new / "pay-lightning" / "pay-lightning")

    def registration_path(self, n):
        return self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "pay-lightning" / "plugin-install.json"

    def ledger_state(self, n):
        db = sqlite3.connect(self.lab / "nodes" / n / "payments" / "payments.sqlite3")
        try:
            return db.execute("PRAGMA user_version").fetchone()[0], [r[0] for r in db.execute("SELECT n FROM settled")]
        finally:
            db.close()

    def installed(self, n):
        return self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "installed" / "pay-lightning" / "pay-lightning"

    def assert_old_pay_and_ledger(self, nodes=NODES):
        for n in nodes:
            self.assertEqual(sha(self.installed(n)), sha(self.pay), n)
            self.assertEqual(self.registration_path(n).read_bytes(), self.regs[n], n)  # the old registration, byte for byte
            got = {f.name: f.read_bytes() for f in (self.lab / "nodes" / n / "payments").iterdir() if f.is_file()}
            self.assertEqual(got, self.ledger[n], n)  # byte for byte, and no WAL the newer plugin left
            self.assertEqual(self.ledger_state(n), (6, [1]), n)  # the old binary's schema opens as it was

    def test_a_roll_installs_the_staged_pay_lightning_on_every_paying_node_and_keeps_the_old_one(self):
        new_pay = self.with_pay()
        r = self.roll()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kit, = (self.lab / "roll").iterdir()
        self.assertEqual((kit / "pay.old.sha").read_text().strip(), sha(self.pay))
        for n in NODES:
            self.assertEqual(sha(self.installed(n)), new_pay)
            reg = self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "pay-lightning" / "plugin-install.json"
            self.assertEqual(json.loads(reg.read_text())["installed_version"], "0.2.0-test")
            self.assertTrue((kit / f"pay.{n}" / "saved").exists())
            self.assertEqual(sha(kit / f"pay.{n}" / "installed" / "pay-lightning"), sha(self.pay))
            self.assertEqual((kit / f"pay.{n}" / "ledger" / "payments.sqlite3").read_bytes(), self.ledger[n]["payments.sqlite3"])
            self.assertEqual([p for p in (kit / f"pay.{n}").rglob("*") if "wallets" in p.parts or p.name == "seed"], [])
        self.assertIn("PAY_LIGHTNING_BIN PAY_LIGHTNING_ARCHIVE PAY_LIGHTNING_SHA256 PAY_LIGHTNING_SRC", Path(f"{self.repoint_log}.keys").read_text())
        self.assertEqual(self.run_lab("running", MESH_LLM_BIN=str(self.new / "mesh-llm"), CAPSULES_BIN=str(self.new / "capsules"),
                                      PAY_LIGHTNING_BIN=str(self.new / "pay-lightning" / "pay-lightning")).returncode, 0)

    def test_a_node_already_on_the_staged_pay_lightning_package_is_not_reinstalled(self):
        self.with_pay(same=True)
        for n in ("lab-1", "lab-2"):  # registered from this very package
            self.registration(n, version="0.2.0-test", manifest={})
        r = self.roll()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("lab-1 already has the staged pay-lightning package: not reinstalled", r.stdout)
        kit, = (self.lab / "roll").iterdir()
        self.assertEqual(sorted(p.name for p in kit.glob("pay.lab-*")), ["pay.lab-3"])  # the same binary under another registration
        self.assertIn("lab-3 has the staged binary under another registration (manifest and installed_version differ)", r.stdout)
        self.assertEqual(json.loads(self.registration_path("lab-3").read_text())["installed_version"], "0.2.0-test")

    def test_a_staged_dir_without_pay_lightning_is_refused_when_the_lock_has_the_row(self):
        self.with_pay()
        shutil.rmtree(self.new / "pay-lightning")
        (self.new / "pay-lightning.tar.gz").unlink()
        self.mark(self.new)
        r = self.roll()
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("holds no staged pay-lightning", r.stderr)
        self.assert_old_build_with_old_policy(r)
        self.assert_old_pay_and_ledger()

    def test_a_roll_that_fails_after_the_install_puts_the_old_plugin_and_ledger_back(self):
        self.with_pay()
        self.behave("lab-3: exit")
        r = self.roll()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("rolled back", r.stderr)
        self.assert_old_build_with_old_policy(r)
        self.assert_old_pay_and_ledger()

    def test_an_install_that_fails_rolls_back_every_node(self):
        self.with_pay()
        r = self.roll(PLUGINS_FAIL="lab-3")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("cannot install the staged pay-lightning for lab-3", r.stderr)
        self.assert_old_build_with_old_policy(r)
        self.assert_old_pay_and_ledger()

    def test_a_ledger_the_newer_plugin_changed_is_restored_kept_and_its_node_left_for_a_person(self):
        # lab-3's newer plugin migrated its ledger (and could have settled) before the rollback: the snapshot goes back so the old
        # binary could open it, the changed ledger is kept, and this rollback does not start lab-3 (exit 3: live_daily keeps its lock, so
        # no later run starts on the lab before a person has compared the two).
        self.with_pay()
        self.behave("lab-3: migrate", "lab-3: nopolicy")
        r = self.roll()
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("a person must compare them", r.stderr)
        self.assertIn("lab-3 is not started", r.stderr)
        self.assert_old_pay_and_ledger()  # a WAL holding schema 7 would replay into the snapshot: it is gone, the snapshot opens as 6
        kit, = (self.lab / "roll").iterdir()
        after = kit / "pay.lab-3" / "ledger.after"
        self.assertTrue((after / "payments.sqlite3-wal").exists())
        self.assertFalse((kit / "pay.lab-1" / "ledger.after").exists())
        self.assertIn("pay-hold: lab-3", r.stdout.splitlines())
        s = {n: self.exe_sha(n) for n in ("lab-1", "lab-2")}
        self.assertEqual(s, {n: self.before["sha"][n] for n in ("lab-1", "lab-2")})
        pid = self.lab / "run" / "lab-3.pid"
        self.assertFalse(pid.exists() and subprocess.run(["kill", "-0", pid.read_text().strip()]).returncode == 0)

    def test_a_node_whose_pay_lightning_cannot_be_restored_is_not_started(self):
        self.with_pay()
        r = self.roll(REPOINT_MODE="break-paykit", REPOINT_BREAK=str(self.lab / "roll" / "*"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("lab-2 is not started", r.stderr)
        self.assertIn("pay-hold: lab-2", r.stdout.splitlines())
        self.assertFalse((self.lab / "run" / "lab-2.pid").exists() and subprocess.run(
            ["kill", "-0", (self.lab / "run" / "lab-2.pid").read_text().strip()]).returncode == 0)
        s1 = self.exe_sha("lab-1")
        self.assertEqual(s1, self.before["sha"]["lab-1"])


    # --- the capsules plugin install (loop#652) ---
    def cap_file(self, n, f="capsules"):
        return self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "installed" / "capsules" / f

    def registered(self, n):
        return json.loads((self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "capsules" / "plugin-install.json").read_text())

    def api_plugins(self, n):
        return json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.console(n)}/api/plugins", timeout=10).read())

    def test_start_installs_capsules_per_node_and_the_web_ui_is_ready(self):
        for n in NODES:
            self.assertEqual(sha(self.cap_file(n)), sha(self.old / "capsules"))
            self.assertEqual(self.api_plugins(n)[0]["web_ui"]["state"], "ready")
            self.assertEqual(self.registered(n)["manifest"]["web_ui"]["validation"]["status"], "valid")
            self.assertIn(f'command = "{self.cap_file(n)}"', (self.lab / "nodes" / n / "config.toml").read_text())
        r = self.run_lab("start")  # a second start: every node already runs
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_a_roll_keeps_the_old_install_in_the_kit_and_installs_the_staged_package(self):
        r = self.roll()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        kit, = (self.lab / "roll").iterdir()
        for n in NODES:
            self.assertEqual(sha(self.cap_file(n)), sha(self.new / "capsules"))
            self.assertEqual(sha(kit / f"cap.{n}" / "installed" / "capsules"), sha(self.old / "capsules"))
            self.assertTrue((kit / f"cap.{n}" / "saved").exists())
            self.assertEqual(self.api_plugins(n)[0]["web_ui"]["state"], "ready")

    def test_a_node_that_already_has_the_staged_package_is_not_reinstalled_but_drift_is_repaired(self):
        self.assertEqual(self.roll().returncode, 0)
        now = {"MESH_LLM_BIN": str(self.new / "mesh-llm"), "CAPSULES_BIN": str(self.new / "capsules"), "MESH_LLM_RUNTIME": str(self.new / "native-runtimes")}
        r = self.roll(**now)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for n in NODES:
            self.assertIn(f"roll: {n} already has the staged capsules package: not reinstalled", r.stdout)
        # Same executable bytes, but a changed bundle file, a disabled registration or a registered manifest that drifted: each is reinstalled.
        reg = self.lab / "nodes" / "lab-1" / ".mesh-llm" / "plugins" / "capsules" / "plugin-install.json"
        drifts = (lambda: self.cap_file("lab-1", "bundle/register-mesh-plugin-ui.js").write_text("tampered"),
                  lambda: reg.write_text(json.dumps({**self.registered("lab-1"), "enabled": False})),
                  lambda: reg.write_text(json.dumps({**self.registered("lab-1"), "manifest": {**self.registered("lab-1")["manifest"], "pages": ["other"]}})),
                  # An asset root the registration lost (the host rejects it).
                  lambda: reg.write_text(json.dumps({**self.registered("lab-1"), "manifest": {**self.registered("lab-1")["manifest"], "web_ui": {k: v for k, v in self.registered("lab-1")["manifest"]["web_ui"].items() if k != "asset_root"}}})),
                  # An asset root that exists but is not the bundle root the package declares.
                  lambda: reg.write_text(json.dumps({**self.registered("lab-1"), "manifest": {**self.registered("lab-1")["manifest"], "web_ui": {**self.registered("lab-1")["manifest"]["web_ui"], "asset_root": "."}}})))
        for drift in drifts:
            drift()
            r = self.roll(**now)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("roll: lab-1: capsules installed", r.stdout)
            self.assertIn("roll: lab-2 already has the staged capsules package", r.stdout)
            self.assertEqual(self.api_plugins("lab-1")[0]["web_ui"]["state"], "ready")

    def test_a_web_ui_that_is_not_ready_or_a_page_that_does_not_answer_rolls_back(self):
        for word in ("ui-invalid", "ui-404", "ui-204", "ui-302"):
            self.behave(f"lab-2: {word}")
            r = self.roll()
            self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
            self.assertIn("roll: a node's capsules web UI is not ready", r.stderr)
            self.assertIn("rolled back", r.stderr)
            self.assert_old_build_with_old_policy(r)
            for n in NODES:
                self.assertEqual(sha(self.cap_file(n)), sha(self.old / "capsules"))

    def test_a_capsules_install_that_fails_half_way_puts_the_old_install_back_on_every_node(self):
        r = self.roll(PLUGINS_FAIL="lab-3", PLUGINS_FAIL_PLUGIN="capsules", PLUGINS_PARTIAL="1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("cannot install the capsules plugin for lab-3", r.stderr)
        self.assert_old_build_with_old_policy(r)
        for n in NODES:
            self.assertEqual(sha(self.cap_file(n)), sha(self.old / "capsules"))
            self.assertEqual(self.registered(n)["installed_version"], "0.1.5")

    def test_a_node_without_an_install_rolls_back_to_none_and_to_its_old_staged_command(self):
        # A lab started before loop#652: the plugin runs from the old staged dir and nothing is installed.
        for n in NODES:
            shutil.rmtree(self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "installed" / "capsules")
            shutil.rmtree(self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "capsules")
            cfg = self.lab / "nodes" / n / "config.toml"
            cfg.write_text(cfg.read_text().replace(f'command = "{self.cap_file(n)}"', f'command = "{self.old}/capsules"'))
        r = self.roll(PLUGINS_FAIL="lab-3", PLUGINS_FAIL_PLUGIN="capsules")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        for n in NODES:
            self.assertFalse(self.cap_file(n).parent.exists())
            self.assertIn(f'command = "{self.old}/capsules"', (self.lab / "nodes" / n / "config.toml").read_text())
        r = self.roll()  # the first successful roll installs and points at the installed copy
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        for n in NODES:
            self.assertIn(f'command = "{self.cap_file(n)}"', (self.lab / "nodes" / n / "config.toml").read_text())

    def test_a_node_whose_capsules_install_cannot_be_restored_is_held_and_not_started(self):
        r = self.roll(REPOINT_MODE="break-capkit", REPOINT_BREAK=str(self.lab / "roll" / "*"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("cannot restore lab-2's capsules install", r.stderr)
        self.assertIn("lab-2 is not started", r.stderr)
        self.assertIn("pay-hold: lab-2", r.stdout.splitlines())
        self.assertFalse((self.lab / "run" / "lab-2.pid").exists() and subprocess.run(
            ["kill", "-0", (self.lab / "run" / "lab-2.pid").read_text().strip()]).returncode == 0)
        self.assertEqual(self.exe_sha("lab-1"), self.before["sha"]["lab-1"])

    def test_a_node_whose_capsules_snapshot_is_lost_after_the_install_began_is_held_and_not_started(self):
        r = self.roll(REPOINT_MODE="break-capsaved", REPOINT_BREAK=str(self.lab / "roll" / "*"))
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("lab-2's capsules install began but its snapshot", r.stderr)
        self.assertIn("pay-hold: lab-2", r.stdout.splitlines())
        self.assertEqual(self.exe_sha("lab-1"), self.before["sha"]["lab-1"])

    def test_a_second_host_whose_restore_fails_keeps_every_remote_node_stopped_and_the_local_nodes_come_back(self):
        # lab-2 stands for the second host's node: a stub `ssh` answers every verb (put-src ... roll-apply, stop, running) with success and
        # logs it, except roll-restore, which fails with no output (a lost connection). The tunnel check passes, so lab-2's ports are the
        # ones its process already serves here (the reporter lab-3 cannot be remote, so the proof fails on it).
        log = self.tmp / "ssh.log"
        ssh = self.tmp / "bin" / "ssh"
        ssh.write_text("#!/bin/sh\n"
                       'for a in "$@"; do last=$a; done\n'
                       'case " $* " in *" -O "*) exit 0 ;; esac\n'
                       '[ "$1" = -n ] || cat > /dev/null\n'
                       'echo "$last" >> "$SSH_LOG"\n'
                       'case "$last" in roll-restore*) exit 1 ;; esac\n'
                       "exit 0\n")
        ssh.chmod(0o755)
        self.behave("lab-3: ui-404")  # fails the proof after the apply: the roll rolls back
        r = self.roll(LAB_REMOTE_NODES="lab-2", LAB_REMOTE_SSH="second-host", SSH_LOG=str(log),
                      LAB_PAYMENTS="lab-1 lab-3")  # lab-2 is NOT a paying node: it is held because it is remote, not because it pays
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("ROLLBACK: cannot restore all of lab-2's files on second-host: its nodes are not started", r.stderr)
        verbs = [line.split()[0] for line in log.read_text().splitlines()]
        self.assertIn("roll-restore", verbs)
        self.assertNotIn("node-launch", verbs[verbs.index("roll-restore"):])  # the held remote node is never started again by the rollback
        self.assertEqual(self.exe_sha("lab-1"), self.before["sha"]["lab-1"])  # the local nodes are back on the old build
        self.assertEqual(self.exe_sha("lab-3"), self.before["sha"]["lab-3"])

    def test_a_staged_dir_without_exactly_one_matching_capsules_package_is_refused_before_anything_stops(self):
        archive, = self.new.glob("capsules-*.tar.gz")
        for label, setup in (("none", lambda: archive.unlink()),
                             ("two", lambda: shutil.copy(archive, self.new / "capsules-9.9.9-x86_64-unknown-linux-gnu.tar.gz")),
                             ("another binary", lambda: make_capsules_archive(self.new, version="0.1.6", bundle=b"x") and (self.new / "capsules").write_bytes(b"other"))):
            with self.subTest(label):
                shutil.rmtree(self.new)
                self.new = self.stage_dir(self.new.name, b"new")
                archive, = self.new.glob("capsules-*.tar.gz")
                setup()
                self.mark(self.new)
                r = self.roll()
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn("capsules", r.stderr)
                self.assert_old_build_with_old_policy(r)


if __name__ == "__main__":
    unittest.main()
