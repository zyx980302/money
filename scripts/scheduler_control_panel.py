import locale
import subprocess
import sys
import tkinter as tk
from pathlib import Path
from tkinter import messagebox

ROOT_DIR = Path(__file__).resolve().parents[1]
MANAGE_SCRIPT = ROOT_DIR / "scripts" / "manage_scheduler.py"
LOGS_DIR = ROOT_DIR / "output" / "marketing" / "logs"
CONTENT_DIR = ROOT_DIR / "output" / "marketing"


def run_manage_command(*args: str) -> str:
    command = [sys.executable, str(MANAGE_SCRIPT), *args]
    preferred_encoding = locale.getpreferredencoding(False) or "gb18030"
    result = subprocess.run(
        command,
        cwd=str(ROOT_DIR),
        capture_output=True,
        text=True,
        encoding=preferred_encoding,
        errors="replace",
    )
    output = (result.stdout or "").strip()
    error = (result.stderr or "").strip()
    return output or error or "没有返回内容。"


def run_manage_command_in_terminal(*args: str) -> None:
    command_parts = [sys.executable, str(MANAGE_SCRIPT), *args]
    quoted_command = subprocess.list2cmdline(command_parts)
    terminal_command = f"{quoted_command} & echo. & echo 任务已结束，按任意键关闭窗口... & pause >nul"
    subprocess.Popen(
        ["cmd.exe", "/d", "/k", terminal_command],
        cwd=str(ROOT_DIR),
        creationflags=subprocess.CREATE_NEW_CONSOLE,
    )


def open_folder(path: Path) -> None:
    subprocess.Popen(["explorer", str(path)])


def refresh_status() -> None:
    status_box.delete("1.0", tk.END)
    status_box.insert(tk.END, run_manage_command("status"))
    message_var.set("状态已刷新。")


def start_scheduler() -> None:
    message_var.set(run_manage_command("start"))
    refresh_status()


def stop_scheduler() -> None:
    message_var.set(run_manage_command("stop"))
    refresh_status()


def post_now() -> None:
    message_var.set("已打开短文发送终端，请查看新弹出的窗口。")
    run_manage_command_in_terminal("post-now")


def post_article_now() -> None:
    message_var.set("已打开长文发送终端，请查看新弹出的窗口。")
    run_manage_command_in_terminal("post-article-now")


def set_schedule(times: str) -> None:
    if not times.strip():
        messagebox.showwarning("提示", "请输入时间，例如 09:00,15:00,21:00")
        return
    message_var.set(run_manage_command("set-times", times.strip()))
    refresh_status()


app = tk.Tk()
app.title("Jackfinance 自动发文控制面板")
app.geometry("780x640")
app.resizable(False, False)

status_box = tk.Text(app, width=88, height=16, font=("Consolas", 10))
status_box.place(x=20, y=20)

times_label = tk.Label(
    app,
    text="自定义发文时间（HH:MM,HH:MM,HH:MM）",
    font=("Microsoft YaHei", 10),
)
times_label.place(x=20, y=330)

times_entry = tk.Entry(app, width=28, font=("Consolas", 11))
times_entry.insert(0, "09:00,15:00,21:00")
times_entry.place(x=290, y=330)

buttons = [
    ("刷新状态", 20, 380, lambda: refresh_status()),
    ("启动自动发文", 170, 380, lambda: start_scheduler()),
    ("停止自动发文", 320, 380, lambda: stop_scheduler()),
    ("设为 09/15/21", 470, 380, lambda: set_schedule("09:00,15:00,21:00")),
    ("设为 09/21", 20, 430, lambda: set_schedule("09:00,21:00")),
    ("使用自定义时间", 170, 430, lambda: set_schedule(times_entry.get())),
    ("打开日志文件夹", 320, 430, lambda: open_folder(LOGS_DIR)),
    ("打开内容池", 470, 430, lambda: open_folder(CONTENT_DIR)),
    ("立刻发文", 20, 480, lambda: post_now()),
    ("立刻发长文（专用）", 170, 480, lambda: post_article_now()),
]

for text, x, y, action in buttons:
    tk.Button(app, text=text, width=14, height=2, command=action).place(x=x, y=y)

message_var = tk.StringVar(value="准备就绪。")
message_label = tk.Label(app, textvariable=message_var, anchor="w", font=("Microsoft YaHei", 10))
message_label.place(x=20, y=585, width=720, height=25)

refresh_status()
app.mainloop()
