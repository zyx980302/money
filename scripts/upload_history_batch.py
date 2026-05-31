import argparse
import os
import sys
import time

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_DIR = os.path.join(ROOT_DIR, "src")
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from cache import get_accounts
from classes.TikTok import TikTok
from classes.Tts import TTS
from classes.YouTube import YouTube
from config import get_batch_history_upload_count, get_ollama_model
from llm_provider import select_model
from status import error, info, success


def main() -> int:
    parser = argparse.ArgumentParser(description="Batch generate and upload history long videos.")
    parser.add_argument("--account-id", required=True, help="YouTube account UUID from .mp/youtube.json")
    parser.add_argument("--count", type=int, default=get_batch_history_upload_count(), help="How many videos to upload")
    parser.add_argument("--model", default=get_ollama_model() or "llama3.2", help="Ollama model name")
    parser.add_argument("--sleep-seconds", type=int, default=10, help="Pause between uploads")
    args = parser.parse_args()

    select_model(args.model)
    accounts = get_accounts("youtube")
    account = next((acc for acc in accounts if acc["id"] == args.account_id), None)
    if account is None:
        error(f"YouTube account not found: {args.account_id}")
        return 1

    tts = TTS()
    uploaded_urls = []

    for index in range(args.count):
        info(f"Batch run {index + 1}/{args.count}: generating history video...")
        youtube = YouTube(
            account["id"],
            account["nickname"],
            account["firefox_profile"],
            account["niche"],
            account["language"],
        )

        try:
            video_path = youtube.generate_video(tts)
            success(f'Generated history video at "{video_path}"')
            uploaded = youtube.upload_video()
            if not uploaded:
                error("Upload failed for this batch item. Stopping batch early.")
                return 1

            uploaded_urls.append(youtube.uploaded_video_url)
            success(f"Uploaded history video: {youtube.uploaded_video_url}")

            tiktok = TikTok(account["nickname"], account["firefox_profile"])
            tiktok_caption = (
                f"{youtube.metadata.get('title', '')}\n\n"
                f"{youtube.metadata.get('description', '')}"
            ).strip()
            tiktok_uploaded = tiktok.upload_video(youtube.video_path, tiktok_caption)
            if not tiktok_uploaded:
                error("TikTok upload failed for this batch item. Stopping batch early.")
                return 1
            youtube.cleanup_generated_assets()

            if index < args.count - 1:
                info(f"Sleeping {args.sleep_seconds}s before next upload...")
                time.sleep(args.sleep_seconds)
        except Exception as exc:
            error(f"Batch upload failed on item {index + 1}: {exc}")
            return 1

    info("Batch upload completed. Uploaded URLs:", False)
    for url in uploaded_urls:
        success(url, False)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
