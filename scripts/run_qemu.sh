#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
DISK_IMG="${1:-${ROOT_DIR}/pulse-disk.img}"

if [[ ! -f "${DISK_IMG}" ]]; then
    echo "Error: Disk image not found: ${DISK_IMG}" >&2
    echo "Build it first with mkifs, mkqnx6fsimg, and diskimage." >&2
    exit 1
fi

echo "Launching QNX 8.0 (QNX-Pulse) in QEMU..."
echo "  Disk image : ${DISK_IMG}"
echo "  Network    : QEMU user-net (guest 10.0.2.15 -> host 10.0.2.2)"
echo "  Exit QEMU  : Ctrl-A then X"
echo ""

exec qemu-system-x86_64 \
    -machine pc \
    -m 512M \
    -smp 2 \
    -accel tcg \
    -cpu max \
    -drive "file=${DISK_IMG},format=raw,if=ide,snapshot=on" \
    -netdev user,id=net0 \
    -device e1000e,netdev=net0 \
    -nographic \
    -serial mon:stdio
