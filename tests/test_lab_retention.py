"""Tests for `lab/lab.sh prune-stage` and its call at the end of `lab.sh roll` (evidence-network/loop#641): stage-1129 retention.

Run: python3 -B -m unittest tests.test_lab_retention -v
Nothing here touches a real lab or a real stage dir: every fixture is a throwaway directory. The cases that run a real roll read /proc
and need tmux (Linux only, they skip loudly elsewhere); the process case reads /proc too.
"""
import atexit
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAB = ROOT / "lab" / "lab.sh"

# lab.sh starts and kills tmux sessions. Every tmux call this module makes goes to a private tmux server (loop#490; tests/test_lab_bringup.py
# checks every module that runs lab/lab.sh holds this block).
if not os.environ.get("LOOP_TEST_TMUX_TMPDIR"):
    os.environ["LOOP_TEST_TMUX_TMPDIR"] = tempfile.mkdtemp(prefix="loop-test-tmux-", dir="/tmp")
    atexit.register(lambda d=os.environ["LOOP_TEST_TMUX_TMPDIR"]: (
        shutil.which("tmux") and subprocess.run(["tmux", "kill-server"], capture_output=True,
                                                 env={**os.environ, "TMUX_TMPDIR": d}),
        shutil.rmtree(d, ignore_errors=True)))
os.environ.pop("TMUX", None)
os.environ.pop("TMUX_PANE", None)
os.environ["TMUX_TMPDIR"] = os.environ["LOOP_TEST_TMUX_TMPDIR"]
sys.path.insert(0, str(ROOT / "tests"))
import test_lab_roll as tlr  # noqa: E402
from test_lab_bringup import lab_sh  # noqa: E402

HAS_PROC = Path("/proc/self/exe").exists()
NOW = int(time.time())


def hexed(c, n):
    return (c * n)[:n]


def write_marker(d):
    """The marker `lab.sh stage` writes: sha256sum of every file (relative, sorted), the marker itself left out."""
    lines = []
    for p in sorted(f"./{f.relative_to(d).as_posix()}" for f in d.rglob("*") if f.is_file() and f.name != ".asg-lab-rebuild"):
        lines.append(f"{hashlib.sha256((d / p).read_bytes()).hexdigest()}  {p}")
    (d / ".asg-lab-rebuild").write_text("\n".join(lines) + "\n")


def make_build(stage, tag, age, pay=False):
    """A complete staged dir ml-<tag>... with its stamps, marker (aged `age` seconds) and its source trees; returns (dir, shas)."""
    digits = "0123456789abcdef"
    mesh, cap, pl = hexed(tag, 40), hexed(digits[(int(tag, 16) + 8) % 16], 40), hexed(digits[(int(tag, 16) + 4) % 16], 40)
    name = f"ml-{mesh[:12]}-cap{cap[:12]}" + (f"-pl{pl[:12]}" if pay else "")
    d = stage / name
    d.mkdir(parents=True)
    (d / "mesh-llm").write_text(f"mesh {tag}\n")
    (d / "capsules").write_text(f"caps {tag}\n")
    (d / "mesh-llm.commit").write_text(mesh + "\n")
    (d / "capsules.commit").write_text(cap + "\n")
    srcs = [stage / "src" / f"mesh-llm-{mesh}", stage / "src" / f"capsules-{cap}"]
    if pay:
        (d / "pay-lightning").mkdir()
        (d / "pay-lightning" / "pay-lightning.commit").write_text(pl + "\n")
        srcs.append(stage / "src" / f"pay-lightning-{pl}")
    write_marker(d)
    for s in srcs:
        s.mkdir(parents=True)
        (s / "file").write_text("x" * 2048)
        os.utime(s, (NOW - age, NOW - age))
    os.utime(d / ".asg-lab-rebuild", (NOW - age, NOW - age))
    return d, srcs


class PruneTest(unittest.TestCase):
    """Builds A (oldest), B, P (the previous build) and C (the one just rolled onto), each with its source trees."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.stage = self.tmp / "stage"
        self.lab = self.tmp / "lab"
        self.kit = self.tmp / "kit"
        self.env = self.tmp / "live.env"
        self.A, self.A_src = make_build(self.stage, "a", 4000)
        self.B, self.B_src = make_build(self.stage, "b", 3000)
        self.P, self.P_src = make_build(self.stage, "c", 2000)
        self.C, self.C_src = make_build(self.stage, "d", 1000)
        self.kit.mkdir()
        self.set_previous(self.P)
        self.env.write_text(f"export MESH_LLM_BIN={self.C}/mesh-llm\n")
        for n in tlr.NODES:
            (self.lab / "run").mkdir(parents=True, exist_ok=True)
            (self.lab / "nodes" / n).mkdir(parents=True, exist_ok=True)
            (self.lab / "run" / f"{n}.sh").write_text(f"exec {self.C}/mesh-llm serve\n")
            (self.lab / "nodes" / n / "config.toml").write_text(f'command = "{self.C}/capsules"\n')

    def set_previous(self, d, node=None):
        """The kit's old.paths (three lines per node, as roll_save_files writes them): every node, or only `node`."""
        for n in [node] if node else tlr.NODES:
            (self.kit / f"{n}.old.paths").write_text(f"{d}/mesh-llm\n{d}/native-runtimes\n{d}/capsules\n")

    def prune(self, *extra, dry=False, kit=None, env=None):
        args = (["--dry-run"] if dry else []) + ["prune-stage", str(self.C), str(kit or self.kit), str(env or self.env), *extra]
        return lab_sh(*args, env={"LAB_DIR": str(self.lab)})

    def kept(self, *dirs):
        for d in dirs:
            self.assertTrue(d.exists(), f"{d.name} was removed")

    def gone(self, *dirs):
        for d in dirs:
            self.assertFalse(d.exists(), f"{d.name} is still there")

    def keeps_everything(self, r):
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("prune-stage: keeping everything", r.stderr)
        self.kept(self.A, self.B, self.P, self.C, *self.A_src, *self.B_src, *self.P_src, *self.C_src)

    def test_keeps_current_and_previous_and_removes_older_with_sizes(self):
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.P, self.C, *self.P_src, *self.C_src)
        self.gone(self.A, self.B, *self.A_src, *self.B_src)
        for d in (self.A, self.B, *self.A_src, *self.B_src):
            self.assertRegex(r.stdout, rf"prune-stage: removed {d} \d+ MiB")
        self.assertRegex(r.stdout, r"prune-stage: removed \d+ MiB under ")

    def test_the_build_output_of_the_kept_trees_goes_and_their_sources_stay(self):
        mesh, cap = self.C_src
        outputs = [mesh / "target", mesh / ".deps", cap / "crates" / "evidence-plugin" / "target"]
        named = self.P_src[0] / "target"
        for d in [*outputs, named]:
            d.mkdir(parents=True)
            (d / "bin").write_text("x" * 2048)
        outside = self.tmp / "elsewhere" / "target"
        outside.mkdir(parents=True)
        (self.B_src[0].parent / self.P_src[1].name / "crates").symlink_to(outside.parent)
        (outside.parent / "evidence-plugin" / "target").mkdir(parents=True)
        self.env.write_text(f"export MESH_LLM_BIN={self.C}/mesh-llm\nexport LAB_TOOL={named}/release/tool\n")
        r = self.prune(dry=True)
        self.kept(*outputs)
        self.assertRegex(r.stdout, rf"prune-stage: would remove {outputs[0]} \d+ MiB")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.gone(*outputs)
        self.kept(outside.parent / "evidence-plugin" / "target", named, *self.C_src, *self.P_src, mesh / "file", cap / "crates" / "evidence-plugin")

    def test_a_linked_src_dir_keeps_its_build_output(self):
        (self.stage / "src").rename(self.tmp / "moved")
        (self.stage / "src").symlink_to(self.tmp / "moved")
        out = self.C_src[0] / "target"
        out.mkdir()
        self.assertEqual(self.prune().returncode, 0)
        self.kept(out)

    def test_a_node_whose_capsules_runs_from_its_installed_copy_names_its_previous_build_by_the_mesh_llm_line(self):
        # loop#652: after the install, line 3 of old.paths is the node's installed plugin, outside the stage: it is recognised, not a reason to keep all.
        for n in tlr.NODES:
            inst = self.lab / "nodes" / n / ".mesh-llm" / "plugins" / "installed" / "capsules" / "capsules"
            (self.kit / f"{n}.old.paths").write_text(f"{self.P}/mesh-llm\n{self.P}/native-runtimes\n{inst}\n")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.P, self.C, *self.P_src)
        self.gone(self.A, self.B, *self.A_src, *self.B_src)

    def test_another_nodes_installed_copy_or_any_other_path_in_line_3_keeps_everything(self):
        for other in (self.lab / "nodes" / "lab-9" / ".mesh-llm" / "plugins" / "installed" / "capsules" / "capsules", Path("/opt/capsules")):
            for n in tlr.NODES:
                (self.kit / f"{n}.old.paths").write_text(f"{self.P}/mesh-llm\n{self.P}/native-runtimes\n{other}\n")
            self.keeps_everything(self.prune())

    def test_the_rollback_target_is_kept_even_when_the_daily_roll_made_a_newer_one(self):
        # The previous build is the one the kit names, whatever its age order: a build newer than it stays too.
        self.set_previous(self.B)
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.B, self.P, self.C, *self.B_src, *self.P_src)  # P is newer than the previous build B
        self.gone(self.A, *self.A_src)

    def test_a_newer_unrolled_build_keeps_the_older_source_tree_it_reuses(self):
        # X was built after P but reuses the capsules checkout of the old build A (same commit): that tree is older than the cutoff.
        X, _ = make_build(self.stage, "e", 500)
        cap = (self.A / "capsules.commit").read_text().strip()
        (X / "capsules.commit").write_text(cap + "\n")
        write_marker(X)
        os.utime(X / ".asg-lab-rebuild", (NOW - 500, NOW - 500))
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(X, self.A_src[1])  # A's capsules tree stays for X; A's mesh-llm tree and A itself go
        self.gone(self.A, self.A_src[0])

    def test_a_newer_unrolled_stage_and_its_sources_are_kept(self):
        X, X_src = make_build(self.stage, "e", 500)
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(X, *X_src)

    def test_kept_when_the_env_file_names_it(self):
        self.env.write_text(f"export MESH_LLM_BIN={self.C}/mesh-llm\nexport OLD={self.A}/capsules\n")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.A, *self.A_src)  # its sources stay with its stamps
        self.gone(self.B, *self.B_src)

    def test_kept_when_a_source_tree_is_named_by_the_env_file(self):
        self.env.write_text(f"export MESH_LLM_BIN={self.C}/mesh-llm\nexport MESH_LLM_SRC={self.B_src[0]}\n")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.B_src[0])
        self.gone(self.B, self.B_src[1])

    def test_kept_when_another_node_in_the_kit_still_names_it(self):
        self.set_previous(self.B, node="lab-2")  # lab-1 ran P, lab-2 ran B: both are the previous build
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.B, self.P, *self.B_src, *self.P_src)
        self.gone(self.A, *self.A_src)

    def test_kept_when_the_env_file_builds_the_path_from_another_variable(self):
        self.env.write_text(f'export STAGE={self.stage}\nexport OLD="$STAGE/{self.A.name}/capsules"\nexport MESH_LLM_BIN={self.C}/mesh-llm\n')
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.A, *self.A_src)
        self.gone(self.B)

    def test_a_build_named_only_by_an_overridden_block_is_freed(self):
        # loop#673: a roll appends its block below the old one, which stays in the text but no longer holds
        self.env.write_text(f"export MESH_LLM_BIN={self.A}/mesh-llm\nexport MESH_LLM_SRC={self.A_src[0]}\n"
                            f"export MESH_LLM_BIN={self.C}/mesh-llm\nexport MESH_LLM_SRC={self.C_src[0]}\n")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.gone(self.A, *self.A_src)

    def test_a_build_an_executed_statement_names_stays_even_when_values_override(self):
        self.env.write_text(f"export MESH_LLM_BIN={self.A}/mesh-llm MESH_LLM_SRC={self.A_src[0]}\n"
                            f"test -e {self.A}/capsules || return 1\nexport MESH_LLM_BIN={self.C}/mesh-llm MESH_LLM_SRC={self.C_src[0]}\n")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.A)

    def test_an_overridden_value_the_file_reads_stays(self):
        self.env.write_text(f"export MESH_LLM_BIN={self.A}/mesh-llm\ntest -x \"$MESH_LLM_BIN\" || true\n"
                            f"export MESH_LLM_BIN={self.C}/mesh-llm\n")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.A)

    def test_an_overridden_value_a_command_may_read_stays(self):
        for statement in ('test -x "$(printenv MESH_LLM_BIN)" || true', ". /dev/null", "true",
                          "export key=MESH_LLM_BIN\nexport CHECK=${!key}\nexport CHECK=", "export CHECK=x > /dev/null"):
            with self.subTest(statement=statement):
                self.env.write_text(f"export MESH_LLM_BIN={self.A}/mesh-llm\n{statement}\nexport MESH_LLM_BIN={self.C}/mesh-llm\n")
                r = self.prune()
                self.assertEqual(r.returncode, 0, r.stderr)
                self.kept(self.A)

    def test_an_env_file_that_does_not_source_keeps_everything(self):
        self.env.write_text("export X=$(\nthis is not shell\n")
        self.keeps_everything(self.prune())

    @unittest.skipIf(os.geteuid() == 0, "root reads a mode 000 file")
    def test_a_node_file_that_cannot_be_read_keeps_everything(self):
        f = self.lab / "nodes" / "lab-2" / "config.toml"
        f.chmod(0)
        self.addCleanup(f.chmod, 0o644)
        self.keeps_everything(self.prune())

    def test_a_node_on_the_other_host_needs_no_files_here(self):
        # Two hosts: lab-2 runs on the second host, so this host holds no launcher, config or kit file for it (it is a mirror).
        (self.lab / "run" / "lab-2.sh").unlink()
        (self.lab / "nodes" / "lab-2" / "config.toml").unlink()
        (self.lab / "nodes" / "lab-2" / ".mirror").write_text("")
        (self.kit / "lab-2.old.paths").unlink()
        r = lab_sh("prune-stage", str(self.C), str(self.kit), str(self.env),
                   env={"LAB_DIR": str(self.lab), "LAB_REMOTE_NODES": "lab-2", "LAB_REMOTE_SSH": "nobody@127.0.0.1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.gone(self.A, self.B)
        self.kept(self.P, self.C)

    def test_kept_when_a_node_launcher_names_it(self):
        (self.lab / "run" / "lab-2.sh").write_text(f"exec {self.A}/mesh-llm serve\n")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.A, *self.A_src)
        self.gone(self.B, *self.B_src)

    def test_kept_when_a_node_config_names_it(self):
        (self.lab / "nodes" / "lab-3" / "config.toml").write_text(f'command = "{self.B}/capsules"\n')
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.B, *self.B_src)
        self.gone(self.A, *self.A_src)

    @unittest.skipUnless(HAS_PROC, "SKIPPED LOUDLY: the running-process case reads /proc: Linux only")
    def test_kept_when_a_running_process_names_it(self):
        p = subprocess.Popen(["bash", "-c", "sleep 60; :", "node", f"{self.B}/mesh-llm"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.B, *self.B_src)
        self.gone(self.A, *self.A_src)

    @unittest.skipUnless(HAS_PROC, "SKIPPED LOUDLY: the running-process case reads /proc: Linux only")
    def test_kept_when_only_a_running_executable_names_it(self):
        # The command line says another path (a symlink); /proc/<pid>/exe resolves into the build.
        shutil.copy(shutil.which("bash"), self.B / "mesh-llm")  # not sleep: a multicall coreutils refuses to run under another name
        write_marker(self.B)  # the build stays complete, so only the running executable can protect it
        os.utime(self.B / ".asg-lab-rebuild", (NOW - 3000, NOW - 3000))
        link = self.tmp / "link-to-node"
        link.symlink_to(self.B / "mesh-llm")
        p = subprocess.Popen([str(link), "-c", "sleep 60; :"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.B, *self.B_src)
        self.gone(self.A)
        p.kill()
        p.wait()
        self.assertEqual(self.prune().returncode, 0)
        self.gone(self.B)  # nothing runs from it any more

    def test_the_env_file_is_sourced_in_a_clean_environment(self):
        # A variable this process inherited must not change what the env file's own ${STAGE:-...} resolves to (scripts/live_env_repoint.py).
        self.env.write_text(f'export OLD="${{STAGE:-{self.stage}}}/{self.A.name}/capsules"\nexport MESH_LLM_BIN={self.C}/mesh-llm\n')
        r = lab_sh("prune-stage", str(self.C), str(self.kit), str(self.env), env={"LAB_DIR": str(self.lab), "STAGE": "/other"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.A, *self.A_src)

    def test_a_source_tree_named_by_a_kept_nested_pay_lightning_stamp_stays(self):
        Y, Y_src = make_build(self.stage, "f", 1500, pay=True)  # newer than P, kept by the time bound anyway
        self.set_previous(Y)
        old_pay = self.stage / "src" / f"pay-lightning-{hexed('9', 40)}"
        old_pay.mkdir()
        os.utime(old_pay, (NOW - 9000, NOW - 9000))  # unreferenced and old
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(Y, *Y_src)  # all three source trees, the pay-lightning one named only by the nested stamp
        self.gone(old_pay)

    def test_the_nested_pay_lightning_stamp_is_required_for_a_kept_pl_build(self):
        Y, _ = make_build(self.stage, "f", 1500, pay=True)
        self.set_previous(Y)
        (Y / "pay-lightning" / "pay-lightning.commit").unlink()
        self.keeps_everything(self.prune())

    def test_a_missing_or_corrupt_stamp_of_a_kept_build_keeps_everything(self):
        (self.P / "capsules.commit").unlink()
        self.keeps_everything(self.prune())
        (self.P / "capsules.commit").write_text("abc123\n")  # readable but not a full commit
        self.keeps_everything(self.prune())

    def test_a_corrupt_stamp_of_the_new_build_keeps_everything(self):
        (self.C / "mesh-llm.commit").write_text("not a sha\n")
        self.keeps_everything(self.prune())

    def test_an_unreadable_input_keeps_everything(self):
        self.keeps_everything(self.prune(env=self.tmp / "no-such.env"))
        self.keeps_everything(self.prune(kit=self.tmp / "no-such-kit"))
        (self.lab / "nodes" / "lab-2" / "config.toml").unlink()
        self.keeps_everything(self.prune())

    def test_a_missing_launcher_keeps_everything(self):
        (self.lab / "run" / "lab-1.sh").unlink()
        self.keeps_everything(self.prune())

    def test_a_kit_without_old_paths_or_a_previous_build_outside_the_stage_keeps_everything(self):
        (self.kit / "lab-1.old.paths").unlink()  # a node without its file
        self.keeps_everything(self.prune())
        (self.kit / "lab-1.old.paths").write_text("/opt/mesh-llm\n-\n/opt/capsules\n")  # the lab's first roll: a hand-made build
        self.keeps_everything(self.prune())

    def test_a_malformed_runtime_line_keeps_everything(self):
        for mid in ("", "relative/runtime"):
            (self.kit / "lab-2.old.paths").write_text(f"{self.P}/mesh-llm\n{mid}\n{self.P}/capsules\n")
            self.keeps_everything(self.prune())
        (self.kit / "lab-2.old.paths").write_text(f"{self.P}/mesh-llm\n-\n{self.P}/capsules\n")  # "-": no runtime dir
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.gone(self.A)

    def test_a_truncated_kit_keeps_everything(self):
        for cut in (f"{self.P}/mesh-llm\n{self.P}/native-runtimes\n{self.P}/capsules",  # the last line unterminated
                    f"{self.P}/mesh-llm\n{self.P}/native-runtimes\n", ""):
            (self.kit / "lab-2.old.paths").write_text(cut)
            self.keeps_everything(self.prune())

    def test_a_previous_build_without_a_marker_keeps_everything(self):
        (self.P / ".asg-lab-rebuild").unlink()
        self.keeps_everything(self.prune())

    def test_only_complete_staged_names_are_candidates(self):
        odd = [self.stage / f"{self.A.name}.partial-123", self.stage / ".partial-1", self.stage / "other",
               self.stage / "ml-short-capx", self.stage / "src" / "mesh-llm-" , self.stage / "src" / f"capsules-{hexed('1', 39)}",
               self.stage / "src" / f"unknown-{hexed('1', 40)}", self.stage / "src" / "notes"]
        for o in odd:
            o.mkdir(parents=True, exist_ok=True)
            os.utime(o, (NOW - 9000, NOW - 9000))
        (self.stage / "ml-file").write_text("x")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(*odd, self.stage / "ml-file")
        self.gone(self.A)

    def test_a_staged_dir_that_fails_its_marker_is_kept(self):
        (self.A / "mesh-llm").write_text("tampered\n")
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"keeping {self.A}: it does not match its marker", r.stderr)
        self.kept(self.A)
        self.gone(self.B)

    def test_a_dir_without_a_marker_is_not_a_candidate(self):
        (self.A / ".asg-lab-rebuild").unlink()
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.A)

    def test_dry_run_removes_nothing_and_says_what_it_would(self):
        r = self.prune(dry=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.kept(self.A, self.B, self.P, self.C, *self.A_src, *self.B_src)
        self.assertRegex(r.stdout, rf"prune-stage: would remove {self.A} \d+ MiB")
        self.assertNotIn("prune-stage: removed", r.stdout)

    def test_an_unknown_extra_argument_is_refused_and_removes_nothing(self):
        r = self.prune("--dry-run")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("usage: lab.sh", r.stderr)
        self.kept(self.A, self.B)

    def test_it_is_idempotent(self):
        self.assertEqual(self.prune().returncode, 0)
        r = self.prune()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("prune-stage: removed /", r.stdout)
        self.kept(self.P, self.C)


@unittest.skipUnless(tlr.HAS_PROC and shutil.which("tmux"), "SKIPPED LOUDLY: the real-roll cases read /proc and need tmux: Linux only")
class PruneRollTest(tlr.RollTest):
    """A real roll (the fake nodes of tests/test_lab_roll.py) with older builds beside its old and new staged dirs."""

    def stage_dir(self, name, tail):
        if name == "old-build":  # the previous build must be a staged ml-* dir for the prune to know it
            name = "ml-111111111111-cap222222222222"
        d = super().stage_dir(name, tail)
        return d

    def setUp(self):
        super().setUp()
        stage = self.tmp / "stage"
        old_marker = self.old / ".asg-lab-rebuild"
        os.utime(old_marker, (NOW - 1000, NOW - 1000))
        (self.root / "labenv-test.sh").write_text(f"export MESH_LLM_BIN={self.new}/mesh-llm\n")  # the live env file the (fake) repoint would write
        self.stale, self.stale_src = make_build(stage, "7", 5000)
        self.stale_src_only = stage / "src" / f"mesh-llm-{hexed('8', 40)}"
        self.stale_src_only.mkdir()
        os.utime(self.stale_src_only, (NOW - 5000, NOW - 5000))

    def test_a_roll_that_exits_0_prunes_the_builds_older_than_the_previous_one(self):
        r = self.roll()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertRegex(r.stdout, rf"prune-stage: removed {self.stale} \d+ MiB", r.stderr)
        self.assertFalse(self.stale.exists() or self.stale_src_only.exists() or any(s.exists() for s in self.stale_src))
        self.assertTrue(self.old.exists() and self.new.exists())  # the previous (rollback) build and the new one

    def test_a_roll_that_fails_and_rolls_back_prunes_nothing(self):
        self.behave("lab-3: exit")
        r = self.roll()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("prune-stage", r.stdout + r.stderr)
        self.assertTrue(self.stale.exists() and self.stale_src_only.exists())

    def test_a_dry_run_roll_prunes_nothing(self):
        r = self.run_lab("--dry-run", "roll", str(self.new), "labenv-test.sh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.stale.exists())

    def test_a_prune_that_keeps_everything_does_not_change_the_rolls_exit(self):
        (self.old / "capsules.commit").write_text("corrupt\n")  # the previous build's stamp: prune-stage keeps everything
        r = self.roll()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("prune-stage: keeping everything", r.stderr)
        self.assertTrue(self.stale.exists())


# The inherited roll cases are test_lab_roll.py's own; only the cases above run here.
for _n in dir(tlr.RollTest):
    if _n.startswith("test_") and _n not in PruneRollTest.__dict__:
        setattr(PruneRollTest, _n, None)

if __name__ == "__main__":
    unittest.main()
