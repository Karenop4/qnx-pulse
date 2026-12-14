#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
QNX_SDP="${QNX_SDP_DIR:-${HOME}/qnx800}"

if [[ ! -f "${QNX_SDP}/qnxsdp-env.sh" ]]; then
    echo "Error: QNX SDP environment script not found at ${QNX_SDP}/qnxsdp-env.sh" >&2
    exit 1
fi

# shellcheck disable=SC1090
source "${QNX_SDP}/qnxsdp-env.sh"

echo "[1/3] Compiling qnx-pulse-agent (x86_64)..."
make -C "${ROOT_DIR}/qnx-agent" clean all

echo "[2/3] Building QNX IFS (pulse-qemu.ifs)..."
cd "${ROOT_DIR}"
mkifs pulse-qemu.build pulse-qemu.ifs

echo "[3/3] Packaging bootable QNX6 disk image (pulse-disk.img)..."
mkqnx6fsimg pulse_part.build pulse_part.img
diskimage -o pulse-disk.img -c pulse_disk.cfg -b "${QNX_TARGET}/x86_64/boot/sys/ipl-diskpc1" -s 131072
rm -f pulse_part.img

ls -lh "${ROOT_DIR}/qnx-agent/qnx-pulse-agent" "${ROOT_DIR}/pulse-qemu.ifs" "${ROOT_DIR}/pulse-disk.img"
echo "Build complete."
