#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. scripts/env.sh
python3 scripts/install-uv.py
uv --version
uv python install --no-bin "$(cat .python-version)"
uv sync --frozen
