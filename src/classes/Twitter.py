import re
import sys
import time
import os
import json

from cache import *
from config import *
from status import *
from browser import create_firefox_driver
from llm_provider import generate_text
from typing import List, Optional
from datetime import datetime
from termcolor import colored
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC

AI_PREFIX_PATTERNS = [
    r"^\s*here(?:'s| is)\s+(?:a|an|one)?\s*(?:possible\s+)?x post\s*:\s*",
    r"^\s*here(?:'s| is)\s+(?:a|an|one)?\s*(?:possible\s+)?tweet\s*:\s*",
    r"^\s*example\s+(?:x post|tweet)\s*:\s*",
    r"^\s*caption\s*:\s*",
    r"^\s*post\s*:\s*",
    r"^\s*\d+[\).\:-]\s*",
]


class Twitter:
    """
    Class for the Bot, that grows a Twitter account.
    """

    def __init__(
        self, account_uuid: str, account_nickname: str, fp_profile_path: str, topic: str
    ) -> None:
        """
        Initializes the Twitter Bot.

        Args:
            account_uuid (str): The account UUID
            account_nickname (str): The account nickname
            fp_profile_path (str): The path to the Firefox profile

        Returns:
            None
        """
        self.account_uuid: str = account_uuid
        self.account_nickname: str = account_nickname
        self.fp_profile_path: str = fp_profile_path
        self.topic: str = topic

        if not os.path.isdir(fp_profile_path):
            raise ValueError(
                f"Firefox profile path does not exist or is not a directory: {fp_profile_path}"
            )

        self.browser = None
        self.wait = None

    def ensure_browser(self):
        """
        Lazily creates the Firefox webdriver when the bot actually needs it.
        """
        if self.browser is None:
            self.browser = create_firefox_driver(
                self.fp_profile_path,
                browser_name=f"Twitter browser ({self.account_nickname})",
            )
            self.wait = WebDriverWait(self.browser, 30)
        return self.browser

    def close_browser(self) -> None:
        """
        Closes the webdriver if present.
        """
        if self.browser is not None:
            try:
                self.browser.quit()
            finally:
                self.browser = None
                self.wait = None

    def open_compose(self):
        """
        Opens the X compose screen and returns the browser.
        """
        bot = self.ensure_browser()
        bot.get("https://x.com/compose/post")
        return bot

    def open_article_compose(self):
        """
        Opens the X article editor by entering the article compose page and clicking Write.

        Returns:
            bot: Selenium webdriver
        """
        bot = self.ensure_browser()
        bot.get("https://x.com/compose/articles")
        write_link = self.wait.until(EC.element_to_be_clickable((By.LINK_TEXT, "Write")))
        write_link.click()
        self.wait.until(EC.presence_of_element_located((By.NAME, "Article Title")))
        return bot

    def get_text_box(self):
        """
        Finds the X compose text box.

        Returns:
            element: Selenium element for the compose box
        """
        text_box = None
        text_box_selectors = [
            (By.CSS_SELECTOR, "div[data-testid='tweetTextarea_0'][role='textbox']"),
            (By.XPATH, "//div[@data-testid='tweetTextarea_0']//div[@role='textbox']"),
            (By.XPATH, "//div[@role='textbox']"),
        ]

        for selector in text_box_selectors:
            try:
                text_box = self.wait.until(EC.element_to_be_clickable(selector))
                text_box.click()
                return text_box
            except Exception:
                continue

        raise RuntimeError(
            "Could not find tweet text box. Ensure you are logged into X in this Firefox profile."
        )

    def get_post_button(self):
        """
        Finds the X post button.

        Returns:
            element: Selenium element for the post button
        """
        post_button_selectors = [
            (By.XPATH, "//button[@data-testid='tweetButtonInline']"),
            (By.XPATH, "//button[@data-testid='tweetButton']"),
            (By.XPATH, "//span[text()='Post']/ancestor::button"),
        ]

        for selector in post_button_selectors:
            try:
                return self.wait.until(EC.element_to_be_clickable(selector))
            except Exception:
                continue

        raise RuntimeError("Could not find the Post button on X compose screen.")

    def upload_media(self, image_paths: Optional[List[str]] = None) -> None:
        """
        Uploads local images into the X compose dialog when provided.

        Args:
            image_paths (Optional[List[str]]): Local image paths

        Returns:
            None
        """
        if not image_paths:
            return

        existing_paths = [
            os.path.abspath(path)
            for path in image_paths
            if path and os.path.exists(path)
        ]
        if not existing_paths:
            return

        file_input_selectors = [
            (By.CSS_SELECTOR, "input[data-testid='fileInput']"),
            (By.CSS_SELECTOR, "input[type='file'][accept*='image']"),
            (By.XPATH, "//input[@type='file']"),
        ]

        file_input = None
        for selector in file_input_selectors:
            try:
                file_input = self.wait.until(EC.presence_of_element_located(selector))
                break
            except Exception:
                continue

        if file_input is None:
            warning("Could not find media upload input on X compose screen.", False)
            return

        file_input.send_keys("\n".join(existing_paths))
        time.sleep(3)

    def get_article_title_box(self):
        """
        Finds the article title textarea.

        Returns:
            element: Title textarea
        """
        return self.wait.until(EC.element_to_be_clickable((By.NAME, "Article Title")))

    def get_article_body_box(self):
        """
        Finds the article body editor.

        Returns:
            element: Contenteditable article body
        """
        selector = (By.XPATH, "//*[@contenteditable='true' and @data-testid='composer']")
        last_exception = None
        for _ in range(5):
            try:
                return self.wait.until(EC.presence_of_element_located(selector))
            except Exception as exc:
                last_exception = exc
                time.sleep(2)
        raise last_exception

    def get_article_publish_button(self):
        """
        Finds the article publish button.

        Returns:
            element: Publish button
        """
        buttons = self.wait.until(EC.presence_of_all_elements_located((By.TAG_NAME, "button")))
        for button in buttons:
            try:
                if (button.text or "").strip() == "Publish":
                    return button
            except Exception:
                continue
        raise RuntimeError("Could not find the Publish button in the article editor.")

    def get_latest_file_input(self):
        """
        Gets the most recently available file input on the page.

        Returns:
            element: File input element
        """
        file_inputs = self.wait.until(
            EC.presence_of_all_elements_located((By.CSS_SELECTOR, "input[data-testid='fileInput'], input[type='file']"))
        )
        for file_input in reversed(file_inputs):
            try:
                if file_input.is_enabled():
                    return file_input
            except Exception:
                continue
        raise RuntimeError("Could not find an enabled file input.")

    def wait_for_article_publish_completion(self) -> bool:
        """
        Waits until the article editor is dismissed after publishing.

        Returns:
            published (bool): True when publish appears complete
        """
        checks = [
            lambda driver: "/compose/articles/edit/" not in driver.current_url,
            lambda driver: "/compose/articles" not in driver.current_url,
            lambda driver: len(driver.find_elements(By.NAME, "Article Title")) == 0,
        ]

        for _ in range(20):
            for check in checks:
                try:
                    if check(self.browser):
                        return True
                except Exception:
                    continue
            time.sleep(1)

        return False

    def upload_article_cover(self, cover_image_path: Optional[str]) -> None:
        """
        Uploads the cover image for an article.

        Args:
            cover_image_path (Optional[str]): Local cover image path
        """
        if not cover_image_path or not os.path.exists(cover_image_path):
            return
        file_input = self.get_latest_file_input()
        file_input.send_keys(os.path.abspath(cover_image_path))
        time.sleep(2)
        self.confirm_article_cover_crop()

    def confirm_article_cover_crop(self) -> None:
        """
        Confirms the image crop dialog that appears after uploading an article cover.
        """
        apply_selector = (
            By.XPATH,
            "//div[@role='dialog']//button[.//span[normalize-space()='Apply'] or normalize-space()='Apply']",
        )

        confirm_button = WebDriverWait(self.browser, 15).until(
            EC.element_to_be_clickable(apply_selector)
        )
        self.click_button_robustly(confirm_button)
        time.sleep(2)

        try:
            WebDriverWait(self.browser, 15).until_not(
                EC.presence_of_element_located((By.XPATH, "//div[@role='dialog']"))
            )
        except Exception:
            time.sleep(2)

    def upload_article_inline_image(self, inline_image_path: Optional[str]) -> None:
        """
        Uploads an inline image into the article body.

        Args:
            inline_image_path (Optional[str]): Local inline image path
        """
        if not inline_image_path or not os.path.exists(inline_image_path):
            return

        body_box = self.focus_article_body()
        time.sleep(1)

        insert_button = self.wait.until(
            EC.element_to_be_clickable((By.XPATH, "//button[@aria-label='Add photos or video' or @aria-label='Add Media']"))
        )
        self.click_button_robustly(insert_button)
        time.sleep(1)

        file_input = self.get_latest_file_input()
        file_input.send_keys(os.path.abspath(inline_image_path))
        time.sleep(2)
        self.confirm_article_cover_crop()

    def submit_post(self, body: str, image_paths: Optional[List[str]] = None) -> None:
        """
        Writes content into the compose box, optionally uploads images, and publishes it.

        Args:
            body (str): Post body
            image_paths (Optional[List[str]]): Local image paths

        Returns:
            None
        """
        text_box = self.get_text_box()
        text_box.send_keys(body)
        self.upload_media(image_paths)
        post_button = self.get_post_button()
        self.click_button_robustly(post_button)

    def post(self, text: Optional[str] = None) -> None:
        """
        Starts the Twitter Bot.

        Args:
            text (str): The text to post

        Returns:
            None
        """
        try:
            verbose: bool = get_verbose()
            self.open_compose()

            raw_post_content: str = text if text is not None else self.generate_post()
            post_content: str = self.format_post(raw_post_content)
            now: datetime = datetime.now()

            print(colored(" => Posting to Twitter:", "blue"), post_content[:30] + "...")
            body = post_content
            self.submit_post(body)

            if verbose:
                print(colored(" => Pressed [ENTER] Button on Twitter..", "blue"))
            time.sleep(2)

            # Add the post to the cache
            self.add_post({"content": body, "date": now.strftime("%m/%d/%Y, %H:%M:%S")})

            success("Posted to Twitter successfully!")
        finally:
            self.close_browser()

    def normalize_article_text(self, text: str) -> str:
        """
        Preserves paragraph spacing for long-form posts while cleaning stray whitespace.

        Args:
            text (str): Long-form article text

        Returns:
            normalized (str): Cleaned article text with preserved paragraphs
        """
        normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        paragraphs = []
        for block in re.split(r"\n\s*\n+", normalized):
            lines = [line.strip() for line in block.splitlines() if line.strip()]
            if not lines:
                continue
            paragraphs.append(" ".join(lines))
        return "\n\n".join(paragraphs).strip()

    def split_article_paragraphs(self, text: str) -> List[str]:
        """
        Splits normalized article text into paragraph blocks for editor entry.

        Args:
            text (str): Long-form article text

        Returns:
            paragraphs (List[str]): Clean paragraph blocks
        """
        normalized = self.normalize_article_text(text)
        if not normalized:
            return []
        return [block.strip() for block in normalized.split("\n\n") if block.strip()]

    def strip_existing_promo(self, text: str) -> str:
        """
        Removes duplicated moomoo promo lines from stored article bodies.

        Args:
            text (str): Existing article text

        Returns:
            cleaned (str): Article text without embedded promo block
        """
        cleaned_lines = []
        promo_cn = get_social_promo_cn().strip()
        promo_en = get_social_promo_en().strip()

        for line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
            stripped = line.strip()
            if not stripped:
                cleaned_lines.append("")
                continue
            if promo_cn and promo_cn in stripped:
                continue
            if promo_en and promo_en in stripped:
                continue
            cleaned_lines.append(line)

        cleaned = "\n".join(cleaned_lines)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        return cleaned

    def format_article_body(self, body: str) -> str:
        """
        Formats a long-form article body while reserving room for the promo block.

        Args:
            body (str): Article body

        Returns:
            article_body (str): Final formatted article body
        """
        promo_block = self.get_promo_block()
        clean_body = self.normalize_article_text(self.strip_existing_promo(body))
        article_text = clean_body.strip()
        if not promo_block:
            return article_text

        separator = "\n\n\n"
        max_post_length = get_x_post_character_limit()
        allowed_body_length = max_post_length - len(separator) - len(promo_block)
        trimmed_article = article_text
        if len(trimmed_article) > allowed_body_length:
            trimmed_article = trimmed_article[:allowed_body_length].rstrip()

        return trimmed_article.strip()

    def format_article(self, body: str) -> str:
        """
        Formats the final article preview text including the promo block.

        Args:
            body (str): Article body

        Returns:
            article (str): Body plus promo block
        """
        promo_block = self.get_promo_block()
        article_body = self.format_article_body(body)
        if not promo_block:
            return article_body
        return f"{article_body}\n\n\n{promo_block}".strip()

    def get_inline_image_insert_points(
        self, paragraph_count: int, inline_image_count: int
    ) -> List[int]:
        """
        Computes paragraph indexes after which inline images should be inserted.

        Args:
            paragraph_count (int): Number of article paragraphs
            inline_image_count (int): Number of inline images

        Returns:
            insert_points (List[int]): Paragraph indexes
        """
        if paragraph_count <= 0 or inline_image_count <= 0:
            return []

        insert_points = []
        for index in range(inline_image_count):
            point = max(
                0,
                min(
                    paragraph_count - 1,
                    round(((index + 1) * paragraph_count) / (inline_image_count + 1)) - 1,
                ),
            )
            insert_points.append(point)

        return insert_points

    def insert_article_paragraph_break(self, count: int = 1) -> None:
        """
        Inserts paragraph breaks inside the X article editor.

        Args:
            count (int): Number of paragraph breaks to insert
        """
        if count <= 0:
            return

        body_box = self.get_article_body_box()
        try:
            self.browser.execute_script("arguments[0].focus();", body_box)
        except Exception:
            pass
        for _ in range(count):
            body_box.send_keys(Keys.ENTER)
            time.sleep(0.1)

    def focus_article_body(self):
        """
        Focuses the article editor without requiring a mouse click.
        """
        body_box = self.get_article_body_box()
        try:
            self.browser.execute_script("arguments[0].focus();", body_box)
        except Exception:
            pass
        return body_box

    def move_article_cursor_to_end(self) -> None:
        """
        Moves the article editor cursor to the end of the current content.
        """
        body_box = self.get_article_body_box()
        try:
            self.browser.execute_script("arguments[0].focus();", body_box)
        except Exception:
            pass
        try:
            body_box.send_keys(Keys.CONTROL, Keys.END)
        except Exception:
            pass
        time.sleep(0.1)
        try:
            self.browser.execute_script(
                """
                const element = arguments[0];
                const selection = window.getSelection();
                const range = document.createRange();
                range.selectNodeContents(element);
                range.collapse(false);
                selection.removeAllRanges();
                selection.addRange(range);
                element.focus();
                """,
                body_box,
            )
        except Exception:
            pass
        body_box.send_keys(Keys.END)
        time.sleep(0.1)

    def click_button_robustly(self, button) -> None:
        """
        Clicks a Selenium button, falling back to JavaScript click if needed.
        """
        try:
            button.click()
            return
        except Exception:
            pass

        try:
            self.browser.execute_script("arguments[0].click();", button)
            return
        except Exception:
            pass

        raise RuntimeError("Could not click the requested button.")

    def finalize_article_publish(self) -> None:
        """
        Clicks the article publish button and confirms the dialog if X shows one.
        """
        publish_button = self.get_article_publish_button()
        self.click_button_robustly(publish_button)
        time.sleep(2)

        for _ in range(5):
            try:
                confirm_button = WebDriverWait(self.browser, 3).until(
                    EC.element_to_be_clickable(
                        (
                            By.XPATH,
                            "//div[@role='dialog']//button[.//span[normalize-space()='Publish'] or normalize-space()='Publish']",
                        )
                    )
                )
                self.click_button_robustly(confirm_button)
                time.sleep(2)
            except Exception:
                pass

            if self.wait_for_article_publish_completion():
                return

            try:
                publish_button = self.get_article_publish_button()
                self.click_button_robustly(publish_button)
                time.sleep(2)
            except Exception:
                pass

        if not self.wait_for_article_publish_completion():
            raise RuntimeError("Article publish did not complete automatically.")

    def post_article(
        self,
        title: str,
        body: str,
        image_paths: Optional[List[str]] = None,
    ) -> None:
        """
        Publishes a long-form article with preserved formatting and optional images.

        Args:
            title (str): Article title
            body (str): Article body
            image_paths (Optional[List[str]]): Local image paths

        Returns:
            None
        """
        try:
            verbose: bool = get_verbose()
            self.open_article_compose()

            article_body = self.format_article_body(body)
            article_content = self.format_article(body)
            now: datetime = datetime.now()

            print(colored(" => Posting article to Twitter:", "blue"), article_content[:30] + "...")
            existing_image_paths = [
                os.path.abspath(path)
                for path in (image_paths or [])
                if path and os.path.exists(path)
            ]
            cover_image = existing_image_paths[0] if existing_image_paths else None
            inline_images = []

            title_box = self.get_article_title_box()
            title_box.clear()
            title_box.send_keys(self.normalize_article_text(self.strip_existing_promo(title)))

            body_box = self.focus_article_body()

            self.upload_article_cover(cover_image)
            body_paragraphs = self.split_article_paragraphs(article_body)
            inline_insert_points = self.get_inline_image_insert_points(
                len(body_paragraphs), len(inline_images)
            )

            inline_cursor = 0
            for index, paragraph in enumerate(body_paragraphs):
                self.move_article_cursor_to_end()
                body_box = self.focus_article_body()
                body_box.send_keys(paragraph)

                while (
                    inline_cursor < len(inline_images)
                    and inline_cursor < len(inline_insert_points)
                    and inline_insert_points[inline_cursor] == index
                ):
                    self.move_article_cursor_to_end()
                    self.insert_article_paragraph_break()
                    self.upload_article_inline_image(inline_images[inline_cursor])
                    inline_cursor += 1
                    self.move_article_cursor_to_end()
                    self.insert_article_paragraph_break()

                if index < len(body_paragraphs) - 1:
                    self.move_article_cursor_to_end()
                    self.insert_article_paragraph_break()

            promo_block = self.get_promo_block().strip()
            if promo_block:
                promo_paragraphs = [part.strip() for part in promo_block.split("\n") if part.strip()]
                self.move_article_cursor_to_end()
                self.insert_article_paragraph_break(2)
                for index, promo_paragraph in enumerate(promo_paragraphs):
                    self.move_article_cursor_to_end()
                    body_box = self.focus_article_body()
                    body_box.send_keys(promo_paragraph)
                    if index < len(promo_paragraphs) - 1:
                        self.move_article_cursor_to_end()
                        self.insert_article_paragraph_break()

            time.sleep(1)

            self.finalize_article_publish()

            if verbose:
                print(colored(" => Clicked [Publish] in Twitter article editor..", "blue"))
            time.sleep(2)

            self.add_post(
                {
                    "content": article_content,
                    "date": now.strftime("%m/%d/%Y, %H:%M:%S"),
                    "type": "article",
                    "images": image_paths or [],
                }
            )
            success("Posted article to Twitter successfully!")
        finally:
            self.close_browser()

    def get_promo_block(self) -> str:
        """
        Builds the bilingual promo block appended to each post.

        Returns:
            promo (str): Formatted promo text
        """
        promo_parts = [part for part in (get_social_promo_cn(), get_social_promo_en()) if part]
        return "\n".join(promo_parts)

    def trim_text(self, text: str, limit: int) -> str:
        """
        Trims text to the requested limit while keeping whole words when possible.

        Args:
            text (str): Text to trim
            limit (int): Maximum allowed length

        Returns:
            trimmed (str): Trimmed text
        """
        cleaned = " ".join(text.split()).strip()
        if limit <= 0:
            return ""
        if len(cleaned) <= limit:
            return cleaned
        if limit <= 3:
            return cleaned[:limit]

        shortened = cleaned[: limit - 3].rsplit(" ", 1)[0].strip()
        if not shortened:
            shortened = cleaned[: limit - 3].strip()
        return shortened + "..."

    def sanitize_generated_post(self, text: str) -> str:
        """
        Removes common AI wrappers so the final post reads like a human wrote it.

        Args:
            text (str): Raw generated text

        Returns:
            sanitized (str): Cleaned post text
        """
        sanitized = (text or "").strip()
        sanitized = sanitized.replace('"', "").replace("“", "").replace("”", "")
        sanitized = sanitized.replace("*", "")

        for pattern in AI_PREFIX_PATTERNS:
            sanitized = re.sub(pattern, "", sanitized, flags=re.IGNORECASE)

        lines = []
        for line in sanitized.splitlines():
            stripped = line.strip(" -\t")
            if not stripped:
                continue
            if re.match(r"^(option|version|variation)\s+\d+\s*[:.-]?\s*$", stripped, re.IGNORECASE):
                continue
            lines.append(stripped)

        sanitized = " ".join(lines)
        sanitized = re.sub(r"\s+", " ", sanitized).strip(" .:-")

        if ":" in sanitized:
            prefix, suffix = sanitized.split(":", 1)
            if len(prefix.split()) <= 5 and suffix.strip():
                sanitized = suffix.strip()

        return sanitized

    def format_post(self, text: str) -> str:
        """
        Appends the bilingual promo block and keeps the full post within X limits.

        Args:
            text (str): Main post body

        Returns:
            post (str): Final formatted post
        """
        promo_block = self.get_promo_block()
        body = self.sanitize_generated_post(text)

        max_post_length = get_x_post_character_limit()

        if not promo_block:
            return self.trim_text(body, max_post_length)
        if not body:
            return self.trim_text(promo_block, max_post_length)

        separator = "\n\n"
        allowed_body_length = max_post_length - len(separator) - len(promo_block)
        trimmed_body = self.trim_text(body, allowed_body_length)
        return f"{trimmed_body}{separator}{promo_block}".strip()

    def get_posts(self) -> List[dict]:
        """
        Gets the posts from the cache.

        Returns:
            posts (List[dict]): The posts
        """
        if not os.path.exists(get_twitter_cache_path()):
            # Create the cache file
            with open(get_twitter_cache_path(), "w") as file:
                json.dump({"accounts": []}, file, indent=4)

        with open(get_twitter_cache_path(), "r") as file:
            parsed = json.load(file)

            # Find our account
            accounts = parsed["accounts"]
            for account in accounts:
                if account["id"] == self.account_uuid:
                    posts = account["posts"]

                    if posts is None:
                        return []

                    # Return the posts
                    return posts

        return []

    def add_post(self, post: dict) -> None:
        """
        Adds a post to the cache.

        Args:
            post (dict): The post to add

        Returns:
            None
        """
        posts = self.get_posts()
        posts.append(post)

        with open(get_twitter_cache_path(), "r") as file:
            previous_json = json.loads(file.read())

            # Find our account
            accounts = previous_json["accounts"]
            for account in accounts:
                if account["id"] == self.account_uuid:
                    account["posts"].append(post)

            # Commit changes
            with open(get_twitter_cache_path(), "w") as f:
                f.write(json.dumps(previous_json))

    def generate_post(self) -> str:
        """
        Generates a post for the Twitter account based on the topic.

        Returns:
            post (str): The post
        """
        completion = generate_text(
            f"Generate a monetizable X post about: {self.topic} in {get_twitter_language()}. "
            "Target complete beginners in finance and crypto. Use very simple words, "
            "make one clear takeaway, and keep it to 1 or 2 short sentences. "
            "Write only the final post text. Do not add any intro label, title, explanation, quotes, hashtags, or bullets."
        )

        if get_verbose():
            info("Generating a post...")

        if completion is None:
            error("Failed to generate a post. Please try again.")
            sys.exit(1)

        completion = self.sanitize_generated_post(completion)

        if get_verbose():
            info(f"Length of post: {len(completion)}")

        promo_block = self.get_promo_block()
        reserved_length = len(promo_block) + (2 if promo_block else 0)
        content_limit = get_x_post_character_limit() - reserved_length
        return self.trim_text(completion, content_limit)
