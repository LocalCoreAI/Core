#!/usr/bin/env bash
# Builds Core from source on macOS or Linux and starts it. Early and little tested. See docs/BUILD.md.
set -euo pipefail
cd "$(dirname "$0")/.."
command -v cargo >/dev/null || { echo "Install Rust first: https://rustup.rs"; exit 1; }
python=${PYTHON:-python3}
"$python" -c 'import sys; sys.exit(sys.version_info < (3, 14))' || { echo "Core needs Python 3.14 or newer. Set PYTHON to its path."; exit 1; }
[ -x .venv/bin/python ] || "$python" -m venv .venv
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt
cargo build --release --locked
exec .venv/bin/python runtime.py
