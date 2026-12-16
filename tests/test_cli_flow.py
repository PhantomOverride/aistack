"""Exercise the Bash provisioning flow without Podman or model downloads."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FAKE_PODMAN = '''#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["AISTACK_FAKE_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["--remote", "inspect"]:
    print("false")
elif "exec" in args and args[-2:] == ["ollama", "list"]:
    print("NAME ID SIZE MODIFIED")
elif "ps" in args:
    print("litellm running")
'''


class CliFlowTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "bin").mkdir()
        (self.root / "config").mkdir()
        (self.root / "fake-bin").mkdir()
        shutil.copy(ROOT / "bin" / "aistack", self.root / "bin" / "aistack")
        shutil.copy(ROOT / "config" / "model_config.py", self.root / "config" / "model_config.py")
        shutil.copy(ROOT / "compose.yaml", self.root / "compose.yaml")
        shutil.copy(ROOT / "config" / "containers.conf", self.root / "config" / "containers.conf")
        user = self.root / "user-config" / "aistack"
        user.mkdir(parents=True)
        shutil.copy(ROOT / "config" / "config.toml.example", user / "config.toml")
        shutil.copytree(ROOT / "config" / "models", user / "models")
        fake = self.root / "fake-bin" / "podman"
        fake.write_text(FAKE_PODMAN)
        fake.chmod(0o755)
        systemctl = self.root / "fake-bin" / "systemctl"
        systemctl.write_text("#!/bin/sh\nexit 0\n")
        systemctl.chmod(0o755)
        self.log = self.root / "podman.jsonl"
        self.env = {**os.environ, "PATH": f"{self.root / 'fake-bin'}:{os.environ['PATH']}",
                    "XDG_CONFIG_HOME": str(self.root / "user-config"),
                    "AISTACK_FAKE_LOG": str(self.log)}

    def cli(self, *args):
        return subprocess.run([str(self.root / "bin" / "aistack"), *args], env=self.env,
                              text=True, capture_output=True, timeout=15)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_local_provisions_derived_models(self):
        result = self.cli("local")
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = self.calls()
        pulls = [call[-1] for call in calls if "pull" in call]
        creates = [call for call in calls if "create" in call]
        self.assertEqual(len(pulls), 5)
        self.assertEqual(len(creates), 6)
        self.assertTrue(any("aistack-local-default" in call for call in creates))
        self.assertEqual((self.root / ".runtime" / "active-profile").read_text(), "local\n")

    def test_remote_status_does_not_query_stopped_ollama(self):
        result = self.cli("cloud")
        self.assertEqual(result.returncode, 0, result.stderr)
        before = len(self.calls())
        status = self.cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertEqual((self.root / ".runtime" / "active-profile").read_text(), "cloud\n")
        self.assertFalse(any("exec" in call and "ollama" in call
                             for call in self.calls()[before:]))


if __name__ == "__main__":
    unittest.main()
