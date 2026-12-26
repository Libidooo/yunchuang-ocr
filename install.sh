#!/usr/bin/env bash
set -euo pipefail
repo=https://github.com/Libidooo/yunchuang-ocr
root="${YUNCHUANG_HOME:-$HOME/yunchuang-ocr}"
mkdir -p "$root"
cd "$root"
echo "[1/5] 芸窗 · 安装目录 $PWD"
if [[ ! -f setup_local.py || ! -f manifest.json ]]; then
  if [[ -n "$(find . -mindepth 1 -maxdepth 1 ! -name .DS_Store ! -name .yc-install -print -quit)" ]]; then
    echo '请在空文件夹或上次安装的目录中执行。' >&2; exit 1
  fi
  mkdir -p .yc-install
  echo '下载 GitHub main 源码与字库（约 32 MB）'
  curl -fSL --retry 3 "$repo/archive/refs/heads/main.tar.gz" -o .yc-install/app.tar.gz
  tar -xzf .yc-install/app.tar.gz -C .yc-install
  cp -R .yc-install/yunchuang-ocr-main/. .
  rm -rf .yc-install
fi
export UV_PYTHON_INSTALL_DIR="$PWD/.tools/python" UV_CACHE_DIR="$PWD/.tools/cache" PIP_CACHE_DIR="$PWD/.tools/pip"
echo '[2/5] 准备 uv 和 Python 3.12'
if [[ ! -x .tools/uv ]]; then
  mkdir -p .tools
  curl -fsSL --retry 3 https://astral.sh/uv/install.sh -o .tools/get-uv.sh
  UV_UNMANAGED_INSTALL="$PWD/.tools" sh .tools/get-uv.sh
fi
if [[ ! -x .venv/bin/python ]]; then .tools/uv venv --python 3.12 .venv; fi
exec .venv/bin/python setup_local.py
