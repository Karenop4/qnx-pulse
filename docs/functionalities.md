# QNX-Pulse Functionalities

Complete feature reference for **QNX-Pulse** across the QNX target agent, host collector, web dashboard, CLI monitor, replay toolkit, and test suite.

---

## 1. QNX Target Agent (`qnx-pulse-agent`)

- **Real-Time IPC Latency Probe:** Measures synchronous QNX Neutrino `MsgSend`/`MsgReceive`/`MsgReply` round-trip latency in microseconds using `ClockCycles()`.
- **Kernel `/proc` Telemetry:** Captures process count, total threads, channel connections (`chancons`), FD connections (`fdcons`), free RAM (`free_mem_kb`), full thread state histogram (`12` QNX states), and top 8 processes with **PID, name, thread count, max priority, and scheduling policy (`FIFO`/`RR`/`SPOR`/`OTHER`)**.
- **Integrated RTOS Stress Generator (`--stress <N>`):** Spawns `N` (up to 16) competing real-time worker threads alternating `SCHED_FIFO` (prio 12) and `SCHED_RR` (prio 11) against a `SCHED_FIFO` (prio 13) IPC server to demonstrate live scheduler contention and tail-latency spikes.
- **CLI Usage:**
  ```sh
  qnx-pulse-agent [host_ip] [udp_port] [interval_ms] [--stress <threads>]
  # Examples:
  qnx-pulse-agent 10.0.2.2 9876 250
  qnx-pulse-agent 10.0.2.2 9876 250 --stress 6
  ```

---

## 2. Host Collector Backend (`host-collector/`)

- **Async UDP Ingestion:** Listens on `0.0.0.0:9876` (configurable via `QNX_PULSE_UDP_HOST` / `QNX_PULSE_UDP_PORT`) with Pydantic v2 schema validation.
- **Statistical Engine (`stats_engine.py`):**
  - Sliding-window `p50_us`, `p95_us`, `p99_us`, `mean_us`, `min_us`, `max_us`, and `jitter_us`.
  - Sequence integrity tracking: `packets_received`, `packets_lost`, `packets_out_of_order`, `packets_malformed`, `loss_rate_pct`, and link liveness (`LIVE` / `STALE` / `OFFLINE` / `WAITING`).
- **SLA / Deadline Watchdog:**
  - Live configurable thresholds via `POST /watchdog` or `GET /stats?deadline_us=<us>`.
  - Emits structured `AnomalyEvent` records for `DEADLINE_MISS`, `JITTER_BREACH`, and `IPC_CONTENTION`.
- **Post-Mortem Session Export:**
  - `GET /export/csv`: Instant browser/CLI CSV download.
  - `GET /export/jsonl`: Instant NDJSON download.
  - `POST /export/save`: Saves timestamped `.csv` and `.jsonl` files into `sessions/`.

---

## 3. Real-Time Web Dashboard (`dashboard/`)

Served directly by FastAPI at `http://localhost:8000/` with zero build step and zero external CDN dependencies:

- **SLA / Deadline Watchdog Bar:** Live status banner (`NOMINAL` vs. pulsing red `ANOMALY DETECTED`), editable `Deadline (µs)` & `Jitter (µs)` inputs, and one-click `Export CSV`, `JSONL`, and `Save Session` buttons.
- **Live KPI Cards:** Current `IPC RTT`, `P50`, `P99`, and `IPC Jitter` with min/max, window sample count, and packet loss rate.
- **HiDPI Canvas Oscilloscope:** Real-time latency curve with dashed `P50`, `P99`, and red `SLA` threshold guides, red markers on deadline-miss samples, and Pause/Resume toggle.
- **Thread States Breakdown:** Color-coded horizontal proportion bars for all QNX Neutrino thread states.
- **Top QNX Processes Table:** Live PID, process name, thread count, **Max Prio**, and color-coded RTOS **Policy** badge (`FIFO`, `RR`, `OTHER`).
- **Anomaly Event Log & UDP Diagnostics:** Live feed of SLA breaches + sequence integrity counters.
- **Resilient Transport:** WebSocket `/ws` with automatic exponential-backoff reconnect and `/latest` HTTP polling fallback.

---

## 4. Terminal Monitor (`host-collector/cli_top.py`)

Lightweight `htop`-style ANSI terminal UI for SSH or headless developer workflows:
- Connects to `/ws` (falls back to `/latest`).
- Renders live KPIs, ASCII sparkline (`▁▂▃▄▅▆▇█`), thread-state bars, top processes with `MAX PRIO` + `POLICY`, and recent SLA alerts.
- Usage: `./host-collector/cli_top.py` or `./host-collector/cli_top.py --once`.

---

## 5. Judge Replay Mode & Automated Benchmarking

- **Real QNX 8.0 Capture Replay (No QEMU Required):**
  - `samples/qnx8_stress_capture.jsonl`: 55 real packets captured from QNX 8.0 (`20` Baseline + `35` `--stress 6`).
  - `./scripts/replay_demo.sh`: Replays the real capture into `UDP :9876` (supports `QNX_PULSE_REPLAY_LOOP=1`).
- **Synthetic Simulator:** `./scripts/start_sim.sh` for high-rate or customizable synthetic loads.
- **One-Command Image Build:** `./scripts/build_qnx_image.sh` compiles the C agent (`-Werror`) and rebuilds `pulse-qemu.ifs` + `pulse-disk.img`.
- **Automated Stress & Unit Test Suite:** `./scripts/stress_test.sh` runs `pytest` (`tests/test_stats_engine.py`), a 100 Hz (1,500-packet) UDP stress test, and real QNX 8.0 QEMU Baseline vs. `--stress 6` benchmarks, updating `docs/BENCHMARKS.md`.
