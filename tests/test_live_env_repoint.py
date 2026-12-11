"""scripts/live_env_repoint.py (evidence-network/loop#543): the env step of a lab roll run from inside live_daily.sh.

Run: python3 -B -m unittest tests.test_live_env_repoint -v
"""
import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "live_env_repoint.py"
# Where the staged files stand under the test's directory; a name ending in / is a directory.
STAGED = {"MESH_LLM_BIN": "d/mesh-llm", "MESH_LLM_RUNTIME": "d/native-runtimes/", "MESH_LLM_SRC": "src/m/",
          "CAPSULES_BIN": "d/capsules", "CAPSULES_SRC": "src/c/"}
PAY = {"PAY_LIGHTNING_BIN": "d/pay-lightning/pay-lightning", "PAY_LIGHTNING_ARCHIVE": "d/pay-lightning.tar.gz",
       "PAY_LIGHTNING_SRC": "src/p/"}
OLD = """# the lab's env
export LAB_DIR=/lab
export MESH_LLM_BIN=/old/mesh-llm
MESH_LLM_SRC=/old/src
export CAPSULES_BIN='/old/capsules'
export LAB_PAYMENTS=1
"""


class RepointTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="repoint-"))
        self.env = self.tmp / "labenv.sh"
        self.env.write_text(OLD)
        self.env.chmod(0o640)
        self.new = self.staged(STAGED)

    def staged(self, layout):
        out = {}
        for k, rel in layout.items():
            path = self.tmp / "stage" / rel
            if rel.endswith("/"):
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(k)
            out[k] = str(path)
        return out

    def run_it(self, extra=None, path=None, cwd=None):
        e = {k: v for k, v in os.environ.items() if k not in STAGED and k != "LOOP_LIVE_ENV"}
        e.update(self.new if extra is None else extra)
        return subprocess.run([sys.executable, "-I", str(SCRIPT), "repoint", str(path or self.env)], env=e, cwd=cwd, capture_output=True, text=True)

    def read(self, *names):
        """The values a fresh bash reads from the env file."""
        script = f". {self.env}; " + "; ".join(f'echo "${k}"' for k in names)
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={"PATH": os.environ["PATH"]}).stdout.split("\n")[:len(names)]

    def refused(self, r, text, why):
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn(why, r.stderr)
        self.assertEqual(self.env.read_text(), text)
        self.assertEqual(sorted(p.name for p in self.tmp.glob("labenv.sh*")), ["labenv.sh"])  # no backup, no leftover temp file

    def test_the_five_values_change_everything_else_stays_and_the_old_file_is_kept(self):
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(*self.new), list(self.new.values()))
        self.assertEqual(self.read("LAB_DIR", "LAB_PAYMENTS"), ["/lab", "1"])
        text = self.env.read_text()
        self.assertIn("# the lab's env", text)
        self.assertEqual(oct(self.env.stat().st_mode & 0o777), "0o640")
        backups = list(self.tmp.glob("labenv.sh.pre-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), OLD)
        self.assertEqual(oct(backups[0].stat().st_mode & 0o777), "0o640")
        # The line lab.sh roll keeps for a person if a later proof fails.
        self.assertIn(f"rollback: mv {backups[0]} {self.env}", r.stdout)

    def test_a_line_with_two_assignments_is_left_as_it_is_and_the_roll_block_wins(self):
        # The payer's real line (loop#565): the 12-03 repoint replaced it whole and the next run had no LEXE_PLUGIN.
        wallet = "/home/looplab/lab-bin/lexe-wallet"
        pay = self.staged(PAY)
        line = f"export PAY_LIGHTNING_ARCHIVE=/home/looplab/lab-bin-436/pay-lightning-pe5.tar.gz LEXE_PLUGIN={wallet}\n"
        self.env.write_text(OLD + line)
        want = {**self.new, **pay}
        r = self.run_it({**want, "LAB_REPOINT_KEYS": " ".join(want)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(*want), list(want.values()))
        self.assertEqual(self.read("LEXE_PLUGIN", "LAB_DIR", "LAB_PAYMENTS"), [wallet, "/lab", "1"])
        self.assertTrue(self.env.read_text().startswith(OLD + line + "# >>> lab roll"), self.env.read_text())

    def test_the_next_roll_replaces_the_block_and_keeps_what_it_does_not_move(self):
        pay = self.staged(PAY)
        want = {**self.new, **pay}
        self.assertEqual(self.run_it({**want, "LAB_REPOINT_KEYS": " ".join(want)}).returncode, 0)
        newer = self.staged({k: "next/" + rel for k, rel in STAGED.items()})
        r = self.run_it(newer)  # a roll that moves no pay-lightning keeps the last one's
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(*newer, *pay), [*newer.values(), *pay.values()])
        text = self.env.read_text()
        self.assertTrue(text.startswith(OLD + "# >>> lab roll"), text)
        self.assertEqual(text.count("# >>> lab roll"), 1)
        self.assertEqual(text.count("MESH_LLM_SRC="), 2)  # the file's own line and the block's

    def test_a_value_with_blanks_and_quotes_is_read_back_as_given(self):
        new = self.staged({k: "it's a dir/" + rel for k, rel in STAGED.items()})
        for _ in range(2):  # the second run reads the first one's block
            r = self.run_it(new)
            self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(*new), list(new.values()))

    def test_a_variable_derived_earlier_from_a_moved_one_is_refused_by_name(self):
        # The block comes last, so these would keep pointing into the build the roll replaces.
        for name, line in (("LAB_TOOL", 'export LAB_TOOL="$CAPSULES_SRC/bin"'), ("PATH", 'export PATH="$PATH:$MESH_LLM_SRC"'),
                           ("LAB_SAME", "LAB_SAME=$CAPSULES_BIN")):
            with self.subTest(name):
                text = OLD + "export CAPSULES_SRC=/old/c\n" + line + "\n"
                self.env.write_text(text)
                self.refused(self.run_it(), text, f"still pointing into the build the roll replaces: {name}")

    def test_the_old_path_is_matched_as_a_path_not_as_text(self):
        base = OLD + "export CAPSULES_SRC=/old/c\n"
        for line in ("LAB_X=/old/./c", "LAB_X=/old/x/../c/bin", "LAB_X=/usr/bin:/old//c", "LAB_X=--src=/old/c"):
            with self.subTest(line):
                self.env.write_text(base + line + "\n")
                self.refused(self.run_it(), base + line + "\n", "still pointing into the build the roll replaces: LAB_X")
        # Another path that only holds the old one's text is not in the old build.
        self.env.write_text(base + "LAB_X=/archive/old/c\nLAB_Y=/old/c-notes\n")
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_variable_pointing_beside_a_moved_file_in_the_old_staged_dir_is_refused(self):
        old = self.tmp / "ml-old"
        old.mkdir()
        (old / ".asg-lab-rebuild").write_text("")
        text = OLD + f"export CAPSULES_BIN={old}/capsules\nexport LAB_EXTRA={old}/native-runtimes/x\n"
        self.env.write_text(text)
        self.refused(self.run_it(), text, "still pointing into the build the roll replaces: LAB_EXTRA")

    def test_the_proof_reads_the_file_with_loop_live_env_as_the_daily_run_has_it(self):
        # The daily run holds the string it was started with, relative or not; a line that depends on it counts.
        text = OLD + 'if [ "${LOOP_LIVE_ENV-}" = ./labenv.sh ]; then export LAB_HINT="$CAPSULES_BIN"; fi\n'
        self.env.write_text(text)
        for env, path in (({"LOOP_LIVE_ENV": "./labenv.sh"}, self.env), ({}, "./labenv.sh")):
            with self.subTest(env):
                r = self.run_it({**self.new, **env}, path=path, cwd=self.tmp)
                self.refused(r, text, "still pointing into the build the roll replaces: LAB_HINT")

    def test_a_file_that_returns_before_the_block_is_refused(self):
        text = OLD + "return 0\n"
        self.env.write_text(text)
        self.refused(self.run_it(), text, "reads another MESH_LLM_BIN")

    def test_a_variable_that_would_read_differently_is_refused(self):
        text = OLD + "export LAB_NONCE=$RANDOM$RANDOM$RANDOM\n"
        self.env.write_text(text)
        self.refused(self.run_it(), text, "would also change LAB_NONCE")

    def test_a_block_someone_edited_is_not_rewritten(self):
        text = OLD + "# >>> lab roll: the deployed build (the next roll replaces this block) >>>\necho by hand\n# <<< lab roll <<<\n"
        self.env.write_text(text)
        self.refused(self.run_it(), text, "a line the roll did not write")

    def test_a_staged_path_that_is_missing_or_of_the_wrong_kind_is_refused(self):
        for key, value in (("CAPSULES_BIN", str(self.tmp / "none")), ("MESH_LLM_BIN", self.new["CAPSULES_SRC"]),
                           ("MESH_LLM_SRC", self.new["CAPSULES_BIN"])):
            with self.subTest(key):
                self.refused(self.run_it({**self.new, key: value}), OLD, f"not readable as staged: {key}")

    @unittest.skipIf(os.geteuid() == 0, "root reads any file")
    def test_a_staged_path_this_user_cannot_read_is_refused(self):
        for key, mode in (("CAPSULES_BIN", 0o000), ("CAPSULES_SRC", 0o600)):
            with self.subTest(key):
                old_mode = os.stat(self.new[key]).st_mode & 0o777
                os.chmod(self.new[key], mode)
                self.addCleanup(os.chmod, self.new[key], old_mode)
                self.refused(self.run_it(), OLD, f"not readable as staged: {key}")
                os.chmod(self.new[key], old_mode)

    def test_a_digest_that_is_not_the_archives_is_refused(self):
        pay = {**self.staged(PAY), "PAY_LIGHTNING_SHA256": "0" * 64}
        r = self.run_it({**self.new, **pay, "LAB_REPOINT_KEYS": " ".join([*self.new, *pay])})
        self.refused(r, OLD, "not readable as staged: PAY_LIGHTNING_SHA256")

    def test_the_pay_lightning_values_move_only_when_the_roll_names_them(self):
        # loop#565: a staged dir with pay-lightning moves its paths too; a roll that names none leaves an inherited value alone.
        pay = self.staged(PAY)
        self.env.write_text(OLD + "export PAY_LIGHTNING_BIN=/old/pay\n")
        r = self.run_it({**self.new, **pay})  # exported but not named: an inherited value is never written
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read("PAY_LIGHTNING_BIN", "PAY_LIGHTNING_SRC"), ["/old/pay", ""])
        r = self.run_it({**self.new, **pay, "LAB_REPOINT_KEYS": " ".join([*self.new, *pay])})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(*pay), list(pay.values()))

    def test_a_named_pay_lightning_value_the_roll_did_not_export_changes_nothing(self):
        r = self.run_it({**self.new, "LAB_REPOINT_KEYS": " ".join([*self.new, "PAY_LIGHTNING_BIN"])})
        self.assertEqual(r.returncode, 1)
        self.assertIn("did not export PAY_LIGHTNING_BIN", r.stderr)
        self.assertEqual(self.env.read_text(), OLD)

    def test_a_key_list_that_drops_a_build_value_or_names_another_is_refused(self):
        for keys in ("MESH_LLM_BIN", " ".join([*STAGED, "LAB_DIR"])):
            with self.subTest(keys):
                r = self.run_it({**self.new, "LAB_REPOINT_KEYS": keys})
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertEqual(self.env.read_text(), OLD)
                self.assertEqual(list(self.tmp.glob("labenv.sh.pre-*")), [])

    def test_a_file_that_fails_to_source_is_not_touched(self):
        self.env.write_text(OLD + "exit 1\n")
        text = self.env.read_text()
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(self.env.read_text(), text)

    def test_a_missing_variable_changes_nothing(self):
        r = self.run_it({k: v for k, v in self.new.items() if k != "CAPSULES_SRC"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("CAPSULES_SRC", r.stderr)
        self.assertEqual(self.env.read_text(), OLD)
        self.assertEqual(list(self.tmp.glob("*.pre-*")), [])

    def test_usage_and_a_missing_file(self):
        self.assertEqual(subprocess.run([sys.executable, "-I", str(SCRIPT)], capture_output=True).returncode, 2)
        self.assertEqual(self.run_it(path=self.tmp / "none.sh").returncode, 1)


if __name__ == "__main__":
    unittest.main()
