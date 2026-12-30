#!/usr/bin/env bash
# Chatcap installer for Linux (macOS best effort).
#
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/faridhafizh/chatcap/main/install.sh | bash
#
# Environment overrides:
#   CHATCAP_VERSION=v0.4.0   install a specific tag or branch
#   CHATCAP_EDGE=1           track the main branch
#   CHATCAP_NO_GUI=1         skip the desktop GUI dependency (PySide6)
#   CHATCAP_PYTHON=3.12      Python version managed by uv
#   CHATCAP_SOURCE=...       override install source (local folder, wheel or URL)
#
# Installs uv (if missing), a managed Python, and Chatcap with the desktop GUI
# via `uv tool`. No sudo and no build tools are required.
set -euo pipefail

REPO="faridhafizh/chatcap"
GUI_REQ="PySide6-Essentials>=6.6"
VERSION="${CHATCAP_VERSION:-}"
EDGE="${CHATCAP_EDGE:-0}"
NO_GUI="${CHATCAP_NO_GUI:-0}"
PYTHON_VERSION="${CHATCAP_PYTHON:-3.12}"
SOURCE="${CHATCAP_SOURCE:-}"

if [ -t 1 ]; then
  C_RESET=$'\033[0m'
  C_CYAN=$'\033[36m'
  C_GREEN=$'\033[32m'
  C_YELLOW=$'\033[33m'
  C_RED=$'\033[31m'
else
  C_RESET=""
  C_CYAN=""
  C_GREEN=""
  C_YELLOW=""
  C_RED=""
fi

step() { printf '%s==> %s%s\n' "$C_CYAN" "$1" "$C_RESET"; }
ok() { printf '  %sok:%s %s\n' "$C_GREEN" "$C_RESET" "$1"; }
warn() { printf '  %swarning:%s %s\n' "$C_YELLOW" "$C_RESET" "$1" >&2; }
fail() {
  printf '\n%sInstallation failed:%s %s\n' "$C_RED" "$C_RESET" "$1" >&2
  printf 'Troubleshooting: https://github.com/%s#-troubleshooting\n' "$REPO" >&2
  exit 1
}
trap 'fail "unexpected error at line $LINENO"' ERR

find_uv() {
  if command -v uv >/dev/null 2>&1; then
    command -v uv
    return 0
  fi
  local candidate
  for candidate in "$HOME/.local/bin/uv" "$HOME/.cargo/bin/uv" "/usr/local/bin/uv" "/opt/homebrew/bin/uv"; do
    if [ -x "$candidate" ]; then
      printf '%s' "$candidate"
      return 0
    fi
  done
  return 1
}

ensure_uv() {
  local uv candidate arch asset tmp extracted
  if uv="$(find_uv)"; then
    UV="$uv"
    return 0
  fi

  step "Installing uv (Python toolchain manager)..."
  if ! curl -fsSL https://astral.sh/uv/install.sh | sh; then
    warn "astral.sh installer failed; downloading uv directly from GitHub."
    arch="$(uname -m)"
    case "$(uname -s)" in
      Darwin)
        case "$arch" in
          arm64) asset="uv-aarch64-apple-darwin.tar.gz" ;;
          *) asset="uv-x86_64-apple-darwin.tar.gz" ;;
        esac
        ;;
      *)
        case "$arch" in
          x86_64 | amd64) asset="uv-x86_64-unknown-linux-gnu.tar.gz" ;;
          aarch64 | arm64) asset="uv-aarch64-unknown-linux-gnu.tar.gz" ;;
          *) fail "Unsupported architecture: $arch" ;;
        esac
        ;;
    esac
    mkdir -p "$HOME/.local/bin"
    tmp="$(mktemp -d)"
    curl -fsSL "https://github.com/astral-sh/uv/releases/latest/download/$asset" -o "$tmp/uv.tar.gz" || fail "could not download uv"
    tar -xzf "$tmp/uv.tar.gz" -C "$tmp" || fail "could not extract uv"
    extracted="$(find "$tmp" -type f -name uv | head -n 1)"
    [ -n "$extracted" ] || fail "could not find the uv binary in the archive"
    install -m 0755 "$extracted" "$HOME/.local/bin/uv" || fail "could not install uv to ~/.local/bin"
    rm -rf "$tmp"
  fi

  export PATH="$HOME/.local/bin:$PATH"
  if [ -f "$HOME/.local/bin/env" ]; then
    # shellcheck disable=SC1091
    . "$HOME/.local/bin/env"
  fi
  uv="$(find_uv)" || fail "uv was installed but could not be found on PATH."
  UV="$uv"
}

resolve_latest_tag() {
  local location json tag
  location="$(curl -fsSI -o /dev/null -w '%{redirect_url}' "https://github.com/$REPO/releases/latest" 2>/dev/null || true)"
  if [[ "$location" == */tag/* ]]; then
    tag="${location##*/tag/}"
    tag="${tag%%\?*}"
    if [ -n "$tag" ]; then
      RESOLVED_TAG="$tag"
      return 0
    fi
  fi

  json="$(curl -fsSL -H 'User-Agent: chatcap-installer' "https://api.github.com/repos/$REPO/releases/latest" 2>/dev/null || true)"
  tag="$(printf '%s' "$json" | sed -n 's/.*"tag_name"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -n 1)"
  if [ -n "$tag" ]; then
    RESOLVED_TAG="$tag"
    return 0
  fi

  json="$(curl -fsSL -H 'User-Agent: chatcap-installer' "https://api.github.com/repos/$REPO/tags?per_page=100" 2>/dev/null || true)"
  tag="$(printf '%s' "$json" | grep -o '"name"[[:space:]]*:[[:space:]]*"v\?[0-9][^"]*"' | head -n 1 | sed 's/.*"\([^"]*\)"$/\1/')"
  if [ -n "$tag" ]; then
    RESOLVED_TAG="$tag"
    return 0
  fi
  RESOLVED_TAG=""
}

main() {
  printf '\n  Chatcap installer (Linux/macOS)\n\n'

  local ref channel gui_flag resolved_version cfg
  if [ -n "$VERSION" ]; then
    ref="$VERSION"
    channel="pinned"
  elif [ "$EDGE" = "1" ]; then
    ref="main"
    channel="edge"
  else
    step "Resolving latest release..."
    resolve_latest_tag
    if [ -n "$RESOLVED_TAG" ]; then
      ref="$RESOLVED_TAG"
      channel="stable"
    else
      ref="main"
      channel="edge"
      warn "No release tags found yet; installing from the main branch."
    fi
  fi

  if [ -z "$SOURCE" ]; then
    SOURCE="https://github.com/$REPO/archive/$ref.tar.gz"
  fi

  UV=""
  ensure_uv
  ok "uv: $UV"

  step "Ensuring Python $PYTHON_VERSION..."
  "$UV" python install "$PYTHON_VERSION" || fail "uv python install failed."

  local install_args=(tool install --force --python "$PYTHON_VERSION")
  if [ "$NO_GUI" != "1" ]; then
    install_args+=(--with "$GUI_REQ")
  fi
  install_args+=("$SOURCE")

  step "Installing chatcap ($channel: $ref)..."
  printf '  source: %s\n' "$SOURCE"
  "$UV" "${install_args[@]}" || fail "uv tool install failed."

  "$UV" tool update-shell >/dev/null 2>&1 || true
  export PATH="$HOME/.local/bin:$PATH"

  gui_flag="true"
  if [ "$NO_GUI" = "1" ]; then
    gui_flag="false"
  fi
  resolved_version="${ref#v}"

  cfg="${XDG_CONFIG_HOME:-$HOME/.config}/chatcap"
  mkdir -p "$cfg"
  cat >"$cfg/install.json" <<EOF
{
  "schema": 1,
  "method": "uv-tool",
  "channel": "$channel",
  "requested_ref": "$ref",
  "resolved_version": "$resolved_version",
  "gui": $gui_flag,
  "python": "$PYTHON_VERSION",
  "uv_path": "$UV",
  "source": "$SOURCE",
  "installed_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
}
EOF

  if command -v chatcap >/dev/null 2>&1; then
    ok "Installed: $(chatcap --version 2>/dev/null || echo chatcap)"
  else
    warn "chatcap was installed but is not on PATH in this session. Restart your terminal."
  fi

  if [ "$NO_GUI" != "1" ] && [ "$(uname -s)" = "Linux" ] && command -v apt-get >/dev/null 2>&1; then
    printf '  GUI note: if "chatcap --gui" reports missing Qt libraries, run:\n'
    printf '    sudo apt install libgl1 libegl1 libxkbcommon0 libdbus-1-3 libfontconfig1 libglib2.0-0 libxcb-cursor0 libx11-xcb1 libxcb1 libxi6 libxrender1 libxrandr2 libxfixes3\n'
  fi

  printf '\n%sDone! Next steps:%s\n' "$C_GREEN" "$C_RESET"
  printf '  1. Restart your terminal so PATH picks up the new command.\n'
  printf '  2. Run: chatcap --version\n'
  printf '  3. Run: chatcap "https://www.youtube.com/watch?v=VIDEO_ID"\n'
  printf '  4. Desktop GUI: chatcap --gui\n'
  printf '  Maintain: chatcap update | chatcap doctor | chatcap uninstall\n\n'
}

main "$@"
