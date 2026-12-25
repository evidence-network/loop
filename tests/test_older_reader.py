"""The fixed reader of answers under the older interop versions: which answers it gets, what the finding says, how it is installed.

Run: python3 -m unittest discover -s tests -p test_older_reader.py -v
"""
import hashlib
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
        older_reader.used.clear()
        self.addCleanup(older_reader.used.clear)


class Choose(ReaderCase):
    def install(self):
        (self.tools / "reader").mkdir()
        for t in ("capsulectl", "capsulectl-book"):
            (self.tools / "reader" / t).write_text("x")

    def test_older_versions_and_none_go_to_the_fixed_reader(self):
        self.install()
        for profile in ("evidence-interop/0", "evidence-interop/1", None):
            tool, plugins = older_reader.choose("/run/bin/capsulectl", profile)
            self.assertEqual((tool, plugins), (self.tools / "reader/capsulectl", str(self.tools / "reader")), profile)

    def test_every_other_version_stays_with_the_runs_own_tools(self):
        for profile in ("evidence-interop/3", "evidence-interop/2", "", 7, ["evidence-interop/0"]):
            self.assertEqual(older_reader.choose("/run/bin/capsulectl", profile), (Path("/run/bin/capsulectl"), "/run/bin"), profile)
        self.assertEqual(older_reader.sentence(), "")

    def test_a_missing_reader_stops_and_names_its_setup(self):
        with self.assertRaisesRegex(SystemExit, "steps/older-reader.setup.sh"):
            older_reader.choose("/run/bin/capsulectl", None)

    def test_the_sentence_names_the_versions_and_the_release_once(self):
        self.install()
        for profile in ("evidence-interop/1", None, "evidence-interop/1"):
            older_reader.choose("/run/bin/capsulectl", profile)
        self.assertEqual(older_reader.sentence(), " Answers under evidence-interop/0 and evidence-interop/1 were checked by the fixed older "
                         "reader ({} {}), not by the run's own capsulectl.".format(*finding.need("older-reader")))
        self.assertEqual(older_reader.sentence(), "", "a second finding in the same process starts again")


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

    def test_the_kept_list_has_one_of_each_tool_for_each_platform(self):
        for suffix in ("darwin-arm64", "linux-amd64", "linux-arm64"):
            self.assertEqual(sorted(gor.wanted(suffix)), ["capsulectl", "capsulectl-book"])
        with self.assertRaisesRegex(ValueError, "lists 0"):
            gor.wanted("plan9-mips")


if __name__ == "__main__":
    unittest.main()
