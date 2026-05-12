#!/usr/bin/env bash
# Set up the CUDA box for running the WildDet3D detector.
# Run on a Linux machine with CUDA 12.1 and a recent NVIDIA driver.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

if [[ ! -d third_party/WildDet3D ]]; then
  echo "==> WildDet3D submodule missing — initializing..."
  git submodule update --init --recursive
fi

# Conda env (Python 3.11) — WildDet3D pins this version.
ENV_NAME="${ENV_NAME:-wd3d}"
if ! conda env list | grep -q "^${ENV_NAME} "; then
  conda create -y -n "$ENV_NAME" python=3.11
fi

# shellcheck disable=SC1091
source "$(conda info --base)/etc/profile.d/conda.sh"
conda activate "$ENV_NAME"

# Core demo deps + GPU extras (torch 2.5.1 etc.)
pip install -e ".[gpu]"

# WildDet3D + vis4d. vis4d's CUDA ops build needs nvcc on PATH.
pushd third_party/WildDet3D
pip install -r requirements.txt
pip install -e .
popd

echo
echo "==> Setup complete. Activate with: conda activate $ENV_NAME"
echo "    Then: bash scripts/download_ckpt.sh"
echo "    Then: BOXERWEB_DETECTOR=wilddet3d bash scripts/run_server.sh"
