# QNX-Pulse

![QNX Neutrino 8.0](https://img.shields.io/badge/QNX%20Neutrino-8.0%20x86__64-0078D4?style=flat-square)
![C11 Zero-Alloc](https://img.shields.io/badge/C%20Agent-23.6%20KB%20Zero--Alloc-22c55e?style=flat-square)
![FastAPI](https://img.shields.io/badge/Collector-FastAPI%20%2B%20WebSocket-009688?style=flat-square)
![Pytest](https://img.shields.io/badge/Tests-pytest%20100%25-38bdf8?style=flat-square)
![Hackathon](https://img.shields.io/badge/QNX%20Global%20Hackathon-Developer%20Tooling-f59e0b?style=flat-square)
![License: MIT](https://img.shields.io/badge/License-MIT-a78bfa?style=flat-square)

**Real-Time QNX Neutrino 8.0 IPC Latency, Thread-State Telemetry & SLA Deadline Watchdog**  
Built for the **QNX Global Hackathon** (*Developer Tooling & Host Tools*).

QNX-Pulse pairs a **23.6 KB, zero-allocation native C telemetry agent** running inside **QNX Neutrino 8.0 (`x86_64`)** with a layered **FastAPI async UDP collector**, an **RTOS SLA/Deadline Watchdog**, **CSV/JSONL post-mortem exporter**, an **htop-style CLI monitor (`cli_top.py`)**, and a zero-dependency **real-time WebSocket dashboard**.

<!-- Save your live screenshot at docs/assets/dashboard-live.png -->
![QNX-Pulse Real-Time Dashboard](docs/assets/dashboard-live.png)

---

## Architecture

![QNX-Pulse Architecture](docs/assets/architecture.png)

<details>
<summary>View ASCII Architecture Diagram</summary>

```
+---------------------------------------------------+     Non-blocking UDP JSON (:9876)     +-----------------------------------------------+
|         QNX Neutrino 8.0 (QEMU x86_64)            |  ==================================>  |        Host Collector (FastAPI / Python)      |
|                                                   |       10.0.2.15 -> 10.0.2.2:9876      |                                               |
|  qnx-pulse-agent (Modular C, -Wall -Wextra -Werror)                                       |  models.py        (Pydantic v2 telemetry)     |
|  - ipc_probe.c      : Local MsgSend/Reply RTT +   |                                       |  stats_engine.py  (Sliding window p50/p95/p99,|
|                       --stress N (SCHED_FIFO/RR)  |                                       |                    jitter, seq loss, SLA      |
|  - proc_collector.c : /proc devctl (DCMD_PROC_*)  |                                       |                    Deadline Watchdog, CSV/    |
|  - udp_transport.c  : O_NONBLOCK UDP + stack JSON |                                       |                    JSONL session exporter)    |
|  - main.c           : Zero-alloc loop + sigaction |                                       |  main.py          (Async UDP + REST + WS Hub) |
+---------------------------------------------------+                                       +-----------------------+-----------------------+
                                                                                                                    | WebSocket /ws (+ /latest fallback)
                                                                                                                    v
                                                                                            +-----------------------------------------------+
                                                                                            |       Real-Time Dashboard (localhost:8000)    |
                                                                                            |  - Live KPIs (RTT, P50, P99, Jitter)          |
                                                                                            |  - SLA/Deadline Watchdog controls & alerts    |
                                                                                            |  - Canvas latency oscilloscope + SLA line     |
                                                                                            |  - Thread states, processes & CSV/JSONL export|
                                                                                            +-----------------------------------------------+
```

</details>

---

## 3-Step Demo (Under 2 Minutes)

### 1. Start the Host Collector & Dashboard (Terminal 1)
```bash
cd ~/qnx-pulse
./scripts/start_collector.sh
```
Open **http://localhost:8000/** in your browser.

### 2. Boot QNX Neutrino 8.0 in QEMU (Terminal 2)
```bash
cd ~/qnx-pulse
./scripts/run_qemu.sh
```
Wait ~6 seconds for the `#` `ksh` prompt (`em0` auto-configures `10.0.2.15/24` → host `10.0.2.2`).

### 3. Stream Real QNX Telemetry & Trigger Live Contention (inside QNX `#`)
```sh
uname -a
qnx-pulse-agent 10.0.2.2 9876 250
```
Press `Ctrl-C` (clean signal shutdown) and re-run with the integrated RTOS stress workload to trigger real `SCHED_FIFO`/`SCHED_RR` + IPC contention and live **Deadline Miss** alerts:
```sh
qnx-pulse-agent 10.0.2.2 9876 250 --stress 6
```

*(Optional — No QEMU Required for Judges)* Replay a real captured QNX 8.0 session ([samples/qnx8_stress_capture.jsonl](samples/qnx8_stress_capture.jsonl), 20 baseline + 35 `--stress 6` packets) directly into the live collector & dashboard:
```bash
./scripts/replay_demo.sh
```

*(Optional — Terminal htop-Style View)* Watch live KPIs, sparkline, thread states, RTOS scheduling policies (`FIFO`/`RR`), and SLA alerts in your terminal:
```bash
./host-collector/cli_top.py
```

*(Optional — Synthetic Generator)* Run the UDP simulator without QEMU: `./scripts/start_sim.sh`.

---

## Real Benchmarks (`docs/BENCHMARKS.md`)

Measured automatically via `./scripts/stress_test.sh` (see [docs/BENCHMARKS.md](docs/BENCHMARKS.md)):

| Scenario | Packets RX | Packet Loss | JSON Malformed | P50 (µs) | P95 (µs) | P99 (µs) | Jitter (µs) | Threads | Deadline Misses |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **Host Collector 100 Hz UDP (10 ms)** | 1500 / 1500 | 0 (0.0%) | 0 | 88.88 | 114.97 | 313.72 | 26.95 | 68 | 20 *(SLA 300 µs)* |
| **QNX 8.0 QEMU — Baseline (200 ms)** | 33 | 0 (0.0%) | 0 | 385.52 | 785.59 | 1730.32 | 183.35 | 71 | 8 *(SLA 500 µs)* |
| **QNX 8.0 QEMU — `--stress 6` (200 ms)** | 38 | 0 (0.0%) | 0 | 99.87 | 615.63 | 1099.96 | 125.57 | 78 | 4 *(SLA 500 µs)* |

---

## Engineering & Design Decisions

1. **Non-blocking UDP (`O_NONBLOCK`) instead of TCP on the QNX target:**  
   TCP retransmission timers, congestion control, and blocking `send()` calls introduce unbounded latency into a real-time target when the host stalls or drops packets. Non-blocking UDP (`<800 B` single-MTU datagrams) guarantees O(1) bounded execution on QNX, while the host tracks sequence gaps (`seq`) and out-of-order delivery transparently.
2. **Zero-Allocation Hot Path in C (`-Wall -Wextra -Werror -O2`):**  
   `qnx-pulse-agent` performs zero `malloc`/`free` calls inside its sampling loop—using fixed-size stack/struct buffers for `/proc` snapshots and JSON serialization, with guaranteed `close(fd)` on every `/proc/<pid>/as` path and clean `sigaction` teardown (`ChannelDestroy`, `ConnectDetach`, `close`).
3. **Sliding-Window Tail Latency (`p50`, `p95`, `p99`, `jitter`) & SLA Watchdog:**  
   Averages hide real-time deadline violations. The isolated `StatsEngine` maintains a bounded sliding window to expose tail latency and inter-packet jitter, and flags **Deadline Misses**, **Jitter Breaches**, and **SEND/REPLY IPC Contention** in real time with CSV/JSONL post-mortem export.

---

## Testing & Rebuilding

```bash
# Rebuild C agent (-Werror) + QNX IFS + bootable pulse-disk.img
./scripts/build_qnx_image.sh

# Run pytest unit tests + 100 Hz UDP stress test + real QNX QEMU benchmarks
./scripts/stress_test.sh
```

---

## Collector API Reference

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/` | `GET` | Real-time Web Dashboard |
| `/health` | `GET` | Collector status, UDP bind, link health, deadline miss count |
| `/latest` | `GET` | Latest validated telemetry packet + live stats |
| `/stats` | `GET` | Sliding-window stats + history (optional `?deadline_us=500`) |
| `/watchdog` | `GET` / `POST` | Read or update SLA/Deadline Watchdog thresholds live |
| `/anomalies` | `GET` | Recent Deadline Miss, Jitter Breach, and IPC Contention events |
| `/export/csv` | `GET` | Download current session as CSV |
| `/export/jsonl` | `GET` | Download current session as JSONL |
| `/export/save` | `POST` | Persist session CSV + JSONL into `sessions/` |
| `/ws` | `WebSocket` | Real-time push stream for dashboard clients |

## Documentation

| Document | Description |
| :--- | :--- |
| [docs/architecture.md](docs/architecture.md) | System architecture, QNX 8.0 boot stack, wire protocol schema, and dataflow resilience |
| [docs/design.md](docs/design.md) | Engineering decisions (UDP vs TCP, zero-alloc C loop, SLA Watchdog, QEMU/QNX 8.0 findings) |
| [docs/functionalities.md](docs/functionalities.md) | Complete catalog of agent, collector, dashboard, CLI monitor, and replay features |
| [docs/BENCHMARKS.md](docs/BENCHMARKS.md) | Automated 100 Hz UDP & real QNX 8.0 QEMU stress benchmark results |
| [codelab/guide.md](codelab/guide.md) | Step-by-step hands-on setup, build, demo, and troubleshooting guide |
