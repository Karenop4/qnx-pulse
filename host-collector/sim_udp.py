#!/usr/bin/env python3
"""Simulated QNX 8.0 UDP telemetry sender matching qnx-pulse-agent JSON schema."""

import argparse
import json
import random
import socket
import time


def build_packet(seq: int, start_mono: float, spike_prob: float) -> dict:
    base_rtt = random.gauss(88.0, 11.5)
    if random.random() < spike_prob:
        base_rtt += random.uniform(110.0, 260.0)
    ipc_rtt_us = max(12.0, round(base_rtt, 2))

    running = random.choice([1, 2, 2, 2])
    ready = random.choice([0, 1, 1, 2])
    recv_cnt = 30 + random.randint(-2, 3)
    reply_cnt = random.choice([1, 2, 2])
    sem_cnt = 14 + random.randint(-1, 2)
    condvar_cnt = 3 + random.randint(0, 2)
    nanosleep_cnt = 2 + random.randint(0, 1)
    sigwait_cnt = 4
    intr_cnt = 9
    mutex_cnt = random.choice([0, 0, 1])
    send_cnt = random.choice([0, 0, 1])
    other_cnt = 1

    states = {
        "RUNNING": running,
        "READY": ready,
        "SEND": send_cnt,
        "RECEIVE": recv_cnt,
        "REPLY": reply_cnt,
        "NANOSLEEP": nanosleep_cnt,
        "MUTEX": mutex_cnt,
        "CONDVAR": condvar_cnt,
        "SEM": sem_cnt,
        "SIGWAITINFO": sigwait_cnt,
        "INTR": intr_cnt,
        "OTHER": other_cnt,
    }
    total_threads = sum(states.values())

    return {
        "seq": seq,
        "timestamp_us": int(time.time() * 1_000_000),
        "uptime_ms": int((time.monotonic() - start_mono) * 1000),
        "source": "qnx-sim",
        "host": "qnx-8.0.0-x86pc-sim",
        "ipc_rtt_us": ipc_rtt_us,
        "process_count": 10,
        "thread_count": total_threads,
        "chancons": 66,
        "fdcons": 38,
        "free_mem_kb": 445000 + random.randint(-1200, 1200),
        "threads_by_state": states,
        "top_processes": [
            {"pid": 1, "name": "procnto-smp-instr", "threads": 16, "prio": 255, "policy": "FIFO"},
            {"pid": 8, "name": "io-sock", "threads": 37, "prio": 21, "policy": "RR"},
            {"pid": 5, "name": "random", "threads": 4, "prio": 10, "policy": "RR"},
            {"pid": 6, "name": "devc-ser8250", "threads": 3, "prio": 24, "policy": "FIFO"},
            {"pid": 7, "name": "pci-server", "threads": 3, "prio": 21, "policy": "RR"},
            {"pid": 2, "name": "pipe", "threads": 3, "prio": 10, "policy": "RR"},
            {"pid": 65546, "name": "qnx-pulse-agent", "threads": 2, "prio": 10, "policy": "RR"},
            {"pid": 4, "name": "slogger2", "threads": 1, "prio": 10, "policy": "RR"},
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="QNX-Pulse UDP telemetry simulator")
    parser.add_argument("--host", default="127.0.0.1", help="Collector IP (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=9876, help="Collector UDP port (default: 9876)")
    parser.add_argument("--interval-ms", type=int, default=250, help="Send interval in ms (default: 250)")
    parser.add_argument("--count", type=int, default=0, help="Number of packets to send (0 = infinite)")
    parser.add_argument("--spike-prob", type=float, default=0.06, help="Probability of latency spike")
    args = parser.parse_args()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    start_mono = time.monotonic()
    seq = 0
    print(f"sim_udp started -> udp://{args.host}:{args.port} every {args.interval_ms} ms")

    try:
        while args.count == 0 or seq < args.count:
            seq += 1
            pkt = build_packet(seq, start_mono, args.spike_prob)
            payload = json.dumps(pkt, separators=(",", ":")).encode("utf-8")
            sock.sendto(payload, (args.host, args.port))
            if seq == 1 or seq % 20 == 0:
                print(
                    f"[sim seq={seq}] rtt={pkt['ipc_rtt_us']:.2f} us | "
                    f"threads={pkt['thread_count']} | {len(payload)} B"
                )
            time.sleep(args.interval_ms / 1000.0)
    except KeyboardInterrupt:
        print(f"\nsim_udp stopped after {seq} packets.")
    finally:
        sock.close()


if __name__ == "__main__":
    main()
