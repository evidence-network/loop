"""steps/deps.sh go_asg (loop#647): ASG modules come from the Go module proxy; one it lacks is fetched from its repository,
and the person is told. Real go, against a local module proxy that has nothing."""
import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))
from local_http import LocalHTTPServer  # noqa: E402

DEPS = ROOT / "steps" / "deps.sh"
MODULE = "github.com/action-state-group/no-such-module"


class Missing(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(404)
        self.end_headers()
        self.wfile.write(b"not found: fetch timed out")

    def log_message(self, *a):
        pass


@unittest.skipUnless(shutil.which("go"), "go is not installed")
class GoAsgTest(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.dir = Path(self._t.name)
        self.server = LocalHTTPServer(("127.0.0.1", 0), Missing)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.proxy = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self._t.cleanup()

    def run_go(self, command, **env):
        # git cannot reach github.com here, so a direct fetch fails at once: the test reads what go was told to do.
        base = {k: v for k, v in os.environ.items() if not k.startswith("GO")}
        base.update(HOME=str(self.dir), GOPATH=str(self.dir / "gopath"), GOENV=str(self.dir / "goenv"), GOTOOLCHAIN="local",
                    GOPROXY=f"{self.proxy},direct", GOSUMDB="off", GOFLAGS="-modcacherw", GIT_ALLOW_PROTOCOL="none",
                    DEPS=str(DEPS), LOOP_NOTICE_FD="3")
        base.update(env)
        base = {k: v for k, v in base.items() if v is not None}
        script = f'exec 3>"$HOME/notice"; . "$DEPS"; go_asg {command}'
        r = subprocess.run(["bash", "-euc", script], cwd=self.dir, env=base, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=120)
        return r, (self.dir / "notice").read_text()

    def test_a_module_the_proxy_lacks_is_fetched_directly_once_and_the_person_is_told(self):
        r, notice = self.run_go(f"go install {MODULE}/cmd/x@v1.0.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(notice.count("does not have a part of action-state-group/no-such-module yet"), 1, r.stderr)
        self.assertIn("404 Not Found", r.stderr)
        # the second try went to the repository (which this test cannot reach)
        self.assertIn("git ls-remote", r.stderr)

    def test_a_commit_the_checksum_database_lacks_too_goes_without_that_check_and_says_so(self):
        # A stand-in for go that prints what go 1.27.5 printed against proxy.golang.org and sum.golang.org on 2026-12-27.
        fake = self.dir / "build"
        fake.write_text(f"""#!/bin/sh
m={MODULE}/go; v=v0.0.1-0.20261226112829-1494151bc049
case ",$GONOPROXY," in *,{MODULE},*) ;; *)
  echo "go: $m@$v: reading {self.proxy}/$m/@v/$v.info: 404 Not Found" >&2; exit 1 ;; esac
case ",$GONOSUMDB," in *,{MODULE},*) echo built; exit 0 ;; esac
echo "go: $m@$v: verifying go.mod: using key sum.golang.org+c987407f: $m@$v/go.mod: " >&2
printf '\\tserver response: not found: \\n' >&2; exit 1
""")
        fake.chmod(0o755)
        r, notice = self.run_go(str(fake))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "built\n")
        self.assertIn("so it is fetched from its repository instead", notice)
        self.assertIn("without that check", notice)

    def test_another_modules_404_never_turns_the_checksum_database_off(self):
        fake = self.dir / "build"
        fake.write_text(f"""#!/bin/sh
case ",$GONOPROXY," in *,{MODULE},*) ;; *)
  echo "go: {MODULE}@v1.0.0: reading {self.proxy}/{MODULE}/@v/v1.0.0.info: 404 Not Found" >&2; exit 1 ;; esac
case ",$GONOSUMDB," in *,{MODULE},*) echo built; exit 0 ;; esac
echo "go: {MODULE}@v1.0.0: verifying module: checksum mismatch" >&2
printf "\\treading example.com/@v/v1.zip: 404 Not Found\\n" >&2; exit 1
""")
        fake.chmod(0o755)
        r, notice = self.run_go(str(fake))
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("without that check", notice)

    def test_anothers_module_the_proxy_lacks_keeps_its_direct_fetch(self):
        fake = self.dir / "build"
        fake.write_text(f"""#!/bin/sh
case ",$GONOPROXY," in *,example.com/Big,*)
  case ",$GONOPROXY," in *,{MODULE},*) echo built; exit 0 ;; esac
  echo "go: {MODULE}@v1.0.0: reading {self.proxy}/{MODULE}/@v/v1.0.0.info: 404 Not Found" >&2; exit 1 ;; esac
echo "go: example.com/Big@v1.0.0: reading {self.proxy}/example.com/%21big/@v/v1.0.0.info: 404 Not Found" >&2; exit 1
""")
        fake.chmod(0o755)
        r, notice = self.run_go(str(fake))
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "built"), r.stderr)
        self.assertIn("does not have example.com/Big,", notice)
        self.assertIn("part of action-state-group/no-such-module", notice)  # found after it, and still handled

    def test_another_failure_is_returned_as_it_is(self):
        r, notice = self.run_go("go build ./nothing-here")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(notice, "")

    def test_a_proxy_list_without_direct_saved_with_go_env_is_left_alone(self):
        (self.dir / "goenv").write_text(f"GOPROXY={self.proxy}\n")
        r, notice = self.run_go(f"go install {MODULE}/cmd/x@v1.0.0", GOPROXY=None)
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(notice, "")
        self.assertNotIn("git ls-remote", r.stderr)

    def test_the_callers_goprivate_is_kept(self):
        r, _ = self.run_go("bash -c 'go env GOPRIVATE GONOPROXY'", GOPRIVATE="example.com/*")
        self.assertEqual(r.stdout.split(), ["example.com/*", "example.com/*"], r.stderr)


if __name__ == "__main__":
    unittest.main()
