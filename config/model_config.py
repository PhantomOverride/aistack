#!/usr/bin/env python3
"""Validate aistack TOML and render the active profile's runtime configuration."""

import argparse
import json
import os
import re
import shlex
import sys
import tomllib
from pathlib import Path

ALIASES = ("default", "code", "translate", "fast", "offensive", "embed")
PROFILES = ("local", "lite", "lab", "cloud")
MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/:@+-]*$")


class ConfigError(Exception):
    pass


def config_path():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "aistack" / "config.toml"


def read_toml(path):
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"missing {path}; run ./scripts/install.sh") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from exc


def positive_int(value, field):
    if type(value) is not int or value <= 0:
        raise ConfigError(f"{field} must be a positive integer")
    return value


def table(value, field):
    if not isinstance(value, dict):
        raise ConfigError(f"{field} must be a TOML table")
    return value


def nonempty_string(value, field):
    if not isinstance(value, str) or not value.strip() or "\n" in value:
        raise ConfigError(f"{field} must be a nonempty single-line string")
    return value


def known_fields(value, allowed, field):
    unknown = set(value) - set(allowed)
    if unknown:
        raise ConfigError(f"{field}: unknown fields: {', '.join(sorted(unknown))}")


def load_config(path=None):
    path = Path(path or config_path()).expanduser().resolve()
    data = read_toml(path)
    known_fields(data, ("ports", "images", "litellm", "ollama", "sandbox", "profiles"), str(path))
    profiles = table(data.get("profiles"), "profiles")
    known_fields(profiles, PROFILES, "profiles")
    for profile in PROFILES:
        spec = table(profiles.get(profile), f"profiles.{profile}")
        known_fields(spec, ("engine", "models", "api_base", "api_key"), f"profiles.{profile}")
        if spec.get("engine") != ("ollama" if profile in ("local", "lite") else "openai"):
            raise ConfigError(f"profiles.{profile}.engine must be {'ollama' if profile in ('local', 'lite') else 'openai'}")
        models = table(spec.get("models"), f"profiles.{profile}.models")
        if set(models) != set(ALIASES):
            raise ConfigError(f"profiles.{profile}.models must reference {', '.join(ALIASES)}")
        for alias, filename in models.items():
            if not isinstance(filename, str) or Path(filename).is_absolute():
                raise ConfigError(f"{profile}.{alias} must reference a relative model file")
            model_path = (path.parent / filename).resolve()
            if not model_path.is_relative_to(path.parent):
                raise ConfigError(f"{profile}.{alias} model file escapes the config directory")
            model = read_toml(model_path)
            known_fields(model, ("model", "context_tokens", "max_output_tokens", "mode",
                                 "supports_function_calling", "supports_parallel_function_calling"), str(model_path))
            identifier = model.get("model")
            if not isinstance(identifier, str) or not MODEL.fullmatch(identifier):
                raise ConfigError(f"{model_path}: invalid model ID")
            context = positive_int(model.get("context_tokens"), f"{model_path}: context_tokens")
            output = positive_int(model.get("max_output_tokens"), f"{model_path}: max_output_tokens")
            if output >= context:
                raise ConfigError(f"{model_path}: max_output_tokens must be below context_tokens")
            mode = model.get("mode", "chat")
            if mode not in ("chat", "embedding") or (alias == "embed") != (mode == "embedding"):
                raise ConfigError(f"{model_path}: invalid mode for {alias}")
            for flag in ("supports_function_calling", "supports_parallel_function_calling"):
                if flag in model and type(model[flag]) is not bool:
                    raise ConfigError(f"{model_path}: {flag} must be a boolean")
            models[alias] = model
        if profile in ("lab", "cloud"):
            nonempty_string(spec.get("api_base"), f"profiles.{profile}.api_base")
            nonempty_string(spec.get("api_key"), f"profiles.{profile}.api_key")
            if not spec["api_base"].endswith("/v1"):
                raise ConfigError(f"profiles.{profile}.api_base must end in /v1")
    sandbox = table(data.get("sandbox", {}), "sandbox")
    known_fields(sandbox, ("model", "image"), "sandbox")
    if sandbox:
        if "model" in sandbox and sandbox["model"] not in ALIASES[:-1]:
            raise ConfigError("sandbox.model must name a chat alias")
        if "image" in sandbox:
            nonempty_string(sandbox["image"], "sandbox.image")
    runtime_env(data)
    return data


def runtime_env(data):
    ports = table(data.get("ports", {}), "ports")
    images = table(data.get("images", {}), "images")
    litellm = table(data.get("litellm", {}), "litellm")
    ollama = table(data.get("ollama", {}), "ollama")
    known_fields(ports, ("litellm", "ollama", "open_webui"), "ports")
    known_fields(images, ("litellm", "ollama", "open_webui"), "images")
    known_fields(litellm, ("detailed_debug",), "litellm")
    known_fields(ollama, ("gpu_device",), "ollama")
    debug = litellm.get("detailed_debug", False)
    if type(debug) is not bool:
        raise ConfigError("litellm.detailed_debug must be true or false")
    values = {
        "LITELLM_PORT": str(ports.get("litellm", 1337)),
        "OLLAMA_PORT": str(ports.get("ollama", 1338)),
        "OPEN_WEBUI_PORT": str(ports.get("open_webui", 1339)),
        "LITELLM_IMAGE": images.get("litellm", "ghcr.io/berriai/litellm:v1.113.5"),
        "OLLAMA_IMAGE": images.get("ollama", "docker.io/ollama/ollama:0.40.22"),
        "OPEN_WEBUI_IMAGE": images.get("open_webui", "ghcr.io/open-webui/open-webui:v0.14.0"),
        "OLLAMA_GPU_DEVICE": ollama.get("gpu_device", ""),
        "LITELLM_DETAILED_DEBUG": str(debug).lower(),
    }
    for key in ("LITELLM_PORT", "OLLAMA_PORT", "OPEN_WEBUI_PORT"):
        field = {"LITELLM_PORT": "litellm", "OLLAMA_PORT": "ollama",
                 "OPEN_WEBUI_PORT": "open_webui"}[key]
        number = positive_int(ports.get(field, {"litellm": 1337, "ollama": 1338,
                                               "open_webui": 1339}[field]), f"ports.{field}")
        if number > 65535:
            raise ConfigError(f"{key} is outside the TCP port range")
    for key in ("LITELLM_IMAGE", "OLLAMA_IMAGE", "OPEN_WEBUI_IMAGE"):
        nonempty_string(values[key], key)
    if not isinstance(values["OLLAMA_GPU_DEVICE"], str):
        raise ConfigError("ollama.gpu_device must be a string")
    if values["OLLAMA_GPU_DEVICE"]:
        nonempty_string(values["OLLAMA_GPU_DEVICE"], "ollama.gpu_device")
    return values


def write_private(path, content):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.chmod(0o700)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(content)
    temporary.chmod(0o600)
    temporary.replace(path)


def render(data, profile, runtime):
    spec = data["profiles"][profile]
    entries, plan = [], []
    write_private(runtime / f"models-{profile}.json", json.dumps(spec["models"], indent=2) + "\n")
    for alias in ALIASES:
        definition = spec["models"][alias]
        upstream = definition["model"]
        if spec["engine"] == "ollama":
            derived = f"aistack-{profile}-{alias}"
            modelfile = runtime / "ollama" / f"{derived}.Modelfile"
            # Ollama's OpenAI API has no request field for context size; this
            # derived model fixes it at creation time for both API families.
            contents = f"FROM {upstream}\nPARAMETER num_ctx {definition['context_tokens']}\n"
            if definition.get("mode", "chat") == "chat":
                contents += f"PARAMETER num_predict {definition['max_output_tokens']}\n"
            write_private(modelfile, contents)
            plan.append({"source": upstream, "derived": derived, "modelfile": str(modelfile)})
            upstream = derived
            api_base, api_key = "http://ollama:11434/v1", "not-needed-for-local-ollama"
        else:
            api_base, api_key = spec["api_base"], spec["api_key"]
        info = {"mode": definition.get("mode", "chat"),
                "max_input_tokens": definition["context_tokens"] - definition["max_output_tokens"],
                "max_output_tokens": definition["max_output_tokens"]}
        for flag in ("supports_function_calling", "supports_parallel_function_calling"):
            if flag in definition:
                info[flag] = definition[flag]
        entries.append({"model_name": alias, "model_info": info,
                        "litellm_params": {"model": f"openai/{upstream}",
                                           "api_base": api_base, "api_key": api_key}})
    write_private(runtime / "litellm.yaml", json.dumps({"model_list": entries}, indent=2) + "\n")
    write_private(runtime / "plan.json", json.dumps(plan, indent=2) + "\n")
    write_private(runtime / "sources.txt", "".join(source + "\n" for source in
                  dict.fromkeys(item["source"] for item in plan)))
    write_private(runtime / "creates.tsv", "".join(
        f"{item['source']}\t{item['derived']}\t{Path(item['modelfile']).name}\n"
        for item in plan))
    env = runtime_env(data)
    write_private(runtime / "profile.env", "\n".join(f"export {key}={shlex.quote(value)}" for key, value in env.items()) + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("render", "check"))
    parser.add_argument("profile", choices=PROFILES)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--runtime", type=Path)
    args = parser.parse_args()
    data = load_config(args.config)
    if args.command == "render":
        if not args.runtime:
            parser.error("--runtime is required for render")
        render(data, args.profile, args.runtime)
    print(f"aistack: {args.profile} model configuration valid", file=sys.stderr)


if __name__ == "__main__":
    try:
        main()
    except (ConfigError, OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"aistack: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
