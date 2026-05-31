import sys
import json
from pathlib import Path

from status import *
from cache import get_accounts, update_account
from config import get_verbose
from classes.Tts import TTS
from classes.Twitter import Twitter
from classes.YouTube import YouTube
from classes.TikTok import TikTok
from llm_provider import select_model


def load_next_queued_post(account: dict) -> str | None:
    """
    Returns the next queued X post for the account and advances the cursor.

    Args:
        account (dict): Cached twitter account

    Returns:
        post (str | None): Next queued post or None when unavailable
    """
    queue_file = account.get("content_queue_file", "").strip()
    if not queue_file:
        return None

    queue_path = Path(queue_file)
    if not queue_path.exists():
        warning(f"Content queue file not found: {queue_path}", False)
        return None

    with queue_path.open("r", encoding="utf-8") as file:
        payload = json.load(file)

    posts = payload.get("posts", [])
    if not posts:
        warning(f"No queued X posts found in {queue_path}", False)
        return None

    cursor = int(account.get("content_queue_index", 0))
    normalized_cursor = cursor % len(posts)
    next_post = posts[normalized_cursor]

    update_account(
        "twitter",
        account["id"],
        {"content_queue_index": (normalized_cursor + 1) % len(posts)},
    )
    account["content_queue_index"] = (normalized_cursor + 1) % len(posts)
    return next_post

def main():
    """Main function to post content to Twitter or upload videos to YouTube.

    This function determines its operation based on command-line arguments:
    - If the purpose is "twitter", it initializes a Twitter account and posts a message.
    - If the purpose is "youtube", it initializes a YouTube account, generates a video with TTS, and uploads it.

    Command-line arguments:
        sys.argv[1]: A string indicating the purpose, either "twitter" or "youtube".
        sys.argv[2]: A string representing the account UUID.

    The function also handles verbose output based on user settings and reports success or errors as appropriate.

    Args:
        None. The function uses command-line arguments accessed via sys.argv.

    Returns:
        None. The function performs operations based on the purpose and account UUID and does not return any value."""
    purpose = str(sys.argv[1])
    account_id = str(sys.argv[2])
    model = str(sys.argv[3]) if len(sys.argv) > 3 else None

    if model:
        select_model(model)
    else:
        error("No Ollama model specified. Pass model name as third argument.")
        sys.exit(1)

    verbose = get_verbose()

    if purpose == "twitter":
        accounts = get_accounts("twitter")

        if not account_id:
            error("Account UUID cannot be empty.")

        for acc in accounts:
            if acc["id"] == account_id:
                if verbose:
                    info("Initializing Twitter...")
                twitter = Twitter(
                    acc["id"],
                    acc["nickname"],
                    acc["firefox_profile"],
                    acc["topic"]
                )
                queued_post = load_next_queued_post(acc)
                twitter.post(queued_post)
                if verbose:
                    success("Done posting.")
                break
    elif purpose == "youtube":
        tts = TTS()

        accounts = get_accounts("youtube")

        if not account_id:
            error("Account UUID cannot be empty.")

        for acc in accounts:
            if acc["id"] == account_id:
                if verbose:
                    info("Initializing YouTube...")
                youtube = YouTube(
                    acc["id"],
                    acc["nickname"],
                    acc["firefox_profile"],
                    acc["niche"],
                    acc["language"]
                )
                if verbose:
                    info("Step 1/2: Generating long video...")
                try:
                    video_path = youtube.generate_video(tts)
                except Exception as exc:
                    error(f"Video generation failed: {exc}")
                    sys.exit(1)
                success(f'Generated video at "{video_path}"')
                if verbose and getattr(youtube, "output_copies", None):
                    for copied_path in youtube.output_copies:
                        info(f'Stable copy saved at "{copied_path}"', False)
                if verbose and getattr(youtube, "marketing_files", None):
                    for marketing_file in youtube.marketing_files:
                        info(f'Marketing asset saved at "{marketing_file}"', False)

                if verbose:
                    info("Step 2/2: Uploading video...")
                uploaded = youtube.upload_video()
                if uploaded:
                    if verbose:
                        success("Uploaded video.")
                    tiktok = TikTok(acc["nickname"], acc["firefox_profile"])
                    tiktok_caption = (
                        f"{youtube.metadata.get('title', '')}\n\n"
                        f"{youtube.metadata.get('description', '')}"
                    ).strip()
                    tiktok_uploaded = tiktok.upload_video(youtube.video_path, tiktok_caption)
                    if not tiktok_uploaded:
                        error("TikTok upload failed. Generated MP4 was kept locally.")
                        sys.exit(1)
                    youtube.cleanup_generated_assets()
                else:
                    error("Video upload failed. Generated MP4 was kept locally.")
                    sys.exit(1)
                break
    else:
        error("Invalid Purpose, exiting...")
        sys.exit(1)

if __name__ == "__main__":
    main()
