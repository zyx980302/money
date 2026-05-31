import os
import time
import traceback

from browser import create_firefox_driver
from config import ROOT_DIR, get_verbose
from status import error, info, success, warning
from selenium.common.exceptions import TimeoutException
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


class TikTok:
    """
    Handles TikTok upload automation using the existing Firefox profile.
    """

    def __init__(self, account_nickname: str, fp_profile_path: str) -> None:
        self.account_nickname = account_nickname
        self.fp_profile_path = fp_profile_path
        self.browser = None
        self.wait = None

        if not os.path.isdir(fp_profile_path):
            raise ValueError(
                f"TikTok Firefox profile path does not exist or is not a directory: {fp_profile_path}"
            )

    def ensure_browser(self):
        if self.browser is None:
            self.browser = create_firefox_driver(
                self.fp_profile_path,
                browser_name=f"TikTok browser ({self.account_nickname})",
            )
            self.wait = WebDriverWait(self.browser, 60)
        return self.browser

    def close_browser(self) -> None:
        if self.browser is not None:
            try:
                self.browser.quit()
            finally:
                self.browser = None
                self.wait = None

    def _get_body_text(self) -> str:
        driver = self.ensure_browser()
        try:
            return (driver.find_element(By.TAG_NAME, "body").text or "").lower()
        except Exception:
            return ""

    def _write_debug_snapshot(self, name: str) -> None:
        driver = self.ensure_browser()
        os.makedirs(os.path.join(ROOT_DIR, "output"), exist_ok=True)
        path = os.path.join(ROOT_DIR, "output", f"tiktok_{name}.log")
        try:
            with open(path, "w", encoding="utf-8") as file:
                file.write(f"URL: {driver.current_url}\n\n")
                file.write(self._get_body_text())
        except Exception:
            pass

    def _dismiss_overlays(self) -> None:
        driver = self.ensure_browser()
        selectors = [
            (By.CSS_SELECTOR, ".react-joyride__overlay"),
            (By.CSS_SELECTOR, "[data-testid='onboarding-close']"),
            (By.XPATH, "//button[contains(@aria-label, 'Close')]"),
            (By.XPATH, "//button[contains(., 'Close')]"),
            (By.XPATH, "//button[contains(., 'Skip')]"),
            (By.XPATH, "//button[contains(., 'Got it')]"),
            (By.XPATH, "//button[contains(., 'Next')]"),
            (By.XPATH, "//button[contains(., '关闭')]"),
            (By.XPATH, "//button[contains(., '跳过')]"),
            (By.XPATH, "//button[contains(., '知道了')]"),
            (By.XPATH, "//button[contains(., '下一步')]"),
        ]

        try:
            driver.find_element(By.TAG_NAME, "body").send_keys(Keys.ESCAPE)
        except Exception:
            pass

        for selector in selectors:
            try:
                for element in driver.find_elements(*selector):
                    if element.is_displayed():
                        try:
                            element.click()
                        except Exception:
                            driver.execute_script("arguments[0].click();", element)
                        time.sleep(0.25)
            except Exception:
                continue

    def _page_has_chunk_error(self) -> bool:
        page_text = self._get_body_text()
        return any(
            marker in page_text
            for marker in (
                "something went wrong",
                "failed to load",
                "chunkloaderror",
                "try again",
                "reload",
                "出现了点问题",
                "加载失败",
                "重试",
            )
        )

    def _open_upload_page(self):
        driver = self.ensure_browser()
        upload_urls = [
            "https://www.tiktok.com/upload?lang=en",
            "https://www.tiktok.com/tiktokstudio/upload?from=creator_center",
            "https://www.tiktok.com/tiktokstudio/upload",
        ]
        for upload_url in upload_urls:
            driver.get(upload_url)
            time.sleep(6)
            self._dismiss_overlays()
            if self._page_has_chunk_error():
                continue
            if "/login" in (driver.current_url or "").lower():
                raise RuntimeError(
                    "TikTok web uploader redirected to the login page. "
                    "Log into TikTok in this Firefox profile first, then retry."
                )
            return
        raise RuntimeError("TikTok upload page did not load correctly on any known upload route.")

    def _find_file_input(self):
        driver = self.ensure_browser()
        selectors = [
            (By.CSS_SELECTOR, "input[type='file']"),
            (By.XPATH, "//input[@type='file']"),
            (By.CSS_SELECTOR, "[data-e2e='upload-input'] input[type='file']"),
            (By.XPATH, "//div[contains(@class, 'upload')]//input[@type='file']"),
        ]
        for selector in selectors:
            try:
                elements = driver.find_elements(*selector)
                for element in elements:
                    if element:
                        return element
            except Exception:
                continue
        return None

    def _wait_for_file_input(self):
        driver = self.ensure_browser()

        def _input_ready(_driver):
            return self._find_file_input()

        return WebDriverWait(driver, 45).until(_input_ready)

    def _wait_for_upload_ready(self) -> None:
        driver = self.ensure_browser()

        def _ready(_driver):
            body_text = self._get_body_text()
            if ("uploading" in body_text and "%" in body_text) or ("上传中" in body_text and "%" in body_text):
                return False
            return any(
                marker in body_text
                for marker in (
                    "caption",
                    "publish",
                    "post",
                    "who can view this video",
                    "allow users to",
                    "视频描述",
                    "发布",
                    "保存草稿",
                    "谁可以观看这段视频",
                    "何时发布",
                )
            )

        WebDriverWait(driver, 180).until(_ready)

    def _replace_textbox_value(self, element, value: str) -> None:
        self._dismiss_overlays()
        try:
            element.click()
        except Exception:
            self.ensure_browser().execute_script("arguments[0].click();", element)
        time.sleep(0.5)
        element.send_keys(Keys.CONTROL, "a")
        time.sleep(0.2)
        element.send_keys(Keys.DELETE)
        time.sleep(0.2)
        element.send_keys(value)

    def _find_caption_box(self):
        driver = self.ensure_browser()
        selectors = [
            (By.CSS_SELECTOR, "div[contenteditable='true']"),
            (By.XPATH, "//div[@contenteditable='true']"),
            (By.XPATH, "//div[contains(@class,'public-DraftEditor-content')]"),
        ]
        for selector in selectors:
            try:
                for element in driver.find_elements(*selector):
                    if element.is_displayed():
                        return element
            except Exception:
                continue
        return None

    def _find_post_button(self):
        driver = self.ensure_browser()
        selectors = [
            (By.CSS_SELECTOR, "button[data-e2e='post_video_button']"),
            (By.CSS_SELECTOR, "button[data-e2e='publish-button']"),
            (By.XPATH, "//button[contains(normalize-space(.), 'Publish')]"),
            (By.XPATH, "//button[contains(normalize-space(.), 'Post')]"),
            (By.XPATH, "//button[contains(normalize-space(.), '发布')]"),
            (By.XPATH, "//*[@role='button'][contains(normalize-space(.), 'Publish')]"),
            (By.XPATH, "//*[@role='button'][contains(normalize-space(.), 'Post')]"),
            (By.XPATH, "//*[@role='button'][contains(normalize-space(.), '发布')]"),
        ]
        for selector in selectors:
            try:
                for element in driver.find_elements(*selector):
                    text = (
                        element.text
                        or element.get_attribute("innerText")
                        or element.get_attribute("textContent")
                        or element.get_attribute("aria-label")
                        or ""
                    ).strip().lower()
                    data_e2e = (element.get_attribute("data-e2e") or "").strip().lower()
                    if any(token in text for token in ("publish", "post", "发布")) or "post_video_button" in data_e2e:
                        return element
            except Exception:
                continue
        return None

    def _find_confirmation_publish_button(self):
        driver = self.ensure_browser()
        selectors = [
            (By.XPATH, "//div[@role='dialog']//button[contains(normalize-space(.), 'Publish')]"),
            (By.XPATH, "//div[@role='dialog']//button[contains(normalize-space(.), 'Post')]"),
            (By.XPATH, "//div[@role='dialog']//button[contains(normalize-space(.), '发布')]"),
            (By.XPATH, "//div[@role='dialog']//button[contains(normalize-space(.), '立即发布')]"),
            (By.XPATH, "//div[@role='dialog']//button[contains(normalize-space(.), '仍然发布')]"),
            (By.XPATH, "//button[contains(normalize-space(.), '立即发布')]"),
            (By.XPATH, "//button[contains(normalize-space(.), '仍然发布')]"),
        ]
        for selector in selectors:
            try:
                for element in driver.find_elements(*selector):
                    if element.is_displayed():
                        return element
            except Exception:
                continue
        return None

    def _button_is_enabled(self, button) -> bool:
        if button is None:
            return False
        try:
            disabled_attr = button.get_attribute("disabled")
            aria_disabled = button.get_attribute("aria-disabled")
            classes = (button.get_attribute("class") or "").lower()
            return not disabled_attr and aria_disabled != "true" and "disabled" not in classes
        except Exception:
            return False

    def _click_element(self, element) -> None:
        driver = self.ensure_browser()
        driver.execute_script(
            "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
            element,
        )
        time.sleep(0.4)
        try:
            element.click()
        except Exception:
            driver.execute_script("arguments[0].click();", element)

    def _scroll_to_publish_section(self) -> None:
        driver = self.ensure_browser()
        for _ in range(12):
            driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
            time.sleep(0.5)
            driver.execute_script(
                """
                const scroller = document.scrollingElement || document.documentElement;
                scroller.scrollTop = scroller.scrollHeight;
                const candidates = Array.from(document.querySelectorAll('div, section, main'))
                  .filter(el => el.scrollHeight > el.clientHeight + 40);
                for (const el of candidates) {
                  el.scrollTop = el.scrollHeight;
                }
                """
            )
            self._dismiss_overlays()
            time.sleep(0.3)

    def _wait_for_publish_checks(self) -> None:
        driver = self.ensure_browser()

        def _checks_ready(_driver):
            body_text = self._get_body_text()
            checks_present = any(
                marker in body_text
                for marker in (
                    "copyright check",
                    "content check",
                    "no issues detected",
                    "音乐版权检查",
                    "内容快速检查",
                    "未发现问题",
                )
            )
            button = self._find_post_button()
            return checks_present and self._button_is_enabled(button)

        WebDriverWait(driver, 180).until(_checks_ready)

    def _handle_publish_confirmation_dialog(self) -> None:
        driver = self.ensure_browser()

        def _dialog_or_continue(_driver):
            body_text = self._get_body_text()
            confirm_button = self._find_confirmation_publish_button()
            if confirm_button is not None and self._button_is_enabled(confirm_button):
                return confirm_button
            if any(
                marker in body_text
                for marker in (
                    "publish anyway",
                    "checks are not complete",
                    "continue publishing",
                    "still publish",
                    "immediately publish",
                    "检查尚未完成",
                    "检查没有完成",
                    "仍然发布",
                    "立即发布",
                )
            ):
                return self._find_confirmation_publish_button()
            return False

        try:
            confirm_button = WebDriverWait(driver, 8).until(_dialog_or_continue)
        except TimeoutException:
            return

        if confirm_button is not None:
            if get_verbose():
                info("\t=> Confirming publish in TikTok warning dialog...")
            self._click_element(confirm_button)
            time.sleep(2)

    def _wait_for_publish_confirmation(self) -> bool:
        driver = self.ensure_browser()

        def _published(_driver):
            body_text = self._get_body_text()
            current_url = (driver.current_url or "").lower()
            if any(
                marker in body_text
                for marker in (
                    "posted",
                    "uploaded",
                    "view profile",
                    "manage posts",
                    "post another video",
                    "已发布",
                    "已上传",
                    "查看个人资料",
                    "管理作品",
                    "再发一个视频",
                )
            ):
                return True

            if "/upload" in current_url or "/tiktokstudio/upload" in current_url:
                return False

            button = self._find_post_button()
            still_upload_ui = any(
                marker in body_text
                for marker in (
                    "视频描述",
                    "谁可以观看这段视频",
                    "保存草稿",
                    "发布",
                    "caption",
                    "save draft",
                    "who can view this video",
                )
            )
            return button is None and not still_upload_ui

        try:
            WebDriverWait(driver, 180).until(_published)
            return True
        except TimeoutException:
            return False

    def upload_video(self, video_path: str, caption: str) -> bool:
        if not video_path or not os.path.exists(video_path):
            error(f"TikTok upload video file not found: {video_path}")
            return False

        caption = (caption or "").strip()
        if len(caption) > 2100:
            caption = caption[:2097] + "..."

        try:
            driver = self.ensure_browser()
            verbose = get_verbose()

            self._open_upload_page()

            file_input = None
            try:
                file_input = self._wait_for_file_input()
            except TimeoutException:
                driver.refresh()
                time.sleep(8)
                self._dismiss_overlays()
                file_input = self._find_file_input()

            if file_input is None:
                self._write_debug_snapshot("file_input_missing")
                raise RuntimeError("Could not find TikTok file input.")

            if verbose:
                info("\t=> Uploading file to TikTok...")
            file_input.send_keys(video_path)
            time.sleep(12)
            self._wait_for_upload_ready()
            self._dismiss_overlays()

            caption_box = self._find_caption_box()
            if caption_box is None:
                self._write_debug_snapshot("caption_box_missing")
                raise RuntimeError("Could not find TikTok caption editor.")

            self._replace_textbox_value(caption_box, caption)
            self._scroll_to_publish_section()
            self._wait_for_publish_checks()
            time.sleep(1.0)

            post_button = self._find_post_button()
            if post_button is None or not self._button_is_enabled(post_button):
                self._write_debug_snapshot("publish_button_missing")
                raise RuntimeError("Could not find an enabled TikTok publish button at the bottom of the page.")

            if verbose:
                info("\t=> Posting video to TikTok...")
            self._click_element(post_button)
            time.sleep(2)
            self._handle_publish_confirmation_dialog()

            if not self._wait_for_publish_confirmation():
                self._write_debug_snapshot("publish_confirmation_failed")
                raise RuntimeError(
                    "TikTok upload did not show a confirmed publish-success signal after clicking the publish button."
                )

            success("Uploaded video to TikTok.")
            self.close_browser()
            return True
        except Exception as exc:
            error(f"TikTok upload failed: {exc}")
            error(traceback.format_exc(), show_emoji=False)
            warning(
                "TikTok browser was left open on failure so the page can be inspected or posted manually.",
                False,
            )
            return False
