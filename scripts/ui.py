#!/usr/bin/env python3
"""Zero-dependency on-demand local Web Dashboard for agent-offload (`offload.py ui`, v1.4).

Serves a single self-contained HTML/CSS/JS app over 127.0.0.1 using Python stdlib
`http.server`, backed directly by `~/.local/state/agent-offload/` JSON/JSONL files.
No build step, no resident daemon, no external network calls.
"""

from __future__ import annotations

import html
import http.server
import json
import os
import pathlib
import re
import secrets
import sys
import time
import urllib.parse
import webbrowser
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import audit  # noqa: E402
import backends  # noqa: E402
import budget  # noqa: E402
import jobs  # noqa: E402
import role_pool  # noqa: E402
import scenes  # noqa: E402

ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
_TURN_LINE_RE = re.compile(r"T(\d+)[^\d]*?([\d.]+)\s*(ms|s)", re.IGNORECASE)


def _safe_read_json(path: pathlib.Path) -> dict[str, Any]:
    try:
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
    except (OSError, ValueError):
        pass
    return {}


def _read_audit_events(audit_path: pathlib.Path) -> list[dict[str, Any]]:
    if not audit_path.exists():
        return []
    out: list[dict[str, Any]] = []
    try:
        for line in audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s:
                continue
            try:
                ev = json.loads(s)
                if isinstance(ev, dict):
                    out.append(ev)
            except ValueError:
                continue
    except OSError:
        return []
    return out


def _list_trace_files(log_dir: pathlib.Path, limit: int = 80) -> list[dict[str, Any]]:
    if not log_dir.exists() or not log_dir.is_dir():
        return []
    files = sorted(
        (p for p in log_dir.glob("*-trace-*.md") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )[:limit]
    out: list[dict[str, Any]] = []
    for p in files:
        try:
            st = p.stat()
            out.append({"name": p.name, "size": st.st_size, "mtime": st.st_mtime})
        except OSError:
            continue
    return out


def _read_trace_safe(log_dir: pathlib.Path, name: str) -> dict[str, Any] | None:
    """Safely read a trace/log file strictly inside log_dir (blocks path traversal)."""
    if not name or "/" in name or "\\" in name or ".." in name:
        return None
    base = log_dir.resolve()
    target = (base / name).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return None
    if not target.is_file():
        return None
    content = target.read_text(encoding="utf-8", errors="replace")
    # Collapse repeated tool lines for the same turn; keep max duration, sort by index.
    best_ms: dict[int, int] = {}
    for m in _TURN_LINE_RE.finditer(content):
        t_idx = int(m.group(1))
        val = float(m.group(2))
        unit = m.group(3).lower()
        ms = int(val if unit == "ms" else val * 1000)
        prev = best_ms.get(t_idx)
        if prev is None or ms > prev:
            best_ms[t_idx] = ms
    turns = [{"turn": f"T{idx}", "ms": best_ms[idx]} for idx in sorted(best_ms)]
    return {
        "name": target.name,
        "size": target.stat().st_size,
        "content": content[:60_000],
        "truncated": len(content) > 60_000,
        "turn_bars": turns[:40],
    }


def _mcp_snippets() -> dict[str, str]:
    plugin_root = pathlib.Path(__file__).resolve().parent.parent
    mcp_py = str(plugin_root / "scripts" / "mcp_server.py")
    guard_py = str(plugin_root / "scripts" / "pre_tool_guard.py")
    return {
        "antigravity": json.dumps(
            {
                "mcpServers": {
                    "agent-offload": {
                        "command": "python3",
                        "args": [mcp_py],
                    }
                }
            },
            indent=2,
        ),
        "claude_code": f"claude mcp add agent-offload -- python3 {mcp_py}",
        "codex": f'codex mcp add agent-offload -- python3 "{mcp_py}"',
        "claude_code_hook": json.dumps(
            {
                "hooks": {
                    "PreToolUse": [
                        {
                            "matcher": "Read|Edit|MultiEdit|Write|Bash|Agent|Task",
                            "hooks": [{"type": "command", "command": f"python3 {guard_py}", "timeout": 5}],
                        }
                    ]
                }
            },
            indent=2,
        ),
    }


def _cache_hit_pct(event: dict[str, Any]) -> float:
    """KV cache hit %: cache_read / (input + cache_read + cache_write), clamped to [0, 100]."""
    wt = event.get("worker_tokens")
    if not isinstance(wt, dict):
        wt = {}

    def _num(key: str) -> float:
        try:
            return float(wt.get(key) or 0)
        except (TypeError, ValueError):
            return 0.0

    denom = _num("input") + _num("cache_read") + _num("cache_write")
    pct = round(_num("cache_read") / denom * 100.0, 1) if denom > 0 else 0.0
    if pct < 0.0:
        return 0.0
    if pct > 100.0:
        return 100.0
    return pct


def collect_dashboard_snapshot(
    *,
    window: str = "all",
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    cwd: str | None = None,
    limit_events: int = 200,
) -> dict[str, Any]:
    """Build complete JSON snapshot for all 4 dashboard views."""
    import offload

    sdir = state_dir or offload.STATE_DIR
    ldir = log_dir or offload.LOG_DIR
    win = window if window in ("today", "7d", "all") else "all"

    audit_path = audit.resolve_audit_path(sdir)
    stats = audit.compute_stats(audit_path, window=win)
    raw_events = _read_audit_events(audit_path)
    cutoff = audit._window_cutoff(win, time.time())
    if cutoff is None:
        windowed_events = raw_events
    else:
        windowed_events = []
        for ev in raw_events:
            try:
                ev_ts = float(ev.get("ts") or 0)
            except (TypeError, ValueError):
                ev_ts = 0.0
            if ev_ts >= cutoff:
                windowed_events.append(ev)
    recent_events = list(reversed(windowed_events[-limit_events:]))
    for ev in recent_events:
        ev["cache_hit_pct"] = _cache_hit_pct(ev)

    cfg = backends.load_user_config()
    b_summary = budget.get_budget_summary(
        cfg,
        cwd=cwd or os.getcwd(),
        budget_path=budget.resolve_budget_path(sdir),
    )

    try:
        all_jobs = jobs.job_status(None)
        if not isinstance(all_jobs, list):
            all_jobs = []
    except Exception:
        all_jobs = []

    breaker = _safe_read_json(sdir / "breaker.json")
    rounds = _safe_read_json(sdir / "rounds.json")

    discovered = [b.to_dict() for b in backends.discover_backends()]
    for b in discovered:
        b["cold_start_note"] = backends.COLD_START_NOTES.get(b["name"], "")
        b["status"] = (
            "ready"
            if b["available"] and b.get("default_worker_model")
            else ("unbound" if b["available"] else "missing")
        )

    pools = {
        "worker": role_pool.get_role_pool("worker", cfg),
        "fast": role_pool.get_role_pool("fast", cfg),
        "review_pool": role_pool.get_role_pool("review_pool", cfg),
    }

    return {
        "window": win,
        "stats": stats,
        "budget": b_summary,
        "jobs": all_jobs,
        "events": recent_events,
        "traces": _list_trace_files(ldir),
        "backends": discovered,
        "role_pool": pools,
        "scenes": scenes.list_scenes_summary(cwd),
        "guardrails": {
            "breaker": breaker,
            "rounds": rounds,
            "state_dir": str(sdir),
            "audit_path": str(audit_path),
            "budget_path": str(budget.resolve_budget_path(sdir)),
        },
        "snippets": _mcp_snippets(),
    }


def reset_guardrail_state(
    target: str,
    *,
    state_dir: pathlib.Path | None = None,
    scope: str = "today",
) -> dict[str, Any]:
    """Reset breaker.json, rounds.json, or budget.json safely."""
    import offload

    sdir = state_dir or offload.STATE_DIR
    if target == "breaker":
        bf = sdir / "breaker.json"
        if bf.exists():
            bf.unlink()
        return {"ok": True, "target": "breaker", "cleared": True}
    if target == "rounds":
        rf = sdir / "rounds.json"
        if rf.exists():
            rf.unlink()
        return {"ok": True, "target": "rounds", "cleared": True}
    if target == "budget":
        return budget.reset_budget(scope=scope, budget_path=budget.resolve_budget_path(sdir))
    raise ValueError(f"Unknown reset target: {target!r}")


def render_dashboard_html(csrf_token: str) -> str:
    """Return the self-contained single-file HTML/CSS/JS dashboard."""
    tok = html.escape(csrf_token, quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>agent-offload · Local Audit Dashboard</title>
<style>
  :root {{
    --bg: #0b0f17; --panel: #121826; --panel2: #182032; --border: #253048;
    --text: #e6edf7; --muted: #8ea0bd; --accent: #60a5fa; --ok: #34d399;
    --warn: #fbbf24; --err: #f87171; --purple: #a78bfa; --mono: ui-monospace, SFMono-Regular, Menlo, monospace;
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: var(--bg); color: var(--text); font-size: 13px; line-height: 1.45; }}
  header {{ display: flex; justify-content: space-between; align-items: center; padding: 14px 22px; border-bottom: 1px solid var(--border); background: var(--panel); position: sticky; top: 0; z-index: 10; }}
  .brand {{ display: flex; align-items: center; gap: 10px; font-weight: 600; font-size: 15px; }}
  .badge {{ font-size: 11px; padding: 2px 8px; border-radius: 999px; background: var(--panel2); border: 1px solid var(--border); color: var(--muted); font-family: var(--mono); }}
  .controls {{ display: flex; gap: 8px; align-items: center; }}
  button, select, input {{ background: var(--panel2); color: var(--text); border: 1px solid var(--border); border-radius: 6px; padding: 5px 10px; font-size: 12px; cursor: pointer; }}
  button:hover {{ border-color: var(--accent); }}
  button.active {{ background: var(--accent); color: #08101c; border-color: var(--accent); font-weight: 600; }}
  button.danger {{ border-color: #7f1d1d; color: #fca5a5; }}
  button.danger:hover {{ background: #7f1d1d; color: #fff; }}
  main {{ max-width: 1320px; margin: 0 auto; padding: 18px 22px 48px; display: flex; flex-direction: column; gap: 18px; }}
  .strip {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; }}
  .kpi {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 14px; }}
  .kpi .lbl {{ color: var(--muted); font-size: 11px; text-transform: uppercase; letter-spacing: .04em; }}
  .kpi .val {{ font-size: 22px; font-weight: 700; margin-top: 4px; font-family: var(--mono); }}
  .kpi .sub {{ color: var(--muted); font-size: 11px; margin-top: 4px; }}
  .ok {{ color: var(--ok); }} .warn {{ color: var(--warn); }} .err {{ color: var(--err); }} .acc {{ color: var(--accent); }}
  .card {{ background: var(--panel); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }}
  .card-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; flex-wrap: wrap; gap: 8px; }}
  .card h2 {{ margin: 0; font-size: 14px; font-weight: 600; }}
  .tabs {{ display: flex; gap: 6px; border-bottom: 1px solid var(--border); padding-bottom: 10px; }}
  .grid-2 {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 14px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
  th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--border); vertical-align: top; }}
  th {{ color: var(--muted); font-weight: 500; font-size: 11px; text-transform: uppercase; }}
  tr:hover {{ background: rgba(96,165,250,0.05); }}
  .pill {{ display: inline-block; padding: 1px 7px; border-radius: 999px; font-size: 11px; font-family: var(--mono); border: 1px solid var(--border); }}
  .st-working {{ background: rgba(96,165,250,0.16); color: var(--accent); border-color: var(--accent); }}
  .st-completed, .st-ok {{ background: rgba(52,211,153,0.15); color: var(--ok); border-color: var(--ok); }}
  .st-needs_input, .st-escalated, .st-partial_timeout {{ background: rgba(251,191,36,0.15); color: var(--warn); border-color: var(--warn); }}
  .st-failed, .st-blocked, .st-interrupted, .st-stopped, .st-timeout {{ background: rgba(248,113,113,0.15); color: var(--err); border-color: var(--err); }}
  .bar-wrap {{ background: var(--panel2); border-radius: 6px; height: 8px; overflow: hidden; margin-top: 6px; }}
  .bar-fill {{ height: 100%; background: var(--accent); transition: width .25s ease; }}
  .bar-fill.warn {{ background: var(--warn); }}
  .bar-fill.err {{ background: var(--err); }}
  pre {{ background: #070b12; border: 1px solid var(--border); border-radius: 8px; padding: 10px; overflow: auto; max-height: 360px; font-family: var(--mono); font-size: 11.5px; white-space: pre-wrap; margin: 8px 0 0; }}
  .filters {{ display: flex; gap: 8px; flex-wrap: wrap; }}
  .turn-bars {{ display: flex; gap: 4px; align-items: flex-end; height: 42px; margin: 8px 0; }}
  .tbar {{ background: var(--accent); min-width: 14px; border-radius: 3px 3px 0 0; position: relative; }}
  .mono {{ font-family: var(--mono); }}
  .muted {{ color: var(--muted); }}
  .empty {{ color: var(--muted); padding: 16px 0; text-align: center; }}
</style>
</head>
<body>
<header>
  <div class="brand">
    <span>⚡ agent-offload</span>
    <span class="badge">v1.4 · 127.0.0.1 local-only</span>
  </div>
  <div class="controls">
    <button data-win="today" onclick="setWin('today')">Today</button>
    <button data-win="7d" onclick="setWin('7d')">7d</button>
    <button data-win="all" class="active" onclick="setWin('all')">All</button>
    <label style="display:flex;align-items:center;gap:4px;font-size:12px;color:var(--muted);">
      <input type="checkbox" id="autoPoll" checked /> Auto 3s
    </label>
    <button onclick="refresh()">Refresh</button>
  </div>
</header>
<main>
  <!-- 1. Savings & ROI Strip -->
  <section class="strip" id="kpiStrip"></section>

  <!-- 2. Live Async Job Board -->
  <section class="card">
    <div class="card-head">
      <h2>2. Live Async Job Board (6-State)</h2>
      <span class="muted mono" id="jobCount"></span>
    </div>
    <div id="jobsBody"></div>
    <div id="jobPreview" style="display:none;margin-top:10px;"></div>
  </section>

  <!-- 3. Audit Timeline & Trace Inspector -->
  <section class="card">
    <div class="card-head">
      <h2>3. Audit Timeline &amp; Trace Inspector</h2>
      <div class="filters">
        <select id="fRepo" onchange="renderEvents()"><option value="">All repos</option></select>
        <select id="fScene" onchange="renderEvents()"><option value="">All scenes</option></select>
        <select id="fBackend" onchange="renderEvents()"><option value="">All backends</option></select>
        <select id="fOutcome" onchange="renderEvents()"><option value="">All outcomes</option></select>
      </div>
    </div>
    <div id="eventsBody"></div>
    <div id="traceViewer" style="display:none;margin-top:12px;"></div>
  </section>

  <!-- 4. Backends & Guardrails Panel -->
  <section class="grid-2">
    <div class="card">
      <div class="card-head">
        <h2>4a. Backends, Role Pools &amp; Cold-Start</h2>
      </div>
      <div id="backendsBody"></div>
    </div>
    <div class="card">
      <div class="card-head">
        <h2>4b. Guardrails, Budget &amp; MCP Snippets</h2>
        <div class="controls">
          <button class="danger" onclick="doReset('breaker')">Reset Breaker</button>
          <button class="danger" onclick="doReset('rounds')">Reset Rounds</button>
          <button class="danger" onclick="doReset('budget')">Reset Today Budget</button>
        </div>
      </div>
      <div id="guardrailsBody"></div>
      <div id="snippetsBody" style="margin-top:12px;"></div>
    </div>
  </section>
</main>
<script>
const CSRF_TOKEN = "{tok}";
let curWin = "all";
let snap = null;

function esc(s) {{
  return String(s ?? "").replace(/[&<>"']/g, c => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}}[c]));
}}
function fmtTok(n) {{
  n = Number(n || 0);
  if (n >= 1e6) return (n / 1e6).toFixed(2) + "M";
  if (n >= 1e3) return (n / 1e3).toFixed(1) + "k";
  return String(n);
}}
function setWin(w) {{
  curWin = w;
  document.querySelectorAll("button[data-win]").forEach(b => b.classList.toggle("active", b.dataset.win === w));
  refresh();
}}
async function api(path, opts = {{}}) {{
  const headers = Object.assign({{"X-Offload-Token": CSRF_TOKEN}}, opts.headers || {{}});
  const res = await fetch(path, Object.assign({{}}, opts, {{headers}}));
  return res.json();
}}
async function refresh() {{
  try {{
    snap = await api("/api/overview?window=" + encodeURIComponent(curWin));
    renderKPIs();
    renderJobs();
    populateFilters();
    renderEvents();
    renderBackends();
    renderGuardrails();
  }} catch (err) {{
    console.error(err);
  }}
}}
function renderKPIs() {{
  const st = snap.stats || {{}};
  const bud = snap.budget || {{}};
  const daily = bud.daily || {{}};
  const limits = bud.limits || {{}};
  const gMap = st.guardrail_catches || {{}};
  const gCount = Object.values(gMap).reduce((a, b) => a + Number(b || 0), 0);
  const dailyCap = limits.daily_usd;
  const pct = dailyCap ? Math.min(100, Math.round((Number(daily.usd || 0) / dailyCap) * 100)) : 0;
  const barCls = pct >= 100 ? "err" : (pct >= 80 ? "warn" : "");
  document.getElementById("kpiStrip").innerHTML = `
    <div class="kpi"><div class="lbl">Brain Tokens Shielded</div><div class="val ok">${{fmtTok(st.total_shielded_tokens)}}</div><div class="sub">${{st.runs_total || 0}} runs (${{curWin}})</div></div>
    <div class="kpi"><div class="lbl">Est. USD Saved</div><div class="val ok">$${{Number(st.total_est_saved_usd || 0).toFixed(4)}}</div><div class="sub">Worker spent: $${{Number(st.total_worker_cost_usd || 0).toFixed(4)}}</div></div>
    <div class="kpi"><div class="lbl">Avg KV Cache Hit</div><div class="val acc">${{Number(st.kv_cache_hit_rate_pct || 0).toFixed(1)}}%</div><div class="sub">Fallbacks: ${{st.fallback_runs || 0}}</div></div>
    <div class="kpi"><div class="lbl">Guardrail Catches</div><div class="val warn">${{gCount}}</div><div class="sub">${{Object.entries(gMap).map(([k,v]) => k+":"+v).join(", ") || "clean"}}</div></div>
    <div class="kpi"><div class="lbl">Cross-CLI Today Spend</div><div class="val">$${{Number(daily.usd || 0).toFixed(4)}}</div><div class="sub">${{fmtTok(daily.tokens)}} tok · cap: ${{dailyCap ? "$"+dailyCap : "unlimited"}}</div>${{dailyCap ? `<div class="bar-wrap"><div class="bar-fill ${{barCls}}" style="width:${{pct}}%"></div></div>` : ""}}</div>
  `;
}}
function renderJobs() {{
  const list = snap.jobs || [];
  document.getElementById("jobCount").textContent = `${{list.length}} jobs`;
  if (!list.length) {{
    document.getElementById("jobsBody").innerHTML = `<div class="empty">No async jobs yet. Dispatch one via <code>offload_start</code>.</div>`;
    return;
  }}
  const rows = list.slice(0, 30).map(j => `
    <tr>
      <td class="mono">${{esc(j.job_id)}}</td>
      <td><span class="pill st-${{esc(j.status)}}">${{esc(j.status)}}</span></td>
      <td>${{esc(j.scene || "-")}}</td>
      <td class="mono">${{esc(j.pid || "-")}}</td>
      <td class="muted">${{esc(j.error || (j.partial ? "partial harvested" : ""))}}</td>
      <td>
        <button data-job-id="${{esc(j.job_id)}}" onclick="viewJob(this.dataset.jobId)">Brief</button>
        ${{j.status === "working" ? `<button class="danger" data-job-id="${{esc(j.job_id)}}" onclick="cancelJob(this.dataset.jobId)">Cancel</button>` : ""}}
      </td>
    </tr>`).join("");
  document.getElementById("jobsBody").innerHTML = `<table><thead><tr><th>Job ID</th><th>Status</th><th>Scene</th><th>PID</th><th>Note</th><th>Actions</th></tr></thead><tbody>${{rows}}</tbody></table>`;
}}
async function viewJob(id) {{
  const data = await api("/api/jobs/" + encodeURIComponent(id));
  const box = document.getElementById("jobPreview");
  box.style.display = "block";
  const text = (data.result && data.result.brain_text) || data.partial_text || data.error || JSON.stringify(data, null, 2);
  box.innerHTML = `<div class="card-head"><strong>Job ${{esc(id)}} (${{esc(data.status)}})</strong><button onclick="document.getElementById('jobPreview').style.display='none'">Close</button></div><pre>${{esc(text)}}</pre>`;
}}
async function cancelJob(id) {{
  await api("/api/jobs/" + encodeURIComponent(id) + "/cancel", {{method: "POST"}});
  refresh();
}}
function populateFilters() {{
  const evs = snap.events || [];
  const fill = (id, placeholder, vals) => {{
    const el = document.getElementById(id);
    const cur = el.value;
    const uniq = [...new Set(vals.filter(Boolean))].sort();
    el.innerHTML = `<option value="">${{placeholder}}</option>` + uniq.map(v => `<option value="${{esc(v)}}">${{esc(v)}}</option>`).join("");
    el.value = cur;
  }};
  fill("fRepo", "All repos", evs.map(e => e.cwd_name));
  fill("fScene", "All scenes", evs.map(e => e.scene));
  fill("fBackend", "All backends", evs.map(e => e.backend));
  fill("fOutcome", "All outcomes", evs.map(e => e.outcome));
}}
function renderEvents() {{
  const evs = (snap.events || []).filter(e =>
    (!document.getElementById("fRepo").value || e.cwd_name === document.getElementById("fRepo").value) &&
    (!document.getElementById("fScene").value || e.scene === document.getElementById("fScene").value) &&
    (!document.getElementById("fBackend").value || e.backend === document.getElementById("fBackend").value) &&
    (!document.getElementById("fOutcome").value || e.outcome === document.getElementById("fOutcome").value)
  );
  if (!evs.length) {{
    document.getElementById("eventsBody").innerHTML = `<div class="empty">No matching audit events.</div>`;
    return;
  }}
  const traces = (snap.traces || []).slice(0, 12);
  const rows = evs.slice(0, 60).map(e => {{
    const tok = (e.worker_tokens || {{}});
    const denom = (tok.input || 0) + (tok.cache_read || 0) + (tok.cache_write || 0);
    const cachePct = (e.cache_hit_pct != null)
      ? e.cache_hit_pct
      : (denom ? Math.min(100, Math.round(((tok.cache_read || 0) / denom) * 100)) : 0);
    const dt = new Date(e.ts_iso || (e.ts * 1000));
    const p2 = (n) => String(n).padStart(2, "0");
    const localTs = Number.isNaN(dt.getTime()) ? "" : `${{p2(dt.getMonth()+1)}}-${{p2(dt.getDate())}} ${{p2(dt.getHours())}}:${{p2(dt.getMinutes())}}:${{p2(dt.getSeconds())}}`;
    return `<tr>
      <td class="mono muted" title="${{esc(e.ts_iso || '')}}">${{esc(localTs)}}</td>
      <td>${{esc(e.cwd_name || "-")}}</td>
      <td><span class="pill">${{esc(e.scene || "-")}}</span></td>
      <td class="mono">${{esc(e.backend || "-")}} / ${{esc(e.model || "-")}}</td>
      <td><span class="pill st-${{esc(e.outcome)}}">${{esc(e.outcome || "-")}}</span></td>
      <td class="mono">${{e.duration_ms ? (e.duration_ms/1000).toFixed(1)+"s" : "-"}} · T${{e.turns || 0}}</td>
      <td class="mono">${{cachePct}}% · ${{fmtTok(e.shielded_tokens)}}</td>
      <td class="mono">$${{Number(e.worker_cost_usd || 0).toFixed(4)}}</td>
    </tr>`;
  }}).join("");
  const traceBtns = traces.length
    ? `<div style="margin-top:10px;display:flex;gap:6px;flex-wrap:wrap;align-items:center;"><span class="muted">Recent traces:</span>` +
      traces.map(t => `<button class="mono" data-trace="${{esc(t.name)}}" onclick="openTrace(this.dataset.trace)">${{esc(t.name)}}</button>`).join("") + `</div>`
    : "";
  document.getElementById("eventsBody").innerHTML = `<table><thead><tr><th>Time (Local)</th><th>Repo</th><th>Scene</th><th>Backend / Model</th><th>Outcome</th><th>Dur / Turns</th><th>Cache / Shielded</th><th>Cost</th></tr></thead><tbody>${{rows}}</tbody></table>` + traceBtns;
}}
async function openTrace(name) {{
  const data = await api("/api/trace?name=" + encodeURIComponent(name));
  const el = document.getElementById("traceViewer");
  el.style.display = "block";
  const bars = data.turn_bars || [];
  const maxMs = Math.max(1, ...bars.map(b => b.ms));
  const barHtml = bars.length
    ? `<div class="turn-bars">` + bars.map(b => `<div class="tbar" title="${{esc(b.turn)}}: ${{b.ms}}ms" style="height:${{Math.max(12, Math.round(b.ms/maxMs*100))}}%"></div>`).join("") + `</div>`
    : "";
  el.innerHTML = `<div class="card-head"><strong class="mono">${{esc(data.name)}}</strong><button onclick="document.getElementById('traceViewer').style.display='none'">Close</button></div>${{barHtml}}<pre>${{esc(data.content || data.error || "")}}</pre>`;
}}
function renderBackends() {{
  const list = snap.backends || [];
  const rows = list.map(b => {{
    const st = b.status || (b.available ? "ready" : "missing");
    const stCls = st === "ready" ? "st-ok" : (st === "unbound" ? "st-needs_input" : "st-failed");
    return `<tr>
    <td class="mono">${{esc(b.name)}}</td>
    <td><span class="pill ${{stCls}}">${{esc(st)}}</span></td>
    <td class="mono">${{esc(b.default_worker_model || '-')}}</td>
    <td class="muted">${{esc(b.cold_start_note || '')}}</td>
  </tr>`;
  }}).join("");
  const pools = snap.role_pool || {{}};
  const poolHtml = `<div style="margin-top:10px;" class="muted mono">worker_pool: ${{esc(JSON.stringify(pools.worker || []))}}<br/>review_pool: ${{esc(JSON.stringify(pools.review_pool || []))}}</div>`;
  document.getElementById("backendsBody").innerHTML = `<table><thead><tr><th>Backend</th><th>Status</th><th>Bound Worker</th><th>Cold-Start &amp; Guard Notes</th></tr></thead><tbody>${{rows}}</tbody></table>` + poolHtml;
}}
function renderGuardrails() {{
  const g = snap.guardrails || {{}};
  const sn = snap.snippets || {{}};
  document.getElementById("guardrailsBody").innerHTML = `
    <div class="muted mono">state_dir: ${{esc(g.state_dir)}}</div>
    <pre>breaker.json: ${{esc(JSON.stringify(g.breaker || {{}}, null, 2))}}

rounds.json: ${{esc(JSON.stringify(g.rounds || {{}}, null, 2))}}</pre>
  `;
  document.getElementById("snippetsBody").innerHTML = `
    <div style="display:flex;gap:6px;margin-bottom:6px;">
      <button onclick="showSnip('antigravity')">Antigravity MCP</button>
      <button onclick="showSnip('claude_code')">Claude Code MCP</button>
      <button onclick="showSnip('codex')">Codex MCP</button>
      <button onclick="showSnip('claude_code_hook')">Claude Code Hook</button>
    </div>
    <pre id="snipCode">${{esc(sn.antigravity || "")}}</pre>
  `;
}}
function showSnip(k) {{
  document.getElementById("snipCode").textContent = (snap.snippets || {{}})[k] || "";
}}
async function doReset(target) {{
  await api("/api/reset/" + encodeURIComponent(target), {{method: "POST"}});
  refresh();
}}
refresh();
setInterval(() => {{ if (document.getElementById("autoPoll").checked) refresh(); }}, 3000);
</script>
</body>
</html>
"""


def create_dashboard_server(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    state_dir: pathlib.Path | None = None,
    log_dir: pathlib.Path | None = None,
    cwd: str | None = None,
    csrf_token: str | None = None,
) -> tuple[http.server.ThreadingHTTPServer, str]:
    """Create a loopback-only local HTTP dashboard server (does not start serving yet)."""
    if host not in ALLOWED_LOOPBACK_HOSTS:
        raise ValueError(f"Dashboard host must be loopback ({sorted(ALLOWED_LOOPBACK_HOSTS)}), got {host!r}")
    token = csrf_token or secrets.token_hex(16)
    page_bytes = render_dashboard_html(token).encode("utf-8")

    class DashboardHandler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _send_json(self, code: int, payload: Any) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _require_csrf(self) -> bool:
            origin = self.headers.get("Origin", "").strip()
            if origin:
                parsed_origin = urllib.parse.urlparse(origin)
                if parsed_origin.hostname not in ALLOWED_LOOPBACK_HOSTS:
                    self._send_json(403, {"ok": False, "error": "invalid_origin"})
                    return False
            got = self.headers.get("X-Offload-Token", "")
            if not secrets.compare_digest(got, token):
                self._send_json(403, {"ok": False, "error": "invalid_csrf_token"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path in ("/", "/index.html"):
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(page_bytes)))
                self.end_headers()
                self.wfile.write(page_bytes)
                return

            if path == "/api/overview":
                win = (qs.get("window") or ["all"])[0]
                snap = collect_dashboard_snapshot(
                    window=win, state_dir=state_dir, log_dir=log_dir, cwd=cwd
                )
                self._send_json(200, snap)
                return

            if path == "/api/jobs":
                try:
                    self._send_json(200, jobs.job_status(None))
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/jobs/"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):]).strip("/")
                try:
                    self._send_json(200, jobs.job_result(job_id))
                except jobs.JobError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                return

            if path == "/api/trace":
                import offload

                name = (qs.get("name") or [""])[0]
                ldir = log_dir or offload.LOG_DIR
                res = _read_trace_safe(ldir, name)
                if res is None:
                    self._send_json(404, {"ok": False, "error": "trace_not_found"})
                else:
                    self._send_json(200, res)
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._require_csrf():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path.startswith("/api/jobs/") and path.endswith("/cancel"):
                job_id = urllib.parse.unquote(path[len("/api/jobs/"):-len("/cancel")]).strip("/")
                try:
                    view = jobs.cancel_job(job_id)
                    self._send_json(200, view)
                except jobs.JobError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                return

            if path.startswith("/api/reset/"):
                target = path[len("/api/reset/"):].strip("/")
                try:
                    res = reset_guardrail_state(target, state_dir=state_dir)
                    self._send_json(200, res)
                except ValueError as exc:
                    self._send_json(400, {"ok": False, "error": str(exc)})
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

    server = http.server.ThreadingHTTPServer((host, int(port)), DashboardHandler)
    return server, token


def serve_dashboard(
    *,
    host: str = "127.0.0.1",
    port: int = 8765,
    open_browser: bool = True,
    cwd: str | None = None,
) -> int:
    """Launch the on-demand local dashboard until Ctrl+C."""
    server, _token = create_dashboard_server(host=host, port=port, cwd=cwd)
    bound_host, bound_port = server.server_address[:2]
    url = f"http://{bound_host}:{bound_port}/"
    print(f"agent-offload local dashboard running at {url} (Ctrl+C to stop)", flush=True)
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard stopped.", flush=True)
    finally:
        server.server_close()
    return 0
