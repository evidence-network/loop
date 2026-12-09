#!/usr/bin/env python3
"""Bring days that were settled without their history_card.first-ask.json into the form check_reports.py asks for (loop#575).

Usage: repair_first_ask.py REPORTS_DIR --from YYYY-MM-DD --to YYYY-MM-DD [--held-dir DIR] [--apply]

From 2026-11-19 a settled history_card/1 request means the reporter asked /2 first and was refused: the signed refusal is
kept beside it (loop#460). Days 2026-11-20 to 2026-11-22 reached the reporter node's checkout settled without that file.
`daily_report.settle` copies it from the attempt that counted (the first that answered, else the first tried); this does
the same for a day already on disk, from the bytes the attempt holds, and asks no node:

- every node of the day that needs the file has it in its counting attempt, and it passes check_reports.check_first_ask:
  the file is copied into the settled node directory;
- any such node lacks it (or holds a refusal that does not check): the whole day is MISSED with the reason. Nothing is
  made up: the day's directory is renamed whole into the held directory (default $LOOP_HELD_DIR or
  ~/.local/share/loop/held), so no byte is lost, and the day holds only its MISSED mark, as the check asks.

Without --apply it only prints what each day would do. Only days of the window are looked at; a day that is already MISSED
or has no RUN.json (still under way) is left alone. Every step can be interrupted and run again: a file is written whole
or not at all (a temporary file renamed into place), and a day renamed into the held directory but not yet MISSED is
finished by the next run. Exit 0 = done (or, without --apply, planned), 1 = refused. Standard library only.
"""
import argparse
import datetime as dt
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_reports  # noqa: E402
import report_layout as layout  # noqa: E402

STEM = "history_card"
FIRST_ASK = check_reports.FIRST_ASK
REQUIRED_FROM = check_reports.FIRST_ASK_REQUIRED_FROM


def write_whole(path, data):
    """Write `data` to `path` all at once: a temporary file beside it, renamed into place."""
    tmp = path.with_name(f".{path.name}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def counting_attempt(node_dir):
    """The attempt `settle` took the day's request from: the first that answered, else the first that asked."""
    a = layout.answers(node_dir)[STEM]
    if a["attempt"] is not None:
        return a["attempt"]
    return a["tried"][0][0] if a["tried"] else None


def node_plan(day, node_dir):
    """What one node needs: None (nothing), ("copy", source, destination) or ("missing", reason)."""
    request = node_dir / f"{STEM}.request.json"
    if not request.is_file() or (node_dir / f"{STEM}.{FIRST_ASK}").exists():
        return None
    try:
        derivation = json.loads(request.read_text(encoding="utf-8")).get("derivation")
    except (OSError, ValueError, AttributeError):
        return ("missing", f"{node_dir.name[:12]}: its history_card request cannot be read")
    if derivation != "history_card/1":
        return None
    attempt = counting_attempt(node_dir)
    source = attempt / f"{STEM}.{FIRST_ASK}" if attempt is not None else None
    if source is None or not source.is_file():
        return ("missing", f"{node_dir.name[:12]}: no attempt kept the refused history_card/2 ask")
    problems = check_reports.check_first_ask(f"{day}/{node_dir.name}", attempt, STEM)
    if problems:
        return ("missing", f"{node_dir.name[:12]}: the kept refusal does not check ({problems[0].split(': ', 1)[-1]})")
    return ("copy", source, node_dir / f"{STEM}.{FIRST_ASK}")


def day_plan(day_dir):
    """("skip", why) | ("copy", [(source, destination)]) | ("missed", reason): the whole day decided before anything changes."""
    if (day_dir / "MISSED").exists():
        return ("skip", "already MISSED")
    if not (day_dir / "RUN.json").exists():
        return ("skip", "no RUN.json (still under way)")
    copies, missing = [], []
    for node_dir in sorted(p for p in day_dir.iterdir() if p.is_dir() and check_reports.HEX64.fullmatch(p.name)):
        plan = node_plan(day_dir.name, node_dir)
        if plan is None:
            continue
        if plan[0] == "copy":
            copies.append(plan[1:])
        else:
            missing.append(plan[1])
    if missing:
        return ("missed", f"no report for {day_dir.name}: the refused history_card/2 ask the day's history_card/1 request "
                          f"needs was not kept ({'; '.join(missing)})")
    return ("copy", copies) if copies else ("skip", "nothing to repair")


def mark_missed(reports, day, reason, held_dir):
    """Rename the day into the held directory, then give its place the MISSED mark. Either step may be interrupted."""
    day_dir, held = reports / day, held_dir / day
    if day_dir.exists():
        if held.exists():
            raise SystemExit(f"{held} exists: not overwriting it; look at it, then remove or move it")
        held_dir.mkdir(parents=True, exist_ok=True)
        os.rename(day_dir, held)
    elif not held.exists():
        raise SystemExit(f"{day}: neither the day nor its held copy exists")
    tmp = reports / f".{day}.tmp"
    if tmp.exists():
        for p in tmp.iterdir():
            p.unlink()
        tmp.rmdir()
    tmp.mkdir()
    (tmp / "MISSED").write_text(reason + "\n", encoding="utf-8")
    os.rename(tmp, day_dir)


def window(first, last):
    day = dt.date.fromisoformat(first)
    while day <= dt.date.fromisoformat(last):
        yield day.isoformat()
        day += dt.timedelta(days=1)


def main(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("reports")
    p.add_argument("--from", dest="first", required=True)
    p.add_argument("--to", dest="last", required=True)
    p.add_argument("--held-dir", default=os.environ.get("LOOP_HELD_DIR") or str(Path.home() / ".local/share/loop/held"))
    p.add_argument("--apply", action="store_true")
    args = p.parse_args(argv[1:])
    reports, held_dir = Path(args.reports), Path(args.held_dir)
    for d in (args.first, args.last):
        if not layout.Daily.pattern.fullmatch(d):
            print(f"{d} is not a <YYYY-MM-DD> day", file=sys.stderr)
            return 1
    if args.first < REQUIRED_FROM:
        print(f"--from {args.first} is before {REQUIRED_FROM}, the first day that needs a kept first ask", file=sys.stderr)
        return 1
    for day in window(args.first, args.last):
        day_dir = reports / day
        if not day_dir.is_dir():
            if (held_dir / day).is_dir():
                print(f"{day}: renamed into {held_dir}; MISSED mark {'written' if args.apply else 'to write'}")
                if args.apply:
                    # An earlier run renamed the day aside before it could write the mark: decide again from the held bytes,
                    # so the reason names the node the way an uninterrupted run would have.
                    kind, why = day_plan(held_dir / day)
                    mark_missed(reports, day, why if kind == "missed" else
                                f"no report for {day}: the refused history_card/2 ask the day's history_card/1 request "
                                "needs was not kept", held_dir)
            else:
                print(f"{day}: no such day")
            continue
        kind, what = day_plan(day_dir)
        if kind == "skip":
            print(f"{day}: left alone, {what}")
        elif kind == "copy":
            for source, dest in what:
                print(f"{day}: copy {source.relative_to(reports)} -> {dest.relative_to(reports)}")
                if args.apply:
                    write_whole(dest, source.read_bytes())
        else:
            print(f"{day}: MISSED, {what}; the day moves whole to {held_dir / day}")
            if args.apply:
                mark_missed(reports, day, what, held_dir)
    if not args.apply:
        print("dry run: nothing changed (--apply does it)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
