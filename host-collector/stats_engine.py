import csv
import io
import json
import math
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from models import AnomalyEvent, TelemetryPacket, WatchdogConfig


def percentile(sorted_vals: List[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    k = (len(sorted_vals) - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 2)
    return round(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f), 2)


class StatsEngine:
    """Isolated RTOS telemetry statistics, SLA/Deadline watchdog, and session recorder."""

    def __init__(
        self,
        window_size: int = 200,
        history_size: int = 120,
        anomaly_limit: int = 100,
        session_limit: int = 20000,
        watchdog: Optional[WatchdogConfig] = None,
    ) -> None:
        self.window_size = window_size
        self.history_size = history_size
        self.watchdog = watchdog or WatchdogConfig()

        self.rtt_window: Deque[float] = deque(maxlen=window_size)
        self.history: Deque[Dict[str, Any]] = deque(maxlen=history_size)
        self.anomalies: Deque[AnomalyEvent] = deque(maxlen=anomaly_limit)
        self.session_records: Deque[Dict[str, Any]] = deque(maxlen=session_limit)

        self.latest_packet: Optional[TelemetryPacket] = None
        self.last_rx_monotonic: Optional[float] = None
        self.last_rx_wall_ms: Optional[int] = None
        self.last_remote_addr: Optional[str] = None
        self.last_anomaly_monotonic: Optional[float] = None

        self.packets_received: int = 0
        self.packets_lost: int = 0
        self.packets_out_of_order: int = 0
        self.packets_malformed: int = 0
        self.max_seq: Optional[int] = None

        self.deadline_misses: int = 0
        self.jitter_breaches: int = 0
        self.ipc_contention_events: int = 0
        self._anomaly_seq_id: int = 0
        self._ipc_blocked_streak_count: int = 0
        self.started_at: float = time.monotonic()

    def update_watchdog(self, cfg: WatchdogConfig) -> WatchdogConfig:
        self.watchdog = cfg
        return self.watchdog

    def link_status(self, now_mono: Optional[float] = None) -> Tuple[str, Optional[int]]:
        if self.last_rx_monotonic is None:
            return "WAITING", None
        now = time.monotonic() if now_mono is None else now_mono
        age_ms = max(0, int((now - self.last_rx_monotonic) * 1000))
        if age_ms <= 2000:
            return "LIVE", age_ms
        if age_ms <= 6000:
            return "STALE", age_ms
        return "OFFLINE", age_ms

    def _record_anomaly(
        self,
        seq: int,
        now_wall_ms: int,
        now_mono: float,
        kind: str,
        severity: str,
        metric: str,
        value: float,
        threshold: float,
        message: str,
    ) -> AnomalyEvent:
        self._anomaly_seq_id += 1
        evt = AnomalyEvent(
            id=self._anomaly_seq_id,
            seq=seq,
            timestamp_ms=now_wall_ms,
            kind=kind,
            severity=severity,
            metric=metric,
            value=round(value, 2),
            threshold=round(threshold, 2),
            message=message,
        )
        self.anomalies.appendleft(evt)
        self.last_anomaly_monotonic = now_mono
        return evt

    def ingest_raw(
        self,
        raw_bytes: bytes,
        remote_addr: str = "unknown",
        now_mono: Optional[float] = None,
        now_wall_ms: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        try:
            payload = json.loads(raw_bytes.decode("utf-8"))
            pkt = TelemetryPacket.model_validate(payload)
        except Exception:
            self.packets_malformed += 1
            return None
        return self.ingest_packet(pkt, remote_addr=remote_addr, now_mono=now_mono, now_wall_ms=now_wall_ms)

    def ingest_packet(
        self,
        pkt: TelemetryPacket,
        remote_addr: str = "unknown",
        now_mono: Optional[float] = None,
        now_wall_ms: Optional[int] = None,
    ) -> Dict[str, Any]:
        mono = time.monotonic() if now_mono is None else now_mono
        wall_ms = int(time.time() * 1000) if now_wall_ms is None else now_wall_ms

        self.packets_received += 1
        self.last_rx_monotonic = mono
        self.last_rx_wall_ms = wall_ms
        self.last_remote_addr = remote_addr

        # Sequence integrity tracking
        seq = pkt.seq
        if self.max_seq is None:
            self.max_seq = seq
        elif seq == 1 and self.max_seq > 5:
            # Target agent restarted; reset sliding window cleanly
            self.max_seq = seq
            self.rtt_window.clear()
            self.history.clear()
            self.packets_lost = 0
            self.packets_out_of_order = 0
            self._ipc_blocked_streak_count = 0
        elif seq > self.max_seq + 1:
            self.packets_lost += seq - self.max_seq - 1
            self.max_seq = seq
        elif seq == self.max_seq + 1:
            self.max_seq = seq
        else:
            self.packets_out_of_order += 1

        rtt_f = float(pkt.ipc_rtt_us)
        self.rtt_window.append(rtt_f)
        self.latest_packet = pkt

        # Compute current jitter for watchdog check
        jitter_now = self._compute_jitter()
        new_anomalies: List[AnomalyEvent] = []
        deadline_missed = False

        # 1. SLA / Deadline Watchdog check on ipc_rtt_us
        if rtt_f > self.watchdog.deadline_us:
            deadline_missed = True
            self.deadline_misses += 1
            sev = "critical" if rtt_f >= self.watchdog.deadline_us * 2.0 else "warning"
            new_anomalies.append(
                self._record_anomaly(
                    seq=seq,
                    now_wall_ms=wall_ms,
                    now_mono=mono,
                    kind="DEADLINE_MISS",
                    severity=sev,
                    metric="ipc_rtt_us",
                    value=rtt_f,
                    threshold=self.watchdog.deadline_us,
                    message=f"IPC RTT {rtt_f:.2f} µs exceeded deadline budget ({self.watchdog.deadline_us:.0f} µs)",
                )
            )

        # 2. Jitter budget check
        if len(self.rtt_window) >= 5 and jitter_now > self.watchdog.jitter_budget_us:
            self.jitter_breaches += 1
            new_anomalies.append(
                self._record_anomaly(
                    seq=seq,
                    now_wall_ms=wall_ms,
                    now_mono=mono,
                    kind="JITTER_BREACH",
                    severity="warning",
                    metric="jitter_us",
                    value=jitter_now,
                    threshold=self.watchdog.jitter_budget_us,
                    message=f"IPC Jitter {jitter_now:.2f} µs exceeded budget ({self.watchdog.jitter_budget_us:.0f} µs)",
                )
            )

        # 3. IPC contention check (threads blocked in SEND/REPLY across consecutive samples)
        send_cnt = int(pkt.threads_by_state.get("SEND", 0))
        reply_cnt = int(pkt.threads_by_state.get("REPLY", 0))
        ipc_blocked = send_cnt + reply_cnt
        if ipc_blocked >= self.watchdog.ipc_blocked_threshold:
            self._ipc_blocked_streak_count += 1
            if self._ipc_blocked_streak_count == self.watchdog.ipc_blocked_streak:
                self.ipc_contention_events += 1
                new_anomalies.append(
                    self._record_anomaly(
                        seq=seq,
                        now_wall_ms=wall_ms,
                        now_mono=mono,
                        kind="IPC_CONTENTION",
                        severity="warning",
                        metric="send_reply_threads",
                        value=float(ipc_blocked),
                        threshold=float(self.watchdog.ipc_blocked_threshold),
                        message=(
                            f"IPC contention detected: {ipc_blocked} threads in SEND/REPLY "
                            f"(SEND={send_cnt}, REPLY={reply_cnt}) for {self._ipc_blocked_streak_count} samples"
                        ),
                    )
                )
        else:
            self._ipc_blocked_streak_count = 0

        self.history.append(
            {
                "seq": seq,
                "rx_ms": wall_ms,
                "ipc_rtt_us": round(rtt_f, 2),
                "thread_count": pkt.thread_count,
                "process_count": pkt.process_count,
                "deadline_miss": deadline_missed,
            }
        )

        stats = self.compute_stats(now_mono=mono)

        # Record for post-mortem CSV/JSONL export
        rx_iso = datetime.fromtimestamp(wall_ms / 1000.0, tz=timezone.utc).isoformat()
        self.session_records.append(
            {
                "rx_iso": rx_iso,
                "rx_ms": wall_ms,
                "seq": seq,
                "source": pkt.source,
                "host": pkt.host,
                "stress_threads": pkt.stress_threads,
                "ipc_rtt_us": round(rtt_f, 2),
                "p50_us": stats["p50_us"],
                "p95_us": stats["p95_us"],
                "p99_us": stats["p99_us"],
                "jitter_us": stats["jitter_us"],
                "process_count": pkt.process_count,
                "thread_count": pkt.thread_count,
                "send_blocked": send_cnt,
                "reply_blocked": reply_cnt,
                "free_mem_kb": pkt.free_mem_kb,
                "deadline_miss": deadline_missed,
                "threads_by_state": pkt.threads_by_state,
            }
        )

        return {
            "type": "telemetry",
            "latest": pkt.model_dump(),
            "stats": stats,
            "new_anomalies": [a.model_dump() for a in new_anomalies],
            "anomalies": [a.model_dump() for a in list(self.anomalies)[:25]],
        }

    def _compute_jitter(self) -> float:
        n = len(self.rtt_window)
        if n <= 1:
            return 0.0
        vals = list(self.rtt_window)
        deltas = [abs(vals[i] - vals[i - 1]) for i in range(1, n)]
        return sum(deltas) / len(deltas)

    def compute_stats(self, now_mono: Optional[float] = None) -> Dict[str, Any]:
        mono = time.monotonic() if now_mono is None else now_mono
        vals = list(self.rtt_window)
        sorted_vals = sorted(vals)
        n = len(vals)

        if n > 0:
            mean_us = sum(vals) / n
            p50_us = percentile(sorted_vals, 50)
            p95_us = percentile(sorted_vals, 95)
            p99_us = percentile(sorted_vals, 99)
            min_us = round(sorted_vals[0], 2)
            max_us = round(sorted_vals[-1], 2)
            jitter_us = self._compute_jitter()
        else:
            mean_us = p50_us = p95_us = p99_us = min_us = max_us = jitter_us = 0.0

        status, last_seen_age_ms = self.link_status(now_mono=mono)
        total_expected = self.packets_received + self.packets_lost
        loss_rate_pct = (self.packets_lost / total_expected * 100.0) if total_expected > 0 else 0.0
        alert_active = (
            self.last_anomaly_monotonic is not None and (mono - self.last_anomaly_monotonic) <= 4.0
        )

        pkt = self.latest_packet
        return {
            "window_samples": n,
            "window_capacity": self.window_size,
            "p50_us": round(p50_us, 2),
            "p95_us": round(p95_us, 2),
            "p99_us": round(p99_us, 2),
            "mean_us": round(mean_us, 2),
            "min_us": round(min_us, 2),
            "max_us": round(max_us, 2),
            "jitter_us": round(jitter_us, 2),
            "packets_received": self.packets_received,
            "packets_lost": self.packets_lost,
            "packets_out_of_order": self.packets_out_of_order,
            "packets_malformed": self.packets_malformed,
            "loss_rate_pct": round(loss_rate_pct, 2),
            "last_seq": self.max_seq,
            "link_status": status,
            "last_seen_age_ms": last_seen_age_ms,
            "last_rx_wall_ms": self.last_rx_wall_ms,
            "remote_addr": self.last_remote_addr,
            "source": pkt.source if pkt else "none",
            "host": pkt.host if pkt else "unknown",
            "stress_threads": pkt.stress_threads if pkt else 0,
            "process_count": pkt.process_count if pkt else 0,
            "thread_count": pkt.thread_count if pkt else 0,
            "chancons": pkt.chancons if pkt else 0,
            "fdcons": pkt.fdcons if pkt else 0,
            "free_mem_kb": pkt.free_mem_kb if pkt else 0,
            "threads_by_state": pkt.threads_by_state if pkt else {},
            "top_processes": [p.model_dump() for p in pkt.top_processes] if pkt else [],
            "watchdog": self.watchdog.model_dump(),
            "deadline_misses": self.deadline_misses,
            "jitter_breaches": self.jitter_breaches,
            "ipc_contention_events": self.ipc_contention_events,
            "anomaly_total": self._anomaly_seq_id,
            "alert_active": alert_active,
            "session_rows": len(self.session_records),
        }

    def build_snapshot(self, include_history: bool = False) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "type": "telemetry",
            "latest": self.latest_packet.model_dump() if self.latest_packet else None,
            "stats": self.compute_stats(),
            "anomalies": [a.model_dump() for a in list(self.anomalies)[:25]],
        }
        if include_history:
            payload["history"] = list(self.history)
        return payload

    def export_csv(self) -> str:
        buf = io.StringIO()
        fieldnames = [
            "rx_iso",
            "seq",
            "source",
            "host",
            "stress_threads",
            "ipc_rtt_us",
            "p50_us",
            "p95_us",
            "p99_us",
            "jitter_us",
            "process_count",
            "thread_count",
            "send_blocked",
            "reply_blocked",
            "free_mem_kb",
            "deadline_miss",
        ]
        writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in self.session_records:
            writer.writerow(row)
        return buf.getvalue()

    def export_jsonl(self) -> str:
        return "\n".join(json.dumps(row, separators=(",", ":")) for row in self.session_records) + (
            "\n" if self.session_records else ""
        )

    def save_session_files(self, sessions_dir: Path) -> Tuple[int, Path, Path]:
        sessions_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
        csv_path = sessions_dir / f"qnx_pulse_{stamp}.csv"
        jsonl_path = sessions_dir / f"qnx_pulse_{stamp}.jsonl"
        csv_path.write_text(self.export_csv(), encoding="utf-8")
        jsonl_path.write_text(self.export_jsonl(), encoding="utf-8")
        return len(self.session_records), csv_path, jsonl_path
