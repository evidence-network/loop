#!/usr/bin/env python3
"""The live harvest (evidence-network/loop#309): turn one live_daily.sh run on the lab host into a data-only pull request.

  scripts/live_harvest.py [--name NAME] [--from-dir DIR] [--auto-merge]

Run it on the operator's Mac from a clone of this repository (any branch; the work happens in a temporary worktree at
origin/main, so the clone is left as it is). In order:

  1. fetch the run's NAME.tgz, NAME.tgz.sha256 and NAME.json from the lab host over `gcloud compute scp` (LIVE_HARVEST_VM,
     LIVE_HARVEST_ZONE, LIVE_HARVEST_REMOTE_DIR; NAME defaults to the newest run record there) into a fresh directory, or
     take them from --from-dir; check the tgz against its .sha256 and unpack it into a fresh directory (only
     findings/NAME/, no link, no member outside it)
  2. re-run check_no_preimages.py, check_personal_data.py and steps/finding.py check on what was unpacked
  3. a GitHub release live-NAME on the repository carries the three files: the proof bytes live there, not on main
     When the run record says the Goose pass ran (goose.status "ran"), the same tgz holds findings/goose/<date>-live
     as well; it is unpacked, checked and committed beside the Mesh findings (no baseline moves for it). Its proof bytes
     are a second asset of the same release, <date>-live.tgz (steps/finding.py wants the asset named for the directory)
  4. a branch live-harvest/NAME from origin/main takes findings/NAME holding only each step's finding.json (its proof is
     named there by sha256), run.json, deps.json, index.md and proof-archive.json (the release asset and its digest), and the
     privacy checks run again over exactly what is committed
  5. ecosystem_gate.py update moves baseline/live.json only if the run passes it, and only if the run paid its exchange;
     a regression, or a refused payment, commits the findings and leaves the baseline untouched
  6. commit (signed off), push, open the pull request. Until nodes/ stops listing lab-2's unranged `checkpoints` (loop#689),
     its body also says how large that answer was, from step 12's proof, and whether the signed policy still lists it.
     The pull request is data only (.github/harvest_allowlist.py checks
     it in CI) and a human merges it. --auto-merge arms GitHub's auto-merge (it waits for the required checks, it is not
     a bypass) and is refused unless the diff passes that allowlist and the baseline moved cleanly. It stays off until
     Steven has said yes (loop#309).

Exit: 0 the pull request is open and the baseline moved; 1 it is open and the baseline did not move (a regression or a refused
payment); 2 usage or setup; 4 the clone, the branch or the release is not clean to start; 5 the fetch failed or the tgz does
not match its digest; 6 the archive or the findings are malformed; 7 a privacy check hit (nothing is published). Each refusal
prints one line "live_harvest: <reason>". Needs git, gh, python3, and gcloud unless --from-dir.
"""
import argparse
import hashlib
import importlib.machinery
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME_RE = re.compile(r"\d{4}-\d\d-\d\d-live-[1-9][0-9]*")
GOOSE_RE = re.compile(r"\d{4}-\d\d-\d\d-live")  # findings/goose/<name>: the Goose run the same live_daily.sh run made (loop#363)
# lab-2's unranged `checkpoints` answer nears the plugin's cap (loop#689): its pull request #698 takes the subject out of
# nodes/ and merges once the node's signed policy has dropped it. Every harvest says where that stands until then.
CAP_NODE = "stevenmih-2"
CAP_NODE_ID = "91abddbcdf24bfa5920edb467fa125a4506f8a7bad204880b68f92675f62e2d9"
CAP_BYTES, CAP_WARN = 1024 * 1024, 1_030_000


def answer_bytes(node):
    """The size of the node's verified unranged `checkpoints` answer in step 12's proof, or None. The plugin caps the
    answer alone, not the reply that carries it (request_digest, verification, held)."""
    for attempt in sorted((node / "attempts").glob("*")):
        try:
            request = json.loads((attempt / "checkpoints.request.json").read_text())
            state = (attempt / "checkpoints.verification").read_text().split()
            if "checkpoints" in request["subject"] and state[0] == "verified" and "listed_key=match" in state:
                answer = json.loads((attempt / "checkpoints.response.json").read_bytes())["answer"]
                return len(json.dumps(answer, separators=(",", ":"), ensure_ascii=False).encode())
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
    return None


def signed_answers(node, entry):
    """What the node's signed policy answers a stranger, from the commitment join returned in step 12's proof; None
    unless it verifies under the listed key for the listed node (step 12 keeps the pair before it checks it)."""
    try:
        loader = importlib.machinery.SourceFileLoader("step12_join", str(ROOT / "steps" / "12-join"))
        step12 = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(step12)
        doc = json.loads((node / "commitment.json").read_text())
        policy = (node / "disclosure-policy.json").read_bytes()
        errs, notes = step12.check_commitment_.verify(doc, lambda uri: policy)
        if errs or notes or doc.get("key_id") != entry["key_id"] or doc.get("node_id") != entry["node_id"]:
            return None
        terms = step12.signed_terms(doc, policy)
        return terms and terms["stranger_safe"]
    except Exception:  # a report line never costs the harvest
        return None


def cap_line(full, entry):
    """The pull request's line on lab-2's `checkpoints` answer, or "" once nodes/ no longer lists it (#698 merged)."""
    if "checkpoints" not in entry.get("disclosure", {}).get("stranger_safe", []):
        return ""
    node = full / "12-join" / CAP_NODE
    size, answers = answer_bytes(node), signed_answers(node, entry)
    line = f"- {CAP_NODE} `checkpoints` answer (loop#689): "
    line += "size not measured" if size is None else f"{size} of {CAP_BYTES} bytes"
    dropped = answers is not None and "checkpoints" not in answers
    if size is not None and size >= CAP_WARN:
        line += f"; **at or above {CAP_WARN}**"
        if not dropped:
            line += " (#698 merges when the node's policy drops it)"
    if answers is None:
        line += "; signed policy not measured"
    elif dropped:
        line += "; **its signed policy no longer lists `checkpoints`"
        left = [x for x in entry["disclosure"]["stranger_safe"] if x != "checkpoints"]
        # #698 only takes `checkpoints` out: any other difference would still fail step 12 after it.
        line += ": merge #698**" if sorted(left) == sorted(answers) else ", and differs from nodes/ in more than that: see step 12 before #698**"
    return line + ".\n"


class Refuse(Exception):
    def __init__(self, code, reason):
        super().__init__(reason)
        self.code = code


def run(*cmd, cwd=None, check=True, **kw):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, **kw)
    if check and p.returncode != 0:
        raise Refuse(4, f"{' '.join(cmd[:3])} failed: {(p.stderr or p.stdout).strip()[:300]}")
    return p


def run_key(name):
    """(date, N) of a <date>-live-<N> name: live-10 is newer than live-9."""
    m = NAME_RE.fullmatch(name)
    return (name[:10], int(name.rsplit("-", 1)[1])) if m else ("", 0)


def iap():
    """`--tunnel-through-iap` when LIVE_HARVEST_IAP is set (the Actions run reaches the host only through IAP)."""
    return ["--tunnel-through-iap"] if os.environ.get("LIVE_HARVEST_IAP") else []


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def fetch(args, dest):
    """NAME and the directory holding NAME.tgz, NAME.tgz.sha256 and NAME.json."""
    if args.from_dir:
        src = Path(args.from_dir)
        names = sorted((p.stem for p in src.glob("*.json") if NAME_RE.fullmatch(p.stem)), key=run_key)
        name = args.name or (names[-1] if names else "")
        if not name:
            raise Refuse(5, f"no run record in {src}")
    else:
        vm, zone, remote = (os.environ.get(k) for k in ("LIVE_HARVEST_VM", "LIVE_HARVEST_ZONE", "LIVE_HARVEST_REMOTE_DIR"))
        if not (vm and zone and remote):
            raise Refuse(2, "set LIVE_HARVEST_VM, LIVE_HARVEST_ZONE and LIVE_HARVEST_REMOTE_DIR (or use --from-dir)")
        name = args.name
        if not name:
            ls = run("gcloud", "compute", "ssh", vm, "--zone", zone, *iap(), "--command", f"ls -1 {remote}", check=False)
            if ls.returncode != 0:
                raise Refuse(5, f"listing {remote} on {vm} failed: {ls.stderr.strip()[:200]}")
            names = sorted((f[:-5] for f in ls.stdout.split() if NAME_RE.fullmatch(f[:-5]) and f.endswith(".json")), key=run_key)
            if not names:
                raise Refuse(5, f"no run record in {remote} on {vm}")
            name = names[-1]
        if not NAME_RE.fullmatch(name):
            raise Refuse(2, f"{name!r} is not a <date>-live-<N> run name")
        for ext in (".tgz", ".tgz.sha256", ".json"):
            p = run("gcloud", "compute", "scp", "--zone", zone, *iap(), f"{vm}:{remote}/{name}{ext}", str(dest / (name + ext)), check=False)
            if p.returncode != 0:
                raise Refuse(5, f"fetching {name}{ext} failed: {p.stderr.strip()[:200]}")
        return name, dest
    if not NAME_RE.fullmatch(name):
        raise Refuse(2, f"{name!r} is not a <date>-live-<N> run name")
    for ext in (".tgz", ".tgz.sha256", ".json"):
        if not (src / (name + ext)).is_file():
            raise Refuse(5, f"{src / (name + ext)} is missing")
        shutil.copy2(src / (name + ext), dest / (name + ext))
    return name, dest


# The privacy scans skip paths named like these (a scanned tree's .git, tests/ ...), so nothing under them is published.
SKIPPED_BY_SCANS = {".git", "node_modules", "__pycache__"}
STEP_DIR = re.compile(r"\d{2}-[a-z][a-z0-9-]*")


def allowed_member(member, prefix):
    """prefix itself, prefix/run.json, prefix/index.md, prefix/deps.json (the run's dependency snapshot: the commits it built
    from, which the baseline and every finding's pinned entries are checked against), or anything inside prefix/<NN-step>/ the scans read."""
    if member == prefix:
        return True
    parts = Path(member).parts
    if ".." in parts or not member.startswith(prefix + "/") or SKIPPED_BY_SCANS.intersection(parts):
        return False
    rest = parts[len(Path(prefix).parts):]
    return bool(rest) and (rest in (("run.json",), ("index.md",), ("deps.json",)) or STEP_DIR.fullmatch(rest[0]) is not None)


SAFE_COMPONENT = re.compile(r"[A-Za-z0-9._-]{1,64}")


def safe_goose_name(n):
    """A plain path component that may name a findings/goose/ directory in a run's tgz."""
    return isinstance(n, str) and SAFE_COMPONENT.fullmatch(n) is not None and n not in (".", "..")


def extract(tgz, label, prefixes, into, optional=(), any_goose=False):
    """Unpack tgz (members only under one of prefixes/, plain files and directories) into `into`; Refuse(6) on anything
    else, or when a prefix is not in it. `optional` prefixes are allowed but not required (the run's tgz may carry the Goose
    directory beside the Mesh one; a caller that wants only the Mesh run still unpacks it whole). Returns each prefix's directory."""
    try:
        with tarfile.open(tgz, "r:gz") as tar:
            for m in tar.getmembers():
                if not (m.isfile() or m.isdir()) or not (any(allowed_member(m.name, p) for p in (*prefixes, *optional)) or (any_goose and goose_member(m.name, m.isdir()))):
                    raise Refuse(6, f"{label} has a member that is not {' or '.join(prefixes)}/<NN-step>/..., run.json or "
                                    f"index.md (or is not a plain file): {m.name}")
            tar.extractall(into, filter="data")
    except (tarfile.TarError, OSError) as e:
        raise Refuse(6, f"{label} cannot be unpacked: {e}")
    for prefix in prefixes:
        if not (into / prefix).is_dir():
            raise Refuse(6, f"{label} holds no {prefix}/")
    return [into / p for p in prefixes]


def goose_candidates(record):
    """The findings/goose/ names the tgz may carry: this run's <date>-live, and the record's own goose.name when it is a
    plain path component (even a malformed one: the Goose part is left out then, not the whole harvest)."""
    names = [f"{record['name'][:10]}-live"]
    g = record.get("goose")
    raw = g.get("name") if isinstance(g, dict) else None
    if safe_goose_name(raw) and raw not in names:
        names.append(raw)
    return names


def goose_member(member, is_dir):
    """A member of some findings/goose/<plain name>/ directory of the run's tgz, by the same rule as any run directory
    (the name itself only as a directory: a file there would hide from the scans)."""
    parts = Path(member).parts
    return len(parts) >= 3 and parts[:2] == ("findings", "goose") and safe_goose_name(parts[2]) \
        and (len(parts) > 3 or is_dir) and allowed_member(member, "/".join(parts[:3]))


def unpack(name, files, into, goose=()):
    """(the run's directory, {name: directory} of each candidate Goose directory the tgz holds)."""
    want = files / f"{name}.tgz"
    digest = (files / f"{name}.tgz.sha256").read_text().split()
    if not digest or digest[0] != sha256(want):
        raise Refuse(5, f"{name}.tgz does not match {name}.tgz.sha256")
    # The Goose directory is optional: a record that names it while the tgz lacks it costs the Goose part only.
    mesh = extract(want, f"{name}.tgz", [f"findings/{name}"], into, [f"findings/goose/{g}" for g in goose])[0]
    found = {}
    for g in goose:
        gdir = into / "findings" / "goose" / g
        if gdir.exists() and not gdir.is_dir():
            # the tgz is published whole: a file where the directory belongs would skip the Goose scans
            raise Refuse(6, f"{name}.tgz holds findings/goose/{g} as a file, not a directory")
        if gdir.is_dir():
            found[g] = gdir
    return mesh, found


def goose_name(record):
    """The Goose run's name when the run record says the pass ran, else None."""
    g = record.get("goose")
    if not isinstance(g, dict) or g.get("status") != "ran":
        return None
    if not (isinstance(g.get("name"), str) and GOOSE_RE.fullmatch(g["name"]) and g["name"][:10] == record["name"][:10]):
        raise Refuse(6, "the run record's goose.name is not this run's <date>-live")
    return g["name"]


def privacy(tree, where, code, findings=True):
    """The checks are `code`'s (the worktree at origin/main), never the operator's clone, which may be on any branch."""
    for tool in ("check_no_preimages.py", "check_personal_data.py"):
        p = run(sys.executable, "-B", str(code / "scripts" / tool), str(tree), check=False)
        if p.returncode != 0:
            raise Refuse(7, f"{tool} flagged {where}: {(p.stdout + p.stderr).strip()[:300]}")
    p = run(sys.executable, "-B", str(code / "steps" / "finding.py"), "check", str(tree), check=False) if findings else None
    if p is not None and p.returncode != 0:
        raise Refuse(6, f"steps/finding.py check refused {where}: {p.stderr.strip()[:300]}")


def goose_lines(record):
    """The pull request's lines for a Goose pass that failed (a red one, whatever the day before said) and for what the
    pass said about the nodes' stores (scripts/goose_renew.py)."""
    g = record.get("goose") or {}
    out = f"- Goose run: RED: {g.get('reason')}\n" if g.get("status") == "failed" else ""
    r = g.get("renew")
    if r and r.get("status") != "nothing":
        out += f"- Goose stores ({r['mode']}): {r['status']}: {'; '.join(r['lines'])}\n"
    return out


def goose_archive(goose_full, gname, dest):
    """dest/<gname>.tgz holding only findings/goose/<gname> (as the run's tgz held it); its sha256."""
    path = dest / f"{gname}.tgz"
    with tarfile.open(path, "w:gz") as t:
        t.add(goose_full, arcname=f"findings/goose/{gname}")
    return path, sha256(path)


def slim(full, dest, name, url, digest, record=None):
    """dest = full's finding.json files, run.json, index.md and the proof-archive.json naming the release asset.

    The run record (NAME.json, which only the release holds) carries what the pull request must show too: the exchange,
    with each asker's HTTP status, and the circulation outcome (loop#384); they are added to the copied run.json."""
    dest.mkdir(parents=True)
    for step in sorted(p for p in full.iterdir() if p.is_dir()):
        if not (step / "finding.json").is_file():
            raise Refuse(6, f"{step.name} has no finding.json")
        (dest / step.name).mkdir()
        shutil.copy2(step / "finding.json", dest / step.name / "finding.json")
    for extra in ("run.json", "index.md", "deps.json"):
        if (full / extra).is_file():
            shutil.copy2(full / extra, dest / extra)
    if record is not None and (dest / "run.json").is_file():
        run_json = json.loads((dest / "run.json").read_text())
        if isinstance(run_json, dict):
            run_json["exchange"] = record["exchange"]
            if "circulate" in record:
                run_json["circulate"] = record["circulate"]
            (dest / "run.json").write_text(json.dumps(run_json, indent=2, sort_keys=True) + "\n")
    (dest / "proof-archive.json").write_text(
        json.dumps({"asset": f"{name}.tgz", "sha256": digest, "url": url}, indent=2, sort_keys=True) + "\n")


def main(argv):
    ap = argparse.ArgumentParser(prog="live_harvest.py")
    ap.add_argument("--name")
    ap.add_argument("--from-dir")
    ap.add_argument("--auto-merge", action="store_true")
    args = ap.parse_args(argv)
    work = Path(tempfile.mkdtemp(prefix="live-harvest-"))
    wt = work / "wt"
    try:
        return harvest(args, work, wt)
    except Refuse as r:
        print(f"live_harvest: {r}", file=sys.stderr)
        return r.code
    except FileNotFoundError as e:
        print(f"live_harvest: a needed program is missing: {e}", file=sys.stderr)
        return 2
    except (ValueError, OSError, TypeError, KeyError, AttributeError) as e:
        print(f"live_harvest: malformed input: {e!r}", file=sys.stderr)
        return 6
    finally:
        run("git", "worktree", "remove", "--force", str(wt), cwd=ROOT, check=False)
        if getattr(args, "local_branch", None):  # made here and never pushed: a rerun must find none
            run("git", "branch", "-D", args.local_branch, cwd=ROOT, check=False)
        shutil.rmtree(work, ignore_errors=True)


def harvest(args, work, wt):
    repo = os.environ.get("LIVE_HARVEST_REPO", "evidence-network/loop")
    files = work / "files"
    files.mkdir()
    name, files = fetch(args, files)
    record = json.loads((files / f"{name}.json").read_text())
    if not (isinstance(record, dict) and isinstance(record.get("exchange"), dict) and isinstance(record.get("steps"), dict)
            and record.get("name") == name):
        raise Refuse(6, f"{name}.json is not a run record")
    # A Goose problem (loop#363) costs the Goose part of this harvest only, never the Mesh findings or the baseline: the
    # reason goes in the pull request. A privacy hit anywhere in the tgz still refuses everything, since the whole tgz is published.
    goose_skipped = None
    try:
        gname = goose_name(record)
    except Refuse as r:
        gname, goose_skipped = None, str(r)
    full, goose_dirs = unpack(name, files, work / "unpacked", goose_candidates(record))
    goose_full = goose_dirs.get(gname) if gname else None
    if gname and goose_full is None:
        gname, goose_skipped = None, f"the run record names findings/goose/{gname}, but the tgz holds none"
    if goose_dirs and not gname and not goose_skipped:
        goose_skipped = "the run record does not say the Goose pass ran, though the tgz holds a Goose directory"
    paid = record["exchange"].get("paid") is True
    digest = sha256(files / f"{name}.tgz")

    run("git", "fetch", "-q", "origin", "main", cwd=ROOT)
    branch = f"live-harvest/{name}"
    if run("git", "ls-remote", "--heads", "origin", branch, cwd=ROOT).stdout.strip():
        raise Refuse(4, f"origin already has {branch}")
    run("git", "worktree", "add", "-q", "--detach", str(wt), "origin/main", cwd=ROOT)
    privacy(full, f"{name} as unpacked", wt)
    for g, d in goose_dirs.items():  # the whole tgz is published: scan every Goose directory in it, used or not
        privacy(d, f"findings/goose/{g} as unpacked", wt, findings=False)
    if goose_full is not None:
        try:
            privacy(goose_full, f"findings/goose/{gname} as unpacked", wt)
        except Refuse as r:
            if r.code == 7:  # the whole tgz is published, so a privacy hit anywhere in it refuses everything
                raise
            gname, goose_skipped = None, str(r)
    privacy(files / f"{name}.json", f"{name}.json", wt, findings=False)  # it goes on the release too
    if (wt / "findings" / name).exists():
        raise Refuse(4, f"findings/{name} is already on origin/main")
    if gname and (wt / "findings" / "goose" / gname).exists():
        # e.g. a manual `goose.sh run` landed the same day's name first (its -live dir is unpaid): keep the Mesh harvest
        gname, goose_skipped = None, f"findings/goose/{gname} is already on origin/main"
    tag = f"live-{name}"
    if run("gh", "release", "view", tag, "--repo", repo, check=False).returncode == 0:
        raise Refuse(4, f"release {tag} exists on {repo}: remove it by hand if no pull request holds it")

    url = f"https://github.com/{repo}/releases/download/{tag}/{name}.tgz"
    slim(full, wt / "findings" / name, name, url, digest, record)
    privacy(wt / "findings" / name, f"findings/{name} as committed", wt)
    if gname:
        goose_tgz, goose_digest = goose_archive(goose_full, gname, files)
        goose_url = f"https://github.com/{repo}/releases/download/{tag}/{gname}.tgz"
        gdest = wt / "findings" / "goose" / gname
        try:
            slim(goose_full, gdest, gname, goose_url, goose_digest)
            privacy(gdest, f"findings/goose/{gname} as committed", wt)
        except Refuse as r:
            if r.code == 7:  # a privacy hit is never traded away
                raise
            shutil.rmtree(gdest, ignore_errors=True)
            gname, goose_skipped = None, str(r)

    # The worktree's own gate: its ROOT is the worktree, so the findings and the versions.lock are origin/main's.
    gate_cmd = [sys.executable, "-B", str(wt / "scripts" / "ecosystem_gate.py"), "update", "--ecosystem", "mesh",
                "--findings", str(wt / "findings" / name)]
    if paid:
        gate = run(*gate_cmd, "--baseline", str(wt / "baseline" / "live.json"), check=False)
        refused_only = False
    else:
        # No paid exchange: step 06 is NOT_CHECKED, so the baseline never moves; the gate still judges the other steps on a copy.
        copy = work / "baseline-copy.json"
        shutil.copy2(wt / "baseline" / "live.json", copy)
        gate = run(*gate_cmd, "--baseline", str(copy), check=False)
        others = [l for l in (gate.stderr + gate.stdout).splitlines() if l.strip() and l.strip() != "mesh step 06: PASS -> NOT_CHECKED"]
        refused_only = gate.returncode != 0 and not others
    moved = gate.returncode == 0 and paid
    if moved:
        verdict = "the baseline moved to this run"
    elif not paid and (gate.returncode == 0 or refused_only):
        verdict = "the run's payment was refused (06 NOT_CHECKED), so the baseline did not move; no other step regressed"
    else:
        verdict = "REGRESSION: " + (gate.stderr or gate.stdout).strip()

    paths = [f"findings/{name}"] + ([f"findings/goose/{gname}"] if gname else []) + (["baseline/live.json"] if moved else [])
    run("git", "add", "--", *paths, cwd=wt)
    run("git", "checkout", "-q", "-b", branch, cwd=wt)
    args.local_branch = branch
    run("git", "commit", "-q", "-s", "-m", f"data: live harvest {name}", cwd=wt)
    ok = run(sys.executable, "-B", str(wt / ".github" / "harvest_allowlist.py"), "origin/main", "HEAD", cwd=wt, check=False)
    if ok.returncode != 0:
        raise Refuse(6, f"the harvest commit fails its own allowlist: {ok.stderr.strip()[:300]}")

    notes = work / "notes.md"
    notes.write_text(f"Release asset (the proof bytes): {url}\nsha256 {digest}\n")
    assets = [files / f"{name}.tgz", files / f"{name}.tgz.sha256", files / f"{name}.json"] + ([goose_tgz] if gname else [])
    run("gh", "release", "create", tag, *map(str, assets), "--repo", repo, "--title", f"Live run {name}", "--notes-file", str(notes))
    run("git", "push", "-q", "origin", branch, cwd=wt)
    args.local_branch = None  # pushed: the branch is the PR's
    steps = ", ".join(f"{k} {v}" for k, v in sorted(record.get("steps", {}).items()))
    try:
        cap = cap_line(full, json.loads((wt / "nodes" / f"{CAP_NODE_ID}.json").read_text()))
    except (OSError, ValueError, TypeError, AttributeError):
        cap = ""  # no such entry: nothing to say
    body = work / "body.md"
    body.write_text(
        f"Data-only harvest of live run `{name}` (loop#309).\n\n"
        f"- Steps: {steps}\n- Gate: {verdict}\n- Proof bytes: [{name}.tgz]({url}) (sha256 `{digest}`); "
        f"`findings/{name}/proof-archive.json` pins it, and `steps/finding.py check` accepts the digest-only layout.\n"
        + cap
        + (f"- Goose run (loop#363): NOT harvested: {goose_skipped}. The Mesh findings are unaffected.\n" if goose_skipped else "")
        + (f"- Goose run (loop#363): `findings/goose/{gname}`, step 06 {record['goose'].get('step_06')}; its proof bytes are the release asset "
           f"[{gname}.tgz]({goose_url}) (sha256 `{goose_digest}`), and no baseline moves for it.\n" if gname else "")
        + goose_lines(record)
        + "- The diff holds only `findings/<date>-live-<N>/`, `findings/goose/<date>-live/` and `baseline/live.json` (`harvest-allowlist`). "
        "Preimage and personal-data checks ran on the full archive before it was published and on what is committed.\n"
        "- A human merges this pull request until Steven has approved auto-merge.\n")
    pr = run("gh", "pr", "create", "--repo", repo, "--base", "main", "--head", branch, "--title", f"data: live harvest {name}",
             "--body-file", str(body))
    print(pr.stdout.strip())
    if goose_skipped:
        print(f"live_harvest: the Goose part was left out: {goose_skipped}", file=sys.stderr)
    if args.auto_merge:
        if not moved:
            raise Refuse(1, "not arming auto-merge: the baseline did not move")
        run("gh", "pr", "merge", "--repo", repo, "--auto", "--squash", pr.stdout.strip(), check=True)
    return 0 if moved else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
