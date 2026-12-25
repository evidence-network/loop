"""scripts/goose_renew.py: when the Goose lab nodes get new stores, what a report changes (nothing), and what stops it.
Stand-in tools make the stores; the real tools were run by hand on scratch nodes (the pull request says how).

Run: python3 -m unittest tests.test_goose_renew -v
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import goose_renew  # noqa: E402
import live_harvest  # noqa: E402

CTL = r'''#!/usr/bin/env python3
import os, sys
from pathlib import Path
name = sys.argv[3]
p = Path(os.environ["XDG_CONFIG_HOME"]) / "capsule" / "profiles"
(p / f"{name}.yaml").rename(p / f"{name}-retired-20261225.yaml")
'''
DEAL = r'''#!/usr/bin/env python3
import json, os, sqlite3, sys
from pathlib import Path
a = sys.argv[1:]
if "init" in a:
    if os.environ.get("STUB_INIT_FAILS") and "--signing-key-file" in a:
        sys.exit(1)
    d = Path(a[a.index("--dir") + 1]); d.mkdir()
    for flag, f in (("--signing-key-file", "signing.seed"), ("--checkpoint-key-file", "checkpoint.seed")):
        (d / f).write_text(Path(a[a.index(flag) + 1]).read_text() if flag in a else "x")
    state = {"size": "1"}
    if not os.environ.get("STUB_OLD_LOGS"):
        state["leaf"] = "mmr-profile-01"
    db = sqlite3.connect(d / "deal.db")
    db.execute("CREATE TABLE cll_meta (log_id TEXT, state BLOB)")
    db.execute("INSERT INTO cll_meta VALUES ('l', ?)", (json.dumps(state).encode(),)); db.commit()
    p = Path(os.environ["XDG_CONFIG_HOME"]) / "capsule" / "profiles"; p.mkdir(parents=True, exist_ok=True)
    key = os.environ.get("STUB_KEY", "k")
    (p / f"{a[1]}.yaml").write_text(f"database: {d}/deal.db\ntrusted_keys:\n    - {key}\n")
else:
    home = Path(os.environ["HOME"]); (home / "deal" / "standard-history.json").write_text("{}")
'''


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}


class RenewTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.lab, tools = self.root / "goose", self.root / "tools"
        self.ctl, self.deal = tools / "bin" / "capsulectl", tools / "goose" / "bin" / "capsulectl-deal"
        for f, text in ((self.ctl, CTL), (self.deal, DEAL)):
            f.parent.mkdir(parents=True)
            f.write_text(text)
            f.chmod(0o755)
        self.addCleanup(self.env())
        for name in goose_renew.NAMES:
            home = self.lab / "homes" / name
            home.mkdir(parents=True)
            self.env(STUB_OLD_LOGS="1")
            goose_renew.run(home, self.deal, "--profile", name, "init", "--dir", home / "deal")
            (home / "deal" / "standard-history.json").write_text("{}")
        self.env()

    def env(self, **now):
        for k in ("STUB_OLD_LOGS", "STUB_INIT_FAILS", "STUB_KEY"):
            os.environ.pop(k, None)
        os.environ.update(now)
        return self.env

    def renew(self, mode="renew"):
        return goose_renew.renew(self.lab, mode, self.ctl, self.deal)

    def home(self, name="goose-1"):
        return self.lab / "homes" / name

    def test_a_report_says_what_it_would_do_and_changes_nothing(self):
        before = tree(self.lab)
        status, lines = self.renew("report")
        self.assertEqual(status, "would")
        for name in goose_renew.NAMES:
            self.assertTrue(any(l.startswith(f"{name}: move deal (4 files, ") for l in lines), lines)
        self.assertNotIn(str(self.root), json.dumps(lines))
        self.assertEqual(tree(self.lab), before)

    def test_it_waits_while_the_tools_start_older_logs(self):
        before = tree(self.lab)
        self.env(STUB_OLD_LOGS="1")
        for mode in ("report", "renew"):
            self.assertEqual(self.renew(mode)[0], "waiting")
        self.assertEqual(tree(self.lab), before)

    def test_it_keeps_the_old_store_and_the_keys_and_a_second_call_does_nothing(self):
        old = {n: tree(self.home(n) / "deal") for n in goose_renew.NAMES}
        self.assertEqual(self.renew()[0], "renewed")
        for n in goose_renew.NAMES:
            self.assertEqual(tree(self.home(n) / goose_renew.KEPT), old[n])
            self.assertTrue(goose_renew.new_format(self.home(n) / "deal"))
            for seed in goose_renew.SEEDS:
                self.assertEqual((self.home(n) / "deal" / seed).read_bytes(), old[n][seed])
            retired = goose_renew.profiles(self.home(n)) / f"{n}-retired-20261225.yaml"
            self.assertIn(f"{self.home(n)}/{goose_renew.KEPT}/deal.db", retired.read_text())
        # Not joined again yet: the next call asks for that again, and only for that.
        before = tree(self.lab)
        self.assertEqual(self.renew(), ("renewed", ["both stores are new; the nodes join again"]))
        self.assertEqual(tree(self.lab), before)
        goose_renew.main(["finish", "--lab", str(self.lab), "--tools", str(self.root / "tools")])
        before = tree(self.lab)
        self.assertEqual(self.renew(), ("nothing", ["both stores are already in the new format; nothing to do"]))
        self.assertEqual(tree(self.lab), before)

    def test_a_missing_key_file_on_one_node_leaves_both_alone(self):
        (self.home("goose-2") / "deal" / "checkpoint.seed").unlink()
        before = tree(self.lab)
        status, lines = self.renew()
        self.assertEqual((status, lines[-1]), ("refused", "goose-2: no checkpoint.seed in deal"))
        self.assertEqual(tree(self.lab), before)

    def test_a_move_that_lost_a_file_starts_no_new_store(self):
        self.env(STUB_INIT_FAILS="1")
        status, lines = self.renew()
        self.assertEqual((status, lines[-1]), ("refused", "`capsulectl-deal init` exited 1"))
        (self.home() / goose_renew.KEPT / "standard-history.json").unlink()
        self.env()
        status, lines = self.renew()
        self.assertEqual(status, "refused")
        self.assertIn("does not hold the files that were moved", lines[-1])
        self.assertFalse((self.home() / "deal").exists())

    def test_a_call_that_stopped_after_the_move_is_finished_by_the_next(self):
        self.env(STUB_INIT_FAILS="1")
        self.assertEqual(self.renew()[0], "refused")
        self.env()
        self.assertEqual(self.renew()[0], "renewed")
        self.assertTrue(all(goose_renew.new_format(self.home(n) / "deal") for n in goose_renew.NAMES))

    def test_other_key_ids_or_a_second_kept_store_refuse(self):
        self.env(STUB_KEY="other")
        self.assertIn("key ids are not the old one's", self.renew()[1][-1])
        (self.home("goose-2") / goose_renew.KEPT).mkdir()
        self.env()
        self.assertIn("exists beside a store in the older format", self.renew()[1][-1])

    def test_an_unreadable_or_mixed_store_refuses(self):
        db = sqlite3.connect(self.home() / "deal" / "deal.db")
        db.execute("INSERT INTO cll_meta VALUES ('m', ?)", (b'{"leaf":"mmr-profile-01"}',))
        db.commit()
        db.close()
        self.assertIn("logs in both formats", self.renew()[1][-1])
        (self.home() / "deal" / "deal.db").write_text("no database")
        self.assertIn("cannot read the store's log format", self.renew()[1][-1])

    def test_the_wallets_count_starts_at_the_new_stores(self):
        start = "2026-11-25T13:07:14Z"
        self.assertEqual(goose_renew.count_since(self.lab, start), start)
        goose_renew.main(["finish", "--lab", str(self.lab), "--tools", str(self.root / "tools")])
        self.assertGreater(goose_renew.count_since(self.lab, start), start)

    def test_the_pull_request_names_a_failed_pass_and_what_was_done_to_the_stores(self):
        renew = {"mode": "renew", "status": "refused", "lines": ["goose-2: no checkpoint.seed in deal"]}
        text = live_harvest.goose_lines({"goose": {"status": "failed", "reason": "why", "renew": renew}})
        self.assertIn("- Goose run: RED: why\n", text)
        self.assertIn("- Goose stores (renew): refused: goose-2: no checkpoint.seed in deal\n", text)
        self.assertEqual(live_harvest.goose_lines({"goose": {"status": "ran", "renew": {"mode": "report", "status": "nothing", "lines": []}}}), "")
        self.assertEqual(live_harvest.goose_lines({}), "")

    def test_goose_sh_reads_the_mode_from_the_repository_and_a_dry_run_only_reports(self):
        self.assertIn((ROOT / "lab" / "goose-renew.mode").read_text(), ("report\n", "renew\n"))
        python = self.root / "tools" / "goose" / "venv" / "bin" / "python"
        python.parent.mkdir(parents=True)
        python.symlink_to(sys.executable)
        (self.lab / "ids.json").write_text("{}")
        before = tree(self.lab)
        r = subprocess.run([str(ROOT / "lab" / "goose.sh"), "--dry-run", "renew"], stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, env={**os.environ, "LAB_DIR": str(self.root), "LOOP_TOOLS": str(self.root / "tools")})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("goose stores: report: would", r.stdout)
        self.assertEqual(tree(self.lab), before)


if __name__ == "__main__":
    unittest.main()
