"""lab.sh LAB_WITNESS_URL: every node's launcher names the witness, whatever the plugin's default or the shell holds."""
import shutil
import tempfile
import unittest
from pathlib import Path

from test_lab_bringup import lab_sh

HOSTED = "https://witness.agentactioncapsule.org"


class WitnessSettingTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {"LAB_DIR": str(self.tmp / "lab"), "LAB_OPERATOR": "op", "MESH_LLM_BIN": "/opt/mesh-llm",
                    "CAPSULES_BIN": "/opt/capsules"}

    def start(self, **env):
        r = lab_sh("--dry-run", "start", env={**self.env, **env})
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def launchers(self, out):
        lines = [line for line in out.splitlines() if line.lstrip().startswith("exec env")]
        self.assertEqual(len(lines), 3, out)
        return lines

    def assert_named(self, out, url):
        for line in self.launchers(out):
            self.assertIn(f"CAPSULES_CHECKPOINT_WITNESS_URLS={url} ", line)
            self.assertIn("CAPSULES_CHECKPOINT_WITNESS_KEYS= ", line)

    def test_the_default_names_the_hosted_witness_in_every_launcher(self):
        self.assert_named(self.start(), HOSTED)

    def test_the_lab_setting_decides_not_the_shell(self):
        inherited = {"CAPSULES_CHECKPOINT_WITNESS_URLS": "https://other.example",
                     "CAPSULES_CHECKPOINT_WITNESS_KEYS": '{"%s": "%s"}' % (HOSTED, "0" * 64)}
        out = self.start(**inherited)
        self.assert_named(out, HOSTED)
        self.assertNotIn("other.example", out)
        self.assertNotIn("0" * 64, out)
        self.assert_named(self.start(LAB_WITNESS_URL="https://witness.example:8443/a", **inherited),
                          "https://witness.example:8443/a")
        self.assert_named(self.start(LAB_WITNESS_URL="off", **inherited), "off")

    def test_anything_but_one_https_url_or_off_is_refused(self):
        for value in ("http://witness.example", "witness.example", "https://a.example,https://b.example",
                      "https://a.example https://b.example", 'https://a.example"', "OFF"):
            r = lab_sh("--dry-run", "start", env={**self.env, "LAB_WITNESS_URL": value})
            self.assertEqual(r.returncode, 2, value)
            self.assertIn("LAB_WITNESS_URL", r.stderr)

    def test_the_two_hosts_cannot_differ(self):
        def digest(**env):
            r = lab_sh("config-digest", env={**self.env, **env})
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.strip()

        self.assertEqual(digest(), digest(LAB_WITNESS_URL=HOSTED))
        self.assertNotEqual(digest(), digest(LAB_WITNESS_URL="off"))

    def test_the_setting_leaves_config_toml_alone(self):
        def configs(out):
            return [block.split("  > ", 1)[0] for block in out.split("config.toml:")[1:]]

        self.assertEqual(configs(self.start()), configs(self.start(LAB_WITNESS_URL="off")))


if __name__ == "__main__":
    unittest.main()
