"""steps/DRIVERS.md names, per sister repository, the setups that build from its main (loop#743); and
scripts/build_step_tools.sh, which builds them in CI, runs every setup and fails when any did."""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def from_setups():
    """{repository: {setup}} for the floating versions.lock rows each steps/*.setup.sh reads."""
    lock = {}
    for line in (ROOT / "versions.lock").read_text().splitlines():
        parts = line.split()
        if len(parts) == 3 and not line.startswith("#") and (parts[2] == "main"):
            lock[parts[0]] = parts[1]
    found = {}
    for path in (ROOT / "steps").glob("*.setup.sh"):
        code = "\n".join(l for l in path.read_text().splitlines() if not l.lstrip().startswith("#"))
        rows = re.findall(r"\bdep ([a-z][a-z0-9-]*)", code)
        for crates in re.findall(r'RUST_CRATES="([^"]*)"', code):
            rows += [spec.split(":")[0] for spec in crates.split()]
        for row in rows:
            if row in lock:
                found.setdefault(lock[row], set()).add(path.name[: -len(".setup.sh")])
    return found


def from_drivers():
    """{repository: {driver}} for the crates each steps/<step>.d/Cargo.toml depends on that its setup takes from a main."""
    lock = dict(l.split()[:2] for l in (ROOT / "versions.lock").read_text().splitlines() if l and not l.startswith("#"))
    found = {}
    for manifest in (ROOT / "steps").glob("*.d/Cargo.toml"):
        step = manifest.parent.name[: -len(".d")]
        setup = (ROOT / f"steps/{step}.setup.sh").read_text()
        # No tomllib: README's oldest Python is 3.10.
        section = manifest.read_text().split("\n[dependencies]\n")[1].split("\n[")[0]
        direct = re.findall(r"(?m)^([A-Za-z0-9_-]+) *=", section)
        for spec in re.search(r'RUST_CRATES="([^"]*)"', setup).group(1).split():
            row, crate, _ = spec.split(":")
            if crate in direct:
                found.setdefault(lock[row], set()).add(f"steps/{step}.d")
    return found


def listed():
    out = {}
    for line in (ROOT / "steps/DRIVERS.md").read_text().splitlines():
        cells = [c.strip() for c in line.split("|")]
        if len(cells) == 5 and "/" in cells[1] and not cells[1].startswith("Sister"):
            out[cells[1]] = (set(re.findall(r"`([^`]+)`", cells[2])), set(re.findall(r"`([^`]+)`", cells[3])))
    return out


class DriversListTest(unittest.TestCase):
    def test_the_list_names_every_setup_that_builds_from_a_sister_main(self):
        self.assertEqual({repo: row[0] for repo, row in listed().items()}, from_setups())

    def test_each_row_names_the_rust_drivers_that_depend_on_it_directly(self):
        self.assertEqual({repo: row[1] for repo, row in listed().items() if row[1]}, from_drivers())


class BuildStepToolsTest(unittest.TestCase):
    def run_with(self, setups):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / "scripts").mkdir()
        (root / "steps").mkdir()
        shutil.copy(ROOT / "scripts/build_step_tools.sh", root / "scripts")
        for name, body in setups.items():
            (root / "steps" / f"{name}.setup.sh").write_text(body)
        return subprocess.run(["bash", str(root / "scripts/build_step_tools.sh")], capture_output=True, text=True)

    def test_a_failing_setup_fails_the_build_and_the_ones_after_it_still_run(self):
        done = self.run_with({"a": "exit 1\n", "b": "echo built-b\n"})
        self.assertEqual(done.returncode, 1)
        self.assertIn("built-b", done.stdout)
        self.assertIn("failed: steps/a.setup.sh", done.stderr)

    def test_all_built_is_success(self):
        self.assertEqual(self.run_with({"a": "true\n"}).returncode, 0)


if __name__ == "__main__":
    unittest.main()
