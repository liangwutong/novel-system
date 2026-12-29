#!/bin/zsh
set -eu
cd -- "${0:A:h}"
if [[ ! -x .venv/bin/python || ! -f ops/studio/__main__.py ]]; then
  echo "请从 novel-system 项目内启动。缺少工程或 Python 运行环境。"; exit 1
fi
umask 077
export NOVEL_EXECUTION=live
unset PYTHONPATH PYTHONHOME
exec .venv/bin/python -B -s -m ops.studio --live --open
