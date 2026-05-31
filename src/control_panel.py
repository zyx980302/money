import os
import sys
import threading
import time
from datetime import datetime, time as dt_time, timedelta

from flask import Flask, jsonify, request, Response

from config import get_auto_upload_check_minutes, get_ollama_model, get_threads
from publish_pipeline import publish_once
from cache import get_accounts


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG_PATH = os.path.join(ROOT_DIR, "output", "control_panel.log")


def append_log(message: str) -> None:
    os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(LOG_PATH, "a", encoding="utf-8") as file:
        file.write(f"[{timestamp}] {message}\n")


def parse_hhmm(value: str) -> dt_time:
    hour, minute = value.strip().split(":")
    return dt_time(hour=int(hour), minute=int(minute))


class ControlPanelManager:
    def __init__(self) -> None:
        render_threads = get_threads()
        self.lock = threading.Lock()
        self.state = {
            "running": False,
            "mode": "idle",
            "status": "Idle",
            "progress": 0,
            "current_step": "",
            "completed_runs": 0,
            "planned_runs": 0,
            "next_run_at": "",
            "active_account_id": "",
            "active_model": get_ollama_model() or "llama3.2",
            "window_start": "",
            "window_end": "",
            "interval_minutes": get_auto_upload_check_minutes(),
            "last_result": {},
            "logs": [],
            "stop_requested": False,
            "render_threads": render_threads,
            "cpu_count": os.cpu_count() or render_threads,
            "render_priority_mode": "Windows High Priority + Full CPU" if os.name == "nt" else "Full CPU",
        }
        self.worker_thread = None

    def _log(self, message: str) -> None:
        append_log(message)
        with self.lock:
            self.state["logs"] = ([message] + self.state["logs"])[:100]

    def _set_progress(self, progress: int, message: str) -> None:
        with self.lock:
            self.state["progress"] = progress
            self.state["current_step"] = message
            self.state["status"] = message
            logs = self.state.get("logs", [])
            if not logs or logs[0] != message:
                self.state["logs"] = ([message] + logs)[:100]

    def _set_state(self, **updates) -> None:
        with self.lock:
            self.state.update(updates)

    def snapshot(self) -> dict:
        with self.lock:
            return dict(self.state)

    def stop(self) -> None:
        self._set_state(stop_requested=True, mode="stopping", status="Stop requested...")
        self._log("Stop requested from control panel.")

    def _run_publish(self, account_id: str, model: str, batch_context: dict | None = None) -> dict:
        self._log("Starting one publish run.")
        self._log(
            f"Render performance mode: {self.state['render_priority_mode']} | "
            f"threads={self.state['render_threads']} / cpu={self.state['cpu_count']}"
        )
        result = publish_once(
            account_id=account_id,
            model=model,
            progress_callback=self._set_progress,
            cleanup_on_success=True,
            batch_context=batch_context or {},
        )
        self._set_state(last_result=result)
        if result.get("error"):
            self._log(f"Run failed: {result['error']}")
        else:
            self._log(
                f"Run succeeded. YouTube URL: {result.get('youtube_url', '') or '(no url captured)'}"
            )
        return result

    def start_run_now(self, account_id: str, model: str, count: int) -> bool:
        if self.worker_thread and self.worker_thread.is_alive():
            return False

        def worker():
            self._set_state(
                running=True,
                mode="run_now",
                status="Starting immediate publish run...",
                progress=0,
                current_step="Preparing...",
                completed_runs=0,
                planned_runs=count,
                active_account_id=account_id,
                active_model=model,
                stop_requested=False,
                next_run_at="",
                window_start="",
                window_end="",
            )
            try:
                batch_formats = []
                for index in range(count):
                    if self.snapshot()["stop_requested"]:
                        break
                    self._log(f"Immediate run {index + 1}/{count} started.")
                    result = self._run_publish(
                        account_id,
                        model,
                        batch_context={
                            "batch_mode": "run_now",
                            "batch_total": count,
                            "batch_index": index + 1,
                            "completed_formats": batch_formats,
                        },
                    )
                    self._set_state(completed_runs=index + 1)
                    if result.get("content_format"):
                        batch_formats.append(result["content_format"])
                    if result.get("error"):
                        break
                self._set_state(status="Immediate task finished.", progress=100, current_step="Done.")
            finally:
                self._set_state(running=False, mode="idle", stop_requested=False, next_run_at="")

        self.worker_thread = threading.Thread(target=worker, daemon=True)
        self.worker_thread.start()
        return True

    def start_interval_schedule(self, account_id: str, model: str, minutes: int, total_count: int) -> bool:
        if self.worker_thread and self.worker_thread.is_alive():
            return False

        def worker():
            self._set_state(
                running=True,
                mode="interval",
                status="Interval schedule active.",
                progress=0,
                current_step="Waiting for next run...",
                completed_runs=0,
                planned_runs=total_count,
                active_account_id=account_id,
                active_model=model,
                stop_requested=False,
                interval_minutes=minutes,
                window_start="",
                window_end="",
            )
            completed = 0
            try:
                while completed < total_count and not self.snapshot()["stop_requested"]:
                    next_run = datetime.now()
                    self._set_state(next_run_at=next_run.isoformat(timespec="seconds"))
                    result = self._run_publish(
                        account_id,
                        model,
                        batch_context={
                            "batch_mode": "interval",
                            "batch_total": total_count,
                            "batch_index": completed + 1,
                        },
                    )
                    completed += 1
                    self._set_state(completed_runs=completed)
                    if result.get("error"):
                        break
                    if completed >= total_count or self.snapshot()["stop_requested"]:
                        break
                    next_time = datetime.now().timestamp() + minutes * 60
                    self._set_state(
                        status="Waiting for next interval run...",
                        current_step="Waiting...",
                        progress=0,
                        next_run_at=datetime.fromtimestamp(next_time).isoformat(timespec="seconds"),
                    )
                    while time.time() < next_time:
                        if self.snapshot()["stop_requested"]:
                            break
                        time.sleep(1)
                self._set_state(status="Interval task finished.", progress=100, current_step="Done.")
            finally:
                self._set_state(running=False, mode="idle", stop_requested=False, next_run_at="")

        self.worker_thread = threading.Thread(target=worker, daemon=True)
        self.worker_thread.start()
        return True

    def start_window_schedule(self, account_id: str, model: str, start_hhmm: str, end_hhmm: str) -> bool:
        if self.worker_thread and self.worker_thread.is_alive():
            return False

        window_start = parse_hhmm(start_hhmm)
        window_end = parse_hhmm(end_hhmm)

        def resolve_window_bounds(now: datetime) -> tuple[datetime, datetime]:
            start_dt = datetime.combine(now.date(), window_start)
            end_dt = datetime.combine(now.date(), window_end)

            if window_end <= window_start:
                if now.time() < window_end:
                    start_dt = datetime.combine(now.date(), window_start) - timedelta(days=1)
                else:
                    end_dt += timedelta(days=1)

            return start_dt, end_dt

        def worker():
            self._set_state(
                running=True,
                mode="window",
                status="Window schedule active.",
                progress=0,
                current_step="Waiting for window...",
                completed_runs=0,
                planned_runs=0,
                active_account_id=account_id,
                active_model=model,
                stop_requested=False,
                window_start=start_hhmm,
                window_end=end_hhmm,
                next_run_at="",
            )
            completed = 0
            try:
                while not self.snapshot()["stop_requested"]:
                    now = datetime.now()
                    start_dt, end_dt = resolve_window_bounds(now)

                    if now < start_dt:
                        self._set_state(
                            status="Waiting for scheduled window...",
                            current_step="Waiting for window...",
                            progress=0,
                            next_run_at=start_dt.isoformat(timespec="seconds"),
                        )
                        time.sleep(15)
                        continue

                    if now > end_dt:
                        break

                    result = self._run_publish(
                        account_id,
                        model,
                        batch_context={
                            "batch_mode": "window",
                            "batch_index": completed + 1,
                        },
                    )
                    completed += 1
                    self._set_state(completed_runs=completed)
                    if result.get("error"):
                        time.sleep(30)
                    if datetime.now() > end_dt:
                        break
                    time.sleep(5)
                self._set_state(status="Window task finished.", progress=100, current_step="Done.")
            finally:
                self._set_state(running=False, mode="idle", stop_requested=False, next_run_at="")

        self.worker_thread = threading.Thread(target=worker, daemon=True)
        self.worker_thread.start()
        return True


manager = ControlPanelManager()
app = Flask(__name__)


def render_accounts_options() -> str:
    accounts = get_accounts("youtube")
    options = []
    for account in accounts:
        label = f"{account['nickname']} | {account['niche']}"
        options.append(f"<option value=\"{account['id']}\">{label}</option>")
    return "\n".join(options)


@app.get("/")
def index() -> Response:
    default_model = get_ollama_model() or "llama3.2"
    html = f"""
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>MoneyPrinterV2 Control Panel</title>
  <style>
    :root {{
      --bg: #f2efe8;
      --card: #fffaf0;
      --ink: #14213d;
      --accent: #c46a2b;
      --accent-2: #2a6f97;
      --border: #d8c7aa;
      --good: #2f7d32;
      --bad: #9f2d2d;
    }}
    body {{
      margin: 0;
      font-family: "Segoe UI", "Microsoft YaHei", sans-serif;
      background: linear-gradient(135deg, #efe7d6, #f8f5ee 45%, #e4ecf4);
      color: var(--ink);
    }}
    .wrap {{
      max-width: 1200px;
      margin: 0 auto;
      padding: 28px;
    }}
    h1 {{
      margin: 0 0 8px;
      font-size: 34px;
    }}
    .sub {{
      margin-bottom: 24px;
      color: #4d5a73;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
      gap: 18px;
    }}
    .card {{
      background: rgba(255,250,240,0.95);
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 18px;
      box-shadow: 0 14px 35px rgba(20,33,61,0.08);
    }}
    label {{
      display: block;
      margin-top: 10px;
      font-size: 14px;
      color: #4c5b6a;
    }}
    input, select, button {{
      width: 100%;
      box-sizing: border-box;
      margin-top: 6px;
      padding: 10px 12px;
      border-radius: 10px;
      border: 1px solid #c9bda8;
      font-size: 14px;
    }}
    button {{
      background: var(--accent);
      color: white;
      border: none;
      font-weight: 700;
      cursor: pointer;
    }}
    button.secondary {{
      background: var(--accent-2);
    }}
    button.danger {{
      background: var(--bad);
    }}
    .progress-bar {{
      height: 18px;
      background: #e6dcc8;
      border-radius: 999px;
      overflow: hidden;
      margin-top: 10px;
    }}
    .progress-fill {{
      height: 100%;
      width: 0%;
      background: linear-gradient(90deg, var(--accent), #d89b4e);
      transition: width .4s ease;
    }}
    .muted {{ color: #647184; font-size: 14px; }}
    .mono {{
      font-family: Consolas, "Courier New", monospace;
      white-space: pre-wrap;
      background: #f7f2e8;
      border-radius: 10px;
      padding: 12px;
      max-height: 340px;
      overflow: auto;
      font-size: 13px;
    }}
    .stat {{
      display: grid;
      grid-template-columns: 140px 1fr;
      gap: 8px;
      font-size: 14px;
      margin-top: 8px;
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>MoneyPrinterV2 Control Panel</h1>
    <div class="sub">直接控制发片、自动任务和定时窗口，并实时查看当前进度。</div>

    <div class="grid">
      <div class="card">
        <h3>全局设置</h3>
        <label>账号</label>
        <select id="account_id">{render_accounts_options()}</select>
        <label>模型</label>
        <input id="model" value="{default_model}">
        <button class="danger" onclick="stopJobs()">停止当前任务</button>
      </div>

      <div class="card">
        <h3>1. 立刻发视频</h3>
        <label>数量</label>
        <input id="run_now_count" type="number" min="1" value="1">
        <button onclick="postJson('/api/run-now', {{count: Number(val('run_now_count'))}})">开始立刻发</button>
      </div>

      <div class="card">
        <h3>2. 自动任务</h3>
        <label>每几分钟发一个</label>
        <input id="interval_minutes" type="number" min="1" value="{get_auto_upload_check_minutes()}">
        <label>一共发几条</label>
        <input id="interval_total" type="number" min="1" value="3">
        <button class="secondary" onclick="postJson('/api/schedule-interval', {{minutes: Number(val('interval_minutes')), total_count: Number(val('interval_total'))}})">启动自动任务</button>
      </div>

      <div class="card">
        <h3>3. 定时任务</h3>
        <label>开始时间</label>
        <input id="window_start" type="time" value="09:00">
        <label>结束时间</label>
        <input id="window_end" type="time" value="18:00">
        <button class="secondary" onclick="postJson('/api/schedule-window', {{start: val('window_start'), end: val('window_end')}})">启动定时窗口</button>
      </div>

      <div class="card">
        <h3>实时进度</h3>
        <div class="stat"><strong>状态</strong><span id="status_text">Idle</span></div>
        <div class="stat"><strong>模式</strong><span id="mode_text">idle</span></div>
        <div class="stat"><strong>当前步骤</strong><span id="step_text">-</span></div>
        <div class="stat"><strong>渲染模式</strong><span id="render_mode_text">-</span></div>
        <div class="stat"><strong>渲染线程</strong><span id="render_threads_text">-</span></div>
        <div class="stat"><strong>已完成</strong><span id="runs_text">0 / 0</span></div>
        <div class="stat"><strong>下次运行</strong><span id="next_text">-</span></div>
        <div class="stat"><strong>YouTube</strong><span id="yt_text">-</span></div>
        <div class="stat"><strong>TikTok</strong><span id="tt_text">-</span></div>
        <div class="progress-bar"><div id="progress_fill" class="progress-fill"></div></div>
        <div class="muted" id="progress_value">0%</div>
      </div>

      <div class="card">
        <h3>最新结果</h3>
        <div id="last_result" class="mono">No result yet.</div>
      </div>

      <div class="card">
        <h3>运行日志</h3>
        <div id="logs" class="mono">No logs yet.</div>
      </div>
    </div>
  </div>

  <script>
    function val(id) {{ return document.getElementById(id).value; }}
    function payloadBase() {{
      return {{
        account_id: val('account_id'),
        model: val('model')
      }};
    }}
    async function postJson(url, body) {{
      const merged = Object.assign(payloadBase(), body);
      const res = await fetch(url, {{
        method: 'POST',
        headers: {{ 'Content-Type': 'application/json' }},
        body: JSON.stringify(merged)
      }});
      const data = await res.json();
      if (!data.ok) {{
        alert(data.message || '操作失败');
      }}
      refresh();
    }}
    async function stopJobs() {{
      const res = await fetch('/api/stop', {{ method: 'POST' }});
      const data = await res.json();
      if (!data.ok) {{
        alert(data.message || '停止失败');
      }}
      refresh();
    }}
    async function refresh() {{
      const res = await fetch('/api/status');
      const data = await res.json();
      document.getElementById('status_text').textContent = data.status || 'Idle';
      document.getElementById('mode_text').textContent = data.mode || 'idle';
      document.getElementById('step_text').textContent = data.current_step || '-';
      document.getElementById('render_mode_text').textContent = data.render_priority_mode || '-';
      document.getElementById('render_threads_text').textContent = `${{data.render_threads || '-'}} / ${{data.cpu_count || '-'}}`;
      document.getElementById('runs_text').textContent = `${{data.completed_runs || 0}} / ${{data.planned_runs || 0}}`;
      document.getElementById('next_text').textContent = data.next_run_at || '-';
      document.getElementById('yt_text').textContent = data.last_result?.youtube_url || (data.last_result?.youtube_ok ? 'Uploaded' : '-');
      document.getElementById('tt_text').textContent = data.last_result?.tiktok_ok ? 'Uploaded' : '-';
      document.getElementById('progress_fill').style.width = `${{data.progress || 0}}%`;
      document.getElementById('progress_value').textContent = `${{data.progress || 0}}%`;
      document.getElementById('last_result').textContent = JSON.stringify(data.last_result || {{}}, null, 2);
      document.getElementById('logs').textContent = (data.logs || []).join('\\n');
    }}
    refresh();
    setInterval(refresh, 2000);
  </script>
</body>
</html>
"""
    return Response(html, mimetype="text/html")


@app.get("/api/status")
def status() -> Response:
    return jsonify(manager.snapshot())


@app.post("/api/run-now")
def run_now() -> Response:
    payload = request.get_json(force=True)
    ok = manager.start_run_now(
        account_id=payload["account_id"],
        model=payload.get("model") or (get_ollama_model() or "llama3.2"),
        count=max(1, int(payload.get("count", 1))),
    )
    return jsonify({"ok": ok, "message": "" if ok else "已有任务在运行，请先停止当前任务。"})


@app.post("/api/schedule-interval")
def schedule_interval() -> Response:
    payload = request.get_json(force=True)
    ok = manager.start_interval_schedule(
        account_id=payload["account_id"],
        model=payload.get("model") or (get_ollama_model() or "llama3.2"),
        minutes=max(1, int(payload.get("minutes", get_auto_upload_check_minutes()))),
        total_count=max(1, int(payload.get("total_count", 1))),
    )
    return jsonify({"ok": ok, "message": "" if ok else "已有任务在运行，请先停止当前任务。"})


@app.post("/api/schedule-window")
def schedule_window() -> Response:
    payload = request.get_json(force=True)
    ok = manager.start_window_schedule(
        account_id=payload["account_id"],
        model=payload.get("model") or (get_ollama_model() or "llama3.2"),
        start_hhmm=payload["start"],
        end_hhmm=payload["end"],
    )
    return jsonify({"ok": ok, "message": "" if ok else "已有任务在运行，请先停止当前任务。"})


@app.post("/api/stop")
def stop() -> Response:
    manager.stop()
    return jsonify({"ok": True})


def main() -> int:
    port = int(os.environ.get("MONEYPRINTER_PANEL_PORT", "8787"))
    append_log("Control panel started.")
    app.run(host="127.0.0.1", port=port, debug=False, use_reloader=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
