# QNX-Pulse Architecture

QNX-Pulse is a split-plane real-time observability tool designed for **QNX Neutrino 8.0 (`x86_64`)**. It keeps the target-side footprint minimal and deterministic while offloading statistical aggregation, anomaly detection, persistence, and visualization to the host.

---

## 1. High-Level System Diagram

![QNX-Pulse Architecture](assets/architecture.png)

<details>
<summary>ASCII Architecture Diagram</summary>

```
+-------------------------------------------------------------+
|                 TARGET: QNX Neutrino 8.0                    |
|           (QEMU x86_64 / e1000e / 10.0.2.15/24)             |
|                                                             |
|  +-----------------------+     +-------------------------+  |
|  |   procnto-smp-instr   |     |   pci-server + io-sock  |  |
|  |   (/proc/<pid>/as)    |     |   (mods-pci, devs-em)   |  |
|  +-----------+-----------+     +------------+------------+  |
|              | devctl()                     ^               |
|              v                              | sendto()      |
|  +------------------------------------------+------------+  |
|  |              qnx-pulse-agent (23.6 KB C11)            |  |
|  |  - proc_collector.c : DCMD_PROC_INFO / TIDSTATUS      |  |
|  |  - ipc_probe.c      : Local Channel MsgSend/Reply RTT |  |
|  |                       + --stress N (SCHED_FIFO/RR)    |  |
|  |  - udp_transport.c  : O_NONBLOCK UDP + stack JSON buf |  |
|  +------------------------------------------+------------+  |
+---------------------------------------------|---------------+
                                              |
                     UDP JSON (<1 KB, :9876)  |  10.0.2.15 -> 10.0.2.2:9876
                                              v
+-------------------------------------------------------------+
|                   HOST: Fedora 44 / Linux                   |
|                                                             |
|  +-------------------------------------------------------+  |
|  |           FastAPI Collector (host-collector/)         |  |
|  |                                                       |  |
|  |  [Transport Layer: main.py]                           |  |
|  |    - asyncio.DatagramProtocol (UDP 0.0.0.0:9876)      |  |
|  |    - REST API (/health, /latest, /stats, /watchdog,   |  |
|  |      /anomalies, /export/csv, /export/jsonl, /save)   |  |
|  |    - WebSocketHub (/ws broadcast + idle heartbeat)    |  |
|  |                          |                            |  |
|  |  [Schema Layer: models.py]                            |  |
|  |    - Pydantic v2 validation (TelemetryPacket, etc.)   |  |
|  |                          |                            |  |
|  |  [Analytics Layer: stats_engine.py]                   |  |
|  |    - Sliding window (p50, p95, p99, mean, jitter)     |  |
|  |    - Sequence loss & out-of-order detector            |  |
|  |    - SLA / Deadline Watchdog + IPC Contention alerts  |  |
|  |    - In-memory session recorder -> CSV / JSONL        |  |
|  +---------------+-------------------------+-------------+  |
|                  | WebSocket /ws           | WebSocket /ws  |
|                  v                         v                |
|  +-----------------------------+  +----------------------+  |
|  | Web Dashboard (dashboard/)  |  | CLI Monitor          |  |
|  | HTML5 Canvas + SLA Controls |  | host-collector/      |  |
|  | + Thread Bars + CSV Export  |  | cli_top.py (htop UI) |  |
|  +-----------------------------+  +----------------------+  |
+-------------------------------------------------------------+
```

</details>

---

## 2. Target Boot & Runtime Stack (`pulse-qemu.build`)

QNX Neutrino 8.0 boots from a self-contained BIOS QNX6 disk image (`pulse-disk.img`) built with `mkifs`, `mkqnx6fsimg`, and `diskimage` (`ipl-diskpc1`):

1. **`startup-x86 -v -D 8250..115200`**: Initializes x86_64 SMP cores, LAPIC/IOAPIC, and routes boot diagnostics to COM1 serial.
2. **`procnto-smp-instr`**: Instrumented QNX 8.0 SMP microkernel and process manager (`/proc`).
3. **Core services**: `pipe`, `kpipe`, `slogger2`, `random` (backed by `qcrypto-openssl-3.so` so `/dev/random` is ready for `io-sock`), and `devc-ser8250` (`/dev/ser1`).
4. **Networking**: `pci-server` enumerates QEMU's PCIe `e1000e` NIC; `io-sock -m phy -m pci -d em` attaches `em0`; `/proc/boot/net-init.sh` runs `dhcpcd` with automatic static fallback (`10.0.2.15/24`, gateway `10.0.2.2`).
5. **Embedded Agent**: `/usr/bin/qnx-pulse-agent` is baked directly into the IFS so no host file transfer is required at boot.

---

## 3. Wire Protocol (UDP JSON Datagram)

Each telemetry tick emits a single, unfragmented UDP datagram (`~800–950 bytes`, well below standard 1500 B Ethernet MTU):

```json
{
  "seq": 42,
  "timestamp_us": 1797277638868307,
  "uptime_ms": 10500,
  "source": "qnx-real",
  "host": "qnx-8.0.0-x86pc",
  "stress_threads": 6,
  "ipc_rtt_us": 103.17,
  "process_count": 10,
  "thread_count": 78,
  "chancons": 68,
  "fdcons": 38,
  "free_mem_kb": 441400,
  "threads_by_state": {
    "RUNNING": 2, "READY": 2, "SEND": 0, "RECEIVE": 33, "REPLY": 2,
    "NANOSLEEP": 8, "MUTEX": 0, "CONDVAR": 3, "SEM": 15,
    "SIGWAITINFO": 4, "INTR": 9, "OTHER": 1
  },
  "top_processes": [
    {"pid": 8, "name": "io-sock", "threads": 37, "prio": 21, "policy": "RR"},
    {"pid": 1, "name": "procnto-smp-instr", "threads": 16, "prio": 255, "policy": "OTHER"},
    {"pid": 81930, "name": "qnx-pulse-agent", "threads": 9, "prio": 12, "policy": "FIFO"}
  ]
}
```

---

## 4. Data Flow & Resilience

- **Target → Host**: If the host collector is offline or restarted, `qnx-pulse-agent` never blocks (`O_NONBLOCK` UDP) and never crashes.
- **Agent Restart Detection**: When `seq == 1` arrives after `max_seq > 5`, `StatsEngine` resets its sliding window and loss counters cleanly so new runs start with accurate metrics.
- **Collector → Dashboard / CLI**: Push-first via WebSocket (`/ws`). If the WebSocket disconnects, both the Web Dashboard and `cli_top.py` automatically fall back to HTTP `/latest` polling and reconnect with backoff.
