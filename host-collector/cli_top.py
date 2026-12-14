#!/usr/bin/env python3
"""Lightweight htop-style real-time terminal monitor for QNX-Pulse."""

import argparse
import asyncio
import json
import sys
import time
import urllib.request
from collections import deque
from datetime import datetime
from typing import Any, Deque, Dict, Optional

try:
    import websockets  # type: ignore
except ImportError:
    websockets = None

RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"
RED = "\033[31m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
CYAN = "\033[36m"
MAGENTA = "\033[35m"
CLEAR_HOME = "\033[2J\033[H"
SPARKS = "▁▂▃▄▅▆▇█"


def sparkline(values: Deque[float], width: int = 44) -> str:
    if not values:
        return DIM + "(waiting for samples)" + RESET
    vals = list(values)[-width:]
    lo, hi = min(vals), max(vals)
    span = max(1e-6, hi - lo)
    chars = []
    for v in vals:
        idx = int((v - lo) / span * (len(SPARKS) - 1))
        idx = max(0, min(len(SPARKS) - 1, idx))
        chars.append(SPARKS[idx])
    return CYAN + "".join(chars) + RESET


def render_frame(payload: Dict[str, Any], rtt_hist: Deque[float], clear: bool = True) -> str:
    stats = payload.get("stats") or {}
    latest = payload.get("latest") or {}
    anomalies = payload.get("anomalies") or []

    rtt = latest.get("ipc_rtt_us")
    if isinstance(rtt, (int, float)):
        rtt_hist.append(float(rtt))

    link = stats.get("link_status", "WAITING")
    link_color = GREEN if link == "LIVE" else YELLOW if link == "STALE" else RED
    alert_active = bool(stats.get("alert_active"))
    sla_text = f"{RED}{BOLD}ANOMALY DETECTED{RESET}" if alert_active else f"{GREEN}{BOLD}NOMINAL{RESET}"
    wd = stats.get("watchdog") or {}
    deadline_us = wd.get("deadline_us", 500)

    lines = []
    if clear:
        lines.append(CLEAR_HOME)

    now_str = datetime.now().strftime("%H:%M:%S")
    src = str(stats.get("source", "none")).upper()
    host = stats.get("host", "unknown")
    stress = stats.get("stress_threads", 0)
    stress_tag = f"  {YELLOW}[STRESS {stress}T]{RESET}" if stress else ""

    lines.append(
        f"{BOLD}{CYAN}QNX-Pulse TOP{RESET}  {DIM}|{RESET}  {now_str}  "
        f"{DIM}|{RESET}  SRC:{BOLD}{src}{RESET}  HOST:{host}{stress_tag}  "
        f"{DIM}|{RESET}  UDP:{link_color}{BOLD}{link}{RESET}  "
        f"{DIM}|{RESET}  SLA({deadline_us:.0f}µs):{sla_text}"
    )
    lines.append(DIM + "─" * 92 + RESET)

    rtt_str = f"{rtt:.2f}" if isinstance(rtt, (int, float)) else "--"
    lines.append(
        f"  {BOLD}IPC RTT:{RESET} {CYAN}{rtt_str:>8} µs{RESET}   "
        f"{BOLD}P50:{RESET} {GREEN}{stats.get('p50_us', 0):>7.2f} µs{RESET}   "
        f"{BOLD}P99:{RESET} {YELLOW}{stats.get('p99_us', 0):>7.2f} µs{RESET}   "
        f"{BOLD}JITTER:{RESET} {MAGENTA}{stats.get('jitter_us', 0):>7.2f} µs{RESET}"
    )
    lines.append(
        f"  {BOLD}SEQ:{RESET} {str(stats.get('last_seq', '--')):>8}      "
        f"{BOLD}RX:{RESET} {stats.get('packets_received', 0):>7}      "
        f"{BOLD}LOST:{RESET} {stats.get('packets_lost', 0):>4} ({stats.get('loss_rate_pct', 0):.2f}%)   "
        f"{BOLD}MISSES:{RESET} {RED if stats.get('deadline_misses', 0) else GREEN}{stats.get('deadline_misses', 0)}{RESET}"
    )
    lines.append(f"  {BOLD}TREND:{RESET}   {sparkline(rtt_hist)}")
    lines.append(DIM + "─" * 92 + RESET)

    # Thread states
    total_threads = max(1, int(stats.get("thread_count", 0) or 0))
    free_mb = (stats.get("free_mem_kb", 0) or 0) / 1024.0
    lines.append(
        f"{BOLD}THREAD STATES{RESET} ({stats.get('process_count', 0)} procs, "
        f"{stats.get('thread_count', 0)} threads, {free_mb:.1f} MB free)"
    )
    states = stats.get("threads_by_state") or {}
    if states:
        items = sorted(states.items(), key=lambda kv: kv[1], reverse=True)[:8]
        for name, cnt in items:
            bar_len = int(round((cnt / total_threads) * 28))
            bar = "█" * bar_len + "░" * (28 - bar_len)
            color = GREEN if name == "RUNNING" else CYAN if name == "READY" else YELLOW if name in ("SEND", "REPLY") else DIM
            lines.append(f"  {name:<12} {color}{bar}{RESET} {cnt:>3}")
    else:
        lines.append(f"  {DIM}Waiting for thread telemetry...{RESET}")

    lines.append(DIM + "─" * 92 + RESET)
    lines.append(f"{BOLD}{'PID':>7}  {'PROCESS':<24} {'THREADS':>7}  {'MAX PRIO':>8}  {'POLICY':<8}{RESET}")
    procs = sorted(stats.get("top_processes") or [], key=lambda p: p.get("threads", 0), reverse=True)[:6]
    if procs:
        for p in procs:
            pol = str(p.get("policy", "OTHER")).upper()
            pcol = YELLOW if pol == "FIFO" else CYAN if pol == "RR" else DIM
            lines.append(
                f"  {int(p.get('pid', 0)):>5}  {str(p.get('name', 'unknown'))[:24]:<24} "
                f"{int(p.get('threads', 0)):>7}  {int(p.get('prio', 0)):>8}  {pcol}{pol:<8}{RESET}"
            )
    else:
        lines.append(f"  {DIM}No process snapshot yet{RESET}")

    lines.append(DIM + "─" * 92 + RESET)
    lines.append(f"{BOLD}RECENT SLA ALERTS{RESET}")
    if anomalies:
        for evt in anomalies[:4]:
            t_str = datetime.fromtimestamp(evt["timestamp_ms"] / 1000.0).strftime("%H:%M:%S")
            sev_c = RED if evt.get("severity") == "critical" else YELLOW
            lines.append(
                f"  {sev_c}[{evt.get('kind')}]{RESET} {DIM}{t_str} #{evt.get('seq')}{RESET}  {evt.get('message')}"
            )
    else:
        lines.append(f"  {GREEN}No SLA deadline misses or IPC contention alerts.{RESET}")

    lines.append(f"\n{DIM}Press Ctrl-C to exit.{RESET}")
    return "\n".join(lines)


def fetch_latest_http(base_url: str) -> Optional[Dict[str, Any]]:
    url = base_url.rstrip("/") + "/latest"
    with urllib.request.urlopen(url, timeout=3) as resp:
        return json.loads(resp.read().decode("utf-8"))


async def run_ws_loop(base_url: str, once: bool) -> None:
    ws_url = base_url.rstrip("/").replace("http://", "ws://").replace("https://", "wss://") + "/ws"
    rtt_hist: Deque[float] = deque(maxlen=60)

    if once:
        data = fetch_latest_http(base_url)
        if data:
            print(render_frame(data, rtt_hist, clear=False))
        return

    while True:
        if websockets is not None:
            try:
                async with websockets.connect(ws_url) as ws:
                    async for raw in ws:
                        msg = json.loads(raw)
                        if msg.get("type") == "telemetry":
                            if isinstance(msg.get("history"), list):
                                for pt in msg["history"]:
                                    if isinstance(pt.get("ipc_rtt_us"), (int, float)):
                                        rtt_hist.append(float(pt["ipc_rtt_us"]))
                            sys.stdout.write(render_frame(msg, rtt_hist, clear=True) + "\n")
                            sys.stdout.flush()
            except Exception:
                pass

        # Fallback HTTP polling if WS unavailable or reconnecting
        try:
            data = fetch_latest_http(base_url)
            if data:
                sys.stdout.write(render_frame(data, rtt_hist, clear=True) + "\n")
                sys.stdout.flush()
        except Exception as exc:
            sys.stdout.write(f"{CLEAR_HOME}{YELLOW}Reconnecting to {base_url} ({exc})...{RESET}\n")
            sys.stdout.flush()
        await asyncio.sleep(0.5)


def main() -> None:
    parser = argparse.ArgumentParser(description="QNX-Pulse htop-style terminal monitor")
    parser.add_argument("--url", default="http://127.0.0.1:8000", help="Collector base URL")
    parser.add_argument("--once", action="store_true", help="Print a single snapshot and exit")
    args = parser.parse_args()

    try:
        asyncio.run(run_ws_loop(args.url, args.once))
    except KeyboardInterrupt:
        print("\nExiting QNX-Pulse TOP.")


if __name__ == "__main__":
    main()
