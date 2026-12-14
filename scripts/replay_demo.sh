#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
CAPTURE_FILE="${1:-${ROOT_DIR}/samples/qnx8_stress_capture.jsonl}"
HOST="${QNX_PULSE_REPLAY_HOST:-127.0.0.1}"
PORT="${QNX_PULSE_REPLAY_PORT:-9876}"
INTERVAL_MS="${QNX_PULSE_REPLAY_INTERVAL_MS:-220}"
LOOP="${QNX_PULSE_REPLAY_LOOP:-0}"

if [[ ! -f "${CAPTURE_FILE}" ]]; then
    echo "Error: Capture file not found: ${CAPTURE_FILE}" >&2
    exit 1
fi

echo "Replaying real QNX 8.0 capture -> udp://${HOST}:${PORT} (${INTERVAL_MS} ms/pkt)"
echo "  File : ${CAPTURE_FILE}"
echo "  Loop : ${LOOP} (set QNX_PULSE_REPLAY_LOOP=1 for continuous replay)"
echo ""

exec python3 - "${CAPTURE_FILE}" "${HOST}" "${PORT}" "${INTERVAL_MS}" "${LOOP}" <<'PYEOF'
import json
import socket
import sys
import time
from pathlib import Path

capture_path = Path(sys.argv[1])
host = sys.argv[2]
port = int(sys.argv[3])
interval_s = max(0.01, int(sys.argv[4]) / 1000.0)
loop = sys.argv[5] == "1"

lines = [ln.strip() for ln in capture_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
if not lines:
    sys.exit("Capture file is empty.")

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
seq = 0
try:
    while True:
        for raw in lines:
            pkt = json.loads(raw)
            seq += 1
            pkt["seq"] = seq
            pkt["timestamp_us"] = int(time.time() * 1_000_000)
            payload = json.dumps(pkt, separators=(",", ":")).encode("utf-8")
            sock.sendto(payload, (host, port))
            if seq == 1 or seq % 10 == 0 or seq == len(lines):
                stress = pkt.get("stress_threads", 0)
                mode = f"STRESS-{stress}" if stress else "BASELINE"
                print(
                    f"[replay seq={seq:>3}] {mode:<8} rtt={pkt.get('ipc_rtt_us', 0):>7.2f} us | "
                    f"threads={pkt.get('thread_count', 0):>2} | {len(payload)} B"
                )
            time.sleep(interval_s)
        if not loop:
            break
except KeyboardInterrupt:
    print(f"\nReplay stopped after {seq} packets.")
finally:
    sock.close()
PYEOF
