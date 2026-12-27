#!/usr/bin/env python3
"""A loop step's finding: what it asserts, what it found, what it pinned, its proof.

Usage: finding.py check DIR      check every <NN>-<name>/finding.json under DIR
       finding.py pin NAME       print "<repository> <ref>" of a versions.lock row; a floating row (main) prints the
                                 commit $LOOP_DEPS resolved it to, and is an error with no snapshot (steps/deps.sh)

A findings directory may keep only its finding.json files and name its proof bytes by digest: a
proof-archive.json beside them says where the tarball of the full directory is (a release asset) and its sha256.
Proof files then may be absent, and any that is present must still match its sha256; unpack the archive
over the directory to check every byte (loop#309).

A step writes exactly one finding.json into its own directory, beside the proof
files it names. A log line is not a finding: the result is PASS only when the
step's assertion was checked by a verifier and held, FAIL when it was checked
and did not hold, and NOT_CHECKED when it could not be checked (and why).
Standard library only. Exit 0 = clean, 1 = refused.
"""
import datetime as dt
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_versions_lock  # noqa: E402
import resolve_deps  # noqa: E402

# The run's dependency snapshot (scripts/resolve_deps.py): the commits its floating versions.lock rows resolved to.
DEPS_ENV = "LOOP_DEPS"
DEPS_FILE = "deps.json"
RESULTS = ("PASS", "FAIL", "NOT_CHECKED")
POPULATIONS = ("rehearsal", "live", "demo")
STEP_DIR = re.compile(r"^(\d{2})-([a-z][a-z0-9-]*)$")
ARCHIVE = "proof-archive.json"
ARCHIVE_FIELDS = ("asset", "sha256", "url")
FIELDS = ("step", "name", "result", "population", "asserts", "pinned", "proof", "detail",
          "not_checked", "started", "finished")
# In a NOT_CHECKED finding, asserts and detail may not claim a check: "checked",
# "witnessed" and "verified" are refused unless negated ("not checked", "never
# verified", "could not be verified", "has not been checked"). "unchecked",
# "unverified" and "NOT_CHECKED" are other words and are not matched.
NEGATED_CHECK = re.compile(r"\b(?:not|never|cannot)(?:\s+be(?:en)?)?\s+(?:checked|witnessed|verified)\b", re.I)
CLAIMED_CHECK = re.compile(r"\b(?:checked|witnessed|verified)\b", re.I)
# A PASS states each gap outside its assertion in detail as one sentence,
# "Outside this step's assertion: <what>: <owner/repo#N>.", which outside()
# writes and gaps() reads back (the status page shows them on the row).
OUTSIDE = "Outside this step's assertion: "
ISSUE_REF = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+$")
GAP = re.compile(re.escape(OUTSIDE) + r"(.+?): ([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#\d+)\.(?=\s|$)")


def outside(what, issue):
    """One gap sentence for a PASS detail: what lies outside the assertion, and the issue that owns it."""
    if not ISSUE_REF.fullmatch(issue):
        raise ValueError(f"a gap's issue is owner/repo#N, not {issue!r}")
    return f"{OUTSIDE}{what}: {issue}."


def gaps(detail):
    """The [(what, issue)] gap sentences in a detail."""
    return GAP.findall(detail)


class Unresolved(RuntimeError):
    """A floating versions.lock row was needed with no run snapshot: never answered with an old pin."""


def snapshot(path=None):
    """{name: (repository, ref, sha)} of the run's snapshot (`path`, else $LOOP_DEPS), or None when there is none."""
    path = path or os.environ.get(DEPS_ENV)
    return resolve_deps.load(path) if path else None


def pins(path=ROOT / "versions.lock", deps=None):
    """versions.lock as {name: (repository, ref)}. A floating row (`main`) reads as its commit from the run's
    snapshot (`deps`, else $LOOP_DEPS) and, with no snapshot, as the literal `main`; need() refuses that."""
    snap = snapshot(deps) if deps or Path(path) == ROOT / "versions.lock" else None
    out = {}
    for name, (repo, ref) in _read_lock(path).items():
        # A row the snapshot does not list stays floating, and need() names it when something asks for it: a snapshot made from
        # a snapshot made from another lock lists only the tools that lock names.
        if check_versions_lock.is_floating(ref) and snap is not None and name in snap:
            ref = snap[name][2]
        out[name] = (repo, ref)
    return out


def need(name, path=ROOT / "versions.lock", deps=None):
    """(repository, ref) of pin `name`, a floating row as the commit the run resolved it to; Unresolved when the
    row floats and the run has no snapshot (set LOOP_DEPS by running scripts/resolve_deps.py first)."""
    repo, ref = pins(path, deps)[name]
    if check_versions_lock.is_floating(ref):
        raise Unresolved(f"{name} ({repo}) floats on {ref} and no dependency snapshot is set: run scripts/resolve_deps.py "
                         f"and export {DEPS_ENV}")
    return repo, ref


def read_stamp(path):
    """{name: (repository, ref)} from a setup's built-from file (lines `<name> <repository> <ref>`): what the tool says it
    was built from. {} when the file is absent."""
    out = {}
    try:
        for line in Path(path).read_text(encoding="utf-8").splitlines():
            f = line.split()
            if len(f) >= 3:
                out[f[0]] = (f[1], f[2])
    except OSError:
        pass
    return out


def go_binary_commit(binary, module_suffix):
    """The 12-hex commit in the pseudo-version of the Go module (whose path ends `module_suffix`) built into `binary`
    (go version -m), or None when it was built from a release or `go` is missing. Ties an installed verifier to the commit
    the run resolved without trusting a stamp file."""
    try:
        out = subprocess.run(["go", "version", "-m", str(binary)], stdin=subprocess.DEVNULL, capture_output=True,
                             text=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        f = line.split()
        if len(f) > 2 and f[0] == "mod" and f[1].endswith(module_suffix):
            tail = f[2].rsplit("-", 1)[-1]
            return tail if "-" in f[2] and re.fullmatch(r"[0-9a-f]{12}", tail) else None
    return None


def dep_version(ref):
    """The version a tool built from `ref` reports (steps/deps.sh dep_version): a release tag's own, or v0.0.0-main.<12 hex> for a commit."""
    return f"v0.0.0-main.{ref[:12]}" if re.fullmatch(r"[0-9a-f]{40}", str(ref)) else str(ref).rsplit("/", 1)[-1]


def driver_current(binary, *rows):
    """Whether the Rust driver `binary` was built at the commits of this run's snapshot: steps/deps.sh build_rust_driver writes
    <binary>.commits (one `<row> <commit>` line per ASG crate it built from). Every `rows` entry must be in the record, and EVERY row the
    record names must be at the snapshot's commit: a driver built when only agent-action-capsule or evidence-request had moved is not
    today's either."""
    got = {ln.split()[0]: ln.split()[1] for ln in _lines(str(binary) + ".commits") if len(ln.split()) == 2}
    try:
        return all(r in got for r in rows) and all(sha == need(row)[1] for row, sha in got.items())
    except (Unresolved, KeyError):
        return False


def _lines(path):
    try:
        return Path(path).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []


def installed_aac_go(verifier):
    """The full commit the installed aac-go (01-seal/bin/cross_language) says it was built from: the stamp steps/01-seal.setup.sh
    writes (01-seal/built-from). A binary installed at a commit that has no release shows a pseudo-version, which names the
    commit's first 12 hex and must agree with the stamp; one installed at a commit a release tag points at shows the tag's
    version, and then the stamp is all it says. "unstamped" when there is none."""
    ref = read_stamp(Path(verifier).parents[1] / "built-from").get("aac-go", ("", ""))[1]
    short = go_binary_commit(verifier, "agent-action-capsule/go")
    if short is not None and not ref.startswith(short):
        return short
    return ref or "unstamped"


def is_floating(name, path=ROOT / "versions.lock"):
    return check_versions_lock.is_floating(_read_lock(path)[name][1])


def checkout_ref(name, src, path=ROOT / "versions.lock"):
    """The ref the git checkout `src` of pin `name` is at, in versions.lock's terms: the pinned tag when the checkout
    holds that tag (refs/tags/<tag>, as steps/goose.setup.sh fetches a tag pin) and HEAD is its commit, otherwise
    HEAD's commit SHA, so a checkout at another commit never reads as the pin. Empty when `src` is no git checkout."""
    def git(*args):
        return subprocess.run(["git", "-C", str(src), *args], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True).stdout.strip()
    head, ref = git("rev-parse", "HEAD"), pins(path)[name][1]
    if not head or re.fullmatch(r"[0-9a-f]{40}", ref):
        return head
    return ref if git("rev-parse", "-q", "--verify", f"refs/tags/{ref}^{{commit}}") == head else head


def mesh_pr_pins(path=ROOT / "versions.lock"):
    """The lab host build's PR pins in versions.lock (mesh-llm-pr-<N>), in number order: the open PRs the build carries
    on top of its main base. Empty when the build is a plain main commit."""
    return sorted((n for n in pins(path) if re.fullmatch(r"mesh-llm-pr-\d+", n)), key=lambda n: int(n.rsplit("-", 1)[1]))


def pay_pr_pins(path=ROOT / "versions.lock"):
    """The payment plugin's PR pins in versions.lock (pay-lightning-pr-<id>): the PRs merged on the lab's pay-lightning tree,
    in the file's order. Empty when the lab runs the plain base."""
    return [n for n in pins(path) if n.startswith("pay-lightning-pr-")]


def older_reader_line(m):
    """loop#765, Sherlock's words: the fixed reader's version and commit stay in finding.json's detail."""
    names = m[1].split(" and ") if m[1] else []
    who = " and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) if names else "A node here"
    verb, whose = ("answer", "Their") if len(names) > 1 else ("answers", "Its")
    return (f" {who} still {verb} in an older format. {whose} answers were checked with the reader kept for that format, "
            "not this run's own.")


# What a person watching a run reads for a step's detail: the recorded detail (finding.json, the tests) names record types, a
# ruling id and a derivation; the line printed in the run says the same in plain words, wording by Sherlock2 (loop#536).
PLAIN = [
    (re.compile(r"(\w+) asked (\w+): exchange refusal, exchange_late recorded_absence, history_card artifact"),
     r"\n  \1 asked \2 through \2's mailbox, where the asker counts as a stranger: a request for exchange records was refused "
     r"with a signed refusal; a reply that came too late was recorded as no answer; a request for its history card was answered"),
    (re.compile(r"the askers are the deal's parties \((deal-\w+)\), the nodes of steps 01-06"),
     r"\n  the two askers are the two parties of the deal made earlier in this run (\1)"),
    (re.compile(r"(\w+): joined as (\w+) \(loop_join's commitment and its join record verify\), the commitment it is asked "
                r"through names no controller binding \(optional, u137\), history_card/2 probed by (\d+) stranger\(s\)"
                r"(?:; its stapled history_card/2 verifies with (capsule-cli \w+|capsulectl(?: of)? [\w./-]*\w))?"),
     lambda m: (f"\n  {m[1]}: joined as {m[2]}. Its join record and its signed statement of what it discloses both verify. "
                + ("A stranger asked" if m[3] == "1" else f"{m[3]} strangers asked") + " for its history card"
                + (", and the card it sent passed its signature checks. The card is the node's own statement" if m[4] else "")
                + ". Who controls the node was not checked; that check is optional.")),
    (re.compile(r" Reader of the answers under [^:,\n]+(?:, from ([^:\n]+))?: the fixed older one \([^)\n]*\), not the run's "
                r"own capsulectl\."), older_reader_line),
    (re.compile(r"(?:ask|probe) backend: goose\. "), ""),
]


def plain(detail):
    """`detail` with its internal tokens in plain words, and any full commit id cut to 12 characters."""
    for pattern, new in PLAIN:
        detail = pattern.sub(new, detail)
    detail = re.sub(r";\s*\n", "\n", re.sub(r"\.;", ".", detail)).replace("optional..", "optional.")
    detail = re.sub(r"[ \t]+(?=\n|$)", "", detail)
    return re.sub(r"\b([0-9a-f]{12})[0-9a-f]{28,}\b", r"\1", detail)


def line(step, r):
    """The line a run prints for a step's finding: its result and the detail in plain words."""
    d = plain(r["detail"])
    return f"{step}: {r['result']}:" + ("" if d.startswith("\n") else " ") + d


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write(step_dir, *, result, population, asserts, pinned, proof, detail, not_checked=(), started):
    """Write <step_dir>/finding.json. `pinned` names versions.lock entries; `proof` names files in step_dir.

    `not_checked` lists {"what", "why", "issue"} for each part that could not be
    checked; a NOT_CHECKED result needs at least one.
    """
    step_dir = Path(step_dir)
    m = STEP_DIR.fullmatch(step_dir.name)
    if not m:
        raise ValueError(f"{step_dir.name}: a step directory is <NN>-<name>")
    lock = {n: need(n) for n in pinned}
    record = {
        "step": m.group(1),
        "name": m.group(2),
        "result": result,
        "population": population,
        "asserts": asserts,
        "pinned": {n: {"repository": lock[n][0], "ref": lock[n][1]} for n in pinned},
        "proof": [{"path": p, "sha256": sha256(step_dir / p)} for p in proof],
        "detail": detail,
        "not_checked": list(not_checked),
        "started": started,
        "finished": now(),
    }
    errs = check_record(step_dir, record)
    if errs:
        raise ValueError("; ".join(errs))
    (step_dir / "finding.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record


def check_archive(findings_dir):
    """(errors, whether findings_dir is digest-only): proof-archive.json names the tarball of the full directory."""
    path = Path(findings_dir) / ARCHIVE
    if not path.is_file():
        return [], False
    where = f"{Path(findings_dir).name}/{ARCHIVE}"
    try:
        a = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as e:
        return [f"{where}: not JSON ({e})"], False
    if not isinstance(a, dict) or sorted(a) != sorted(ARCHIVE_FIELDS):
        return [f"{where}: fields must be exactly {', '.join(ARCHIVE_FIELDS)}"], False
    errs = []
    name = Path(findings_dir).name + ".tgz"
    if a["asset"] != name:
        errs.append(f"{where}: asset must be {name}")
    if not (isinstance(a["sha256"], str) and re.fullmatch(r"[0-9a-f]{64}", a["sha256"])):
        errs.append(f"{where}: sha256 must be 64 lowercase hex digits")
    if not (isinstance(a["url"], str) and a["url"].startswith("https://") and a["url"].endswith("/" + name)):
        errs.append(f"{where}: url must be an https URL of {name}")
    return errs, not errs


def digest_only(findings_dir):
    """True when findings_dir has a valid proof-archive.json and still lacks a proof file some finding names: not yet
    hydrated (scripts/hydrate_findings.py unpacks the archive over it)."""
    if not check_archive(findings_dir)[1]:
        return False
    for f in sorted(Path(findings_dir).glob("*/finding.json")):
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
            if any(not (f.parent / p["path"]).is_file() for p in r["proof"]):
                return True
        except (ValueError, KeyError, TypeError, OSError):
            continue
    return False


# Repositories GitHub renamed: a record committed before the rename keeps the name it ran under.
RENAMED = {"action-state-group/evidencebook": "action-state-group/actionstate"}


def check_pinned(step_dir, pinned, lock_path=None):
    """Errors for a record's `pinned`. A fixed row must be the current versions.lock entry. A floating row (main) is
    the commit the run resolved: it must name the lock's repository and equal the snapshot (deps.json) kept beside
    the step directories when the findings directory has one; a directory from before floating rows (no deps.json)
    keeps the release or SHA it was recorded under, which must still be a valid pin."""
    errs, where = [], Path(step_dir).name
    lock = _read_lock(lock_path or ROOT / "versions.lock")
    snap = None
    dpath = Path(step_dir).parent / DEPS_FILE
    if dpath.is_file():
        try:
            snap = resolve_deps.load(dpath)
        except (ValueError, OSError) as e:
            errs.append(f"{where}: {e}")
    for n, pin in pinned.items():
        repo, ref = pin.get("repository"), pin.get("ref")
        if n in lock and isinstance(repo, str) and RENAMED.get(repo) == lock[n][0]:
            repo = lock[n][0]
        if n not in lock:
            errs.append(f"{where}: pinned {n} is not the versions.lock entry")
        elif not check_versions_lock.is_floating(lock[n][1]):
            if lock[n] != (repo, ref):
                errs.append(f"{where}: pinned {n} is not the versions.lock entry")
        elif repo != lock[n][0]:
            errs.append(f"{where}: pinned {n} is not the versions.lock entry")
        elif snap is not None:
            if n not in snap or snap[n][2] != ref:
                errs.append(f"{where}: pinned {n} is {ref}, not the commit the run's {DEPS_FILE} resolved")
        elif not re.fullmatch(r"[0-9a-f]{40}", str(ref)) and not _legacy_pin(ref):
            errs.append(f"{where}: pinned {n} {ref!r} is neither a commit nor a released version (versions.lock's row floats; a finding names the commit it ran)")
    return errs


def _read_lock(path):
    out = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, repo, ref = line.split()
            out[name] = (repo, ref)
    return out


def _legacy_pin(ref):
    return check_versions_lock.check_ref(str(ref)) is None and not check_versions_lock.is_floating(str(ref))


def check_record(step_dir, r, digest_only=False):
    errs = []
    where = Path(step_dir).name
    if sorted(r) != sorted(FIELDS):
        return [f"{where}: fields must be exactly {', '.join(FIELDS)}"]
    m = STEP_DIR.fullmatch(where)
    if not m or (r["step"], r["name"]) != m.groups():
        errs.append(f"{where}: step and name must match the directory")
    if r["result"] not in RESULTS:
        errs.append(f"{where}: result must be one of {', '.join(RESULTS)}")
    if r["population"] not in POPULATIONS:
        errs.append(f"{where}: population must be one of {', '.join(POPULATIONS)}")
    if not (isinstance(r["asserts"], str) and r["asserts"].strip()):
        errs.append(f"{where}: asserts is the one fact the step checks")
    errs += check_pinned(step_dir, r["pinned"])
    for p in r["proof"]:
        f = Path(step_dir) / p["path"]
        if Path(p["path"]).is_absolute() or p["path"].startswith("/") or ".." in Path(p["path"]).parts:
            errs.append(f"{where}: proof {p['path']} must be a relative path inside the step directory")
        elif not f.is_file():
            if not digest_only:
                errs.append(f"{where}: proof {p['path']} is not a file in the step directory")
        elif sha256(f) != p["sha256"]:
            errs.append(f"{where}: proof {p['path']} does not match its sha256")
    if r["result"] == "PASS" and not r["proof"]:
        errs.append(f"{where}: a PASS needs the proof bytes it was decided on")
    for item in r["not_checked"]:
        if not (isinstance(item, dict) and sorted(item) == ["issue", "what", "why"]):
            errs.append(f"{where}: each not_checked entry is {{what, why, issue}}")
    if r["result"] == "NOT_CHECKED" and not r["not_checked"]:
        errs.append(f"{where}: NOT_CHECKED needs a not_checked entry saying what and why")
    if r["result"] == "NOT_CHECKED":
        for field in ("asserts", "detail"):
            claim = CLAIMED_CHECK.search(NEGATED_CHECK.sub("", str(r[field])))
            if claim:
                errs.append(f"{where}: a NOT_CHECKED {field} may not claim {claim.group(0)!r}")
    if str(r["detail"]).count(OUTSIDE) != len(gaps(str(r["detail"]))):
        errs.append(f"{where}: each gap in detail is one sentence, \"{OUTSIDE}<what>: <owner/repo#N>.\"")
    if r["result"] == "PASS" and r["not_checked"]:
        errs.append(f"{where}: a PASS covers its assertion fully, so it has no not_checked entries; "
                    "say what lies outside the assertion in detail")
    return errs


def check(findings_dir):
    errs, digest_only = check_archive(findings_dir)
    dirs = [d for d in sorted(Path(findings_dir).iterdir()) if d.is_dir()]
    if not dirs:
        return [f"{findings_dir}: no step directories"]
    for d in dirs:
        f = d / "finding.json"
        if not f.is_file():
            errs.append(f"{d.name}: no finding.json")
            continue
        try:
            r = json.loads(f.read_text(encoding="utf-8"))
        except ValueError as e:
            errs.append(f"{d.name}: finding.json is not JSON ({e})")
            continue
        errs += check_record(d, r, digest_only) if isinstance(r, dict) else [f"{d.name}: finding.json is not an object"]
    return errs


def main(argv):
    if len(argv) == 3 and argv[1] == "pin":
        try:
            print(*need(argv[2]))
        except (Unresolved, KeyError, ValueError) as e:
            print(f"finding.py pin {argv[2]}: {e}", file=sys.stderr)
            return 1
        return 0
    if len(argv) != 3 or argv[1] != "check":
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    errs = check(argv[2])
    for e in errs:
        print(e, file=sys.stderr)
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
