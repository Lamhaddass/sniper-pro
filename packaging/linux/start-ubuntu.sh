#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -d desktop ]]; then cd ../..; fi
umask 077

if [[ "$(id -u)" == 0 ]]; then
  echo "Run SNIPER PRO as the normal desktop user." >&2
  exit 1
fi
if [[ -z "${DISPLAY:-}${WAYLAND_DISPLAY:-}" || -z "${DBUS_SESSION_BUS_ADDRESS:-}" ]]; then
  echo "Start SNIPER PRO inside the graphical desktop session with the user keyring available." >&2
  exit 1
fi
if [[ ! -x .venv/bin/python || ! -x desktop/node_modules/electron/dist/electron ]]; then
  echo "Run the Ubuntu setup first." >&2
  exit 1
fi

exec .venv/bin/python -B -m localbot --desktop --no-browser
