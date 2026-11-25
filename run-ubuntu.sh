#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "缺少 python3，请先安装：sudo apt install python3 python3-venv python3-pip"
  exit 1
fi

if [[ ! -d .venv ]]; then
  python3 -m venv .venv
fi
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

MVS_CANDIDATES=(
  "/opt/MVS/lib/64/libMvCameraControl.so"
  "/opt/MVS/lib/aarch64/libMvCameraControl.so"
  "/opt/MVS/lib/armhf/libMvCameraControl.so"
)

for library in "${MVS_CANDIDATES[@]}"; do
  if [[ -f "$library" ]]; then
    export HIK_CAMERA_SDK_MVS_LIBRARY="$library"
    export LD_LIBRARY_PATH="$(dirname "$library"):${LD_LIBRARY_PATH:-}"
    break
  fi
done

if [[ -z "${HIK_CAMERA_SDK_MVS_LIBRARY:-}" ]]; then
  echo "警告：未找到 Linux 版海康 MVS Runtime，请先安装与CPU架构匹配的MVS SDK。"
fi

exec python -m backend.main
