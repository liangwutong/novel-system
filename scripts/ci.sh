#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
. scripts/env.sh
export UV_OFFLINE=1
uv lock --check
uv run --frozen novel --help
uv run --frozen novel doctor
uv run --frozen python -m ops.prompts check
uv run --frozen python -m ops.tasks.offline "$@"
uv run --frozen ruff check .
uv run --frozen ruff format --check .
