# Maintaining aistack versions

Review releases every month or two, and sooner for a relevant security fix. The
sample configuration and Compose fallbacks pin these image versions as of
2026-12-16:

| Component | Current pin | Where to change it | Release notes |
| --- | --- | --- | --- |
| LiteLLM | `ghcr.io/berriai/litellm:v1.113.5` | `config/config.toml.example`, `compose.yaml` | [LiteLLM releases](https://github.com/BerriAI/litellm/releases) |
| Ollama | `docker.io/ollama/ollama:0.40.22` | `config/config.toml.example`, `compose.yaml` | [Ollama releases](https://github.com/ollama/ollama/releases) |
| Open WebUI | `ghcr.io/open-webui/open-webui:v0.14.0` | `config/config.toml.example`, `compose.yaml` | [Open WebUI releases](https://github.com/open-webui/open-webui/releases) |
| Sandbox Node base | `node:24.24.0-bookworm-slim` | `sandbox/Containerfile` | [Node releases](https://nodejs.org/en/blog/release/) |
| Sandbox Pi | `@earendil-works/pi-coding-agent@1.5.2` | `sandbox/Containerfile` | [Pi releases](https://github.com/earendil-works/pi/releases) |

The private `~/.config/aistack/config.toml` contains its own image values. Updating
the repository sample does **not** change an existing private config. Update those
three values there after selecting and checking new tags. Version tags prevent
automatic jumps between releases; for an immutable image, use a digest reference
after verifying the image's architecture and origin.

## Upgrade procedure

1. Read the upstream release notes between the current and proposed versions.
   Check for configuration changes, volume migrations, and changes to OpenAI API
   compatibility. Confirm the exact image tag exists before editing the pin.
   Open WebUI v0.14.0 no longer reads `ENABLE_EVALUATION_ARENA_MODELS`, and its
   former direct connections feature has been replaced; review its settings when
   moving from an older image.
2. Record the old image references. Back up the `aistack_open-webui-data` volume
   before an Open WebUI upgrade; its database may be migrated on startup. Back up
   `aistack_ollama-models` as well if replacing the Ollama image or its storage
   layout. Keep the old image available until the new one is verified.
3. Change the image values in both `config/config.toml.example` and the matching
   fallbacks in `compose.yaml`. Change your private config separately. For a Node
   or Pi upgrade, change `sandbox/Containerfile`, then change the sandbox image
   tag in both `sandbox/sandbox.py` (`DEFAULT_IMAGE`) and the sample/private
   `[sandbox].image`. The new tag makes the Python handler build a new image instead
   of reusing its cached one.
4. Run static checks first: `bash -n bin/aistack`,
   `python3 -m unittest discover -s tests -v`, and
   `aistack config check local`. With a rendered profile, run
   `LITELLM_CONFIG="$PWD/.runtime/litellm.yaml" AISTACK_MODELFILES_DIR="$PWD/.runtime/ollama" podman-compose -f compose.yaml config`.
   The last command renders Compose without starting containers or pulling models.
5. On a machine with enough space, pull the selected images and start the profile
   you actually use with `aistack local`, `aistack lite`, `aistack lab`, or
   `aistack cloud`. Local/lite currently pull all configured Ollama models. Verify
   `aistack status`, `GET /v1/models`, one chat request, and the Open WebUI page.
   For Pi, additionally verify a streamed tool call and its follow-up in a sandbox.
6. If the upgrade fails, restore the previous image values and recreate the
   services. An Open WebUI database migration may require restoring its volume
   backup; changing only the image tag may not reverse that migration.

Keep `[litellm].detailed_debug = false` in the private config during normal use.
Temporarily set it to `true` and recreate LiteLLM when diagnosing a request;
its debug logs can contain prompts and source text. Set it back to `false` when
finished.
