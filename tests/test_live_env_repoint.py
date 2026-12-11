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

    def run_it(self, extra=None, path=None):
        e = {k: v for k, v in os.environ.items() if k not in STAGED}
        e.update(self.new if extra is None else extra)
        return subprocess.run([sys.executable, "-I", str(SCRIPT), "repoint", str(path or self.env)], env=e, capture_output=True, text=True)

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

    def test_a_line_with_two_assignments_keeps_the_one_the_roll_does_not_move(self):
        # The payer's real line (loop#565): the 12-03 repoint replaced it whole and the next run had no LEXE_PLUGIN.
        wallet = "/home/looplab/lab-bin/lexe-wallet"
        pay = self.staged(PAY)
        self.env.write_text(OLD + f"export PAY_LIGHTNING_ARCHIVE=/home/looplab/lab-bin-436/pay-lightning-pe5.tar.gz LEXE_PLUGIN={wallet}\n"
                            "export LAB_ONLY='lab-1 lab-3' MESH_LLM_RUNTIME=\"/old runtime\" CAPSULES_SRC=/old/c LAB_TWINS=1  # nodes\n")
        r = self.run_it({**self.new, **pay, "LAB_REPOINT_KEYS": " ".join([*self.new, *pay])})
        self.assertEqual(r.returncode, 0, r.stderr)
        want = {**self.new, **pay}
        self.assertEqual(self.read(*want), list(want.values()))
        self.assertEqual(self.read("LEXE_PLUGIN", "LAB_ONLY", "LAB_TWINS", "LAB_DIR", "LAB_PAYMENTS"), [wallet, "lab-1 lab-3", "1", "/lab", "1"])
        self.assertIn(f"export PAY_LIGHTNING_ARCHIVE={pay['PAY_LIGHTNING_ARCHIVE']} LEXE_PLUGIN={wallet}\n", self.env.read_text())

    def test_an_operator_right_after_a_value_is_not_part_of_it(self):
        self.env.write_text(OLD + "export CAPSULES_BIN=/old/capsules&&export LAB_AFTER=yes;export LAB_LAST=1\n")
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"export CAPSULES_BIN={self.new['CAPSULES_BIN']}&&export LAB_AFTER=yes;export LAB_LAST=1\n", self.env.read_text())
        self.assertEqual(self.read("CAPSULES_BIN", "LAB_AFTER", "LAB_LAST"), [self.new["CAPSULES_BIN"], "yes", "1"])

    def test_the_proof_reads_the_file_as_the_daily_run_does_with_loop_live_env_set(self):
        # An override that applies only inside the daily run (which has LOOP_LIVE_ENV) still counts.
        old_bin = self.staged({"OLD": "old-capsules"})["OLD"]
        text = OLD + f'if [ "${{LOOP_LIVE_ENV-}}" = {self.env} ]; then export CAPSULES_BIN={old_bin}; fi\n'
        self.env.write_text(text)
        self.refused(self.run_it(), text, "reads another CAPSULES_BIN")

    def test_a_rewrite_that_would_change_another_variable_is_refused(self):
        # A value built from a moved one changes with it: nobody asked for that.
        text = OLD + 'export LAB_TOOL="$CAPSULES_BIN-tool"\n'
        self.env.write_text(text)
        self.refused(self.run_it(), text, "would also change LAB_TOOL")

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
        self.assertIn("PAY_LIGHTNING_BIN=/old/pay", self.env.read_text())
        self.assertNotIn("PAY_LIGHTNING_SRC", self.env.read_text())
        r = self.run_it({**self.new, **pay, "LAB_REPOINT_KEYS": " ".join([*self.new, *pay])})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.read(*pay), list(pay.values()))
        self.assertNotIn("/old/pay", self.env.read_text())

    def test_a_name_with_digits_is_replaced_in_place_roll_after_roll(self):
        # PAY_LIGHTNING_SHA256 holds digits: two rolls leave one line for it, holding the second value.
        pay = self.staged(PAY)
        self.env.write_text(OLD + "export PAY_LIGHTNING_SHA256=old\n")
        keys = " ".join([*self.new, *pay, "PAY_LIGHTNING_SHA256"])
        for content in ("one", "two"):
            Path(pay["PAY_LIGHTNING_ARCHIVE"]).write_text(content)
            value = hashlib.sha256(content.encode()).hexdigest()
            r = self.run_it({**self.new, **pay, "PAY_LIGHTNING_SHA256": value, "LAB_REPOINT_KEYS": keys})
            self.assertEqual(r.returncode, 0, r.stderr)
        lines = [l for l in self.env.read_text().splitlines() if "PAY_LIGHTNING_SHA256=" in l]
        self.assertEqual(lines, ["export PAY_LIGHTNING_SHA256=" + value])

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

    def test_a_later_assignment_that_points_back_at_a_readable_old_path_is_refused(self):
        # An indented assignment is not a line the rewrite owns; sourced last, it still wins, so the proof reads the old path.
        old_src = self.staged({"OLD": "old-src/"})["OLD"]
        text = OLD + f"  export MESH_LLM_SRC={old_src}\n"
        self.env.write_text(text)
        self.refused(self.run_it(), text, "reads another MESH_LLM_SRC")

    def test_a_proof_that_reads_bytes_that_are_not_text_is_a_failed_proof(self):
        self.env.write_text(OLD + "printf '\\377' >&2; export MESH_LLM_BIN=$'\\xff'\n")
        text = self.env.read_text()
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(self.env.read_text(), text)

    def test_usage_and_a_missing_file(self):
        self.assertEqual(subprocess.run([sys.executable, "-I", str(SCRIPT)], capture_output=True).returncode, 2)
        self.assertEqual(self.run_it(path=self.tmp / "none.sh").returncode, 1)


if __name__ == "__main__":
    unittest.main()
