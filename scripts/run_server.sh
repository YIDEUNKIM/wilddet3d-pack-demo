#!/usr/bin/env bash
# Start the FastAPI server.
#
# Local dev (no CUDA):   bash scripts/run_server.sh
# CUDA box (real model): BOXERWEB_DETECTOR=wilddet3d bash scripts/run_server.sh

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

export BOXERWEB_DETECTOR="${BOXERWEB_DETECTOR:-stub}"
export BOXERWEB_PORT="${BOXERWEB_PORT:-8765}"

echo "==> Starting server (detector=$BOXERWEB_DETECTOR, port=$BOXERWEB_PORT)"
python server.py
