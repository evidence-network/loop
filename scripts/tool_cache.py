#!/usr/bin/env python3
"""Which installed step tools are not built at this run's dependency commits (loop#620).

    stale() -> ["<tool>: <why> (steps/<setup>.setup.sh)", ...]

Each check is the one the step itself makes on the files it would select, environment overrides included, so a tool a
step would refuse or judge as not at its pin is named here before a test reads the refusal as a verdict. Nothing is
built or removed. An absent tool is not stale: the tests already skip it.
"""
import contextlib
import importlib.machinery
import importlib.util
import io
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402
import ledger_proof  # noqa: E402

VERSION_TIMEOUT = 60
NO_SNAPSHOT = ("no dependency snapshot is set, so no installed tool counts as built at this run's commits: run "
               "scripts/resolve_deps.py and export LOOP_DEPS")


def _step(name):
    loader = importlib.machinery.SourceFileLoader("tool_cache_" + name.replace("-", "_"), str(ROOT / "steps" / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def _broken(binary):
    """Why `binary --version` gives no answer at all, or None."""
    try:
        subprocess.run([str(binary), "--version"], capture_output=True, stdin=subprocess.DEVNULL, timeout=VERSION_TIMEOUT)
    except subprocess.TimeoutExpired:
        return f"did not answer --version in {VERSION_TIMEOUT} s"
    except OSError as err:
        return f"cannot be run ({err.strerror})"
    return None


def _stamp(path):
    try:
        return path.read_text().split()
    except OSError:
        return []


def stale():
    seal, book, deal = _step("01-seal"), _step("02-book"), _step("05-deal")
    tools = Path(os.environ.get("LOOP_TOOLS") or Path.home() / ".cache" / "evidence-network-loop")

    def selected(env, *default):
        return Path(os.environ.get(env) or tools.joinpath(*default))

    python, verifier = seal.tools()
    staples = selected("CAPSULE_CLI", "capsule-cli", "bin", "capsulectl")
    drivers = [(selected(env, *default), get, setup) for env, default, get, setup in (
        ("LOOP_STEP02_BOOK_BIN", ("02-book", "bin", "loop-step02-book"), book.driver, "02-book"),
        ("LOOP_STEP05_DEAL_BIN", ("05-deal", "bin", "loop-step05-deal"), deal.driver, "05-deal"),
        ("LOOP_LEDGER_CHECK_BIN", ("ledger-check", "bin", ledger_proof.CHECKER), ledger_proof.checker, "ledger-check"))]
    core = selected("CAPSULECTL", "bin", "capsulectl")
    plugin = Path(os.environ.get("CAPSULECTL_PLUGIN_ROOTS") or core.parent) / "capsulectl-book"
    if not any(p.is_file() for p in (python, verifier, core, staples, *(d[0] for d in drivers))):
        return []
    if finding.snapshot() is None:
        return [NO_SNAPSHOT]

    found = []
    _, missing = seal.installed_pins(python, verifier)
    # installed_pins also lists what is absent, and what it cannot read without go: neither is a stale tool.
    readable = {"capsule-emit": python.is_file(), "aac-go": verifier.is_file() and shutil.which("go") is not None}
    found += [f"{m['what']}: {m['why']} (steps/01-seal.setup.sh)" for m in missing if readable[m["what"]]]
    for path, get, setup in drivers:
        if not path.is_file():
            continue
        with contextlib.redirect_stderr(io.StringIO()):  # the step's own "not used" line; this names it instead
            current = get()
        if current is None:
            found.append(f"{path.name}: {path} is not one the step uses at this run's commits (steps/{setup}.setup.sh)")
    if core.is_file():
        present = {"capsulectl": True, "capsulectl-book": plugin.is_file()}
        # The step's own check runs the plugin with no time limit, and this runs while unittest collects: probe it first, so
        # one that hangs or cannot be run is named here instead of stopping the collection.
        broken = _broken(plugin) if present["capsulectl-book"] else None
        if broken:
            present = {"capsulectl": False, "capsulectl-book": False}
            found.append(f"capsulectl-book: {plugin} {broken} (steps/12-join.setup.sh)")
        else:
            _, missing = book.capsulectl()
            found += [f"{m['what']}: {m['why']} (steps/12-join.setup.sh)" for m in missing if present[m["what"]]]
        # The core is also built from the run's capsule-cli commit, which its stamp names and no step re-reads.
        stamp = _stamp(core.parent / "capsulectl.built-from")
        if len(stamp) == 5 and stamp[4] != finding.need("capsule-cli")[1]:
            found.append(f"capsulectl: built with capsule-cli {stamp[4]}, the run resolved {finding.need('capsule-cli')[1]} "
                         "(steps/12-join.setup.sh)")
    # The steps run whatever capsule-cli is installed (scripts/staple_verify.py); an override is the caller's own choice.
    if staples.is_file() and not os.environ.get("CAPSULE_CLI"):
        stamp, want = _stamp(staples.parent / "capsule-cli.built-from"), finding.need("staple-reader")[1]
        if stamp[1:2] != [want]:
            found.append(f"capsule-cli: installed {stamp[1] if len(stamp) > 1 else 'unstamped'}, the run resolved {want} "
                         "(steps/capsule-cli.setup.sh)")
    return found
