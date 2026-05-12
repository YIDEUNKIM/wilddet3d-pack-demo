#!/usr/bin/env bash
# Download the WildDet3D checkpoint from HuggingFace.
# Requires `huggingface-cli` (installed by [gpu] extras).

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CKPT_DIR="${WILDDET3D_CKPT_DIR:-$REPO_ROOT/ckpts/wilddet3d}"

mkdir -p "$CKPT_DIR"
echo "==> Downloading WildDet3D checkpoint to $CKPT_DIR"

huggingface-cli download \
  allenai/WildDet3D \
  wilddet3d_alldata_all_prompt_v1.0.pt \
  --local-dir "$CKPT_DIR"

echo "==> Done. Set:"
echo "    export WILDDET3D_CKPT=$CKPT_DIR/wilddet3d_alldata_all_prompt_v1.0.pt"
