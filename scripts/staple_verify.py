#!/usr/bin/env python3
"""Verify the history cards a commitment staples with the pinned capsule-cli (`capsulectl verify --history`).

A commitment that staples history_card/2 cards is run through the same check (ER -03 section 8.1.2: the card's window, positions,
checkpoint signatures, consistency proofs and anchor), with the same per-property report. Its `kind` is history_card/1 or, from a
capsule-cli with capsule-cli#787, the derivation every stapled card names. A report of another kind, or none, is NOT_CHECKED with
capsule-cli's own words.

Usage: staple_verify.py COMMITMENT.json NODE_KEY_ID_HEX

Steps 03 and 12 call verify(). A card written under evidence-interop/0 or /1 is read by the fixed older capsulectl
(steps/older_reader.py); any other by the capsulectl of versions.lock's `staple-reader` row, built by
steps/capsule-cli.setup.sh into ${LOOP_TOOLS:-~/.cache/evidence-network-loop}/capsule-cli/bin/capsulectl
(CAPSULE_CLI names another file). The keys come from the loop's own records, never from the staple: the
sender's key is the node key the carrier lists, and each card's checkpoint key is the one its commitment
entry names.

capsulectl reports a result per staple property. A commitment staples the reply octets only, so the whole
history never "answers a request" and capsulectl's overall verdict stays NOT_ACCEPTED (exit 3); the loop
reads the properties instead:

- every property in SIGNATURE_PROPERTIES PASS, each card judged under its own entry's checkpoint key: the staple's signatures, digest, anchors and responder verify;
- any property FAIL: a failure;
- a property that is not PASS and not FAIL (a key not given, a form capsulectl cannot evaluate, no binary):
  not checked, with capsulectl's own words as the reason.

caller_invariance (needs `--also-served` answers from another caller) and request_binding (a commitment
carries no request) are outside the check; verify() names them in "outside".

verify_standard() does the same for the commitment's standard_history/1 staple: the published request and reply
bytes go to `verify --history` as a served answer, the holder key being the commitment's key_id (never the reply's
own responder). The signature, the anchor and the nonce are the properties envelope_signature, anchor_match and
request_binding; a property capsule-cli reports as anything but PASS or NOT_CHECKED (FAIL, NOT_PRESENT, absent) is a
failure, and so is a FAIL in one of the properties below; the properties that need the deal's entries or a policy (as_of, counts_recompute,
window_from_policy), a key-rotation record or verification material stay outside, as the answer carries none.
"""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import check_commitment as cc  # noqa: E402
import history_cards as hc  # noqa: E402
sys.path.insert(1, str(ROOT / "steps"))
import older_reader  # noqa: E402

SIGNATURE_PROPERTIES = (
    "card_digest", "card_form", "checkpoint_anchor", "checkpoint_consistency", "checkpoint_key",
    "checkpoint_signature", "commitment_signature", "envelope_signature", "responder_trust", "stream_match",
    "subject_scope")
# commitment_anchor is left out as capsule-cli's own `find` leaves it out: the commitment's top-level checkpoint is
# read for its digest only (ECC §6 V3), so a card anchored at another checkpoint, as a second book's always is, is
# not a failure. capsule-cli#788 replaces it with commitment_checkpoint_digest, the V3 digest check, judged whenever a
# report carries it: an earlier capsule-cli does not.
OPTIONAL_PROPERTIES = ("commitment_checkpoint_digest",)
KINDS = ("history_card/1", "history_card/2")
OUTSIDE = ("caller_invariance", "request_binding")
# A standard_history/1 answer's properties capsulectl reports under envelope_properties and history_properties.
STANDARD_PROPERTIES = (
    ("envelope_properties", "anchor_match"), ("envelope_properties", "artifact_digest"),
    ("envelope_properties", "envelope_signature"), ("envelope_properties", "issued_at_form"),
    ("envelope_properties", "profile_version"), ("envelope_properties", "request_binding"),
    ("envelope_properties", "responder_trust"), ("envelope_properties", "subject_binding"),
    ("history_properties", "card_form"), ("history_properties", "counts_integral"),
    ("history_properties", "denominator"))
STANDARD_OUTSIDE = (
    ("history_properties", "as_of"), ("history_properties", "counts_recompute"),
    ("history_properties", "window_from_policy"), ("envelope_properties", "anchor_inclusion"),
    ("envelope_properties", "responder_key_current"), ("envelope_properties", "verification_binding"))
SETUP = "steps/capsule-cli.setup.sh"
TIMEOUT = 60


def binary():
    """The capsulectl of the pinned capsule-cli, or None when it is not installed."""
    path = Path(os.environ.get("CAPSULE_CLI") or
                Path(os.environ.get("LOOP_TOOLS", Path.home() / ".cache/evidence-network-loop"))
                / "capsule-cli/bin/capsulectl")
    return path if path.is_file() and os.access(path, os.X_OK) else None


@contextlib.contextmanager
def plugin_env(required=False, book=None):
    """The environment `capsulectl verify --history` runs with. capsulectl has no built-in Standard History check since
    capsulectl v0.1.19 (capsule-evidence#962): a standard_history/1 card is checked by the checker a plugin declares, and with none
    found it is "not checked" and reports no history_properties. Because that answer decides ACCEPTED, capsulectl loads a checker
    only from its built-in roots (/usr/local/lib/capsulectl/plugins, $HOME/.local/lib/capsulectl/plugins), never from
    CAPSULECTL_PLUGIN_ROOTS, and CI has neither. So each run gets a HOME of its own whose user root holds the pinned capsulectl-book
    (steps/12-join.setup.sh builds it into $LOOP_TOOLS/bin): a hard link, else a copy, made fresh so no run shares a plugin file
    another replaces (capsulectl refuses one whose inode changes under it) and nothing under the real HOME is read or written. `required` (the production verifier, which takes the pinned capsule-cli: no binary_path, no CAPSULE_CLI override) raises FileNotFoundError without the pinned plugin, so a checker installed on the host never
    stands in for it; an injected test binary runs as it is. loop#650."""
    env = dict(os.environ)
    tools = Path(os.environ.get("LOOP_TOOLS", Path.home() / ".cache/evidence-network-loop"))
    book = Path(book) if book else tools / "bin/capsulectl-book"  # `book`: the older reader's own plugin
    if not book.is_file():
        if required:
            raise FileNotFoundError(f"the pinned capsulectl-book is not installed ({book}; steps/12-join.setup.sh)")
        yield env
        return
    with tempfile.TemporaryDirectory(prefix="checker-home.", dir=tools) as home:
        root = Path(home) / ".local/lib/capsulectl/plugins"
        root.mkdir(parents=True)
        for d in (Path(home), *root.parents[:3], root):  # capsulectl refuses a plugin whose directories others can write
            d.chmod(0o755)
        try:
            os.link(book, root / "capsulectl-book")
        except OSError:
            shutil.copyfile(book, root / "capsulectl-book")
            (root / "capsulectl-book").chmod(0o755)
        env["HOME"] = home
        yield env


def older(reply):
    """The older interop version a decoded reply was written under, or None for one the built capsulectl reads. A reply naming
    no profile is evidence-interop/0 (steps/older_reader.py)."""
    profile = (reply or {}).get("profile") or older_reader.PROFILES[0]
    return profile if profile in older_reader.PROFILES else None


absent = []  # why a card went unread for want of a reader; step 08 clears it before a judgment and reads it after


def reader_for(replies, binary_path=None):
    """(executable, its older_reader.Reader or None, why none can read them). One capsulectl reads a whole commitment, so
    replies that need different ones are not checked. An injected binary (a test's, or CAPSULE_CLI) reads everything."""
    if binary_path or os.environ.get("CAPSULE_CLI"):
        return binary_path or binary(), None, None
    versions = {older(r) for r in replies}
    if None in versions and len(versions) > 1:
        return None, None, ("its stapled cards were written under different interop versions and no one capsulectl reads both "
                            "(a node writes all its cards with one release)")
    if versions == {None}:
        return binary(), None, None  # None when not installed: verify() records that
    try:
        reader = older_reader.choose(binary() or "", sorted(versions)[0])
    except older_reader.Missing as e:
        absent.append(str(e))
        return None, None, str(e)
    return reader.core, reader, None


def pinned_version():
    """The capsule-cli the run resolved (versions.lock's capsule-cli row floats on main: its commit, from the run's snapshot, LOOP_DEPS)
    or, for a fixed row, its release tag; None when the lock has no such row or the run has no snapshot."""
    import finding
    try:
        return finding.need("staple-reader")[1]
    except (KeyError, finding.Unresolved):
        return None


def read_by(reader):
    """The capsulectl a finding names for a card it checked: the built one by its commit, the older one by its release."""
    if reader:
        return "capsulectl of {1}".format(*older_reader.finding.need(older_reader.ROW))
    return f"capsulectl {pinned_version()}"


def reader_name(commitment_path):
    """read_by() of the capsulectl verify() would hand this commitment's cards to."""
    try:
        entries = hc.entries(json.loads(Path(commitment_path).read_text()))
    except (OSError, ValueError):
        entries = []
    return read_by(reader_for([hc.card_answer(e) for e in entries])[1])


def unchecked(why, legacy=False):
    """`legacy` marks an evidence-commitment/0, which capsulectl takes no keys for: no run could verify it."""
    return {"state": "NOT_CHECKED", "errors": [], "not_checked": [why], "outside": [], "report": None, "legacy": legacy}


def verify(commitment_path, node_key_id, binary_path=None, node=None):
    """{"state": PASS|FAIL|NOT_CHECKED, "errors": [...], "not_checked": [...], "outside": [...], "report": dict|None}
    for the history card staples of the commitment file, sent by the node whose key id (hex) is given. history_card/1 and
    history_card/2 staples are run the same way; capsule-cli reports them under the kind history_card/1 or history_card/2
    (see the module docstring), which the returned report keeps."""
    try:
        doc = json.loads(Path(commitment_path).read_text())
        entries = hc.entries(doc)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        return unchecked(f"the commitment could not be read for capsule-cli ({e})")
    if not isinstance(doc, dict) or doc.get("profile") != hc.PROFILE_1:
        return unchecked(f"capsule-cli {pinned_version()} verifies the staples of an {hc.PROFILE_1} only: it refuses the "
                         f"key flags for a commitment of any other profile ({doc.get('profile') if isinstance(doc, dict) else 'none'}), "
                         "and without them checks no signature", legacy=True)
    if not entries:
        return unchecked("the commitment staples no history card")
    exe, reader, why = reader_for([hc.card_answer(e) for e in entries], binary_path)
    if why:
        return unchecked(why)
    if exe is None:
        absent.append(f"the staple reader {pinned_version()} is not installed ({SETUP})")
        return unchecked(absent[-1])
    if reader:
        reader.checks(node)
    # One run per distinct checkpoint key, each card judged by the run that holds only its own entry's key: capsulectl
    # accepts a card signed by any key it is given, so a union would let one entry's key vouch for another's card.
    by_key = {}
    for e in entries:
        by_key.setdefault(cc.card_checkpoint_key(e), []).append(e.get("stream"))
    staples, toplevel, missing = [], [], []
    kind = KINDS[0]  # every run reads the same file, so capsule-cli names the same kind in each
    for key, streams in sorted(by_key.items(), key=lambda kv: kv[0] or ""):
        cmd = [str(exe), "verify", "--history", str(commitment_path), "--counterparty-key", node_key_id]
        if key:
            cmd += ["--checkpoint-key", key]
        names = ", ".join(str(x) for x in streams)
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL)
            report = json.loads(r.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:
            missing.append(f"history card of {names}: capsule-cli verify --history gave no report ({type(e).__name__}: {e})")
            continue
        if not isinstance(report, dict) or report.get("kind") not in KINDS:
            why = (report.get("reason") or "; ".join(report.get("findings") or [])) if isinstance(report, dict) else ""
            missing.append(f"history card of {names}: capsule-cli does not evaluate it as {' or '.join(KINDS)} "
                           f"({why or r.stderr.strip()})")
            continue
        kind = report["kind"]
        # A single run covers every card; with several, each card is taken from the run holding its own key.
        staples += [x for x in report.get("staples") or [] if len(by_key) == 1 or x.get("stream") in streams]
        toplevel += [f for f in report.get("findings") or [] if not f.startswith("staples[") and "FAIL" in f]
    report = {"kind": kind, "staples": staples, "findings": toplevel,
              "capsule_cli_runs": len(by_key)}
    errors, outside = list(toplevel), set()
    # Each card is named by its own entry's derivation: cards that differ are reported under the one kind history_card/1.
    for staple in staples:
        props, name = staple.get("properties") or {}, staple.get("stream")
        # compared, never hashed: a malformed stream (a list) must still give a result
        card = next((e.get("derivation") for e in entries if e.get("stream") == name), None) or kind
        for prop in SIGNATURE_PROPERTIES + tuple(p for p in OPTIONAL_PROPERTIES if p in props):
            state = props.get(prop)
            detail = next((f for f in staple.get("findings") or [] if f.startswith(prop)), "")
            if state == "FAIL":
                errors.append(f"{card} of {name}: {detail or prop + ' FAIL'}")
            elif state != "PASS":
                missing.append(f"{card} of {name}: {prop} {state or 'absent'}"
                               + (" (no checkpoint_key on its entry, or no key given)" if prop == "checkpoint_key" else ""))
        outside.update(p for p in OUTSIDE if props.get(p) != "PASS")
    if not staples and not missing:
        missing.append("capsule-cli reported no staple")
    state = "FAIL" if errors else "NOT_CHECKED" if missing else "PASS"
    return {"state": state, "errors": errors, "not_checked": missing, "outside": sorted(outside),
            "report": report if staples else None, "legacy": False, "by": read_by(reader)}


def verify_standard(request_bytes, reply_bytes, holder_key_id, binary_path=None, node=None):
    """The same result as verify() for a standard_history/1 staple: its published request and reply bytes, held by
    the node whose key id (hex) is given. `outside` lists the properties a served answer cannot carry."""
    try:
        reply = json.loads(reply_bytes)
    except ValueError:
        reply = None
    exe, reader, why = reader_for([reply if isinstance(reply, dict) else None], binary_path)
    if why:
        return unchecked(why)
    if exe is None:
        absent.append(f"the staple reader {pinned_version()} is not installed ({SETUP})")
        return unchecked(absent[-1])
    if reader:
        reader.checks(node)
    # The carried form {history, request, reply} hands capsulectl each part's exact octets: request_binding hashes the
    # request octets, so a re-serialised request (escaped non-ASCII, other spacing) would fail for a correct staple.
    try:
        staple = {"history": "standard_history/1",
                  "request": {"media_type": "application/json", "octets_text": request_bytes.decode("utf-8")},
                  "reply": {"media_type": "application/json", "octets_text": reply_bytes.decode("utf-8")}}
    except UnicodeDecodeError as e:
        return unchecked(f"the staple's bytes are not UTF-8 ({e})")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "staple.json"
        path.write_text(json.dumps(staple))
        try:
            with plugin_env(required=binary_path is None and not os.environ.get("CAPSULE_CLI"),
                            book=Path(reader.plugins) / "capsulectl-book" if reader else None) as env:
                r = subprocess.run([str(exe), "verify", "--history", str(path), "--holder-key", holder_key_id],
                                   capture_output=True, text=True, timeout=TIMEOUT, stdin=subprocess.DEVNULL, env=env)
            report = json.loads(r.stdout)
        except (OSError, subprocess.TimeoutExpired, ValueError) as e:  # OSError: also a missing pinned plugin
            if isinstance(e, FileNotFoundError):
                absent.append(str(e))
            return unchecked(f"standard_history/1: capsule-cli verify --history gave no report ({type(e).__name__}: {e})")
    # capsule-cli judged the bytes from here on. A property it reports FAIL, NOT_PRESENT or leaves out, a reply it does
    # not take as an envelope and an input it refuses are all a staple that is not a good one (a reply with its `sig`
    # removed is NOT_PRESENT, not NOT_CHECKED): a failure. Only a property the tool itself calls NOT_CHECKED is open.
    if not isinstance(report, dict) or report.get("kind") != "standard_history/1":
        why = (report.get("reason") or report.get("error") or "; ".join(report.get("findings") or [])) if isinstance(report, dict) else ""
        return {**unchecked(""), "state": "FAIL", "not_checked": [], "errors": [
            f"standard_history/1: capsule-cli does not evaluate it as a standard_history/1 answer ({why or r.stderr.strip()})"]}
    errors, missing = [], []
    for group, prop in STANDARD_PROPERTIES:
        state = (report.get(group) or {}).get(prop)
        if state == "NOT_CHECKED":
            missing.append(f"standard_history/1: {prop} NOT_CHECKED")
        elif state != "PASS":
            errors.append(f"standard_history/1: {prop} {state or 'absent'}")
    # A property a served answer cannot settle stays outside; one that capsule-cli found wrong is still a failure.
    errors += [f"standard_history/1: {prop} FAIL" for group, prop in STANDARD_OUTSIDE if (report.get(group) or {}).get(prop) == "FAIL"]
    outside = sorted(prop for group, prop in STANDARD_OUTSIDE if (report.get(group) or {}).get(prop) not in ("PASS", "FAIL"))
    state = "FAIL" if errors else "NOT_CHECKED" if missing else "PASS"
    return {"state": state, "errors": errors, "not_checked": missing, "outside": outside, "report": report,
            "legacy": False, "by": read_by(reader)}


def main(argv):
    if len(argv) != 3:
        print(__doc__.split("\n\n")[0], file=sys.stderr)
        return 2
    got = verify(argv[1], argv[2])
    print(json.dumps({k: v for k, v in got.items() if k != "report"}, indent=2))
    return {"PASS": 0, "FAIL": 1}.get(got["state"], 3)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
