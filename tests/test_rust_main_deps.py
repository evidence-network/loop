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


AAC, ER, STORE = "agent-action-capsule", "evidence-request", "capsule-evidence-store"
CHECKOUTS = {"evidencebook": "0.0.27", CRATE: "0.16.0", AAC: "0.23.0", ER: "0.13.0"}


def graph(tmp, edges):
    """cargo metadata of {crate: [dependency, ...]}. A name alone is our checkout, `name version` a release, `build:` a build dependency.

    The driver depends on evidencebook and the log, evidencebook on the store release."""
    edges = {"driver": ["evidencebook", CRATE], "evidencebook": [f"{STORE} 0.0.7"], **edges}
    pkgs, nodes = {}, []

    def add(label):
        name, _, release = label.partition(" ")
        where = f"/registry/{name}-{release}" if release else f"{tmp}/{name}"
        pkgs[label] = {"id": label, "name": name, "version": release or CHECKOUTS.get(name, "0.0.0"),
                       "source": "registry+x" if release else None, "manifest_path": f"{where}/Cargo.toml"}
        return label
    for user, deps in edges.items():
        split = [d.partition(":")[::2] if ":" in d else ("", d) for d in deps]
        nodes.append({"id": add(user), "deps": [{"name": "x", "pkg": add(d), "dep_kinds": [{"kind": k or None}]} for k, d in split]})
    nodes += [{"id": p, "deps": []} for p in pkgs if p not in edges]
    return {"packages": list(pkgs.values()), "resolve": {"root": "driver", "nodes": nodes}}


class RewriteTest(unittest.TestCase):
    def test_a_git_dependency_is_rewritten_to_the_checkout_alone(self):
        seen = set()
        line = 'a = { git = "https://example/a", rev = "0123", features = ["x"] }'
        out = rust_main_deps.rewrite(f"[dependencies]\n{line}\n", {"a": "/co/a"}, seen)
        self.assertEqual(out, '[dependencies]\na = { path = "/co/a",features = ["x"] }\n')


class PrepareKeepsOneLog(unittest.TestCase):
    def prepare(self, *graphs, lock="the driver's lock", log_line=f'{CRATE} = "=0.6.0"'):
        """prepare() of a driver on evidencebook and the log, with cargo answering `graphs` in turn: (patched crates, stderr, manifest)."""
        with tempfile.TemporaryDirectory() as d:
            d = str(Path(d).resolve())
            crates = {n: f"{d}/{n}" for n in CHECKOUTS}
            for p in crates.values():
                Path(p).mkdir()
            driver, work = Path(d) / "02-book.d", Path(d) / "work"
            driver.mkdir()
            (driver / "Cargo.toml").write_text(f'[package]\nname = "driver"\n[dependencies]\nevidencebook = "=0.0.21"\n{log_line}\n')
            if lock is not None:
                (driver / "Cargo.lock").write_text(lock)
            answers = iter(graphs)

            def cargo(work):
                at = Path(work) / "Cargo.lock"
                self.assertEqual(at.read_text() if at.exists() else None, lock, "each resolution starts from the driver's own lock")
                at.write_text("re-resolved")
                return graph(d, next(answers))
            err = io.StringIO()
            with mock.patch.object(rust_main_deps, "metadata", side_effect=cargo), contextlib.redirect_stderr(err):
                rust_main_deps.prepare(driver, work, crates)
            self.assertIsNone(next(answers, None), "prepare asked cargo fewer times than expected")
            manifest, patch = (work / "Cargo.toml").read_text().split("[patch.crates-io]\n")
            return sorted(line.split(" = ")[0] for line in patch.splitlines()), err.getvalue(), manifest.replace(d, "")

    # The store on log 0.14.1 uses AAC and evidence-request, whose main checkouts build on the log's main, 0.16.0.
    MIXED = {f"{STORE} 0.0.7": [AAC, ER, f"{CRATE} 0.14.1"], AAC: [CRATE, ER], ER: [CRATE]}
    RELEASED = {f"{STORE} 0.0.7": [f"{AAC} 0.23.0", f"{ER} 0.13.0", f"{CRATE} 0.14.1"], f"{AAC} 0.23.0": [f"{CRATE} 0.14.1", f"{ER} 0.13.0"],
                f"{ER} 0.13.0": [f"{CRATE} 0.14.1"]}

    def test_a_checkout_on_another_log_than_its_user_keeps_its_release(self):
        for lock in ("the driver's lock", None):
            patched, err, _ = self.prepare(self.MIXED, self.RELEASED, lock=lock)
            self.assertEqual(patched, [CRATE, "evidencebook"])
            self.assertIn(f"{AAC} keeps its release: {STORE} builds on {CRATE} 0.14.1, the checkout of {AAC} on 0.16.0", err)
            self.assertIn(f"{ER} keeps its release: {STORE} builds on {CRATE} 0.14.1, the checkout of {ER} on 0.16.0", err)

    def test_only_the_checkout_that_disagrees_with_a_crate_that_stays_is_taken_out(self):
        # evidence-request's main agrees with the store and disagrees only with AAC's main, which goes.
        mixed = {f"{STORE} 0.0.7": [AAC, ER, f"{CRATE} 0.14.1"], AAC: [CRATE, ER], ER: [f"{CRATE} 0.14.1"]}
        after = {f"{STORE} 0.0.7": [f"{AAC} 0.23.0", ER, f"{CRATE} 0.14.1"], f"{AAC} 0.23.0": [f"{CRATE} 0.14.1", ER], ER: [f"{CRATE} 0.14.1"]}
        patched, err, _ = self.prepare(mixed, after)
        self.assertEqual(patched, [CRATE, ER, "evidencebook"])
        self.assertNotIn(f"{ER} keeps", err)

    def test_a_release_and_the_checkout_of_one_crate_are_two_users(self):
        # AAC release -> evidence-request's main -> AAC's main, each on another log: the release stays, so evidence-request's main goes first.
        chain = {f"{STORE} 0.0.7": [f"{AAC} 0.18.0"], f"{AAC} 0.18.0": [ER, f"{CRATE} 0.9.0"], ER: [AAC, f"{CRATE} 0.14.1"], AAC: [CRATE]}
        after = {f"{STORE} 0.0.7": [f"{AAC} 0.18.0"], f"{AAC} 0.18.0": [f"{ER} 0.12.0", f"{CRATE} 0.9.0"], f"{ER} 0.12.0": [f"{CRATE} 0.9.0"]}
        patched, _, _ = self.prepare(chain, after)
        self.assertEqual(patched, [AAC, CRATE, "evidencebook"])

    def test_a_checkout_on_the_log_of_its_user_stays(self):
        patched, err, _ = self.prepare({f"{STORE} 0.0.7": [AAC, CRATE], AAC: [CRATE]})
        self.assertEqual((patched, err), (sorted(CHECKOUTS), ""))

    def test_a_release_the_version_already_kept_changes_nothing(self):
        # actionstate main before #3289: the store asks for older releases, and the driver's own log is another copy.
        patched, err, _ = self.prepare({f"{STORE} 0.0.7": [f"{AAC} 0.18.0", f"{CRATE} 0.9.0"], f"{AAC} 0.18.0": [f"{CRATE} 0.9.0"]})
        self.assertEqual((patched, err), (sorted(CHECKOUTS), ""))

    def test_a_build_dependency_on_another_log_is_no_conflict(self):
        patched, err, _ = self.prepare({f"{STORE} 0.0.7": [AAC, f"build:{CRATE} 0.14.1"], AAC: [CRATE]})
        self.assertEqual((patched, err), (sorted(CHECKOUTS), ""))

    def test_a_crate_the_driver_renames_stays_its_checkout(self):
        same = {f"{STORE} 0.0.7": [CRATE]}
        _, _, manifest = self.prepare(same, log_line=f'cll = {{ version = "=0.6.0", package = "{CRATE}" }}')
        self.assertIn(f'cll = {{ path = "/{CRATE}",package = "{CRATE}" }}', manifest)


if __name__ == "__main__":
    unittest.main()
