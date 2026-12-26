#!/usr/bin/env bash
set -euo pipefail
repo=https://github.com/Libidooo/yunchuang-ocr
root="${YUNCHUANG_HOME:-$HOME/yunchuang-ocr}"
if [[ ! -e "$root" ]]; then
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  curl -fSL --retry 3 "$repo/archive/refs/heads/main.tar.gz" -o "$tmp/app.tar.gz"
  tar -xzf "$tmp/app.tar.gz" -C "$tmp"
  mv "$tmp/yunchuang-ocr-main" "$root"
fi
cd "$root"
[[ -f setup_local.py && -f manifest.json ]] || { echo "已有同名目录，请先检查 $root" >&2; exit 1; }
if [[ ! -x .tools/uv ]]; then
  mkdir -p .tools
  curl -fsSL --retry 3 https://astral.sh/uv/install.sh -o .tools/get-uv.sh
  UV_UNMANAGED_INSTALL="$PWD/.tools" sh .tools/get-uv.sh
fi
if [[ ! -x .venv/bin/python ]]; then .tools/uv venv --python 3.12 .venv; fi
exec .venv/bin/python setup_local.py
