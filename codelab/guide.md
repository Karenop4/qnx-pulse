# QNX-Pulse Hands-On Codelab

Build, benchmark, and run **QNX-Pulse** end-to-end on Fedora 44 with **QNX SDP 8.0**, **QEMU**, a modular zero-allocation C agent, a **FastAPI** collector with **SLA Deadline Watchdog**, and a live WebSocket dashboard.

---

## Prerequisites

- **Host OS**: Fedora 44 (`x86_64`)
- **QNX SDP 8.0**: Installed at `~/qnx800`
- **QEMU**: `qemu-system-x86_64`
- **Python**: Python 3.11+ (`uv` or `pip`)

Load QNX SDP 8.0 before running QNX tools:
```bash
source ~/qnx800/qnxsdp-env.sh
```

---

## Lab 1: Modular Zero-Allocation C Agent (`qnx-agent`)

`qnx-agent/src/` is structured into four focused modules compiled with `-O2 -Wall -Wextra -Werror`:
- `ipc_probe.c/h`: Local QNX Neutrino channel (`ChannelCreate` / `MsgSend` / `MsgReceive` / `MsgReply`) timed via `ClockCycles()` + integrated `--stress <threads>` workload (`SCHED_FIFO`/`SCHED_RR` workers competing on CPU and IPC).
- `proc_collector.c/h`: Walks `/proc/<pid>/as` using `DCMD_PROC_INFO`, `DCMD_PROC_TIDSTATUS`, and `DCMD_PROC_MAPDEBUG_BASE` with guaranteed `close(fd)` on every path and zero heap allocations in the hot loop.
- `udp_transport.c/h`: Non-blocking UDP (`O_NONBLOCK`) transmitting `<800 B` JSON datagrams from a fixed struct buffer.
- `main.c`: CLI parser, `sigaction(SIGINT/SIGTERM)` clean shutdown, and zero-allocation sampling loop.

Build:
```bash
source ~/qnx800/qnxsdp-env.sh
make -C ~/qnx-pulse/qnx-agent clean all
```

---

## Lab 2: Build the QNX 8.0 Bootable Disk Image

Recompile the agent, generate `pulse-qemu.ifs`, and package `pulse-disk.img` in one command:
```bash
cd ~/qnx-pulse
./scripts/build_qnx_image.sh
```

---

## Lab 3: Launch Collector, QEMU, and Live Stress Demo (<2 Minutes)

1. **Terminal 1 (Host Collector + Dashboard):**
   ```bash
   cd ~/qnx-pulse
   ./scripts/start_collector.sh
   ```
   Open **http://localhost:8000/**.

2. **Terminal 2 (QNX 8.0 in QEMU):**
   ```bash
   cd ~/qnx-pulse
   ./scripts/run_qemu.sh
   ```

3. **Inside QNX `#` shell (Baseline → Stress):**
   ```sh
   uname -a
   qnx-pulse-agent 10.0.2.2 9876 250
   ```
   Then stop (`Ctrl-C`) and run with 6 competing real-time threads:
   ```sh
   qnx-pulse-agent 10.0.2.2 9876 250 --stress 6
   ```
   Adjust the **Deadline (µs)** threshold in the dashboard bar (e.g., `250 µs` or `500 µs`), watch live **Deadline Miss** alerts fire, and click **Export CSV** or **Save Session** to inspect the session data.

---

## Lab 4: Automated Unit Tests & Benchmarks

Run `pytest`, the 100 Hz UDP stress test (1,500 packets), and both real QNX 8.0 QEMU benchmarks (`Baseline` vs `--stress 6`):
```bash
cd ~/qnx-pulse
./scripts/stress_test.sh
```

Results are written to [docs/BENCHMARKS.md](../docs/BENCHMARKS.md).

---

## Troubleshooting

| Symptom | Cause | Fix |
| :--- | :--- | :--- |
| `KVM: entry failed, hardware error 0x0` | Hybrid Intel P/E-core CPU migrating vCPUs in real mode | `scripts/run_qemu.sh` uses `-accel tcg -cpu max` |
| `Failed to get "write" lock` in QEMU | Another QEMU instance holds `pulse-disk.img` | `run_qemu.sh` uses `snapshot=on`; `stress_test.sh` uses `snapshot=on,file.locking=off` |
| `io-sock` fails to open `/dev/random` | Missing `random` daemon or `qcrypto` plugin | Included in `pulse-qemu.build` (`random` + `qcrypto-openssl-3.so` + `/etc/qcrypto.conf`) |
| `em0` missing in `ifconfig -a` | Legacy `e1000` fails attach on QNX 8.0 `devs-em.so` | Use `-device e1000e,netdev=net0` (configured in `run_qemu.sh`) |
