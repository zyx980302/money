import argparse
import os
import sys
import traceback
from datetime import datetime

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from cache import get_accounts
from classes.TikTok import TikTok
from classes.Tts import TTS
from classes.YouTube import YouTube
from config import get_auto_upload_check_minutes, get_ollama_model
from llm_provider import select_model
from status import error, info, success, warning


def append_log(message: str) -> None:
    log_dir = os.path.join(ROOT_DIR, "output")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "auto_publish.log")
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(log_path, "a", encoding="utf-8") as file:
        file.write(f"[{timestamp}] {message}\n")


def is_quota_like_error(message: str) -> bool:
    message = (message or "").lower()
    return any(
        marker in message
        for marker in (
            "429",
            "resource_exhausted",
            "quota",
            "too many requests",
            "rate limit",
            "billing details",
            "0 usable images",
        )
    )


def run_once(account_id: str, model: str) -> int:
    select_model(model)
    accounts = get_accounts("youtube")
    account = next((acc for acc in accounts if acc["id"] == account_id), None)
    if account is None:
        error(f"YouTube account not found: {account_id}")
        append_log(f"Account not found: {account_id}")
        return 1

    tts = TTS()
    youtube = YouTube(
        account["id"],
        account["nickname"],
        account["firefox_profile"],
        account["niche"],
        account["language"],
    )

    try:
        info("Auto publish check: trying to generate the next video...", False)
        append_log("Auto publish check started.")
        video_path = youtube.generate_video(tts)
        append_log(f"Generated video at {video_path}")

        youtube_ok = youtube.upload_video()
        if not youtube_ok:
            append_log("YouTube upload failed. Local files were kept.")
            return 2

        caption = (
            f"{youtube.metadata.get('title', '')}\n\n"
            f"{youtube.metadata.get('description', '')}"
        ).strip()
        tiktok = TikTok(account["nickname"], account["firefox_profile"])
        tiktok_ok = tiktok.upload_video(youtube.video_path, caption)
        if not tiktok_ok:
            append_log("TikTok upload failed. Local files were kept.")
            return 3

        youtube.cleanup_generated_assets()
        append_log(
            f"Upload succeeded on both platforms. YouTube URL: {getattr(youtube, 'uploaded_video_url', '')}"
        )
        success("Auto publish succeeded on both YouTube and TikTok.", False)
        return 0
    except Exception as exc:
        error_text = str(exc)
        trace_text = traceback.format_exc()
        if is_quota_like_error(error_text) or is_quota_like_error(trace_text):
            warning(
                "Auto publish check detected an active Gemini/Nano Banana quota limit. "
                "This run will stop quietly and retry on the next scheduled check.",
                False,
            )
            append_log(f"Quota still active: {error_text}")
            return 0

        append_log(f"Auto publish run failed: {error_text}\n{trace_text}")
        error(f"Auto publish run failed: {error_text}")
        return 4


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Attempt one automatic long-video publish run and exit cleanly if quota is still blocked."
    )
    parser.add_argument("--account-id", help="YouTube account UUID from .mp/youtube.json")
    parser.add_argument(
        "--model",
        default=get_ollama_model() or "llama3.2",
        help="LLM model name used for topic/script generation",
    )
    parser.add_argument(
        "--print-next-check",
        action="store_true",
        help="Print the recommended minutes until the next automatic check",
    )
    args = parser.parse_args()

    accounts = get_accounts("youtube")
    account_id = args.account_id or (accounts[0]["id"] if accounts else "")
    if not account_id:
        error("No YouTube account found for automatic publishing.")
        append_log("No YouTube account found for automatic publishing.")
        return 1

    exit_code = run_once(account_id, args.model)
    if args.print_next_check:
        minutes = get_auto_upload_check_minutes()
        info(f"Recommended next automatic check interval: {minutes} minutes.", False)
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
