#!/bin/bash
cd "$(dirname "$0")" || exit 1
set -e
if [ ! -x .venv/bin/python ]; then
  for p in python3.14 python3.13 python3.12 python3.11; do
    if command -v "$p" >/dev/null; then "$p" -m venv .venv; break; fi
  done
fi
if [ ! -x .venv/bin/python ]; then echo '请先安装 Python 3.14，再重新启动。'; read -r; exit 1; fi
if [ ! -e .venv/installed ] || ! .venv/bin/python -c "import fontTools.subset" 2>/dev/null; then
  .venv/bin/python -m pip install --timeout 120 --index-url "${GUJI_INDEX:-https://pypi.tuna.tsinghua.edu.cn/simple}" -r requirements.txt
  touch .venv/installed
fi
exec .venv/bin/python launch.py
