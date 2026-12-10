#!/usr/bin/env python3
"""Check the daily reports: their layout, and that no day is silently missing.

Usage: check_reports.py [DIR] [--set daily|rehearsal|ondemand] [--through PERIOD [--reporter FILE]]
       (default DIR: reports/<set>, default set: daily)

Every entry of DIR is a <YYYY-MM-DD> directory holding either RUN.json (a run:
one <node_id>/ per node it asked, and the sha256 of the versions.lock it ran
under as versions_lock_sha256) or MISSED (no run that day, and why). A node
directory holds attempts/ (one <YYYYMMDDTHHMMSSZ>/ per time the node was asked,
see report_layout.py) and the day as the run settled it: NODE, peer-key.json,
and for each question one .request.json, one .verification line, and exactly
one of .response.json or .absence.txt. A settled answer must be the bytes of
an attempt's answer. Nothing else is allowed, so no score or ranking file can
land beside them.
With --through, every day from the first report to that date must be present:
a day nobody marked is refused. With --reporter too, a reporter.json that
names a key (not the all-zero placeholder) and no report at all is refused:
the reporter is deployed but has never run. With --set rehearsal, the same
checks hold for the rehearsal set, a test of the reporter: every entry is a
10-minute UTC slot <YYYY-MM-DD>T<HHMM>Z instead of a day, and --through names
a slot. With --set ondemand, the on-demand set, runs made by hand: every entry
is a run <YYYY-MM-DD>T<HHMMSS>Z, its RUN.json says "set": "ondemand", and there
is no continuity, so --through checks nothing between runs (a run is never
missing). A RUN.json that says "set": "ondemand" is refused in the other sets.
A day is also refused while a reply's `sent` (the signed request octets,
loop#589) could still be replayed: its request's deadline, plus the allowance
SENT_LIVE_PAST_DEADLINE_S, has not passed.
Standard library only. Exit 0 = clean, 1 = refused.
"""
import base64
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_versions_lock  # noqa: E402
import report_layout as layout  # noqa: E402

HEX64 = re.compile(r"^[0-9a-f]{64}$")
STEMS = layout.STEMS
STATES = layout.DAY_STATES
NODE_LINE = layout.NODE_LINE
DAY_FILES = {"RUN.json", "README.md"}


def check_answer(where, d, stem, states):
    """One question's files in `d`: request, one verification line, one answer or absence."""
    errs = []
    if not (d / f"{stem}.request.json").is_file():
        errs.append(f"{where}: missing {stem}.request.json")
    answered = (d / f"{stem}.response.json").is_file()
    absent = (d / f"{stem}.absence.txt").is_file()
    if answered == absent:
        errs.append(f"{where}: needs exactly one of {stem}.response.json or {stem}.absence.txt")
    line_path = d / f"{stem}.verification"
    if not line_path.is_file():
        return errs + [f"{where}: missing {stem}.verification"]
    lines = line_path.read_text(encoding="utf-8").splitlines()
    state = lines[0].split(" ", 1)[0] if len(lines) == 1 and lines[0] else None
    if state not in states:
        errs.append(f"{where}: {stem}.verification is not one line starting with one of {', '.join(states)}")
    # No bytes came back: a no-answer state, or a reply the plugin could not read.
    elif (absent and state not in layout.NO_ANSWER + ("not_evidence",)) or (answered and state in layout.NO_ANSWER):
        errs.append(f"{where}: {stem}.verification says {state} but the answer is {'absent' if absent else 'present'}")
    return errs


# How long after its attempt a `sent` whose deadline cannot be read counts as live: past the 300 s a responder lets a
# deadline be ahead of it (capsules requester_auth MAX_WINDOW_SECS) plus the attempt's own request timeouts.
SENT_UNREAD_LIVE_S = 600
# How long past its deadline a `sent` stays live. A responder judges the deadline by its own clock: one that accepted the
# request is at most 180 s behind us (it takes a deadline at most 300 s ahead and the plugin sets 120 s; capsules
# requester_auth MAX_WINDOW_SECS, ASKER_DEADLINE_SECS), plus the transit time, at most a request timeout (60 s). A
# refusal given before the nonce is kept carries no `sent` in a report (daily_report.UNKEPT_NONCE_REFUSALS).
SENT_TRANSIT_S = 60  # the reporter waits no longer than this for a reply it asks `sent` of
SENT_LIVE_PAST_DEADLINE_S = 180 + SENT_TRANSIT_S
FIRST_ASK = "first-ask.json"
# From this day on, a settled history_card/1 request means the reporter asked /2 first and was refused: the signed refusal
# must be kept beside it. Earlier days asked /1 only. loop#460 merged 2026-11-19T01:15:23Z, but that day's run had already
# started at 00:35:50Z, ran the old reporter and asked /1 only (its RUN.json lists `history_card/1`, loop-data 8c28a74,
# published 00:36:07Z); the first day a run asked /2 first is 2026-11-20 (loop#575). Days before it are never repaired or
# marked here: a file that was never made is not made up.
FIRST_ASK_REQUIRED_FROM = "2026-11-20"


def check_first_ask(where, d, stem):
    """The history_card/2 ask a plugin refused as derivation_unsupported, kept beside the history_card/1 request that
    followed it, whether or not that was answered. Only for history_card; the kept reply is the plugin's reply holding
    that refusal (the signed answer with its reason and signature members, and the verification saying refusal). The
    signature itself is not checked here, as no answer's is: steps 07 and 12 do that with the node's key."""
    path = d / f"{stem}.{FIRST_ASK}"
    if not path.exists():
        return []
    name = f"{where}: {stem}.{FIRST_ASK}"
    if stem != "history_card":
        return [f"{name} is only kept for history_card"]
    try:
        kept = json.loads(path.read_text(encoding="utf-8"))
        asked = json.loads((d / f"{stem}.request.json").read_text(encoding="utf-8"))
        answer, verification = kept["reply"]["answer"], kept["reply"]["verification"]
        ok = (isinstance(kept, dict) and set(kept) == {"request", "status", "reply"} and kept["status"] == 200
              and kept["request"].get("derivation") == "history_card/2"
              and asked.get("derivation") == "history_card/1"
              and answer.get("reason") == "derivation_unsupported" and isinstance(answer.get("sig"), str) and answer["sig"]
              and isinstance(answer.get("request_digest"), str) and answer["request_digest"]
              and verification.get("state") == "refusal" and verification.get("reason") == "derivation_unsupported")
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        ok = False
    return [] if ok else [f"{name} must be the history_card/2 request and its signed derivation_unsupported refusal, "
                          "beside a history_card/1 request"]


def check_attempt(where, a):
    """One attempt: ATTEMPT naming its own time, peer-key.json, the questions it asked."""
    where = f"{where}/{layout.ATTEMPTS}/{a.name}"
    if not layout.ATTEMPT_NAME.fullmatch(a.name) or not a.is_dir():
        return [f"{where}: not a <YYYYMMDDTHHMMSSZ> attempt directory"]
    errs = []
    allowed = {"ATTEMPT", "peer-key.json"}
    attempt = layout.read_attempt(a) if (a / "ATTEMPT").is_file() else None
    if attempt is None:
        errs.append(f"{where}: ATTEMPT must be one line 'at=<time> by=run pass=<n>' or 'at=<time> by=ask'")
    elif attempt[0] != layout.attempt_time(a.name):
        errs.append(f"{where}: ATTEMPT says at={attempt[0]}, not the directory's time")
    if not (a / "peer-key.json").is_file():
        errs.append(f"{where}: missing peer-key.json")
    asked = 0
    for stem in STEMS:
        files = {f"{stem}.request.json", f"{stem}.verification", f"{stem}.response.json", f"{stem}.absence.txt"}
        allowed |= files | {f"{stem}.{FIRST_ASK}"}
        if any((a / f).exists() for f in files):
            asked += 1
            errs += check_answer(where, a, stem, layout.ATTEMPT_STATES)
        errs += check_first_ask(where, a, stem)
    if not asked:
        errs.append(f"{where}: asks no question")
    extra = sorted(p.name for p in a.iterdir() if p.name not in allowed)
    if extra:
        errs.append(f"{where}: unexpected file(s) {', '.join(extra)}")
    return errs


def check_node(day, node_dir):
    errs = []
    where = f"{day}/{node_dir.name}"
    allowed = {"NODE", "peer-key.json", layout.ATTEMPTS}
    if not (node_dir / "peer-key.json").is_file():
        errs.append(f"{where}: missing peer-key.json")
    root = node_dir / layout.ATTEMPTS
    entries = sorted(root.iterdir()) if root.is_dir() else []
    if not entries:
        errs.append(f"{where}: no {layout.ATTEMPTS}/: every answer is kept with the attempt that got it")
    for a in entries:
        errs += check_attempt(where, a)
    day_answers = layout.answers(node_dir)
    for stem in STEMS:
        allowed |= {f"{stem}.request.json", f"{stem}.verification", f"{stem}.response.json", f"{stem}.absence.txt",
                    f"{stem}.{FIRST_ASK}"}
        errs += check_answer(where, node_dir, stem, STATES)
        errs += check_first_ask(where, node_dir, stem)
        settled_req = node_dir / f"{stem}.request.json"
        if (stem == "history_card" and str(day) >= FIRST_ASK_REQUIRED_FROM and settled_req.is_file()
                and not (node_dir / f"{stem}.{FIRST_ASK}").is_file()):
            try:
                asked_1 = json.loads(settled_req.read_text(encoding="utf-8")).get("derivation") == "history_card/1"
            except (OSError, ValueError, AttributeError):
                asked_1 = False
            if asked_1:
                errs.append(f"{where}: history_card was asked as /1 from {FIRST_ASK_REQUIRED_FROM} on, but "
                            f"{stem}.{FIRST_ASK} (the refused /2 ask) is not kept")
        source = day_answers[stem]["attempt"] or (day_answers[stem]["tried"][0][0] if day_answers[stem]["tried"] else None)
        kept_day = node_dir / f"{stem}.{FIRST_ASK}"
        kept_src = source / f"{stem}.{FIRST_ASK}" if source else None
        if (kept_src is not None and kept_src.is_file()) != kept_day.is_file() or (
                kept_day.is_file() and kept_day.read_bytes() != kept_src.read_bytes()):
            errs.append(f"{where}: {stem}.{FIRST_ASK} is not the one the attempt that counts holds")
        settled = node_dir / f"{stem}.response.json"
        if settled.is_file() and not any(
            (a / f"{stem}.response.json").is_file()
            and (a / f"{stem}.response.json").read_bytes() == settled.read_bytes()
            for a, _ in day_answers[stem]["tried"]
        ):
            errs.append(f"{where}: {stem}.response.json is not the answer of any attempt")
    node = node_dir / "NODE"
    if not node.is_file() or not NODE_LINE.fullmatch(node.read_text(encoding="utf-8").strip()):
        errs.append(f"{where}: NODE must say 'discloses: ...', 'joined, no checkpoint yet' or 'joined, discloses nothing'")
    extra = sorted(p.name for p in node_dir.iterdir() if p.name not in allowed)
    if extra:
        errs.append(f"{where}: unexpected file(s) {', '.join(extra)}")
    return errs


def check_run_deps(day, run):
    """Errors for RUN.json's record of what ran: `dependencies` (every dependency's name, repository and the commit or release
    the run used) or, in a run from before floating dependencies, `versions_lock_sha256`, the digest of the lock it ran under.
    Exactly one; a run's record is never backfilled with today's commits."""
    deps, lock = run.get("dependencies"), run.get("versions_lock_sha256")
    if deps is None:
        if not (isinstance(lock, str) and HEX64.fullmatch(lock)):
            return [f"{day}: RUN.json must carry dependencies (or, from before them, versions_lock_sha256: the 64-hex sha256 of the versions.lock it ran under)"]
        return []
    if "versions_lock_sha256" in run:
        return [f"{day}: RUN.json carries both dependencies and versions_lock_sha256"]
    if not (isinstance(deps, list) and deps):
        return [f"{day}: RUN.json dependencies must be a non-empty list"]
    errs, seen = [], set()
    for d in deps:
        if not (isinstance(d, dict) and sorted(d) == ["name", "repository", "sha"]):
            errs.append(f"{day}: RUN.json dependencies entries are exactly name, repository, sha: {d!r}")
            continue
        n = d["name"]
        if n in seen:
            errs.append(f"{day}: RUN.json dependencies lists {n} twice")
        seen.add(n)
        if not (isinstance(n, str) and check_versions_lock.NAME.fullmatch(n)):
            errs.append(f"{day}: RUN.json dependencies name {n!r} is not a lock name")
        if not (isinstance(d["repository"], str) and check_versions_lock.REPO.fullmatch(d["repository"])):
            errs.append(f"{day}: RUN.json dependencies {n}: repository {d['repository']!r} is not <owner>/<repo>")
        sha = d["sha"]
        if not (isinstance(sha, str) and check_versions_lock.check_ref(sha) is None and not check_versions_lock.is_floating(sha)):
            errs.append(f"{day}: RUN.json dependencies {n}: {sha!r} is neither a full commit SHA nor a released version")
    return errs


def sent_live_until(sent, asked_at):
    """Until when the request `sent` (base64) could be replayed: its own deadline plus the allowance, or None for
    an unsigned one."""
    unread = asked_at + dt.timedelta(seconds=SENT_UNREAD_LIVE_S)
    try:
        request = json.loads(base64.b64decode(sent, validate=True))
        if not isinstance(request, dict):
            return unread
        if "requester_auth" not in request:
            return None
        deadline = dt.datetime.fromisoformat(request["deadline"].replace("Z", "+00:00"))
        return deadline + dt.timedelta(seconds=SENT_LIVE_PAST_DEADLINE_S) if deadline.tzinfo else unread
    except (ValueError, KeyError, TypeError, AttributeError):
        return unread


def sent_expiry(day_dir):
    """The latest time any `sent` in the day's attempts is still live until, or None. Only attempts are read: every
    settled reply is a byte copy of one."""
    latest = None
    for node_dir in (p for p in day_dir.iterdir() if p.is_dir()):
        for a in layout.attempts(node_dir):
            asked_at = dt.datetime.strptime(a.name, "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
            for stem in STEMS:
                for name, keys in ((f"{stem}.response.json", ()), (f"{stem}.{FIRST_ASK}", ("reply",))):
                    try:
                        reply = json.loads((a / name).read_bytes())
                        for k in keys:
                            reply = reply[k]
                        sent = reply["sent"]
                    except (OSError, ValueError, KeyError, TypeError):
                        continue
                    until = sent_live_until(sent, asked_at)
                    if until is not None and (latest is None or until > latest):
                        latest = until
    return latest


def check_day(day_dir, period=layout.Daily, now=None):
    day = day_dir.name
    names = {p.name for p in day_dir.iterdir()}
    if "MISSED" in names:
        if names != {"MISSED"}:
            return [f"{day}: a MISSED day holds nothing else"]
        if not (day_dir / "MISSED").read_text(encoding="utf-8").strip():
            return [f"{day}: MISSED must say why"]
        return []
    if "RUN.json" not in names:
        return [f"{day}: neither RUN.json nor MISSED"]
    errs = []
    try:
        run = json.loads((day_dir / "RUN.json").read_text(encoding="utf-8"))
        asked = run["asked"]
        if not (isinstance(asked, list) and all(isinstance(n, str) for n in asked)):
            raise TypeError("asked is not a list of node ids")
        if run.get("date") != day:
            errs.append(f"{day}: RUN.json date is {run.get('date')}")
        if period is layout.OnDemand and run.get("set") != "ondemand":
            errs.append(f"{day}: RUN.json must say \"set\": \"ondemand\" in the on-demand set")
        elif period is not layout.OnDemand and run.get("set") == "ondemand":
            errs.append(f"{day}: RUN.json is an on-demand run's, not a {period.noun}'s")
        errs += check_run_deps(day, run)
    except (ValueError, KeyError, TypeError) as e:
        return [f"{day}: RUN.json unreadable ({e})"]
    until = sent_expiry(day_dir)
    if until is not None and until >= (now or dt.datetime.now(dt.timezone.utc)):
        errs.append(f"{day}: a reply's sent request is live until {layout.iso(until.astimezone(dt.timezone.utc))}: not publishable yet")
    if "README.md" not in names:
        errs.append(f"{day}: missing README.md")
    nodes = {n for n in names if n not in DAY_FILES}
    for n in sorted(nodes):
        if not (HEX64.fullmatch(n) and (day_dir / n).is_dir()):
            errs.append(f"{day}: unexpected entry {n}")
    if sorted(n for n in nodes if HEX64.fullmatch(n)) != sorted(asked):
        errs.append(f"{day}: node directories do not match RUN.json asked")
    for n in sorted(nodes):
        if HEX64.fullmatch(n) and (day_dir / n).is_dir():
            errs += check_node(day, day_dir / n)
    return errs


def deployed(reporter):
    """Whether reporter.json names a real reporter key, not the placeholder."""
    key = json.loads(reporter.read_text(encoding="utf-8")).get("key_id")
    return isinstance(key, str) and HEX64.fullmatch(key) is not None and key != "0" * 64


def check(root, through=None, reporter=None, period=layout.Daily, now=None):
    errs = []
    days = []
    form = {"daily": "<YYYY-MM-DD>", "rehearsal": "<YYYY-MM-DD>T<HHMM>Z 10-minute slot",
            "ondemand": "<YYYY-MM-DD>T<HHMMSS>Z on-demand run"}[period.set]
    for p in sorted(root.iterdir()) if root.is_dir() else []:
        if p.name in (".gitkeep", "README.md"):
            continue
        if not (p.is_dir() and period.pattern.fullmatch(p.name)):
            errs.append(f"{p.name}: not a {form} directory")
            continue
        days.append(p.name)
        errs += check_day(p, period, now)
    if not days and through is not None and reporter is not None and deployed(reporter):
        errs.append(f"{reporter} names a reporter key, but {root} holds no report")
    if days and through is not None and period.continuous:
        day = period.parse(days[0])
        while day <= through:
            if period.name(day) not in days:
                errs.append(f"{period.name(day)}: no report and no MISSED mark")
            day += period.step
    return errs, days


def main(argv):
    args = argv[1:]
    period = layout.Daily
    if "--set" in args:
        i = args.index("--set")
        if args[i + 1] not in layout.SETS:
            print(f"--set must be one of {', '.join(sorted(layout.SETS))}", file=sys.stderr)
            return 1
        period = layout.SETS[args[i + 1]]
        del args[i:i + 2]
    through = None
    if "--through" in args:
        i = args.index("--through")
        through = period.parse(args[i + 1])
        del args[i:i + 2]
    reporter = None
    if "--reporter" in args:
        i = args.index("--reporter")
        reporter = Path(args[i + 1])
        del args[i:i + 2]
    root = Path(args[0] if args else f"reports/{period.set}")
    errs, days = check(root, through, reporter, period)
    for e in errs:
        print(e, file=sys.stderr)
    if errs:
        return 1
    print(f"{root}: {len(days)} {period.noun}{'' if len(days) == 1 else 's'} ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
