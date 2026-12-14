from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class ProcessEntry(BaseModel):
    pid: int
    name: str
    threads: int = 0
    prio: int = 0
    policy: str = "OTHER"


class TelemetryPacket(BaseModel):
    seq: int = Field(..., ge=0)
    timestamp_us: int = Field(default=0, ge=0)
    uptime_ms: int = Field(default=0, ge=0)
    source: str = "unknown"
    host: str = "unknown"
    stress_threads: int = Field(default=0, ge=0)
    ipc_rtt_us: float = Field(..., ge=0.0)
    process_count: int = Field(default=0, ge=0)
    thread_count: int = Field(default=0, ge=0)
    chancons: int = Field(default=0, ge=0)
    fdcons: int = Field(default=0, ge=0)
    free_mem_kb: int = Field(default=0, ge=0)
    threads_by_state: Dict[str, int] = Field(default_factory=dict)
    top_processes: List[ProcessEntry] = Field(default_factory=list)


class WatchdogConfig(BaseModel):
    deadline_us: float = Field(default=500.0, gt=0.0, description="Max allowed IPC RTT in microseconds")
    jitter_budget_us: float = Field(default=200.0, gt=0.0, description="Max allowed IPC jitter in microseconds")
    ipc_blocked_threshold: int = Field(default=4, ge=1, description="Combined SEND+REPLY thread threshold")
    ipc_blocked_streak: int = Field(default=3, ge=1, description="Consecutive packets above threshold to alert")


class AnomalyEvent(BaseModel):
    id: int
    seq: int
    timestamp_ms: int
    kind: str  # DEADLINE_MISS | JITTER_BREACH | IPC_CONTENTION
    severity: str  # warning | critical
    metric: str
    value: float
    threshold: float
    message: str


class ExportResult(BaseModel):
    rows: int
    csv_path: str
    jsonl_path: str
    saved_at_iso: Optional[str] = None
