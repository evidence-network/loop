"""steps/rust_main_deps.py: check holds a --require crate to the driver's own dependency edge (loop#587); prepare takes a
checkout out of the patch when a crate that uses it builds on another copy of a crate the checkout builds on."""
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


AAC = "agent-action-capsule"


def graph(tmp, aac_source, aac_log, store_log):
    """driver -> evidencebook (checkout) -> store (release) -> AAC and a log; AAC -> a log. A log is "0.16.0", the checkout, or a release."""
    def pkg(name, version, checkout):
        where = f"{tmp}/{name}" if checkout else f"/registry/{name}-{version}"
        return {"id": f"{name} {version} {checkout}", "name": name, "version": version, "source": None if checkout else "registry+x",
                "manifest_path": f"{where}/Cargo.toml"}
    log = lambda version: pkg(CRATE, version, version == "0.16.0")
    book, store, driver = pkg("evidencebook", "0.0.27", True), pkg("capsule-evidence-store", "0.0.7", False), pkg("driver", "0.0.0", True)
    aac = pkg(AAC, "0.23.0", aac_source == "checkout")
    edges = {driver["id"]: [book, log("0.16.0")], book["id"]: [store], store["id"]: [aac, log(store_log)], aac["id"]: [log(aac_log)],
             log("0.16.0")["id"]: [], log(store_log)["id"]: []}
    pkgs = {p["id"]: p for p in [driver, book, store, aac, log("0.16.0"), log(aac_log), log(store_log)]}
    return {"packages": list(pkgs.values()),
            "resolve": {"root": driver["id"], "nodes": [{"id": k, "deps": [{"name": "x", "pkg": d["id"]} for d in v]} for k, v in edges.items()]}}


class PrepareKeepsOneLog(unittest.TestCase):
    def prepare(self, *graphs):
        """prepare() of a driver on evidencebook and the log, with cargo answering `graphs` in turn; (patched crates, lock, stderr)."""
        with tempfile.TemporaryDirectory() as d:
            d = str(Path(d).resolve())
            crates = {n: f"{d}/{n}" for n in ("evidencebook", CRATE, AAC)}
            for p in crates.values():
                Path(p).mkdir()
            driver, work = Path(d) / "02-book.d", Path(d) / "work"
            driver.mkdir()
            (driver / "Cargo.toml").write_text(f'[package]\nname = "driver"\n[dependencies]\nevidencebook = "=0.0.21"\n{CRATE} = "=0.6.0"\n')
            (driver / "Cargo.lock").write_text("the driver's lock")
            answers = iter(graphs)

            def cargo(work):
                (Path(work) / "Cargo.lock").write_text("re-resolved")
                return graph(d, *next(answers))
            err = io.StringIO()
            with mock.patch.object(rust_main_deps, "metadata", side_effect=cargo), contextlib.redirect_stderr(err):
                rust_main_deps.prepare(driver, work, crates)
            self.assertIsNone(next(answers, None), "prepare asked cargo fewer times than expected")
            patch = (work / "Cargo.toml").read_text().split("[patch.crates-io]\n")[1]
            return sorted(line.split(" = ")[0] for line in patch.splitlines()), err.getvalue()

    def test_a_checkout_on_another_log_than_its_user_keeps_its_release(self):
        patched, err = self.prepare(("checkout", "0.16.0", "0.14.1"), ("registry", "0.14.1", "0.14.1"))
        self.assertEqual(patched, [CRATE, "evidencebook"])
        self.assertIn(f"{AAC} keeps its release: capsule-evidence-store builds on {CRATE} 0.14.1, the checkout of {AAC} on 0.16.0", err)

    def test_a_checkout_on_the_log_of_its_user_stays(self):
        patched, err = self.prepare(("checkout", "0.16.0", "0.16.0"))
        self.assertEqual(patched, [AAC, CRATE, "evidencebook"])
        self.assertEqual(err, "")

    def test_a_release_the_version_already_kept_changes_nothing(self):
        # The driver's own log beside the one a release keeps is no conflict: no crate uses a checkout with another log.
        patched, _ = self.prepare(("registry", "0.9.0", "0.9.0"))
        self.assertEqual(patched, [AAC, CRATE, "evidencebook"])


if __name__ == "__main__":
    unittest.main()
