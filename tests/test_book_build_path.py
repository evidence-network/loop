"""The book plugin and the deal plugin are built from the module directory evidencebook has them in (loop#657).

evidencebook#2131 moved capsulectl-book to report/go/ and capsulectl-deal to deal/go/. steps/12-join.setup.sh and
steps/goose.setup.sh choose the directory with module_dir (between their `module-dir:` markers); the real setups need
the network and node, so this runs the function each carries against checkouts laid out as evidencebook main, an older
commit, and neither, and checks that each setup builds from the directory it chose.
"""
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETUPS = {"12-join": ("report/go", "capsulectl-book"), "goose": ("deal/go", "capsulectl-deal")}


def module_dir_fn(name):
    text = (ROOT / "steps" / f"{name}.setup.sh").read_text()
    m = re.search(r"# module-dir:begin\n(.*?)# module-dir:end", text, re.S)
    assert m, f"{name}.setup.sh has no module-dir function"
    return m.group(1)


def run_module_dir(name, checkout, new, cmd):
    r = subprocess.run(["bash", "-c", module_dir_fn(name) + 'module_dir "$@"', "x", str(checkout), new, cmd],
                       capture_output=True, text=True)
    return r.returncode, r.stdout.strip()


class ModuleDirTest(unittest.TestCase):
    def layout(self, *dirs):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-rf", str(tmp)]))
        for d in dirs:
            (tmp / d).mkdir(parents=True)
        return tmp

    def test_new_layout_is_built_from_the_new_directory(self):
        for name, (new, cmd) in SETUPS.items():
            with self.subTest(name):
                co = self.layout(f"{new}/cmd/{cmd}", f"capsulectl/cmd/{cmd}")
                self.assertEqual(run_module_dir(name, co, new, cmd), (0, new))

    def test_old_layout_still_builds_from_capsulectl(self):
        for name, (new, cmd) in SETUPS.items():
            with self.subTest(name):
                co = self.layout(f"capsulectl/cmd/{cmd}")
                self.assertEqual(run_module_dir(name, co, new, cmd), (0, "capsulectl"))

    def test_neither_layout_fails(self):
        for name, (new, cmd) in SETUPS.items():
            with self.subTest(name):
                co = self.layout("capsulectl/cmd/other", f"{new}/cmd/other")
                self.assertEqual(run_module_dir(name, co, new, cmd)[0], 1)


class SetupUsesChosenDirTest(unittest.TestCase):
    def test_no_setup_builds_from_the_hard_coded_old_directory(self):
        for name in SETUPS:
            text = (ROOT / "steps" / f"{name}.setup.sh").read_text()
            code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
            self.assertNotRegex(code, r'cd "[^"]*/capsulectl"', name)
            self.assertNotRegex(code, r'src/capsulectl/go\.(mod|sum)', name)
            self.assertIn("module_dir", code, name)

    def test_12_join_builds_both_binaries_from_the_chosen_directory(self):
        code = (ROOT / "steps" / "12-join.setup.sh").read_text()
        self.assertIn('cd "$src/repo/$mod_dir"', code)
        self.assertIn("./cmd/capsulectl-book", code)
        self.assertIn('-o "$bin/capsulectl-book" ./cmd/capsulectl-book', code)
        self.assertIn('-o "$bin/capsulectl" "$CORE/cmd/capsulectl"', code)
        self.assertIn('-modfile="$src/go.mod"', code)

    def test_goose_builds_the_deal_plugin_from_the_chosen_directory(self):
        code = (ROOT / "steps" / "goose.setup.sh").read_text()
        self.assertIn('cd "$MOD" && GOFLAGS=-mod=mod go_asg go build -modfile="$MODFILE"', code)
        self.assertIn('-o "$DEST/bin/capsulectl-deal" ./cmd/capsulectl-deal', code)


if __name__ == "__main__":
    unittest.main()
