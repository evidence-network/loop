"""scripts/live_env_repoint.py (evidence-network/loop#543): the env step of a lab roll run from inside live_daily.sh.

Run: python3 -B -m unittest tests.test_live_env_repoint -v
"""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "live_env_repoint.py"
NEW = {"MESH_LLM_BIN": "/stage/d/mesh-llm", "MESH_LLM_RUNTIME": "/stage/d/native-runtimes", "MESH_LLM_SRC": "/stage/src/m",
       "CAPSULES_BIN": "/stage/d/capsules", "CAPSULES_SRC": "/stage/src/c"}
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

    def run_it(self, extra=None, path=None):
        e = {k: v for k, v in os.environ.items() if k not in NEW}
        e.update(NEW if extra is None else extra)
        return subprocess.run([sys.executable, "-I", str(SCRIPT), "repoint", str(path or self.env)], env=e, capture_output=True, text=True)

    def sourced(self):
        out = subprocess.run(["bash", "-c", f". {self.env}; " + "; ".join(f'echo "${k}"' for k in NEW) + "; echo $LAB_DIR $LAB_PAYMENTS"],
                             capture_output=True, text=True, env={"PATH": os.environ["PATH"]}).stdout.split("\n")
        return out

    def test_the_five_values_change_everything_else_stays_and_the_old_file_is_kept(self):
        r = self.run_it()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.sourced()[:5], list(NEW.values()))
        self.assertEqual(self.sourced()[5], "/lab 1")
        text = self.env.read_text()
        self.assertIn("# the lab's env", text)
        self.assertEqual(oct(self.env.stat().st_mode & 0o777), "0o640")
        backups = list(self.tmp.glob("labenv.sh.pre-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(), OLD)
        self.assertEqual(oct(backups[0].stat().st_mode & 0o777), "0o640")
        # The line lab.sh roll keeps for a person if a later proof fails.
        self.assertIn(f"rollback: mv {backups[0]} {self.env}", r.stdout)

    def test_the_pay_lightning_values_move_only_when_the_roll_names_them(self):
        # loop#565: a staged dir with pay-lightning moves its three paths too; a roll that names none leaves an inherited value alone.
        pay = {"PAY_LIGHTNING_BIN": "/stage/d/pay-lightning/pay-lightning", "PAY_LIGHTNING_ARCHIVE": "/stage/d/pay-lightning.tar.gz",
               "PAY_LIGHTNING_SRC": "/stage/src/p"}
        self.env.write_text(OLD + "export PAY_LIGHTNING_BIN=/old/pay\n")
        r = self.run_it({**NEW, **pay})  # exported but not named: an inherited value is never written
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("PAY_LIGHTNING_BIN=/old/pay", self.env.read_text())
        self.assertNotIn("PAY_LIGHTNING_SRC", self.env.read_text())
        r = self.run_it({**NEW, **pay, "LAB_REPOINT_KEYS": " ".join([*NEW, *pay])})
        self.assertEqual(r.returncode, 0, r.stderr)
        out = subprocess.run(["bash", "-c", f". {self.env}; " + "; ".join(f'echo "${k}"' for k in pay)],
                             capture_output=True, text=True, env={"PATH": os.environ["PATH"]}).stdout.split("\n")
        self.assertEqual(out[:3], list(pay.values()))
        self.assertNotIn("/old/pay", self.env.read_text())

    def test_a_name_with_digits_is_replaced_in_place_roll_after_roll(self):
        # PAY_LIGHTNING_SHA256 holds digits: two rolls leave one line for it, holding the second value.
        self.env.write_text(OLD + "export PAY_LIGHTNING_SHA256=old\n")
        keys = " ".join([*NEW, "PAY_LIGHTNING_SHA256"])
        for value in ("a" * 64, "b" * 64):
            r = self.run_it({**NEW, "PAY_LIGHTNING_SHA256": value, "LAB_REPOINT_KEYS": keys})
            self.assertEqual(r.returncode, 0, r.stderr)
        lines = [l for l in self.env.read_text().splitlines() if "PAY_LIGHTNING_SHA256=" in l]
        self.assertEqual(lines, ["export PAY_LIGHTNING_SHA256=" + "b" * 64])

    def test_a_named_pay_lightning_value_the_roll_did_not_export_changes_nothing(self):
        r = self.run_it({**NEW, "LAB_REPOINT_KEYS": " ".join([*NEW, "PAY_LIGHTNING_BIN"])})
        self.assertEqual(r.returncode, 1)
        self.assertIn("did not export PAY_LIGHTNING_BIN", r.stderr)
        self.assertEqual(self.env.read_text(), OLD)

    def test_a_key_list_that_drops_a_build_value_or_names_another_is_refused(self):
        for keys in ("MESH_LLM_BIN", " ".join([*NEW, "LAB_DIR"])):
            with self.subTest(keys):
                r = self.run_it({**NEW, "LAB_REPOINT_KEYS": keys})
                self.assertEqual(r.returncode, 2, r.stderr)
                self.assertEqual(self.env.read_text(), OLD)
                self.assertEqual(list(self.tmp.glob("labenv.sh.pre-*")), [])

    def test_a_file_that_fails_to_source_is_restored(self):
        self.env.write_text(OLD + "exit 1\n")
        text = self.env.read_text()
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(self.env.read_text(), text)

    def test_a_missing_variable_changes_nothing(self):
        r = self.run_it({k: v for k, v in NEW.items() if k != "CAPSULES_SRC"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("CAPSULES_SRC", r.stderr)
        self.assertEqual(self.env.read_text(), OLD)
        self.assertEqual(list(self.tmp.glob("*.pre-*")), [])

    def test_a_file_that_does_not_read_back_as_written_is_restored(self):
        # An indented assignment is not a line the rewrite owns; sourced last, it still wins, so the proof reads another path.
        self.env.write_text(OLD + "  export MESH_LLM_SRC=/elsewhere\n")
        text = self.env.read_text()
        r = self.run_it()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn("MESH_LLM_SRC", r.stderr)
        self.assertEqual(self.env.read_text(), text)

    def test_a_proof_that_prints_bytes_that_are_not_text_is_a_failed_proof_and_restores(self):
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
