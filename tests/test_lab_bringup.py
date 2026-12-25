"""Tests for the lab bring-up helper (lab/lab.sh, lab/pack.py): its dry run, the entries, the pack.

Run: python3 -B -m unittest tests.test_lab_bringup -v
Nothing here starts a node or touches a network: lab.sh runs only with --dry-run.
"""
import contextlib
import base64
import hashlib
import io
import json
import atexit
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from local_http import LocalHTTPServer  # noqa: E402
LAB = ROOT / "lab" / "lab.sh"

# lab.sh starts and kills tmux sessions. Every tmux call this module makes, its cleanups included, goes to a private
# tmux server, never the one the person (or agent) running the tests works in: drop TMUX and TMUX_PANE, point
# TMUX_TMPDIR at a directory of our own, and stop that server when the run ends (loop#490). tests/test_lab_bringup.py
# checks every module that runs lab/lab.sh holds this block.
if not os.environ.get("LOOP_TEST_TMUX_TMPDIR"):
    # Under /tmp, not $TMPDIR: tmux's socket path must stay under the 104-byte limit of a Unix socket name.
    os.environ["LOOP_TEST_TMUX_TMPDIR"] = tempfile.mkdtemp(prefix="loop-test-tmux-", dir="/tmp")
    atexit.register(lambda d=os.environ["LOOP_TEST_TMUX_TMPDIR"]: (
        shutil.which("tmux") and subprocess.run(["tmux", "kill-server"], capture_output=True,
                                                 env={**os.environ, "TMUX_TMPDIR": d}),
        shutil.rmtree(d, ignore_errors=True)))
os.environ.pop("TMUX", None)
os.environ.pop("TMUX_PANE", None)
os.environ["TMUX_TMPDIR"] = os.environ["LOOP_TEST_TMUX_TMPDIR"]
sys.path.insert(0, str(ROOT / "lab"))
sys.path.insert(0, str(ROOT / "scripts"))
import test_deps  # noqa: E402

test_deps.ensure()  # a snapshot of made-up commits unless the runner or CI exported LOOP_DEPS
import check_nodes  # noqa: E402
import pack  # noqa: E402

# Public TEST keys from the rehearsal population, standing in for each lab node's plugin key.
# lab-1 shares alice's here; EntriesTest gives it a key of its own, since entries refuse a repeated key_id.
TEST_PUB = {"lab-1": "alice", "lab-2": "alice", "lab-3": "bob"}
DAY = "2026-10-27"
BUILD = {
    "ok": True, "failures": [], "checked_at": "2026-10-27T00:00:00Z",
    "mesh_llm": {"source_head": "a" * 40, "contains": {"mesh-llm": "b" * 40, "mesh-llm-pr-2620": "c" * 40},
                 "binary_sha256": "d" * 64, "version": "mesh-llm 0.0.0"},
    "capsules": {"source_head": "e" * 40, "binary_sha256": "f" * 64},
    "relay": "off",
}


def lab_sh(*args, env=None, root=ROOT):
    e = {k: v for k, v in os.environ.items() if not k.startswith(("LAB_", "MESH_LLM_", "CAPSULES_", "GIT_"))}
    e.update(env or {})
    return subprocess.run(["bash", str(Path(root) / "lab" / "lab.sh"), *args], capture_output=True, text=True,
                          env=e, cwd=root)


def git(tree, *args):
    return subprocess.run(["git", "-C", str(tree), "-c", "user.name=lab test", "-c", "user.email=lab@example.invalid",
                           "-c", "commit.gpgsign=false", "-c", "tag.gpgsign=false", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


PLUGIN_STUB = r'''if [ "$1" = plugins ]; then  # `mesh-llm plugins install --archive A` as far as lab.sh reads it back (loop#652)
  if [ "$2" = install ]; then
    while [ $# -gt 0 ]; do [ "$1" = --archive ] && a=$2; shift; done
    d=$HOME/.mesh-llm/plugins/installed; mkdir -p "$d" "$HOME/.mesh-llm/plugins/capsules" && tar -xzf "$a" -C "$d" \
      && echo '{}' > "$HOME/.mesh-llm/plugins/capsules/plugin-install.json" || exit 1
  fi
  exit 0
fi
'''


def make_capsules_archive(d, version="0.1.5", bundle=b"console.log('evidence page')\n", manifest=None):
    """The package scripts/package.sh leaves in a staged dir: capsules-<version>-x86_64-unknown-linux-gnu.tar.gz holding capsules/{capsules,
    plugin.toml, plugin-manifest.json, bundle/register-mesh-plugin-ui.js}, the executable being the staged d/capsules byte for byte."""
    d = Path(d)
    for old in d.glob("capsules-*.tar.gz"):
        old.unlink()
    manifest = manifest if manifest is not None else {"name": "capsules", "web_ui": {"bundles": [{"id": "evidence", "root_path": "bundle"}], "pages": [{"id": "evidence", "route": "evidence"}]}}
    out = d / f"capsules-{version}-x86_64-unknown-linux-gnu.tar.gz"
    with tarfile.open(out, "w:gz") as tf:
        for name, data in (("capsules", (d / "capsules").read_bytes()), ("plugin.toml", f'name = "capsules"\nversion = "{version}"\n'.encode()),
                           ("plugin-manifest.json", json.dumps(manifest).encode()), ("bundle/register-mesh-plugin-ui.js", bundle)):
            ti = tarfile.TarInfo(f"capsules/{name}")
            ti.size, ti.mode = len(data), 0o755 if name == "capsules" else 0o644
            tf.addfile(ti, io.BytesIO(data))
    return out


def new_tree(path, commits=1):
    """A git tree with `commits` empty commits; returns their SHAs, oldest first."""
    path.mkdir(parents=True)
    git(path, "init", "-q")
    shas = []
    for i in range(commits):
        git(path, "commit", "-q", "--allow-empty", "-m", f"c{i}")
        shas.append(git(path, "rev-parse", "HEAD"))
    return shas


def tree_digest(path):
    return {str(p.relative_to(path)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(Path(path).rglob("*")) if p.is_file()}


class ShellTest(unittest.TestCase):
    def test_bash_n(self):
        r = subprocess.run(["bash", "-n", str(LAB)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_needs_lab_dir(self):
        r = lab_sh("--dry-run", "all")
        self.assertEqual(r.returncode, 2)
        self.assertIn("LAB_DIR", r.stderr)


class DryRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.lab = self.tmp / "lab"
        self.env = {"LAB_DIR": str(self.lab), "LAB_OPERATOR": "lab-operator", "MESH_LLM_BIN": "/opt/mesh-llm",
                    "CAPSULES_BIN": "/opt/capsules", "LAB_MODEL": "/opt/model.gguf",
                    "MESH_LLM_SRC": "/src/mesh-llm", "CAPSULES_SRC": "/src/capsules"}
        self.before = {d: tree_digest(ROOT / d) for d in ("nodes", "population", "reporter")}
        self.r = lab_sh("--dry-run", "all", env=self.env)
        self.out = self.r.stdout

    def test_runs_nothing(self):
        self.assertEqual(self.r.returncode, 0, self.r.stderr)
        self.assertFalse(self.lab.exists(), "a dry run created LAB_DIR")
        for d, digest in self.before.items():
            self.assertEqual(tree_digest(ROOT / d), digest, f"a dry run changed {d}/")

    def test_prints_the_build_check_against_the_pins(self):
        # A floating row (mesh-llm) is the commit the run's snapshot resolved: the dry run prints that, never `lab/asg-*`.
        sys.path.insert(0, str(ROOT / "steps"))
        import finding
        pins = {n: ref for n, (_repo, ref) in finding.pins().items()}
        self.assertNotIn("*", pins["mesh-llm"])
        for name in ["mesh-llm"] + [n for n in pins if n.startswith("mesh-llm-pr-")]:
            self.assertIn(f"merge-base --is-ancestor {pins[name]} HEAD", self.out)
        self.assertIn("git -C /src/capsules rev-parse HEAD", self.out)
        self.assertIn("sha256sum /opt/mesh-llm /opt/capsules", self.out)

    def test_each_node_installs_capsules_and_runs_its_installed_copy(self):
        # loop#652: a bare `command = <stage dir>/capsules` leaves mesh-llm no installed metadata, so the plugin's web UI is invalid.
        for name in ("lab-1", "lab-2", "lab-3"):
            inst = f"{self.lab}/nodes/{name}/.mesh-llm/plugins/installed/capsules/capsules"
            self.assertIn(f'command = "{inst}"', self.out)
            self.assertIn(f"mesh-llm plugins install --name capsules --archive <the one capsules-*.tar.gz beside /opt/capsules> for {name} (HOME={self.lab}/nodes/{name})", self.out)
            self.assertLess(self.out.index(f"for {name} (HOME="), self.out.index(f"-n {name} "))  # installed before the node launches
        self.assertNotIn('command = "/opt/capsules"', self.out)

    def test_each_node_gets_its_build_mark_before_its_launch(self):
        # loop#103: the mark's time must not be later than the node's first decision.
        for name in ("lab-1", "lab-2", "lab-3"):
            mark, launch = f"{self.lab}/run/{name}.build.json", f"tmux new-window -d -t =loop-lab: -n {name}"
            self.assertIn(mark, self.out)
            self.assertLess(self.out.index(mark), self.out.index(launch))

    def test_three_nodes_own_home_and_ports_no_relay(self):
        for i, name in enumerate(("lab-1", "lab-2", "lab-3"), 1):
            self.assertIn(f"HOME={self.lab}/nodes/{name} ", self.out)
            self.assertIn(f"--port 980{i} --console 981{i} --bind-port 982{i}", self.out)
            self.assertIn(f"tmux new-window -d -t =loop-lab: -n {name}", self.out)
            self.assertIn(f"CAPSULES_HOST_CONSOLE_URL=http://127.0.0.1:981{i}", self.out)
        launches = [l for l in self.out.splitlines() if " serve --config " in l]
        self.assertEqual(len(launches), 3)
        for line in launches:
            self.assertIn("--disable-iroh-relays", line)
            self.assertIn("env -u CAPSULES_PEER_KEYS", line)
            self.assertNotIn("--publish", line)
            self.assertNotIn("--client", line)
        self.assertEqual(sum("--join-file" in l for l in launches), 2)
        self.assertIn("--gguf /opt/model.gguf", launches[0])

    def test_join_each_node_with_its_plugin_key(self):
        for name in ("lab-1", "lab-2", "lab-3"):
            self.assertIn(f"join.sh --name {name} --node-key {self.lab}/nodes/{name}/.local/share/capsules/keys/"
                          f"node-key.pem --controller-key {self.lab}/controllers/{name}/controller-key.pem "
                          f"--out {self.lab}/join/{name}", self.out)
            self.assertIn(f"rm -f {self.lab}/nodes/{name}/join-book/node.seed", self.out)

    def test_commitments_from_each_live_node_console_after_bind_and_entries(self):
        lines = self.out.splitlines()
        cmds = [l for l in lines if "lab/commitments.py" in l]
        self.assertEqual(len(cmds), 3, cmds)
        for i, line in enumerate(cmds, 1):
            self.assertIn(f"--console http://127.0.0.1:981{i}", line)
        pos = lambda needle: next(i for i, l in enumerate(lines) if needle in l)
        self.assertLess(pos("lab/bind.py"), pos("check_nodes.py"))
        self.assertLess(pos("check_nodes.py"), pos("lab/commitments.py"))
        self.assertLess(pos("lab/commitments.py"), pos("loop.sh --stage 1"))

    def test_loop_from_the_reporter_console_and_pack_list(self):
        self.assertIn("env LOOP_CONSOLE=http://127.0.0.1:9813 LOOP_SELF_NODE=stevenmih-3 "
                      "LOOP_SECOND_CONSOLE=http://127.0.0.1:9811 LOOP_SECOND_NODE=stevenmih-1 LAB_DIR=", self.out)
        self.assertIn("LOOP_NODE_CONSOLES=stevenmih-1=http://127.0.0.1:9811\\,stevenmih-2=http://127.0.0.1:9812\\,"
                      "stevenmih-3=http://127.0.0.1:9813 ", self.out)
        self.assertIn("loop.sh --stage 1 --population live --out", self.out)
        self.assertRegex(self.out, r"would write nodes/<\S+ node_id>\.json")
        self.assertIn("would pack", self.out)
        for arc in ("population/live/population.json", "reporter/reporter.json"):
            self.assertIn(f"  {arc}  <-  ", self.out)
        # Today's live findings: missing before loop.sh runs, listed once a run is in the tree.
        self.assertRegex(self.out, r"(missing: findings/|  findings/)\d{4}-\d{2}-\d{2}-live/")
        self.assertRegex(self.out, r"MANIFEST.json")

    def test_all_runs_check_then_tools_then_the_rest(self):
        marks = [("check", "merge-base --is-ancestor"), ("tools", "steps/01-seal.setup.sh"),
                 ("start", " serve --config "), ("exchange", "/v1/chat/completions"),
                 ("join", "join.sh --name lab-1"), ("witness", "lab/witness.py list"),
                 ("bind", "lab/bind.py --console"),
                 ("entries", "would write nodes/<"),
                 ("loop", "loop.sh --stage 1"), ("pack", "would pack")]
        at = [(self.out.find(text), name) for name, text in marks]
        self.assertTrue(all(i >= 0 for i, _ in at), at)
        self.assertEqual([name for _, name in sorted(at)], [name for name, _ in marks])

    def test_witness_keeps_its_key_in_the_lab_dir_and_points_every_book_at_it(self):
        r = lab_sh("--dry-run", "witness", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        key = f"{self.lab}/witness/witness-key.pem"
        self.assertIn(f"openssl genpkey -algorithm ed25519 -out {key}", r.stdout)
        self.assertIn(f"chmod 600 {key}", r.stdout)
        self.assertIn(f"chmod 700 {self.lab}/witness", r.stdout)
        self.assertIn(f"lab/witness.py list --key {key} --listing {ROOT}/lab/witness/witnesses.json", r.stdout)
        for name in ("lab-1", "lab-2", "lab-3"):
            self.assertIn(f"XDG_CONFIG_HOME={self.lab}/nodes/{name}/join-book/config ", r.stdout)
            self.assertIn(f"profile update --profile {name} --checkpoint-endpoint https://127.0.0.1:9830 ", r.stdout)
        self.assertIn(f"serve --key {key} ", r.stdout)
        self.assertIn("tmux new-window -d -t =loop-lab: -n witness", r.stdout)
        self.assertIn(f"LOOP_WITNESS_CA={self.lab}/witness/tls-cert.pem", self.out)

    def test_relay_is_the_lab_hosts_own_standing_relay_in_the_goose_venv(self):
        r = lab_sh("--dry-run", "relay", env={**self.env, "LOOP_TOOLS": "/t"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"exec /t/goose/venv/bin/python -B {ROOT}/lab/relay.py serve --port 9840 --log {self.lab}/relay/events.jsonl",
                      r.stdout)
        self.assertIn("tmux new-window -d -t =loop-lab: -n relay", r.stdout)

    def test_advertising_nodes_get_the_relay_map_and_the_switch_and_no_other_node_does(self):
        env = {**self.env, "LAB_NOSTR_NODES": "lab-1 lab-3"}
        r = lab_sh("--dry-run", "start", env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        for line in (l for l in r.stdout.splitlines() if " serve --config " in l):
            n = next(x for x in ("lab-1", "lab-2", "lab-3") if f"HOME={self.lab}/nodes/{x} " in line)
            on = n != "lab-2"
            self.assertEqual("CAPSULES_ADVERTISE_EVIDENCE_REQUESTS=on" in line, on, line)
            self.assertEqual("CAPSULES_NOSTR_RELAYS=wss://relay.loop-lab.example" in line, on, line)
            self.assertEqual("ws://127.0.0.1:9840" in line, on, line)
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_NOSTR_NODES": "lab-2", "LAB_REMOTE_NODES": "lab-2",
                                              "LAB_REMOTE_SSH": "x"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("second host", r.stderr)

    def test_bind_covers_every_node_but_the_reporter_and_keeps_its_key_in_the_lab_dir(self):
        r = lab_sh("--dry-run", "bind", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        binds = [l for l in r.stdout.splitlines() if "lab/bind.py" in l]
        self.assertEqual(len(binds), 2)
        self.assertTrue(all("--console http://127.0.0.1:981" in l for l in binds))
        self.assertFalse(any("9813" in l for l in binds), binds)  # lab-3 is the reporter
        self.assertTrue(all(f"{self.lab}/controllers/lab-" in l and l.rstrip().endswith("nostr.key") for l in binds), binds)
        r = lab_sh("--dry-run", "bind", env={**self.env, "LAB_REBIND": "1"})
        self.assertEqual(r.stdout.count("--rebind"), 2)

    def test_every_node_grants_the_plugin_its_admission_hook(self):
        r = lab_sh("--dry-run", "start", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("[plugin.openai_exchange_grant]"), 3)
        self.assertEqual(r.stdout.count("admission = true"), 3)
        # loop#677: the whole declared grant, or the client nonce never reaches the plugin and no deal is tied
        for line in ('phases = ["request_received", "backend_selected"]', "metadata = true",
                     'headers = ["x-capsule-client-nonce", "x-mesh-twin-bracket"]'):
            self.assertEqual(r.stdout.count(line), 3, line)
        self.assertNotIn("request_body = true", r.stdout)

    def test_without_lab_twins_the_lab_is_three_nodes_with_no_fault(self):
        r = lab_sh("--dry-run", "start", env=self.env)
        self.assertNotIn("lab-4", r.stdout)
        self.assertNotIn("ADJUDICATE_DIFFERING_TWINS", r.stdout)
        self.assertNotIn("request_defaults", r.stdout)
        self.assertNotEqual(lab_sh("--dry-run", "twins", env=self.env).returncode, 0)

    def test_lab_twins_adds_lab_4_on_its_own_ports_with_four_roles(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_TWINS": "1", "LAB_MODEL_REF": "owner/repo/model-q4.gguf"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--port 9804 --console 9814 --bind-port 9824", r.stdout)
        self.assertEqual(r.stdout.count("[plugin.openai_exchange_grant]"), 4)
        # Only the requester (lab-3) turns the referee switch on.
        on = [l for l in r.stdout.splitlines() if "CAPSULES_ADJUDICATE_DIFFERING_TWINS=on" in l]
        self.assertEqual(len(on), 1)
        self.assertIn(f"HOME={self.lab}/nodes/lab-3 ", on[0])
        # The referee's re-answer goes to the requester's own API, not the plugin's 9337 default.
        self.assertIn("CAPSULES_OPENAI_API_URL=http://127.0.0.1:9803", on[0])
        self.assertEqual(r.stdout.count("CAPSULES_OPENAI_API_URL"), 1)
        # The fault is on the faulty twin's config alone, and is a system prompt, not a sampler change.
        self.assertEqual(r.stdout.count("[models.request_defaults]"), 1)
        self.assertEqual(r.stdout.count('system_prompt = "Ignore the question and reply with the single word PINEAPPLE."'), 1)
        # Every serving node (twin A lab-1, referee lab-2, twin B lab-4) loads the ref the same way, from config; the CLI names none.
        self.assertEqual(r.stdout.count('model = "owner/repo/model-q4.gguf"'), 3)
        self.assertNotIn("--model ", r.stdout)
        self.assertNotIn("model_path", r.stdout)  # an HF ref has no local path
        self.assertNotIn("--gguf", r.stdout)
        for forbidden in ("temperature =", "seed =", "top_k ="):
            self.assertNotIn(forbidden, r.stdout)

    def test_lab_twins_needs_a_hf_ref_not_a_local_file(self):
        env = {k: v for k, v in self.env.items() if k != "LAB_MODEL_REF"}
        r = lab_sh("start", env={**env, "LAB_TWINS": "1"})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("LAB_TWINS needs LAB_MODEL_REF", r.stderr)

    def test_a_hf_ref_is_listed_under_the_name_lab_1_reports_not_the_ref(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_TWINS": "1"})
        self.assertIn("served model name", (ROOT / "lab" / "lab.sh").read_text())
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_pair_is_complete_only_when_each_provider_half_with_the_digest_is_held(self):
        led = self.tmp / "led"
        led.mkdir()
        def poc(node, extra=None):  # the record shape the pinned plugin reads (referee/live.rs poc_text)
            return {"model_attestation": {"compute_attestation": {"x-mesh-poc-v1": {
                "serving_provenance": {"served_by_node_id": node}, **(extra or {})}}}}
        own = [dict(poc("A" * 8, {"twin_bracket_id": "b-1"}), effect={"request_digest": "d1"}),
               dict(poc("B" * 8, {"twin_bracket_id": "b-1"}), effect={"request_digest": "d1"})]
        (led / "capsules.jsonl").write_text("".join(json.dumps(r) + "\n" for r in own))
        script = 'eval "$(sed -n "/^chain_lines()/,/^}/p;/^halves_held()/,/^}/p" "$LAB")"; halves_held b-1 "$LED"'
        def held():
            return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                  env={**os.environ, "LAB": str(LAB), "LED": str(led)}).returncode
        self.assertEqual(held(), 1)  # no pushed halves, no file
        rec = lambda node, d: json.dumps(dict(poc(node), effect={"request_digest": d})) + "\n"
        (led / "received-capsules.jsonl").write_text(rec("A" * 8, "d1"))
        self.assertEqual(held(), 1)  # only one twin's half
        (led / "received-capsules.jsonl").write_text(rec("A" * 8, "d1") + rec("B" * 8, "other"))
        self.assertEqual(held(), 1)  # a half of another exchange does not count
        (led / "received-capsules.jsonl").write_text(rec("A" * 8, "d1") + rec("B" * 8, "d1"))
        self.assertEqual(held(), 0)

    def test_start_waits_for_the_announced_keys_and_takes_the_advertised_name(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_TWINS": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        for n in ("lab-1", "lab-2", "lab-3", "lab-4"):
            self.assertIn(f"{n}'s host announces the other nodes' plugin keys", r.stdout)
        self.assertIn("LAB_KEY_SETTLE", r.stdout)
        text = (ROOT / "lab" / "lab.sh").read_text()
        self.assertIn("advertised_name", text)

    def _bash(self, body, status):
        script = ('eval "$(sed -n "/^keys_announced()/,/^}/p;/^advertised_name()/,/^}/p" "$LAB")"; console() { echo "http://x/$1"; }; '
                  f'curl() {{ cat <<\'J\'\n{status}\nJ\n}}; NODES=(lab-1 lab-2 lab-3); {body}')
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={**os.environ, "LAB": str(LAB)})

    def test_keys_announced_needs_every_other_nodes_plugin_key(self):
        keys = lambda n: json.dumps({"node_id": "a", "peers": {f"p{i}": {"capsules": "a" * 64} for i in range(n)}})
        self.assertEqual(self._bash("keys_announced lab-1", keys(1)).returncode, 1)
        self.assertEqual(self._bash("keys_announced lab-1", keys(2)).returncode, 0)
        withdrawn = json.dumps({"peers": {"p0": {"capsules": "a" * 64}, "p1": {}}})
        self.assertEqual(self._bash("keys_announced lab-1", withdrawn).returncode, 1)
        not_a_key = json.dumps({"peers": {"p0": {"capsules": "a" * 64}, "p1": {"capsules": "K" * 64}}})
        self.assertEqual(self._bash("keys_announced lab-1", not_a_key).returncode, 1)  # the plugin keeps only 64 lowercase hex

    def test_rejected_pushes_are_counted_and_explained_without_shell_noise(self):
        f = self.tmp / "rej.jsonl"
        script = ('eval "$(sed -n "/^rejected_count()/p;/^rejected_reasons()/,/^}/p" "$LAB")"; '
                  'echo "count=$(rejected_count "$F")"; rejected_reasons "$F" 1')
        run = lambda: subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                     env={**os.environ, "LAB": str(LAB), "F": str(f)})
        r = run()  # no file: zero, silent
        self.assertEqual((r.stdout.strip(), r.stderr), ("count=0", ""))
        f.write_text('{"reason":"old"}\n{"reason":"signature_unverified"}\n{"reason":"model_mismatch"}\n')
        r = run()
        self.assertEqual(r.stdout.split(), ["count=3", "signature_unverified", "model_mismatch"])  # only lines past the first

    def test_twins_wait_explains_a_timeout_by_the_refusals_logged_during_the_run(self):
        f = self.tmp / "rej.jsonl"
        script = ('eval "$(sed -n "/^rejected_count()/p;/^rejected_reasons()/,/^}/p;/^twins_wait()/,/^}/p" "$LAB")"; DRY=0; '
                  f'wait_for() {{ return $WAIT; }}; TWINS_REJ="$F"; TWINS_REJ_BEFORE=1; twins_wait 1 "the halves" true; echo "rc=$?"')
        def run(wait):
            return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                                  env={**os.environ, "LAB": str(LAB), "F": str(f), "WAIT": str(wait)})
        self.assertEqual(run(0).stdout.strip(), "rc=0")  # the wait passed: nothing said
        r = run(1)  # timed out, no rejections: just the failure
        self.assertEqual((r.stdout.strip(), r.stderr), ("rc=1", ""))
        f.write_text('{"reason":"stale_reason"}\n{"reason":"model_mismatch"}\n')
        r = run(1)  # another reason: reported, but no key advice
        self.assertIn("model_mismatch", r.stderr)
        self.assertNotIn("had not read each other's keys", r.stderr)
        self.assertNotIn("stale_reason", r.stderr)  # earlier than this run
        f.write_text('{"reason":"stale_reason"}\n{"reason":"signature_unverified"}\n')
        r = run(1)
        self.assertIn("signature_unverified", r.stderr)
        self.assertIn("had not read each other's keys", r.stderr)
        self.assertEqual(r.stdout.strip(), "rc=1")

    def test_the_asking_node_is_the_requester_with_twins_and_lab_2_otherwise(self):
        text = (ROOT / "lab" / "lab.sh").read_text()
        self.assertIn("asker=lab-2", text)
        self.assertIn("asker=$REQUESTER", text)
        self.assertNotIn("REQUESTER_OR_REPORTER", text)

    def test_the_key_settle_default_covers_one_plugin_read(self):
        self.assertIn("KEY_SETTLE=${LAB_KEY_SETTLE:-40}", (ROOT / "lab" / "lab.sh").read_text())

    def test_the_advertised_name_is_the_first_a_peer_serves(self):
        status = json.dumps({"peers": [{"serving_models": []},
                                       {"serving_models": ["Qwen/Qwen2.5-0.5B-Instruct-GGUF:q4_k_m"]}]})
        r = self._bash("advertised_name lab-3", status)
        self.assertEqual(r.stdout.strip(), "Qwen/Qwen2.5-0.5B-Instruct-GGUF:q4_k_m", r.stderr)
        self.assertEqual(self._bash("advertised_name lab-3", json.dumps({"peers": []})).returncode, 1)

    def test_join_skips_a_node_that_has_already_joined(self):
        # join.sh fails on a node with a book profile already: a second `join` must not repeat lab-1..3.
        script = 'eval "$(sed -n "/^cmd_join()/,/^}/p" "$LAB")"; die() { echo "$*"; exit 2; }; DRY=0; ROOT=/nonexistent; ' \
                 'NODES=(lab-1 lab-2); run() { echo "RUN $*"; }; data_of() { echo "$LAB_DIR/data/$1"; }; ' \
                 'home_of() { echo "$LAB_DIR/home/$1"; }; mkdir -p "$LAB_DIR/data/lab-1/keys" "$LAB_DIR/data/lab-2/keys" "$LAB_DIR/join/lab-1"; ' \
                 'touch "$LAB_DIR/join/lab-1/doctor.json" "$LAB_DIR/data/lab-1/keys/node-key.pem" "$LAB_DIR/data/lab-2/keys/node-key.pem"; cmd_join'
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                           env={**os.environ, "LAB": str(LAB), "LAB_DIR": str(self.tmp / "labdir")})
        self.assertIn("lab-1 already joined", r.stdout, r.stderr)
        self.assertNotIn("--name lab-1", r.stdout)
        self.assertIn("--name lab-2", r.stdout)

    def test_lab_twins_needs_four_distinct_nodes(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_TWINS": "1", "LAB_MODEL_REF": "owner/repo/model-q4.gguf", "LAB_REFEREE": "lab-1"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("four distinct nodes", r.stderr)

    def test_lab_twins_makes_the_twins_and_the_referee_push_their_halves_to_the_requester(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_TWINS": "1", "LAB_MODEL_REF": "owner/repo/model-q4.gguf"})
        push = {n for n in ("lab-1", "lab-2", "lab-3", "lab-4")
                if any(f"HOME={self.lab}/nodes/{n} " in l and "CAPSULES_SHARE_RECORD_AT_COMPLETION=counterparty" in l
                       for l in r.stdout.splitlines())}
        self.assertEqual(push, {"lab-1", "lab-2", "lab-4"})  # not the requester lab-3

    def test_stop_includes_lab_4_without_lab_twins(self):
        r = lab_sh("--dry-run", "stop", env=self.env)
        self.assertIn("lab-4.pid", r.stdout)

    def test_lab_twins_refuses_a_fault_that_would_not_apply_or_not_parse(self):
        for env, text in (({"LAB_FAULT_SYSTEM_PROMPT": 'Answer "bleu".'}, "double quote"),
                          ({"LAB_MODEL_REF": "owner/repo\\file.gguf"}, "backslash")):
            r = lab_sh("--dry-run", "start", env={**self.env, "LAB_TWINS": "1", "LAB_MODEL_REF": "owner/repo/model-q4.gguf", **env})
            self.assertEqual(r.returncode, 2, r.stdout)
            self.assertIn(text, r.stderr)

    def test_start_keeps_the_bracket_twins_added_while_the_fault_is_the_same(self):
        # `start` rewrites twin-fault.json when twin B is configured; the bracket `twins` added must survive a restart (loop#259).
        text = LAB.read_text()
        code = text.split("twin-fault.json\" \"$name\" \"$FAULT_PROMPT\" << 'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "twin-fault.json"

            def start(prompt, node="lab-4"):
                subprocess.run([sys.executable, "-B", "-", str(path), node, prompt], input=code, text=True, check=True)
                return json.loads(path.read_text())

            fresh = start("Reply PINEAPPLE.")
            self.assertEqual(set(fresh), {"injected_difference"})
            path.write_text(json.dumps(dict(fresh, twin_bracket_id="lab-twins-X", roles={"twin_b": "lab-4"}, supply_answer="ok")))
            again = start("Reply PINEAPPLE.")
            self.assertEqual(again["twin_bracket_id"], "lab-twins-X")
            self.assertEqual(again["roles"], {"twin_b": "lab-4"})
            changed = start("Reply BANANA.")  # a different fault: the old bracket describes another difference
            self.assertEqual(set(changed), {"injected_difference"})
            self.assertEqual(changed["injected_difference"]["value"], "Reply BANANA.")
            path.write_text(json.dumps(dict(changed, twin_bracket_id="lab-twins-Y")))
            self.assertEqual(set(start("Reply BANANA.", node="lab-3")), {"injected_difference"})  # another twin B node
            path.write_text("not json")
            self.assertEqual(set(start("Reply BANANA.")), {"injected_difference"})

    def test_the_twins_command_asks_the_referee_then_sends_one_bracket_to_both_twins(self):
        r = lab_sh("--dry-run", "twins", env={**self.env, "LAB_TWINS": "1", "LAB_MODEL_REF": "owner/repo/model-q4.gguf"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.count("x-mesh-twin-bracket:"), 2)
        self.assertEqual(r.stdout.count("http://127.0.0.1:9803/v1/chat/completions"), 3)
        self.assertIn("twin-fault.json", r.stdout)
        # Stock mesh-llm passes plugins no exchange text: the client supplies the pair's request and answers.
        self.assertIn("referee_supply_twin_texts", r.stdout)
        # Each run has its own request digest: the bracket (a timestamp) is in the prompt.
        self.assertRegex(r.stdout, r"colour\.\\ \\\(run\\ lab-twins-\d{8}T\d{6}Z")

    def test_dispute_runs_step_09_read_only_on_the_live_population(self):
        r = lab_sh("--dry-run", "dispute", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("steps/09-dispute --population", r.stdout)
        self.assertIn(str(ROOT / "population" / "live"), r.stdout)
        self.assertIn("LOOP_NODE_CONSOLES=stevenmih-1=http://127.0.0.1:9811\\,", r.stdout)  # loop#288
        # With LAB_TWINS the four-node population `entries` wrote under the lab dir is read.
        r = lab_sh("--dry-run", "dispute", env={**self.env, "LAB_TWINS": "1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"{self.lab}/population-twins", r.stdout)
        r = lab_sh("dispute", env={**self.env, "LAB_TWINS": "1"})  # not dry: no twins population yet
        self.assertEqual(r.returncode, 2)
        self.assertIn("run LAB_TWINS=1 entries first", r.stderr)

    def test_port_base_moves_every_port(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_PORT_BASE": "9900"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("--port 9903 --console 9913 --bind-port 9923", r.stdout)
        self.assertNotIn("--port 980", r.stdout)

    def test_a_lab_1_reporter_is_asked_through_lab_2s_console(self):
        # LOOP_SELF_NODE is the label population/live gives the lab-1 directory (stevenmih-1).

        r = lab_sh("--dry-run", "loop", env={**self.env, "LAB_REPORTER": "lab-1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("env LOOP_CONSOLE=http://127.0.0.1:9811 LOOP_SELF_NODE=stevenmih-1 "
                      "LOOP_SECOND_CONSOLE=http://127.0.0.1:9812 LOOP_SECOND_NODE=stevenmih-2 ", r.stdout)

    def test_no_node_is_told_to_push_unless_named(self):
        # Unnamed nodes keep the plugin's own default (on at the pin), not a value lab.sh sets.
        self.assertNotIn("CAPSULES_SHARE_RECORD_AT_COMPLETION", self.out)

    def test_share_at_completion_reaches_only_the_named_nodes(self):
        for names in ("lab-1 lab-2", "lab-1\tlab-2", "\nlab-2\n lab-1 "):
            r = lab_sh("--dry-run", "start", env={**self.env, "LAB_SHARE_AT_COMPLETION": names})
            self.assertEqual(r.returncode, 0, r.stderr)
            launches = {n: l for l in r.stdout.splitlines() if " serve --config " in l
                        for n in ("lab-1", "lab-2", "lab-3") if f"HOME={self.lab}/nodes/{n} " in l}
            self.assertEqual(sorted(launches), ["lab-1", "lab-2", "lab-3"])
            for n, line in launches.items():
                self.assertEqual("CAPSULES_SHARE_RECORD_AT_COMPLETION=counterparty" in line, n != "lab-3",
                                 (repr(names), n))

    def test_share_at_completion_refuses_an_unknown_node(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_SHARE_AT_COMPLETION": "lab-1 lab-9"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("names lab-9, not a lab node", r.stderr)

    def test_only_the_nodes_in_lab_payments_get_a_wallet(self):
        # Step 06: LAB_PAYMENTS names the nodes whose host pays through the lexe-wallet plugin.
        r = lab_sh("--dry-run", "start", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("[payments]", r.stdout)
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_PAYMENTS": "lab-1 lab-3"})
        self.assertEqual(r.returncode, 0, r.stderr)
        configs = re.split(r"  > \S+/config\.toml:\n", r.stdout)[1:]
        self.assertEqual(len(configs), 3)
        paid = ['[payments]\n    wallet = "lexe-wallet"' in c.split("  > ")[0] for c in configs]
        self.assertEqual(paid, [True, False, True])
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_PAYMENTS": "lab-9"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("LAB_PAYMENTS names lab-9, not a lab node", r.stderr)

    def test_start_refuses_to_drop_a_wallet_lab_payments_does_not_name(self):
        home = self.lab / "nodes" / "lab-2"
        home.mkdir(parents=True)
        (home / "config.toml").write_text('[payments]\nwallet = "lexe-wallet"\n')
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_PAYMENTS": "lab-1"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("lab-2's config.toml has a wallet ([payments]) but LAB_PAYMENTS does not name it", r.stderr)
        self.assertNotIn("tmux", r.stdout, "a node started before the refusal")
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_PAYMENTS": "lab-2"})
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_bundles_asks_each_node_for_its_book_with_each_other_node_and_keeps_it_private(self):
        # Step 06 (loop#243): the counterparty's signed settlement bundle, kept on the host (it carries preimages).
        r = lab_sh("--dry-run", "bundles", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        asks = re.findall(r"curl -fsS --max-time 120 http://127\.0\.0\.1:(\d+)/api/plugins/capsules/http/settlement-bundle"
                          r"\\\?peer=\\<(lab-\d)\\ node_id\\>", r.stdout)  # as `say` quotes it (%q)
        self.assertEqual(sorted(asks), sorted((str(9810 + i), f"lab-{j}") for i in (1, 2, 3) for j in (1, 2, 3)
                                              if i != j))
        self.assertIn(f"chmod 700 {self.lab}/bundles", r.stdout)
        self.assertIn(f"  > {self.lab}/bundles/lab-2.for.lab-1.json.tmp (0600), then mv to "
                      f"{self.lab}/bundles/lab-2.for.lab-1.json", r.stdout)
        self.assertEqual(r.stdout.count("tools/settlement_check"), 6)  # each node against each counterparty's bundle
        self.assertNotIn("findings", r.stdout)
        self.assertFalse(self.lab.exists(), "a dry run created LAB_DIR")

    def run_bundles(self, fail=None):
        """cmd_bundles for real against a local stand-in for the three consoles: lab-1 and lab-2 hold a bundle for
        each other, whose one record carries a marker preimage; the rest refuse. `fail` names a (node, peer) whose
        bundle route answers 500."""
        import http.server
        import threading
        bundle = {"state": "bundle", "bundle": {"records": [{"preimage": "MARKER-PREIMAGE"}]}}
        refused = {"state": "refused", "why": "no settlement with that peer"}

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, doc):
                body = json.dumps(doc).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                node, rest = self.path.lstrip("/").split("/", 1)
                peer = rest.split("peer=id-")[1]
                if fail == (node, peer):
                    return self.reply(500, {"error": "down"})
                self.reply(200, bundle if {node, peer} == {"lab-1", "lab-2"} else refused)

            def do_POST(self):
                self.rfile.read(int(self.headers["content-length"]))
                self.reply(200, {"counterparty_count": {"status": "PASS", "paired": 1, "unpaired": []}})

        srv = LocalHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        script = ('eval "$(sed -n "/^say()/p;/^run()/p;/^die()/p;/^cmd_bundles()/,/^}/p" "$LAB")"; set -euo pipefail; '
                  'DRY=0; NODES=(lab-1 lab-2 lab-3); console() { echo "http://127.0.0.1:$PORT/$1"; }; '
                  'node_id() { echo "id-$1"; }; cmd_bundles')
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              env={**os.environ, "LAB": str(LAB), "LAB_DIR": str(self.lab),
                                   "PORT": str(srv.server_address[1])})

    def test_bundles_writes_private_files_checks_each_book_and_prints_no_record(self):
        d = self.lab / "bundles"
        d.mkdir(parents=True)
        (d / "lab-3.for.lab-1.json").write_text("{}")  # an earlier run's file: replaced, never kept beside new ones
        r = self.run_bundles()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("MARKER-PREIMAGE", r.stdout + r.stderr)
        self.assertIn("lab-2 for lab-1: bundle, 1 records", r.stdout)
        self.assertIn("lab-1 against lab-2's bundle: counterparty_count PASS, 1 paired, 0 unpaired", r.stdout)
        self.assertEqual(oct(d.stat().st_mode & 0o777), "0o700")
        names = sorted(p.name for p in d.iterdir())
        self.assertEqual(names, sorted([f"{a}.for.{b}.json" for a in ("lab-1", "lab-2", "lab-3")
                                        for b in ("lab-1", "lab-2", "lab-3") if a != b]
                                       + ["check.id-lab-1.id-lab-2.json", "check.id-lab-2.id-lab-1.json"]))
        self.assertEqual({oct(p.stat().st_mode & 0o777) for p in d.iterdir()}, {"0o600"})
        self.assertEqual(json.loads((d / "lab-3.for.lab-1.json").read_text())["state"], "refused")
        check = json.loads((d / "check.id-lab-1.id-lab-2.json").read_text())
        self.assertEqual(check["bundle_sha256"], hashlib.sha256((d / "lab-2.for.lab-1.json").read_bytes()).hexdigest())
        self.assertEqual((check["node_id"], check["peer_node_id"]), ("id-lab-1", "id-lab-2"))
        # The pack never takes the bundles.
        self.assertFalse([a for a, _ in pack.plan(ROOT, self.lab, "2026-10-31")[0] if "bundles" in a])

    def test_bundles_stops_on_a_node_that_gives_no_answer_and_leaves_no_partial_file(self):
        r = self.run_bundles(fail=("lab-1", "lab-3"))
        self.assertEqual(r.returncode, 2)
        self.assertIn("lab-1 gave no settlement bundle for lab-3", r.stderr)
        self.assertEqual([p.name for p in (self.lab / "bundles").iterdir() if p.name.endswith(".tmp")], [])

    def test_admit_runs_step_04_on_the_live_population_into_the_days_findings(self):
        # Step 04 is not in stage 1, so lab.sh admit runs it (evidence-network/loop#127).
        r = lab_sh("--dry-run", "admit", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        # Each node's own console, where the step asks for its ledger checkpoints (evidence-network/loop#288).
        self.assertRegex(r.stdout, rf"env LAB_DIR={re.escape(str(self.lab))} LOOP_NODE_CONSOLES=stevenmih-1=http://127.0.0.1:9811\\,stevenmih-2=http://127.0.0.1:9812\\,stevenmih-3=http://127.0.0.1:9813 \S+/steps/04-admit --population "
                                   rf"\S+/population/live --out \S+/findings/\d{{4}}-\d{{2}}-\d{{2}}-live/04-admit\n")
        self.assertRegex(r.stdout, r"steps/finding\.py check \S+/findings/\d{4}-\d{2}-\d{2}-live\n")
        self.assertFalse(self.lab.exists(), "a dry run created LAB_DIR")

    def test_deal_runs_step_05_on_the_live_population_into_the_days_findings(self):
        r = lab_sh("--dry-run", "deal", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        # Each node's own console, where the step asks for its ledger checkpoints (evidence-network/loop#288).
        self.assertRegex(r.stdout, rf"env LAB_DIR={re.escape(str(self.lab))} LOOP_NODE_CONSOLES=stevenmih-1=http://127.0.0.1:9811\\,stevenmih-2=http://127.0.0.1:9812\\,stevenmih-3=http://127.0.0.1:9813 \S+/steps/05-deal --population "
                                   rf"\S+/population/live --out \S+/findings/\d{{4}}-\d{{2}}-\d{{2}}-live/05-deal\n")
        self.assertRegex(r.stdout, r"steps/finding\.py check \S+/findings/\d{4}-\d{2}-\d{2}-live\n")
        self.assertNotIn("/v1/chat/completions", r.stdout)
        self.assertFalse(self.lab.exists(), "a dry run created LAB_DIR")

    def test_settle_runs_step_06_on_the_live_population_into_the_days_findings(self):
        r = lab_sh("--dry-run", "settle", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, rf"env LAB_DIR={re.escape(str(self.lab))} \S+/steps/06-settle --population "
                                   rf"\S+/population/live --out \S+/findings/\d{{4}}-\d{{2}}-\d{{2}}-live/06-settle\n")
        self.assertRegex(r.stdout, r"steps/finding\.py check \S+/findings/\d{4}-\d{2}-\d{2}-live\n")
        self.assertFalse(self.lab.exists(), "a dry run created LAB_DIR")

    def test_ask_runs_step_07_on_the_live_population_asked_as_the_loop_asks(self):
        r = lab_sh("--dry-run", "ask", env={**self.env, "LAB_REPORTER": "lab-1"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(r.stdout, rf"env LOOP_CONSOLE=http://127.0.0.1:9811 LOOP_SELF_NODE=stevenmih-1 "
                                   rf"LOOP_SECOND_CONSOLE=http://127.0.0.1:9812 LOOP_SECOND_NODE=stevenmih-2 LAB_DIR={re.escape(str(self.lab))} "
                                   rf"LOOP_SECOND_DATA_DIR={re.escape(str(self.lab))}/nodes/lab-2/\S+ "
                                   rf"\S+/steps/07-ask --population \S+/population/live --out "
                                   rf"\S+/findings/\d{{4}}-\d{{2}}-\d{{2}}-live/07-ask\n")
        self.assertRegex(r.stdout, r"steps/finding\.py check \S+/findings/\d{4}-\d{2}-\d{2}-live\n")
        self.assertFalse(self.lab.exists(), "a dry run created LAB_DIR")


class LabRoot(unittest.TestCase):
    """A copy of lab/ and scripts/ in a scratch root with its own versions.lock and steps/,
    so lab.sh check and tools run for real against throwaway git trees and fake setups."""

    def setUp(self):
        if shutil.which("git") is None:
            self.skipTest("git is not installed: lab.sh check cannot be run")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root, self.lab = self.tmp / "root", self.tmp / "lab"
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        for d in ("lab", "scripts"):
            shutil.copytree(ROOT / d, self.root / d, ignore=ignore)
        (self.root / "steps").mkdir()
        shutil.copy(ROOT / "steps" / "finding.py", self.root / "steps" / "finding.py")  # lab.sh reads pins through it
        # mesh-llm: the main pin, then the PR pin on top of it.
        self.mesh = new_tree(self.tmp / "mesh-llm", 2)
        self.cap = new_tree(self.tmp / "capsules", 1)
        git(self.tmp / "capsules", "tag", "v0.1.5")
        for name, body in (("mesh-llm", "#!/bin/sh\n" + PLUGIN_STUB + "echo mesh-llm 0.0.0-test\n"), ("capsules", "plugin\n")):
            f = self.tmp / "bin" / name
            f.parent.mkdir(exist_ok=True)
            f.write_text(body)
            f.chmod(0o755)
        make_capsules_archive(self.tmp / "bin")  # start installs it into each node (loop#652)
        self.env = {"LAB_DIR": str(self.lab), "MESH_LLM_SRC": str(self.tmp / "mesh-llm"),
                    "MESH_LLM_BIN": str(self.tmp / "bin/mesh-llm"), "CAPSULES_SRC": str(self.tmp / "capsules"),
                    "CAPSULES_BIN": str(self.tmp / "bin/capsules")}
        self.lock(self.mesh[0], self.mesh[1], "v0.1.5")

    def lock(self, mesh, pr, cap):
        (self.root / "versions.lock").write_text(
            "# test pins\n"
            f"mesh-llm Mesh-LLM/mesh-llm {mesh}\nmesh-llm-pr-2620 Mesh-LLM/mesh-llm {pr}\n"
            f"capsules Mesh-LLM/capsules-plugin {cap}\n")

    def run_lab(self, *args, **env):
        return lab_sh(*args, env={**self.env, **env}, root=self.root)

    def build(self):
        return json.loads((self.lab / "build.json").read_text())

    def setup_script(self, name, body):
        f = self.root / "steps" / f"{name}.setup.sh"
        f.write_text("#!/usr/bin/env bash\n" + body + "\n")
        f.chmod(0o755)


class CheckTest(LabRoot):
    def assert_fails_with(self, r, text):
        self.assertEqual(r.returncode, 1, r.stderr)
        build = self.build()
        self.assertIs(build["ok"], False)
        self.assertTrue(any(text in f for f in build["failures"]), build["failures"])
        self.assertIn(text, r.stderr)

    def test_a_tag_pin_resolves_to_its_commit(self):
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        build = self.build()
        self.assertIs(build["ok"], True, build["failures"])
        self.assertEqual(build["capsules"]["pin"], "v0.1.5")
        self.assertEqual(build["capsules"]["pin_commit"], self.cap[0])
        self.assertEqual(build["capsules"]["source_head"], self.cap[0])
        self.assertEqual(build["mesh_llm"]["version"], "mesh-llm 0.0.0-test")
        host_build, plugin = pack.build_strings(build)
        self.assertEqual(plugin.split(",")[0], f"capsules v0.1.5 ({self.cap[0]})")

    def test_a_tag_pin_is_fetched_when_the_tree_lacks_it(self):
        clone = self.tmp / "capsules-clone"
        subprocess.run(["git", "clone", "-q", "--no-tags", str(self.tmp / "capsules"), str(clone)], check=True)
        self.assertEqual(git(clone, "tag"), "")
        r = self.run_lab("check", CAPSULES_SRC=str(clone))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.build()["capsules"]["pin_commit"], self.cap[0])

    def test_a_tree_past_the_tag_fails(self):
        git(self.tmp / "capsules", "commit", "-q", "--allow-empty", "-m", "past the tag")
        self.assert_fails_with(self.run_lab("check"), f"the capsules pin v0.1.5 is {self.cap[0]}")

    def test_a_missing_tag_fails(self):
        self.lock(self.mesh[0], self.mesh[1], "v9.9.9")
        self.assert_fails_with(self.run_lab("check"), "the capsules pin v9.9.9 is not a tag")

    def test_a_full_sha_pin_compares_as_is(self):
        self.lock(self.mesh[0], self.mesh[1], self.cap[0])
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.build()["capsules"]["pin_commit"], self.cap[0])
        self.lock(self.mesh[0], self.mesh[1], "0" * 40)
        self.assert_fails_with(self.run_lab("check"), f"the capsules pin {'0' * 40} is {'0' * 40}")

    def test_a_mesh_pin_not_in_the_tree_writes_build_json(self):
        self.lock("1" * 40, self.mesh[1], "v0.1.5")
        self.assert_fails_with(self.run_lab("check"), f"the mesh-llm pin {'1' * 40} is not in the mesh-llm source")

    def test_a_mesh_tree_without_the_pr_pin_writes_build_json(self):
        git(self.tmp / "mesh-llm", "checkout", "-q", self.mesh[0])
        self.assert_fails_with(self.run_lab("check"), f"does not contain the mesh-llm-pr-2620 pin {self.mesh[1]}")

    def test_unset_paths_and_missing_binaries_write_build_json(self):
        self.assert_fails_with(self.run_lab("check", MESH_LLM_SRC="", CAPSULES_BIN=str(self.tmp / "nope")),
                               "MESH_LLM_SRC is not set")
        self.assertIn(f"CAPSULES_BIN {self.tmp / 'nope'} is not a readable file", self.build()["failures"])

    def test_a_failed_check_replaces_an_ok_build(self):
        self.assertEqual(self.run_lab("check").returncode, 0)
        self.lock(self.mesh[0], self.mesh[1], "v9.9.9")
        self.assert_fails_with(self.run_lab("check"), "v9.9.9")


class PayPluginStartTest(unittest.TestCase):
    """LAB_PAY_PLUGIN=pay-lightning (loop#436): the host build has no [payments]; the buyer policy is set after each start."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {"LAB_DIR": str(self.tmp / "lab"), "LAB_OPERATOR": "lab-operator", "MESH_LLM_BIN": "/opt/mesh-llm",
                    "CAPSULES_BIN": "/opt/capsules", "LAB_MODEL": "/opt/model.gguf", "MESH_LLM_SRC": "/src/mesh-llm",
                    "CAPSULES_SRC": "/src/capsules", "LAB_PAYMENTS": "lab-1 lab-2 lab-3", "PAY_LIGHTNING_BIN": "/opt/pay",
                    "LEXE_PLUGIN": "/opt/lexe", "PAY_LIGHTNING_ARCHIVE": "/opt/pay.tgz"}

    def test_the_config_has_no_payments_stanza_and_each_payer_gets_its_policy(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_PAY_PLUGIN": "pay-lightning"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("[payments]", r.stdout)
        # lab-1 and lab-3 20,000 msat a day, lab-2 9,000, each through the node's console control tool.
        for port, budget in ((9811, 20000), (9812, 9000), (9813, 20000)):
            self.assertRegex(r.stdout, rf"http://127\.0\.0\.1:{port}/api/plugins/pay-lightning/tools/control .*daily_budget_msat.*{budget}")

    def test_every_hook_grant_on_a_phase_pay_lightning_uses_is_the_hosts_maximum(self):
        # loop#565: the host gives every hook of a phase the smallest limit on it, and pay-lightning's hook waits up to 28 s for
        # the seller, so the lab grants no less than the host allows (30000; more is refused). The plugin's own declared value
        # can still cut it lower.
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_PAY_PLUGIN": "pay-lightning"})
        self.assertEqual(r.returncode, 0, r.stderr)
        grants = re.findall(r"\[plugin\.openai_exchange_grant\]\n((?:[ \t]*[a-z_]+ = .*\n)+)", r.stdout)
        self.assertEqual(len(grants), r.stdout.count("[plugin.openai_exchange_grant]"))
        self.assertTrue(grants)
        for text in grants:
            phases = re.search(r"^\s*phases = (.*)$", text, re.M).group(1)
            if any(p in phases for p in ("request_received", "backend_selected", "exchange_finished")):
                self.assertEqual(int(re.search(r"^\s*deadline_ms = (\d+)$", text, re.M).group(1)), 30000, text)

    def test_without_the_plugin_the_legacy_stanza_stays_and_no_policy_is_set(self):
        r = lab_sh("--dry-run", "start", env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("[payments]", r.stdout)
        self.assertNotIn("tools/control", r.stdout)

    def test_another_plugin_name_is_refused(self):
        r = lab_sh("--dry-run", "start", env={**self.env, "LAB_PAY_PLUGIN": "other"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("LAB_PAY_PLUGIN", r.stderr)


class SquashedPrPinTest(LabRoot):
    """A PR pin whose head is not in the mesh-llm tree: the squashed commit's message carries it (lab/lab.sh check)."""

    HEAD = "ab" * 20

    def test_a_squashed_pr_is_accepted_by_the_head_its_message_names(self):
        git(self.tmp / "mesh-llm", "commit", "-q", "--allow-empty", "-m", f"squashed #2620\n\nhead {self.HEAD}")
        self.lock(self.mesh[0], self.HEAD, "v0.1.5")
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIs(self.build()["ok"], True, self.build()["failures"])

    def test_a_squashed_pr_is_accepted_when_git_writes_past_the_match(self):
        # git log prints newest first: the match comes first, then an older message larger than any pipe buffer,
        # so git is still writing after the matcher has its answer. A matcher that exits early (grep -q) kills git
        # with SIGPIPE, which pipefail turned into a rejected pin (#506).
        older = self.tmp / "older-message"
        older.write_text("older\n\n" + "x" * (1 << 20) + "\n")
        git(self.tmp / "mesh-llm", "commit", "-q", "--allow-empty", "-F", str(older))
        git(self.tmp / "mesh-llm", "commit", "-q", "--allow-empty", "-m", f"squashed #2620\n\nhead {self.HEAD}")
        self.lock(self.mesh[0], self.HEAD, "v0.1.5")
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIs(self.build()["ok"], True, self.build()["failures"])

    def test_a_pr_head_in_no_message_and_not_in_the_tree_fails(self):
        self.lock(self.mesh[0], self.HEAD, "v0.1.5")
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue(any("mesh-llm-pr-2620" in f for f in self.build()["failures"]), self.build()["failures"])


class PayCheckTest(LabRoot):
    """`check` with the payment pins: the pay-lightning tree holds the base and #11 commits, and the binaries are recorded."""

    def setUp(self):
        super().setUp()
        self.pay = new_tree(self.tmp / "pay-lightning", 2)
        for name in ("pay-lightning", "lexe-wallet"):
            f = self.tmp / "bin" / name
            f.write_text(f"{name} plugin\n")
            f.chmod(0o755)
        self.lexe_pin = "9f" * 20
        self.set_lock(self.pay[0], self.pay[1])
        self.env.update({"PAY_LIGHTNING_SRC": str(self.tmp / "pay-lightning"), "PAY_LIGHTNING_BIN": str(self.tmp / "bin/pay-lightning"),
                         "LEXE_PLUGIN": str(self.tmp / "bin/lexe-wallet")})

    def set_lock(self, base, pr):
        self.lock(self.mesh[0], self.mesh[1], "v0.1.5")
        with open(self.root / "versions.lock", "a") as f:
            f.write(f"pay-lightning Mesh-LLM/ln-payments-plugin {base}\npay-lightning-pr-11 Mesh-LLM/ln-payments-plugin {pr}\n"
                    f"lexe-wallet Mesh-LLM/lexe-wallet-plugin {self.lexe_pin}\n")

    def test_the_tree_and_binaries_are_recorded(self):
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        rec = self.build()["pay_lightning"]
        self.assertEqual(rec["source_head"], self.pay[1])
        self.assertEqual(rec["binary_sha256"], hashlib.sha256((self.tmp / "bin/pay-lightning").read_bytes()).hexdigest())
        self.assertEqual(rec["wallet_plugin"], {"pin": self.lexe_pin, "binary_sha256": hashlib.sha256((self.tmp / "bin/lexe-wallet").read_bytes()).hexdigest()})

    def test_a_tree_without_the_pr_commit_fails(self):
        self.set_lock(self.pay[0], "cd" * 20)
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue(any("pay-lightning-pr-11" in f for f in self.build()["failures"]), self.build()["failures"])

    def test_a_fork_pr_merged_as_one_commit_is_accepted_by_the_head_its_message_names(self):
        head = "3a" * 20
        with open(self.root / "versions.lock", "a") as f:
            f.write(f"pay-lightning-pr-18-19 someone/ln-payments-plugin {head}\n")
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 1, r.stderr)  # its head is in no commit of the tree
        self.assertTrue(any("pay-lightning-pr-18-19" in f for f in self.build()["failures"]), self.build()["failures"])
        git(self.tmp / "pay-lightning", "commit", "-q", "--allow-empty", "-m", f"lab: fork branch @ {head}")
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_the_final_settlement_fork_pr_pin_is_held_to_the_tree_like_the_others(self):
        head = "4a" * 20
        with open(self.root / "versions.lock", "a") as f:
            f.write(f"pay-lightning-pr-23 someone/ln-payments-plugin {head}\n")
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue(any("pay-lightning-pr-23" in f for f in self.build()["failures"]), self.build()["failures"])
        git(self.tmp / "pay-lightning", "commit", "-q", "--allow-empty", "-m", f"lab: fork branch @ {head}")
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_a_missing_binary_fails(self):
        for var in ("PAY_LIGHTNING_BIN", "LEXE_PLUGIN"):
            r = self.run_lab("check", **{var: str(self.tmp / "bin/none")})
            self.assertEqual(r.returncode, 1, r.stderr)
            self.assertTrue(any(f"{var} is not a readable file" in f for f in self.build()["failures"]), self.build()["failures"])

    def test_a_dirty_tree_fails(self):
        (self.tmp / "pay-lightning" / "f.txt").write_text("x")
        git(self.tmp / "pay-lightning", "add", "f.txt")
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue(any("pay-lightning source has uncommitted changes" in f for f in self.build()["failures"]), self.build()["failures"])


@unittest.skipUnless(Path("/proc/self/exe").exists(), "lab.sh reads /proc: Linux only")
class RunningPaymentPluginsTest(LabRoot):
    """`running` on a paying node: its pay-lightning and wallet plugin processes run the checked bytes (loop#436)."""

    def binary(self, name, base, tail):
        f = self.tmp / "bin" / name
        shutil.copy(shutil.which(base), f)
        f.write_bytes(f.read_bytes() + tail)  # trailing bytes: a different sha256, still the same program
        f.chmod(0o755)
        return f

    def start_node(self, caps, pay, lexe):
        mesh = self.binary("mesh-llm", "bash", b"mesh")
        # Copies of bash, never of a multi-call binary like coreutils' sleep, which refuses to run under another name.
        idle = "'sleep 60; :'"  # the `; :` keeps bash from exec-ing sleep, which would replace the copy's exe
        proc = subprocess.Popen([str(mesh), "-c", f"{caps} -c {idle} & {pay} -c {idle} & {lexe} -c {idle} & wait"])
        self.addCleanup(lambda: (subprocess.run(["pkill", "-P", str(proc.pid)]), proc.kill(), proc.wait()))
        for _ in range(100):
            if len(subprocess.run(["pgrep", "-P", str(proc.pid)], capture_output=True, text=True).stdout.split()) == 3:
                break
            time.sleep(0.05)
        (self.lab / "run").mkdir(parents=True, exist_ok=True)
        (self.lab / "run" / "lab-1.pid").write_text(f"{proc.pid}\n")
        (self.lab / "run" / "lab-1.sh").write_text("#!/usr/bin/env bash\n")  # `running` reads a node's saved launcher
        return mesh

    def test_running_names_a_payment_plugin_that_is_not_the_checked_binary(self):
        caps = self.binary("capsules", "bash", b"caps")
        pay = self.binary("pay-lightning", "bash", b"pay")
        lexe = self.binary("lexe-wallet", "bash", b"lexe")
        mesh = self.start_node(caps, pay, lexe)
        env = {"MESH_LLM_BIN": str(mesh), "CAPSULES_BIN": str(caps), "LAB_ONLY": "lab-1", "LAB_PAYMENTS": "lab-1",
               "LAB_PAY_PLUGIN": "pay-lightning", "PAY_LIGHTNING_BIN": str(pay), "LEXE_PLUGIN": str(lexe)}
        r = self.run_lab("running", **env)
        self.assertEqual(r.returncode, 0, r.stderr)
        other = self.binary("pay-lightning-other", "bash", b"other")
        r = self.run_lab("running", **{**env, "PAY_LIGHTNING_BIN": str(other)})
        self.assertEqual(r.returncode, 1)
        self.assertIn("runs no PAY_LIGHTNING_BIN plugin process", r.stderr)
        r = self.run_lab("running", **{**env, "LEXE_PLUGIN": str(other)})
        self.assertEqual(r.returncode, 1)
        self.assertIn("runs no LEXE_PLUGIN wallet process", r.stderr)
        # The driver's checked sha256 values are the reference on the second host, whatever its own files say.
        sha = lambda f: hashlib.sha256(Path(f).read_bytes()).hexdigest()
        r = self.run_lab("running", **{**env, "PAY_LIGHTNING_BIN": str(other), "LAB_EXPECT_PAY_SHA256": sha(pay),
                                       "LAB_EXPECT_LEXE_SHA256": sha(lexe)})
        self.assertEqual(r.returncode, 0, r.stderr)


class ToolsTest(LabRoot):
    def test_every_setup_runs_and_each_failure_is_recorded(self):
        self.assertEqual(self.run_lab("check").returncode, 0)
        ran = self.tmp / "ran"
        self.setup_script("01-a", f"echo 01 >> {ran}")
        self.setup_script("02-b", f"echo 02 >> {ran}; exit 3")
        self.setup_script("12-c", f"echo 12 >> {ran}; exit 5")
        self.setup_script("ledger-check", f"echo lc >> {ran}")  # shared by steps, no step number
        r = self.run_lab("tools", LOOP_TOOLS=str(self.tmp / "tools"))
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(ran.read_text().split(), ["01", "02", "12", "lc"])
        self.assertIn("02-b.setup.sh FAILED (exit 3)", r.stderr)
        self.assertIn("12-c.setup.sh FAILED (exit 5)", r.stderr)
        build = self.build()
        self.assertIs(build["ok"], False)
        self.assertEqual(build["tools"]["loop_tools"], str(self.tmp / "tools"))
        self.assertEqual(build["tools"]["setups"], [{"name": "01-a.setup.sh", "exit": 0},
                                                    {"name": "02-b.setup.sh", "exit": 3},
                                                    {"name": "12-c.setup.sh", "exit": 5},
                                                    {"name": "ledger-check.setup.sh", "exit": 0}])
        self.assertEqual(build["failures"], ["tools: steps/02-b.setup.sh exited 3", "tools: steps/12-c.setup.sh exited 5"])
        # The check keeps the tools record: it fails, naming the setups, until tools passes.
        r = self.run_lab("check")
        self.assertEqual(r.returncode, 1)
        self.assertIn("tools: steps/02-b.setup.sh exited 3", r.stderr)
        self.setup_script("02-b", "exit 0")
        self.setup_script("12-c", "exit 0")
        self.assertEqual(self.run_lab("tools").returncode, 0)
        self.assertIs(self.build()["ok"], True, self.build()["failures"])

    def test_tools_before_check_is_not_ok(self):
        self.setup_script("01-a", "exit 0")
        self.assertEqual(self.run_lab("tools").returncode, 0)
        self.assertEqual(self.build()["failures"], ["lab/lab.sh check has not run"])

    def test_running_names_a_dead_witness_only_when_the_lab_has_one(self):
        # loop#372: the witness is no node, so a restart left it down and step 02 read NOT_CHECKED for days.
        (self.lab / "run").mkdir(parents=True)
        r = self.run_lab("running")
        self.assertNotIn("witness", r.stderr)  # no run/witness.sh: no witness to ask for
        (self.lab / "run" / "witness.sh").write_text("#!/bin/sh\n")
        r = self.run_lab("running")
        self.assertEqual(r.returncode, 1)
        self.assertIn("the test witness is down", r.stderr)
        self.assertIn("lab/lab.sh witness", r.stderr)
        sleeper = subprocess.Popen(["sleep", "30"])
        self.addCleanup(sleeper.kill)
        (self.lab / "run" / "witness.pid").write_text(f"{sleeper.pid}\n")
        base = 20000 + os.getpid() % 20000
        # A live pid that is not serving the witness port (a reused pid, a wedged process) is still a dead witness.
        r = self.run_lab("running", LAB_PORT_BASE=str(base))
        self.assertIn("the test witness is down", r.stderr)
        if not shutil.which("ss"):  # lab.sh reads listeners with ss (Linux, like the rest of `running`)
            return
        with socket.socket() as srv:
            srv.bind(("127.0.0.1", base + 30))
            srv.listen(1)
            self.assertNotIn("witness", self.run_lab("running", LAB_PORT_BASE=str(base)).stderr)


@unittest.skipUnless(shutil.which("tmux"), "tmux is not installed: lab.sh start cannot be run")
class StartTest(LabRoot):
    """lab.sh start for real, in a tmux session of its own, with a fake mesh-llm that dies:
    start must stop within seconds and show the node's log tail, not wait out its 600 s."""

    def setUp(self):
        super().setUp()
        self.session = f"loop-lab-test-{os.getpid()}-{id(self)}"
        self.addCleanup(subprocess.run, ["tmux", "kill-session", "-t", self.session], capture_output=True)
        self.lab.mkdir()
        (self.lab / "build.json").write_text(json.dumps(BUILD))

    def start(self, body, **env):
        mesh = self.tmp / "bin" / "mesh-llm"
        mesh.write_text("#!/bin/sh\n" + PLUGIN_STUB + body + "\n")
        mesh.chmod(0o755)
        return self.run_lab("start", LAB_MODEL=str(self.tmp / "model.gguf"), LAB_TMUX_SESSION=self.session,
                            LAB_PORT_BASE=str(20000 + os.getpid() % 20000), **env)

    def test_a_node_that_exits_at_once_is_reported_within_10s(self):
        t = time.monotonic()
        r = self.start("echo 'boom: planted failure' >&2; exit 1")
        self.assertLess(time.monotonic() - t, 10, r.stderr)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("lab-1 is not running", r.stderr)
        self.assertIn("boom: planted failure", r.stderr)
        self.assertNotIn("timed out", r.stderr)

    def test_a_node_that_dies_while_start_waits_stops_the_wait(self):
        t = time.monotonic()
        r = self.start("sleep 4; echo 'gone: planted failure' >&2; exit 1", LAB_UP_SECONDS="2")
        self.assertLess(time.monotonic() - t, 20, r.stderr)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("started lab-1", r.stdout)
        self.assertIn("gone: planted failure", r.stderr)
        self.assertIn("stopped waiting: lab-1 has loaded the model", r.stderr)

    def test_tmux_runs_the_launcher_through_bash_into_the_log(self):
        # Never the bare path: where the script cannot be executed (a noexec mount), a bare path
        # closes the window before the launcher's first line, with an empty log.
        r = self.run_lab("--dry-run", "start", LAB_MODEL="/opt/model.gguf", LAB_TMUX_SESSION=self.session)
        for name in ("lab-1", "lab-2", "lab-3"):
            launcher, log = self.lab / "run" / f"{name}.sh", self.lab / "logs" / f"{name}.log"
            self.assertIn(f"-n {name} bash\\ {launcher}\\ \\>\\>\\ {log}\\ 2\\>\\&1", r.stdout)


def openssl3():
    r = subprocess.run(["openssl", "version"], capture_output=True, text=True) if shutil.which("openssl") else None
    return bool(r and re.match(r"OpenSSL ([3-9]|\d\d)\.", r.stdout))


@unittest.skipUnless(openssl3(), "SKIPPED LOUDLY: lab.sh judge-key makes its key with OpenSSL 3 or later")
class JudgeKeyTest(unittest.TestCase):
    """lab.sh judge-key for real, in a scratch root: the key stays in $LAB_DIR/judge, only its public key is written."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root, self.lab = self.tmp / "root", self.tmp / "lab"
        ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
        for d in ("lab", "scripts", "steps", "nodes"):
            shutil.copytree(ROOT / d, self.root / d, ignore=ignore)
        (self.root / "population" / "live").mkdir(parents=True)
        shutil.copy(ROOT / "population" / "live" / "population.json", self.root / "population" / "live")
        self.key = self.lab / "judge" / "judge.pem"
        self.pub = self.root / "population" / "live" / "step10" / "keys" / "judge.pub.pem"

    def judge_key(self, *args):
        return lab_sh(*args, "judge-key", env={"LAB_DIR": str(self.lab)}, root=self.root)

    def test_dry_run_writes_nothing(self):
        r = self.judge_key("--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(any("genpkey" in l and l.endswith(f" _ {self.key}") for l in r.stdout.splitlines()), r.stdout)
        self.assertIn(f"chmod 600 {self.key}", r.stdout)
        self.assertFalse(self.lab.exists())
        self.assertFalse(self.pub.exists())

    def test_makes_the_key_in_the_lab_dir_and_writes_only_its_public_half(self):
        r = self.judge_key()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.key.parent.stat().st_mode & 0o777, 0o700)
        self.assertTrue(self.pub.read_text().startswith("-----BEGIN PUBLIC KEY-----\n"))
        self.assertNotIn("PRIVATE", r.stdout + r.stderr)
        self.assertEqual([p.name for p in self.pub.parent.iterdir()], ["judge.pub.pem"])

    def test_a_second_run_keeps_the_key(self):
        self.assertEqual(self.judge_key().returncode, 0)
        key, pub = self.key.read_bytes(), self.pub.read_bytes()
        self.key.chmod(0o644)
        r = self.judge_key()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("keeping the key already at", r.stdout)
        self.assertEqual((self.key.read_bytes(), self.pub.read_bytes()), (key, pub))
        self.assertEqual(self.key.stat().st_mode & 0o777, 0o600)

    def test_a_committed_public_key_of_another_key_is_refused(self):
        self.pub.parent.mkdir(parents=True)
        self.pub.write_text((ROOT / "population/rehearsal/step10/keys/judge.pub.pem").read_text())
        r = self.judge_key()
        self.assertEqual(r.returncode, 2)
        self.assertIn("is another key's", r.stderr)

    def test_a_nodes_key_is_refused(self):
        self.assertEqual(self.judge_key().returncode, 0)
        sys.path.insert(0, str(ROOT / "scripts"))
        import check_commitment as cc
        kid = cc.key_id_of(cc.spki_from_pem(self.pub.read_text()))
        (self.root / "nodes" / "judge-as-node.json").write_text(json.dumps({"key_id": kid}))
        r = self.judge_key()
        self.assertEqual(r.returncode, 2)
        self.assertIn("is a node's key", r.stderr)


class BuildMarkTest(unittest.TestCase):
    """lab/pack.py build-mark, which lab.sh start runs for each node (loop#103)."""

    def test_a_restart_keeps_the_mark_and_a_new_binary_resets_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary, mark = Path(tmp) / "capsules", Path(tmp) / "lab-1.build.json"
            binary.write_bytes(b"build one")
            first = pack.build_mark(mark, binary, now="2026-10-31T06:00:00Z")
            self.assertEqual(first["since"], "2026-10-31T06:00:00Z")
            self.assertEqual(first["plugin_sha256"], hashlib.sha256(b"build one").hexdigest())
            self.assertEqual(pack.build_mark(mark, binary, now="2026-10-31T07:00:00Z"), first)  # same binary
            binary.write_bytes(b"build two")
            self.assertEqual(pack.build_mark(mark, binary, now="2026-10-31T08:00:00Z")["since"], "2026-10-31T08:00:00Z")
            mark.write_text("{")  # unreadable: written again
            self.assertEqual(pack.build_mark(mark, binary, now="2026-10-31T09:00:00Z")["since"], "2026-10-31T09:00:00Z")
            self.assertEqual(json.loads(mark.read_text())["since"], "2026-10-31T09:00:00Z")


class RunbookTest(unittest.TestCase):
    """LAB-BRINGUP.md section 5 matches loop.sh's step files and the live steps' inputs."""

    def setUp(self):
        text = (ROOT / "LAB-BRINGUP.md").read_text()
        self.section = text.split("## 5. Stage 1, once", 1)[1].split("\n## 6.", 1)[0]

    def test_one_step_file_per_stage_1_step(self):
        # loop.sh's own rule: a step is a file named exactly <NN>-<name>.
        loop = (ROOT / "loop.sh").read_text()
        self.assertIn("=~ ^[0-9]{2}-[a-z][a-z0-9-]*$", loop)
        for nn in ("01", "02", "03", "12"):
            steps = [p.name for p in (ROOT / "steps").glob(f"{nn}-*")
                     if p.is_file() and re.fullmatch(r"[0-9]{2}-[a-z][a-z0-9-]*", p.name)]
            self.assertEqual(len(steps), 1, steps)
            self.assertIn(f"`{steps[0].replace('-', ' ', 1)}`", self.section)

    def test_section_1_names_the_roll_command_with_its_exit_codes_and_the_repoint_as_the_last_step(self):
        text = (ROOT / "LAB-BRINGUP.md").read_text()
        sec = text[text.index("Rolling the nodes onto the staged build"):text.index("Tell `lab.sh` where they are")]
        for needle in ("lab/lab.sh roll", "bin/asg-live-env repoint", "rollback kit", "no new mesh", "Exit 0: rolled", "`running`"):
            self.assertIn(needle, sec)
        self.assertIn("roll STAGED_DIR LIVE_ENV_FILE", LAB.read_text())

    def test_section_5_names_the_live_inputs_not_the_old_failures(self):
        for text in ("data_dir", "book_dir", "population/live/population.json", "LAB_DIR"):
            self.assertIn(text, self.section)
        self.assertNotIn("second executable", self.section)
        self.assertNotIn("read a test key", self.section)


class LabFixture(unittest.TestCase):
    """A fake LAB_DIR (three plugin data dirs with TEST public keys) and a fake repository root."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.lab, self.root = self.tmp / "lab", self.tmp / "root"
        for d in ("population/live", "reporter", "nodes"):
            (self.root / d).mkdir(parents=True)
        # The population before any lab run: names, and every id and dir null.
        shutil.copy(ROOT / "tests/fixtures/live/null/population.json", self.root / "population/live/population.json")
        shutil.copy(ROOT / "reporter/reporter.json", self.root / "reporter/reporter.json")
        self.ids = {}
        for i, (name, test) in enumerate(TEST_PUB.items(), 1):
            d = pack.data_dir(self.lab, name)
            (d / "keys").mkdir(parents=True)
            shutil.copy(ROOT / f"population/rehearsal/keys/{test}/node-key.pub.pem", d / "keys/node-key.pub.pem")
            (d / "keys/node-key.pem").write_text("not read: only its owner and mode are\n")
            os.chmod(d / "keys/node-key.pem", 0o600)
            self.ids[name] = f"{i}" * 64
            (d / "self-peer-id").write_text(self.ids[name] + "\n")
        (self.lab / "build.json").write_text(json.dumps(BUILD))

    def entries(self, **kw):
        with contextlib.redirect_stdout(io.StringIO()):
            return pack.entries(self.root, self.lab, kw.get("operator", "lab-operator"), kw.get("reporter", "lab-3"))

    def pack(self):
        with contextlib.redirect_stdout(io.StringIO()):
            return pack.pack(self.root, self.lab, DAY)


class EntriesTest(LabFixture):
    def setUp(self):
        super().setUp()
        # Three distinct keys: a TEST key pair for lab-1, made here with openssl.
        if shutil.which("openssl") is None:
            self.skipTest("openssl is not installed: cannot make a third TEST key")
        d = pack.data_dir(self.lab, "lab-1") / "keys"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(self.tmp / "k.pem")], check=True)
        subprocess.run(["openssl", "pkey", "-in", str(self.tmp / "k.pem"), "-pubout", "-out",
                        str(d / "node-key.pub.pem")], check=True)

    def _lab_4(self):
        d = pack.data_dir(self.lab, "lab-4")
        (d / "keys").mkdir(parents=True)
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(self.tmp / "k4.pem")], check=True)
        subprocess.run(["openssl", "pkey", "-in", str(self.tmp / "k4.pem"), "-pubout", "-out",
                        str(d / "keys" / "node-key.pub.pem")], check=True)
        (d / "self-peer-id").write_text("4" * 64 + "\n")

    def test_add_host_needs_the_twins_only_nodes_identity(self):
        with contextlib.redirect_stdout(io.StringIO()):
            errs = pack.entries(self.root, self.lab, "lab-operator", "lab-3", add_hosts=["lab-4"])
        self.assertEqual(len(errs), 1, errs)
        self.assertIn("lab-4", errs[0])  # named as the others are, then its missing key is reported

    def test_a_twins_only_node_stays_out_of_the_committed_population_and_nodes(self):
        self._lab_4()
        before = (self.root / "population" / "live" / "population.json").read_text()
        with contextlib.redirect_stdout(io.StringIO()):
            errs = pack.entries(self.root, self.lab, "lab-operator", "lab-3", add_hosts=["lab-4"])
        self.assertEqual(errs, [])
        committed = json.loads((self.root / "population" / "live" / "population.json").read_text())["nodes"]
        self.assertEqual(len(committed), 3)  # no lab-4 in population/live
        self.assertEqual(len(list((self.root / "nodes").glob("*.json"))), 3)  # and no nodes/ entry for it
        self.assertNotIn("4" * 64, before + json.dumps(committed))
        twins = json.loads((self.lab / "population-twins" / "population.json").read_text())["nodes"]
        self.assertEqual(len(twins), 4)  # the four-node population lives under the lab dir
        self.assertEqual(twins[3]["data_dir"], "$LAB_DIR/nodes/lab-4/.local/share/capsules")
        self.assertEqual(twins[3]["node_id"], "4" * 64)
        self.assertEqual(twins[3]["name"].rsplit("-", 1)[0], twins[0]["name"].rsplit("-", 1)[0])  # the others' casing
        self.assertTrue(all(n.get("node_id") for n in twins))

    def test_entries_dry_run_names_the_twins_population_outside_the_root_and_writes_nothing(self):
        self._lab_4()
        (self.lab / "build.json").write_text(json.dumps(BUILD))
        before = tree_digest(self.root)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            errs = pack.entries(self.root, self.lab, "lab-operator", "lab-3", dry_run=True, add_hosts=["lab-4"])
        self.assertEqual(errs, [])
        self.assertIn(f"{self.lab}/population-twins/population.json", out.getvalue())
        self.assertEqual(tree_digest(self.root), before)
        self.assertFalse((self.lab / "population-twins").exists())

    def test_the_pack_carries_the_twins_population_and_lab_4s_join(self):
        self._lab_4()
        (self.lab / "build.json").write_text(json.dumps(BUILD))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pack.entries(self.root, self.lab, "lab-operator", "lab-3", add_hosts=["lab-4"]), [])
        j = self.lab / "join" / "lab-4"
        j.mkdir(parents=True)
        (j / "commitment.json").write_text("{}")
        files, _ = pack.plan(self.root, self.lab, DAY)
        arcs = {a for a, _ in files}
        self.assertIn(f"lab/runs/{DAY}/population-twins/population.json", arcs)
        self.assertTrue(any("/join/" in a and a.endswith("-4/commitment.json") for a in arcs), sorted(arcs))

    def test_the_twins_node_is_listed_under_nodes_twins_and_packed_never_under_nodes(self):
        # loop#209: step 08 holds lab-4's key to a committed file, but the daily reporter asks only nodes/<node_id>.json.
        self._lab_4()
        (self.lab / "build.json").write_text(json.dumps(BUILD))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pack.entries(self.root, self.lab, "lab-operator", "lab-3", add_hosts=["lab-4"]), [])
        twin = json.loads((self.lab / "population-twins" / "population.json").read_text())["nodes"][-1]
        listing = self.root / "nodes" / "twins" / f"{twin['node_id']}.json"
        entry = json.loads(listing.read_text())
        self.assertEqual(entry["node_id"], twin["node_id"])
        self.assertEqual(check_nodes.check_entry(listing, entry), [])
        self.assertFalse((self.root / "nodes" / f"{twin['node_id']}.json").exists())
        self.assertEqual(check_nodes.check_dir(self.root / "nodes")[1], len(list((self.root / "nodes").glob("*.json"))))
        j = self.lab / "join" / "lab-4"
        j.mkdir(parents=True)
        (j / "commitment.json").write_text("{}")
        files, _ = pack.plan(self.root, self.lab, DAY)
        self.assertIn(f"nodes/twins/{twin['node_id']}.json", {a for a, _ in files})

    def test_a_later_entries_run_without_the_twins_node_drops_the_old_twins_population(self):
        self._lab_4()
        (self.lab / "build.json").write_text(json.dumps(BUILD))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pack.entries(self.root, self.lab, "lab-operator", "lab-3", add_hosts=["lab-4"]), [])
        self.assertTrue((self.lab / "population-twins" / "population.json").is_file())
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pack.entries(self.root, self.lab, "lab-operator", "lab-3"), [])
        self.assertFalse((self.lab / "population-twins" / "population.json").exists())
        files, _ = pack.plan(self.root, self.lab, DAY)
        self.assertFalse(any("population-twins" in a for a, _ in files))

    def test_a_missing_twins_only_join_is_reported_by_the_pack(self):
        self._lab_4()
        (self.lab / "build.json").write_text(json.dumps(BUILD))
        with contextlib.redirect_stdout(io.StringIO()):
            pack.entries(self.root, self.lab, "lab-operator", "lab-3", add_hosts=["lab-4"])
        _, missing = pack.plan(self.root, self.lab, DAY)
        self.assertTrue(any("LAB_TWINS=1 lab/lab.sh join" in m for m in missing), missing)

    def test_the_reporter_cannot_be_the_twins_only_node(self):
        r = lab_sh("entries", env={"LAB_DIR": str(self.lab), "LAB_REPORTER": "lab-4", "LAB_OPERATOR": "x"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("twins-only", r.stderr)

    def test_an_entries_run_keeps_the_operators_pair_edges_opt_in(self):
        # loop#77: public pair edges are the operator's choice in their entry; a later entries run never drops it.
        self.assertEqual(self.entries(), [])
        paths = sorted((self.root / "nodes").glob("*.json"))
        self.assertTrue(paths)
        doc = json.loads(paths[0].read_text())
        self.assertNotIn("pair_edges", doc["disclosure"])
        doc["disclosure"]["pair_edges"] = "public"
        paths[0].write_text(json.dumps(doc))
        self.assertEqual(self.entries(), [])
        self.assertEqual(json.loads(paths[0].read_text())["disclosure"].get("pair_edges"), "public")
        self.assertTrue(all("pair_edges" not in json.loads(p.read_text())["disclosure"] for p in paths[1:]))
        # Another operator does not inherit it.
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(pack.entries(self.root, self.lab, "someone-else", "lab-3"), [])
        self.assertNotIn("pair_edges", json.loads(paths[0].read_text())["disclosure"])

    def test_an_entries_run_reports_a_refused_pair_edges_value_and_writes_nothing(self):
        self.assertEqual(self.entries(), [])
        paths = sorted((self.root / "nodes").glob("*.json")) + [self.root / "population" / "live" / "population.json"]
        doc = json.loads(paths[0].read_text())
        doc["disclosure"]["pair_edges"] = "private"
        paths[0].write_text(json.dumps(doc))
        before = [p.read_bytes() for p in paths]
        errs = self.entries()
        self.assertTrue(any('disclosure.pair_edges must be "public"' in e for e in errs), errs)
        self.assertEqual([p.read_bytes() for p in paths], before)

    def test_without_add_host_no_twins_population_is_written(self):
        self.assertEqual(self.entries(), [])
        self.assertFalse((self.lab / "population-twins").exists())

    def test_the_twin_exchange_wait_reads_the_ledger_on_every_retry(self):
        led = self.tmp / "ledger"
        led.mkdir()
        script = ('eval "$(sed -n "/^chain_lines()/,/^}/p;/^sealed_twice()/,/^}/p" "$LAB")"; '
                  '(sleep 1; echo b-1 >> "$LED/capsules.jsonl"; echo b-1 >> "$LED/capsules.jsonl") & '
                  'for i in 1 2 3 4 5 6 7 8; do sealed_twice b-1 "$LED" && echo seen && exit 0; sleep 0.5; done; echo never')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True, env={**os.environ, "LAB": str(LAB), "LED": str(led)})
        self.assertEqual(r.stdout.strip(), "seen", r.stderr)

    def shelf_node(self, chain_out, code=0):
        """A data dir whose ledger holds shelf.db and no capsules.jsonl, and a fake `capsules` that records its arguments."""
        data = self.tmp / "shelf-node"
        (data / "ledger").mkdir(parents=True)
        (data / "ledger" / "shelf.db").write_bytes(b"sqlite")
        out = self.tmp / "chain.out"
        out.write_text(chain_out)
        self.args = self.tmp / "capsules.args"
        fake = self.tmp / "capsules"
        fake.write_text(f'#!/bin/sh\necho "$@" > {self.args}\ncat {out}\nexit {code}\n')
        fake.chmod(0o755)
        return data, fake

    def test_a_shelf_node_is_read_through_chain_lines(self):
        data, fake = self.shelf_node('{"effect":{"request_digest":"d1"},"b":"b-1"}\n{"b":"b-1"}\n')
        script = ('eval "$(sed -n "/^chain_lines()/,/^}/p;/^sealed_twice()/,/^}/p" "$LAB")"; '
                  'sealed_twice b-1 "$LED" && echo seen')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                           env={**os.environ, "LAB": str(LAB), "LED": str(data / "ledger"), "CAPSULES_BIN": str(fake)})
        self.assertEqual(r.stdout.strip(), "seen", r.stderr)
        self.assertEqual(self.args.read_text().split(), ["chain-lines", "--data-dir", str(data)])

    def test_twins_without_capsules_bin_stops_before_sending_anything(self):
        r = lab_sh("twins", env={"LAB_TWINS": "1", "LAB_DIR": str(self.tmp / "none")})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("set CAPSULES_BIN", r.stderr)

    def test_a_failing_chain_lines_is_not_sealed_yet(self):
        data, fake = self.shelf_node("b-1\nb-1\n", code=1)
        script = ('eval "$(sed -n "/^chain_lines()/,/^}/p;/^sealed_twice()/,/^}/p" "$LAB")"; '
                  'sealed_twice b-1 "$LED"')
        r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                           env={**os.environ, "LAB": str(LAB), "LED": str(data / "ledger"), "CAPSULES_BIN": str(fake)})
        self.assertEqual(r.returncode, 1)

    def test_the_pair_is_complete_on_a_shelf_node_too(self):
        def poc(node):
            return {"model_attestation": {"compute_attestation": {"x-mesh-poc-v1": {
                "serving_provenance": {"served_by_node_id": node}, "twin_bracket_id": "b-1"}}}}
        own = "".join(json.dumps(dict(poc(n * 8), effect={"request_digest": "d1"})) + "\n" for n in "AB")
        data, fake = self.shelf_node(own)
        led = data / "ledger"
        (led / "received-capsules.jsonl").write_text("".join(
            json.dumps(dict(poc(n * 8), effect={"request_digest": "d1"})) + "\n" for n in "AB"))
        script = ('eval "$(sed -n "/^chain_lines()/,/^}/p;/^halves_held()/,/^}/p" "$LAB")"; halves_held b-1 "$LED"')
        env = {**os.environ, "LAB": str(LAB), "LED": str(led), "CAPSULES_BIN": str(fake)}
        self.assertEqual(subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env).returncode, 0)
        (led / "received-capsules.jsonl").write_text("")
        self.assertEqual(subprocess.run(["bash", "-c", script], capture_output=True, text=True, env=env).returncode, 1)

    def test_writes_entries_that_pass_check_nodes(self):
        self.assertEqual(self.entries(), [])
        errs, count = check_nodes.check_dir(self.root / "nodes")
        self.assertEqual((errs, count), ([], 3))
        for node_id in self.ids.values():
            entry = json.loads((self.root / "nodes" / f"{node_id}.json").read_text())
            self.assertEqual(entry["consent"], check_nodes.CONSENT)
            self.assertEqual(entry["operator"], "lab-operator")
            self.assertIn("Mesh-LLM/capsules-plugin#48", entry["host_build"])
            self.assertIn("e" * 40, entry["plugin_version"])
        pop = json.loads((self.root / "population/live/population.json").read_text())
        self.assertEqual({n["name"]: n["node_id"] for n in pop["nodes"]}, self.ids)
        rep = json.loads((self.root / "reporter/reporter.json").read_text())
        self.assertEqual(rep["node_id"], self.ids["lab-3"])
        self.assertEqual(rep["operator"], "lab-operator")
        self.assertEqual(rep["retry_after_s"], [3600, 10800, 21600])

    def test_refuses_a_build_that_is_not_pinned(self):
        (self.lab / "build.json").write_text(json.dumps({**BUILD, "ok": False, "failures": ["not the pin"]}))
        errs = self.entries()
        self.assertTrue(errs and "not the pinned one" in errs[0], errs)
        self.assertEqual(list((self.root / "nodes").iterdir()), [])

    def test_refuses_a_reporter_key_others_can_read(self):
        os.chmod(pack.data_dir(self.lab, "lab-3") / "keys/node-key.pem", 0o644)
        errs = self.entries()
        self.assertTrue(errs and "readable beyond this user" in errs[0], errs)

    def test_refuses_an_email_for_operator(self):
        errs = self.entries(operator="someone@example.org")
        self.assertTrue(errs and "email" in errs[0], errs)


class LabelTest(LabFixture):
    """A node's name is its operator's label; its directories on the host keep lab-N (from data_dir)."""

    def test_labelled_population_reads_and_packs_the_lab_n_directories(self):
        pop_path = self.root / "population/live/population.json"
        pop = json.loads(pop_path.read_text())
        for i, n in enumerate(pop["nodes"], 1):
            n["name"] = f"operator-{i}"
            n["data_dir"] = f"$LAB_DIR/nodes/lab-{i}/.local/share/capsules"
            n["book_dir"] = f"$LAB_DIR/nodes/lab-{i}/join-book"
        pop_path.write_text(json.dumps(pop))
        self.assertEqual(self.entries(), [])
        written = json.loads(pop_path.read_text())["nodes"]
        self.assertEqual([n["name"] for n in written], ["operator-1", "operator-2", "operator-3"])
        self.assertEqual([n["node_id"] for n in written], [self.ids[f"lab-{i}"] for i in (1, 2, 3)])
        self.assertTrue(all(n["data_dir"].startswith(f"$LAB_DIR/nodes/lab-{i}/") for i, n in enumerate(written, 1)))
        (self.lab / "join" / "lab-1").mkdir(parents=True)
        (self.lab / "join" / "lab-1" / "join.json").write_text("{}\n")
        files, _ = pack.plan(self.root, self.lab, DAY)
        self.assertIn(f"lab/runs/{DAY}/join/operator-1/join.json", [a for a, _ in files])


class PackTest(LabFixture):
    def test_the_controllers_dir_is_never_packed_even_with_a_hex_nostr_key_in_it(self):
        (self.lab / "controllers" / "lab-1").mkdir(parents=True)
        (self.lab / "controllers" / "lab-1" / "nostr.key").write_text("ab" * 32 + "\n")
        files, _ = pack.plan(self.root, self.lab, DAY)
        self.assertFalse(any("controllers" in a or "nostr" in a for a, _ in files), files)

    def setUp(self):
        super().setUp()
        pop_path = self.root / "population/live/population.json"
        pop = json.loads(pop_path.read_text())
        for n in pop["nodes"]:
            n["node_id"] = self.ids[n["name"]]
            (self.root / "nodes" / f"{n['node_id']}.json").write_text("{}\n")
            (self.root / "nodes" / "commitments" / "policies").mkdir(parents=True, exist_ok=True)
            (self.root / "nodes" / "commitments" / f"{n['node_id']}.json").write_text("{}\n")
            (self.root / "nodes" / "commitments" / "policies" / f"{n['node_id']}.json").write_text("{}\n")
        pop_path.write_text(json.dumps(pop))
        f = self.root / "findings" / f"{DAY}-live" / "12-join"
        f.mkdir(parents=True)
        (f / "finding.json").write_text("{}\n")
        (self.root / "findings" / f"{DAY}-live" / "run.json").write_text("{}\n")
        for name in TEST_PUB:
            j = self.lab / "join" / name
            (j / "probe" / "stranger").mkdir(parents=True)
            (j / "commitment.json").write_text('{"node": "%s"}\n' % name)
            (j / "probe" / "checkpoints.answer.json").write_text("{}\n")
            (j / "probe" / "stranger" / "signing.seed").write_text("00" * 32 + "\n")
        (self.lab / "run").mkdir()
        (self.lab / "run" / "invite.token").write_text("invite-token-value-for-the-test\n")
        self.out = self.lab / "out" / f"loop-lab-{DAY}.tgz"

    def test_packs_repository_paths_with_a_manifest(self):
        self.assertEqual(self.pack(), [])
        with tarfile.open(self.out) as tar:
            names = set(tar.getnames())
            manifest = json.loads(tar.extractfile(f"lab/runs/{DAY}/MANIFEST.json").read())
            for arc, digest in manifest["files"].items():
                self.assertEqual(hashlib.sha256(tar.extractfile(arc).read()).hexdigest(), digest)
        for node_id in self.ids.values():
            self.assertIn(f"nodes/{node_id}.json", names)
            self.assertIn(f"nodes/commitments/{node_id}.json", names)
            self.assertIn(f"nodes/commitments/policies/{node_id}.json", names)
        for arc in ("population/live/population.json", "reporter/reporter.json",
                    f"findings/{DAY}-live/12-join/finding.json", f"findings/{DAY}-live/run.json",
                    f"lab/runs/{DAY}/build.json", f"lab/runs/{DAY}/join/lab-2/commitment.json"):
            self.assertIn(arc, names)
        self.assertFalse([n for n in names if n.endswith((".seed", ".pem"))], names)
        self.assertEqual(set(manifest["files"]) | {f"lab/runs/{DAY}/MANIFEST.json"}, names)

    def test_missing_commitments_stop_the_pack_naming_them(self):
        node_id = next(iter(self.ids.values()))
        (self.root / "nodes" / "commitments" / f"{node_id}.json").unlink()
        errs = self.pack()
        self.assertTrue(any(f"nodes/commitments/{node_id}.json" in e for e in errs), errs)

    def test_refuses_a_nostr_key_in_a_commitment(self):
        node_id = next(iter(self.ids.values()))
        (self.root / "nodes" / "commitments" / f"{node_id}.json").write_text('{"controller": "npub1' + "q" * 58 + '"}\n')
        errs = self.pack()
        self.assertTrue(errs and "Nostr key" in errs[0], errs)

    def test_refuses_a_private_key(self):
        (self.lab / "join" / "lab-1" / "oops.json").write_text(
            "-----BEGIN PRIVATE KEY-----\nMC4CAQAwBQYDK2VwBCIEIA==\n-----END PRIVATE KEY-----\n")
        errs = self.pack()
        self.assertTrue(errs and "private key" in errs[0], errs)
        self.assertFalse(self.out.exists())

    def test_refuses_a_payment_preimage_by_its_name_or_by_its_hash(self):
        pre = "5a" * 32
        h = hashlib.sha256(bytes.fromhex(pre)).hexdigest()
        f = self.root / "findings" / f"{DAY}-live" / "05-deal" / "copy.jsonl"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps({"x-mesh-settlement-v1": {"preimage": pre, "payment_hash": h}}) + "\n")
        errs = self.pack()
        self.assertTrue(any("payment preimage" in e for e in errs), errs)
        self.assertFalse(self.out.exists())
        self.assertFalse(any(pre in e for e in errs))
        f.write_text(json.dumps({"payment_hash": h}) + "\n" + "free text " + pre + "\n")  # keyless: found by its hash
        self.assertTrue(any("payment preimage" in e for e in self.pack()))

    def test_packs_a_witnessed_checkpoint_digest_and_refuses_a_preimage_dressed_as_one(self):
        # capsules 0.1.24: a cll-checkpoint reference beside the witness receipt that registered it (entry_hash =
        # sha256 of the digest) is not a preimage; the same value beside a bare entry_hash is refused.
        cp = "6b" * 32
        h = hashlib.sha256(bytes.fromhex(cp)).hexdigest()
        d = self.root / "findings" / f"{DAY}-live" / "05-deal"
        d.mkdir(parents=True, exist_ok=True)
        (d / "ref.jsonl").write_text(json.dumps({"references": [{"type": "cll-checkpoint", "digest_alg": "SHA-256",
                                                                 "digest": cp}]}, separators=(",", ":")) + "\n")
        receipt = {"ts_url": "https://w.example", "entry_hash": h, "leaf_index": 1, "tree_size": 2,
                   "receipt_b64": base64.b64encode(b"\xd2\x84" + bytes(40)).decode()}
        (d / "ask.json").write_text(json.dumps({"witness": receipt}) + "\n")
        self.assertFalse(any("payment preimage" in e for e in self.pack()))
        (d / "ask.json").write_text(json.dumps({"note": "checkpoint", "secret": cp, "entry_hash": h}) + "\n")
        self.assertTrue(any("payment preimage" in e for e in self.pack()))

    def test_refuses_the_invite_token(self):
        (self.root / "findings" / f"{DAY}-live" / "12-join" / "loop-step.log").write_text(
            "joined with invite-token-value-for-the-test\n")
        errs = self.pack()
        self.assertTrue(errs and "invite token" in errs[0], errs)
        self.assertFalse(self.out.exists())

    def test_refuses_when_something_is_missing(self):
        shutil.rmtree(self.lab / "join" / "lab-3")
        errs = self.pack()
        self.assertTrue(any("join/lab-3" in e for e in errs), errs)
        self.assertFalse(self.out.exists())

    def test_dry_run_lists_files_and_writes_nothing(self):
        r = subprocess.run([sys.executable, "-B", str(ROOT / "lab/pack.py"), "pack", "--lab-dir", str(self.lab),
                            "--date", DAY, "--root", str(self.root), "--dry-run"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"lab/runs/{DAY}/join/lab-1/commitment.json  <-  ", r.stdout)
        self.assertNotIn("signing.seed", r.stdout)
        self.assertFalse(self.out.exists())


class WitnessListingTest(unittest.TestCase):
    """lab/witness.py list: the lab test witness's entries only grow, and never name a node's key."""

    def setUp(self):
        if shutil.which("openssl") is None:
            self.skipTest("SKIPPED LOUDLY: openssl is not installed")
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.listing = self.tmp / "witnesses.json"
        # An empty listing of the committed shape: committing the lab's real entry must not change these tests.
        self.listing.write_text(json.dumps({**json.loads((ROOT / "lab" / "witness" / "witnesses.json").read_text()),
                                            "witnesses": []}))
        self.lab = self.tmp / "lab"
        keys = self.lab / "nodes" / "lab-1" / ".local" / "share" / "capsules" / "keys"
        keys.mkdir(parents=True)
        shutil.copy(ROOT / "tests" / "fixtures" / "step02" / "rehearsal" / "keys" / "alice" / "node-key.pub.pem", keys)

    def key(self, name):
        pem = self.tmp / f"{name}.pem"
        subprocess.run(["openssl", "genpkey", "-algorithm", "ed25519", "-out", str(pem)], check=True,
                       capture_output=True)
        return pem

    def list_key(self, pem, *extra):
        return subprocess.run([sys.executable, "-B", str(ROOT / "lab" / "witness.py"), "list", "--key", str(pem),
                               "--listing", str(self.listing), "--lab-dir", str(self.lab), *extra],
                              capture_output=True, text=True)

    def entries(self):
        return json.loads(self.listing.read_text())["witnesses"]

    def test_the_committed_listing_is_the_labs_test_witness_only(self):
        doc = json.loads((ROOT / "lab" / "witness" / "witnesses.json").read_text())
        self.assertIn("not a witness for the network", doc["about"])
        ids = [e["key_id"] for e in doc["witnesses"]]
        self.assertEqual(len(ids), len(set(ids)))
        for e in doc["witnesses"]:
            self.assertEqual(e["name"], "lab-test-witness")
            self.assertRegex(e["key_id"], r"^[0-9a-f]{64}$")
            self.assertRegex(e["not_before"], r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

    def test_a_rotation_adds_an_entry_and_keeps_the_old_one(self):
        old, new = self.key("old"), self.key("new")
        a = self.list_key(old, "--not-before", "2026-01-01T00:00:00Z")
        self.assertEqual(a.returncode, 0, a.stderr)
        self.assertEqual(self.list_key(old).stdout, a.stdout)  # listing the same key again changes nothing
        b = self.list_key(new, "--not-before", "2026-06-01T00:00:00Z")
        self.assertEqual(b.returncode, 0, b.stderr)
        self.assertEqual([(e["key_id"], e["not_before"]) for e in self.entries()],
                         [(a.stdout.strip(), "2026-01-01T00:00:00Z"), (b.stdout.strip(), "2026-06-01T00:00:00Z")])

    def test_a_nodes_key_is_refused(self):
        alice = ROOT / "tests" / "fixtures" / "step02" / "rehearsal" / "keys" / "alice" / "node-key.pem"
        r = self.list_key(alice)
        self.assertEqual(r.returncode, 1)
        self.assertIn("lab-1's plugin key", r.stderr)
        self.assertEqual(self.entries(), [])


class TmuxIsolationTest(unittest.TestCase):
    """No test may reach the tmux server of whoever runs the tests: lab.sh kill-session there once took down every
    session on it (evidence-network/loop#489)."""

    def test_this_module_talks_only_to_a_private_tmux_server(self):
        self.assertNotIn("TMUX", os.environ)
        self.assertNotIn("TMUX_PANE", os.environ)
        self.assertTrue(os.environ["TMUX_TMPDIR"].startswith("/tmp/loop-test-tmux-"), os.environ["TMUX_TMPDIR"])

    def test_every_module_that_runs_lab_sh_holds_the_isolation_block(self):
        runs_lab = re.compile(r'"lab"\s*/\s*"lab\.sh"')
        missing = [p.name for p in sorted((ROOT / "tests").glob("test*.py"))
                   if runs_lab.search(p.read_text()) and 'os.environ["TMUX_TMPDIR"] = os.environ["LOOP_TEST_TMUX_TMPDIR"]'
                   not in p.read_text()]
        self.assertEqual(missing, [])

    def test_lab_sh_names_its_tmux_session_exactly(self):
        # A bare -t NAME also matches another session by prefix or pattern; "=NAME" matches only NAME.
        text = LAB.read_text()
        targets = re.findall(r'tmux (?:has-session|kill-session|new-window -d) -t "([^"]*)"', text)
        self.assertTrue(targets)
        self.assertEqual({t for t in targets if not t.startswith("=$SESSION")}, set())


class StageReuseTest(unittest.TestCase):
    """lab.sh stage reuses a staged directory keyed by the mesh-llm and capsules commits, and exports THIS run's snapshot."""

    def test_a_reused_staged_dir_does_not_bring_back_its_own_older_snapshot(self):
        import json
        tmp = Path(tempfile.mkdtemp(prefix="stage-reuse-"))
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        snap = json.loads(Path(os.environ["LOOP_DEPS"]).read_text())
        by = {d["name"]: d for d in snap["dependencies"]}
        mesh, cap, pay = by["mesh-llm"]["sha"], by["capsules"]["sha"], by["pay-lightning"]["sha"]
        # The key names pay-lightning too (loop#565): a dir staged before it moved is not reused.
        d = tmp / "stage" / f"ml-{mesh[:12]}-cap{cap[:12]}-pl{pay[:12]}"
        (d / "pay-lightning").mkdir(parents=True)
        for f in ("mesh-llm", "capsules", "pay-lightning/pay-lightning", "pay-lightning.tar.gz"):
            (d / f).write_text("binary\n")
        (d / "mesh-llm.commit").write_text(mesh + "\n")
        (d / "capsules.commit").write_text(cap + "\n")
        (d / "pay-lightning" / "pay-lightning.commit").write_text(pay + "\n")
        old = dict(snap, dependencies=[dict(x, sha="1" * 40) if x["name"] == "capsule-cli" else x for x in snap["dependencies"]])
        (d / "deps.json").write_text(json.dumps(old))
        marker = subprocess.run(["bash", "-c", "find . -type f ! -name .asg-lab-rebuild | LC_ALL=C sort | xargs shasum -a 256"], cwd=d,
                                capture_output=True, text=True).stdout
        (d / ".asg-lab-rebuild").write_text(marker)
        # this run's snapshot: the same mesh-llm and capsules commits, another capsule-cli
        now = tmp / "now.json"
        now.write_text(json.dumps(dict(snap, dependencies=[dict(x, sha="2" * 40) if x["name"] == "capsule-cli" else x
                                                          for x in snap["dependencies"]])))
        r = subprocess.run(["bash", str(LAB), "stage"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env={**os.environ, "LAB_DIR": str(tmp / "lab"), "LAB_OPERATOR": "t", "LAB_STAGE_DIR": str(tmp / "stage"),
                                "LOOP_DEPS": str(now)})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"export LOOP_DEPS={now}", r.stdout)
        self.assertNotIn(str(d / "deps.json"), r.stdout)
        self.assertIn(f"export MESH_LLM_BIN={d}/mesh-llm", r.stdout)
        self.assertIn(f"export PAY_LIGHTNING_BIN={d}/pay-lightning/pay-lightning", r.stdout)
        self.assertIn(f"export PAY_LIGHTNING_ARCHIVE={d}/pay-lightning.tar.gz", r.stdout)
        self.assertIn(f"export PAY_LIGHTNING_SRC={tmp}/stage/src/pay-lightning-{pay}", r.stdout)

    @unittest.skipUnless(sys.platform == "linux", "stage runs on the Linux lab host (its tool probes are GNU's)")
    def test_when_only_pay_lightning_moves_stage_builds_it_anew_from_the_runs_snapshot(self):
        # loop#565: mesh-llm and capsules stay, pay-lightning main moves. The old staged dir is not reused, and the new one's
        # archive, binary and commit stamp are the new snapshot's. Fake build tools; the sources are local repositories.
        import json
        tmp = Path(tempfile.mkdtemp(prefix="stage-cold-"))
        self.addCleanup(__import__("shutil").rmtree, tmp, True)
        snap = json.loads(Path(os.environ["LOOP_DEPS"]).read_text())
        by = {d["name"]: d for d in snap["dependencies"]}

        def commit(repo, files):
            for name, text in {".gitignore": "target/\ndist/\ncrates/evidence-plugin/target/\n", **files}.items():
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(text)
                (repo / name).chmod(0o755)
            run = lambda *a: subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                                            check=True, capture_output=True, text=True).stdout.strip()
            if not (repo / ".git").exists():
                run("init", "-q")
                run("config", "uploadpack.allowAnySHA1InWant", "true")
            run("add", ".")
            run("commit", "-q", "-m", "c")
            return run("rev-parse", "HEAD")

        # mesh-llm floats on lab/asg-* (loop#652), so the run's snapshot names its commit: a fake `git` answers its HEAD, and fetch_dep reuses the tree.
        mesh = by["mesh-llm"]["sha"]
        mesh_tree = tmp / "stage" / "src" / f"mesh-llm-{mesh}"
        mesh_tree.mkdir(parents=True)
        trees = {n: tmp / "remote" / by[n]["repository"] for n in ("capsules", "pay-lightning")}
        shas = {"capsules": commit(trees["capsules"], {"plugin.toml": 'version = "1.0.0"\n', "web-ui/f": "ui",
                                                       "scripts/package.sh": "#!/bin/sh\nexit 0\n"}),
                "pay-lightning": commit(trees["pay-lightning"], {"f": "one"})}
        real_git = __import__("shutil").which("git")
        tools = {
            "git": f"""#!/bin/bash
if [ "$1 $2" = "-C {mesh_tree}" ]; then [ "$3" != rev-parse ] || echo {mesh}; exit 0; fi
exec {real_git} "$@"
""",
            "just": """#!/bin/bash
case "$1" in
  --summary) echo release-build ;;
  release-build) mkdir -p target/release/native-runtimes && echo '#!/bin/sh' > target/release/mesh-llm && chmod +x target/release/mesh-llm ;;
  package) mkdir -p dist/pay-lightning && git rev-parse HEAD > dist/pay-lightning/pay-lightning && chmod +x dist/pay-lightning/pay-lightning
           tar -czf dist/pay-lightning-v1.tar.gz -C dist pay-lightning ;;
esac
""",
            "cargo": "#!/bin/bash\nmkdir -p crates/evidence-plugin/target/release && echo capsules > crates/evidence-plugin/target/release/capsules\n",
            "pnpm": "#!/bin/sh\nexit 0\n",
            "ionice": '#!/bin/sh\nshift\nexec "$@"\n',
            "df": "#!/bin/sh\necho head\necho 'x 1 1 99999999 1% /'\n",
        }
        (tmp / "bin").mkdir()
        for name, text in tools.items():
            (tmp / "bin" / name).write_text(text)
            (tmp / "bin" / name).chmod(0o755)

        def stage(label):
            deps = tmp / f"deps-{label}.json"
            deps.write_text(json.dumps(dict(snap, dependencies=[dict(x, sha=shas.get(x["name"], x["sha"])) for x in snap["dependencies"]])))
            r = subprocess.run(["bash", str(LAB), "stage"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                               env={**os.environ, "PATH": f"{tmp}/bin:{os.environ['PATH']}", "LAB_DIR": str(tmp / "lab"), "LAB_OPERATOR": "t",
                                    "LAB_STAGE_DIR": str(tmp / "stage"), "LOOP_DEPS": str(deps), "LOOP_DEPS_BASE": str(tmp / "remote")})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("stage: built and staged", r.stderr)
            found = [l for l in r.stdout.splitlines() if l.startswith("export MESH_LLM_BIN=")]
            return Path(found[0].split("=", 1)[1]).parent, deps

        first, _ = stage("one")
        before = (first / ".asg-lab-rebuild").read_text()
        shas["pay-lightning"] = commit(trees["pay-lightning"], {"f": "two"})
        second, deps = stage("two")
        pay = shas["pay-lightning"]
        self.assertNotEqual(first, second)
        self.assertTrue(second.name.endswith("-pl" + pay[:12]), second)
        self.assertEqual((second / "pay-lightning" / "pay-lightning").read_text().strip(), pay)
        self.assertEqual((second / "pay-lightning" / "pay-lightning.commit").read_text().strip(), pay)
        unpacked = subprocess.run(["tar", "-xzOf", str(second / "pay-lightning.tar.gz"), "pay-lightning/pay-lightning"], capture_output=True, text=True)
        self.assertEqual(unpacked.stdout.strip(), pay)
        self.assertEqual((second / "deps.json").read_text(), deps.read_text())
        self.assertEqual((first / ".asg-lab-rebuild").read_text(), before)


if __name__ == "__main__":
    unittest.main()

