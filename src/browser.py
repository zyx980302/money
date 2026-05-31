import os
import glob

from config import (
    ROOT_DIR,
    assert_folder_structure,
    get_firefox_binary_path,
    get_headless,
    get_verbose,
)
from status import info
from utils import close_running_selenium_instances
from selenium import webdriver
from selenium.webdriver.firefox.options import Options
from selenium.webdriver.firefox.service import Service
from webdriver_manager.firefox import GeckoDriverManager


def resolve_geckodriver_path() -> str:
    """
    Resolves a local geckodriver binary first to avoid GitHub rate-limit failures from
    webdriver-manager when a cached driver already exists on disk.
    """
    candidate_paths = []

    env_driver = os.environ.get("GECKODRIVER")
    if env_driver:
        candidate_paths.append(env_driver)

    local_driver = os.path.join(ROOT_DIR, "drivers", "geckodriver.exe")
    candidate_paths.append(local_driver)

    user_home = os.path.expanduser("~")
    candidate_paths.extend(
        sorted(
            glob.glob(
                os.path.join(
                    user_home,
                    ".wdm",
                    "drivers",
                    "geckodriver",
                    "win64",
                    "*",
                    "geckodriver.exe",
                )
            ),
            reverse=True,
        )
    )

    for candidate in candidate_paths:
        if candidate and os.path.exists(candidate):
            return candidate

    return GeckoDriverManager().install()


def create_firefox_driver(profile_path: str, browser_name: str = "Firefox") -> webdriver.Firefox:
    """
    Creates a Firefox webdriver configured for the supplied profile path.

    Args:
        profile_path (str): Firefox profile directory.
        browser_name (str): Label used in error messages.

    Returns:
        webdriver.Firefox: Ready-to-use Firefox webdriver instance.
    """
    if not os.path.isdir(profile_path):
        raise ValueError(
            f"{browser_name} profile path does not exist or is not a directory: {profile_path}"
        )

    assert_folder_structure()

    options = Options()
    if get_headless():
        options.add_argument("--headless")

    options.add_argument("-profile")
    options.add_argument(profile_path)
    options.set_preference("dom.webdriver.enabled", False)
    options.set_preference("useAutomationExtension", False)

    binary_path = get_firefox_binary_path()
    if binary_path:
        options.binary_location = binary_path

    geckodriver_log_path = os.path.join(ROOT_DIR, ".mp", "geckodriver.log")

    def _build_service() -> Service:
        return Service(
            resolve_geckodriver_path(),
            log_output=geckodriver_log_path,
        )

    if get_verbose():
        info(
            f' => Launching {browser_name} with profile "{profile_path}"'
            + (f' and binary "{binary_path}"' if binary_path else "")
        )

    try:
        return webdriver.Firefox(service=_build_service(), options=options)
    except Exception as exc:
        if "Process unexpectedly closed with status 0" in str(exc):
            close_running_selenium_instances()
            try:
                return webdriver.Firefox(service=_build_service(), options=options)
            except Exception as retry_exc:
                raise RuntimeError(
                    f"{browser_name} failed to start after retrying with Selenium-owned Firefox processes closed. "
                    f'See "{geckodriver_log_path}" for details. Original error: {retry_exc}'
                ) from retry_exc
        raise RuntimeError(
            f"{browser_name} failed to start. Check that Firefox is installed, "
            f'the profile "{profile_path}" is valid, and see "{geckodriver_log_path}" for details. '
            f"Original error: {exc}"
        ) from exc
