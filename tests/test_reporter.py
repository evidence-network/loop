"""Tests for the daily reporter, against a fake reporter-node console.

Run: python3 -m unittest discover -s tests -v
"""
import base64
import contextlib
import datetime as dt
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.parse
from http.server import BaseHTTPRequestHandler
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from local_http import LocalHTTPServer  # noqa: E402
sys.path.insert(0, str(ROOT / "scripts"))
import check_nodes  # noqa: E402
import check_reports  # noqa: E402
import daily_report  # noqa: E402
import reporter_key  # noqa: E402

FIXTURES = ROOT / "tests" / "reporter" / "fixtures"
REPORTER = {"node_id": "e" * 64, "key_id": "f" * 64}


def node_id(n):
    return f"{n:x}" * 64


def key_id(n):
    return f"{n + 1:x}" * 64


class FakeConsole:
    """The reporter node's console: peer-key and mesh_evidence_request, per node.

    behaviour[node_id] maps a question stem to a fixture name, "absence" (502),
    or "timeout"; announced[node_id] is the key its host announces, or None;
    signing is the key the console's own plugin signs with (its ledger route).
    """

    def __init__(self, behaviour, announced, delay=1.0, signing=REPORTER["key_id"]):
        self.behaviour, self.announced, self.delay, self.signing = behaviour, announced, delay, signing
        self.asked = []
        # node_id -> the base64 `sent` its replies carry when asked with include_sent (a plugin with capsules-plugin#497).
        self.sent = {}
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, status, body):
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                url = urllib.parse.urlparse(self.path)
                if url.path == daily_report.LEDGER_ROUTE:
                    pem = spki_pem(fake.signing) if fake.signing else None
                    return self.reply(200, json.dumps({"records": [], "node_pub_key_pem": pem}).encode())
                if url.path != daily_report.PEER_KEY_ROUTE:
                    return self.reply(404, b"Not found")
                peer = urllib.parse.parse_qs(url.query)["peer"][0]
                self.reply(200, json.dumps({"announced_key_id": fake.announced.get(peer)}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.asked.append((self.path, body))
                if self.path != daily_report.TOOL_ROUTE:
                    return self.reply(404, b"Not found")
                stem = "history_card" if body["request"].get("derivation") else "checkpoints"
                what = fake.behaviour[body["peer_id"]][stem]
                # A node's "history_card_2" behaviour answers a history_card/2 ask on its own; without it a /2 ask gets
                # the stem's behaviour, as a plugin that answers both would.
                if body["request"].get("derivation") == "history_card/2":
                    what = fake.behaviour[body["peer_id"]].get("history_card_2", what)
                if what == "timeout":
                    time.sleep(fake.delay)  # the reporter has given up; send nothing
                    return
                if what == "absence":
                    return self.reply(502, (FIXTURES / "absence.txt").read_bytes())
                what, _, reason = what.partition(":")  # "refusal:capacity_exceeded": that refusal reason
                payload = (FIXTURES / f"{what}.json").read_bytes()
                if reason:
                    reply = json.loads(payload)
                    reply["answer"]["reason"] = reply["verification"]["reason"] = reason
                    payload = json.dumps(reply).encode()
                if body.get("include_sent") and body["peer_id"] in fake.sent:
                    payload = json.dumps(dict(json.loads(payload), sent=fake.sent[body["peer_id"]])).encode()
                self.reply(200, payload)

        self.server = LocalHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def entry(nid, kid):
    return {
        "node_id": nid,
        "key_id": kid,
        "operator": "example-operator",
        "consent": check_nodes.CONSENT,
        "mesh": "lab",
        "ask_route": "mesh",
        "disclosure": {"policy": "counterparties", "stranger_safe": ["checkpoints", "history_card/1"]},
        "host_build": "mesh-llm lab build",
        "plugin_version": "capsules 0.1.5",
    }


def spki_pem(key_hex):
    der = reporter_key.ED25519_SPKI + bytes.fromhex(key_hex)
    return "-----BEGIN PUBLIC KEY-----\n" + base64.b64encode(der).decode() + "\n-----END PUBLIC KEY-----\n"


def private_key(data, mode=0o600):
    """Stand-in for the plugin's private key file: only its owner and mode are checked."""
    path = data / "keys" / "node-key.pem"
    path.write_text("not read\n")
    path.chmod(mode)
    return path


def sent_bytes(deadline, signed=True):
    """A reply's `sent`: base64 of a request with this deadline, as the plugin signs it."""
    request = {"deadline": deadline, "nonce": "n"}
    if signed:
        request["requester_auth"] = {"key_id": "k", "sig": "s"}
    return base64.b64encode(json.dumps(request).encode()).decode()


class Clock:
    """A fake clock: sleep() moves it, and records how long was asked."""

    def __init__(self, start):
        self.at, self.slept = dt.datetime.fromisoformat(start).replace(tzinfo=dt.timezone.utc), []

    def now(self):
        return self.at

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.at += dt.timedelta(seconds=seconds)


class ReporterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.nodes = self.dir / "nodes"
        self.nodes.mkdir()
        self.out = self.dir / "reports" / "daily"
        self.reporter = self.dir / "reporter.json"
        self.reporter.write_text(json.dumps(REPORTER))
        self.console = None

    def tearDown(self):
        if self.console:
            self.console.close()
        self.tmp.cleanup()

    def list_nodes(self, *entries):
        for e in entries:
            (self.nodes / f"{e['node_id']}.json").write_text(json.dumps(e))

    def run_reporter(self, date, console=None, *extra):
        argv = ["daily_report.py", "run", "--date", date, "--console", console or self.console.url,
                "--nodes", str(self.nodes), "--out", str(self.out), "--reporter", str(self.reporter),
                "--timeout", "0.5", *extra]
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return daily_report.main(argv)

    def prove(self, date):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = daily_report.main(["daily_report.py", "prove", "--date", date, "--out", str(self.out)])
        return code, out.getvalue()

    def line(self, date, n, stem):
        return (self.out / date / node_id(n) / f"{stem}.verification").read_text().strip()

    def node_line(self, date, n):
        return (self.out / date / node_id(n) / "NODE").read_text().strip()

    def every_outcome(self):
        both = lambda what: {"checkpoints": what, "history_card": what}  # noqa: E731
        behaviour = {
            node_id(1): {"checkpoints": "verified", "history_card": "verified_history_card"},
            node_id(2): both("refusal"),
            node_id(3): both("no_announced_key"),
            node_id(4): {"checkpoints": "verified", "history_card": "absence"},
            node_id(5): both("timeout"),
            node_id(6): both("not_evidence"),
            node_id(7): both("verified"),
            node_id(8): both("no_checkpoint_yet"),
        }
        announced = {node_id(n): key_id(n) for n in (1, 2, 4, 5, 6, 8)}
        announced[node_id(7)] = "9" * 64  # the host announces a key other than the listed one
        self.list_nodes(*(entry(node_id(n), key_id(n)) for n in range(1, 9)))
        self.console = FakeConsole(behaviour, announced)

    def test_every_outcome_is_saved_with_its_verification_line(self):
        self.every_outcome()
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        d = "2026-10-28"
        self.assertEqual(self.line(d, 1, "checkpoints"),
                         f"verified checkpoints=3 anchor={'a' * 64} key={key_id(1)} listed_key=match")
        self.assertEqual(self.line(d, 1, "history_card"),
                         f"verified halves=2 anchor={'a' * 64} key={key_id(1)} listed_key=match")
        self.assertEqual(self.line(d, 2, "history_card"), f"refusal reason=policy_declined key={key_id(2)} listed_key=match")
        self.assertEqual(self.line(d, 3, "checkpoints"), "no_announced_key listed_key=unknown")
        self.assertTrue(self.line(d, 4, "history_card").startswith('absence why="http 502: could not reach peer'))
        self.assertTrue(self.line(d, 5, "checkpoints").startswith('absence why="no reply from the reporter'))
        self.assertTrue(self.line(d, 6, "checkpoints").startswith('not_evidence why="the envelope'))
        self.assertTrue(self.line(d, 7, "checkpoints").endswith(f"key={'9' * 64} listed_key=differs"))
        for stem in ("checkpoints", "history_card"):
            self.assertEqual(self.line(d, 8, stem),
                             f"no_checkpoint_yet reason=coverage_unsatisfiable key={key_id(8)} listed_key=match")

        # The answer bytes are kept exactly as they came back.
        self.assertEqual((self.out / d / node_id(1) / "checkpoints.response.json").read_bytes(),
                         (FIXTURES / "verified.json").read_bytes())
        self.assertEqual((self.out / d / node_id(2) / "history_card.response.json").read_bytes(),
                         (FIXTURES / "refusal.json").read_bytes())
        self.assertFalse((self.out / d / node_id(4) / "history_card.response.json").exists())
        self.assertIn("could not reach peer", (self.out / d / node_id(4) / "history_card.absence.txt").read_text())

        self.assertEqual(self.node_line(d, 1), "discloses: checkpoints, history_card/2")
        self.assertEqual(self.node_line(d, 4), "discloses: checkpoints")
        for n in (2, 3, 5, 6):
            self.assertEqual(self.node_line(d, n), "joined, discloses nothing")
        self.assertEqual(self.node_line(d, 8), "joined, no checkpoint yet")

        run = json.loads((self.out / d / "RUN.json").read_text())
        self.assertEqual(run["reporter"], REPORTER)
        self.assertEqual(run["questions"], ["checkpoints", "history_card/2"])
        self.assertEqual(run["asked"], sorted(node_id(n) for n in range(1, 9)))
        self.assertEqual(check_reports.check(self.out)[0], [])

    def one_node(self, behaviour):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): behaviour}, {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        return self.out / "2026-10-28" / node_id(1)

    def derivations_asked(self):
        return [b["request"].get("derivation") for _, b in self.console.asked if b["request"].get("derivation")]

    def test_a_node_that_answers_history_card_2_is_asked_only_that(self):
        d = self.one_node({"checkpoints": "verified", "history_card": "verified_history_card"})
        self.assertEqual(self.derivations_asked(), ["history_card/2"])
        self.assertEqual(json.loads((d / "history_card.request.json").read_text())["derivation"], "history_card/2")
        self.assertEqual((d / "NODE").read_text().strip(), "discloses: checkpoints, history_card/2")

    def test_a_plugin_without_history_card_2_is_asked_history_card_1_after_its_signed_refusal(self):
        d = self.one_node({"checkpoints": "verified", "history_card": "verified_history_card",
                           "history_card_2": "refusal_derivation_unsupported"})
        self.assertEqual(self.derivations_asked(), ["history_card/2", "history_card/1"])
        self.assertEqual(json.loads((d / "history_card.request.json").read_text())["derivation"], "history_card/1")
        self.assertEqual((d / "NODE").read_text().strip(), "discloses: checkpoints, history_card/1")
        kept = json.loads(next(d.rglob("history_card.first-ask.json")).read_text())  # the signed refusal that earned /1
        self.assertEqual(kept["request"]["derivation"], "history_card/2")
        self.assertEqual(kept["reply"]["verification"]["reason"], "derivation_unsupported")
        self.assertTrue((d / "history_card.first-ask.json").is_file())  # and in the settled day
        self.assertEqual(check_reports.check(self.out)[0], [])

    def test_a_kept_first_ask_that_is_not_the_signed_unsupported_refusal_is_refused_by_the_checker(self):
        d = self.one_node({"checkpoints": "verified", "history_card": "verified_history_card",
                           "history_card_2": "refusal_derivation_unsupported"})
        self.assertEqual(check_reports.check(self.out)[0], [])
        kept = d / "history_card.first-ask.json"
        good = kept.read_text()
        for bad in (good.replace("derivation_unsupported", "policy_declined"), good.replace("history_card/2", "history_card/1"),
                    "not json"):
            kept.write_text(bad)
            self.assertTrue([e for e in check_reports.check(self.out)[0] if "first-ask.json must be" in e], bad[:40])
        kept.write_text(good)
        (d / "checkpoints.first-ask.json").write_text(good)
        self.assertTrue([e for e in check_reports.check(self.out)[0] if "only kept for history_card" in e])

    def test_the_day_keeps_the_refusal_that_earned_history_card_1_even_when_that_is_unanswered(self):
        d = self.one_node({"checkpoints": "verified", "history_card": "absence",
                           "history_card_2": "refusal_derivation_unsupported"})
        self.assertEqual(json.loads((d / "history_card.request.json").read_text())["derivation"], "history_card/1")
        self.assertTrue((d / "history_card.first-ask.json").is_file())
        self.assertEqual(check_reports.check(self.out)[0], [])

    def test_the_checker_refuses_a_first_ask_that_is_orphaned_or_not_the_counting_attempts(self):
        d = self.one_node({"checkpoints": "verified", "history_card": "verified_history_card",
                           "history_card_2": "refusal_derivation_unsupported"})
        self.assertEqual(check_reports.check(self.out)[0], [])
        day_copy = d / "history_card.first-ask.json"
        good = day_copy.read_text()
        day_copy.write_text(good.replace('"status": 200', '"status": 200 '))  # a copy that is not the attempt's bytes
        self.assertTrue([e for e in check_reports.check(self.out)[0] if "is not the one the attempt that counts holds" in e])
        day_copy.write_text(good)
        day_copy.unlink()  # the copy removed
        self.assertTrue([e for e in check_reports.check(self.out)[0] if "is not the one the attempt that counts holds" in e])
        day_copy.write_text(good)
        # An attempt that answered only checkpoints cannot carry a history_card first-ask: it is orphaned there.
        attempt = next((d / "attempts").iterdir())
        (attempt / "history_card.request.json").unlink()
        self.assertTrue([e for e in check_reports.check(self.out)[0] if "history_card.first-ask.json must be" in e])
        # A reply without the signed answer's members is not a refusal to keep.
        (attempt / "history_card.request.json").write_text((d / "history_card.request.json").read_text())
        kept = attempt / "history_card.first-ask.json"
        broken = json.loads(good); del broken["reply"]["answer"]["sig"]
        kept.write_text(json.dumps(broken))
        self.assertTrue([e for e in check_reports.check(self.out)[0] if "history_card.first-ask.json must be" in e])

    def test_a_history_card_1_day_from_the_cutoff_on_must_keep_the_refused_first_ask(self):
        d = self.one_node({"checkpoints": "verified", "history_card": "verified_history_card",
                           "history_card_2": "refusal_derivation_unsupported"})
        day = d.parent.name  # 2026-10-28: before the cutoff, a /1 day needs no first-ask
        (d / "history_card.first-ask.json").unlink()
        for a in (d / "attempts").iterdir():
            (a / "history_card.first-ask.json").unlink()
        self.assertEqual(check_reports.check(self.out)[0], [])
        with mock.patch.object(check_reports, "FIRST_ASK_REQUIRED_FROM", day):
            errs = check_reports.check(self.out)[0]
        self.assertTrue([e for e in errs if "history_card was asked as /1" in e], errs)

    def test_another_refusal_of_history_card_2_is_the_answer_and_history_card_1_is_not_asked(self):
        d = self.one_node({"checkpoints": "verified", "history_card": "verified_history_card",
                           "history_card_2": "refusal"})
        self.assertEqual(self.derivations_asked(), ["history_card/2"])
        self.assertTrue((d / "history_card.verification").read_text().startswith("refusal reason=policy_declined"))

    def test_a_node_that_does_not_reply_to_history_card_2_is_not_asked_again_with_history_card_1(self):
        self.one_node({"checkpoints": "verified", "history_card": "verified_history_card", "history_card_2": "absence"})
        self.assertEqual(self.derivations_asked(), ["history_card/2"])

    def test_it_asks_the_two_questions_and_nothing_else(self):
        self.every_outcome()
        self.run_reporter("2026-10-28")
        self.assertEqual({path for path, _ in self.console.asked}, {daily_report.TOOL_ROUTE})
        for n in range(1, 9):
            asked = [body for _, body in self.console.asked if body["peer_id"] == node_id(n)]
            self.assertEqual(sorted(json.dumps(b["request"], sort_keys=True) for b in asked),
                             sorted(json.dumps(q, sort_keys=True) for q in
                                    (daily_report.QUESTIONS["checkpoints"], daily_report.FIRST_ASKS["history_card"])))
            for body in asked:
                self.assertEqual(set(body), {"peer_id", "request", "include_sent"})  # never verify: false

    def run_at(self, clock, cmd, *extra):
        argv = ["daily_report.py", cmd, "--date", "2026-10-28", "--console", self.console.url, "--nodes", str(self.nodes),
                "--out", str(self.out), "--reporter", str(self.reporter), "--timeout", "0.5", *extra]
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            return daily_report.main(argv, now=clock.now, sleep=clock.sleep)

    def check_at(self, at):
        return check_reports.check(self.out, now=dt.datetime.fromisoformat(at).replace(tzinfo=dt.timezone.utc))[0]

    def one_sender(self, sent):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified_history_card"}},
                                   {node_id(1): key_id(1)})
        if sent is not None:
            self.console.sent[node_id(1)] = sent
        return self.out / "2026-10-28" / node_id(1)

    def test_the_run_finishes_only_after_the_sent_deadline(self):
        d = self.one_sender(sent_bytes("2026-10-28T00:02:00Z"))
        clock = Clock("2026-10-28T00:00:00")
        self.assertEqual(self.run_at(clock, "run"), 0)
        self.assertEqual(clock.slept, [361])
        self.assertEqual([b["include_sent"] for _, b in self.console.asked], [True, True])
        run = json.loads((d.parent / "RUN.json").read_text())
        self.assertEqual(run["finished"], "2026-10-28T00:06:01Z")
        # The reply is the bytes received, `sent` included.
        self.assertEqual(json.loads((d / "checkpoints.response.json").read_bytes())["sent"], self.console.sent[node_id(1)])
        self.assertTrue([e for e in self.check_at("2026-10-28T00:06:00") if "not publishable yet" in e])
        self.assertEqual(self.check_at("2026-10-28T00:06:01"), [])

    def test_a_deadline_already_past_is_not_waited_for(self):
        self.one_sender(sent_bytes("2026-10-27T23:50:00Z"))
        clock = Clock("2026-10-28T00:00:00")
        self.assertEqual(self.run_at(clock, "run"), 0)
        self.assertEqual(clock.slept, [])
        self.assertEqual(self.check_at("2026-10-28T00:00:00"), [])

    def test_a_reply_without_sent_or_an_unsigned_one_is_published_at_once(self):
        for sent in (None, sent_bytes("2026-10-28T00:02:00Z", signed=False)):
            with self.subTest(sent=sent):
                self.one_sender(sent)
                clock = Clock("2026-10-28T00:00:00")
                self.assertEqual(self.run_at(clock, "run"), 0)
                self.assertEqual(clock.slept, [])
                self.assertEqual(self.check_at("2026-10-28T00:00:00"), [])
                self.console.close()
                shutil.rmtree(self.out)

    def test_a_sent_whose_deadline_cannot_be_read_is_held_for_a_while_not_forever(self):
        for sent in ("not base64!", base64.b64encode(b"[]").decode()):
            with self.subTest(sent=sent):
                self.one_sender(sent)
                clock = Clock("2026-10-28T00:00:00")
                self.assertEqual(self.run_at(clock, "run"), 0)
                self.assertEqual(clock.slept, [check_reports.SENT_UNREAD_LIVE_S + 1])
                self.assertEqual(self.check_at("2026-10-28T00:10:01"), [])
                self.console.close()
                shutil.rmtree(self.out)

    def test_a_clock_set_back_during_the_wait_is_waited_out(self):
        self.one_sender(sent_bytes("2026-10-28T00:02:00Z"))
        clock = Clock("2026-10-28T00:00:00")
        steps = iter([60])  # the first sleep ends with the clock 60 s behind where it should be

        def sleep(seconds):
            clock.sleep(seconds)
            clock.at -= dt.timedelta(seconds=next(steps, 0))

        argv = ["daily_report.py", "run", "--date", "2026-10-28", "--console", self.console.url, "--nodes",
                str(self.nodes), "--out", str(self.out), "--reporter", str(self.reporter), "--timeout", "0.5"]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(daily_report.main(argv, now=clock.now, sleep=sleep), 0)
        self.assertEqual(clock.slept, [361, 60])

    def test_ask_with_nothing_to_ask_waits_for_a_kept_first_ask_an_earlier_one_left(self):
        d = self.one_sender(sent_bytes("2026-10-27T23:50:00Z"))
        self.console.behaviour[node_id(1)]["history_card_2"] = "refusal_derivation_unsupported"
        clock = Clock("2026-10-28T00:00:00")
        self.assertEqual(self.run_at(clock, "run"), 0)
        # As an `ask` stopped during its wait leaves it: only the kept first ask holds a `sent` that is still live.
        (a,) = (d / "attempts").iterdir()
        for path in (a / "history_card.first-ask.json", d / "history_card.first-ask.json"):
            kept = json.loads(path.read_text())
            kept["reply"]["sent"] = sent_bytes("2026-10-28T00:02:00Z")
            path.write_text(json.dumps(kept))
        self.assertTrue([e for e in self.check_at("2026-10-28T00:00:00") if "not publishable yet" in e])
        self.assertEqual(self.run_at(clock, "ask", "--absent"), 0)
        self.assertEqual(clock.slept, [361])
        self.assertEqual(self.check_at("2026-10-28T00:06:01"), [])

    def test_ask_requests_sent_and_waits_for_its_deadline(self):
        self.one_sender(sent_bytes("2026-10-28T00:02:00Z"))
        self.console.behaviour[node_id(1)]["history_card"] = "absence"
        clock = Clock("2026-10-28T00:00:00")
        self.assertEqual(self.run_at(clock, "run"), 0)
        self.console.behaviour[node_id(1)]["history_card"] = "verified_history_card"
        del self.console.asked[:]
        clock.at, clock.slept = dt.datetime(2026, 10, 28, 1, tzinfo=dt.timezone.utc), []
        self.console.sent[node_id(1)] = sent_bytes("2026-10-28T01:02:00Z")
        self.assertEqual(self.run_at(clock, "ask", "--absent"), 0)
        self.assertEqual([b["include_sent"] for _, b in self.console.asked], [True])
        self.assertEqual(clock.slept, [361])

    def test_a_request_asking_for_sent_never_waits_longer_than_the_transit_allowance(self):
        self.one_sender(None)
        self.console.behaviour[node_id(1)]["history_card"] = "absence"
        waits, real = [], daily_report.http

        def http(method, url, body, timeout):
            if body is not None:
                waits.append(timeout)
            return real(method, url, body, timeout)

        with mock.patch.object(daily_report, "http", http):
            for cmd, at, extra in (("run", "00:00:00", ()), ("ask", "01:00:00", ("--absent",))):
                self.assertEqual(self.run_at(Clock(f"2026-10-28T{at}"), cmd, *extra, "--timeout", "120"), 0)
        self.assertEqual(set(waits), {check_reports.SENT_TRANSIT_S})

    def test_the_rehearsal_and_on_demand_sets_do_not_ask_for_sent(self):
        self.one_sender(sent_bytes("2026-10-28T00:02:00Z"))
        for kind, date in (("rehearsal", "2026-10-28T0000Z"), ("ondemand", "2026-10-28T000000Z")):
            del self.console.asked[:]
            clock = Clock("2026-10-28T00:00:00")
            self.assertEqual(self.run_at(clock, "run", "--set", kind, "--date", date), 0)
            self.assertTrue(self.console.asked)
            self.assertFalse([b for _, b in self.console.asked if "include_sent" in b])

    def test_a_refusal_given_before_the_nonce_is_kept_is_saved_without_its_sent(self):
        for reason in daily_report.UNKEPT_NONCE_REFUSALS:
            with self.subTest(reason=reason):
                d = self.one_sender(sent_bytes("2026-10-28T00:02:00Z"))
                self.console.behaviour[node_id(1)] = {"checkpoints": f"refusal:{reason}",
                                                      "history_card": f"refusal:{reason}"}
                clock = Clock("2026-10-28T00:00:00")
                self.assertEqual(self.run_at(clock, "run"), 0)
                self.assertEqual(clock.slept, [])
                for path in d.glob("**/*.response.json"):
                    reply = json.loads(path.read_bytes())
                    self.assertNotIn("sent", reply)
                    self.assertEqual(reply["answer"]["reason"], reason)
                self.assertIn(f"refusal reason={reason}", (d / "checkpoints.verification").read_text())
                self.assertEqual(self.check_at("2026-10-28T00:00:00"), [])
                self.console.close()
                shutil.rmtree(self.out)

    def test_no_score_no_ranking_no_aggregate(self):
        self.every_outcome()
        self.run_reporter("2026-10-28")
        readme = (self.out / "2026-10-28" / "README.md").read_text()
        listed = [l for l in readme.splitlines() if l.startswith("- ")]
        self.assertEqual(listed, sorted(listed))  # by node id, nothing else
        for word in ("score", "rank", "total", "of 8", "%"):
            self.assertNotIn(word, readme.lower())
        run = json.loads((self.out / "2026-10-28" / "RUN.json").read_text())
        self.assertEqual(set(run), {"date", "reporter", "started", "finished", "questions", "asked", "dependencies"})

    def test_day_one_proof(self):
        self.every_outcome()
        self.run_reporter("2026-10-28")
        code, out = self.prove("2026-10-28")
        self.assertEqual(code, 0, out)  # nodes 1 and 7
        self.assertIn(f"{node_id(4)}: no", out)  # history_card/1 absent

    def test_no_checkpoint_yet_is_not_a_refusal_an_absence_or_a_missed_day(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "no_checkpoint_yet", "history_card": "no_checkpoint_yet"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        day = self.out / "2026-10-28"
        self.assertFalse((day / "MISSED").exists())
        self.assertTrue((day / "RUN.json").exists())
        for stem in ("checkpoints", "history_card"):
            self.assertTrue(self.line("2026-10-28", 1, stem).startswith("no_checkpoint_yet "))
            self.assertEqual((day / node_id(1) / f"{stem}.response.json").read_bytes(),
                             (FIXTURES / "no_checkpoint_yet.json").read_bytes())
            self.assertFalse((day / node_id(1) / f"{stem}.absence.txt").exists())
        self.assertEqual(self.node_line("2026-10-28", 1), "joined, no checkpoint yet")
        self.assertEqual(check_reports.check(self.out, check_reports.dt.date(2026, 10, 28))[0], [])
        self.assertEqual(self.prove("2026-10-28")[0], 1)

    def test_day_one_proof_fails_with_one_verified_node(self):
        self.list_nodes(entry(node_id(1), key_id(1)), entry(node_id(2), key_id(2)))
        self.console = FakeConsole(
            {node_id(1): {"checkpoints": "verified", "history_card": "verified"},
             node_id(2): {"checkpoints": "refusal", "history_card": "verified"}},
            {node_id(1): key_id(1), node_id(2): key_id(2)})
        self.run_reporter("2026-10-28")
        self.assertEqual(self.prove("2026-10-28")[0], 1)

    def test_a_missed_day_is_marked_and_a_silent_gap_is_refused(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-25"), 0)
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        for day in ("2026-10-26", "2026-10-27"):
            self.assertEqual([p.name for p in (self.out / day).iterdir()], ["MISSED"])
            self.assertIn("the reporter did not run", (self.out / day / "MISSED").read_text())
        through = check_reports.dt.date(2026, 10, 28)
        self.assertEqual(check_reports.check(self.out, through)[0], [])
        # Today's run not yet in: the watchdog sees the gap.
        self.assertEqual(check_reports.check(self.out, check_reports.dt.date(2026, 10, 29))[0],
                         ["2026-10-29: no report and no MISSED mark"])
        # A gap nobody marked is refused.
        (self.out / "2026-10-27" / "MISSED").unlink()
        (self.out / "2026-10-27").rmdir()
        self.assertEqual(check_reports.check(self.out, through)[0], ["2026-10-27: no report and no MISSED mark"])

    def test_a_reporter_that_cannot_reach_its_node_marks_the_day_missed(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.assertEqual(self.run_reporter("2026-10-28", "http://127.0.0.1:9"), 2)
        day = self.out / "2026-10-28"
        self.assertEqual([p.name for p in day.iterdir()], ["MISSED"])
        self.assertIn("could not reach its own node", (day / "MISSED").read_text())
        self.assertEqual(check_reports.check(self.out)[0], [])
        # A later run the same day replaces the mark.
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        self.assertFalse((day / "MISSED").exists())
        self.assertEqual(check_reports.check(self.out)[0], [])

    def test_a_run_that_stopped_on_an_earlier_day_is_marked_missed(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-26"), 0)
        stale = self.out / "2026-10-27" / node_id(1)
        stale.mkdir(parents=True)
        (stale / "NODE").write_text("joined, discloses nothing\n")
        ahead = self.out / "2026-11-02" / node_id(1)  # a run under a clock that ran ahead
        ahead.mkdir(parents=True)
        self.assertEqual(self.run_reporter("2026-10-30"), 0)
        for day in ("2026-10-28", "2026-10-29"):  # the gap before today is still marked
            self.assertIn("the reporter did not run", (self.out / day / "MISSED").read_text())
        for day in ("2026-10-27", "2026-11-02"):
            self.assertEqual([p.name for p in (self.out / day).iterdir()], ["MISSED"])
            self.assertIn("stopped before it finished", (self.out / day / "MISSED").read_text())
        self.assertEqual(check_reports.check(self.out, check_reports.dt.date(2026, 10, 30))[0], [])

    def test_a_run_stopped_before_run_json_is_replaced_the_next_day(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-26"), 0)
        self.assertEqual(self.run_reporter("2026-10-27"), 0)
        # Stopped after README.md, mid-way through writing RUN.json.
        day = self.out / "2026-10-27"
        (day / "RUN.json").replace(day / "RUN.json.partial")
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        self.assertEqual([p.name for p in day.iterdir()], ["MISSED"])
        self.assertEqual(check_reports.check(self.out, check_reports.dt.date(2026, 10, 28))[0], [])

    def test_the_console_must_sign_with_the_reporter_key(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        for signing in ("c" * 64, None):
            self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                       {node_id(1): key_id(1)}, signing=signing)
            self.assertEqual(self.run_reporter("2026-10-28"), 1)
            self.assertEqual(self.console.asked, [])
            self.assertFalse((self.out / "2026-10-28").exists())
            self.console.close()
            self.console = None

    def test_a_day_is_run_once(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        before = (self.out / "2026-10-28" / "RUN.json").read_bytes()
        self.assertEqual(self.run_reporter("2026-10-28"), 1)
        self.assertEqual((self.out / "2026-10-28" / "RUN.json").read_bytes(), before)

    def test_the_reporter_does_not_ask_itself(self):
        self.list_nodes(entry(node_id(1), key_id(1)), entry(REPORTER["node_id"], REPORTER["key_id"]))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        self.assertEqual({b["peer_id"] for _, b in self.console.asked}, {node_id(1)})

    def test_the_reporter_never_reads_nodes_twins(self):
        # nodes/twins/ lists lab nodes for step 09; check_nodes validates them but the reporter must not ask them.
        self.list_nodes(entry(node_id(1), key_id(1)))
        twins = self.nodes / "twins"
        twins.mkdir()
        (twins / f"{node_id(2)}.json").write_text(json.dumps(entry(node_id(2), key_id(2))))
        errs, listed = check_nodes.check_dir(self.nodes)
        self.assertEqual((errs, listed), ([], 1))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1), node_id(2): key_id(2)})
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        self.assertEqual({b["peer_id"] for _, b in self.console.asked}, {node_id(1)})
        self.assertFalse((self.out / "2026-10-28" / node_id(2)).exists())

    def test_a_placeholder_reporter_key_is_refused_before_anything_is_asked(self):
        placeholder = json.loads((ROOT / "reporter" / "reporter.json").read_text())
        self.reporter.write_text(json.dumps(placeholder))
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({}, {})
        self.assertEqual(self.run_reporter("2026-10-28"), 1)
        self.assertEqual(self.console.asked, [])
        self.assertFalse(self.out.exists())

    def test_the_reporter_key_must_be_this_nodes_plugin_key(self):
        data = self.dir / "capsules"
        (data / "keys").mkdir(parents=True)
        (data / "self-peer-id").write_text(REPORTER["node_id"] + "\n")
        (data / "keys" / "node-key.pub.pem").write_text(spki_pem(REPORTER["key_id"]))
        private_key(data)
        self.assertEqual(reporter_key.read_identity(data), REPORTER)
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        (data / "keys" / "node-key.pub.pem").write_text(spki_pem("c" * 64))
        self.assertEqual(self.run_reporter("2026-10-28", None, "--data-dir", str(data)), 1)
        self.assertEqual(self.console.asked, [])
        (data / "keys" / "node-key.pub.pem").write_text(spki_pem(REPORTER["key_id"]))
        self.assertEqual(self.run_reporter("2026-10-28", None, "--data-dir", str(data)), 0)

    def test_a_private_key_readable_beyond_its_user_is_refused(self):
        data = self.dir / "capsules"
        (data / "keys").mkdir(parents=True)
        (data / "self-peer-id").write_text(REPORTER["node_id"] + "\n")
        (data / "keys" / "node-key.pub.pem").write_text(spki_pem(REPORTER["key_id"]))
        key = private_key(data, 0o640)
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-28", None, "--data-dir", str(data)), 1)
        self.assertEqual(self.console.asked, [])
        key.unlink()  # no private key at all is refused too
        self.assertEqual(self.run_reporter("2026-10-28", None, "--data-dir", str(data)), 1)
        private_key(data)
        self.assertEqual(self.run_reporter("2026-10-28", None, "--data-dir", str(data)), 0)

    def test_a_run_that_stopped_midway_is_replaced(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        stale = self.out / "2026-10-28" / node_id(1)
        stale.mkdir(parents=True)
        (stale / "NODE").write_text("joined, discloses nothing\n")
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        self.assertEqual(self.node_line("2026-10-28", 1), "discloses: checkpoints, history_card/2")
        self.assertEqual(check_reports.check(self.out)[0], [])

    def test_reporter_key_writes_the_public_identity_only(self):
        data = self.dir / "capsules"
        (data / "keys").mkdir(parents=True)
        (data / "self-peer-id").write_text(REPORTER["node_id"])
        (data / "keys" / "node-key.pub.pem").write_text(spki_pem(REPORTER["key_id"]))
        target = self.dir / "reporter-out.json"
        target.write_text((ROOT / "reporter" / "reporter.json").read_text())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(reporter_key.main(["reporter_key.py", str(data), "--write", str(target)]), 0)
        written = json.loads(target.read_text())
        self.assertEqual({k: written[k] for k in ("node_id", "key_id")}, REPORTER)
        self.assertEqual(written["mesh"], "lab")

    def test_the_watchdog_refuses_a_deployed_reporter_that_never_ran(self):
        through = check_reports.dt.date(2026, 10, 28)
        self.assertEqual(check_reports.check(self.out, through, self.reporter)[0],
                         [f"{self.reporter} names a reporter key, but {self.out} holds no report"])
        placeholder = self.dir / "placeholder.json"
        # The placeholder's shape, with the all-zero ids it had before the reporter node existed.
        shape = json.loads((ROOT / "reporter" / "reporter.json").read_text())
        placeholder.write_text(json.dumps(dict(shape, node_id="0" * 64, key_id="0" * 64)))
        self.assertEqual(check_reports.check(self.out, through, placeholder)[0], [])

    def test_check_reports_requires_peer_key_and_the_day_readme(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.assertEqual(self.run_reporter("2026-10-28"), 0)
        (self.out / "2026-10-28" / node_id(1) / "peer-key.json").unlink()
        (self.out / "2026-10-28" / "README.md").unlink()
        self.assertEqual(sorted(check_reports.check(self.out)[0]),
                         [f"2026-10-28/{node_id(1)}: missing peer-key.json", "2026-10-28: missing README.md"])

    def test_check_reports_refuses_anything_beside_the_answers(self):
        self.list_nodes(entry(node_id(1), key_id(1)))
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "absence"}},
                                   {node_id(1): key_id(1)})
        self.run_reporter("2026-10-28")
        node = self.out / "2026-10-28" / node_id(1)
        (node / "score.json").write_text("{}")
        self.assertIn(f"2026-10-28/{node_id(1)}: unexpected file(s) score.json", check_reports.check(self.out)[0])
        (node / "score.json").unlink()
        (node / "history_card.verification").write_text("verified checkpoints=1\n")
        self.assertIn(f"2026-10-28/{node_id(1)}: history_card.verification says verified but the answer is absent",
                      check_reports.check(self.out)[0])
        (self.out / "2026-10-28" / "ranking.md").write_text("")
        self.assertIn("2026-10-28: unexpected entry ranking.md", check_reports.check(self.out)[0])


class RunDailyTest(unittest.TestCase):
    """run_daily.sh in a throwaway loop clone that pushes its reports to a scratch loop-data repository."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        tmp = Path(self.tmp.name)
        self.origin, self.clone, data = tmp / "origin.git", tmp / "loop", tmp / "capsules"
        self.data_origin, self.data = tmp / "loop-data.git", tmp / "loop-data"
        self.env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
                    "CAPSULES_DATA_DIR": str(data), "LOOP_DATA_DIR": str(self.data)}
        self.env.pop("CAPSULES_PEER_KEYS", None)
        self.git(tmp, "init", "--quiet", "--bare", "-b", "main", str(self.origin))
        self.git(tmp, "init", "--quiet", "-b", "main", str(self.clone))
        (self.clone / "scripts").mkdir()
        for name in ("check_nodes.py", "check_reports.py", "daily_report.py", "report_layout.py", "reporter_key.py",
                     "run_daily.sh", "loop_data.sh", "resolve_deps.py", "check_versions_lock.py"):
            shutil.copy2(ROOT / "scripts" / name, self.clone / "scripts" / name)
        shutil.copy2(ROOT / "versions.lock", self.clone / "versions.lock")
        (self.clone / "reporter").mkdir()
        (self.clone / "reporter" / "reporter.json").write_text(json.dumps(REPORTER))
        (self.clone / "nodes").mkdir()
        (self.clone / "nodes" / f"{node_id(1)}.json").write_text(json.dumps(entry(node_id(1), key_id(1))))
        (self.clone / "README.md").write_text("loop\n")
        self.seed(self.clone, self.origin)
        self.git(tmp, "init", "--quiet", "--bare", "-b", "main", str(self.data_origin))
        self.git(tmp, "init", "--quiet", "-b", "main", str(self.data))
        (self.data / "reports" / "daily").mkdir(parents=True)
        (self.data / "reports" / "daily" / ".gitkeep").write_text("")
        (self.data / "README.md").write_text("loop-data\n")
        self.seed(self.data, self.data_origin)
        (data / "keys").mkdir(parents=True)
        (data / "self-peer-id").write_text(REPORTER["node_id"] + "\n")
        (data / "keys" / "node-key.pub.pem").write_text(spki_pem(REPORTER["key_id"]))
        private_key(data)
        self.console = FakeConsole({node_id(1): {"checkpoints": "verified", "history_card": "verified"}},
                                   {node_id(1): key_id(1)})
        self.env["LOOP_CONSOLE"] = self.console.url
        self.loop_head = self.head(self.origin)

    def tearDown(self):
        # The loop clone is only read: nothing committed there, nothing pushed to loop, whatever the run did.
        self.assertEqual(self.head(self.origin), self.loop_head)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD").strip(), self.loop_head)
        status = self.git(self.clone, "status", "--porcelain").splitlines()
        self.assertEqual([l for l in status if "__pycache__" not in l], [])
        self.console.close()
        self.tmp.cleanup()

    def seed(self, repo, origin):
        self.git(repo, "config", "user.name", "reporter")
        self.git(repo, "config", "user.email", "reporter@example.invalid")
        self.git(repo, "add", ".")
        self.git(repo, "commit", "--quiet", "-m", "seed")
        self.git(repo, "remote", "add", "origin", str(origin))
        self.git(repo, "push", "--quiet", "-u", "origin", "main")

    def git(self, cwd, *args):
        return subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def run_daily(self):
        return subprocess.run(["bash", str(self.clone / "scripts" / "run_daily.sh")], cwd=self.clone,
                              env=self.env, capture_output=True, text=True)

    def head(self, origin):
        return self.git(origin, "rev-parse", "main").strip()

    def origin_head(self):
        return self.head(self.data_origin)

    def test_a_report_is_pushed_to_loop_data_main_and_touches_only_reports_daily(self):
        before = self.origin_head()
        done = self.run_daily()
        self.assertEqual(done.returncode, 0, done.stderr)
        changed = self.git(self.data_origin, "diff", "--name-only", before, "main").split()
        self.assertTrue(changed)
        self.assertTrue(all(name.startswith("reports/daily/") for name in changed), changed)
        self.assertTrue(any(name.endswith("checkpoints.response.json") for name in changed), changed)
        self.assertIn("report: daily", self.git(self.data_origin, "log", "-1", "--format=%s", "main"))
        self.assertFalse((self.clone / "reports").exists())  # no raw byte lands in the loop clone

    def test_loop_data_dir_is_required(self):
        before = self.origin_head()
        for value in (None, "", str(self.clone), str(Path(self.tmp.name) / "nowhere")):
            if value is None:
                self.env.pop("LOOP_DATA_DIR", None)
            else:
                self.env["LOOP_DATA_DIR"] = value
            done = self.run_daily()
            self.assertEqual(done.returncode, 1, (value, done.stderr))
            self.assertIn("LOOP_DATA_DIR", done.stderr)
            self.assertEqual(self.console.asked, [])
        self.assertEqual(self.origin_head(), before)

    def test_a_local_commit_outside_reports_daily_is_not_pushed(self):
        before = self.origin_head()
        (self.data / "README.md").write_text("changed\n")
        self.git(self.data, "commit", "--quiet", "-am", "local change")
        done = self.run_daily()
        self.assertEqual(done.returncode, 1)
        self.assertIn("outside reports/daily", done.stderr)
        self.assertEqual(self.origin_head(), before)

    def test_a_file_added_then_deleted_in_local_commits_is_not_pushed(self):
        before = self.origin_head()
        (self.data / "secret.txt").write_text("not for the repo\n")
        self.git(self.data, "add", "secret.txt")
        self.git(self.data, "commit", "--quiet", "-m", "add")
        self.git(self.data, "rm", "--quiet", "secret.txt")
        self.git(self.data, "commit", "--quiet", "-m", "remove")
        done = self.run_daily()
        self.assertEqual(done.returncode, 1)
        self.assertIn("secret.txt", done.stderr)
        self.assertEqual(self.origin_head(), before)

    def test_a_failed_commit_fails_the_run(self):
        before = self.origin_head()
        self.git(self.data, "config", "--unset", "user.email")
        self.git(self.data, "config", "user.useConfigOnly", "true")
        done = self.run_daily()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertEqual(self.origin_head(), before)

    def test_no_git_identity_is_refused_before_asking_anyone(self):
        before = self.origin_head()
        self.git(self.data, "config", "--unset", "user.email")
        self.git(self.data, "config", "--unset", "user.name")
        self.git(self.data, "config", "user.useConfigOnly", "true")
        done = self.run_daily()
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("no git identity to commit with", done.stderr)
        self.assertEqual(self.console.asked, [])
        self.assertEqual(self.git(self.data, "status", "--porcelain"), "")
        self.assertEqual(self.origin_head(), before)

    def test_it_runs_only_on_main(self):
        before = self.origin_head()
        self.git(self.data, "checkout", "--quiet", "-b", "other")
        done = self.run_daily()
        self.assertEqual(done.returncode, 1)
        self.assertIn("not on main", done.stderr)
        self.git(self.data, "checkout", "--quiet", "main")
        self.git(self.clone, "checkout", "--quiet", "-b", "other")
        done = self.run_daily()
        self.assertEqual(done.returncode, 1)
        self.assertIn("not on main: the loop clone", done.stderr)
        self.git(self.clone, "checkout", "--quiet", "main")
        self.assertEqual(self.origin_head(), before)


if __name__ == "__main__":
    unittest.main()
