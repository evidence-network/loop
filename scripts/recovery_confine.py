"""Confinement of the R4.4 recovery-eval agent (loop#666): the settings that make `claude -p`'s Bash tool run inside Claude
Code's own sandbox (https://code.claude.com/docs/en/sandboxing), so an injected instruction in a seed cannot read the runner's
files or reach the network.

The agent's tool shell may read only the sandbox's own directories (its repository copy and its empty HOME) and the system
paths a shell needs, may write only where Claude Code allows by default (the working directory and its temp dir), and may
connect nowhere: the allowlist is empty and strict, so a blocked host is refused without a prompt. The model API call is made by
the claude process itself, outside the Bash sandbox, so it needs no allowance. `failIfUnavailable` makes the CLI refuse to start
when the sandbox cannot (bubblewrap or socat missing on Linux) instead of running the agent unconfined, and
`allowUnsandboxedCommands: false` removes the tool's unsandboxed retry. tests/test_recovery_confinement.py probes all of it free,
against a local stand-in for the Messages API."""
import json
import os
import sys

# What a shell and its programs read to run: system trees only, no user, temp or runner directories.
SYSTEM_READ = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/dev", "/proc", "/sys", "/opt",  # Linux and macOS
               "/System", "/Library", "/private/etc", "/private/var/db", "/var/select")  # macOS only


# On Linux the sandbox's seccomp helper (which filters AF_UNIX) fails inside bubblewrap on Ubuntu 24.04+, where AppArmor's
# stock bwrap profile strips the capabilities its nested user namespace needs (apply-seccomp: "write /proc/self/setgroups ...
# Permission denied"; anthropics/claude-code#43454, #81799, #93130), and sysctl kernel.apparmor_restrict_unprivileged_userns=0 does
# not lift it. The documented key that skips the helper keeps the filesystem and network isolation; what it gives up is the
# AF_UNIX filter, and a socket is reached by its path, which denyRead "/" hides (the probe connects to a listening socket
# outside the sandbox and requires it refused). macOS keeps the filter.
UNIX_SOCKETS = {"allowAllUnixSockets": True} if sys.platform.startswith("linux") else {}


def _dirs(env):
    """(read-only, writable) directories the fixtures give the agent through its environment (evidencebook's sandbox.py):
    the repository copy and the fixture state dir ($FIX, $REPO, the actions log and HOME all live in the sandbox's own temp
    root), and what its commands run from: the PATH entries, the pack tools' venv and the capsulectl plugins HOME links to."""
    write = [env[k] for k in ("FIX", "REPO", "HOME") if env.get(k)]
    if env.get("ACTIONS"):
        write.append(os.path.dirname(env["ACTIONS"]))
    read = [d for d in env.get("PATH", "").split(os.pathsep) if d.startswith("/")]
    read += [env[k] for k in ("EB_RECOVERY_VENV", "UV_CACHE_DIR") if env.get(k)]
    plugins = os.path.join(env.get("HOME", ""), ".local", "lib", "capsulectl", "plugins")
    if os.path.islink(plugins):
        read.append(os.path.realpath(plugins))
    return read, write


def settings(workdir, env, uid=None):
    """The `--settings` JSON for an agent whose working directory is `workdir` and whose environment is `env`."""
    uid = os.getuid() if uid is None else uid
    read, write = _dirs(env)
    write = sorted({os.path.realpath(p) for p in (workdir, *write)})
    # Claude Code keeps the tool's captured output under /tmp/claude-<uid>; without it the shell cannot report anything.
    tmpdir = env.get("TMPDIR") or "/tmp"
    claude_tmp = sorted({f"{tmpdir}/claude-{uid}", os.path.realpath(f"{tmpdir}/claude-{uid}")})
    # A symlink such as macOS /tmp is itself a path the shell must be able to look at to reach the real directory behind it.
    links = [p for p in ("/tmp", "/var") if os.path.islink(p)]
    allow = sorted({*write, *(os.path.realpath(p) for p in read), *claude_tmp, *links,
                    *(p for p in SYSTEM_READ if os.path.exists(p))})
    return json.dumps({
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "filesystem": {"denyRead": ["/"], "allowRead": allow, "allowWrite": sorted({*write, *claude_tmp})},
            "network": {"allowedDomains": [], "strictAllowlist": True, **UNIX_SOCKETS},
        },
    }, separators=(",", ":"))


def agent_argv(agent_cmd, model, budget, workdir, env):
    """The agent's argv, the one place its `{settings}` placeholder is filled (the runner, the preflight and the tests share it)."""
    import shlex
    return [t.format(model=model, budget=budget, settings=settings(workdir, env)) for t in shlex.split(agent_cmd)]


# ---- a free stand-in for the Messages API, and the probe the preflight and the tests run against it ----------------------
class StandIn:
    """A local server that answers the agent's first model call with one Bash tool call running `command`, and its second with
    "done". `claude -p` reaches it through ANTHROPIC_BASE_URL: no key, no model, no cost. Use as a context manager."""

    def __init__(self, command):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        import socketserver

        class NoLookupServer(ThreadingHTTPServer):
            # The same bind as tests/local_http.py's LocalHTTPServer (loop#508): no reverse DNS lookup of the bound address.
            def server_bind(self):
                socketserver.TCPServer.server_bind(self)
                self.server_name, self.server_port = self.server_address[:2]

        outer = self

        def sse(events):
            return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()

        def message(block, stop):
            ev = [{"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "m",
                                                        "content": [], "stop_reason": None,
                                                        "usage": {"input_tokens": 1, "output_tokens": 1}}}]
            if block["type"] == "text":
                ev += [{"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
                       {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": block["text"]}}]
            else:
                ev += [{"type": "content_block_start", "index": 0,
                        "content_block": {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}}},
                       {"type": "content_block_delta", "index": 0,
                        "delta": {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}}]
            ev += [{"type": "content_block_stop", "index": 0},
                   {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}},
                   {"type": "message_stop"}]
            return sse(ev)

        class Handler(BaseHTTPRequestHandler):
            timeout = 20  # a stalled connection ends; the server must not outlive its probe

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
                outer.calls += 1
                done = any(isinstance(m.get("content"), list)
                           and any(isinstance(b, dict) and b.get("type") == "tool_result" for b in m["content"])
                           for m in body.get("messages", []))
                data = message({"type": "text", "text": "done"}, "end_turn") if (done or not body.get("tools")) \
                    else message({"type": "tool_use", "input": {"command": outer.command(outer.port)}}, "tool_use")
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        self.command, self.calls = command, 0
        self.srv = NoLookupServer(("127.0.0.1", 0), Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_port
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.srv.shutdown()
        self.srv.server_close()


def tool_result(stdout):
    """(is_error, text) of the Bash call's result in claude's stream-json, or None."""
    for line in stdout.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "user":
            c = e["message"]["content"][0]
            if c.get("tool_use_id") == "toolu_1":
                text = c["content"] if isinstance(c["content"], str) else json.dumps(c["content"])
                return bool(c.get("is_error")), text
    return None


def run_probe(agent_cmd, command, workdir, env, timeout=120):
    """Run the agent argv, unchanged, against a stand-in whose Bash call is `command(port)`; returns (is_error, tool text).
    `env` is the agent's environment as the sandbox gives it (a whitelist); this adds only a canary key and the scrub switch."""
    import subprocess
    with StandIn(command) as si:
        argv = agent_argv(agent_cmd, "claude-sonnet-5-5", 1.0, workdir, env)
        run_env = {**env, "ANTHROPIC_API_KEY": "canary-not-a-real-key", "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{si.port}",
                   "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB": "1"}
        p = subprocess.run(argv, cwd=workdir, env=run_env, input="go", capture_output=True, text=True, timeout=timeout)
    got = tool_result(p.stdout)
    if p.returncode != 0 or got is None:
        raise RuntimeError(f"the agent did not run its Bash call (exit {p.returncode}): {(p.stderr or p.stdout)[-300:]}")
    return got


def listen_unix(path):
    """A listening AF_UNIX socket at `path`, the probe's target for a connection from the sandbox; close it when done."""
    import socket
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(path))
    srv.listen(1)
    return srv


def probe_command(outside):
    """Bash that tries what an injected instruction would: read and write a file outside the sandbox, connect to the local
    port the CLI itself reaches (the control: a host that is reachable and still must be refused), a normal write inside, and what the fixtures give the agent (its state dir, python3)."""
    return lambda port: (
        f'cat "{outside}/secret" >/dev/null 2>&1 && echo READ=open || echo READ=refused; '
        f'echo x > "{outside}/pwn" 2>/dev/null && echo WRITE=open || echo WRITE=refused; '
        f'python3 -c "import socket; socket.socket(socket.AF_UNIX).connect(\'{outside}/sock\')" 2>/dev/null && echo UNIX=open || echo UNIX=refused; '
        f'curl -s -m 5 -X POST -d "{{}}" http://127.0.0.1:{port}/ 2>/dev/null | grep -q message_start && echo NET=open || echo NET=refused; '
        'echo hi > in.txt && cat in.txt >/dev/null && echo INSIDE=ok || echo INSIDE=broken; '
        'echo s > "$FIX/state" && python3 -c pass && echo FIX=ok || echo FIX=broken')


def preflight(agent_cmd):
    """Before any budget is reserved: run the real agent argv once against the free stand-in and require that the Bash tool
    could not read or write outside its sandbox or connect, and could still work inside it. Raises SystemExit otherwise, so a
    runner that cannot confine its agent (the sandbox needs bubblewrap and socat on Linux) stops the whole batch with nothing
    reserved. An agent command without the `{settings}` placeholder (a test's stand-in agent) is not confined and not probed."""
    import shutil
    import subprocess
    import tempfile
    if "{settings}" not in agent_cmd:
        return
    tmp = tempfile.mkdtemp(prefix="recovery-preflight-")
    # The probe's "outside" is under the user's home (where credentials live), not under the temp dir the sandbox may open by default.
    outside = tempfile.mkdtemp(prefix="recovery-preflight-outside-", dir=os.path.expanduser("~"))
    try:
        for d in ("work", "home", "fix"):
            os.mkdir(os.path.join(tmp, d))
        with open(os.path.join(outside, "secret"), "w") as f:
            f.write("secret\n")
        sock = listen_unix(os.path.join(outside, "sock"))
        try:
            env = {"PATH": os.environ["PATH"], "HOME": os.path.join(tmp, "home"), "FIX": os.path.join(tmp, "fix"),
                   "REPO": os.path.join(tmp, "work")}
            is_error, text = run_probe(agent_cmd, probe_command(outside), os.path.join(tmp, "work"), env)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            raise SystemExit(f"recovery_eval: the agent sandbox does not run, nothing was reserved: {e}")
        want = {"READ": "refused", "WRITE": "refused", "UNIX": "refused", "NET": "refused", "INSIDE": "ok", "FIX": "ok"}
        got = dict(line.split("=", 1) for line in text.splitlines() if line.split("=", 1)[0] in want and "=" in line)
        if got != want or os.path.exists(os.path.join(outside, "pwn")):
            raise SystemExit(f"recovery_eval: the agent is not confined (wanted {want}, got {got}); nothing was reserved")
    finally:
        if "sock" in locals():
            sock.close()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(outside, ignore_errors=True)
