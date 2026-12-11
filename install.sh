#!/bin/sh
# Installs Job Autopilot: sets up uv (a small tool installer), installs the newest release,
# and opens the app. Nothing needs admin rights. Read it before you run it; it is short.
set -eu

fail() { echo "Install stopped: $1" >&2; exit 1; }

# 1. uv, only if you do not already have it.
if ! command -v uv >/dev/null 2>&1; then
  echo "Setting up uv (the installer for Python tools)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh || fail "could not download uv. Check your internet connection and try again."
  PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:$PATH"
  command -v uv >/dev/null 2>&1 || fail "uv was installed but could not be found. Close this window, open a new one and try again."
fi

# 2. The newest release (or the file named in JOBAUTOPILOT_WHEEL).
wheel="${JOBAUTOPILOT_WHEEL:-}"
if [ -z "$wheel" ]; then
  echo "Looking for the newest version..."
  repo=https://github.com/ed-da-goat/job-autopilot
  api="${JOBAUTOPILOT_API:-https://api.github.com/repos/ed-da-goat/job-autopilot/releases/latest}"
  wheel=$(curl -fsS "$api" 2>/dev/null \
    | grep -o '"browser_download_url": *"[^"]*\.whl"' | head -n 1 | cut -d '"' -f 4) || wheel=""
  if [ -z "$wheel" ]; then
    # GitHub limits how often one network may ask the question above, and a dorm or campus
    # shares one. The releases page forwards to the newest version without that limit.
    tag=$(curl -fsS -o /dev/null -w '%{redirect_url}' "$repo/releases/latest" \
      | sed -n 's#.*/releases/tag/v\([0-9][0-9.]*\)$#\1#p') || tag=""
    if [ -n "$tag" ]; then
      wheel="$repo/releases/download/v$tag/job_hunt-$tag-py3-none-any.whl"
    fi
  fi
  [ -n "$wheel" ] || fail "could not find a release to download. Check your internet connection and try again."
fi

# 3. Install it and put the jobhunt command on your PATH.
echo "Installing Job Autopilot..."
uv tool install -q --force --python 3.12 "$wheel" || fail "the install did not finish. Run this line again; if it keeps failing, ask the person who sent it."
uv tool update-shell >/dev/null 2>&1 || true
PATH="$(uv tool dir --bin):$PATH"

# 4. Chrome is needed later for applying.
if [ ! -f "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" ] && ! command -v google-chrome >/dev/null 2>&1 \
   && ! command -v google-chrome-stable >/dev/null 2>&1; then
  echo "Google Chrome was not found. Install it from google.com/chrome before you apply to jobs."
fi

# 5. Open the app.
if [ "${JOBAUTOPILOT_NO_START:-}" = "1" ]; then
  echo "Installed. Open a new terminal and type: jobhunt ui"
else
  echo "Installed. Opening Job Autopilot (next time, type: jobhunt ui)..."
  exec jobhunt ui
fi
