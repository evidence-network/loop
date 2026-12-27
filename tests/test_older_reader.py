"""The fixed reader of answers under the older interop versions: which answers it gets, what the finding says, how it is installed.

Run: python3 -m unittest discover -s tests -p test_older_reader.py -v
"""
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "steps"), str(ROOT / "scripts")]
import finding  # noqa: E402
import get_older_reader as gor  # noqa: E402
import older_reader  # noqa: E402


class ReaderCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tools = Path(tmp.name)
        env = mock.patch.dict(os.environ, {"LOOP_TOOLS": str(self.tools)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("CAPSULECTL_PLUGIN_ROOTS", None)
        for marks in (older_reader.used, older_reader.seen):
            marks.clear()
            self.addCleanup(marks.clear)


class Choose(ReaderCase):
    def setUp(self):
        super().setUp()
        self.reader, self.run_tools = self.tools / "reader", self.tools / "bin"
        for d in (self.reader, self.run_tools):
            d.mkdir()
            for t in ("capsulectl", "capsulectl-book"):
                (d / t).write_text(t)
                (d / t).chmod(0o755)
        listed = self.tools / "digests"
        listed.write_text("".join(f"{hashlib.sha256(t.encode()).hexdigest()}  {t}-v0.0.1-linux-amd64\n" for t in ("capsulectl", "capsulectl-book")))
        for patch in (mock.patch.object(older_reader, "DIGESTS", listed),
                      mock.patch.object(older_reader.grt, "platform_suffix", lambda: "linux-amd64")):
            patch.start()
            self.addCleanup(patch.stop)

    def choose(self, profile):
        return older_reader.choose(self.run_tools / "capsulectl", profile)

    def test_older_versions_and_none_go_to_the_fixed_reader(self):
        for profile in ("evidence-interop/0", "evidence-interop/1", None):
            r = self.choose(profile)
            self.assertEqual((r.core, r.plugins, r.profile), (self.reader / "capsulectl", str(self.reader), profile or "evidence-interop/0"))

    def test_every_other_version_stays_with_the_runs_own_tools(self):
        for profile in ("evidence-interop/3", "evidence-interop/2", "", 7, ["evidence-interop/0"]):
            r = self.choose(profile)
            self.assertEqual(r, (self.run_tools / "capsulectl", str(self.run_tools), ""), profile)
            r.checks()
        self.assertEqual(older_reader.sentence(), "")

    def test_a_reader_that_is_absent_or_not_the_listed_bytes_stops_and_names_its_setup(self):
        for t in ("capsulectl", "capsulectl-book"):
            self.choose(None)
            (self.reader / t).write_text(t.upper())  # the same length: the bytes are read again after a change
            with self.assertRaisesRegex(older_reader.Missing, f"{t}, which .* run steps/older-reader.setup.sh"):
                self.choose(None)
            (self.reader / t).write_text(t)
            self.choose(None)
            was = (self.reader / t).stat()
            (self.reader / t).write_text(t.upper())
            os.utime(self.reader / t, ns=(was.st_atime_ns, was.st_mtime_ns))
            with self.assertRaises(older_reader.Missing):
                self.choose(None)
            (self.reader / t).write_text(t)
            (self.reader / t).chmod(0o644)
            with self.assertRaises(older_reader.Missing):
                self.choose(None)
            (self.reader / t).unlink()
            with self.assertRaisesRegex(older_reader.Missing, "run steps/older-reader.setup.sh"):
                self.choose(None)
            self.choose("evidence-interop/3")  # needs only the run's own tools
            (self.reader / t).write_text(t)
            (self.reader / t).chmod(0o755)
        with mock.patch.object(older_reader.grt, "platform_suffix", lambda: None), \
                self.assertRaisesRegex(older_reader.Missing, "no released capsulectl for this platform"):
            self.choose(None)
        (self.run_tools / "capsulectl-book").unlink()
        self.choose(None)  # needs only the fixed pair
        with self.assertRaisesRegex(older_reader.Missing, "run steps/12-join.setup.sh"):
            self.choose("evidence-interop/3")

    def test_the_sentence_names_the_versions_it_checked_answers_under_and_the_release(self):
        for node in ("lab-2", "lab-1"):
            self.choose("evidence-interop/1").checks(node)
        self.assertIn(", from lab-1 and lab-2:", older_reader.sentence())
        self.choose("evidence-interop/1")
        self.assertEqual(older_reader.sentence(), "", "chosen, but it read no answer")
        for profile in ("evidence-interop/1", None, "evidence-interop/1"):
            self.choose(profile).checks()
        want = " Reader of the answers under {}: the fixed older one ({} {}), not the run's own capsulectl."
        self.assertEqual(older_reader.sentence(), want.format("evidence-interop/0 and evidence-interop/1", *finding.need("older-reader")))
        for versions in ("evidence-interop/1", "evidence-interop/0 and evidence-interop/1"):
            for nodes, who, verb, whose in ((None, "A node here", "answers", "Its"), ({"lab-1"}, "lab-1", "answers", "Its"),
                                            ({"lab-2", "lab-1"}, "lab-1 and lab-2", "answer", "Their"),
                                            ({"a", "b", "c"}, "a, b and c", "answer", "Their"),
                                            ({"lab-1", None}, "A node here", "answers", "Its")):  # one unknown: none named
                said = older_reader.sentence(set(versions.split(" and ")), nodes)
                self.assertEqual(finding.plain("x." + said),  # the run's line (loop#765)
                                 f"x. {who} still {verb} in an older format. {whose} answers were checked with the reader "
                                 "kept for that format, not this run's own.")
        self.choose("evidence-interop/3").checks()
        self.assertEqual(older_reader.sentence(), "", "the next finding in the same process starts again")
        self.assertEqual(older_reader.seen, {"evidence-interop/0", "evidence-interop/1"})
        self.assertEqual(older_reader.sentence({"evidence-interop/1"}), want.format("evidence-interop/1", *finding.need("older-reader")))


class Step12(ReaderCase):
    def test_each_answer_gets_the_reader_of_its_own_request(self):
        loader = importlib.machinery.SourceFileLoader("step12", str(ROOT / "steps/12-join"))
        step = importlib.util.module_from_spec(importlib.util.spec_from_loader("step12", loader))
        loader.exec_module(step)
        node = self.tools / "node"
        rows = [("probe/checkpoints", "checkpoints", "k"), ("probe/history_card", "history_card", "k"), ("probe/cards/b", "history_card of b", "k")]
        said = {"checkpoints": ("evidence-interop/3", "evidence-interop/3"), "history_card": (None, None), "b": ("evidence-interop/0", "evidence-interop/3")}
        for base, _, _ in rows:
            for kind, profile in zip(("request", "answer"), said[Path(base).name]):
                f = node / f"{base}.{kind}.json"
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_text(json.dumps({"profile": profile} if profile else {}))
        got = []
        with mock.patch.object(step, "asked_of", lambda *a: rows), \
                mock.patch.object(older_reader, "choose", lambda tool, p: older_reader.Reader(tool, "", "" if p == "evidence-interop/3" else "older")), \
                mock.patch.object(step, "verify_rows", lambda n, adv, reader, asked, home: got.append((reader.profile, [r[0] for r in asked])) or []):
            errs = step.verify_answers(node, {}, "/run/capsulectl", self.tools / "work")
        self.assertEqual(got, [("", ["probe/checkpoints"]), ("older", ["probe/history_card", "probe/cards/b"])])
        self.assertEqual(errs, ["the history_card of b answer names profile 'evidence-interop/3', not its request's 'evidence-interop/0'"])


class Install(ReaderCase):
    def setUp(self):
        super().setUp()
        self.files = {t: f"{t} body".encode() for t in ("capsulectl", "capsulectl-book")}
        self.digests = self.tools / "digests"
        self.digests.write_text("".join(f"{hashlib.sha256(b).hexdigest()}  {t}-v0.0.1-linux-amd64\n" for t, b in self.files.items()))
        self.asked = []

    def fetch(self, url, timeout=0):
        self.asked.append(url)
        return self.files["capsulectl-book" if "/capsulectl-book-" in url else "capsulectl"]

    def run_install(self, fetch=None):
        return gor.install(self.tools / "reader", fetch=fetch or self.fetch, suffix="linux-amd64", digests=self.digests, wait=0)

    def test_installs_from_the_pinned_release_and_then_asks_for_nothing(self):
        self.assertEqual(self.run_install(), ["capsulectl", "capsulectl-book"])
        repo, tag = finding.need("older-reader")
        for url in self.asked:
            self.assertTrue(url.startswith(f"https://github.com/{repo}/releases/download/{tag}/"), url)
        for t, body in self.files.items():
            f = self.tools / "reader" / t
            self.assertEqual((f.read_bytes(), f.stat().st_mode & 0o777), (body, 0o755))
        self.asked.clear()
        self.assertEqual(self.run_install(), [])
        self.assertEqual(self.asked, [])

    def test_a_replaced_file_is_fetched_again(self):
        self.run_install()
        (self.tools / "reader/capsulectl").write_text("another build")
        self.assertEqual(self.run_install(), ["capsulectl"])

    def test_another_digest_installs_nothing(self):
        self.files["capsulectl-book"] = b"changed on the release page"
        with self.assertRaisesRegex(ValueError, "not the listed .*: nothing installed"):
            self.run_install()
        self.assertFalse((self.tools / "reader").exists())

    def test_a_download_is_tried_three_times(self):
        def down(url, timeout=0):
            self.asked.append(url)
            raise OSError("no route")
        with self.assertRaisesRegex(ValueError, "cannot download .*no route"):
            self.run_install(down)
        self.assertEqual(len(self.asked), 3)

    def test_check_wants_both_files_executable_with_their_digests(self):
        check = lambda: gor.main(["x", "--check"])
        with mock.patch.object(gor, "DIGESTS", self.digests), mock.patch.object(gor.grt, "platform_suffix", lambda: "linux-amd64"):
            self.assertEqual(check(), 1)
            self.run_install()
            self.assertEqual(check(), 0)
            (self.tools / "reader/capsulectl").chmod(0o644)
            self.assertEqual(check(), 1)
            (self.tools / "reader/capsulectl").chmod(0o755)
            (self.tools / "reader/capsulectl-book").write_text("another build")
            self.assertEqual(check(), 1)
        with mock.patch.object(gor.grt, "platform_suffix", lambda: None):  # nothing to install there, and nothing to stop for
            self.assertEqual((check(), gor.main(["x"])), (0, 0))

    def test_the_kept_list_has_one_of_each_tool_for_each_platform(self):
        for suffix in ("darwin-arm64", "linux-amd64", "linux-arm64"):
            self.assertEqual(sorted(older_reader.wanted(suffix)), ["capsulectl", "capsulectl-book"])
        with self.assertRaisesRegex(ValueError, "lists 0"):
            older_reader.wanted("plan9-mips")


if __name__ == "__main__":
    unittest.main()
