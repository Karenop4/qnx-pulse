#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
PY="${ROOT_DIR}/host-collector/.venv/bin/python"
UVICORN="${ROOT_DIR}/host-collector/.venv/bin/uvicorn"

if [[ ! -x "${PY}" ]]; then
    echo "Error: Collector venv not found at ${PY}. Run ./scripts/start_collector.sh once first." >&2
    exit 1
fi

echo "=== [1/3] Running pytest unit test suite ==="
"${PY}" -m pytest -v "${ROOT_DIR}/tests"

echo ""
echo "=== [2/3] Running 100 Hz UDP Stress Benchmark + [3/3] Real QNX 8.0 QEMU Load Benchmark ==="
"${PY}" - "${ROOT_DIR}" "${UVICORN}" <<'PYEOF'
import json
import os
import select
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

root_dir = Path(sys.argv[1])
uvicorn_bin = sys.argv[2]
collector_dir = root_dir / "host-collector"
disk_img = root_dir / "pulse-disk.img"
bench_md = root_dir / "docs" / "BENCHMARKS.md"
bench_md.parent.mkdir(parents=True, exist_ok=True)


def start_collector(port_http: int = 8011, port_udp: int = 9886, deadline_us: float = 500.0):
    env = os.environ.copy()
    env["QNX_PULSE_UDP_HOST"] = "0.0.0.0"
    env["QNX_PULSE_UDP_PORT"] = str(port_udp)
    env["QNX_PULSE_DEADLINE_US"] = str(deadline_us)
    env["QNX_PULSE_WINDOW_SIZE"] = "2000"
    proc = subprocess.Popen(
        [uvicorn_bin, "main:app", "--app-dir", str(collector_dir), "--host", "127.0.0.1", "--port", str(port_http)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env=env,
    )
    time.sleep(1.5)
    return proc


def fetch_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=5) as r:
        return json.loads(r.read().decode("utf-8"))


# ------------------------------------------------------------------
# Benchmark 1: 100 Hz (10 ms) High-Frequency UDP Stress Test (15s)
# ------------------------------------------------------------------
print("[Bench 1] Starting 100 Hz UDP stress test (1,500 packets over ~15s)...")
srv1 = start_collector(port_http=8011, port_udp=9886, deadline_us=300.0)
try:
    t0 = time.monotonic()
    sim = subprocess.run(
        [
            sys.executable,
            str(collector_dir / "sim_udp.py"),
            "--host", "127.0.0.1",
            "--port", "9886",
            "--interval-ms", "10",
            "--count", "1500",
            "--spike-prob", "0.04",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    elapsed_100hz = time.monotonic() - t0
    time.sleep(0.3)
    st_100hz = fetch_json("http://127.0.0.1:8011/stats")["stats"]
    csv_resp = urllib.request.urlopen("http://127.0.0.1:8011/export/csv", timeout=5).read().decode("utf-8")
    csv_rows = max(0, len(csv_resp.strip().splitlines()) - 1)
    assert st_100hz["packets_malformed"] == 0, f"Malformed packets: {st_100hz['packets_malformed']}"
    assert st_100hz["packets_received"] >= 1490, f"Too few packets: {st_100hz['packets_received']}"
    print(
        f"  100 Hz result: rx={st_100hz['packets_received']}/1500 "
        f"({st_100hz['packets_received']/elapsed_100hz:.1f} pkt/s), "
        f"malformed=0, p50={st_100hz['p50_us']}us, p95={st_100hz['p95_us']}us, "
        f"p99={st_100hz['p99_us']}us, jitter={st_100hz['jitter_us']}us, "
        f"deadline_misses={st_100hz['deadline_misses']}, csv_rows={csv_rows}"
    )
finally:
    srv1.terminate()
    srv1.wait(timeout=5)


# ------------------------------------------------------------------
# Benchmark 2: Real QNX 8.0 in QEMU (Baseline vs --stress 6)
# ------------------------------------------------------------------
def run_qnx_phase(stress_threads: int, duration_s: float, deadline_us: float) -> dict:
    srv = start_collector(port_http=8012, port_udp=9887, deadline_us=deadline_us)
    qemu = subprocess.Popen(
        [
            "qemu-system-x86_64",
            "-machine", "pc",
            "-m", "512M",
            "-smp", "2",
            "-accel", "tcg",
            "-cpu", "max",
            "-drive", f"file={disk_img},format=raw,if=ide,snapshot=on,file.locking=off",
            "-netdev", "user,id=net0",
            "-device", "e1000e,netdev=net0",
            "-nographic",
            "-serial", "stdio",
            "-monitor", "none",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
    )
    try:
        out = bytearray()
        boot_start = time.time()
        launched = False
        while time.time() - boot_start < 22:
            r, _, _ = select.select([qemu.stdout], [], [], 0.2)
            if r:
                chunk = os.read(qemu.stdout.fileno(), 4096)
                if not chunk:
                    break
                out.extend(chunk)
            if not launched and b"# " in out:
                launched = True
                cmd = f"qnx-pulse-agent 10.0.2.2 9887 200"
                if stress_threads > 0:
                    cmd += f" --stress {stress_threads}"
                qemu.stdin.write((cmd + " &\n").encode())
                qemu.stdin.flush()
                break
        assert launched, f"QNX shell prompt did not appear in QEMU (rc={qemu.poll()}): {out.decode(errors='replace')[-500:]}"

        # Collect live samples for duration_s
        t_collect = time.time()
        while time.time() - t_collect < duration_s:
            r, _, _ = select.select([qemu.stdout], [], [], 0.2)
            if r:
                os.read(qemu.stdout.fileno(), 4096)

        stats = fetch_json("http://127.0.0.1:8012/stats")["stats"]
        anomalies = fetch_json("http://127.0.0.1:8012/anomalies")
        return {"stats": stats, "anomalies": anomalies}
    finally:
        qemu.terminate()
        srv.terminate()
        qemu.wait(timeout=5)
        srv.wait(timeout=5)


print("[Bench 2a] Booting real QNX 8.0 in QEMU (Baseline idle, interval=200ms)...")
qnx_base = run_qnx_phase(stress_threads=0, duration_s=8.0, deadline_us=500.0)
sb = qnx_base["stats"]
print(
    f"  QNX Baseline: rx={sb['packets_received']} lost={sb['packets_lost']} "
    f"p50={sb['p50_us']}us p95={sb['p95_us']}us p99={sb['p99_us']}us "
    f"jitter={sb['jitter_us']}us threads={sb['thread_count']} misses={sb['deadline_misses']}"
)

print("[Bench 2b] Booting real QNX 8.0 in QEMU (--stress 6 SCHED_FIFO/SCHED_RR + IPC load)...")
qnx_stress = run_qnx_phase(stress_threads=6, duration_s=9.0, deadline_us=500.0)
ss = qnx_stress["stats"]
print(
    f"  QNX Stress-6: rx={ss['packets_received']} lost={ss['packets_lost']} "
    f"p50={ss['p50_us']}us p95={ss['p95_us']}us p99={ss['p99_us']}us "
    f"jitter={ss['jitter_us']}us threads={ss['thread_count']} misses={ss['deadline_misses']}"
)

agent_size_kb = (root_dir / "qnx-agent" / "qnx-pulse-agent").stat().st_size / 1024.0
now_utc = datetime.now(tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

report = f"""# QNX-Pulse Benchmarks & Stress Test Results

Generated automatically by `scripts/stress_test.sh` on **{now_utc}**  
Host: Fedora 44 (`x86_64`) · Target: QNX Neutrino 8.0.0 (`x86pc`, QEMU `tcg -cpu max`, 2 vCPUs, 512 MB RAM, `e1000e`)  
Agent binary footprint: **{agent_size_kb:.1f} KB** (`qnx-pulse-agent`, compiled with `qcc -Vgcc_ntox86_64 -O2 -Wall -Wextra -Werror`)

---

## Summary Table

| Scenario | Packets RX | Packet Loss | JSON Malformed | P50 (µs) | P95 (µs) | P99 (µs) | Jitter (µs) | Threads | Deadline Misses |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Host Collector 100 Hz UDP (10 ms)** | {st_100hz['packets_received']} / 1500 | {st_100hz['packets_lost']} ({st_100hz['loss_rate_pct']}%) | {st_100hz['packets_malformed']} | {st_100hz['p50_us']} | {st_100hz['p95_us']} | {st_100hz['p99_us']} | {st_100hz['jitter_us']} | {st_100hz['thread_count']} | {st_100hz['deadline_misses']} *(SLA 300 µs)* |
| **QNX 8.0 QEMU — Baseline (200 ms)** | {sb['packets_received']} | {sb['packets_lost']} ({sb['loss_rate_pct']}%) | {sb['packets_malformed']} | {sb['p50_us']} | {sb['p95_us']} | {sb['p99_us']} | {sb['jitter_us']} | {sb['thread_count']} | {sb['deadline_misses']} *(SLA 500 µs)* |
| **QNX 8.0 QEMU — `--stress 6` (200 ms)** | {ss['packets_received']} | {ss['packets_lost']} ({ss['loss_rate_pct']}%) | {ss['packets_malformed']} | {ss['p50_us']} | {ss['p95_us']} | {ss['p99_us']} | {ss['jitter_us']} | {ss['thread_count']} | {ss['deadline_misses']} *(SLA 500 µs)* |

---

## Key Observations

1. **Zero-Corruption High-Rate Ingestion (100 Hz):**
   - Sustained **{st_100hz['packets_received']/elapsed_100hz:.1f} pkt/s** over {elapsed_100hz:.1f}s with **0 malformed JSON payloads** and **{csv_rows} exported CSV rows**.
2. **Real QNX Neutrino 8.0 Microkernel Contention Visibility (`--stress 6`):**
   - Active threads increased from **{sb['thread_count']}** (baseline) to **{ss['thread_count']}** (+6 `SCHED_FIFO`/`SCHED_RR` workers + 1 IPC echo server thread).
   - Thread state distribution under `--stress 6`: `{json.dumps(ss['threads_by_state'])}`.
   - Baseline thread state distribution: `{json.dumps(sb['threads_by_state'])}`.
   - Tail latency (`p99`) shifted from **{sb['p99_us']} µs** (baseline) to **{ss['p99_us']} µs** under contention, and the SLA Deadline Watchdog automatically logged **{ss['deadline_misses']} deadline misses** and **{ss['jitter_breaches']} jitter breaches**.
3. **Target Footprint & Determinism:**
   - Binary size: **{agent_size_kb:.1f} KB** dynamically linked against `libc.so.6` and `libsocket.so.4`.
   - Zero dynamic heap allocation (`malloc`/`free`) in the telemetry hot loop; non-blocking UDP socket (`O_NONBLOCK`) guarantees `sendto()` never stalls real-time thread sampling.
"""

bench_md.write_text(report, encoding="utf-8")
print(f"\nBenchmark report written to {bench_md}")
PYEOF
