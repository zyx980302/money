import json
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import quote_plus
from uuid import uuid4

import requests

ROOT_DIR = Path(__file__).resolve().parents[1]
SRC_DIR = ROOT_DIR / "src"
LOG_DIR = ROOT_DIR / "output" / "marketing" / "logs"
PID_FILE = LOG_DIR / "scheduler.pid"
SERVICE_SCRIPT = ROOT_DIR / "scripts" / "run_scheduler_service.py"
TMP_IMAGE_DIR = ROOT_DIR / ".mp" / "article_images"

if str(SRC_DIR) not in sys.path:
    sys.path.append(str(SRC_DIR))

from cache import get_accounts, update_account
from classes.Twitter import Twitter
from classes.YouTube import YouTube
from config import (
    get_gemini_api_key,
    get_twitter_language,
    get_wan_image_api_key,
    get_wan_image_base_url,
    get_wan_image_model,
    get_wan_image_size,
)

ARTICLE_TOPIC_FAMILIES = [
    "how to understand stocks like a business owner",
    "how beginners should read earnings and guidance",
    "when to use covered calls and what the trade-off is",
    "when cash-secured puts make sense and how to reduce risk",
    "how the wheel strategy really works in practice",
    "how to think about protective puts and collars",
    "how to choose between buying options and selling options",
    "how implied volatility changes option strategy choice",
    "how to think about Bitcoin using liquidity and ETF flows",
    "how to compare Bitcoin and Ethereum without hype",
    "how rates, inflation, and liquidity affect markets",
    "how beginners should size positions and avoid blow-ups",
    "how to use options around earnings without gambling",
    "how to think about sector rotation and ETF exposure",
]

GEMINI_ARTICLE_MODELS = [
    "gemini-2.5-pro",
    "gemini-2.5-flash",
]

GEMINI_POST_MODELS = [
    "gemini-2.5-pro",
    "gemini-2.5-flash",
]

HOT_TOPIC_SEARCHES = [
    "oil prices markets",
    "gold prices markets",
    "S&P 500 markets",
    "Nasdaq markets",
    "Federal Reserve markets",
    "Middle East markets oil",
    "Iran markets oil",
    "Bitcoin markets",
]


def split_article_into_paragraphs(text: str) -> list[str]:
    paragraphs = []
    for block in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        stripped = block.strip()
        if stripped:
            paragraphs.append(stripped)
    return paragraphs


def read_pid() -> int | None:
    if not PID_FILE.exists():
        return None
    raw = PID_FILE.read_text(encoding="utf-8").strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def process_is_running(pid: int) -> bool:
    result = subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"Get-Process -Id {pid} -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id",
        ],
        capture_output=True,
        text=True,
    )
    return str(pid) in result.stdout


def get_enabled_twitter_accounts() -> list[dict]:
    return [acc for acc in get_accounts("twitter") if acc.get("scheduler_enabled")]


def get_status_text() -> str:
    pid = read_pid()
    enabled_accounts = get_enabled_twitter_accounts()
    lines = []

    if pid and process_is_running(pid):
        lines.append(f"调度状态：运行中（PID {pid}）")
    else:
        lines.append("调度状态：已停止")

    if not enabled_accounts:
        lines.append("已启用自动发文的 X 账号：0 个")
        return "\n".join(lines)

    for account in enabled_accounts:
        lines.append(f"账号：{account['nickname']}")
        lines.append(f"发文时间：{', '.join(account.get('schedule_times', []))}")
        lines.append(f"发文类型：{account.get('scheduler_post_type', 'post')}")
        lines.append(f"内容池：{account.get('content_queue_file', '')}")
        lines.append(f"下一条短帖序号：{account.get('content_queue_index', 0)}")
        lines.append(f"下一篇长文备份序号：{account.get('article_queue_index', 0)}")
        lines.append(f"长文生成轮换序号：{account.get('article_generation_index', 0)}")

    return "\n".join(lines)


def print_status() -> None:
    print(get_status_text())


def start_scheduler() -> None:
    pid = read_pid()
    if pid and process_is_running(pid):
        print(f"调度已经在运行（PID {pid}）。")
        return

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out_log = LOG_DIR / "scheduler_stdout.log"
    err_log = LOG_DIR / "scheduler_stderr.log"

    process = subprocess.Popen(
        [sys.executable, str(SERVICE_SCRIPT)],
        cwd=str(ROOT_DIR),
        stdout=out_log.open("a", encoding="utf-8"),
        stderr=err_log.open("a", encoding="utf-8"),
    )
    print(f"已启动调度进程 {process.pid}。")


def stop_scheduler() -> None:
    pid = read_pid()
    if not pid:
        print("调度当前没有运行。")
        return

    if not process_is_running(pid):
        print("检测到 PID 文件，但调度进程已经不在运行。")
        PID_FILE.unlink(missing_ok=True)
        return

    subprocess.run(
        [
            "powershell",
            "-NoProfile",
            "-Command",
            f"Stop-Process -Id {pid} -Force",
        ],
        check=False,
    )
    PID_FILE.unlink(missing_ok=True)
    print(f"已停止调度进程 {pid}。")


def set_times(times_csv: str) -> None:
    times = [item.strip() for item in times_csv.split(",") if item.strip()]
    if not times:
        raise ValueError("请至少提供一个 HH:MM 格式的时间。")

    updated = 0
    for account in get_accounts("twitter"):
        if account.get("scheduler_enabled"):
            update_account("twitter", account["id"], {"schedule_times": times})
            print(f"已更新 {account['nickname']} 的发文时间：{', '.join(times)}")
            updated += 1

    if updated == 0:
        print("没有找到已启用自动发文的 X 账号。")


def choose_next_article_family(account: dict) -> str:
    cursor = int(account.get("article_generation_index", 0))
    normalized_cursor = cursor % len(ARTICLE_TOPIC_FAMILIES)
    topic_family = ARTICLE_TOPIC_FAMILIES[normalized_cursor]
    update_account(
        "twitter",
        account["id"],
        {"article_generation_index": (normalized_cursor + 1) % len(ARTICLE_TOPIC_FAMILIES)},
    )
    return topic_family


def coerce_inline_prompts(value) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str) and value.strip():
        return [value.strip()]
    return []


def cleanup_generated_article_text(text: str) -> str:
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    normalized = normalized.replace("### ", "").replace("## ", "")
    normalized = normalized.replace("**", "")
    return normalized.strip()


def normalize_article_body(body) -> str:
    if isinstance(body, str):
        return cleanup_generated_article_text(body)

    if isinstance(body, list):
        blocks = []
        for item in body:
            if isinstance(item, dict):
                heading = cleanup_generated_article_text(str(item.get("heading", "")).strip())
                paragraph = cleanup_generated_article_text(
                    str(item.get("paragraph") or item.get("content") or item.get("text") or "").strip()
                )
                if heading:
                    blocks.append(heading)
                if paragraph:
                    blocks.append(paragraph)
            else:
                text = cleanup_generated_article_text(str(item).strip())
                if text:
                    blocks.append(text)
        return "\n\n".join(blocks).strip()

    if isinstance(body, dict):
        blocks = []
        for key in ("hook", "intro", "body", "closing", "summary"):
            value = body.get(key)
            if not value:
                continue
            normalized = normalize_article_body(value)
            if normalized:
                blocks.append(normalized)
        if blocks:
            return "\n\n".join(blocks).strip()

    return cleanup_generated_article_text(str(body).strip())


def fetch_google_news_headlines(query: str, limit: int = 3) -> list[dict]:
    url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        root = ET.fromstring(response.content)
        items = []
        for item in root.findall(".//channel/item")[:limit]:
            title = cleanup_generated_article_text(item.findtext("title", "").strip())
            pub_date = cleanup_generated_article_text(item.findtext("pubDate", "").strip())
            link = cleanup_generated_article_text(item.findtext("link", "").strip())
            if title:
                items.append(
                    {
                        "query": query,
                        "title": title,
                        "pub_date": pub_date,
                        "link": link,
                    }
                )
        return items
    except Exception:
        return []


def fetch_hot_finance_topics() -> list[dict]:
    topics = []
    seen_titles = set()
    for query in HOT_TOPIC_SEARCHES:
        headlines = fetch_google_news_headlines(query, limit=2)
        for headline in headlines:
            normalized_title = headline["title"].lower()
            if normalized_title in seen_titles:
                continue
            seen_titles.add(normalized_title)
            topics.append(headline)
    return topics[:8]


def build_hot_topic_context() -> str:
    hot_topics = fetch_hot_finance_topics()
    if not hot_topics:
        return ""

    lines = []
    for topic in hot_topics:
        date_text = f" ({topic['pub_date']})" if topic.get("pub_date") else ""
        lines.append(f"- {topic['title']}{date_text}")
    return "\n".join(lines)


def generate_hot_post_with_gemini(account: dict) -> str | None:
    api_key = get_gemini_api_key().strip()
    if not api_key:
        print("未配置 Gemini API key，无法生成热点短帖。")
        return None

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        print("缺少 google-genai 依赖，无法调用 Gemini。")
        return None

    hot_topic_context = build_hot_topic_context()
    prompt = f"""
Write one high-quality X post in English about a current financial market topic.

Audience:
- English-speaking retail investors
- beginners and intermediate market followers

Recent market topics:
{hot_topic_context or "- Use the strongest active market topic you can infer."}

Hard requirements:
- write for traffic and engagement
- focus on a current hot market topic
- give a clear point of view, not just a summary
- use easy English, but make it feel informed and worth reading
- include at least 1 or 2 concrete takeaways, mechanisms, or risks
- explain why the topic matters now for regular investors
- sound like a smart market creator
- no emojis
- no links
- no promo
- no bullet points
- do not include quotation marks around the post
- when relevant, include 1 or 2 useful $ticker tags tied to the topic
- when relevant, include 1 or 2 short topical hashtags
- prefer liquid, recognizable symbols such as $SPY, $QQQ, $GLD, $USO, $XOM, $CVX, $TSLA, $NVDA, $AAPL, $MSFT, $BTC, $ETH
- do not force random tickers; only use them when they match the topic
- avoid sounding like generic AI commentary
- avoid vague lines like "markets are volatile"
- do not just rewrite headlines; add interpretation

Length:
- around 4 to 7 sentences
- roughly 500 to 900 characters before any promo is appended
- should feel like a valuable hot take people want to share
- short enough for X, but detailed enough to teach something real
"""

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        temperature=0.8,
        top_p=0.9,
    )

    for model_name in GEMINI_POST_MODELS:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=config,
            )
            text = cleanup_generated_article_text(response.text or "")
            if text:
                return text
        except Exception as exc:
            print(f"Gemini 热点短帖生成失败（{model_name}）：{exc}")

    return None


def generate_fresh_article_with_gemini(account: dict) -> dict | None:
    api_key = get_gemini_api_key().strip()
    if not api_key:
        print("未配置 Gemini API key，无法生成精品长文。")
        return None

    try:
        from google import genai
        from google.genai import types
    except ImportError:
        print("缺少 google-genai 依赖，无法调用 Gemini。")
        return None

    topic_family = choose_next_article_family(account)
    hot_topic_context = build_hot_topic_context()
    prompt = f"""
Write one premium-quality X Article in English for finance beginners.

Audience:
- English-speaking beginners
- curious adults who want to understand finance clearly
- people interested in stocks, options, macro, Bitcoin, and Ethereum

Topic direction:
- {topic_family}

Recent market topics to consider:
{hot_topic_context or "- No live topic list was available, so use the strongest currently relevant market theme."}

Hard requirements:
- This must read like a polished finance creator article, not generic AI output
- Be precise, practical, and easy to understand
- Use plain English and concrete examples
- No fluff, no vague filler, no hype, no cliches
- No hashtags
- No emojis
- No promotional copy
- No disclaimers
- No external links
- The article should connect to a current market topic or live market driver
- The article should express a clear, balanced point of view, not just summarize headlines
- If topics like oil, gold, U.S. stocks, Fed policy, or geopolitical tension are active, use them when relevant

Structure:
- Return valid JSON only
- JSON keys must be: title, body, cover_image_prompt
- body must contain 6 to 8 short sections
- each section should have a short heading on its own line
- each paragraph should be short and mobile-friendly
- include practical reasoning, not just definitions
- explain when something is useful, why it matters, what can go wrong, and how to reduce risk
- explain what the current market is focused on and why it matters now
- finish with a concise closing insight

Image rules:
- cover_image_prompt must describe a refined finance editorial cover image
- no text in images
- no watermark
- no logo
- no collage

Quality bar:
- sound like a top-tier finance educator
- avoid repetition
- avoid generic sentences such as "it is important to understand"
- avoid empty motivational language
- make the article feel thoughtful, trustworthy, and premium
"""

    client = genai.Client(api_key=api_key)
    config = types.GenerateContentConfig(
        temperature=0.6,
        top_p=0.9,
        response_mime_type="application/json",
    )

    for model_name in GEMINI_ARTICLE_MODELS:
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=config,
            )
            raw_text = (response.text or "").strip()
            if not raw_text:
                continue
            data = json.loads(raw_text)
            title = cleanup_generated_article_text(str(data.get("title", "")).strip())
            body = normalize_article_body(data.get("body", ""))
            if not title or not body:
                continue
            return {
                "title": title,
                "body": body,
                "cover_image_prompt": str(data.get("cover_image_prompt", "")).strip(),
                "generation_model": model_name,
            }
        except Exception as exc:
            print(f"Gemini 长文生成失败（{model_name}）：{exc}")

    return None


def download_article_images(image_urls: list[str]) -> list[str]:
    TMP_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    image_paths = []

    for image_url in image_urls:
        try:
            response = requests.get(image_url, timeout=60)
            response.raise_for_status()
            image_path = TMP_IMAGE_DIR / f"{uuid4()}.png"
            image_path.write_bytes(response.content)
            image_paths.append(str(image_path))
        except Exception:
            continue

    return image_paths


def generate_image_with_wan(prompt: str) -> str | None:
    api_key = get_wan_image_api_key().strip()
    if not api_key:
        return None

    base_url = get_wan_image_base_url()
    endpoint = f"{base_url}/services/aigc/image-generation/generation"
    payload = {
        "model": get_wan_image_model(),
        "input": {
            "messages": [{"role": "user", "content": [{"text": prompt}]}]
        },
        "parameters": {
            "size": get_wan_image_size(),
            "n": 1,
            "watermark": False,
            "prompt_extend": True,
        },
    }

    try:
        response = requests.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
                "X-DashScope-Async": "enable",
            },
            json=payload,
            timeout=300,
        )
        response.raise_for_status()
        body = response.json()

        task_id = str((body.get("output") or {}).get("task_id", "")).strip()
        if not task_id:
            return None

        task_url = f"{base_url}/tasks/{task_id}"
        image_url = ""
        for _ in range(30):
            task_response = requests.get(
                task_url,
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=120,
            )
            task_response.raise_for_status()
            task_body = task_response.json()
            output = task_body.get("output", {})
            task_status = str(output.get("task_status", "")).strip().upper()

            results = output.get("results") or []
            if isinstance(results, list) and results:
                image_url = str(results[0].get("url", "")).strip()
                if image_url:
                    break

            choices = output.get("choices") or []
            if isinstance(choices, list) and choices:
                message = choices[0].get("message", {})
                contents = message.get("content") or []
                if isinstance(contents, list) and contents:
                    image_url = str(contents[0].get("image", "")).strip()
                    if image_url:
                        break

            if task_status in {"FAILED", "CANCELED"}:
                raise RuntimeError(task_body)
            if task_status == "SUCCEEDED" and not image_url:
                break

            time.sleep(4)

        if not image_url:
            return None

        image_response = requests.get(image_url, timeout=120)
        image_response.raise_for_status()
        image_path = TMP_IMAGE_DIR / f"{uuid4()}.png"
        TMP_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
        image_path.write_bytes(image_response.content)
        return str(image_path)
    except Exception as exc:
        print(f"WAN 图片生成失败：{exc}")
        return None


def download_wikimedia_images(search_terms: list[str], desired_count: int) -> list[str]:
    TMP_IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    image_paths = []
    seen_urls = set()

    for term in search_terms:
        if len(image_paths) >= desired_count:
            break
        try:
            response = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": term,
                    "gsrnamespace": 6,
                    "gsrlimit": 6,
                    "prop": "imageinfo",
                    "iiprop": "url",
                    "iiurlwidth": 1600,
                    "format": "json",
                },
                timeout=60,
            )
            response.raise_for_status()
            pages = (response.json().get("query") or {}).get("pages", {})
            for page in pages.values():
                if len(image_paths) >= desired_count:
                    break
                imageinfo = page.get("imageinfo") or []
                if not imageinfo:
                    continue
                image_url = str(imageinfo[0].get("thumburl") or imageinfo[0].get("url") or "").strip()
                if not image_url or image_url in seen_urls:
                    continue
                seen_urls.add(image_url)
                image_response = requests.get(image_url, timeout=120)
                image_response.raise_for_status()
                image_path = TMP_IMAGE_DIR / f"{uuid4()}.png"
                image_path.write_bytes(image_response.content)
                image_paths.append(str(image_path))
        except Exception:
            continue

    return image_paths


def generate_article_images(account: dict, article: dict) -> list[str]:
    summary = " ".join(split_article_into_paragraphs(article.get("body", ""))[:6])
    cover_prompt_parts = [
        "Create a polished cover image for an X Premium finance article.",
        "No text, no watermark, no logo, no collage.",
        "Use an elegant editorial finance style with a strong hero composition.",
        "Make it premium, sharp, and visually calm.",
        f"Article title: {article.get('title', '').strip()}",
        f"Article summary: {summary[:700].strip()}",
        article.get("cover_image_prompt", "").strip(),
    ]
    cover_prompt = "\n".join(part for part in cover_prompt_parts if part)

    wan_cover_path = generate_image_with_wan(cover_prompt)
    if wan_cover_path:
        return [wan_cover_path]

    search_terms = [
        article.get("title", "").strip(),
        *[term.strip() for term in article.get("title", "").replace(":", " ").split() if len(term.strip()) > 4],
        *[term.strip() for term in article.get("body", "").split("\n")[:4] if term.strip()],
        "oil price market",
        "gold price market",
        "US stock market",
    ]
    wikimedia_paths = download_wikimedia_images(search_terms, desired_count=1)
    if wikimedia_paths:
        return wikimedia_paths[:1]

    try:
        youtube = YouTube(
            account["id"],
            account["nickname"],
            account["firefox_profile"],
            account["topic"],
            get_twitter_language(),
        )
        cover_path = youtube.generate_image_nanobanana2(cover_prompt)
        if cover_path:
            return [cover_path]
    except Exception:
        return []

    return []


def cleanup_article_materials(image_paths: list[str]) -> None:
    removable_roots = [
        str((ROOT_DIR / ".mp").resolve()),
        str(TMP_IMAGE_DIR.resolve()),
    ]

    for image_path in image_paths or []:
        try:
            resolved_path = str(Path(image_path).resolve())
        except Exception:
            continue

        if not any(resolved_path.startswith(root) for root in removable_roots):
            continue

        try:
            Path(resolved_path).unlink(missing_ok=True)
        except Exception:
            pass


def post_now() -> None:
    accounts = get_enabled_twitter_accounts()
    if not accounts:
        accounts = get_accounts("twitter")
    if not accounts:
        print("没有可用的 X 账号。")
        return

    account = accounts[0]
    print("正在检索最新金融热点...")
    hot_post = generate_hot_post_with_gemini(account)
    if not hot_post:
        print("热点短帖生成失败，未发送。")
        return

    print(f"正在为 {account['nickname']} 发送热点短帖，请稍候...")
    twitter = Twitter(
        account["id"],
        account["nickname"],
        account["firefox_profile"],
        account["topic"],
    )
    twitter.post(hot_post)
    print("立刻发文成功。")


def post_article_now() -> None:
    accounts = get_enabled_twitter_accounts()
    if not accounts:
        accounts = get_accounts("twitter")
    if not accounts:
        print("没有可用的 X 账号。")
        return

    account = accounts[0]
    print("正在使用 Gemini 生成新的精品长文...")
    article = generate_fresh_article_with_gemini(account)
    if not article:
        print("Gemini 生成失败，未发送长文。")
        return

    image_paths = generate_article_images(account, article)
    if not image_paths:
        print("封面图生成失败，长文不会裸发。")
        return

    print(f"正在为 {account['nickname']} 立刻发送长文，请稍候...")
    twitter = Twitter(
        account["id"],
        account["nickname"],
        account["firefox_profile"],
        account["topic"],
    )
    twitter.post_article(
        article.get("title", ""),
        article.get("body", ""),
        image_paths,
    )
    cleanup_article_materials(image_paths)
    print("立刻发送长文成功。")


def main() -> None:
    if len(sys.argv) < 2:
        print("用法：python scripts/manage_scheduler.py <start|status|stop|set-times|post-now|post-article-now> [参数]")
        sys.exit(1)

    command = sys.argv[1]

    if command == "start":
        start_scheduler()
    elif command == "status":
        print_status()
    elif command == "stop":
        stop_scheduler()
    elif command == "set-times":
        if len(sys.argv) < 3:
            raise ValueError("用法：set-times HH:MM,HH:MM,HH:MM")
        set_times(sys.argv[2])
    elif command == "post-now":
        post_now()
    elif command == "post-article-now":
        post_article_now()
    else:
        raise ValueError(f"未知命令：{command}")


if __name__ == "__main__":
    main()
