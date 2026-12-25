"""scripts/goose_renew.py: when the Goose lab nodes get new stores, what a report changes (nothing), and what stops it.
Stand-in tools make the stores; the real tools were run by hand on scratch nodes (the pull request says how).

Run: python3 -m unittest tests.test_goose_renew -v
"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import goose_renew  # noqa: E402
import live_harvest  # noqa: E402

DEAL = r'''#!/usr/bin/env python3
import json, os, sqlite3, sys
from pathlib import Path
a = sys.argv[1:]
home = Path(os.environ["HOME"])
if "init" in a:
    d = Path(a[a.index("--dir") + 1]); d.mkdir()
    if os.environ.get("STUB_INIT_FAILS") and "--signing-key-file" in a:
        sys.exit("no init at " + str(d))
    for flag, f in (("--signing-key-file", "signing.seed"), ("--checkpoint-key-file", "checkpoint.seed")):
        (d / f).write_text(Path(a[a.index(flag) + 1]).read_text() if flag in a else "x")
    state = {"size": "1"}
    if not os.environ.get("STUB_OLD_LOGS"):
        state["leaf"] = "mmr-profile-01"
    db = sqlite3.connect(d / "deal.db")
    db.execute("CREATE TABLE cll_meta (log_id TEXT, state BLOB)")
    db.execute("INSERT INTO cll_meta VALUES ('l', ?)", (json.dumps(state).encode(),)); db.commit()
    p = home / ".config" / "capsule" / "profiles"; p.mkdir(parents=True, exist_ok=True)
    key = os.environ.get("STUB_KEY", "a") * 64
    (p / f"{a[1]}.yaml").write_text(f"database: {d}/deal.db\ntrusted_keys:\n    - {key}\n    - {'b' * 64}\n")
else:
    if os.environ.get("STUB_DECLARE_FAILS"):
        sys.exit(1)
    (home / "deal" / "standard-history.json").write_text("{}")
'''


def tree(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(Path(root).rglob("*")) if p.is_file()}


class Stopped(Exception):
    pass


class RenewTest(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.root = Path(t.name)
        self.lab, self.tools = self.root / "goose", self.root / "tools"
        self.deal = self.tools / "goose" / "bin" / "capsulectl-deal"
        self.deal.parent.mkdir(parents=True)
        self.deal.write_text(DEAL)
        self.deal.chmod(0o755)
        self.addCleanup(self.env)
        self.env(STUB_OLD_LOGS="1")
        for name in goose_renew.NAMES:
            home = self.home(name)
            home.mkdir(parents=True)
            goose_renew.run(home, self.deal, "--profile", name, "init", "--dir", home / "deal")
            (home / "deal" / "standard-history.json").write_text("{}")
            (home / "mailbox.key").write_text("m")
        self.env()

    def env(self, **now):
        for k in [k for k in os.environ if k.startswith("STUB_")]:
            del os.environ[k]
        os.environ.update(now)

    def home(self, name="goose-1"):
        return self.lab / "homes" / name

    def kept(self, name="goose-1"):
        return self.lab / "homes" / f"{name}{goose_renew.KEPT}"

    def renew(self, mode="renew"):
        return goose_renew.renew(self.lab, mode, self.deal)

    def refused(self, why):
        """The call refuses for `why` and changes neither home."""
        before = tree(self.lab / "homes")
        status, lines = self.renew()
        self.assertEqual(status, "refused", lines)
        self.assertIn(why, lines[-1])
        self.assertNotIn(str(self.root), json.dumps(lines))
        self.assertEqual(tree(self.lab / "homes"), before)

    def assert_renewed(self, old):
        for n in goose_renew.NAMES:
            now, kept = tree(self.home(n)), tree(self.kept(n))
            self.assertTrue(goose_renew.new_format(self.home(n) / "deal"))
            prof = f".config/capsule/profiles/{n}.yaml"
            self.assertEqual({k: v for k, v in kept.items() if k != prof}, {k: v for k, v in old[n].items() if k != prof})
            self.assertIn(f"database: {self.kept(n)}/deal/deal.db\n", kept[prof].decode())
            self.assertIn(f"database: {self.home(n)}/deal/deal.db\n", now[prof].decode())
            for f in ("deal/signing.seed", "deal/checkpoint.seed", "mailbox.key"):
                self.assertEqual(now[f], old[n][f])

    def test_a_report_says_what_it_would_do_and_changes_nothing(self):
        before = tree(self.lab)
        status, lines = self.renew("report")
        self.assertEqual(status, "would")
        for name in goose_renew.NAMES:
            self.assertTrue(any(l.startswith(f"{name}: move the present home (6 files, ") for l in lines), lines)
        self.assertNotIn(str(self.root), json.dumps(lines))
        self.assertEqual(tree(self.lab), before)

    def test_it_waits_while_the_tools_start_older_logs(self):
        before = tree(self.lab)
        self.env(STUB_OLD_LOGS="1")
        for mode in ("report", "renew"):
            self.assertEqual(self.renew(mode)[0], "waiting")
        self.assertEqual(tree(self.lab), before)

    def test_it_keeps_the_old_home_and_the_keys_and_a_second_call_does_nothing(self):
        old = {n: tree(self.home(n)) for n in goose_renew.NAMES}
        self.assertEqual(self.renew()[0], "renewed")
        self.assert_renewed(old)
        self.assertEqual(self.renew()[0], "renewed")  # not joined again yet: the next call asks for that again
        self.assert_renewed(old)
        goose_renew.finish(self.lab)
        before = tree(self.lab)
        self.assertEqual(self.renew(), ("nothing", ["both stores are already in the new format; nothing to do"]))
        self.assertEqual(tree(self.lab), before)

    def test_stopped_at_any_step_the_next_call_finishes_the_same_way(self):
        # Every change goes through one of these three calls; stop before the nth, for each n, then call again.
        old = {n: tree(self.home(n)) for n in goose_renew.NAMES}
        calls = {"n": 0, "stop": None}

        def stopping(real):
            def f(*args, **kw):
                calls["n"] += 1
                if calls["n"] == calls["stop"]:
                    raise Stopped
                return real(*args, **kw)
            return f
        fresh = self.root / "fresh"
        shutil.copytree(self.lab, fresh, symlinks=True)
        for stop in range(1, 100):
            shutil.rmtree(self.lab)
            shutil.copytree(fresh, self.lab, symlinks=True)
            calls.update(n=0, stop=stop)
            with mock.patch.object(goose_renew, "run", stopping(goose_renew.run)), \
                    mock.patch.object(goose_renew, "write_atomic", stopping(goose_renew.write_atomic)), \
                    mock.patch.object(Path, "rename", stopping(Path.rename)):
                try:
                    self.renew()
                    break
                except Stopped:
                    pass
            self.assertEqual(self.renew()[0], "renewed", stop)
            self.assert_renewed(old)
        self.assertEqual(stop, 15)  # probe, two runs per node, the plan, then two renames and two profiles per node

    def test_what_it_refuses_leaves_both_homes_alone(self):
        for stub, why in (("STUB_INIT_FAILS", "`capsulectl-deal init` exited 1"),
                          ("STUB_DECLARE_FAILS", "`capsulectl-deal standard-history declare` exited 1")):
            self.env(**{stub: "1"})
            self.refused(why)
        self.env(STUB_KEY="c")
        for _ in range(2):  # and again the next day
            self.refused("goose-1: the new store's key ids are not the old one's")
        self.env()
        seed = self.home("goose-2") / "deal" / "checkpoint.seed"
        seed.unlink()
        self.refused("goose-2: no checkpoint.seed")
        seed.write_text("x")
        self.kept("goose-2").mkdir()
        self.refused("exists beside a store in the older format")
        self.kept("goose-2").rmdir()
        (self.lab / goose_renew.DONE).write_text('{"since": "2026-')  # damaged: known before anything is paid
        self.refused("JSONDecodeError")

    def test_homes_that_are_missing_refuse(self):
        shutil.rmtree(self.lab / "homes")
        (self.lab / "homes").mkdir()
        self.refused("goose-1: no signing.seed or checkpoint.seed")

    def test_a_moved_home_that_lost_a_file_gets_no_new_store(self):
        with mock.patch.object(goose_renew, "files", side_effect=[{"a": 1}, {"a": 1}, {"a": 1}, {"a": 1}, {}]):
            status, lines = self.renew()
        self.assertEqual(status, "refused")
        self.assertIn("goose-1-before-interop-3 does not hold the files that were moved", lines[-1])
        self.assertFalse(self.home().exists())
        self.assertTrue(self.home("goose-2").exists() and not self.kept("goose-2").exists())

    def test_a_plan_that_is_not_whole_moves_nothing_and_is_never_called_done(self):
        good = {n: {"staged": f"staged-{n}-x", "files": {}} for n in goose_renew.NAMES}
        for plan in ({}, {"goose-1": good["goose-1"]}, {**good, "goose-2": {"staged": "../x", "files": {}}}):
            (self.lab / goose_renew.PLAN).write_text(json.dumps(plan))
            self.refused("renewing.json is not a plan for both nodes")
        (self.lab / goose_renew.PLAN).write_text(json.dumps(good))  # neither staged home exists, and nothing was moved
        self.refused("FileNotFoundError")

    def test_the_two_nodes_are_renewed_together_or_not_at_all(self):
        shutil.rmtree(self.home("goose-2") / "deal")
        goose_renew.run(self.home("goose-2"), self.deal, "--profile", "goose-2", "init", "--dir", self.home("goose-2") / "deal")
        self.refused("one node's store is in the new format and the other's is not")

    def test_a_log_format_is_read_from_the_member_and_from_the_wal(self):
        store = self.home() / "deal"
        db = sqlite3.connect(store / "deal.db")
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("UPDATE cll_meta SET state = ?", (b'{"leaf":""}',))
        db.commit()  # still in the WAL while db is open
        self.assertGreater((store / "deal.db-wal").stat().st_size, 0)
        before = tree(store)
        self.assertTrue(goose_renew.new_format(store))
        self.assertEqual(tree(store), before)
        for state in (b'{"size":"1"}', b"[]"):
            db.execute("INSERT INTO cll_meta VALUES ('m', ?)", (state,))
            db.commit()
            with self.assertRaisesRegex(goose_renew.Refused, "logs in both formats"):
                goose_renew.new_format(store)
        db.close()
        (store / "deal.db").write_text("no database")
        with self.assertRaisesRegex(goose_renew.Refused, "cannot read"):
            goose_renew.new_format(store)

    def test_the_wallets_count_starts_at_the_new_stores(self):
        start = "2026-11-25T13:07:14Z"
        self.assertEqual(goose_renew.count_since(self.lab, start), start)
        self.renew()
        goose_renew.finish(self.lab)
        self.assertGreater(goose_renew.count_since(self.lab, start), start)

    def test_the_pull_request_names_a_failed_pass_and_what_was_done_to_the_stores(self):
        renew = {"mode": "renew", "status": "refused", "lines": ["goose-2: no checkpoint.seed"]}
        text = live_harvest.goose_lines({"goose": {"status": "failed", "reason": "why", "renew": renew}})
        self.assertIn("- Goose run: RED: why\n", text)
        self.assertIn("- Goose stores (renew): refused: goose-2: no checkpoint.seed\n", text)
        self.assertEqual(live_harvest.goose_lines({"goose": {"status": "ran", "renew": {"mode": "report", "status": "nothing", "lines": []}}}), "")
        self.assertEqual(live_harvest.goose_lines({}), "")

    def goose(self, *args, **env):
        python = self.tools / "goose" / "venv" / "bin" / "python"
        if not python.exists():
            python.parent.mkdir(parents=True)
            python.symlink_to(sys.executable)
        (self.lab / "ids.json").write_text("{}")
        return subprocess.run([str(ROOT / "lab" / "goose.sh"), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              env={**os.environ, "LAB_DIR": str(self.root), "LOOP_TOOLS": str(self.tools), **env})

    def test_goose_sh_takes_the_mode_from_the_repository_and_a_dry_run_only_reports(self):
        self.assertIn((ROOT / "lab" / "goose-renew.mode").read_text(), ("report\n", "renew\n"))
        (self.root / "mode").write_text("renew\n")
        before = tree(self.lab / "homes")
        r = self.goose("--dry-run", "renew", LOOP_GOOSE_RENEW_MODE=str(self.root / "mode"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("goose stores: report: would", r.stdout)
        self.assertEqual(tree(self.lab / "homes"), before)
        (self.root / "mode").write_text("yes\n")
        # As the daily run calls it, which holds the lock: another test's loop.sh on this machine would refuse it first.
        (self.root / "run").mkdir(exist_ok=True)
        (self.root / "run" / "LIVE_RUN").write_text("held")
        r = self.goose("renew", LOOP_GOOSE_RENEW_MODE=str(self.root / "mode"), GOOSE_IN_LIVE_DAILY="1")
        self.assertIn("neither report nor renew", r.stderr)

    def test_a_command_that_opens_the_homes_waits_for_no_one_who_holds_the_lab(self):
        (self.root / "run").mkdir()
        (self.root / "run" / "LIVE_RUN").write_text("held")
        for cmd in ("init", "commitments", "session", "renew"):
            r = self.goose(cmd)
            self.assertEqual(r.returncode, 2, cmd)
            self.assertIn("LIVE_RUN exists", r.stderr, cmd)


if __name__ == "__main__":
    unittest.main()
