#!/usr/bin/env bash
# 一键准备 koukao-fullstack 运行环境（云端 Linux，无桌面）
#
#   bash setup_env.sh            # 默认装到 ~/.cache/koukao
#   KAOKAO_HOME=/data/koukao bash setup_env.sh
#
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${KAOKAO_HOME:-$HOME/.cache/koukao}"
VENV="$ROOT/venv"
MODEL_DIR="$ROOT/models/large-v3-turbo"
MODEL_REPO="${MODEL_REPO:-Systran/faster-whisper-large-v3-turbo}"

echo "== 安装目录: $ROOT"
mkdir -p "$ROOT/models"

# ---------- 1. 系统依赖 ----------
need=()
command -v Xvfb   >/dev/null 2>&1 || need+=(xvfb)
command -v ffmpeg >/dev/null 2>&1 || need+=(ffmpeg)
if [ ${#need[@]} -gt 0 ]; then
  echo "== 安装系统包: ${need[*]}"
  if command -v apt-get >/dev/null 2>&1; then
    SUDO=""
    [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1 && SUDO="sudo"
    $SUDO apt-get update -qq && $SUDO apt-get install -y -qq "${need[@]}" x11-utils
  else
    echo "!! 请手动安装: ${need[*]}（需要 Xvfb 跑有头浏览器，ffmpeg 抽音频）"
  fi
fi

# ---------- 2. 证书（云端中间人代理必设）----------
# 不设这三个变量，pip 会报 SSLCertVerificationError，看起来像断网
export SSL_CERT_FILE="${SSL_CERT_FILE:-/etc/ssl/certs/ca-certificates.crt}"
export REQUESTS_CA_BUNDLE="$SSL_CERT_FILE"
export PIP_CERT="$SSL_CERT_FILE"
echo "== 证书: $SSL_CERT_FILE"

# ---------- 3. Python 环境 ----------
if [ ! -d "$VENV" ]; then
  echo "== 创建 venv"
  python3 -m venv "$VENV"
fi
PY="$VENV/bin/python"
"$PY" -m pip install -q --upgrade pip
echo "== 安装 playwright / faster-whisper"
"$PY" -m pip install -q playwright faster-whisper

echo "== 安装 Chromium（Playwright 自带版本，供有头模式使用）"
"$PY" -m playwright install chromium
# 有头模式还需要系统库（libnss3 等）
"$PY" -m playwright install-deps chromium >/dev/null 2>&1 || \
  echo "!! install-deps 失败，若启动报缺库，请手动 apt-get install libnss3 libatk-bridge2.0-0 libgbm1"

# ---------- 4. 模型 ----------
if [ ! -f "$MODEL_DIR/model.bin" ]; then
  echo "== 下载模型 $MODEL_REPO → $MODEL_DIR（约 1.6 GB）"
  # 国内网络可加：export HF_ENDPOINT=https://hf-mirror.com
  "$PY" - "$MODEL_REPO" "$MODEL_DIR" <<'PY'
import os, sys
from huggingface_hub import snapshot_download
repo, dest = sys.argv[1], sys.argv[2]
os.makedirs(dest, exist_ok=True)
snapshot_download(repo_id=repo, local_dir=dest,
                  allow_patterns=["*.bin", "*.json", "*.txt", "*.model"])
print("模型就绪：", dest)
PY
else
  echo "== 模型已存在: $MODEL_DIR"
fi

# ---------- 5. 自检 ----------
echo
echo "== 自检"
"$PY" "$HERE/preflight.py" --model "$MODEL_DIR" || true

cat <<EOF

完成。后续运行请先带上环境变量：

  export KAOKAO_MODEL=$MODEL_DIR
  export KAOKAO_PY=$PY

  $PY scripts/koukao_fetch.py --user YOUR_ACCOUNT --password 'YOUR_PASSWORD' --outdir work --limit 1
  $PY scripts/asr_pipeline.py --manifest work/package/manifest.json --outdir work/asr \\
       --prompt-videos --model $MODEL_DIR

注意：fetch 必须有 X server，脚本会自动拉起 Xvfb；不要改成 headless。
EOF
