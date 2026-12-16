# aistack

aistack provides an unauthenticated OpenAI-compatible LiteLLM endpoint at `http://127.0.0.1:1337/v1`, a preconfigured Open WebUI at `http://127.0.0.1:1339`, and stable aliases such as `default` and `code` for local or remote inference.

## Pi sandboxes

Start the stack first (`aistack local`, `aistack lite`, `aistack lab`, or `aistack cloud`).
The sandbox command checks that LiteLLM is running and responding; otherwise it exits
with an instruction to start the stack. It builds a Pi image on first use and opens
a shell in a new rootless Podman container. Run `pi` in that shell to use the harness.
Exiting the shell stops the container; you can restart and reattach later by ID.

```bash
cd /path/to/project
aistack sandbox                         # mount this folder read/write at /source
aistack sb --mount /path/to/project --read-only
aistack sb --mount /path/to/project --copy --model code
aistack sb ls                           # list IDs, states, models, source paths
aistack sb ID                           # start if stopped, then attach
aistack sb clean                        # remove stopped sandbox containers
```

`--copy` puts a writable copy under the sandbox cache. With `--read-only`, Pi can
still write scripts and results to `/output`. The default is a direct writable
mount of the current directory. Each sandbox has a persistent
`~/.cache/aistack/sandboxes/ID/` (or `$XDG_CACHE_HOME/aistack/sandboxes/ID/`)
containing `output/`, Pi's agent directory and sessions in `pi/`, metadata, and
`logs/`. The logs include terminal input/output transcripts and Podman lifecycle
records. `clean` removes containers but retains these files for inspection.

The sandbox joins the stack's Compose network and calls `http://litellm:4000/v1`
using the selected alias (`default` unless `--model` or `[sandbox].model` changes it).
LiteLLM keeps remote profile credentials; Pi receives only a dummy key. This uses
the same separation as Kjell's container pattern while reusing aistack's existing
inference proxy. No provider credential is copied into the sandbox image, config,
or environment. The container has normal network access and can use the
unauthenticated LiteLLM service while it runs. The sample local `default` and
`code` routes advertise function calling for Pi. The underlying model must also
handle tool calls correctly; if it does not, select a working lab or cloud route.

The image installs Pi 1.5.2 and standard shell tools, following Kjell's pinned
image approach. Set `[sandbox].image` in the private main config. Pi's context
and output limits come from the selected model definition in the active profile.
The sandbox handler is Python, invoked directly by `sb` and `sandbox`.

It uses rootless Podman. LiteLLM, Ollama, and Open WebUI publish ports only on loopback, so no external network interface is exposed. Ollama also remains directly available at `http://127.0.0.1:1338` when the local profile is active. Open WebUI is preconfigured to call LiteLLM through the Compose network rather than Ollama directly. The private Compose network allows LiteLLM to reach Ollama and, for remote profiles, its configured upstream.

```
Linux laptop (rootless Podman)

  Browser -- 127.0.0.1:1339 --> [ Open WebUI ]
                                        |
                                        | Compose network only
  Local clients -- 127.0.0.1:1337/v1 -> [ LiteLLM ]
                                        | aliases: default, code,
                                        | translate, fast, embed
                        +---------------+----------------+
                        |                                |
                 local / lite profiles             lab / cloud profiles
                        |                                |
                    [ Ollama ]                    remote upstream
                        |
  Local clients -- 127.0.0.1:1338 --> local models

  The stack services publish ports only on 127.0.0.1; LiteLLM can reach its remote upstream.
```

Open WebUI starts in text-only mode: it disables memories, web search, search-query generation, code execution/interpreter, and user webhooks. The local `default` and `code` LiteLLM aliases advertise function calling for Pi, but Open WebUI's own tools stay disabled. Enable a WebUI feature only after validating it with the selected model.

## Prerequisites

Install rootless Podman and a Podman Compose provider for your distribution. On Debian, Kali, or Ubuntu:

```bash
sudo apt update
sudo apt install -y podman podman-compose python3
```

Python 3.11 or newer is required for the standard-library TOML parser.

Run `podman info` as the target user before installation. It must succeed without `sudo`.

## NVIDIA GPU Setup

Local inference works on CPU without extra configuration. To forward an NVIDIA GPU into rootless Ollama, install an NVIDIA driver, the NVIDIA Container Toolkit, and register the GPU as a CDI device for Podman.

On Debian-family distributions with the appropriate NVIDIA package repository enabled, a typical installation is:

```bash
sudo apt update
sudo apt install -y nvidia-driver

# Reboot to load driver

sudo apt-get update && sudo apt-get install -y --no-install-recommends \
   ca-certificates \
   curl \
   gnupg2

curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey | sudo gpg --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg \
  && curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list | \
    sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' | \
    sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list

sudo apt-get update

export NVIDIA_CONTAINER_TOOLKIT_VERSION=1.20.1-1
sudo apt-get install -y \
   nvidia-container-toolkit=${NVIDIA_CONTAINER_TOOLKIT_VERSION} \
   nvidia-container-toolkit-base=${NVIDIA_CONTAINER_TOOLKIT_VERSION} \
   libnvidia-container-tools=${NVIDIA_CONTAINER_TOOLKIT_VERSION} \
   libnvidia-container1=${NVIDIA_CONTAINER_TOOLKIT_VERSION}

# Ready!
```

Restart after installing or updating the NVIDIA driver, then verify the host driver:

```bash
nvidia-smi
```

Generate the CDI specification and verify that Podman can discover the GPU. The exact CDI file location is distribution-dependent; `nvidia-ctk cdi generate` writes the standard system location when run with `sudo`.

```bash
sudo nvidia-ctk cdi generate --output=/etc/cdi/nvidia.yaml
nvidia-ctk cdi list
```

The list must include `nvidia.com/gpu=all`. Confirm rootless container access before enabling it for AI Stack. The first command may pull the CUDA image:

```bash
podman --remote run --rm --device nvidia.com/gpu=all \
  docker.io/nvidia/cuda:12.8.0-base-ubuntu24.04 nvidia-smi
```

Enable the CDI device in the private AI Stack configuration, then recreate the local profile:

```bash
# In ~/.config/aistack/config.toml, set:
# [ollama]
# gpu_device = "nvidia.com/gpu=all"
aistack local
```

Check GPU discovery in the Ollama log:

```bash
podman --remote logs --tail 100 aistack-ollama
```

Look for `library=CUDA` and the NVIDIA GPU model. During an inference request, `nvidia-smi` should show Ollama using GPU memory.

## Install

```bash
./scripts/install.sh
```

The installer places the helper in `~/.local/bin/aistack`, creates a mode-`0600` main configuration file at `~/.config/aistack/config.toml`, and copies missing model definitions to `~/.config/aistack/models/`. Add `~/.local/bin` to `PATH` if needed. Existing model files are kept; the installer asks before overwriting the main file. If you have an older `config.env`, it is retained so you can copy custom values into the new TOML files.

Container image versions are pinned in the sample configuration and Compose defaults. See [MAINTENANCE.md](MAINTENANCE.md) when updating them. Set `[litellm].detailed_debug = true` in the private config only while troubleshooting; it defaults to `false`.

Every profile reads `~/.config/aistack/config.toml`, which references one TOML file per model alias and profile. Run `aistack config check local` (or `lite`, `lab`, `cloud`) to validate the configuration without starting containers. Run `./scripts/install.sh uninstall` to remove the helper symlink. It preserves your configuration, containers, and volumes; run `aistack reset all` before uninstalling if you want to remove the stack volumes.

## Profiles

```bash
aistack local
aistack lite
aistack local --insecure-pull
aistack lab
aistack cloud
aistack status
aistack models
aistack stop
aistack reset all
aistack reset ollama
aistack reset openwebui
```

`local` starts Ollama, pulls models such as `gemma4:e4b-it-qat` once into the persistent `ollama-models` volume, and starts LiteLLM and Open WebUI. `lite` targets battery and CPU-first laptops and pulls lighter models. `lab` and `cloud` stop Ollama and route aliases to the configured OpenAI-compatible endpoint. Switching between `local` and `lite` force-recreates Ollama, LiteLLM, and Open WebUI; cached models remain in the persistent volume. The user configuration holds every profile's per-alias model IDs, the container image references, the remote endpoint URLs, and the API keys; do not commit it. Override any default loopback port in that configuration when it is already occupied.

When an Ollama model registry requires redirects that its default pull client cannot follow, use `aistack local --insecure-pull` or `aistack lite --insecure-pull`. This passes `--insecure` only to model downloads performed by that command.

Each model file declares its upstream `model`, `context_tokens`, `max_output_tokens`, and `mode`; chat models can also declare function-calling capabilities. For example, edit `~/.config/aistack/models/local-default.toml` to choose Gemma and 16K context. On `aistack local`, the renderer writes `FROM gemma4:e4b-it-qat`, `PARAMETER num_ctx 16384`, and `PARAMETER num_predict 4096` into an Ollama Modelfile, creates `aistack-local-default`, and points LiteLLM's `default` alias at that derived model. Ollama therefore runs with the declared limits for chat completions and Responses requests. The lab and cloud values describe upstream limits for LiteLLM and Pi; aistack cannot change a remote provider's actual context window.

`aistack reset all` stops the stack and removes its persistent Ollama model cache and Open WebUI data volumes. `aistack reset ollama` removes only the Ollama model cache; `aistack reset openwebui` removes only Open WebUI data. Reset does not remove images, Podman data from other projects, or `~/.config/aistack/config.toml`. The next `local` or `lite` run downloads required models again.

Local aliases are for this demo are:

| Alias | Ollama model |
| --- | --- |
| `default`, `code` | `gemma4:e4b-it-qat` |
| `translate` | `translategemma:4b` |
| `fast` | `llama3.2:3b` |
| `offensive` | `hf.co/prithivMLmods/Qwen3.8-27B-abliterated-GGUF:Q4_K_M` |
| `embed` | `bge-m3` |


The sample [main config](config/config.toml.example) references separate files in [models](config/models) for `local`, `lite`, `lab`, and `cloud`. Edit the profile's `api_base` and `api_key` for remote routing. All four profiles include an `embed` alias. Local and lite use Ollama; lab and cloud use OpenAI-compatible upstreams. LiteLLM sends chat completions to upstream chat completions and Responses to upstream Responses when supported.

## Security Boundary

There is intentionally no LiteLLM master key and no Ollama authentication. This is acceptable only because Compose binds both services explicitly to `127.0.0.1`. Do not change those bindings to `0.0.0.0` or another externally reachable address without adding authentication and reviewing access controls.

Remote credentials are supplied to LiteLLM only through the rendered active profile configuration. They are never needed by applications that call localhost.

## Verify

After `aistack local` completes, test the endpoint:

```bash
curl http://127.0.0.1:1337/v1/models
curl http://127.0.0.1:1338/api/tags
curl http://127.0.0.1:1337/v1/chat/completions \
  -H 'content-type: application/json' \
  -d '{"model":"default","messages":[{"role":"user","content":"Reply with one word: ready"}]}'
curl -sS http://127.0.0.1:1337/v1/embeddings \
  -H 'content-type: application/json' \
  -d '{"model":"embed","input":"text to index"}'
```

Open `http://127.0.0.1:1339` to use the preconfigured Open WebUI. It is intentionally unauthenticated because it is loopback-only, like LiteLLM and Ollama.

Inspect published addresses with `podman --remote ps --format '{{.Names}} {{.Ports}}'`; every published port must start with `127.0.0.1:`. Switching to `lab` or `cloud` should leave LiteLLM and Open WebUI running.

## Logs And Diagnostics

The Docker Compose provider uses Podman's rootless API socket, so use `podman --remote` for container inspection and logs.

```bash
# Stack status and loopback port bindings.
aistack status
podman --remote ps -a --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'

# Follow logs. Press Ctrl+C to stop following without stopping the service.
podman --remote logs -f aistack-litellm
podman --remote logs -f aistack-open-webui
podman --remote logs -f aistack-ollama

# Inspect recent logs without following them.
podman --remote logs --tail 200 aistack-litellm
podman --remote logs --tail 200 aistack-open-webui
podman --remote logs --tail 200 aistack-ollama
```

Check loaded models and context in ollama:
```
podman --remote exec aistack-ollama ollama ps
```

Use these checks to separate proxy, model, and UI problems:

```bash
# Confirm the proxy aliases and the local Ollama model cache.
curl -fsS http://127.0.0.1:1337/v1/models
aistack models

# Send a direct request through LiteLLM, bypassing Open WebUI.
curl -i -sS http://127.0.0.1:1337/v1/chat/completions \
  -H 'content-type: application/json' \
  -d '{"model":"default","messages":[{"role":"user","content":"Reply exactly: ready"}],"stream":false}'

# Check the direct local Ollama endpoint while the local profile is active.
curl -i -sS http://127.0.0.1:1338/api/tags

# Render the effective local Compose configuration without changing containers.
cd /home/kali/aistack
LITELLM_CONFIG=$PWD/.runtime/litellm.yaml \
  AISTACK_MODELFILES_DIR=$PWD/.runtime/ollama \
  podman compose -f compose.yaml config
```

For detailed request diagnostics, set `[litellm].detailed_debug = true` in the private config and restart the active profile. Restore `false` afterward; detailed logs may contain prompts and source text.
