import os
import sys
import time
import subprocess
from pathlib import Path

import schedule

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
LOG_DIR = ROOT_DIR / "output" / "marketing" / "logs"
PID_FILE = LOG_DIR / "scheduler.pid"

if str(SRC_DIR) not in sys.path:
    sys.path.append(str(SRC_DIR))

from cache import get_accounts
from config import get_ollama_model
from status import info, warning, error, success


def build_twitter_job(account: dict):
    def job() -> None:
        post_type = (account.get("scheduler_post_type") or "post").strip().lower()

        if post_type == "article":
            command = [
                sys.executable,
                str(ROOT_DIR / "scripts" / "manage_scheduler.py"),
                "post-article-now",
            ]
            info(f"Running scheduled X article for {account['nickname']}...", False)
        else:
            model_name = account.get("scheduler_model") or get_ollama_model()
            if not model_name:
                error(f"No model configured for scheduler account {account['nickname']}.")
                return

            command = [
                sys.executable,
                str(SRC_DIR / "cron.py"),
                "twitter",
                account["id"],
                model_name,
            ]
            info(f"Running scheduled X post for {account['nickname']}...", False)

        result = subprocess.run(command, cwd=str(ROOT_DIR))
        if result.returncode == 0:
            success(f"Scheduled X {post_type} completed for {account['nickname']}.")
        else:
            error(
                f"Scheduled X {post_type} failed for {account['nickname']} with code {result.returncode}."
            )

    return job


def schedule_twitter_accounts() -> int:
    scheduled_jobs = 0
    accounts = get_accounts("twitter")

    for account in accounts:
        if not account.get("scheduler_enabled", False):
            continue

        schedule_times = account.get("schedule_times", [])
        if not schedule_times:
            warning(
                f"No schedule_times configured for twitter account {account['nickname']}. Skipping.",
                False,
            )
            continue

        job = build_twitter_job(account)
        for schedule_time in schedule_times:
            schedule.every().day.at(schedule_time).do(job)
            scheduled_jobs += 1
            info(
                f"Scheduled {account['nickname']} to post on X every day at {schedule_time}.",
                False,
            )

    return scheduled_jobs


def main() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    schedule.clear()
    job_count = schedule_twitter_accounts()

    if job_count == 0:
        warning("No scheduler jobs were registered. Service will exit.", False)
        if PID_FILE.exists():
            PID_FILE.unlink()
        return

    success(f"Scheduler service started with {job_count} daily X jobs.")

    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
        while True:
            schedule.run_pending()
            time.sleep(15)
    finally:
        if PID_FILE.exists():
            PID_FILE.unlink()


if __name__ == "__main__":
    main()
