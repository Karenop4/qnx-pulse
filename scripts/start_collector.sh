#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
COLLECTOR_DIR="${ROOT_DIR}/host-collector"
VENV_DIR="${COLLECTOR_DIR}/.venv"

HOST="${QNX_PULSE_HTTP_HOST:-0.0.0.0}"
PORT="${QNX_PULSE_HTTP_PORT:-8000}"

if [[ ! -x "${VENV_DIR}/bin/uvicorn" ]]; then
    echo "Creating Python virtual environment and installing dependencies..."
    if command -v uv >/dev/null 2>&1; then
        uv venv "${VENV_DIR}"
        uv pip install --python "${VENV_DIR}/bin/python" -r "${COLLECTOR_DIR}/requirements.txt"
    else
        python3 -m venv "${VENV_DIR}"
        "${VENV_DIR}/bin/pip" install -r "${COLLECTOR_DIR}/requirements.txt"
    fi
fi

echo "Starting QNX-Pulse Collector + Dashboard..."
echo "  Dashboard : http://localhost:${PORT}/"
echo "  Health    : http://localhost:${PORT}/health"
echo "  UDP Bind  : ${QNX_PULSE_UDP_HOST:-0.0.0.0}:${QNX_PULSE_UDP_PORT:-9876}"
echo ""

exec "${VENV_DIR}/bin/uvicorn" main:app \
    --app-dir "${COLLECTOR_DIR}" \
    --host "${HOST}" \
    --port "${PORT}"
