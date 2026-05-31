import os
import traceback
from datetime import datetime
from typing import Callable, Optional

from cache import get_accounts
from classes.TikTok import TikTok
from classes.Tts import TTS
from classes.YouTube import YouTube
from config import assert_folder_structure
from llm_provider import select_model


ProgressCallback = Optional[Callable[[int, str], None]]


def _emit(callback: ProgressCallback, progress: int, message: str) -> None:
    if callback is not None:
        callback(progress, message)


def publish_once(
    account_id: str,
    model: str,
    progress_callback: ProgressCallback = None,
    cleanup_on_success: bool = True,
    batch_context: dict | None = None,
) -> dict:
    """
    Runs one full long-video publish attempt and returns structured results for UI/schedulers.
    """
    assert_folder_structure()
    select_model(model)
    accounts = get_accounts("youtube")
    account = next((acc for acc in accounts if acc["id"] == account_id), None)
    if account is None:
        raise RuntimeError(f"YouTube account not found: {account_id}")

    _emit(progress_callback, 5, "Initializing account and TTS...")
    tts = TTS()
    youtube = YouTube(
        account["id"],
        account["nickname"],
        account["firefox_profile"],
        account["niche"],
        account["language"],
        progress_callback=progress_callback,
        batch_context=batch_context,
    )

    result = {
        "account_id": account_id,
        "nickname": account["nickname"],
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "video_path": "",
        "content_format": "",
        "youtube_url": "",
        "title": "",
        "description": "",
        "strategy_files": [],
        "youtube_ok": False,
        "tiktok_ok": False,
        "cleanup": "kept",
        "error": "",
        "traceback": "",
    }

    try:
        _emit(progress_callback, 25, "Generating channel-optimized video assets...")
        video_path = youtube.generate_video(tts)
        result["video_path"] = video_path
        result["content_format"] = getattr(youtube, "content_format", "long")
        result["title"] = youtube.metadata.get("title", "")
        result["description"] = youtube.metadata.get("description", "")
        result["strategy_files"] = getattr(youtube, "strategy_files", [])

        _emit(progress_callback, 65, "Uploading to YouTube...")
        youtube_ok = youtube.upload_video()
        result["youtube_ok"] = youtube_ok
        result["youtube_url"] = getattr(youtube, "uploaded_video_url", "")
        if not youtube_ok:
            raise RuntimeError("YouTube upload failed.")

        _emit(progress_callback, 82, "Uploading to TikTok...")
        caption = f"{result['title']}\n\n{result['description']}".strip()
        tiktok = TikTok(account["nickname"], account["firefox_profile"])
        tiktok_ok = tiktok.upload_video(youtube.video_path, caption)
        result["tiktok_ok"] = tiktok_ok
        if not tiktok_ok:
            raise RuntimeError("TikTok upload failed.")

        if cleanup_on_success:
            youtube.cleanup_generated_assets()
            result["cleanup"] = "done"

        _emit(progress_callback, 100, "Both platforms uploaded successfully.")
        result["finished_at"] = datetime.now().isoformat(timespec="seconds")
        return result
    except Exception as exc:
        result["error"] = str(exc)
        result["traceback"] = traceback.format_exc()
        result["finished_at"] = datetime.now().isoformat(timespec="seconds")
        _emit(progress_callback, 100, f"Failed: {exc}")
        return result
