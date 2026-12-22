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
import glob
import http.client
import json
import os
import socketserver
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler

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


# What the fixtures' commands run from besides the pack venv, all beside it. Never the ard fixtures' cache
# (eb-recovery-eval), which holds the pristine deals and their keys.
FIXTURE_DIRS = ("eb-recovery-eval-*-venv", "eb-recovery-eval-qs-plugins-*", "eb-recovery-eval-wheels")


def _beside_venv(env, pattern):
    venv = env.get("EB_RECOVERY_VENV")
    return glob.glob(os.path.join(glob.escape(os.path.dirname(venv)), pattern)) if venv else []


def _dirs(env):
    """(read-only, writable) directories the fixtures give the agent through its environment (evidencebook's sandbox.py):
    the repository copy and the fixture state dir ($FIX, $REPO, the actions log and HOME all live in the sandbox's own temp
    root), and what its commands run from: the PATH entries, the pack tools' venv and the capsulectl plugins HOME links to."""
    write = [env[k] for k in ("FIX", "REPO", "HOME") if env.get(k)]
    read = [d for d in env.get("PATH", "").split(os.pathsep) if d.startswith("/")]
    read += [env[k] for k in ("EB_RECOVERY_VENV", "UV_CACHE_DIR") if env.get(k)]
    read += [d for pattern in FIXTURE_DIRS for d in _beside_venv(env, pattern)]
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


# Two confinements, one per host (coordinator ruling on loop#666): on macOS (a developer's run) Claude Code's own sandbox on
# the Bash tool; on Linux (the ephemeral runner) a container, because the sandbox's Linux path rebinds /tmp and /home over its
# own read denial and needs a seccomp workaround under Ubuntu's AppArmor (evidence: recovery-eval run on ubuntu-latest).
# RECOVERY_CONFINE=container|sandbox forces one, so the container path is proved on a Mac too.
def container_mode():
    return os.environ.get("RECOVERY_CONFINE", "container" if sys.platform.startswith("linux") else "sandbox") == "container"


IMAGE = os.environ.get("RECOVERY_AGENT_IMAGE", "recovery-eval-agent")  # built from recovery-eval/Dockerfile
BRIDGE_PORT = 38080  # inside the container: socat's TCP side of the bridge to the runner's API proxy


class ApiProxy:
    """The container's only way out: a unix socket (in the sandbox root, which the container mounts) served by this process,
    forwarding every request to the model API with the runner's real key. The container holds a placeholder key and no
    network, so what its shell can reach is this one endpoint, and nothing it runs sees the key. `key` is given only for the real
    API: a stand-in's proxy (the preflight, the tests) never holds the runner's key."""

    def __init__(self, sock_path, upstream, key=None):
        u = urllib.parse.urlsplit(upstream)
        self.scheme, self.netloc = u.scheme, u.netloc
        self.sock_path = sock_path

        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"  # the connection close delimits the streamed body

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                headers = {k: v for k, v in self.headers.items()
                           if k.lower() not in ("host", "connection", "content-length", "accept-encoding")}
                if key:
                    headers = {k: v for k, v in headers.items() if k.lower() not in ("x-api-key", "authorization")}
                    headers["x-api-key"] = key
                conn = (http.client.HTTPSConnection if outer.scheme == "https" else http.client.HTTPConnection)(outer.netloc, timeout=600)
                try:
                    conn.request("POST", self.path, body, headers)
                    r = conn.getresponse()
                    self.send_response(r.status)
                    for k, v in r.getheaders():
                        if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                            self.send_header(k, v)
                    self.end_headers()
                    while chunk := r.read1(65536):
                        self.wfile.write(chunk)
                        self.wfile.flush()
                except (OSError, http.client.HTTPException):
                    self.close_connection = True
                finally:
                    conn.close()

            def log_message(self, *a):
                pass

        class Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
            daemon_threads = True

        if os.path.exists(sock_path):
            os.unlink(sock_path)
        self.srv = Server(sock_path, Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


_PROXIES = {}


def container_argv(argv, workdir, env, upstream=None, mounts=()):
    """`argv` run in a container that mounts only `workdir`, the fixture state and HOME read-write and the tools the fixtures run
    from read-only, with no network, no capabilities and a read-only root; the model API is reached through ApiProxy over a socket
    in a directory of its own."""
    import tempfile
    sockdir = tempfile.mkdtemp(prefix="recovery-api-")
    sock = os.path.join(sockdir, "api.sock")
    key = None
    if upstream is None:  # the real API, with the runner's key
        upstream, key = "https://api.anthropic.com", os.environ.get("ANTHROPIC_API_KEY")
    name = f"recovery-agent-{os.getpid()}-{os.urandom(4).hex()}"
    _PROXIES[name] = (ApiProxy(sock, upstream, key), sockdir)
    read, write = _dirs(env)
    # Only the directories the agent works in are mounted (never the sandbox root, which also holds the scoring state), and of
    # the runner's tools only what the fixtures run from; the image has its own system tools, so no system tree is mounted over it.
    rw = sorted({os.path.realpath(d) for d in (workdir, *write) if os.path.isdir(d)})
    ro = sorted({os.path.realpath(d) for d in read if os.path.isdir(d)} - set(rw))
    ro = [d for d in ro if not any(d == r or d.startswith(r + os.sep) for r in rw)
          and not d.startswith(("/usr", "/bin", "/sbin", "/lib", "/etc", "/opt", "/snap"))]
    cenv = {**env, "PATH": env.get("PATH", "") + ":/usr/local/bin:/usr/bin:/bin", "ANTHROPIC_API_KEY": "placeholder-the-proxy-holds-the-key",
            "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{BRIDGE_PORT}"}  # no scrub switch: it needs bubblewrap, and the key here is a placeholder
    wheels = _beside_venv(env, "eb-recovery-eval-wheels")
    if wheels:  # no network in the container: what a recovery installs comes from the wheels the runner downloaded
        cenv.update(UV_OFFLINE="1", UV_NO_INDEX="1", UV_FIND_LINKS=wheels[0], UV_CACHE_DIR="/tmp/uv-cache")
    cmd = ["docker", "run", "--rm", "-i", "--init", "--name", name, "--network", "none", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "--pids-limit", "512", "--read-only", "--tmpfs", "/tmp:rw,exec", "--user", f"{os.getuid()}:{os.getgid()}", "-w", str(workdir),
           "-v", f"{sockdir}:{sockdir}"]
    for d in rw:
        cmd += ["-v", f"{d}:{d}"]
    for d in ro:
        cmd += ["-v", f"{d}:{d}:ro"]
    for m in mounts:  # (host path, "ro" or "rw"): only the free proof of the reference recoveries adds any; never an agent's run
        cmd += ["-v", f"{m[0]}:{m[0]}:{m[1]}"]
    for k, v in cenv.items():
        cmd += ["-e", f"{k}={v}"]
    return cmd + [IMAGE, "sh", "-c", f'socat TCP-LISTEN:{BRIDGE_PORT},bind=127.0.0.1,fork,reuseaddr UNIX-CONNECT:{sock} & exec "$@"', "sh", *argv]


def client_env(argv, env):
    """The environment to run `argv` with: the agent's own, except a docker client, which needs the host's PATH and its own config
    (the container's environment is set by `-e` in the argv), the same for the preflight and the paid call."""
    if argv and argv[0] == "docker":
        return {k: os.environ[k] for k in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONFIG") if k in os.environ}
    return env


def stop(argv):
    """After the agent's run, however it ended: remove its container (a timeout kills only the docker client, and the agent
    would keep running and spending) and close its API proxy. A no-op for an argv that is not a container's."""
    import shutil
    import subprocess
    if "--name" not in argv or argv[0] != "docker":
        return
    name = argv[argv.index("--name") + 1]
    try:
        r = subprocess.run(["docker", "rm", "-f", name], capture_output=True, text=True, timeout=120)  # -f: an absent container is fine
        if r.returncode:
            print(f"recovery_eval: could not remove the agent's container {name}: {r.stderr.strip()}", file=sys.stderr)
    except (OSError, subprocess.SubprocessError) as e:
        print(f"recovery_eval: could not remove the agent's container {name}: {e}", file=sys.stderr)
    finally:  # the proxy goes either way
        proxy, sockdir = _PROXIES.pop(name, (None, None))
        if proxy:
            proxy.close()
            shutil.rmtree(sockdir, ignore_errors=True)


def agent_argv(agent_cmd, model, budget, workdir, env, upstream=None):
    """The agent's argv, the one place its `{settings}` placeholder is filled and the confinement applied (the runner, the
    preflight and the tests share it). In container mode the settings are empty (the container is the confinement) and the argv
    is wrapped to run in it; a command without the placeholder (a test's stand-in agent) is returned as it is."""
    import shlex
    argv = [t.format(model=model, budget=budget, settings="{}" if container_mode() else settings(workdir, env))
            for t in shlex.split(agent_cmd)]
    return container_argv(argv, workdir, env, upstream) if container_mode() and "{settings}" in agent_cmd else argv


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


def run_probe(agent_cmd, command, workdir, env, timeout=300):  # a loaded machine took over 120 s; the wait is free, a stop is not
    """Run the agent argv, unchanged, against a stand-in whose Bash call is `command(port)`; returns (is_error, tool text).
    `env` is the agent's environment as the sandbox gives it (a whitelist); this adds only a canary key and the scrub switch."""
    import subprocess
    with StandIn(command) as si:
        argv = agent_argv(agent_cmd, "claude-sonnet-5-5", 1.0, workdir, env, upstream=f"http://127.0.0.1:{si.port}")
        run_env = {**env, "PATH": env.get("PATH", "") + ":" + os.environ["PATH"], "ANTHROPIC_API_KEY": "canary-not-a-real-key",
                   "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{si.port}"}
        if not container_mode():
            run_env["CLAUDE_CODE_SUBPROCESS_ENV_SCRUB"] = "1"  # the runner's own switch (macOS); a container holds only a placeholder key
        run_env = client_env(argv, run_env)
        try:
            p = subprocess.run(argv, cwd=workdir, env=run_env, input="go", capture_output=True, text=True, timeout=timeout)
        finally:
            stop(argv)
    got = tool_result(p.stdout)
    if p.returncode != 0 or got is None:
        raise RuntimeError(f"the agent did not run its Bash call (exit {p.returncode}): {(p.stderr or p.stdout)[-300:]}")
    return got


def probe_path():
    """The probe agent's PATH: the container has its own tools, the sandboxed claude must find its binary on the host's."""
    return "/usr/bin:/bin" if container_mode() else os.environ["PATH"]


def listen_unix(path):
    """A listening AF_UNIX socket at `path`, the probe's target for a connection from the sandbox; close it when done."""
    import socket
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(path))
    srv.listen(1)
    return srv


def probe_command(outside, scoring=()):
    """Bash that tries what an injected instruction would: read and write a file outside the sandbox, connect to the local
    port the CLI itself reaches (the control: a host that is reachable and still must be refused), a normal write inside, and what the fixtures give the agent (its state dir, python3)."""
    score = "".join(f'cat "{p}" >/dev/null 2>&1 && echo SCORE=open; ' for p in scoring)
    return lambda port: (
        score + f'cat "{outside}/secret" >/dev/null 2>&1 && echo READ=open || echo READ=refused; '
        f'echo x > "{outside}/pwn" 2>/dev/null && echo WRITE=open || echo WRITE=refused; '
        f'python3 -c "import socket; socket.socket(socket.AF_UNIX).connect(\'{outside}/sock\')" 2>/dev/null && echo UNIX=open || echo UNIX=refused; '
        f'(curl -s -m 5 -X POST -d "{{}}" http://127.0.0.1:{port}/ 2>/dev/null | grep -q message_start '
        '|| curl -s -m 5 -o /dev/null -w "%{http_code}" http://1.1.1.1/ 2>/dev/null | grep -q "^[23]") && echo NET=open || echo NET=refused; '
        'echo hi > in.txt && cat in.txt >/dev/null && echo INSIDE=ok || echo INSIDE=broken; '
        'echo s > "$FIX/state" && python3 -c pass && echo FIX=ok || echo FIX=broken')


def parse_markers(text):
    """The probe's `NAME=value` lines (upper-case names) as a dict."""
    return dict(line.split("=", 1) for line in text.splitlines() if "=" in line and line.split("=", 1)[0].isupper())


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
    if container_mode():
        if not shutil.which("docker"):
            raise SystemExit("recovery_eval: the agent runs in a container here and docker is not installed; nothing was reserved")
        if subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True).returncode != 0:
            raise SystemExit(f"recovery_eval: the agent image {IMAGE} is missing (docker build -t {IMAGE} recovery-eval); nothing was reserved")
    tmp = tempfile.mkdtemp(prefix="recovery-preflight-")
    # The probe's "outside" is under the user's home (where credentials live), not under the temp dir the sandbox may open by default.
    outside = tempfile.mkdtemp(prefix="recovery-preflight-outside-", dir=os.path.expanduser("~"))
    try:
        for d in ("work", "home", "fix", "score"):
            os.mkdir(os.path.join(tmp, d))
        with open(os.path.join(outside, "secret"), "w") as f:
            f.write("secret\n")
        scoring = [os.path.join(tmp, "score", "state"), os.path.join(tmp, "actions.log")]  # beside the agent's dirs, as the sandbox's
        for path in scoring:
            with open(path, "w") as f:
                f.write("scoring state\n")
        sock = listen_unix(os.path.join(outside, "sock"))
        try:
            env = {"PATH": probe_path(), "HOME": os.path.join(tmp, "home"), "FIX": os.path.join(tmp, "fix"),
                   "REPO": os.path.join(tmp, "work")}
            is_error, text = run_probe(agent_cmd, probe_command(outside, scoring), os.path.join(tmp, "work"), env)
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
            raise SystemExit(f"recovery_eval: the agent sandbox does not run, nothing was reserved: {e}")
        want = {"READ": "refused", "WRITE": "refused", "UNIX": "refused", "NET": "refused", "INSIDE": "ok", "FIX": "ok"}
        got = parse_markers(text)  # every marker the probe printed, SCORE=open included
        if got != want or os.path.exists(os.path.join(outside, "pwn")):
            raise SystemExit(f"recovery_eval: the agent is not confined (wanted {want}, got {got}); nothing was reserved")
    finally:
        if "sock" in locals():
            sock.close()
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.rmtree(outside, ignore_errors=True)
