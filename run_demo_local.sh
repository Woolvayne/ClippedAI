#!/usr/bin/env bash
# Offline smoke test: renders a synthetic 10 s clip with every feature (no API keys needed).
set -euo pipefail
python -m clippedai --brand-name "${BRAND_NAME:-Testkanal}" selftest --out-root output
