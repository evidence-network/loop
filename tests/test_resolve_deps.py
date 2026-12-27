"""scripts/resolve_deps.py and the run's dependency snapshot: floating versions.lock rows resolved once, never from a stale pin.

Run: python3 -m unittest discover -s tests -p test_resolve_deps.py -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402
import resolve_deps  # noqa: E402

PIN = "b" * 40


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args],
                          check=True, capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.strip()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        self.base = self.dir / "remote"
        self.old = os.environ.get(resolve_deps.BASE_ENV)
        os.environ[resolve_deps.BASE_ENV] = str(self.base)
        self.addCleanup(self.restore)

    def restore(self):
        if self.old is None:
            os.environ.pop(resolve_deps.BASE_ENV, None)
        else:
            os.environ[resolve_deps.BASE_ENV] = self.old

    def repo(self, name, *branches):
        """A repository <base>/<name> with a commit on each branch; {branch: sha}."""
        path = self.base / name
        path.mkdir(parents=True)
        git(path, "init", "-q", "-b", "main")
        out = {}
        for b in branches:
            git(path, "checkout", "-q", "-B", b)
            (path / "f").write_text(b + "\n")
            git(path, "add", "f")
            git(path, "commit", "-q", "-m", b)
            out[b] = git(path, "rev-parse", "HEAD")
        return out

    def advance(self, name, branch="main"):
        path = self.base / name
        git(path, "checkout", "-q", branch)
        (path / "f").write_text(os.urandom(4).hex())
        git(path, "commit", "-qam", "more")
        return git(path, "rev-parse", "HEAD")

    def lock(self, *rows):
        p = self.dir / "versions.lock"
        p.write_text("# c\n" + "".join(r + "\n" for r in rows))
        return p


class ResolveTest(Base):
    def test_a_floating_row_resolves_to_the_current_main_and_a_fixed_row_is_copied(self):
        shas = self.repo("action-state-group/a", "main")
        doc = resolve_deps.resolve(self.lock("a action-state-group/a main", f"p o/p {PIN}", "t o/t v1.2.3"))
        self.assertEqual([(d["name"], d["sha"], d["branch"]) for d in doc["dependencies"]],
                         [("a", shas["main"], "main"), ("p", PIN, None), ("t", "v1.2.3", None)])

    def test_rows_naming_one_repository_get_one_commit_even_when_main_moves_between_lookups(self):
        shas = self.repo("action-state-group/a", "main")
        calls = []

        def lookup(repo, ref, base):  # main advances after the first lookup: a second one would see a new commit
            calls.append(repo)
            sha = resolve_deps.ls_remote_branch(repo, ref, base)
            self.advance("action-state-group/a")
            return sha
        doc = resolve_deps.resolve(self.lock("a action-state-group/a main", "b action-state-group/a main"), lookup=lookup)
        self.assertEqual(calls, ["action-state-group/a"])
        self.assertEqual({d["sha"] for d in doc["dependencies"]}, {shas["main"]})

    def test_a_branch_glob_takes_the_newest_dated_branch(self):
        shas = self.repo("ethanyzhang/m", "main", "lab/asg-2026-11-09", "lab/asg-2026-11-28", "lab/asg-2026-11-10",
                         "lab/asg-draft", "lab/other-2026-12-01")
        doc = resolve_deps.resolve(self.lock("m ethanyzhang/m lab/asg-*"))
        self.assertEqual((doc["dependencies"][0]["sha"], doc["dependencies"][0]["branch"]),
                         (shas["lab/asg-2026-11-28"], "lab/asg-2026-11-28"))

    def test_a_missing_main_a_missing_dated_branch_and_an_unreachable_repository_fail_naming_it(self):
        self.repo("action-state-group/nomain", "other")
        self.repo("ethanyzhang/nolab", "main")
        for row, want in (("x action-state-group/gone main", "action-state-group/gone"),
                          ("x ethanyzhang/nolab lab/asg-*", "ethanyzhang/nolab"),
                          ("x action-state-group/nomain main", "action-state-group/nomain")):
            with self.subTest(row=row), self.assertRaises(resolve_deps.ResolveError) as cm:
                resolve_deps.resolve(self.lock(row))
            self.assertIn(want, str(cm.exception))

    def test_a_failure_writes_nothing_even_with_an_old_snapshot_there(self):
        self.repo("action-state-group/a", "main")
        out = self.dir / "run" / "deps.json"
        resolve_deps.write_atomic(out, resolve_deps.resolve(self.lock("a action-state-group/a main")))
        before = out.read_text()
        lock = self.lock("a action-state-group/a main", "b action-state-group/gone main")
        self.assertEqual(resolve_deps.main(["resolve_deps.py", "--lock", str(lock), "--out", str(out)]), 1)
        self.assertEqual(out.read_text(), before)
        self.assertEqual([p.name for p in out.parent.iterdir()], ["deps.json"])

    def test_main_prints_the_path_and_each_resolved_row(self):
        shas = self.repo("action-state-group/a", "main")
        out = self.dir / "deps.json"
        r = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/resolve_deps.py"), "--lock",
                            str(self.lock("a action-state-group/a main")), "--out", str(out)],
                           capture_output=True, text=True, env=os.environ, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), str(out))
        self.assertIn(shas["main"], r.stderr)

    def test_the_capsule_viewer_row_resolves_to_its_own_main_and_is_recorded(self):
        """loop#562: the snapshot (deps.json, which RUN.json copies) holds the viewer commit step 11 builds its page with."""
        lock = self.lock("capsule-viewer action-state-group/capsule-viewer main", "reporter evidence-network/loop " + "a" * 40)
        seen = []

        def lookup(repo, ref, base):
            seen.append((repo, ref))
            return "main", "b" * 40
        doc = resolve_deps.resolve(lock, lookup=lookup)
        self.assertEqual(seen, [("action-state-group/capsule-viewer", "main")])
        row = next(d for d in doc["dependencies"] if d["name"] == "capsule-viewer")
        self.assertEqual((row["repository"], row["ref"], row["sha"]), ("action-state-group/capsule-viewer", "main", "b" * 40))

    def test_the_committed_lock_resolves_every_floating_row_in_a_test_snapshot(self):
        import test_deps
        snap = test_deps.snapshot(ROOT / "versions.lock")
        floating = [d for d in snap["dependencies"] if d["branch"]]
        self.assertTrue(floating)
        out = self.dir / "deps.json"
        resolve_deps.write_atomic(out, snap)
        self.assertEqual(len(resolve_deps.load(out)), len(snap["dependencies"]))


class LoadTest(Base):
    def doc(self, **over):
        d = {"name": "a", "repository": "o/a", "ref": "main", "sha": "c" * 40, "branch": "main"}
        d.update(over)
        return {"schema": 1, "dependencies": [d]}

    def load(self, doc):
        p = self.dir / "d.json"
        p.write_text(json.dumps(doc))
        return resolve_deps.load(p)

    def test_a_good_snapshot_loads(self):
        self.assertEqual(self.load(self.doc()), {"a": ("o/a", "main", "c" * 40)})

    def test_malformed_snapshots_are_refused(self):
        for what, doc in {"schema": {"schema": 2, "dependencies": []},
                          "floating sha is a branch": self.doc(sha="main"),
                          "floating sha is short": self.doc(sha="c" * 12),
                          "fixed sha differs from its ref": self.doc(ref="v1.0.0", sha="v2.0.0", branch=None),
                          "extra key": self.doc(extra=1)}.items():
            with self.subTest(what), self.assertRaises(ValueError):
                self.load(doc)
        with self.assertRaises(ValueError):
            self.load({"schema": 1, "dependencies": [self.doc()["dependencies"][0]] * 2})


class FindingReadsTheSnapshotTest(Base):
    def setUp(self):
        super().setUp()
        self.lockfile = self.dir / "versions.lock"
        self.lockfile.write_text("a action-state-group/a main\nf o/f " + PIN + "\n")
        self.deps = self.dir / "deps.json"
        resolve_deps.write_atomic(self.deps, {"schema": 1, "dependencies": [
            {"name": "a", "repository": "action-state-group/a", "ref": "main", "sha": "c" * 40, "branch": "main"},
            {"name": "f", "repository": "o/f", "ref": PIN, "sha": PIN, "branch": None}]})
        self.old_deps = os.environ.pop(finding.DEPS_ENV, None)
        self.addCleanup(lambda: os.environ.__setitem__(finding.DEPS_ENV, self.old_deps) if self.old_deps else None)

    def test_a_floating_row_with_no_snapshot_is_an_error_naming_it_never_the_literal_main(self):
        with self.assertRaises(finding.Unresolved) as cm:
            finding.need("a", self.lockfile)
        self.assertIn("a (action-state-group/a)", str(cm.exception))
        self.assertEqual(finding.need("f", self.lockfile), ("o/f", PIN))  # a fixed row never needs one

    def test_with_a_snapshot_a_floating_row_is_its_commit(self):
        self.assertEqual(finding.need("a", self.lockfile, deps=self.deps), ("action-state-group/a", "c" * 40))

    def test_the_pin_command_prints_the_commit_or_fails(self):
        env = {**os.environ, "LOOP_DEPS": str(self.deps)}
        # the repository's own lock: any floating row resolves to the snapshot's commit only if the snapshot lists it
        r = subprocess.run([sys.executable, "-B", str(ROOT / "steps/finding.py"), "pin", "no-such-row"], env=env,
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1)
        env.pop("LOOP_DEPS")
        r = subprocess.run([sys.executable, "-B", str(ROOT / "steps/finding.py"), "pin", "capsulectl"], env=env,
                           capture_output=True, text=True, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 1)
        self.assertIn("capsulectl", r.stderr)

    def test_a_finding_is_checked_against_the_snapshot_kept_with_its_findings_not_the_current_one(self):
        findings = self.dir / "findings"
        step = findings / "01-seal"
        step.mkdir(parents=True)
        pinned = {"a": {"repository": "action-state-group/a", "ref": "c" * 40}}
        self.assertEqual(finding.check_pinned(step, pinned, self.lockfile), [])  # no deps.json: a legacy directory, a valid ref is enough
        (findings / finding.DEPS_FILE).write_text(self.deps.read_text())
        self.assertEqual(finding.check_pinned(step, pinned, self.lockfile), [])
        # yesterday's finding stays valid after main moved: today's snapshot is a different one
        newer = json.loads(self.deps.read_text())
        newer["dependencies"][0]["sha"] = "d" * 40
        other = self.dir / "other.json"
        other.write_text(json.dumps(newer))
        os.environ[finding.DEPS_ENV] = str(other)
        try:
            self.assertEqual(finding.check_pinned(step, pinned, self.lockfile), [])
        finally:
            os.environ.pop(finding.DEPS_ENV)
        bad = {"a": {"repository": "action-state-group/a", "ref": "e" * 40}}
        self.assertIn("not the commit the run's deps.json resolved", finding.check_pinned(step, bad, self.lockfile)[0])

    def test_a_record_from_before_a_repository_rename_still_checks(self):
        lock = self.dir / "renamed.lock"
        lock.write_text("a action-state-group/actionstate main\n")
        step = self.dir / "renamed" / "01-seal"
        step.mkdir(parents=True)
        for repo, errors in (("action-state-group/evidencebook", 0), ("action-state-group/actionstate", 0), ("action-state-group/other", 1), ([], 1), (None, 1)):
            pinned = {"a": {"repository": repo, "ref": "c" * 40}}
            self.assertEqual(len(finding.check_pinned(step, pinned, lock)), errors, repo)


if __name__ == "__main__":
    unittest.main()
