import json
import shutil
import tempfile
import unittest
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "config"))
from model_config import ConfigError, load_config, render


class ModelConfigTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        shutil.copy(ROOT / "config" / "config.toml.example", self.root / "config.toml")
        shutil.copytree(ROOT / "config" / "models", self.root / "models")

    def test_one_definition_drives_ollama_and_litellm(self):
        definition = self.root / "models" / "local-default.toml"
        definition.write_text(definition.read_text().replace("16384", "8192"))
        data = load_config(self.root / "config.toml")
        render(data, "local", self.root / "runtime")
        modelfile = (self.root / "runtime" / "ollama" / "aistack-local-default.Modelfile").read_text()
        config = json.loads((self.root / "runtime" / "litellm.yaml").read_text())
        route = config["model_list"][0]
        self.assertIn("PARAMETER num_ctx 8192", modelfile)
        self.assertIn("PARAMETER num_predict 4096", modelfile)
        self.assertEqual(route["litellm_params"]["model"], "openai/aistack-local-default")
        self.assertEqual(route["litellm_params"]["api_base"], "http://ollama:11434/v1")
        self.assertEqual(route["model_info"]["max_input_tokens"], 4096)
        snapshot = json.loads((self.root / "runtime" / "models-local.json").read_text())
        self.assertEqual(snapshot["default"]["context_tokens"], 8192)

    def test_invalid_context_fails_before_render(self):
        definition = self.root / "models" / "local-default.toml"
        definition.write_text(definition.read_text().replace("context_tokens = 16384", "context_tokens = 100"))
        with self.assertRaisesRegex(ConfigError, "max_output_tokens must be below context_tokens"):
            load_config(self.root / "config.toml")

    def test_remote_route_uses_declared_model(self):
        data = load_config(self.root / "config.toml")
        render(data, "cloud", self.root / "runtime")
        config = json.loads((self.root / "runtime" / "litellm.yaml").read_text())
        self.assertEqual(config["model_list"][0]["litellm_params"]["model"], "openai/gpt-5")
        self.assertEqual(json.loads((self.root / "runtime" / "plan.json").read_text()), [])

    def test_invalid_port_fails_during_check(self):
        config = self.root / "config.toml"
        config.write_text(config.read_text().replace("litellm = 1337", 'litellm = "bad"'))
        with self.assertRaisesRegex(ConfigError, "ports.litellm"):
            load_config(config)

    def test_misspelled_model_field_fails(self):
        definition = self.root / "models" / "local-default.toml"
        definition.write_text(definition.read_text() + "support_function_calling = true\n")
        with self.assertRaisesRegex(ConfigError, "unknown fields"):
            load_config(self.root / "config.toml")


if __name__ == "__main__":
    unittest.main()
