"""scripts/live_daily.sh (evidence-network/loop#308): the one unattended live run on the lab host.

Each test runs the script in a throwaway clone of a copy of this repository's code (no findings/), whose origin is a
bare repository it was pushed to, so HEAD is origin/main. A stand-in lab.sh records what it was asked, with which
window, and writes a finding per step; stand-in steps 10 and 11 do the same. Nothing here starts a node, pays or
reaches a network. Run: python3 -B -m unittest discover -s tests -v
"""
import calendar
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pgrep_scope  # noqa: E402

sys.path.insert(0, str(ROOT / "scripts"))
import test_deps  # noqa: E402

test_deps.ensure()  # a snapshot of made-up commits unless the runner or CI exported LOOP_DEPS

# The script under test refuses while any lab.sh or loop.sh runs on the host; count only the ones these tests start.
pgrep_scope.scope()
# What the script and the checks it runs read: everything but the findings and the lab.
COPY = ["scripts", "steps", "status", "baseline", "population", "versions.lock", "nodes"]

WRITE_FINDING = r'''
import json, os, sys
sys.path.insert(0, os.environ["STUB_ROOT"] + "/steps")
import finding
step_dir, result = sys.argv[1:3]
os.makedirs(step_dir, exist_ok=True)
nc = [{"what": "stub", "why": "stub", "issue": "evidence-network/loop#193"}] if result == "NOT_CHECKED" else []
open(os.path.join(step_dir, "proof.txt"), "w").write("stub proof\n")
finding.write(step_dir, result=result, population="live", asserts="stub " + os.path.basename(step_dir), pinned=[],
              proof=["proof.txt"], detail=(sys.argv[3:] or ["stub"])[0], not_checked=nc, started="2026-11-01T00:00:00Z")
'''

STUB_LAB = r'''#!/usr/bin/env bash
# A stand-in lab.sh: logs each call with the window it saw, and writes the findings the real subcommand would.
set -u
cmd=$1
pop=$(python3 -c 'import json; print(json.load(open("population/live/population.json")).get("window", {}).get("from", "-"))')
echo "$cmd since=${LOOP_SEALED_SINCE:--} window=$pop out=${LAB_OUT:--} tools=${LOOP_TOOLS:--}" >> "$STUB_LOG"
w() { python3 -B "$STUB_ROOT/write_finding.py" "$LAB_OUT/$1" "$2"; }
case "$cmd" in
  check)
    # STUB_CHECK_SEQ="1,0": the first check exits 1, the next 0 (a roll in between); the last value repeats.
    if [ -n "${STUB_CHECK_SEQ:-}" ]; then
      n=$(cat "$STUB_ROOT/check.n" 2> /dev/null || echo 0); echo $((n + 1)) > "$STUB_ROOT/check.n"
      IFS=, read -r -a seq <<< "$STUB_CHECK_SEQ"; i=$n; [ "$i" -lt "${#seq[@]}" ] || i=$((${#seq[@]} - 1)); exit "${seq[$i]}"
    fi
    exit "${STUB_CHECK_RC:-0}" ;;
  prune-caches) echo "prune-env=$GOMODCACHE $GOCACHE" >> "$STUB_LOG"; sleep "${STUB_PRUNE_SLEEP:-0}"; exit "${STUB_PRUNE_RC:-0}" ;;
  stage) echo "stage-args=$*" >> "$STUB_LOG"; printf 'export LOOP_DEPS=%s\nexport MESH_LLM_BIN=%s/ml-1-cap2/mesh-llm\n' "${LOOP_DEPS:-}" "${LAB_STAGE_DIR:-}"; exit "${STUB_STAGE_RC:-0}" ;;
  put-staged) echo "put-staged-args=$*" >> "$STUB_LOG"; exit "${STUB_PUTSTAGED_RC:-0}" ;;
  roll) echo "roll-args=$* asg_live_env=${ASG_LIVE_ENV:-}" >> "$STUB_LOG"; exit "${STUB_ROLL_RC:-0}" ;;
  running) exit "${STUB_RUNNING_RC:-0}" ;;
  put-src) exit "${STUB_PUTSRC_RC:-0}" ;;
  tools) exit "${STUB_TOOLS_RC:-0}" ;;
  exchange)
    [ -n "${STUB_MARKS:-}" ] && echo "marks-at-exchange=$(ls "$STUB_MARKS" | tr '\n' ' ')" >> "$STUB_LOG"
    [ -n "${STUB_STALL_TO:-}" ] && echo "$STUB_STALL_TO" > "$STUB_ROOT/../now"
    [ -n "${STUB_HANG_EXCHANGE:-}" ] && sleep 60
    mkdir -p "$LAB_DIR/exchange"
    printf 'HTTP/1.1 %s\r\nx-mesh-served-by: x\r\n' "${STUB_PAID:-200 OK}" > "$LAB_DIR/exchange/lab-2.headers.txt"
    printf 'HTTP/1.1 402 Payment Required\r\n' > "$LAB_DIR/exchange/lab-3.headers.txt"
    case "${STUB_PAID:-200 OK}" in 200*) ;; *) exit 22 ;; esac ;;
  admit) [ -n "${STUB_HANG:-}" ] && sleep 60; w 04-admit PASS ;;
  deal) w 05-deal PASS ;;
  bundles) ;;
  settle) w 06-settle PASS ;;
  twins) [ -z "${STUB_COST:-}" ] || echo "$STUB_COST" > "$LAB_DIR/twin-cost.txt"; exit "${STUB_TWINS_RC:-0}" ;;
  dispute)
    [ -n "${STUB_NO_09:-}" ] && exit 3
    day=${LOOP_TWINS_DAY:-}
    [ -n "$day" ] && echo "twin-day=$(cat "$day")" >> "$STUB_LOG"
    if [ -n "$day" ] && ! grep -q '"reason": null' "$day"; then
      python3 -B "$STUB_ROOT/write_finding.py" "$LAB_OUT/09-dispute" NOT_CHECKED "no fresh pair was judged today: stub"
    else w 09-dispute PASS; fi ;;
  loop) for s in 01-seal 02-book 03-advertise 12-join 07-ask; do w $s PASS; done; w 08-verify NOT_CHECKED ;;
  *) echo "stub lab.sh: unexpected $cmd" >&2; exit 9 ;;
esac
'''

STUB_GOOSE = r'''#!/usr/bin/env bash
# A stand-in goose.sh: logs the call with the Mesh window it must no longer see, and writes the findings pay would.
set -u
cmd=$1
pop=$(python3 -c 'import json; print(json.load(open("population/live/population.json")).get("window", {}).get("from", "-"))')
echo "goose-$cmd since=${LOOP_SEALED_SINCE:--} window=$pop in_live_daily=${GOOSE_IN_LIVE_DAILY:--} out=${LAB_OUT:--}" >> "$STUB_LOG"
w() { python3 -B "$STUB_ROOT/write_finding.py" "$LAB_OUT/$1" "$2"; }
case "$cmd" in
  pay)
    [ -n "${STUB_GOOSE_HANG:-}" ] && sleep 60
    [ -n "${STUB_GOOSE_RENEW_FILE:-}" ] && cp "$STUB_GOOSE_RENEW_FILE" "$LAB_DIR/run/goose-renew.json"
    [ -n "${STUB_GOOSE_RENEW:-}" ] && echo "$STUB_GOOSE_RENEW" > "$LAB_DIR/run/goose-renew.json"
    [ -n "${STUB_GOOSE_REFUSED:-}" ] && echo "goose_live: payment refused: lab-1 has 1 pending payment(s): the lab is not idle" >&2
    [ -n "${STUB_GOOSE_NONE:-}" ] && exit 2
    for s in 01-seal 02-book 03-advertise 07-ask; do w $s PASS; done
    w 06-settle "${STUB_GOOSE_06:-PASS}"
    [ -n "${STUB_GOOSE_LEAK:-}" ] && echo "token stub-invite-token-0123456789" > "$LAB_OUT/06-settle/leak.txt"
    exit "${STUB_GOOSE_RC:-0}" ;;
  *) echo "stub goose.sh: unexpected $cmd" >&2; exit 9 ;;
esac
'''

STUB_STEP = r'''#!/usr/bin/env bash
out=$4
echo "$(basename "$0") since=${LOOP_SEALED_SINCE:--}" >> "$STUB_LOG"
[ "${out##*/}" = 11-report ] && [ -n "${STUB_SLEEP_11:-}" ] && sleep "$STUB_SLEEP_11"
python3 -B "$STUB_ROOT/write_finding.py" "$out" PASS
'''


def git(*args, cwd):
    # No background gc: a commit of a checkout this size starts one, and it repacks the objects while the next clone copies them.
    r = subprocess.run(["git", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args], cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:  # say why: a bare CalledProcessError hides git's message
        raise AssertionError(f"git {' '.join(args[:4])} exited {r.returncode} in {cwd}: {r.stderr.strip()[:400]}")
    return r.stdout.strip()


def copy_checkout(root, dest, names=COPY):
    """Copy `names` of the checkout at root into dest, without __pycache__: tests running in parallel write it while
    this copy and the git commands after it read the tree (loop#580)."""
    for name in names:
        if (root / name).is_dir():
            shutil.copytree(root / name, dest / name, ignore=shutil.ignore_patterns("__pycache__"))
        else:
            shutil.copy2(root / name, dest / name)


class CopyCheckoutTest(unittest.TestCase):
    def test_pycache_does_not_reach_the_scratch_repo(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, dest = Path(tmp) / "root", Path(tmp) / "dest"
            (root / "scripts" / "__pycache__").mkdir(parents=True)
            (root / "scripts" / "__pycache__" / "sentinel.pyc").write_bytes(b"x")
            (root / "scripts" / "a.py").write_text("")
            dest.mkdir()
            copy_checkout(root, dest, ["scripts"])
            self.assertEqual([p.relative_to(dest).as_posix() for p in sorted(dest.rglob("*"))], ["scripts", "scripts/a.py"])


class LiveDailyTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="live-daily-"))
        src = self.tmp / "src"
        src.mkdir()
        copy_checkout(ROOT, src)
        git("init", "-q", "-b", "main", cwd=src)
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "add", ".", cwd=src)
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "copy", cwd=src)
        git("clone", "-q", "--bare", str(src), str(self.tmp / "origin.git"), cwd=self.tmp)
        self.clone = self.tmp / "clone"
        git("clone", "-q", str(self.tmp / "origin.git"), str(self.clone), cwd=self.tmp)
        (self.clone / "findings").mkdir()
        self.lab = self.tmp / "lab"
        (self.lab / "run").mkdir(parents=True)
        stubs = self.tmp / "stubs"
        (stubs / "steps").mkdir(parents=True)
        (stubs / "write_finding.py").write_text(WRITE_FINDING.replace('os.environ["STUB_ROOT"] + "/steps"',
                                                                      repr(str(self.clone / "steps"))))
        (stubs / "lab.sh").write_text(STUB_LAB)
        (stubs / "goose.sh").write_text(STUB_GOOSE)
        (stubs / "goose.sh").chmod(0o755)
        for s in ("10-judge", "11-report"):
            (stubs / "steps" / s).write_text(STUB_STEP)
        (stubs / "circulate").write_text('#!/usr/bin/env bash\necho "circulate" >> "$STUB_LOG"\n'
                                         'echo \'{"action": "sent", "amount_msat": 1500}\'\n')
        (stubs / "circulate").chmod(0o755)
        for f in [stubs / "lab.sh", stubs / "steps" / "10-judge", stubs / "steps" / "11-report"]:
            f.chmod(0o755)
        self.log = self.tmp / "calls.log"
        self.env = dict(os.environ, LAB_DIR=str(self.lab), LIVE_LAB_SH=str(stubs / "lab.sh"), LIVE_GOOSE_SH=str(stubs / "goose.sh"),
                        LIVE_STEPS_DIR=str(stubs / "steps"), LIVE_CHECKPOINT_WAIT="0", STUB_LOG=str(self.log),
                        STUB_ROOT=str(stubs), LIVE_OUT_DIR=str(self.lab / "out"),
                        LIVE_TOOLS=str(self.lab / "tools"), LIVE_CIRCULATE=str(stubs / "circulate"))
        self.env.pop("LOOP_LIVE_ENV", None)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_daily(self, *args, **env):
        return subprocess.run(["bash", str(self.clone / "scripts" / "live_daily.sh"), *args], cwd=self.clone,
                              env={**self.env, **env}, capture_output=True, text=True, timeout=600)

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def day(self):
        return time.strftime("%Y-%m-%d", time.gmtime())

    def assert_untouched(self):
        self.assertFalse((self.lab / "run" / "LIVE_RUN").exists())
        # Untracked files count: a run leaves no findings in the clone, or the next run's clone is dirty.
        self.assertEqual(git("status", "--porcelain", cwd=self.clone), "")

    def packed(self, name):
        """The run's findings directory, unpacked from its tgz into a fresh directory."""
        dest = Path(tempfile.mkdtemp(dir=self.tmp))
        subprocess.run(["tar", "xzf", str(self.lab / "out" / f"{name}.tgz"), "-C", str(dest)], check=True)
        return dest / "findings" / name

    def packed_goose(self, name, gname):
        dest = Path(tempfile.mkdtemp(dir=self.tmp))
        subprocess.run(["tar", "xzf", str(self.lab / "out" / f"{name}.tgz"), "-C", str(dest)], check=True)
        return dest / "findings" / "goose" / gname

    def record(self, name):
        return json.loads((self.lab / "out" / f"{name}.json").read_text())

    def test_a_goose_pass_that_fails_changes_nothing_in_the_mesh_run(self):
        mesh = self.run_daily()
        self.assertEqual(mesh.returncode, 0, mesh.stderr)
        base = self.record(f"{self.day()}-live-1")
        for f in (self.lab / "out").glob("*"):
            f.unlink()
        for env, status in (({"STUB_GOOSE_HANG": "1", "LIVE_GOOSE_TIMEOUT": "2"}, "failed"), ({"STUB_GOOSE_NONE": "1"}, "failed"),
                           ({"LIVE_DEADLINE": "400"}, "skipped")):
            r = self.run_daily(**env)
            self.assertEqual(r.returncode, 0, (env, r.stderr))
            name = f"{self.day()}-live-1"
            rec = self.record(name)
            self.assertEqual(rec["goose"]["status"], status, env)
            self.assertIsNone(rec["goose"]["name"])
            self.assertEqual(rec["steps"], base["steps"])
            self.assertEqual(rec["gate_check_rc"], base["gate_check_rc"])
            listing = subprocess.run(["tar", "tzf", str(self.lab / "out" / f"{name}.tgz")], capture_output=True, text=True,
                                     check=True).stdout.split()
            self.assertFalse(any("goose" in p for p in listing), listing[:3])
            self.assert_untouched()
            for f in (self.lab / "out").glob("*"):
                f.unlink()

    def test_a_refused_goose_payment_is_packed_with_06_not_checked(self):
        r = self.run_daily(STUB_GOOSE_06="NOT_CHECKED", STUB_GOOSE_RC="1", STUB_GOOSE_REFUSED="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = self.record(f"{self.day()}-live-1")
        self.assertEqual(rec["goose"]["reason"], "payment refused: lab-1 has 1 pending payment(s): the lab is not idle")
        self.assertNotIn(str(self.lab), json.dumps(rec))  # the published record names no path of the lab host
        self.assertEqual(rec["goose"]["step_06"], "NOT_CHECKED")
        self.assertEqual(rec["goose"]["exit"], 1)
        self.assertEqual(rec["goose"]["status"], "ran")

    def test_the_record_carries_what_was_said_about_the_goose_stores(self):
        said = {"mode": "report", "status": "would", "lines": ["goose-1: retire the profile goose-1"]}
        r = self.run_daily(STUB_GOOSE_RENEW=json.dumps(said))
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = self.record(f"{self.day()}-live-1")["goose"]
        self.assertEqual((rec["status"], rec["renew"]), ("ran", said))

    def test_a_broken_note_about_the_stores_costs_the_mesh_run_nothing(self):
        for text in ('{"mode": "ren', "[]", '{"mode": "renew", "status": "refused"}', "[" * 60000,
                     '{"mode": "renew", "status": "renewed", "lines": []}'.ljust(65536) + "X"):
            note = self.lab / "note"
            note.write_text(text)
            r = self.run_daily(STUB_GOOSE_RENEW_FILE=str(note))
            self.assertEqual(r.returncode, 0, r.stderr)
            rec = self.record(f"{self.day()}-live-1")
            self.assertTrue(rec["steps"])
            self.assertEqual(rec["goose"]["renew"], {"mode": "unknown", "status": "unreadable", "lines": []})
            for f in (self.lab / "out").glob("*"):
                f.unlink()

    def test_a_refused_store_renewal_is_a_failed_goose_pass_with_its_reason(self):
        said = {"mode": "renew", "status": "refused", "lines": ["goose-2: no checkpoint.seed in deal"]}
        r = self.run_daily(STUB_GOOSE_RENEW=json.dumps(said), STUB_GOOSE_NONE="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = self.record(f"{self.day()}-live-1")["goose"]
        self.assertEqual((rec["status"], rec["reason"]),
                         ("failed", "the nodes' stores were not renewed: goose-2: no checkpoint.seed in deal"))

    def test_a_member_the_harvest_would_refuse_keeps_the_goose_findings_out_of_the_pack(self):
        for link in ('ln -s /etc/hosts "$LAB_OUT/06-settle/link"', 'ln "$LAB_OUT/06-settle/proof.txt" "$LAB_OUT/01-seal/hard"'):
            self.refused_member(link)
            for f in (self.lab / "out").glob("*"):
                if f.is_file():
                    f.unlink()
            shutil.rmtree(self.lab / "out" / "unpacked", ignore_errors=True)

    def refused_member(self, link):
        gl = Path(self.env["LIVE_GOOSE_SH"])
        gl.write_text(STUB_GOOSE.replace("exit \"${STUB_GOOSE_RC:-0}\"", link + '\n    exit "${STUB_GOOSE_RC:-0}"'))
        r = self.run_daily()
        self.assertEqual(r.returncode, 0, r.stderr)
        name = f"{self.day()}-live-1"
        rec = self.record(name)
        self.assertEqual(rec["goose"]["status"], "refused")
        self.assertNotIn(str(self.lab), json.dumps(rec))
        self.assertTrue((self.lab / "out" / "unpacked" / f"goose-{self.day()}-live").is_dir())
        listing = subprocess.run(["tar", "tzf", str(self.lab / "out" / f"{name}.tgz")], capture_output=True, text=True, check=True).stdout
        self.assertNotIn("goose", listing)
        self.assert_untouched()

    def test_a_privacy_hit_in_the_goose_findings_holds_only_them(self):
        (self.lab / "run" / "invite.token").write_text("stub-invite-token-0123456789\n")
        r = self.run_daily(STUB_GOOSE_LEAK="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("stub-invite-token", r.stderr + r.stdout)
        name = f"{self.day()}-live-1"
        rec = self.record(name)
        self.assertEqual(rec["goose"]["status"], "held")
        self.assertTrue((self.lab / "held" / f"goose-{self.day()}-live" / "06-settle" / "leak.txt").is_file())
        self.assertEqual(len(list(self.packed(name).glob("*/finding.json"))), 12)
        self.assert_untouched()

    def test_a_second_run_the_same_day_does_not_take_the_goose_name_again(self):
        self.assertEqual(self.run_daily().returncode, 0)
        r = self.run_daily()
        self.assertEqual(r.returncode, 0, r.stderr)
        second = self.record(f"{self.day()}-live-2")
        self.assertEqual(second["goose"]["status"], "skipped")
        self.assertIn("already taken", second["goose"]["reason"])
        self.assertEqual(self.calls().count(f"goose-pay since=- window=- in_live_daily=1 out={self.clone / 'findings' / 'goose' / (self.day() + '-live')}"), 1)

    def test_a_top_up_that_fails_or_prints_nonsense_is_recorded_unknown_and_changes_nothing_else(self):
        for body in ("exit 7", "echo '{bad}'", "echo 'not json'"):
            circ = Path(self.env["LIVE_CIRCULATE"])
            circ.write_text(f"#!/usr/bin/env bash\n{body}\n")
            r = self.run_daily()
            self.assertEqual(r.returncode, 0, (body, r.stderr))
            record = json.loads(sorted((self.lab / "out").glob("*.json"))[-1].read_text())
            self.assertEqual(record["circulate"]["action"], "unknown", body)
            self.assertEqual(record["steps"]["06-settle"], "PASS")
            for f in (self.lab / "out").glob("*"):
                f.unlink()

    def test_run_writes_findings_pack_and_record(self):
        r = self.run_daily()
        self.assertEqual(r.returncode, 0, r.stderr)
        name = f"{self.day()}-live-1"
        out = self.clone / "findings" / name
        self.assertEqual(len(list(self.packed(name).glob("*/finding.json"))), 12)
        self.assertFalse(out.exists())
        record = json.loads((self.lab / "out" / f"{name}.json").read_text())
        self.assertTrue(record["exchange"]["paid"])
        # Each asker's status is recorded, lab-3's 402 included, and the top-up runs once after the steps (loop#384).
        self.assertEqual(record["exchange"]["askers"], {"lab-2": "HTTP/1.1 200 OK", "lab-3": "HTTP/1.1 402 Payment Required"})
        self.assertEqual(record["circulate"], {"action": "sent", "amount_msat": 1500})
        self.assertEqual(self.calls().count("circulate"), 1)
        self.assertEqual(record["steps"]["06-settle"], "PASS")
        self.assertEqual(record["steps"]["08-verify"], "NOT_CHECKED")
        self.assertEqual(record["head"], git("rev-parse", "HEAD", cwd=self.clone))
        since = record["window_from"]
        self.assertRegex(since, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:00Z$")
        # The window and the cutoff are the run's start for every step after the exchange; the exchange runs once.
        calls = self.calls()
        self.assertEqual([c.split()[0] for c in calls],
                         ["tools", "check", "put-src", "running", "exchange", "admit", "deal", "bundles", "settle", "dispute",
                          "loop", "10-judge", "11-report", "circulate", "goose-pay"])
        self.assertIn(f"tools={self.lab / 'tools'}", calls[0])  # the run's own tools, first: check reads their record
        for c in calls[4:11]:
            self.assertIn(f"since={since} window={since} out={out} tools=", c)
        # The Goose pass is last and sees neither the Mesh window nor the Mesh cutoff; it runs under this run's lock.
        gname = f"{self.day()}-live"
        self.assertEqual(calls[-1], f"goose-pay since=- window=- in_live_daily=1 out={self.clone / 'findings' / 'goose' / gname}")
        self.assertEqual(record["goose"], {"status": "ran", "name": gname, "reason": None, "exit": 0, "step_06": "PASS"})
        goose = self.packed_goose(name, gname)
        self.assertEqual(sorted(d.name for d in goose.iterdir() if (d / "finding.json").is_file()),
                         ["01-seal", "02-book", "03-advertise", "06-settle", "07-ask"])
        self.assertEqual(json.loads((goose / "06-settle" / "finding.json").read_text())["result"], "PASS")
        tgz = self.lab / "out" / f"{name}.tgz"
        listing = subprocess.run(["tar", "tzf", str(tgz)], capture_output=True, text=True, check=True).stdout.split()
        self.assertTrue(all(p.startswith((f"findings/{name}", f"findings/goose/{gname}")) for p in listing), listing[:5])
        self.assertIn(f"{name}.tgz", (self.lab / "out" / f"{name}.tgz.sha256").read_text())
        self.assert_untouched()

    def test_next_name_is_one_past_the_highest_for_the_day(self):
        for d in (f"{self.day()}-live", f"{self.day()}-live-3", "2026-01-01-live-9", f"{self.day()}-demo-7"):
            (self.clone / "findings" / d).mkdir()
        r = self.run_daily("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"findings/{self.day()}-live-4", r.stdout)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.lab / "run" / "LIVE_RUN").exists())

    def test_a_tgz_without_its_record_keeps_its_n(self):
        (self.lab / "out").mkdir()
        (self.lab / "out" / f"{self.day()}-live-2.tgz").write_text("x")
        r = self.run_daily("--dry-run")
        self.assertIn(f"findings/{self.day()}-live-3", r.stdout)

    def test_held_and_packed_runs_keep_their_n(self):
        (self.lab / "held" / f"{self.day()}-live-1").mkdir(parents=True)
        (self.lab / "out").mkdir()
        (self.lab / "out" / f"{self.day()}-live-2.json").write_text("{}\n")
        r = self.run_daily("--dry-run")
        self.assertIn(f"findings/{self.day()}-live-3", r.stdout)

    def test_a_process_that_only_names_lab_sh_is_not_a_run(self):
        decoy = subprocess.Popen(["bash", "-c", 'exec -a "vim lab/lab.sh loop.sh" sleep 60'])
        try:
            r = self.run_daily()
        finally:
            decoy.kill()
            decoy.wait()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_refuses_while_a_lab_sh_runs(self):
        busy = self.tmp / "busy" / "lab"
        busy.mkdir(parents=True)
        (busy / "lab.sh").write_text("sleep 60\n")
        for argv in (["bash", str(busy / "lab.sh"), "exchange"], ["bash", "-x", "-o", "pipefail", str(busy / "lab.sh")]):
            other = subprocess.Popen(argv, stderr=subprocess.DEVNULL)
            try:
                r = self.run_daily()
            finally:
                other.kill()
                other.wait()
            self.assertEqual(r.returncode, 3, (argv, r.stderr))
            self.assertIn("another lab run is in progress", r.stderr)
            self.assertEqual(self.calls(), [])
            self.assert_untouched()

    def test_second_run_the_same_day_takes_n_plus_one(self):
        self.assertEqual(self.run_daily().returncode, 0)
        r = self.run_daily()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.packed(f"{self.day()}-live-2") / "06-settle" / "finding.json").is_file())

    def test_refused_payment_is_06_not_checked_with_the_reason_and_no_retry(self):
        r = self.run_daily(STUB_PAID="402 Payment Required")
        self.assertEqual(r.returncode, 8, r.stderr)  # packed; the gate's 06 PASS -> NOT_CHECKED is the refusal
        out = self.packed(f"{self.day()}-live-1")
        f = json.loads((out / "06-settle" / "finding.json").read_text())
        self.assertEqual(f["result"], "NOT_CHECKED")
        self.assertIn("402 Payment Required", f["detail"])
        self.assertIn("402 Payment Required", f["not_checked"][0]["why"])
        self.assertEqual(f["not_checked"][0]["issue"], "evidence-network/loop#321")
        self.assertNotIn("wallet", f["detail"] + f["not_checked"][0]["why"])  # only what was seen
        self.assertIn("a payment may still have settled", f["not_checked"][0]["why"])
        names = [c.split()[0] for c in self.calls()]
        self.assertEqual(names.count("exchange"), 1)
        self.assertNotIn("settle", names)
        self.assertNotIn("bundles", names)
        record = json.loads((self.lab / "out" / f"{self.day()}-live-1.json").read_text())
        self.assertFalse(record["exchange"]["paid"])
        self.assert_untouched()

    def test_a_step_that_writes_no_finding_is_a_fail(self):
        r = self.run_daily(STUB_NO_09="1")
        self.assertEqual(r.returncode, 1, r.stderr)  # the gate: 09 PASS -> FAIL against baseline/live.json
        self.assertIn("step 09: PASS -> FAIL", r.stderr)
        f = json.loads((self.packed(f"{self.day()}-live-1") / "09-dispute" / "finding.json").read_text())
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("exited 3", f["detail"])

    def test_a_step_over_its_time_is_killed_and_a_fail(self):
        r = self.run_daily(STUB_HANG="1", LIVE_STEP_TIMEOUT="2")
        self.assertEqual(r.returncode, 1, r.stderr)  # 04 PASS -> FAIL against the baseline
        f = json.loads((self.packed(f"{self.day()}-live-1") / "04-admit" / "finding.json").read_text())
        self.assertEqual(f["result"], "FAIL")
        self.assertIn("exited 124", f["detail"])

    def test_step_11_has_its_own_limit_capped_by_the_runs(self):
        # loop#695 stopgap: step 11 may outlast the ordinary step limit, but not its own, nor what the run has left
        for env, result in (({"LIVE_STEP_TIMEOUT": "5"}, "PASS"), ({"LIVE_REPORT_TIMEOUT": "2"}, "FAIL"),
                            ({"LIVE_HARD_LIMIT": "931"}, "FAIL")):
            shutil.rmtree(self.lab / "out", ignore_errors=True)
            self.run_daily(STUB_SLEEP_11="8", **env)
            name = sorted((self.lab / "out").glob("*.tgz"))[-1].stem
            f = json.loads((self.packed(name) / "11-report" / "finding.json").read_text())
            self.assertEqual(f["result"], result, env)
            if result == "FAIL":
                self.assertIn("exited 124", f["detail"])

    def test_a_refusal_does_not_hide_another_regression(self):
        r = self.run_daily(STUB_PAID="402 Payment Required", STUB_NO_09="1")
        self.assertEqual(r.returncode, 1, r.stderr)

    def test_the_run_asks_a_fresh_twin_pair_before_the_checkpoint_wait(self):
        r = self.run_daily(LAB_TWINS="1", STUB_COST="the pair cost lab-3's wallet 1000 msat")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads((self.lab / "twin-day.json").read_text())["cost"], "the pair cost lab-3's wallet 1000 msat")
        log = self.log.read_text()
        self.assertLess(log.index("\nexchange "), log.index("\ntwins "))
        self.assertLess(log.index("\ntwins "), log.index("\nadmit "))
        self.assertIn('"reason": null', log)
        self.assertFalse((self.lab / "twins-missed").exists())

    def test_one_day_without_a_pair_is_not_checked_and_the_second_is_red(self):
        r = self.run_daily(LAB_TWINS="1", STUB_TWINS_RC="4")
        self.assertEqual(r.returncode, 0, r.stderr)  # the gate's 09 PASS -> NOT_CHECKED is the missed pair
        day = json.loads((self.lab / "twin-day.json").read_text())
        self.assertEqual(day["reason"], "lab.sh twins exited 4")
        self.assertTrue((self.lab / "twins-missed").exists())
        r = self.run_daily(LAB_TWINS="1", STUB_TWINS_RC="4")
        self.assertEqual(r.returncode, 0, r.stderr)  # a rerun of the same day is not a second day
        mark = self.lab / "twins-missed"
        for before, rc in (("2020-01-01", 0), (time.strftime("%Y-%m-%d", time.gmtime(time.time() - 86400)), 1),
                           (time.strftime("%Y-%m-%d twice", time.gmtime(time.time() - 86400)), 1)):  # a third day
            mark.write_text(before + "\n")
            r = self.run_daily(LAB_TWINS="1", STUB_TWINS_RC="4")
            self.assertEqual(r.returncode, rc, before + ": " + r.stderr)
        self.assertIn("nor yesterday", r.stdout + r.stderr)
        r = self.run_daily(LAB_TWINS="1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.lab / "twins-missed").exists())

    def test_a_refused_exchange_asks_no_pair(self):
        r = self.run_daily(LAB_TWINS="1", STUB_PAID="402 Payment Required")
        self.assertEqual(r.returncode, 8, r.stderr)
        self.assertNotIn("\ntwins ", self.log.read_text())
        self.assertIn("so the pair was not asked", self.log.read_text())

    def test_refuses_when_the_lock_exists(self):
        (self.lab / "run" / "LIVE_RUN").write_text("{}\n")
        r = self.run_daily()
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("LIVE_RUN exists", r.stderr)
        self.assertTrue((self.lab / "run" / "LIVE_RUN").exists())  # not ours: left alone
        self.assertEqual(self.calls(), [])

    def test_refuses_on_lab_check_or_a_node_down(self):
        for env in ({"STUB_CHECK_RC": "1"}, {"STUB_RUNNING_RC": "1"}, {"STUB_TOOLS_RC": "1"}, {"STUB_PUTSRC_RC": "1"}):
            self.log.unlink(missing_ok=True)
            r = self.run_daily(**env)
            self.assertEqual(r.returncode, 5, r.stderr)
            self.assertNotIn("exchange", [c.split()[0] for c in self.calls()])
            self.assertEqual(list((self.clone / "findings").iterdir()), [])
            self.assert_untouched()

    def roll_env(self, **extra):
        envfile = self.tmp / "labenv.sh"
        envfile.write_text("export LAB_DIR=%s\n" % self.lab)
        return dict(LAB_STAGE_DIR=str(self.tmp / "stage"), LOOP_LIVE_ENV=str(envfile), **extra)

    def cmds(self):
        return [c.split()[0] for c in self.calls()]

    def test_no_drift_does_no_roll(self):
        r = self.run_daily(**self.roll_env())
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse({"stage", "put-staged", "roll"} & set(self.cmds()), self.cmds())
        self.assertEqual(self.cmds().count("check"), 1)

    def test_drift_stages_puts_rolls_and_checks_again_before_the_run(self):
        r = self.run_daily(**self.roll_env(STUB_CHECK_SEQ="1,0"))
        self.assertEqual(r.returncode, 0, r.stderr)
        order = [c for c in self.cmds() if c in ("tools", "check", "prune-caches", "stage", "put-staged", "roll", "put-src", "running", "exchange")]
        self.assertEqual(order, ["tools", "check", "prune-caches", "stage", "put-staged", "roll", "check", "put-src", "running", "exchange"])
        staged = str(self.tmp / "stage" / "ml-1-cap2")
        calls = "\n".join(self.calls())
        self.assertIn(f"put-staged-args=put-staged {staged}", calls)
        self.assertIn(f"roll-args=roll {staged} {self.tmp / 'labenv.sh'} asg_live_env={self.clone}/scripts/live_env_repoint.py", calls)
        self.assertIn("lab rolled onto", r.stderr)
        # The Go caches the pruner cleans are the run's own, under its tools.
        self.assertIn(f"prune-env={(self.lab / 'tools').resolve() / 'go' / 'mod'} {(self.lab / 'tools').resolve() / 'go' / 'build'}", calls)
        # The run is judged at the snapshot stage built from, and the pack still records it.
        self.assertTrue((self.packed(f"{self.day()}-live-1") / "deps.json").exists())
        self.assert_untouched()

    def test_a_failed_prune_is_logged_and_the_roll_goes_on(self):
        r = self.run_daily(**self.roll_env(STUB_CHECK_SEQ="1,0", STUB_PRUNE_RC="1"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("prune-caches failed", r.stderr)
        self.assertIn("stage", self.cmds())

    def test_the_time_pruning_takes_is_not_left_for_the_roll(self):
        limits = dict(LIVE_STAGE_TIMEOUT="100", LIVE_PUT_TIMEOUT="100", LIVE_ROLL_TIMEOUT="100", LIVE_ROLL_GRACE="100", LIVE_HARD_LIMIT="430")
        r = self.run_daily(**self.roll_env(STUB_CHECK_SEQ="1,0", STUB_PRUNE_SLEEP="31", **limits))
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertIn("lab roll not started", r.stderr)
        self.assertIn("prune-caches", self.cmds())  # it ran, and the time was counted after it
        self.assertNotIn("stage", self.cmds())

    def test_a_relative_tools_directory_gives_go_absolute_cache_paths(self):
        r = self.run_daily(**self.roll_env(STUB_CHECK_SEQ="1,0", LIVE_TOOLS="../tools-rel"))
        self.assertEqual(r.returncode, 0, r.stderr)
        line = next(c for c in self.calls() if c.startswith("prune-env="))
        self.assertTrue(all(part.startswith("/") for part in line.removeprefix("prune-env=").split()), line)

    def test_a_failed_stage_put_or_roll_stops_the_run_naming_the_step(self):
        for env, why in (({"STUB_STAGE_RC": "1"}, "lab.sh stage exited 1"), ({"STUB_PUTSTAGED_RC": "1"}, "lab.sh put-staged exited 1"),
                         ({"STUB_ROLL_RC": "1"}, "rolled back: every node is on its previous build"),
                         ({"STUB_ROLL_RC": "2"}, "refused before it changed anything"),
                         ({"STUB_ROLL_RC": "3"}, "a person must look"), ({"STUB_ROLL_RC": "9"}, "state is unknown")):
            self.log.unlink(missing_ok=True)
            (self.tmp / "stubs" / "check.n").unlink(missing_ok=True)
            r = self.run_daily(**self.roll_env(STUB_CHECK_SEQ="1,0", **env))
            self.assertEqual(r.returncode, 5, (env, r.stderr))
            self.assertIn(why, r.stderr)
            self.assertNotIn("exchange", self.cmds())
            self.assertNotIn("put-src", self.cmds())
            self.assertEqual(list((self.clone / "findings").iterdir()), [])
            # A rollback that did not finish, or a state nobody knows, keeps the lock: no run starts on that lab. Any other stop frees it.
            keeps = env.get("STUB_ROLL_RC") in ("3", "9")
            self.assertEqual((self.lab / "run" / "LIVE_RUN").exists(), keeps, env)
            self.assertEqual(git("status", "--porcelain", cwd=self.clone), "")
            (self.lab / "run" / "LIVE_RUN").unlink(missing_ok=True)

    def marks(self):
        return sorted(p.name for p in (self.tmp / "marks").iterdir())

    def mark(self, day):
        (self.tmp / "marks").mkdir(exist_ok=True)
        (self.tmp / "marks" / f"started-{day}").write_text("")
        return str(self.tmp / "marks" / f"started-{day}")

    def fake_clock(self, when):
        """A `date` on PATH that stands still at `when` (UTC); with -d or -r it formats as the real one does."""
        real = shutil.which("date")
        epoch = calendar.timegm(time.strptime(when, "%Y-%m-%dT%H:%M:%S"))
        at = '-d "@$now"' if subprocess.run([real, "-u", "-d", "@0"], capture_output=True).returncode == 0 else '-r "$now"'
        (self.tmp / "now").write_text(f"{epoch}\n")
        bin_dir = self.tmp / "clock"
        bin_dir.mkdir(exist_ok=True)
        (bin_dir / "date").write_text(f'#!/bin/sh\ncase "$*" in *"-d "*|*"-r "*) exec {real} "$@" ;; esac\nread now < {self.tmp}/now\nexec {real} {at} "$@"\n')
        (bin_dir / "date").chmod(0o755)
        return f"{bin_dir}:{os.environ['PATH']}"

    def test_the_exchange_on_the_start_day_or_without_a_mark_takes_no_mark(self):
        noon = self.fake_clock("2026-03-01T12:00:00")
        self.assertEqual(self.run_daily(PATH=noon, LOOP_LIVE_MARKER=self.mark("2026-03-01")).returncode, 0)
        self.assertEqual(self.marks(), ["started-2026-03-01"])
        r = self.run_daily(PATH=noon)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.marks(), ["started-2026-03-01"])

    def test_an_exchange_on_a_later_day_takes_that_days_mark_before_paying(self):
        r = self.run_daily(PATH=self.fake_clock("2026-03-02T00:10:00"), LOOP_LIVE_MARKER=self.mark("2026-03-01"),
                           STUB_MARKS=str(self.tmp / "marks"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("marks-at-exchange=started-2026-03-01 started-2026-03-02 ", self.calls())

    def test_an_exchange_day_another_run_holds_pays_nothing(self):
        self.mark("2026-03-02")
        r = self.run_daily(PATH=self.fake_clock("2026-03-02T00:10:00"), LOOP_LIVE_MARKER=self.mark("2026-03-01"))
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertIn("nothing is paid", r.stderr)
        self.assertNotIn("exchange", self.cmds())
        self.assertNotIn("circulate", self.cmds())
        self.assertNotIn("goose-pay", self.cmds())
        self.assert_untouched()

    def test_an_exchange_that_can_run_past_midnight_marks_the_next_day_first(self):
        # 690 s before midnight reaches it (600 s limit, 30 s kill grace, 60 s slack); the hung call is killed with the mark taken.
        r = self.run_daily(PATH=self.fake_clock("2026-03-01T23:48:30"), LOOP_LIVE_MARKER=self.mark("2026-03-01"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.marks(), ["started-2026-03-01", "started-2026-03-02"])
        shutil.rmtree(self.tmp / "marks")
        for f in (self.lab / "out").glob("*"):
            f.unlink()
        r = self.run_daily(PATH=self.fake_clock("2026-03-01T23:48:29"), LOOP_LIVE_MARKER=self.mark("2026-03-01"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.marks(), ["started-2026-03-01"])
        for f in (self.lab / "out").glob("*"):
            f.unlink()
        r = self.run_daily(PATH=self.fake_clock("2026-03-01T23:59:59"), LOOP_LIVE_MARKER=self.mark("2026-03-01"),
                           STUB_HANG_EXCHANGE="1", LIVE_EXCHANGE_TIMEOUT="1")
        self.assertIn("lab.sh exchange exited 124", r.stderr)
        self.assertEqual(self.marks(), ["started-2026-03-01", "started-2026-03-02"])

    def test_a_clock_that_jumps_past_the_window_during_the_exchange_marks_that_day(self):
        # a suspended host: the call ends on a day the window before it did not reach
        later = calendar.timegm(time.strptime("2026-03-02T00:05:00", "%Y-%m-%dT%H:%M:%S"))
        r = self.run_daily(PATH=self.fake_clock("2026-03-01T12:00:00"), LOOP_LIVE_MARKER=self.mark("2026-03-01"),
                           STUB_STALL_TO=str(later))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.marks(), ["started-2026-03-01", "started-2026-03-02"])

    def test_a_mark_that_cannot_be_written_pays_nothing(self):
        r = self.run_daily(LOOP_LIVE_MARKER=str(self.tmp / "no-such-dir" / "started-2000-01-01"))
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertNotIn("exchange", self.cmds())
        self.assert_untouched()

    def test_the_exchange_limit_is_one_to_3600_seconds(self):
        for bad in ("0", "3601", "99999999999999999999", "x"):
            r = self.run_daily(LIVE_EXCHANGE_TIMEOUT=bad)
            self.assertEqual(r.returncode, 2, (bad, r.stderr))
            self.assertIn("LIVE_EXCHANGE_TIMEOUT", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_only_a_failed_stage_gives_back_the_days_start(self):
        # loop#673: a stage refused at its disk floor touched and paid nothing
        mark = self.tmp / "started-today"
        for env, kept in (({"STUB_STAGE_RC": "1"}, False), ({"STUB_PUTSTAGED_RC": "1"}, True), ({"STUB_ROLL_RC": "1"}, True), ({}, True)):
            mark.write_text("")
            (self.tmp / "stubs" / "check.n").unlink(missing_ok=True)
            self.run_daily(**self.roll_env(STUB_CHECK_SEQ="1,0", LOOP_LIVE_MARKER=str(mark), **env))
            self.assertEqual(mark.exists(), kept, env)
            (self.lab / "run" / "LIVE_RUN").unlink(missing_ok=True)

    def test_a_roll_that_leaves_the_check_failing_stops_the_run(self):
        r = self.run_daily(**self.roll_env(STUB_CHECK_SEQ="1,1"))
        self.assertEqual(r.returncode, 5, r.stderr)
        self.assertIn("lab roll done", r.stderr)  # the roll's own proof passed: named as a staged lab, not a previous one
        self.assertNotIn("running", self.cmds())

    def test_drift_without_a_stage_dir_or_with_roll_off_or_too_little_time_stops_before_touching_the_lab(self):
        base = self.roll_env(STUB_CHECK_SEQ="1,0")
        for env, why in (({"LAB_STAGE_DIR": ""}, "LAB_STAGE_DIR is not set"), ({"LIVE_ROLL": "0"}, "LIVE_ROLL=0"),
                         ({"LIVE_HARD_LIMIT": "100"}, "lab roll not started")):
            self.log.unlink(missing_ok=True)
            (self.tmp / "stubs" / "check.n").unlink(missing_ok=True)
            r = self.run_daily(**{**base, **env})
            self.assertEqual(r.returncode, 5, (env, r.stderr))
            self.assertIn(why, r.stderr)
            self.assertFalse({"stage", "put-staged", "roll"} & set(self.cmds()), self.cmds())

    def test_refuses_off_origin_main_or_with_tracked_changes(self):
        (self.clone / "versions.lock").write_text((self.clone / "versions.lock").read_text() + "# local\n")
        r = self.run_daily()
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("tracked changes", r.stderr)
        git("checkout", "-q", "--", "versions.lock", cwd=self.clone)
        git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "x",
            cwd=self.clone)
        r = self.run_daily()
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("is not origin/main", r.stderr)
        self.assertEqual(self.calls(), [])
        self.assertFalse((self.lab / "run" / "LIVE_RUN").exists())

    def test_privacy_hit_holds_the_findings_and_packs_nothing(self):
        (self.lab / "run" / "invite.token").write_text("stub-invite-token-0123456789\n")
        # The stand-in 10-judge leaks the token into its proof.
        step = Path(self.env["LIVE_STEPS_DIR"]) / "10-judge"
        step.write_text(STUB_STEP + 'echo "token stub-invite-token-0123456789" > "$out/leak.txt"\n')
        r = self.run_daily()
        self.assertEqual(r.returncode, 7, r.stderr)
        self.assertNotIn("stub-invite-token", r.stderr + r.stdout)
        name = f"{self.day()}-live-1"
        self.assertFalse((self.clone / "findings" / name).exists())
        self.assertTrue((self.lab / "held" / name / "10-judge" / "leak.txt").is_file())
        self.assertFalse((self.lab / "out" / f"{name}.tgz").exists())
        self.assert_untouched()

    def test_killed_mid_run_removes_the_lock_and_restores_the_population(self):
        p = subprocess.Popen(["bash", str(self.clone / "scripts" / "live_daily.sh")], cwd=self.clone,
                             env={**self.env, "STUB_HANG": "1"}, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        lock = self.lab / "run" / "LIVE_RUN"
        deadline = time.time() + 120
        while not any(c.startswith("admit") for c in self.calls()) and time.time() < deadline:
            time.sleep(0.2)
        self.assertTrue(lock.exists())
        self.assertNotEqual(git("status", "--porcelain", "--untracked-files=no", cwd=self.clone), "")
        p.send_signal(signal.SIGTERM)
        p.wait(timeout=30)
        self.assertEqual(p.returncode, 143)
        self.assert_untouched()

    def test_a_run_that_stops_before_packing_leaves_its_findings_outside_the_clone(self):
        step = Path(self.env["LIVE_STEPS_DIR"]) / "11-report"
        step.write_text(STUB_STEP + 'echo "{" > "$out/finding.json"\n')  # finding.py check refuses a malformed finding
        r = self.run_daily()
        self.assertEqual(r.returncode, 6, r.stderr)
        name = f"{self.day()}-live-1"
        self.assertTrue((self.lab / "out" / "unpacked" / name / "10-judge" / "finding.json").is_file())
        self.assertFalse((self.lab / "out" / f"{name}.tgz").exists())
        self.assertEqual((self.lab / "out" / "unpacked").stat().st_mode & 0o777, 0o700)  # may be unscanned
        self.assert_untouched()
        # Its N stays taken, and the next run starts from the clean clone.
        self.assertIn(f"findings/{self.day()}-live-2", self.run_daily("--dry-run").stdout)

    def test_dry_run_changes_nothing(self):
        r = self.run_daily("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("exchange, once", r.stdout)
        self.assertIn(f"findings/goose/{self.day()}-live", r.stdout)
        self.assertEqual(self.calls(), [])
        self.assertEqual(list((self.clone / "findings").iterdir()), [])
        self.assert_untouched()


if __name__ == "__main__":
    unittest.main()
