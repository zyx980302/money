import json
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"

if str(SRC_DIR) not in sys.path:
    sys.path.append(str(SRC_DIR))

from cache import get_accounts
from classes.Twitter import Twitter
from llm_provider import select_model


def load_posts(queue_path: Path) -> list[str]:
    with queue_path.open("r", encoding="utf-8") as file:
        payload = json.load(file)
    return payload.get("posts", [])


def main() -> None:
    account_id = sys.argv[1]
    queue_file = Path(sys.argv[2])
    model_name = sys.argv[3]
    send_count = int(sys.argv[4]) if len(sys.argv) > 4 else 1
    delay_seconds = int(sys.argv[5]) if len(sys.argv) > 5 else 10

    posts = load_posts(queue_file)[:send_count]
    if not posts:
        raise ValueError(f"No posts found in queue file: {queue_file}")

    accounts = get_accounts("twitter")
    account = next((acc for acc in accounts if acc["id"] == account_id), None)
    if account is None:
        raise ValueError(f"Twitter account not found: {account_id}")

    select_model(model_name)

    for index, post in enumerate(posts, start=1):
        twitter = Twitter(
            account["id"],
            account["nickname"],
            account["firefox_profile"],
            account["topic"],
        )
        twitter.post(post)
        if index < len(posts):
            time.sleep(delay_seconds)


if __name__ == "__main__":
    main()
