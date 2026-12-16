import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock


SPEC = importlib.util.spec_from_file_location("sandbox", Path(__file__).parents[1] / "sandbox" / "sandbox.py")
sandbox = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sandbox)


class SandboxTests(unittest.TestCase):
    def test_stack_must_be_running(self):
        stopped = mock.Mock(returncode=1, stdout="", stderr="not found")
        with mock.patch.object(sandbox, "run", return_value=stopped):
            with self.assertRaisesRegex(sandbox.SandboxError, "aistack is not up"):
                sandbox.require_stack({})

    def test_create_uses_isolated_paths_and_dummy_key(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source"
            source.mkdir()
            (source / "script.sh").write_text("exit 0\n")
            calls = []

            def fake_run(*args, **kwargs):
                calls.append(args)
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(sandbox, "cache_root", return_value=root / "cache"), \
                 mock.patch.object(sandbox, "run", side_effect=fake_run), \
                 mock.patch.object(sandbox, "image_ready"):
                identifier = sandbox.create(source, "read-only", "code", "test-image",
                                            "aistack_aistack", 16384, 4096)
            home = root / "cache" / identifier
            command = next(args for args in calls if args[0] == "run")
            self.assertIn(f"{source}:/source:ro", command)
            self.assertIn(f"{home / 'output'}:/output:rw,Z", command)
            self.assertIn("OPENAI_API_KEY=aistack-sandbox", command)
            self.assertNotIn("real-provider-key", str(command))
            models = json.loads((home / "pi" / "models.json").read_text())
            self.assertEqual(models["providers"]["aistack"]["models"][0]["id"], "code")
            self.assertEqual(models["providers"]["aistack"]["baseUrl"],
                             "http://litellm:4000/v1")

    def test_copy_mode_does_not_mount_original(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            source = root / "source"
            source.mkdir()
            (source / "file").write_text("original")
            calls = []

            def fake_run(*args, **kwargs):
                calls.append(args)
                return mock.Mock(returncode=0, stdout="", stderr="")

            with mock.patch.object(sandbox, "cache_root", return_value=root / "cache"), \
                 mock.patch.object(sandbox, "run", side_effect=fake_run), \
                 mock.patch.object(sandbox, "image_ready"):
                identifier = sandbox.create(source, "copy", "default", "test-image",
                                            "aistack_aistack", 16384, 4096)
            workspace = root / "cache" / identifier / "source"
            self.assertEqual((workspace / "file").read_text(), "original")
            command = next(args for args in calls if args[0] == "run")
            self.assertIn(f"{workspace}:/source:rw,Z", command)
            self.assertNotIn(f"{source}:/source:rw,Z", command)

    def test_new_sandbox_uses_active_model_snapshot(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            runtime = root / ".runtime"
            runtime.mkdir()
            (runtime / "active-profile").write_text("local\n")
            (runtime / "models-local.json").write_text(json.dumps({
                "default": {"mode": "chat", "context_tokens": 8192,
                            "max_output_tokens": 2048}}))
            values = {"sandbox": {"model": "default", "image": "test-image"},
                      "profiles": {"local": {"models": {"default": {
                          "mode": "chat", "context_tokens": 16384,
                          "max_output_tokens": 4096}}}}}
            with mock.patch.object(sandbox, "ROOT", root), \
                 mock.patch.object(sandbox, "config_values", return_value=values), \
                 mock.patch.object(sandbox, "require_stack", return_value="aistack_aistack"), \
                 mock.patch.object(sandbox, "create", return_value="0123456789ab") as create, \
                 mock.patch.object(sandbox, "attach"):
                self.assertEqual(sandbox.main([]), 0)
            self.assertEqual(create.call_args.args[-2:], (8192, 2048))


if __name__ == "__main__":
    unittest.main()
