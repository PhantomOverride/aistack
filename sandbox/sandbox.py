#!/usr/bin/env python3
"""Manage interactive Pi sandboxes with rootless Podman.

The host stack's LiteLLM service is the credential-holding inference proxy. Sandboxes
join only its Compose network and receive a dummy API key, never an upstream key.
"""

import argparse
import fcntl
import json
import tomllib
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
import tty
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "config"))
from model_config import load_config, config_path, ConfigError
LABEL = "io.aistack.sandbox"
NAME_PREFIX = "aistack-sb-"
DEFAULT_IMAGE = "localhost/aistack-pi-sandbox:pi-1.5.2-node-24.24.0"
ID_RE = re.compile(r"^[0-9a-f]{12}$")
ALIAS_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")


class SandboxError(Exception):
    pass


def private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


def cache_root() -> Path:
    base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return private_dir(base / "aistack" / "sandboxes")


def config_values() -> dict:
    return load_config(config_path())


def run(*args: str, capture: bool = True, check: bool = True,
        log: Path | None = None) -> subprocess.CompletedProcess:
    command = ["podman", "--remote", *args]
    try:
        result = subprocess.run(command, text=True, capture_output=capture, check=False)
    except FileNotFoundError as exc:
        raise SandboxError("Podman is required but was not found in PATH") from exc
    if log is not None:
        with log.open("a") as handle:
            handle.write(json.dumps({"time": time.time(), "argv": command,
                                     "exit_code": result.returncode,
                                     "stdout": result.stdout, "stderr": result.stderr}) + "\n")
        log.chmod(0o600)
    if check and result.returncode:
        detail = (result.stderr or result.stdout or "").strip()
        raise SandboxError(f"{' '.join(command[:3])} failed: {detail}")
    return result


def require_stack(values: dict) -> str:
    result = run("inspect", "--format", "{{.State.Running}}", "aistack-litellm", check=False)
    if result.returncode or result.stdout.strip() != "true":
        raise SandboxError("aistack is not up; run 'aistack local' first")
    port = values.get("ports", {}).get("litellm", 1337)
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/v1/models", timeout=3) as reply:
            if reply.status != 200:
                raise SandboxError("aistack LiteLLM is not ready; run 'aistack local' first")
    except (OSError, urllib.error.URLError, ValueError) as exc:
        raise SandboxError("aistack LiteLLM is not ready; run 'aistack local' first") from exc
    networks = run("inspect", "--format", "{{json .NetworkSettings.Networks}}", "aistack-litellm")
    try:
        names = json.loads(networks.stdout)
    except json.JSONDecodeError as exc:
        raise SandboxError("could not find aistack's Podman network") from exc
    if "aistack_aistack" not in names:
        raise SandboxError("aistack's Compose network is missing; run 'aistack local' first")
    return "aistack_aistack"


def containers() -> list[dict]:
    result = run("ps", "-a", "--filter", f"label={LABEL}=1", "--format", "json")
    if not result.stdout.strip():
        return []
    try:
        items = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise SandboxError("could not parse Podman container list") from exc
    return items if isinstance(items, list) else [items]


def item_name(item: dict) -> str:
    names = item.get("Names", "")
    return names[0] if isinstance(names, list) and names else str(names)


def item_id(item: dict) -> str:
    name = item_name(item)
    return name.removeprefix(NAME_PREFIX) if name.startswith(NAME_PREFIX) else ""


def find_item(identifier: str) -> dict:
    matches = [item for item in containers() if item_id(item).startswith(identifier)]
    if len(matches) != 1:
        raise SandboxError(f"sandbox ID {identifier!r} {'is ambiguous' if matches else 'was not found'}")
    return matches[0]


def running(item: dict) -> bool:
    return str(item.get("State", "")).lower() == "running"


def list_sandboxes() -> None:
    print("ID           STATE       MODEL       SOURCE")
    for item in sorted(containers(), key=item_id):
        identifier = item_id(item)
        if not identifier:
            continue
        metadata = cache_root() / identifier / "metadata.json"
        details = json.loads(metadata.read_text()) if metadata.is_file() else {}
        print(f"{identifier:12} {str(item.get('State', '?')):11} "
              f"{details.get('model', '?'):11} {details.get('source', '?')}")


def clean() -> None:
    removed = 0
    for item in containers():
        identifier = item_id(item)
        if identifier and not running(item):
            run("rm", item_name(item))
            removed += 1
    print(f"Removed {removed} stopped sandbox container(s). Cached outputs and logs remain.")


def image_ready(image: str, log: Path) -> None:
    if run("image", "exists", image, check=False).returncode == 0:
        return
    print(f"Building Pi sandbox image {image}...", file=sys.stderr)
    run("build", "-t", image, "-f", str(ROOT / "sandbox" / "Containerfile"),
        str(ROOT / "sandbox"), log=log)


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2) + "\n")
    path.chmod(0o600)


def create(source: Path, mode: str, model: str, image: str, network: str, context: int,
           output_tokens: int) -> str:
    if not source.is_dir():
        raise SandboxError(f"not a directory: {source}")
    identifier = uuid.uuid4().hex[:12]
    home = private_dir(cache_root() / identifier)
    output = private_dir(home / "output")
    agent = private_dir(home / "pi")
    logs = private_dir(home / "logs")
    if mode == "copy":
        workspace = home / "source"
        shutil.copytree(source, workspace, symlinks=True)
        access = "rw"
    else:
        workspace = source
        access = "ro" if mode == "read-only" else "rw"
    write_json(agent / "models.json", {"providers": {"aistack": {
        "baseUrl": "http://litellm:4000/v1", "api": "openai-completions",
        "apiKey": "$OPENAI_API_KEY",
        "models": [{"id": model, "name": model, "reasoning": False,
                    "input": ["text"], "contextWindow": context, "maxTokens": output_tokens}],
    }}})
    write_json(agent / "settings.json", {"defaultProvider": "aistack", "defaultModel": model,
                                         "defaultThinkingLevel": "off", "defaultProjectTrust": "always"})
    write_json(home / "metadata.json", {"id": identifier, "created": datetime.now(timezone.utc).isoformat(),
                                          "source": str(source), "mode": mode, "model": model,
                                          "image": image, "output": str(output)})
    name = NAME_PREFIX + identifier
    lifecycle = logs / "lifecycle.jsonl"
    image_ready(image, lifecycle)
    args = ["run", "--detach", "--name", name, "--label", f"{LABEL}=1", "--network", network,
            "--workdir", "/source", "--env", "HOME=/root", "--env", "PI_CODING_AGENT_DIR=/root/.pi/agent",
            "--env", "OPENAI_API_KEY=aistack-sandbox", "--volume",
            f"{workspace}:/source:{access}{',Z' if mode == 'copy' else ''}",
            "--volume", f"{output}:/output:rw,Z", "--volume", f"{agent}:/root/.pi/agent:rw,Z",
            image, "sleep", "infinity"]
    try:
        run(*args, log=lifecycle)
    except Exception:
        (logs / "create-error.txt").write_text("Container creation failed; inspect Podman output above.\n")
        raise
    return identifier


def attach(identifier: str) -> None:
    item = find_item(identifier)
    identifier = item_id(item)
    name = item_name(item)
    if not running(item):
        run("start", name, log=cache_root() / identifier / "logs" / "lifecycle.jsonl")
    log_dir = private_dir(cache_root() / identifier / "logs")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    transcript = log_dir / f"terminal-{stamp}-{os.getpid()}.log"
    events = log_dir / f"terminal-{stamp}-{os.getpid()}.jsonl"
    print(f"Sandbox {identifier}; output: {cache_root() / identifier / 'output'}")
    print(f"Terminal transcript: {transcript}")
    print("Run 'pi' inside the shell to start the harness. Exit the shell to detach.")
    master, slave = pty.openpty()
    old_tty = termios.tcgetattr(sys.stdin.fileno()) if sys.stdin.isatty() else None
    old_resize = None
    process = None
    try:
        if old_tty is not None:
            def resize(*_args):
                dimensions = fcntl.ioctl(sys.stdin.fileno(), termios.TIOCGWINSZ,
                                         struct.pack("HHHH", 0, 0, 0, 0))
                fcntl.ioctl(master, termios.TIOCSWINSZ, dimensions)

            resize()
            old_resize = signal.signal(signal.SIGWINCH, resize)
        process = subprocess.Popen(["podman", "--remote", "exec", "-it", name, "/bin/bash", "--login"],
                                   stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
        os.close(slave)
        if old_tty is not None:
            tty.setraw(sys.stdin.fileno())
        with transcript.open("ab") as output, events.open("a") as journal:
            transcript.chmod(0o600)
            events.chmod(0o600)
            journal.write(json.dumps({"event": "attach", "time": time.time(), "container": name}) + "\n")
            journal.flush()
            while True:
                readable, _, _ = select.select([master, sys.stdin.fileno()], [], [], 0.2)
                if master in readable:
                    try:
                        data = os.read(master, 65536)
                    except OSError:
                        break
                    if not data:
                        break
                    os.write(sys.stdout.fileno(), data)
                    output.write(data)
                    output.flush()
                    journal.write(json.dumps({"event": "output", "time": time.time(), "bytes": len(data)}) + "\n")
                if sys.stdin.fileno() in readable:
                    data = os.read(sys.stdin.fileno(), 65536)
                    if not data:
                        break
                    os.write(master, data)
                    output.write(data)
                    output.flush()
                    journal.write(json.dumps({"event": "input", "time": time.time(), "bytes": len(data)}) + "\n")
                journal.flush()
                if process.poll() is not None and master not in readable:
                    break
            journal.write(json.dumps({"event": "detach", "time": time.time(),
                                      "exit_code": process.wait()}) + "\n")
    finally:
        if old_tty is not None:
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, old_tty)
        if old_resize is not None:
            signal.signal(signal.SIGWINCH, old_resize)
        if process is not None and process.poll() is None:
            process.terminate()
            process.wait()
        os.close(master)
        run("stop", "--time", "10", name, log=log_dir / "lifecycle.jsonl")


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="aistack sandbox",
                                     description="Start or attach to a Pi sandbox")
    parser.add_argument("target", nargs="?", help="sandbox ID, ls/list, or clean")
    parser.add_argument("--mount", type=Path, default=Path.cwd(), metavar="PATH",
                        help="host folder to expose at /source (default: current directory)")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--copy", action="store_true", help="copy the source into the sandbox cache")
    group.add_argument("--read-only", action="store_true", help="mount the host folder read-only")
    parser.add_argument("--model", metavar="ALIAS", help="aistack model alias")
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    values = config_values()
    network = require_stack(values)
    if args.target in ("ls", "list"):
        list_sandboxes()
        return 0
    if args.target == "clean":
        clean()
        return 0
    if args.target:
        if not ID_RE.fullmatch(args.target):
            raise SandboxError("expected a 12-character sandbox ID; use 'aistack sb ls'")
        attach(args.target)
        return 0
    model = args.model or values.get("sandbox", {}).get("model", "default")
    if not ALIAS_RE.fullmatch(model):
        raise SandboxError(f"invalid sandbox model alias: {model!r}")
    image = values.get("sandbox", {}).get("image", DEFAULT_IMAGE)
    active = ROOT / ".runtime" / "active-profile"
    if not active.is_file():
        raise SandboxError("active profile is unknown; restart aistack before opening a sandbox")
    profile = active.read_text().strip()
    if profile not in values["profiles"]:
        raise SandboxError("active profile is invalid; restart aistack")
    snapshot = ROOT / ".runtime" / f"models-{profile}.json"
    if not snapshot.is_file():
        raise SandboxError("active model configuration is missing; restart aistack")
    try:
        definition = json.loads(snapshot.read_text()).get(model)
    except json.JSONDecodeError as exc:
        raise SandboxError("active model configuration is invalid; restart aistack") from exc
    if definition is None or definition.get("mode", "chat") != "chat":
        raise SandboxError(f"{model!r} is not a chat model in the active {profile} profile")
    context = definition["context_tokens"]
    output_tokens = definition["max_output_tokens"]
    source = args.mount.expanduser().resolve()
    mode = "copy" if args.copy else "read-only" if args.read_only else "mount"
    identifier = create(source, mode, model, image, network, context, output_tokens)
    attach(identifier)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except (SandboxError, ConfigError, OSError, ValueError, tomllib.TOMLDecodeError) as exc:
        print(f"aistack sandbox: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
