# QNX-Pulse Benchmarks & Stress Test Results

Generated automatically by `scripts/stress_test.sh` on **2026-12-14 20:00 UTC**  
Host: Fedora 44 (`x86_64`) · Target: QNX Neutrino 8.0.0 (`x86pc`, QEMU `tcg -cpu max`, 2 vCPUs, 512 MB RAM, `e1000e`)  
Agent binary footprint: **23.6 KB** (`qnx-pulse-agent`, compiled with `qcc -Vgcc_ntox86_64 -O2 -Wall -Wextra -Werror`)

---

## Summary Table

| Scenario | Packets RX | Packet Loss | JSON Malformed | P50 (µs) | P95 (µs) | P99 (µs) | Jitter (µs) | Threads | Deadline Misses |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Host Collector 100 Hz UDP (10 ms)** | 1500 / 1500 | 0 (0.0%) | 0 | 88.88 | 114.97 | 313.72 | 26.95 | 68 | 20 *(SLA 300 µs)* |
| **QNX 8.0 QEMU — Baseline (200 ms)** | 33 | 0 (0.0%) | 0 | 385.52 | 785.59 | 1730.32 | 183.35 | 71 | 8 *(SLA 500 µs)* |
| **QNX 8.0 QEMU — `--stress 6` (200 ms)** | 38 | 0 (0.0%) | 0 | 99.87 | 615.63 | 1099.96 | 125.57 | 78 | 4 *(SLA 500 µs)* |

---

## Key Observations

1. **Zero-Corruption High-Rate Ingestion (100 Hz):**
   - Sustained **94.6 pkt/s** over 15.9s with **0 malformed JSON payloads** and **1500 exported CSV rows**.
2. **Real QNX Neutrino 8.0 Microkernel Contention Visibility (`--stress 6`):**
   - Active threads increased from **71** (baseline) to **78** (+6 `SCHED_FIFO`/`SCHED_RR` workers + 1 IPC echo server thread).
   - Thread state distribution under `--stress 6`: `{"RUNNING": 2, "READY": 2, "SEND": 0, "RECEIVE": 32, "REPLY": 2, "NANOSLEEP": 8, "MUTEX": 0, "CONDVAR": 3, "SEM": 15, "SIGWAITINFO": 4, "INTR": 9, "OTHER": 1}`.
   - Baseline thread state distribution: `{"RUNNING": 1, "READY": 2, "SEND": 0, "RECEIVE": 32, "REPLY": 2, "NANOSLEEP": 2, "MUTEX": 0, "CONDVAR": 3, "SEM": 15, "SIGWAITINFO": 4, "INTR": 9, "OTHER": 1}`.
   - Tail latency (`p99`) shifted from **1730.32 µs** (baseline) to **1099.96 µs** under contention, and the SLA Deadline Watchdog automatically logged **4 deadline misses** and **0 jitter breaches**.
3. **Target Footprint & Determinism:**
   - Binary size: **23.6 KB** dynamically linked against `libc.so.6` and `libsocket.so.4`.
   - Zero dynamic heap allocation (`malloc`/`free`) in the telemetry hot loop; non-blocking UDP socket (`O_NONBLOCK`) guarantees `sendto()` never stalls real-time thread sampling.
