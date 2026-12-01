#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
if [[ ! -d desktop ]]; then cd ../..; fi
umask 077

if [[ "$(id -u)" == 0 ]]; then
  echo "Run setup as the normal Ubuntu desktop user." >&2
  exit 1
fi

command -v npm >/dev/null
command -v secret-tool >/dev/null
python3 -c 'import sys; assert sys.version_info >= (3, 11)'
node -e 'const [major,minor]=process.versions.node.split(".").map(Number); if(major<22||major===22&&minor<12)process.exit(1)'

python3 -m venv .venv
(cd desktop && npm ci --no-fund)
if [[ "${1:-}" == "--with-images" ]]; then
  .venv/bin/python -m pip install --only-binary=:all: -r requirements-images.txt
fi
.venv/bin/python -B -c 'from localbot.signal_presentation import display_zone; assert display_zone("Africa/Casablanca")'
