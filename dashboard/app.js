(() => {
  const MAX_POINTS = 120;
  const STATE_COLORS = {
    RUNNING: "#22c55e",
    READY: "#38bdf8",
    SEND: "#f59e0b",
    RECEIVE: "#60a5fa",
    REPLY: "#2dd4bf",
    NANOSLEEP: "#a78bfa",
    MUTEX: "#fb7185",
    CONDVAR: "#f472b6",
    SEM: "#818cf8",
    SIGWAITINFO: "#94a3b8",
    INTR: "#facc15",
    OTHER: "#64748b",
  };

  let points = [];
  let paused = false;
  let ws = null;
  let reconnectDelayMs = 1000;
  let pollTimer = null;
  let lastStats = null;
  let watchdogSeeded = false;

  const $ = (id) => document.getElementById(id);
  const canvas = $("latency-chart");
  const ctx = canvas.getContext("2d");

  function showToast(msg) {
    const el = $("toast");
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), 3200);
  }

  $("pause-btn").addEventListener("click", () => {
    paused = !paused;
    $("pause-btn").textContent = paused ? "Resume" : "Pause";
    if (!paused) drawChart();
  });

  $("apply-watchdog-btn").addEventListener("click", async () => {
    const deadline_us = parseFloat($("input-deadline").value);
    const jitter_budget_us = parseFloat($("input-jitter").value);
    if (!Number.isFinite(deadline_us) || deadline_us <= 0 || !Number.isFinite(jitter_budget_us) || jitter_budget_us <= 0) {
      showToast("Invalid SLA threshold values");
      return;
    }
    try {
      const res = await fetch("/watchdog", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          deadline_us,
          jitter_budget_us,
          ipc_blocked_threshold: lastStats?.watchdog?.ipc_blocked_threshold ?? 4,
          ipc_blocked_streak: lastStats?.watchdog?.ipc_blocked_streak ?? 3,
        }),
      });
      if (res.ok) {
        showToast(`SLA updated: deadline=${deadline_us}µs, jitter=${jitter_budget_us}µs`);
      }
    } catch (_err) {
      showToast("Failed to update watchdog");
    }
  });

  $("save-session-btn").addEventListener("click", async () => {
    try {
      const res = await fetch("/export/save", { method: "POST" });
      if (res.ok) {
        const data = await res.json();
        showToast(`Saved ${data.rows} rows to sessions/`);
      }
    } catch (_err) {
      showToast("Failed to save session");
    }
  });

  function setPill(el, text, cls) {
    el.textContent = text;
    el.className = `pill ${cls}`;
  }

  function formatNum(v, digits = 2) {
    return typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "--";
  }

  function escapeHtml(s) {
    return s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function updateUI(payload) {
    if (!payload || !payload.stats) return;
    const stats = payload.stats;
    const latest = payload.latest;
    lastStats = stats;

    // Seed watchdog inputs once from server config
    if (!watchdogSeeded && stats.watchdog) {
      watchdogSeeded = true;
      $("input-deadline").value = stats.watchdog.deadline_us;
      $("input-jitter").value = stats.watchdog.jitter_budget_us;
    }

    // Header badges
    const src = (stats.source || "none").toUpperCase();
    setPill(
      $("source-badge"),
      `SOURCE: ${src}`,
      src === "QNX-REAL" ? "pill-real" : src === "QNX-SIM" ? "pill-subtle" : "pill-muted"
    );
    setPill($("host-badge"), `HOST: ${stats.host || "--"}`, "pill-muted");

    const stressEl = $("stress-badge");
    if (stats.stress_threads && stats.stress_threads > 0) {
      stressEl.style.display = "inline-flex";
      setPill(stressEl, `STRESS: ${stats.stress_threads}T`, "pill-stale");
    } else {
      stressEl.style.display = "none";
    }

    const link = stats.link_status || "WAITING";
    const linkCls =
      link === "LIVE" ? "pill-live" : link === "STALE" ? "pill-stale" : link === "OFFLINE" ? "pill-offline" : "pill-waiting";
    setPill($("udp-badge"), `UDP: ${link}`, linkCls);

    // Watchdog banner
    const bar = $("watchdog-bar");
    if (stats.alert_active) {
      bar.className = "watchdog-bar watchdog-alert";
      $("watchdog-title").textContent = "SLA / DEADLINE WATCHDOG: ANOMALY DETECTED";
    } else {
      bar.className = "watchdog-bar watchdog-nominal";
      $("watchdog-title").textContent = "SLA / DEADLINE WATCHDOG: NOMINAL";
    }
    $("watchdog-summary").textContent =
      `${stats.deadline_misses ?? 0} deadline misses · ${stats.jitter_breaches ?? 0} jitter breaches · ${stats.ipc_contention_events ?? 0} IPC contentions`;
    $("session-rows-badge").textContent = `Session: ${stats.session_rows ?? 0} rows`;

    // KPIs
    const liveRtt = latest && typeof latest.ipc_rtt_us === "number" ? latest.ipc_rtt_us : null;
    $("kpi-rtt").innerHTML = `${liveRtt !== null ? liveRtt.toFixed(2) : "--"}<span class="unit">µs</span>`;
    $("kpi-rtt-range").textContent = `Min ${formatNum(stats.min_us)} / Max ${formatNum(stats.max_us)} µs`;

    $("kpi-p50").innerHTML = `${formatNum(stats.p50_us)}<span class="unit">µs</span>`;
    $("kpi-window").textContent = `Window: ${stats.window_samples} / ${stats.window_capacity} samples`;

    $("kpi-p99").innerHTML = `${formatNum(stats.p99_us)}<span class="unit">µs</span>`;
    $("kpi-mean").textContent = `Mean: ${formatNum(stats.mean_us)} µs | P95: ${formatNum(stats.p95_us)} µs`;

    $("kpi-jitter").innerHTML = `${formatNum(stats.jitter_us)}<span class="unit">µs</span>`;
    $("kpi-seq").textContent = `Seq: ${stats.last_seq ?? "--"} | Loss: ${stats.packets_lost} (${formatNum(stats.loss_rate_pct)}%)`;

    // Thread states & processes
    $("threads-summary").textContent = `${stats.process_count} processes · ${stats.thread_count} threads`;
    const freeMb = stats.free_mem_kb ? (stats.free_mem_kb / 1024).toFixed(1) : "--";
    $("mem-badge").textContent = `Free RAM: ${freeMb} MB`;
    $("conns-badge").textContent = `ChanConns: ${stats.chancons ?? "--"} · FDConns: ${stats.fdcons ?? "--"}`;

    renderThreadStates(stats.threads_by_state || {}, stats.thread_count || 0);
    renderProcesses(stats.top_processes || []);
    if (Array.isArray(payload.anomalies)) {
      renderAnomalies(payload.anomalies);
    }

    // Diagnostics
    $("diag-rx").textContent = String(stats.packets_received ?? 0);
    $("diag-lost").textContent = String(stats.packets_lost ?? 0);
    $("diag-ooo").textContent = String(stats.packets_out_of_order ?? 0);
    $("diag-loss-pct").textContent = `${formatNum(stats.loss_rate_pct)}%`;
    $("diag-seq").textContent = stats.last_seq != null ? String(stats.last_seq) : "--";
    $("diag-age").textContent = stats.last_seen_age_ms != null ? `${stats.last_seen_age_ms} ms` : "--";
    $("diag-remote").textContent = stats.remote_addr || "--";

    // Chart data
    if (Array.isArray(payload.history) && payload.history.length > 0) {
      points = payload.history.slice(-MAX_POINTS);
    } else if (latest && typeof latest.ipc_rtt_us === "number") {
      const lastPt = points[points.length - 1];
      const deadline = stats.watchdog?.deadline_us ?? 500;
      if (!lastPt || lastPt.seq !== latest.seq) {
        points.push({
          seq: latest.seq,
          ipc_rtt_us: latest.ipc_rtt_us,
          rx_ms: stats.last_rx_wall_ms || Date.now(),
          deadline_miss: latest.ipc_rtt_us > deadline,
        });
        if (points.length > MAX_POINTS) {
          points.shift();
        }
      }
    }

    if (!paused) {
      drawChart();
    }
  }

  function renderAnomalies(events) {
    const container = $("anomaly-list");
    if (!events || events.length === 0) {
      container.innerHTML = `<div class="empty-hint">No deadline misses or anomalies detected.</div>`;
      return;
    }
    container.innerHTML = events
      .slice(0, 15)
      .map((e) => {
        const t = new Date(e.timestamp_ms).toLocaleTimeString();
        const sevCls = e.severity === "critical" ? "sev-critical" : "sev-warning";
        return `
          <div class="anomaly-row ${sevCls}">
            <span class="anomaly-kind">${escapeHtml(e.kind)}</span>
            <span class="anomaly-time">${t} · seq #${e.seq}</span>
            <span class="anomaly-msg">${escapeHtml(e.message)}</span>
          </div>
        `;
      })
      .join("");
  }

  function renderThreadStates(statesMap, totalThreads) {
    const container = $("thread-states-list");
    const entries = Object.entries(statesMap);
    if (entries.length === 0) {
      container.innerHTML = `<div class="empty-hint">Waiting for QNX telemetry packets on UDP :9876…</div>`;
      return;
    }
    const denom = Math.max(1, totalThreads);
    entries.sort((a, b) => b[1] - a[1]);
    container.innerHTML = entries
      .map(([name, count]) => {
        const pct = Math.min(100, (count / denom) * 100);
        const color = STATE_COLORS[name] || "#64748b";
        return `
          <div class="state-row">
            <span class="state-name">${name}</span>
            <div class="state-bar-bg">
              <div class="state-bar-fill" style="width:${pct.toFixed(1)}%;background:${color}"></div>
            </div>
            <span class="state-count">${count}</span>
          </div>
        `;
      })
      .join("");
  }

  function renderProcesses(procs) {
    const tbody = $("procs-tbody");
    if (!procs || procs.length === 0) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty-cell">No process data yet</td></tr>`;
      return;
    }
    const sorted = [...procs].sort((a, b) => (b.threads || 0) - (a.threads || 0));
    tbody.innerHTML = sorted
      .map((p) => {
        const pol = String(p.policy || "OTHER").toUpperCase();
        const polCls = pol === "FIFO" ? "policy-fifo" : pol === "RR" ? "policy-rr" : "policy-other";
        return `
        <tr>
          <td>${p.pid}</td>
          <td>${escapeHtml(String(p.name || "unknown"))}</td>
          <td>${p.threads}</td>
          <td>${p.prio}</td>
          <td><span class="policy-badge ${polCls}">${escapeHtml(pol)}</span></td>
        </tr>
      `;
      })
      .join("");
  }

  function drawChart() {
    const rect = canvas.getBoundingClientRect();
    if (rect.width === 0 || rect.height === 0) return;

    const dpr = window.devicePixelRatio || 1;
    canvas.width = Math.round(rect.width * dpr);
    canvas.height = Math.round(rect.height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const w = rect.width;
    const h = rect.height;
    const pad = { top: 18, right: 16, bottom: 26, left: 54 };
    const plotW = w - pad.left - pad.right;
    const plotH = h - pad.top - pad.bottom;

    ctx.clearRect(0, 0, w, h);

    if (points.length === 0) {
      ctx.fillStyle = "#8b9bb4";
      ctx.font = "13px Inter, sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("Waiting for live IPC latency samples…", w / 2, h / 2);
      return;
    }

    const rtts = points.map((p) => p.ipc_rtt_us);
    const p50 = lastStats ? lastStats.p50_us : 0;
    const p99 = lastStats ? lastStats.p99_us : 0;
    const sla = lastStats?.watchdog?.deadline_us ?? 500;
    const maxVal = Math.max(50, ...rtts, p99, sla) * 1.12;
    const minVal = 0;

    const yFor = (val) => pad.top + plotH - ((val - minVal) / (maxVal - minVal)) * plotH;
    const xFor = (idx) =>
      points.length === 1 ? pad.left + plotW : pad.left + (idx / (points.length - 1)) * plotW;

    // Grid lines
    ctx.strokeStyle = "rgba(255, 255, 255, 0.06)";
    ctx.lineWidth = 1;
    ctx.fillStyle = "#8b9bb4";
    ctx.font = "11px ui-monospace, monospace";
    ctx.textAlign = "right";
    for (let i = 0; i <= 4; i++) {
      const val = minVal + ((maxVal - minVal) * i) / 4;
      const y = yFor(val);
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(w - pad.right, y);
      ctx.stroke();
      ctx.fillText(`${val.toFixed(0)}µs`, pad.left - 8, y + 4);
    }

    const drawGuide = (val, color, dash = [5, 5]) => {
      if (!val || val <= 0) return;
      const y = yFor(val);
      ctx.save();
      ctx.strokeStyle = color;
      ctx.setLineDash(dash);
      ctx.lineWidth = 1.3;
      ctx.beginPath();
      ctx.moveTo(pad.left, y);
      ctx.lineTo(w - pad.right, y);
      ctx.stroke();
      ctx.restore();
    };
    drawGuide(p50, "rgba(34, 197, 94, 0.7)");
    drawGuide(p99, "rgba(245, 158, 11, 0.75)");
    drawGuide(sla, "rgba(239, 68, 68, 0.85)", [3, 3]);

    // Area fill
    const grad = ctx.createLinearGradient(0, pad.top, 0, pad.top + plotH);
    grad.addColorStop(0, "rgba(56, 189, 248, 0.28)");
    grad.addColorStop(1, "rgba(56, 189, 248, 0.0)");

    ctx.beginPath();
    points.forEach((pt, idx) => {
      const x = xFor(idx);
      const y = yFor(pt.ipc_rtt_us);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.lineTo(xFor(points.length - 1), pad.top + plotH);
    ctx.lineTo(xFor(0), pad.top + plotH);
    ctx.closePath();
    ctx.fillStyle = grad;
    ctx.fill();

    // Main RTT curve
    ctx.beginPath();
    points.forEach((pt, idx) => {
      const x = xFor(idx);
      const y = yFor(pt.ipc_rtt_us);
      if (idx === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    ctx.strokeStyle = "#38bdf8";
    ctx.lineWidth = 2;
    ctx.stroke();

    // Highlight deadline-miss points in red
    points.forEach((pt, idx) => {
      if (pt.ipc_rtt_us > sla) {
        ctx.beginPath();
        ctx.arc(xFor(idx), yFor(pt.ipc_rtt_us), 4.0, 0, Math.PI * 2);
        ctx.fillStyle = "#ef4444";
        ctx.fill();
      }
    });

    // Latest point
    const lastIdx = points.length - 1;
    ctx.beginPath();
    ctx.arc(xFor(lastIdx), yFor(points[lastIdx].ipc_rtt_us), 3.8, 0, Math.PI * 2);
    ctx.fillStyle = points[lastIdx].ipc_rtt_us > sla ? "#ef4444" : "#7dd3fc";
    ctx.fill();

    // X-axis sequence labels
    ctx.fillStyle = "#8b9bb4";
    ctx.textAlign = "left";
    ctx.fillText(`#${points[0].seq ?? ""}`, pad.left, h - 6);
    ctx.textAlign = "right";
    ctx.fillText(`#${points[lastIdx].seq ?? ""}`, w - pad.right, h - 6);
  }

  function startFallbackPolling() {
    if (pollTimer) return;
    pollTimer = setInterval(async () => {
      try {
        const res = await fetch("/latest", { cache: "no-store" });
        if (res.ok) updateUI(await res.json());
      } catch (_err) {}
    }, 1000);
  }

  function stopFallbackPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function connectWS() {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const url = `${proto}://${location.host}/ws`;
    setPill($("ws-badge"), "WS: CONNECTING", "pill-muted");

    ws = new WebSocket(url);

    ws.onopen = () => {
      reconnectDelayMs = 1000;
      stopFallbackPolling();
      setPill($("ws-badge"), "WS: LIVE", "pill-live");
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === "telemetry") updateUI(data);
      } catch (_err) {}
    };

    ws.onclose = () => {
      setPill($("ws-badge"), "WS: POLLING FALLBACK", "pill-stale");
      startFallbackPolling();
      setTimeout(connectWS, reconnectDelayMs);
      reconnectDelayMs = Math.min(8000, reconnectDelayMs * 1.5);
    };

    ws.onerror = () => ws.close();
  }

  window.addEventListener("resize", () => {
    if (!paused) drawChart();
  });

  fetch("/stats")
    .then((r) => (r.ok ? r.json() : null))
    .then((data) => {
      if (data && data.stats) {
        updateUI({
          stats: data.stats,
          history: data.history || [],
          anomalies: data.anomalies || [],
          latest: null,
        });
      }
    })
    .catch(() => {})
    .finally(connectWS);
})();
