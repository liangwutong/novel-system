# Run from the repository root. All tools, managed runtimes and caches stay here.
export UV_CACHE_DIR="$PWD/.local/cache/uv"
export UV_PYTHON_INSTALL_DIR="$PWD/.local/python"
export UV_PYTHON_BIN_DIR="$PWD/.local/bin"
export UV_PROJECT_ENVIRONMENT="$PWD/.venv"
export UV_PYTHON_PREFERENCE=only-managed
export UV_NO_CONFIG=1
export UV_DEFAULT_INDEX=https://pypi.org/simple
export UV_NO_PROGRESS=1
export UV_LINK_MODE=copy
export UV_SYSTEM_CERTS=true
export TMPDIR="$PWD/.local/tmp"
export PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
export PATH="$PWD/.local/bin:$PATH"
unset VIRTUAL_ENV PYTHONPATH PYTHONHOME UV_PYTHON UV_INDEX UV_INDEX_URL UV_EXTRA_INDEX_URL
mkdir -p "$TMPDIR" "$UV_PYTHON_BIN_DIR" "$UV_CACHE_DIR" "$UV_PYTHON_INSTALL_DIR"
