"""steps/rust_main_deps.py check: a --require crate is held to the driver's own dependency edge (loop#587)."""
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "steps"))
import rust_main_deps  # noqa: E402

CRATE = "checkpointed-local-log"


class CheckDirectEdge(unittest.TestCase):
    def run_check(self, direct, transitive):
        """check() over a graph where the driver depends on `direct` copies and another crate on `transitive` ones."""
        with tempfile.TemporaryDirectory() as d:
            checkout, out = Path(d) / "cll", Path(d) / "deps.json"
            checkout.mkdir()
            copies = {
                "checkout": {"id": "cll-main", "name": CRATE, "version": "0.7.0", "source": None,
                             "manifest_path": str(checkout / "Cargo.toml")},
                "registry": {"id": "cll-release", "name": CRATE, "version": "0.6.3", "source": "registry+x",
                             "manifest_path": "/registry/cll/Cargo.toml"},
            }
            # The edge's name is the library's (`cll`), so only the package id ties it to the crate.
            edges = lambda kinds: [{"name": "cll", "pkg": copies[k]["id"]} for k in kinds]
            meta = {
                "packages": [copies[k] for k in sorted(set(direct) | set(transitive))],
                "resolve": {"root": "driver", "nodes": [{"id": "driver", "deps": edges(direct)},
                                                        {"id": "other", "deps": edges(transitive)}]},
            }
            done = subprocess.CompletedProcess([], 0, json.dumps(meta), "")
            err = io.StringIO()
            with mock.patch.object(rust_main_deps.subprocess, "run", return_value=done), contextlib.redirect_stderr(err):
                code = rust_main_deps.check(d, {CRATE: str(checkout)}, [CRATE], str(out))
            return code, err.getvalue(), json.loads(out.read_text())

    def test_a_release_another_crate_keeps_is_recorded_not_refused(self):
        code, err, built = self.run_check(["checkout"], ["registry"])
        self.assertEqual(code, 0, err)
        self.assertEqual(sorted(b["source"] for b in built[CRATE]), ["checkout", "registry"])

    def test_the_drivers_own_edge_on_a_release_is_refused(self):
        code, err, _ = self.run_check(["registry"], ["checkout"])
        self.assertEqual(code, 1)
        self.assertIn("did not resolve to its main checkout", err)

    def test_one_release_edge_beside_a_checkout_edge_is_refused(self):
        code, err, _ = self.run_check(["checkout", "registry"], [])
        self.assertEqual(code, 1)
        self.assertIn("did not resolve to its main checkout", err)

    def test_a_required_crate_the_driver_does_not_depend_on_is_refused(self):
        code, err, _ = self.run_check([], ["checkout"])
        self.assertEqual(code, 1)
        self.assertIn("is not a direct dependency", err)


if __name__ == "__main__":
    unittest.main()
