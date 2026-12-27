"""A test module that skips where a step tool is missing is run somewhere with the tools (loop#760): loop.yml's list,
which scripts/check.sh reads and runs before a push, or a pull-request check's own list."""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CHECK = ROOT / "scripts" / "check.sh"
WORKFLOWS = ROOT / ".github" / "workflows"


def listed(workflow):
    """The test modules `workflow` names on a line that runs them."""
    lines = (WORKFLOWS / workflow).read_text().splitlines()
    return {m for line in lines if re.search(r"run: python3 .*(unittest_parallel\.py modules|-m unittest) ", line)
            for m in re.findall(r"tests\.(test_\w+)", line)}


class ToolTestsRunTest(unittest.TestCase):
    def test_every_module_that_needs_a_tool_is_run_with_it(self):
        needs = {p.stem for p in (ROOT / "tests").glob("test_*.py")
                 if re.search(r"LOOP_REQUIRE_TOOLS|GOOSE_TOOLS", p.read_text()) and p.stem != Path(__file__).stem}
        run = listed("loop.yml") | listed("commitments.yml") | listed("redteam.yml")
        self.assertEqual(sorted(needs - run), [])

    def test_the_default_local_check_runs_loop_ymls_list_with_the_tools(self):
        check = CHECK.read_text()
        default = check[:check.index("\n# loop.yml's loop job, as the nightly run does it")]
        self.assertIn(".github/workflows/loop.yml)", default)
        self.assertRegex(default, r"LOOP_REQUIRE_TOOLS=1 python3 -B scripts/unittest_parallel\.py modules \$tool_tests")

    def test_the_affected_modules_of_the_list_are_picked(self):
        block = re.search(r"# \(check-tool-tests: begin\)\n(.*?)# \(check-tool-tests: end\)", CHECK.read_text(), re.S)[1]

        def picked(selected):
            script = f'set -euo pipefail; modules="tests.test_a tests.test_b"; selected="{selected}"\n{block}echo $tool_tests'
            return subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True).stdout.split()

        self.assertEqual(picked("ALL"), ["tests.test_a", "tests.test_b"])
        self.assertEqual(picked("test_b\ntest_c"), ["tests.test_b"])
        self.assertEqual(picked(""), [])


if __name__ == "__main__":
    unittest.main()
