#!/usr/bin/env bash
set -euo pipefail

readonly PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}/aistack"
readonly INSTALL_DIR="${XDG_BIN_HOME:-$HOME/.local/bin}"
readonly USER_CONFIG="$CONFIG_HOME/config.toml"
readonly BIN_LINK="$INSTALL_DIR/aistack"

confirm() {
  local reply
  read -r -p "$1 [y/N] " reply </dev/tty || reply=""
  [[ "${reply,,}" == y || "${reply,,}" == yes ]]
}

write_config() {
  install -m 600 "$PROJECT_DIR/config/config.toml.example" "$USER_CONFIG"
  printf '%s %s; set endpoint URLs, models, and credentials before using lab or cloud.\n' "$1" "$USER_CONFIG"
}

install_aistack() {
  if [[ ( -e "$BIN_LINK" || -L "$BIN_LINK" ) && "$(readlink -f "$BIN_LINK")" != "$PROJECT_DIR/bin/aistack" ]]; then
    printf 'Refusing to replace unrelated %s\n' "$BIN_LINK" >&2
    exit 1
  fi
  mkdir -p "$CONFIG_HOME" "$INSTALL_DIR"
  mkdir -p "$CONFIG_HOME/models"
  chmod 700 "$CONFIG_HOME" "$CONFIG_HOME/models"
  if [[ -f "$CONFIG_HOME/config.env" && ! -f "$USER_CONFIG" ]]; then
    printf 'Existing %s/config.env found; it is retained. Review and copy its custom values into the new TOML files.\n' "$CONFIG_HOME" >&2
  fi
  if [[ -f "$USER_CONFIG" ]]; then
    if confirm "$USER_CONFIG already exists; overwrite with defaults?"; then
      write_config 'Overwrote'
    else
      printf 'Kept existing %s\n' "$USER_CONFIG"
    fi
  else
    write_config 'Created'
  fi
  for model_file in "$PROJECT_DIR"/config/models/*.toml; do
    target="$CONFIG_HOME/models/$(basename "$model_file")"
    if [[ ! -e "$target" ]]; then
      install -m 600 "$model_file" "$target"
    fi
  done
  printf 'Installed missing model definitions in %s/models; existing definitions were kept.\n' "$CONFIG_HOME"
  ln -sfn "$PROJECT_DIR/bin/aistack" "$BIN_LINK"
  printf 'Installed %s\n' "$BIN_LINK"
  case ":$PATH:" in
    *":$INSTALL_DIR:"*) printf 'Run: aistack local\n' ;;
    *) printf 'Add %s to PATH, then run: aistack local\n' "$INSTALL_DIR" ;;
  esac
}

uninstall_aistack() {
  if [[ -L "$BIN_LINK" && "$(readlink -f "$BIN_LINK")" == "$PROJECT_DIR/bin/aistack" ]]; then
    rm -f "$BIN_LINK"
    printf 'Removed %s\n' "$BIN_LINK"
  fi
  if [[ -d "$CONFIG_HOME" ]]; then
    printf 'Kept user configuration in %s\n' "$CONFIG_HOME"
  fi
  printf 'Uninstalled. Containers and volumes are untouched; run "aistack reset all" before uninstalling to remove those.\n'
}

main() {
  case "${1:-install}" in
    install) install_aistack ;;
    uninstall) uninstall_aistack ;;
    *) printf 'Usage: install.sh [install|uninstall]\n' >&2; exit 2 ;;
  esac
}

main "$@"
