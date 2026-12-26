"""Tests for the lab's second host (lab/lab.sh LAB_REMOTE_NODES, lab/remote/loop-lab-remote).

Run: python3 -B -m unittest tests.test_lab_remote -v
Nothing here touches a network: ssh is a stand-in script that runs the verb on this machine, as the forced command would.
"""
import atexit
import hashlib
import io
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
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
from lab_ports import hold_ports  # noqa: E402
from test_lab_bringup import PLUGIN_STUB, make_capsules_archive  # noqa: E402
WRAPPER = ROOT / "lab" / "remote" / "loop-lab-remote"
TRUE = shutil.which("true")


def clean_env(extra):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("LAB_", "MESH_LLM_", "CAPSULES_", "GIT_", "SSH_"))}
    e.update(extra)
    return e


class RemoteBase(unittest.TestCase):
    def setUp(self):
        self.port_base = hold_ports(self)[0]
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.lab = self.tmp / "lab"          # the driver's LAB_DIR
        self.rlab = self.tmp / "rlab"        # the second host's LAB_DIR
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "ssh.log"
        self.env_file = self.tmp / "remote.env"
        self.env_file.write_text(f"LOOP_LAB_SH={LAB}\nLAB_DIR={self.rlab}\nLAB_ONLY='lab-2 lab-4'\nLAB_TWINS=1\n"
                                 f"MESH_LLM_BIN={TRUE}\nCAPSULES_BIN={TRUE}\n")
        # A stand-in ssh: `-O check` fails (no master), the tunnel (-fN) is logged, and a command runs through the
        # wrapper with SSH_ORIGINAL_COMMAND, as a forced command would.
        fake = self.bin / "ssh"
        fake.write_text(f"""#!/bin/bash
echo "ssh $*" >> {self.log}
case "$*" in
  *"-O check"*) exit 255 ;;
  *"-O exit"*) exit 0 ;;
  *" -fN "*) exit 0 ;;
esac
cmd=${{@: -1}}
exec env -i PATH="$PATH" HOME="$HOME" SSH_ORIGINAL_COMMAND="$cmd" LOOP_LAB_REMOTE_ENV={self.env_file} {WRAPPER}
""")
        fake.chmod(0o755)

    def lab_sh(self, *args, **env):
        # A tmux session of its own: `lab.sh stop` kills the session by name, and the lab's own is loop-lab.
        e = clean_env({"PATH": f"{self.bin}:{os.environ['PATH']}", "LAB_DIR": str(self.lab), "LAB_PORT_BASE": str(self.port_base),
                       "LAB_TMUX_SESSION": f"loop-lab-test-{os.getpid()}",
                       "LAB_REMOTE_NODES": "lab-2 lab-4", "LAB_REMOTE_SSH": "labprov", "LAB_TWINS": "1",
                       "LAB_MODEL_REF": "o/r/m.gguf", "MESH_LLM_BIN": TRUE, "CAPSULES_BIN": TRUE, **env})
        return subprocess.run(["bash", str(LAB), *args], capture_output=True, text=True, env=e, cwd=ROOT)

    def wrapper(self, command, stdin=""):
        e = clean_env({"SSH_ORIGINAL_COMMAND": command, "LOOP_LAB_REMOTE_ENV": str(self.env_file)})
        return subprocess.run([str(WRAPPER)], input=stdin, capture_output=True, text=True, env=e)


class DryRunTest(RemoteBase):
    def test_start_sends_the_token_and_starts_each_remote_node_through_the_wrapper_only(self):
        r = self.lab_sh("--dry-run", "start")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("put-token", out)
        self.assertIn("node-start\\ lab-2", out)
        self.assertIn("node-start\\ lab-4", out)
        # Only lab-1 and lab-3 get a launcher here.
        self.assertIn(str(self.lab / "run" / "lab-1.sh"), out)
        self.assertIn(str(self.lab / "run" / "lab-3.sh"), out)
        self.assertNotIn(str(self.lab / "run" / "lab-2.sh"), out)
        self.assertNotIn(str(self.lab / "run" / "lab-4.sh"), out)
        # The forwards: API and console of each remote node to here.
        self.assertIn(f"-L 127.0.0.1:{self.port_base + 2}:127.0.0.1:{self.port_base + 2}", out)
        self.assertIn(f"-L 127.0.0.1:{self.port_base + 14}:127.0.0.1:{self.port_base + 14}", out)
        self.assertNotIn("-R ", out)  # nothing on the second host needs the witness
        self.assertIn("guard: lab-2's home here is a mirror", out)

    def test_stop_stops_this_hosts_nodes_and_asks_the_other_to_stop_its_own(self):
        r = self.lab_sh("--dry-run", "stop")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(str(self.lab / "run" / "lab-1.pid"), r.stdout)
        self.assertNotIn(str(self.lab / "run" / "lab-2.pid"), r.stdout)
        self.assertIn(" stop", r.stdout)

    def test_a_node_that_cannot_move_is_refused(self):
        for nodes, why in (("lab-1", "makes the mesh"), ("lab-3", "never moves"), ("lab-9", "not a lab node")):
            r = self.lab_sh("--dry-run", "status", LAB_REMOTE_NODES=nodes)
            self.assertEqual(r.returncode, 2, nodes)
            self.assertIn(why, r.stderr)
        r = self.lab_sh("--dry-run", "status", LAB_REMOTE_SSH="")
        self.assertEqual(r.returncode, 2)
        self.assertIn("LAB_REMOTE_SSH", r.stderr)

    def test_without_remote_nodes_nothing_changes(self):
        r = self.lab_sh("--dry-run", "start", LAB_REMOTE_NODES="", LAB_REMOTE_SSH="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("ssh", r.stdout)
        self.assertIn(str(self.lab / "run" / "lab-2.sh"), r.stdout)


class WrapperTest(RemoteBase):
    def test_put_token_writes_it_0600_and_only_it(self):
        r = self.wrapper("put-token", stdin="tok-123\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        f = self.rlab / "run" / "invite.token"
        self.assertEqual(f.read_text(), "tok-123\n")
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual(self.wrapper("put-token", stdin="").returncode, 1)

    def test_unknown_verbs_other_nodes_and_injection_are_refused(self):
        for cmd in ("bash", "rm -rf /", "node-start lab-1", "node-start lab-3", "node-id lab-2;id", "mirror ../lab-2",
                    "node-start lab-2 extra extra", "running x y", "running " + "a" * 64 + " zz", ""):
            r = self.wrapper(cmd)
            self.assertEqual(r.returncode, 2, (cmd, r.stderr))
            self.assertNotIn("command not found", r.stderr)

    def test_node_id_prints_the_id_and_fails_without_one(self):
        d = self.rlab / "nodes" / "lab-2" / ".local" / "share" / "capsules"
        self.assertNotEqual(self.wrapper("node-id lab-2").returncode, 0)
        d.mkdir(parents=True)
        (d / "self-peer-id").write_text("2" * 64 + "\n")
        r = self.wrapper("node-id lab-2")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "2" * 64))
        self.assertEqual(self.wrapper("node-id lab-1").returncode, 2)

    def test_running_needs_four_digests_and_a_matching_script_and_config(self):
        a = "a" * 64
        self.assertEqual(self.wrapper(f"running {a} {a}").returncode, 2)
        self.assertEqual(self.wrapper(f"running {a} {a} {a} {a} {a}").returncode, 2)  # the plugin digests come as a pair
        self.assertEqual(self.wrapper(f"running {a} {a} {a} {a} {a} zz").returncode, 2)
        r = self.wrapper(f"running {a} {a} {a} {a} {a} {a}")  # the pay-lightning and wallet digests: reaches lab.sh
        self.assertIn("not the driver's", r.stderr)
        r = self.wrapper(f"running {a} {a} {a} {a}")  # runs lab.sh running with the wrong script digest
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not the driver's", r.stderr)
        self.assertIn("config digest", r.stderr)

    def test_the_payment_plugin_mode_is_part_of_the_config_digest(self):
        base = self.lab_sh("config-digest", LAB_PAY_PLUGIN="pay-lightning").stdout.strip()
        self.assertEqual(len(base), 64)
        self.assertNotEqual(base, self.lab_sh("config-digest").stdout.strip())  # a host whose env lacks the mode disagrees


class RollVerbsTest(RemoteBase):
    """The lab roll's verbs on the second host (loop#535): save the nodes' files, point them at a staged dir, put them back."""
    KID = "20261129T120000Z-ml-aaaaaaaaaaaa-capbbbbbbbbbbbb"

    def stage(self, tail=""):
        d = self.tmp / "stage" / "ml-new"
        d.mkdir(parents=True, exist_ok=True)
        for name in ("mesh-llm", "capsules"):
            shutil.copy(TRUE, d / name)
            (d / name).write_bytes((d / name).read_bytes() + tail.encode())
        # `mesh-llm plugins install` for the capsules archive (loop#652): a stand-in that unpacks it into the node's HOME.
        (d / "mesh-llm").write_text("#!/bin/sh\n" + PLUGIN_STUB + "exit 0\n" + tail)
        (d / "mesh-llm").chmod(0o755)
        (d / "native-runtimes").mkdir(exist_ok=True)
        arc = make_capsules_archive(d)
        lines = [f"{hashlib.sha256((d / p).read_bytes()).hexdigest()}  {p}" for p in sorted(("./capsules", "./mesh-llm", f"./{arc.name}"))]
        (d / ".asg-lab-rebuild").write_text("\n".join(lines) + "\n")
        return d, hashlib.sha256((d / ".asg-lab-rebuild").read_bytes()).hexdigest()

    def setUp(self):
        super().setUp()
        self.old_env = self.env_file.read_text()
        self.d, self.marker = self.stage()
        (self.tmp / "rt").mkdir()
        for n in ("lab-2", "lab-4"):
            (self.rlab / "run").mkdir(parents=True, exist_ok=True)
            (self.rlab / "nodes" / n).mkdir(parents=True, exist_ok=True)
            (self.rlab / "run" / f"{n}.sh").write_text(
                f"#!/usr/bin/env bash\necho $$ > x\nexec env -u CAPSULES_PEER_KEYS HOME=/h MESH_LLM_NATIVE_RUNTIME_BUNDLE_DIR={self.tmp}/rt {TRUE} serve --config /h/config.toml < /dev/null\n")
            (self.rlab / "nodes" / n / "config.toml").write_text(f'[[plugin]]\nname = "capsules"\ncommand = "{TRUE}"\n')

    def test_a_roll_saves_points_and_restores_the_second_hosts_nodes_and_its_environment_file(self):
        before = {n: ((self.rlab / "run" / f"{n}.sh").read_text(), (self.rlab / "nodes" / n / "config.toml").read_text()) for n in ("lab-2", "lab-4")}
        self.assertEqual(self.wrapper(f"roll-save {self.KID} {self.d} {self.marker}").returncode, 0)
        (self.rlab / "run" / "lab-2.sh").chmod(0o700)
        kit = self.rlab / "roll" / self.KID
        self.assertEqual(stat.S_IMODE(kit.stat().st_mode), 0o700)
        self.assertEqual((kit / "remote.env").read_text(), self.old_env)
        r = self.wrapper(f"roll-apply {self.KID} {self.d}")
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in ("lab-2", "lab-4"):
            self.assertIn(f"{self.d}/mesh-llm serve", (self.rlab / "run" / f"{n}.sh").read_text())
            self.assertIn(f"MESH_LLM_NATIVE_RUNTIME_BUNDLE_DIR={self.d}/native-runtimes", (self.rlab / "run" / f"{n}.sh").read_text())
            self.assertIn(f'command = "{self.rlab}/nodes/{n}/.mesh-llm/plugins/installed/capsules/capsules"', (self.rlab / "nodes" / n / "config.toml").read_text())
        env = self.env_file.read_text()
        self.assertIn(f"MESH_LLM_BIN={self.d}/mesh-llm", env)
        self.assertIn(f"CAPSULES_BIN={self.d}/capsules", env)
        self.assertIn("LAB_TWINS=1", env)  # every other line stays
        r = self.wrapper(f"roll-restore {self.KID}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.env_file.read_text(), self.old_env)
        for n in ("lab-2", "lab-4"):
            self.assertEqual(((self.rlab / "run" / f"{n}.sh").read_text(), (self.rlab / "nodes" / n / "config.toml").read_text()), before[n])

    def test_roll_apply_points_the_env_files_pay_lightning_at_a_staged_dir_that_has_it(self):
        # loop#565: this host's own `running` and wallet setup read PAY_LIGHTNING_BIN and PAY_LIGHTNING_ARCHIVE from its env file.
        self.assertEqual(self.wrapper(f"roll-save {self.KID} {self.d} {self.marker}").returncode, 0)
        r = self.wrapper(f"roll-apply {self.KID} {self.d}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("PAY_LIGHTNING_BIN=", self.env_file.read_text())  # no pay-lightning in the staged dir: not touched
        p = self.tmp / "stage" / "pay"
        shutil.copytree(self.d, p)
        (p / "pay-lightning").mkdir()
        (p / "pay-lightning" / "pay-lightning").write_text("x")
        (p / "pay-lightning.tar.gz").write_text("archive")
        r = self.wrapper(f"roll-apply {self.KID} {p}")
        self.assertEqual(r.returncode, 0, r.stderr)
        env = self.env_file.read_text()
        self.assertIn(f"PAY_LIGHTNING_BIN={p}/pay-lightning/pay-lightning", env)
        self.assertIn(f"PAY_LIGHTNING_ARCHIVE={p}/pay-lightning.tar.gz", env)
        self.assertIn(f"PAY_LIGHTNING_SHA256={hashlib.sha256(b'archive').hexdigest()}", env)  # what lab-wallet-setup.sh checks
        self.assertEqual(self.wrapper(f"roll-apply {self.KID} {p}").returncode, 0)  # a second roll replaces the line, never adds one
        self.assertEqual(self.env_file.read_text().count("PAY_LIGHTNING_SHA256="), 1)
        self.assertEqual(self.wrapper(f"roll-restore {self.KID}").returncode, 0)
        self.assertEqual(self.env_file.read_text(), self.old_env)

    def test_roll_apply_adds_one_block_leaves_every_other_line_and_keeps_the_previous_file(self):
        # loop#565: a line holding two assignments stays as it is; the block after it wins, and a second roll replaces the block.
        old = self.old_env.replace(f"CAPSULES_BIN={TRUE}\n", f"export CAPSULES_BIN={TRUE} LEXE_PLUGIN=/w/lexe-wallet\n")
        self.env_file.write_text(old)
        self.assertEqual(self.wrapper(f"roll-save {self.KID} {self.d} {self.marker}").returncode, 0)
        r = self.wrapper(f"roll-apply {self.KID} {self.d}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([p.read_text() for p in self.env_file.parent.glob(self.env_file.name + ".pre-*")], [old])
        r = self.wrapper(f"roll-apply {self.KID} {self.d}")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.env_file.read_text()
        self.assertTrue(text.startswith(old + "# >>> lab roll"), text)
        self.assertEqual(text.count("# >>> lab roll"), 1)
        out = subprocess.run(["bash", "-c", f'. {self.env_file}; echo "$CAPSULES_BIN $LEXE_PLUGIN"'], capture_output=True, text=True).stdout
        self.assertEqual(out.split(), [f"{self.d}/capsules", "/w/lexe-wallet"])

    def test_roll_apply_leaves_the_environment_file_when_the_new_one_does_not_prove(self):
        missing = self.tmp / "stage" / "no-runtime"
        shutil.copytree(self.d, missing)
        (missing / "native-runtimes").rmdir()
        self.assertEqual(self.wrapper(f"roll-save {self.KID} {self.d} {self.marker}").returncode, 0)
        for extra, d, why in (("", missing, "not readable as staged: MESH_LLM_RUNTIME"),
                              ('LAB_TOOL="$CAPSULES_BIN"\n', self.d, "still pointing into the build the roll replaces: LAB_TOOL"),
                              (f"LAB_DOTTED={os.path.dirname(TRUE)}/./{os.path.basename(TRUE)}\n", self.d,
                               "still pointing into the build the roll replaces: LAB_DOTTED"),
                              ("LAB_NONCE=$RANDOM$RANDOM$RANDOM\n", self.d, "would also change LAB_NONCE")):
            with self.subTest(why):
                self.env_file.write_text(self.old_env + extra)
                r = self.wrapper(f"roll-apply {self.KID} {d}")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(why, r.stderr)
                self.assertEqual(self.env_file.read_text(), self.old_env + extra)
                self.assertFalse(Path(f"{self.env_file}.roll.tmp").exists())

    def test_an_install_that_fails_on_the_second_host_is_put_back_through_the_wrapper(self, held=False):
        # loop#565: the second host's paying node gets the staged pay-lightning inside roll-apply; an installer that changed the
        # plugin and then failed leaves the env file as it was, and roll-restore puts the plugin, registration and ledger back.
        with self.env_file.open("a") as f:
            f.write("LAB_PAY_PLUGIN=pay-lightning\nLAB_PAYMENTS=lab-2\n")
        self.old_env = self.env_file.read_text()
        d = self.tmp / "stage" / "ml-pay"
        (d / "pay-lightning").mkdir(parents=True)
        (d / "native-runtimes").mkdir()
        (d / "mesh-llm").write_text('#!/bin/bash\n[ "$1" = plugins ] || exit 0\necho broken > "$HOME/.mesh-llm/plugins/installed/pay-lightning/pay-lightning"\nexit 1\n')
        (d / "mesh-llm").chmod(0o755)
        shutil.copy(TRUE, d / "capsules")
        (d / "pay-lightning" / "pay-lightning").write_text("new")
        (d / "pay-lightning" / "plugin.toml").write_text('name = "pay-lightning"\nversion = "0.2.0"\n')
        (d / "pay-lightning" / "plugin-manifest.json").write_text("{}")
        (d / "pay-lightning.tar.gz").write_text("archive")
        files = sorted(f"./{p.relative_to(d).as_posix()}" for p in d.rglob("*") if p.is_file())
        (d / ".asg-lab-rebuild").write_text("".join(f"{hashlib.sha256((d / p).read_bytes()).hexdigest()}  {p}\n" for p in files))
        marker = hashlib.sha256((d / ".asg-lab-rebuild").read_bytes()).hexdigest()
        home = self.rlab / "nodes" / "lab-2"
        inst = home / ".mesh-llm" / "plugins" / "installed" / "pay-lightning"
        inst.mkdir(parents=True)
        (inst / "pay-lightning").write_text("old")
        (home / ".mesh-llm" / "plugins" / "pay-lightning").mkdir()
        (home / ".mesh-llm" / "plugins" / "pay-lightning" / "plugin-install.json").write_text('{"installed_version": "old"}')
        (home / "payments").mkdir()
        (home / "payments" / "payments.sqlite3").write_text("ledger")
        (home / ".mesh-llm" / "payments").symlink_to("../payments")
        self.assertEqual(self.wrapper(f"roll-save {self.KID} {d} {marker}").returncode, 0)
        r = self.wrapper(f"roll-apply {self.KID} {d}")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot install the staged pay-lightning for lab-2", r.stderr)
        self.assertEqual((inst / "pay-lightning").read_text(), "broken\n")
        self.assertEqual(self.env_file.read_text(), self.old_env)  # nothing written before the install succeeded
        if held:
            # A restore run again on a kit that already keeps a changed ledger for a person leaves the node as it is and names it.
            (self.rlab / "roll" / self.KID / "pay.lab-2" / "ledger.after").mkdir()
            r = self.wrapper(f"roll-restore {self.KID}")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("pay-hold: lab-2", r.stdout.splitlines())
            self.assertIn("lab-2's ledger is already kept for a person", r.stderr)
            self.assertEqual((inst / "pay-lightning").read_text(), "broken\n")
            return
        r = self.wrapper(f"roll-restore {self.KID}")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((inst / "pay-lightning").read_text(), "old")
        self.assertEqual((home / ".mesh-llm" / "plugins" / "pay-lightning" / "plugin-install.json").read_text(), '{"installed_version": "old"}')
        self.assertEqual((home / "payments" / "payments.sqlite3").read_text(), "ledger")
        self.assertNotIn("pay-hold", r.stdout)
        self.assertEqual(self.env_file.read_text(), self.old_env)

    def test_a_restore_run_again_keeps_a_node_a_person_has_not_released(self):
        self.test_an_install_that_fails_on_the_second_host_is_put_back_through_the_wrapper(held=True)

    def test_a_node_without_a_launcher_or_a_build_that_is_gone_is_refused_and_nothing_is_written_to_the_env_file(self):
        (self.rlab / "run" / "lab-4.sh").unlink()
        r = self.wrapper(f"roll-save {self.KID} {self.d} {self.marker}")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("lab-4 has no saved launcher", r.stderr)
        self.assertEqual(self.env_file.read_text(), self.old_env)

    def test_a_restore_that_cannot_restore_one_node_still_restores_the_other_and_the_environment_file(self):
        self.assertEqual(self.wrapper(f"roll-save {self.KID} {self.d} {self.marker}").returncode, 0)
        self.assertEqual(self.wrapper(f"roll-apply {self.KID} {self.d}").returncode, 0)
        (self.rlab / "roll" / self.KID / "lab-2.sh").unlink()
        r = self.wrapper(f"roll-restore {self.KID}")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("cannot restore lab-2's launcher", r.stderr)
        self.assertEqual(self.env_file.read_text(), self.old_env)
        self.assertNotIn(str(self.d), (self.rlab / "run" / "lab-4.sh").read_text())  # lab-4 is back on its old build

    def test_roll_save_refuses_a_staged_dir_that_is_missing_or_is_not_the_drivers(self):
        for args, text in ((f"{self.tmp}/stage/none {self.marker}", "missing here or does not match its marker"),
                           (f"{self.d} {'0' * 64}", "not the driver's build")):
            r = self.wrapper(f"roll-save {self.KID} {args}")
            self.assertNotEqual(r.returncode, 0, args)
            self.assertIn(text, r.stderr)
        self.assertFalse((self.rlab / "roll" / self.KID / "lab-2.sh").exists())
        (self.d / "mesh-llm").write_bytes(b"changed")  # a file differing from its marker
        self.assertIn("does not match its marker", self.wrapper(f"roll-save {self.KID} {self.d} {self.marker}").stderr)

    def test_bad_kit_ids_and_paths_are_refused(self):
        self.assertEqual(self.wrapper(f"roll-save {self.KID} {self.d} {self.marker}").returncode, 0)
        for cmd in ("roll-save ../x", "roll-save", f"roll-save {self.KID} extra", "roll-apply ../x /stage/a", f"roll-apply {self.KID}",
                    f"roll-apply {self.KID} relative", f"roll-apply {self.KID} /stage/a;id", f"roll-apply {self.KID} /stage/a b",
                    "roll-restore nonsense", "node-launch lab-1", "node-launch lab-2;id"):
            r = self.wrapper(cmd)
            self.assertIn(r.returncode, (2, 1), (cmd, r.stderr))
            self.assertNotEqual(r.returncode, 0, cmd)
        self.assertEqual(self.env_file.read_text(), self.old_env)

    def test_the_driver_plans_a_roll_through_the_wrapper_only(self):
        r = self.lab_sh("--dry-run", "roll", "/stage/ml-aaaaaaaaaaaa-capbbbbbbbbbbbb", "labenv-1.sh")
        self.assertEqual(r.returncode, 0, r.stderr)
        for text in ("put-src", "roll-save\\ 2", "roll-apply\\ 2", "node-launch\\ lab-2", "node-launch\\ lab-4", " stop"):
            self.assertIn(text, r.stdout)
        self.assertNotIn(str(self.lab / "run" / "lab-2.sh"), r.stdout)  # a remote node's launcher is the second host's


class PutSrcTest(RemoteBase):
    """loop#513: the driver sends its lab/, scripts/ and versions.lock; the second host's tree becomes that, or stays as it was."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "loop-src"          # the second host's checkout root, never the real tree
        for rel, body, mode in (("lab/lab.sh", "old\n", 0o755), ("lab/remote/loop-lab-remote", "old\n", 0o755),
                                ("scripts/live_daily.sh", "old\n", 0o755), ("versions.lock", "old\n", 0o644)):
            f = self.root / rel
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(body)
            f.chmod(mode)
        self.env_file.write_text(f"LOOP_LAB_SH={self.root}/lab/lab.sh\nLAB_DIR={self.rlab}\nLAB_ONLY='lab-2 lab-4'\n")

    def tar(self, members):
        """members: (name, body-or-None for a directory, mode) or a TarInfo with its own type."""
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tf:
            for m in members:
                if isinstance(m, tarfile.TarInfo):
                    tf.addfile(m)
                    continue
                name, body, mode = m
                ti = tarfile.TarInfo(name)
                ti.mode = mode
                if body is None:
                    ti.type = tarfile.DIRTYPE
                    tf.addfile(ti)
                else:
                    ti.size = len(body)
                    tf.addfile(ti, io.BytesIO(body.encode()))
        return buf.getvalue()

    def good(self, tag="new"):
        return [("lab", None, 0o755), ("lab/lab.sh", tag + "\n", 0o755), ("lab/remote", None, 0o755),
                ("lab/remote/loop-lab-remote", tag + "\n", 0o755), ("scripts", None, 0o755),
                ("scripts/live_daily.sh", tag + "\n", 0o755), ("versions.lock", tag + "\n", 0o644)]

    def put(self, data):
        e = clean_env({"SSH_ORIGINAL_COMMAND": "put-src", "LOOP_LAB_REMOTE_ENV": str(self.env_file)})
        return subprocess.run([str(WRAPPER)], input=data, capture_output=True, env=e)

    def assert_old(self):
        self.assertEqual((self.root / "lab" / "lab.sh").read_text(), "old\n")
        self.assertFalse((self.tmp / "loop-src.new").exists())
        self.assertFalse((self.tmp / "loop-src.put.lock").exists())

    def test_a_good_tar_replaces_the_tree_keeps_the_old_one_and_the_modes(self):
        r = self.put(self.tar(self.good()))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / "lab" / "lab.sh").read_text(), "new\n")
        self.assertTrue(os.access(self.root / "lab" / "lab.sh", os.X_OK))
        self.assertFalse(os.access(self.root / "versions.lock", os.X_OK))
        self.assertEqual((self.tmp / "loop-src.prev" / "lab" / "lab.sh").read_text(), "old\n")
        # A second one replaces .prev with the tree it replaced, not a growing pile.
        self.assertEqual(self.put(self.tar(self.good("newer"))).returncode, 0)
        self.assertEqual((self.tmp / "loop-src.prev" / "lab" / "lab.sh").read_text(), "new\n")
        self.assertEqual(sorted(p.name for p in self.tmp.glob("loop-src*")), ["loop-src", "loop-src.prev"])

    def test_a_bad_tar_leaves_the_tree_as_it_was(self):
        link = tarfile.TarInfo("lab/evil")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        bad = {
            "outside the three names": self.good() + [("other/x", "x\n", 0o644)],
            "dot-dot": self.good() + [("lab/../../x", "x\n", 0o644)],
            "absolute": self.good() + [("/tmp/x", "x\n", 0o644)],
            "a symlink": self.good() + [link],
            "a duplicate": self.good() + [("lab/lab.sh", "again\n", 0o755)],
            "no lab.sh": [m for m in self.good() if m[0] != "lab/lab.sh"],
            "lab.sh not executable": [("lab", None, 0o755), ("lab/lab.sh", "x\n", 0o644)] + self.good()[2:],
            "empty": [],
        }
        for why, members in bad.items():
            r = self.put(self.tar(members))
            self.assertEqual(r.returncode, 1, (why, r.stderr))
            self.assert_old()
        r = self.put(self.tar(self.good())[:700])  # cut off in the middle
        self.assertNotEqual(r.returncode, 0)
        self.assert_old()
        self.assertNotEqual(self.put(b"not a tar").returncode, 0)
        self.assert_old()

    def test_a_swap_cut_off_between_its_renames_is_repaired_by_the_next_put(self):
        os.rename(self.root, self.tmp / "loop-src.prev")  # the state after the first rename
        self.assertEqual(self.put(self.tar(self.good())).returncode, 0)
        self.assertEqual((self.root / "lab" / "lab.sh").read_text(), "new\n")

    def test_a_live_lock_refuses_and_a_dead_ones_is_reclaimed(self):
        lock = self.tmp / "loop-src.put.lock"
        lock.mkdir()
        (lock / "pid").write_text(str(os.getpid()))  # this test process: alive
        r = self.put(self.tar(self.good()))
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"another put-src", r.stderr)
        self.assertEqual((self.root / "lab" / "lab.sh").read_text(), "old\n")
        (lock / "pid").write_text("999999999")
        self.assertEqual(self.put(self.tar(self.good())).returncode, 0)
        # A leftover lock whose pid was reused by a live process: reclaimed once it is older than any upload.
        lock.mkdir()
        (lock / "pid").write_text(str(os.getpid()))
        old = os.stat(lock).st_mtime - 3600
        os.utime(lock, (old, old))
        self.assertEqual(self.put(self.tar(self.good("again"))).returncode, 0)
        self.assertEqual((self.root / "lab" / "lab.sh").read_text(), "again\n")

    def test_the_verb_takes_no_argument_and_needs_a_lab_sh_path(self):
        self.assertEqual(self.wrapper("put-src x").returncode, 2)
        self.env_file.write_text(f"LOOP_LAB_SH={self.root}/elsewhere.sh\nLAB_DIR={self.rlab}\nLAB_ONLY='lab-2 lab-4'\n")
        self.assertEqual(self.wrapper("put-src").returncode, 2)

    def test_the_drivers_put_src_sends_its_own_tree_and_the_second_host_then_matches_it(self):
        # lab.sh put-src through the stand-in ssh: the tree that arrives has the driver's lab.sh, byte for byte.
        r = self.lab_sh("put-src")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.root / "lab" / "lab.sh").read_bytes(), LAB.read_bytes())
        self.assertEqual((self.root / "versions.lock").read_bytes(), (ROOT / "versions.lock").read_bytes())
        self.assertFalse(list((self.root).rglob("__pycache__")))

    def test_put_src_has_a_dry_run_and_does_nothing_without_a_second_host(self):
        r = self.lab_sh("--dry-run", "put-src")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("put-src", r.stdout)
        self.assertEqual((self.root / "lab" / "lab.sh").read_text(), "old\n")
        r = self.lab_sh("put-src", LAB_REMOTE_NODES="", LAB_REMOTE_SSH="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nothing to send", r.stdout)
        self.assertEqual((self.root / "lab" / "lab.sh").read_text(), "old\n")

    def test_a_second_host_without_the_verb_fails_the_command(self):
        # An old loop-lab-remote answers an unknown verb with exit 2: put-src must fail, so live_daily.sh stops at exit 5.
        e = self.env_file.read_text()
        old = self.bin / "ssh"
        old.write_text("#!/bin/bash\ncase \"$*\" in *\"-O check\"*) exit 255;; *\" -fN \"*) exit 0;; esac\ncat > /dev/null; echo 'loop-lab-remote: unknown verb' >&2; exit 2\n")
        old.chmod(0o755)
        r = self.lab_sh("put-src")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("put-src verb", r.stderr)
        self.env_file.write_text(e)


class PutStagedTest(RemoteBase):
    """put-staged (loop#543): the driver's staged build, as is, onto the second host, marker checked before the swap."""

    def setUp(self):
        super().setUp()
        self.src = self.tmp / "dstage" / "ml-1-cap2"      # the driver's staged build
        self.dest = self.tmp / "rstage" / "ml-1-cap2"     # the same build's path on the second host
        (self.src / "native-runtimes").mkdir(parents=True)
        (self.src / "mesh-llm").write_text("mesh\n")
        (self.src / "capsules").write_text("caps\n")
        (self.src / "native-runtimes" / "libx.so.1").write_text("lib\n")
        os.symlink("libx.so.1", self.src / "native-runtimes" / "libx.so")
        marker = subprocess.run("cd %s && find . -type f ! -name .asg-lab-rebuild | LC_ALL=C sort | xargs sha256sum" % self.src,
                                shell=True, capture_output=True, text=True, check=True).stdout
        (self.src / ".asg-lab-rebuild").write_text(marker)
        self.sha = hashlib.sha256(marker.encode()).hexdigest()
        self.env_file.write_text(self.env_file.read_text() + f"LAB_STAGE_DIR={self.tmp / 'rstage'}\n")

    def tar_of(self, d):
        # As lab.sh put-staged tars: macOS tar otherwise adds AppleDouble ._* members for files with xattrs, which the marker check refuses (loop#551).
        return subprocess.run(["tar", "-C", str(d), "-cf", "-", "."], capture_output=True, check=True,
                              env={**os.environ, "COPYFILE_DISABLE": "1"}).stdout

    def put(self, data, dest=None, sha=None):
        e = clean_env({"SSH_ORIGINAL_COMMAND": f"put-staged {dest or self.dest} {sha or self.sha}", "LOOP_LAB_REMOTE_ENV": str(self.env_file)})
        return subprocess.run([str(WRAPPER)], input=data, capture_output=True, env=e)

    def test_a_good_tar_is_placed_with_its_modes_and_inside_symlink(self):
        (self.src / "mesh-llm").chmod(0o755)
        r = self.put(self.tar_of(self.src))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.dest / "mesh-llm").read_text(), "mesh\n")
        self.assertTrue(os.access(self.dest / "mesh-llm", os.X_OK))
        self.assertEqual(os.readlink(self.dest / "native-runtimes" / "libx.so"), "libx.so.1")
        self.assertEqual(sorted(p.name for p in self.dest.parent.iterdir()), ["ml-1-cap2"])

    def test_a_copy_already_there_that_matches_is_reused_and_one_that_differs_is_never_written_into(self):
        self.assertEqual(self.put(self.tar_of(self.src)).returncode, 0)
        r = self.put(self.tar_of(self.src))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(b"reusing", r.stdout)
        (self.dest / "capsules").write_text("tampered\n")
        r = self.put(self.tar_of(self.src))
        self.assertEqual(r.returncode, 1)
        self.assertEqual((self.dest / "capsules").read_text(), "tampered\n")

    def test_a_tar_that_does_not_match_the_marker_or_is_unsafe_places_nothing(self):
        (self.src / "mesh-llm").write_text("changed after the marker\n")
        self.assertEqual(self.put(self.tar_of(self.src)).returncode, 1)
        self.assertFalse(self.dest.exists())
        self.assertEqual(list(self.dest.parent.glob("*")), [])
        (self.src / "mesh-llm").write_text("mesh\n")
        os.symlink("/etc/passwd", self.src / "evil")
        self.assertEqual(self.put(self.tar_of(self.src)).returncode, 1)
        self.assertEqual(list(self.dest.parent.glob("*")), [])
        self.assertEqual(self.put(self.tar_of(self.src)[:900]).returncode, 1)
        self.assertEqual(list(self.dest.parent.glob("*")), [])

    def test_an_interrupted_put_leaves_nothing_under_the_staged_name_and_the_retry_succeeds(self):
        self.assertEqual(self.put(self.tar_of(self.src)[:900]).returncode, 1)
        self.assertFalse(self.dest.exists())
        stale = self.dest.parent / "ml-1-cap2.partial-1"  # a cut-off earlier attempt
        stale.mkdir(parents=True, exist_ok=True)
        r = self.put(self.tar_of(self.src))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.dest / "capsules").read_text(), "caps\n")

    def test_a_path_outside_lab_stage_dir_or_without_it_set_is_refused(self):
        self.assertEqual(self.put(self.tar_of(self.src), dest=self.tmp / "elsewhere" / "x").returncode, 2)
        self.assertEqual(self.put(self.tar_of(self.src), dest=f"{self.tmp}/rstage/../x").returncode, 2)
        self.assertEqual(self.put(self.tar_of(self.src), sha="zz").returncode, 2)
        self.env_file.write_text(self.env_file.read_text().replace(f"LAB_STAGE_DIR={self.tmp / 'rstage'}\n", ""))
        self.assertEqual(self.put(self.tar_of(self.src)).returncode, 2)

    def test_the_drivers_put_staged_sends_the_staged_dir_and_reuses_a_verified_copy(self):
        # The second host's path is the same as the driver's: here that is the very dir, so it must verify and be reused.
        self.env_file.write_text(self.env_file.read_text().replace(f"LAB_STAGE_DIR={self.tmp / 'rstage'}", f"LAB_STAGE_DIR={self.tmp / 'dstage'}"))
        r = self.lab_sh("put-staged", str(self.src))
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.lab_sh("put-staged", str(self.tmp / "dstage" / "missing"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("marker", r.stderr)

    def test_put_staged_has_a_dry_run_and_does_nothing_without_a_second_host(self):
        r = self.lab_sh("--dry-run", "put-staged", str(self.src))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("put-staged", r.stdout)
        r = self.lab_sh("put-staged", str(self.src), LAB_REMOTE_NODES="", LAB_REMOTE_SSH="")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nothing to send", r.stdout)


class MirrorTest(RemoteBase):
    def second_host_node(self, name="lab-2"):
        d = self.rlab / "nodes" / name / ".local" / "share" / "capsules"
        (d / "ledger").mkdir(parents=True)
        (d / "keys").mkdir()
        (d / "keys" / "node-key.pem").write_text("PRIVATE: must not travel\n")
        (d / "payments").mkdir()
        (d / "payments" / "seedphrase.txt").write_text("PRIVATE: must not travel\n")
        (d / "self-peer-id").write_text("2" * 64 + "\n")
        (d / "controller-binding.json").write_text("{}")
        (d / "sharing-effective.json").write_text("{}")
        (self.rlab / "run").mkdir(exist_ok=True)
        (self.rlab / "run" / f"{name}.build.json").write_text('{"plugin_sha256": "x"}')
        (d / "ledger" / "received-capsules.jsonl").write_text('{"a":1}\n')
        db = sqlite3.connect(d / "ledger" / "shelf.db")
        db.execute("create table t (x)")
        db.execute("insert into t values (42)")
        db.commit()
        db.close()
        (d / "ledger" / "shelf.db-wal").write_text("junk")
        return d

    def test_the_mirror_holds_the_ledger_and_peer_id_and_never_a_key_or_a_wallet(self):
        self.second_host_node()
        r = subprocess.run(["bash", str(LAB), "mirror", "lab-2"], capture_output=True,
                           env=clean_env({"LAB_DIR": str(self.rlab), "LAB_ONLY": "lab-2 lab-4", "LAB_TWINS": "1"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        out = self.tmp / "out"
        out.mkdir()
        (self.tmp / "m.tar").write_bytes(r.stdout)
        with tarfile.open(self.tmp / "m.tar") as t:
            names = sorted(m.name for m in t.getmembers() if m.isfile())
            t.extractall(out)
        self.assertEqual(names, ["./build-mark.json", "./controller-binding.json", "./ledger/received-capsules.jsonl", "./ledger/shelf.db",
                                 "./self-peer-id", "./sharing-effective.json"])
        self.assertEqual(sqlite3.connect(out / "ledger" / "shelf.db").execute("select x from t").fetchone(), (42,))

    def test_refresh_replaces_ledger_and_peer_id_in_the_driver_mirror_and_keeps_the_rest(self):
        self.second_host_node()
        mirror = self.lab / "nodes" / "lab-2"
        data = mirror / ".local" / "share" / "capsules"
        (data / "ledger").mkdir(parents=True)
        (data / "ledger" / "old.jsonl").write_text("stale\n")
        (data / "keys").mkdir()
        (data / "keys" / "node-key.pub.pem").write_text("pub\n")
        (mirror / "join-book").mkdir()
        (mirror / ".mirror").write_text("")
        for n in ("lab-4",):  # lab-4 has a mirror too, with a node behind it
            self.second_host_node(n)
            m = self.lab / "nodes" / n
            m.mkdir(parents=True)
            (m / ".mirror").write_text("")
        (self.lab / "run").mkdir(exist_ok=True)
        r = self.lab_sh("refresh-mirror")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((data / "ledger" / "received-capsules.jsonl").exists(), r.stderr)
        self.assertTrue((data / "controller-binding.json").exists())
        self.assertEqual((self.lab / "run" / "lab-2.build.json").read_text(), '{"plugin_sha256": "x"}')
        self.assertFalse((data / "ledger" / "old.jsonl").exists())
        self.assertEqual((data / "self-peer-id").read_text(), "2" * 64 + "\n")
        self.assertTrue((data / "keys" / "node-key.pub.pem").exists())
        self.assertTrue((mirror / "join-book").is_dir())
        self.assertFalse((data / "payments").exists())
        self.assertFalse((data / "keys" / "node-key.pem").exists())

    def test_a_home_that_is_not_a_mirror_is_never_overwritten(self):
        self.second_host_node()
        home = self.lab / "nodes" / "lab-2"
        (home / ".local" / "share" / "capsules").mkdir(parents=True)
        (home / "config.toml").write_text("real node home\n")
        (self.lab / "run").mkdir(exist_ok=True)
        r = self.lab_sh("refresh-mirror", "lab-2")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not a mirror", r.stderr)
        self.assertEqual((home / "config.toml").read_text(), "real node home\n")


class EnvironmentTest(RemoteBase):
    def test_a_mirror_without_the_remote_setting_refuses_every_command(self):
        home = self.lab / "nodes" / "lab-2"
        home.mkdir(parents=True)
        (home / ".mirror").write_text("")
        for cmd in ("stop", "start", "status", "running"):
            r = self.lab_sh("--dry-run", cmd, LAB_REMOTE_NODES="", LAB_REMOTE_SSH="")
            self.assertEqual(r.returncode, 2, cmd)
            self.assertIn("mirror of a node on another host", r.stderr)

    def test_remote_names_need_not_be_in_a_twins_free_node_list(self):
        r = self.lab_sh("--dry-run", "stop", LAB_TWINS="0")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_requester_cannot_be_remote(self):
        r = self.lab_sh("--dry-run", "stop", LAB_REMOTE_NODES="lab-2", LAB_REQUESTER="lab-2", LAB_REFEREE="lab-3")
        self.assertEqual(r.returncode, 2)
        self.assertIn("requester", r.stderr)

    def test_an_unreachable_second_host_still_stops_this_one_and_says_so(self):
        (self.bin / "ssh").write_text("#!/bin/bash\nexit 255\n")
        r = self.lab_sh("stop")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("could not stop lab-2 lab-4", r.stderr)
        self.assertIn("stopped lab-1 lab-3", r.stdout)


class GuardTest(RemoteBase):
    def guard(self):
        return self.lab_sh("guard-moved", "lab-2", LAB_PAYMENTS="lab-1 lab-2 lab-3")

    def test_only_a_mirror_with_no_node_home_may_start_remotely(self):
        home = self.lab / "nodes" / "lab-2"
        home.mkdir(parents=True)
        self.assertNotEqual(self.guard().returncode, 0)  # no .mirror marker
        (home / ".mirror").write_text("")
        r = self.guard()
        self.assertEqual(r.returncode, 0, r.stderr)
        for leftover in ("config.toml", "payments", ".mesh-llm/key"):
            p = home / leftover
            p.parent.mkdir(parents=True, exist_ok=True)
            p.mkdir() if leftover == "payments" else p.write_text("")
            r = self.guard()
            self.assertNotEqual(r.returncode, 0, leftover)
            self.assertIn("never run in two places", r.stderr)
            shutil.rmtree(p) if p.is_dir() else p.unlink()

    def test_a_live_process_refuses_it_too(self):
        home = self.lab / "nodes" / "lab-2"
        home.mkdir(parents=True)
        (home / ".mirror").write_text("")
        (self.lab / "run").mkdir()
        (self.lab / "run" / "lab-2.pid").write_text(str(os.getpid()))  # this test process is alive
        self.assertNotEqual(self.guard().returncode, 0)

    def test_a_local_node_is_not_guarded(self):
        self.assertNotEqual(self.lab_sh("guard-moved", "lab-1").returncode, 0)


if __name__ == "__main__":
    unittest.main()
