import json
import sys
from pathlib import Path

import pytest

# Allow importing host-collector modules cleanly
COLLECTOR_DIR = Path(__file__).resolve().parent.parent / "host-collector"
sys.path.insert(0, str(COLLECTOR_DIR))

from models import TelemetryPacket, WatchdogConfig  # noqa: E402
from stats_engine import StatsEngine, percentile  # noqa: E402


def make_pkt(seq: int, rtt: float, send: int = 0, reply: int = 1, source: str = "qnx-real") -> TelemetryPacket:
    return TelemetryPacket(
        seq=seq,
        timestamp_us=1_700_000_000_000_000 + seq * 250_000,
        uptime_ms=seq * 250,
        source=source,
        host="qnx-8.0.0-x86pc",
        ipc_rtt_us=rtt,
        process_count=10,
        thread_count=71,
        chancons=66,
        fdcons=38,
        free_mem_kb=445000,
        threads_by_state={
            "RUNNING": 2,
            "READY": 1,
            "SEND": send,
            "RECEIVE": 32,
            "REPLY": reply,
        },
    )


def test_percentile_math() -> None:
    vals = [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0, 80.0, 90.0, 100.0]
    assert percentile(vals, 50) == 55.0
    assert percentile(vals, 99) == 99.1
    assert percentile([42.5], 99) == 42.5
    assert percentile([], 50) == 0.0


def test_sliding_window_percentiles_and_jitter() -> None:
    eng = StatsEngine(window_size=10)
    rtts = [100.0, 120.0, 100.0, 140.0, 100.0]
    for idx, rtt in enumerate(rtts, start=1):
        eng.ingest_packet(make_pkt(idx, rtt), now_mono=100.0 + idx)

    st = eng.compute_stats(now_mono=105.5)
    assert st["window_samples"] == 5
    assert st["p50_us"] == 100.0
    assert st["min_us"] == 100.0
    assert st["max_us"] == 140.0
    # Consecutive deltas: |120-100|=20, |100-120|=20, |140-100|=40, |100-140|=40 -> mean = 30.0
    assert st["jitter_us"] == pytest.approx(30.0, abs=0.01)
    assert st["link_status"] == "LIVE"


def test_sequence_loss_out_of_order_and_restart_reset() -> None:
    eng = StatsEngine(window_size=50)
    for seq in [1, 2, 3, 6, 4, 7, 8]:
        eng.ingest_packet(make_pkt(seq, 80.0), now_mono=10.0 + seq)

    st = eng.compute_stats(now_mono=18.5)
    assert st["packets_received"] == 7
    assert st["packets_lost"] == 2  # seq 4 and 5 missed when 6 arrived
    assert st["packets_out_of_order"] == 1  # seq 4 arrived late
    assert st["last_seq"] == 8

    # Agent restarts at seq=1 after max_seq > 5 -> resets loss/window cleanly
    eng.ingest_packet(make_pkt(1, 55.0), now_mono=20.0)
    st_after = eng.compute_stats(now_mono=20.1)
    assert st_after["last_seq"] == 1
    assert st_after["packets_lost"] == 0
    assert st_after["packets_out_of_order"] == 0
    assert st_after["window_samples"] == 1


def test_deadline_watchdog_and_ipc_contention_detection() -> None:
    cfg = WatchdogConfig(
        deadline_us=250.0,
        jitter_budget_us=100.0,
        ipc_blocked_threshold=4,
        ipc_blocked_streak=3,
    )
    eng = StatsEngine(window_size=20, watchdog=cfg)

    # Normal samples
    for seq in range(1, 5):
        eng.ingest_packet(make_pkt(seq, 100.0, send=0, reply=1), now_mono=100.0 + seq)
    assert eng.deadline_misses == 0
    assert eng.ipc_contention_events == 0

    # Spike above 2x deadline -> critical DEADLINE_MISS
    res = eng.ingest_packet(make_pkt(5, 620.0, send=3, reply=2), now_mono=105.0)
    assert eng.deadline_misses == 1
    kinds = [e["kind"] for e in res["new_anomalies"]]
    assert "DEADLINE_MISS" in kinds
    miss_evt = next(e for e in res["new_anomalies"] if e["kind"] == "DEADLINE_MISS")
    assert miss_evt["severity"] == "critical"

    # Two more samples with SEND+REPLY >= 4 -> triggers IPC_CONTENTION on streak == 3
    eng.ingest_packet(make_pkt(6, 110.0, send=3, reply=2), now_mono=106.0)
    res7 = eng.ingest_packet(make_pkt(7, 115.0, send=4, reply=1), now_mono=107.0)
    assert eng.ipc_contention_events == 1
    assert any(e["kind"] == "IPC_CONTENTION" for e in res7["new_anomalies"])


def test_malformed_json_and_csv_jsonl_export(tmp_path: Path) -> None:
    eng = StatsEngine(window_size=10)
    assert eng.ingest_raw(b"{not-valid-json") is None
    assert eng.ingest_raw(json.dumps({"seq": -1}).encode()) is None
    assert eng.packets_malformed == 2

    eng.ingest_packet(make_pkt(1, 95.5), now_mono=10.0, now_wall_ms=1700000000000)
    eng.ingest_packet(make_pkt(2, 105.5), now_mono=11.0, now_wall_ms=1700000000250)

    csv_text = eng.export_csv()
    lines = [ln for ln in csv_text.strip().splitlines() if ln]
    assert len(lines) == 3  # header + 2 rows
    assert "ipc_rtt_us" in lines[0]

    jsonl_text = eng.export_jsonl()
    jlines = [json.loads(ln) for ln in jsonl_text.strip().splitlines()]
    assert len(jlines) == 2
    assert jlines[1]["ipc_rtt_us"] == 105.5

    rows, csv_path, jsonl_path = eng.save_session_files(tmp_path)
    assert rows == 2
    assert csv_path.exists()
    assert jsonl_path.exists()
