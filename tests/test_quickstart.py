"""The generated quickstart (actionstate#1720): the page follows loop.sh and the kept output, and --compare reds on a
run that prints something else."""
import io
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "steps"), str(ROOT / "scripts")]
import older_reader  # noqa: E402
import quickstart  # noqa: E402

SAMPLE = (ROOT / quickstart.SAMPLE).read_text()


class Quickstart(unittest.TestCase):
    def test_the_page_is_what_loop_sh_and_the_kept_output_give(self):
        self.assertEqual(quickstart.main(["--check"]), 0)

    def test_the_kept_output_is_normalised_and_ends_done(self):
        self.assertEqual(quickstart.normalise(SAMPLE), SAMPLE)
        self.assertTrue(SAMPLE.rstrip("\n").split("\n")[-1].startswith("DONE: "))
        for word in ("/Users/", "/home/", "/var/", "still working"):
            self.assertNotIn(word, SAMPLE)

    def test_paths_keys_times_and_timed_lines_are_the_same_between_runs(self):
        def run(home, key, waits):
            return "".join([f"joined as {key}.\n", *[f"  still working ({20 * i} seconds so far)...\n" for i in waits],
                            f"see /{home}/x/findings/goose/2026-12-23-rehearsal/status.html\n"])
        first = quickstart.normalise(run("Users/a", "0123456789ab", []))
        self.assertEqual(quickstart.normalise("12-join.setup: capsulectl already in /home/x\n" + run("Users/a", "0123456789ab", [])), first)
        for waits in ([1], [1, 2, 3]):
            self.assertEqual(quickstart.normalise(run("home/b", "fedcba987654", waits)), first)
        self.assertEqual(first, "joined as <hex>.\nsee <findings>/goose/<date>-rehearsal/status.html\n")

    def test_a_shortened_key_of_only_digits_or_only_letters_is_replaced_too(self):
        for key in ("123456789012", "abcdefabcdef"):
            self.assertEqual(quickstart.normalise(f"(key starting {key})\n"), "(key starting <hex>)\n")

    def test_the_older_readers_sentence_is_left_out_and_nothing_else_of_its_line(self):
        for versions in (["evidence-interop/0"], ["evidence-interop/0", "evidence-interop/1"]):
            said = older_reader.sentence(versions)
            self.assertTrue(said)
            self.assertEqual(quickstart.normalise(f"  the deal.{said} More.\n"), "  the deal. More.\n")
        said = older_reader.sentence(["evidence-interop/0"])
        for other in (said.replace("interop/0", "interop/3"), said.replace("v0.45.0", "v0.45.0; signature verification failed"),
                      said.replace(": the", ", unchecked: the")):
            self.assertNotEqual(other, said)
            self.assertIn(other, quickstart.normalise(f"  the deal.{other}\n"))

    def compare(self, text):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "run.log"
            log.write_text(text)
            with redirect_stdout(io.StringIO()):
                return quickstart.main(["--compare", str(log)])

    def test_compare_reds_on_an_added_removed_or_reordered_line(self):
        lines = SAMPLE.split("\n")
        self.assertEqual(self.compare(SAMPLE), 0)
        self.assertEqual(self.compare("\n".join(lines[:1] + ["a new line"] + lines[1:])), 1)
        self.assertEqual(self.compare("\n".join(lines[1:])), 1)
        self.assertEqual(self.compare("\n".join([lines[1], lines[0], *lines[2:]])), 1)


if __name__ == "__main__":
    unittest.main()
