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
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "steps"))
import finding  # noqa: E402
import ledger_proof  # noqa: E402

NO_SNAPSHOT = ("no dependency snapshot is set, so no installed tool counts as built at this run's commits: run "
               "scripts/resolve_deps.py and export LOOP_DEPS")


def _step(name):
    loader = importlib.machinery.SourceFileLoader("tool_cache_" + name.replace("-", "_"), str(ROOT / "steps" / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


def stale():
    seal, book, deal = _step("01-seal"), _step("02-book"), _step("05-deal")
    tools = Path(os.environ.get("LOOP_TOOLS") or Path.home() / ".cache" / "evidence-network-loop")

    def selected(env, *default):
        return Path(os.environ.get(env) or tools.joinpath(*default))

    python, verifier = seal.tools()
    drivers = [(selected(env, *default), get, setup) for env, default, get, setup in (
        ("LOOP_STEP02_BOOK_BIN", ("02-book", "bin", "loop-step02-book"), book.driver, "02-book"),
        ("LOOP_STEP05_DEAL_BIN", ("05-deal", "bin", "loop-step05-deal"), deal.driver, "05-deal"),
        ("LOOP_LEDGER_CHECK_BIN", ("ledger-check", "bin", ledger_proof.CHECKER), ledger_proof.checker, "ledger-check"))]
    core = selected("CAPSULECTL", "bin", "capsulectl")
    plugin = Path(os.environ.get("CAPSULECTL_PLUGIN_ROOTS") or core.parent) / "capsulectl-book"
    if not any(p.is_file() for p in (python, verifier, core, *(d[0] for d in drivers))):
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
        _, missing = book.capsulectl()
        found += [f"{m['what']}: {m['why']} (steps/12-join.setup.sh)" for m in missing if present[m["what"]]]
    return found
