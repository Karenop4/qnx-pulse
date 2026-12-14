# QNX-Pulse Design & Engineering Decisions

This document explains the architectural trade-offs, RTOS engineering principles, and QNX 8.0 platform findings behind **QNX-Pulse**.

---

## 1. Non-Blocking UDP vs. TCP on the RTOS Target

| Criterion | Non-Blocking UDP (`O_NONBLOCK`) | TCP |
| :--- | :--- | :--- |
| **Worst-case `send()` latency** | Bounded, O(1) syscall | Unbounded (retransmits, congestion window, `EAGAIN`/blocking) |
| **Host unavailable / crash** | Zero impact on QNX target | Connection reset, reconnect loops, kernel buffer pressure |
| **Packet loss visibility** | Explicit via `seq` gap tracking on host | Hidden behind retransmission jitter (distorts real-time cadence) |
| **Datagram size** | `< 1 KB` (single MTU, zero IP fragmentation) | Stream framing overhead |

**Decision:** Telemetry is ephemeral and time-sensitive—an old packet retransmitted 200 ms late is worse than a dropped packet. Using `O_NONBLOCK` UDP preserves target determinism while exposing transport health transparently on the host.

---

## 2. Zero-Allocation Hot Path in C (`-O2 -Wall -Wextra -Werror`)

Dynamic memory allocation (`malloc`/`free`) inside a periodic RTOS loop introduces heap fragmentation and non-deterministic lock contention.

- **Fixed Buffers:** `system_snapshot_t` and `udp_transport_t.json_buf[1400]` are allocated once outside the sampling loop and reused on every tick.
- **Guaranteed FD Hygiene:** `proc_collector_snapshot()` opens `/proc/<pid>/as` read-only and executes `close(fd)` unconditionally on every exit path, preventing descriptor exhaustion during long-running sessions.
- **Clean Signal Teardown:** `sigaction` handles `SIGINT` and `SIGTERM`, setting a `volatile sig_atomic_t` flag so the main loop exits gracefully, stops `--stress` worker threads, sends a shutdown pulse, detaches (`ConnectDetach`), destroys channels (`ChannelDestroy`), and closes the UDP socket.

---

## 3. Native QNX Neutrino 8.0 Probes (Zero External Dependencies)

- **IPC Latency (`ipc_probe.c`):** Uses QNX Neutrino's native synchronous message passing (`ChannelCreate`, `ConnectAttach`, `MsgSend`, `MsgReceive`, `MsgReply`) timed with `ClockCycles()` scaled by `SYSPAGE_ENTRY(qtime)->cycles_per_sec` (with `clock_gettime(CLOCK_MONOTONIC)` fallback). This measures true microkernel context-switch + IPC round-trip latency rather than synthetic sleep loops.
- **Process & Thread Inspection (`proc_collector.c`):** Uses QNX's `devctl()` interface (`DCMD_PROC_INFO`, `DCMD_PROC_TIDSTATUS`, `DCMD_PROC_MAPDEBUG_BASE`) to collect exact kernel thread states (`STATE_RUNNING`, `STATE_READY`, `STATE_SEND`, `STATE_RECEIVE`, `STATE_REPLY`, `STATE_SEM`, `STATE_INTR`, etc.), maximum priority, and scheduling policy (`SCHED_FIFO`, `SCHED_RR`, `SCHED_SPORADIC`, `SCHED_OTHER`) in a single pass per process.

---

## 4. Sliding-Window Tail Latency & SLA Watchdog

Mean latency masks real-time deadline violations. `host-collector/stats_engine.py` isolates all math in a pure, unit-tested module (`tests/test_stats_engine.py`):

- **Percentiles (`p50`, `p95`, `p99`):** Computed over a bounded sliding `deque` (default 200 samples) using linear interpolation.
- **Jitter (`jitter_us`):** Mean absolute consecutive difference `mean(|rtt[i] - rtt[i-1]|)`, capturing sample-to-sample instability directly.
- **Three-Rule SLA Watchdog:**
  1. `DEADLINE_MISS`: `ipc_rtt_us > deadline_us` (`warning` above 1x, `critical` above 2x).
  2. `JITTER_BREACH`: `jitter_us > jitter_budget_us` (once window has ≥ 5 samples).
  3. `IPC_CONTENTION`: `SEND + REPLY >= ipc_blocked_threshold` sustained for `ipc_blocked_streak` consecutive samples.

---

## 5. QNX 8.0 + QEMU Engineering Findings

Key platform issues diagnosed and resolved during development:

1. **Hybrid Intel CPU + KVM (`KVM: entry failed, hardware error 0x0`):** On hybrid P/E-core hosts, KVM real-mode boot can fail when vCPUs migrate across heterogeneous cores. Using `-accel tcg -cpu max` in `scripts/run_qemu.sh` is 100% deterministic and boots QNX 8.0 in ~6 seconds.
2. **QNX 8.0 CPUID Requirements:** `-cpu qemu64` stalls early in `startup-x86`; `-cpu max` exposes the required x86-64 features cleanly.
3. **`io-sock` Entropy Dependency:** QNX 8.0's FreeBSD-derived `io-sock` exits immediately if `/dev/random` is absent. Including `random`, `libqcrypto.so`, `libcrypto.so`, `qcrypto-openssl-3.so`, and `/etc/qcrypto.conf` resolves this cleanly.
4. **NIC Attachment:** QEMU's PCIe `-device e1000e` attaches reliably to QNX 8.0's `devs-em.so` (`em0`), whereas legacy `e1000` (82540EM) fails interface registration.
5. **Non-Locking Disk Image:** `snapshot=on` in `run_qemu.sh` (and `snapshot=on,file.locking=off` in `stress_test.sh`) allows concurrent benchmark runs without dirtying or locking `pulse-disk.img`.
