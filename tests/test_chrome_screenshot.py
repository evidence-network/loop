"""scripts/chrome_screenshot.sh (loop#722): the screenshot file decides, not Chrome's exit code."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "chrome_screenshot.sh"
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 30000 + b"\x00\x00\x00\x00IEND\xae\x42\x60\x82"


class ChromeScreenshot(unittest.TestCase):
    def run_with(self, written, exit_code, stale=None, stuck=False):
        """A fake Chrome that writes `written` (None: nothing) to its --screenshot path and exits `exit_code`."""
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            out, data, chrome = d / "shot.png", d / "data", d / "chrome"
            if written is not None:
                data.write_bytes(written)
            if stale is not None:
                out.write_bytes(stale)
            chrome.write_text(f"#!{sys.executable}\nimport shutil, sys, os\n"
                              "dst = [a for a in sys.argv if a.startswith('--screenshot=')][0].split('=', 1)[1]\n"
                              f"if os.path.exists({str(data)!r}): shutil.copy({str(data)!r}, dst)\n"
                              f"sys.exit({exit_code})\n")
            chrome.chmod(0o755)
            env = dict(os.environ)
            if stuck:  # the old screenshot cannot be removed: an rm that fails, which a root user cannot get past either
                (d / "rm").write_text("#!/bin/sh\nexit 1\n")
                (d / "rm").chmod(0o755)
                env["PATH"] = f"{d}:{env['PATH']}"
            r = subprocess.run(["bash", str(SCRIPT), str(out), str(chrome), "--headless=new", "file:///x"],
                               capture_output=True, text=True, timeout=60, env=env)
            return r.returncode, r.stderr

    def test_a_complete_screenshot_passes_whatever_chrome_exits_with(self):
        self.assertEqual(self.run_with(PNG, 0), (0, ""))
        code, err = self.run_with(PNG, 133)
        self.assertEqual(code, 0)
        self.assertIn("Chrome exited 133 after writing a complete screenshot", err)

    def test_a_missing_truncated_small_or_stale_screenshot_fails(self):
        small = PNG[:8] + PNG[-12:]
        for name, written, stale in (("missing", None, None), ("truncated", PNG[:-20], None), ("small", small, None),
                                     ("not a png", b"x" * 30000 + PNG[-12:], None), ("stale file", None, PNG)):
            for exit_code in (0, 1):
                with self.subTest(name, exit_code=exit_code):
                    self.assertEqual(self.run_with(written, exit_code, stale)[0], 1)

    def test_an_old_screenshot_that_cannot_be_removed_fails(self):
        self.assertEqual(self.run_with(None, 0, stale=PNG, stuck=True)[0], 1)


if __name__ == "__main__":
    unittest.main()
