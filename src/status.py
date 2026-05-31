from termcolor import colored

EMOJI_MAP = {
    "error": "X",
    "success": "OK",
    "info": "INFO",
    "warning": "WARN",
    "question": "?",
}


def _safe_prefix(kind: str, show_emoji: bool) -> str:
    """
    Returns a console-safe prefix for status output.
    """
    if not show_emoji:
        return ""
    return EMOJI_MAP.get(kind, "")


def error(message: str, show_emoji: bool = True) -> None:
    """
    Prints an error message.
    """
    prefix = _safe_prefix("error", show_emoji)
    print(colored(f"{prefix} {message}".strip(), "red"))


def success(message: str, show_emoji: bool = True) -> None:
    """
    Prints a success message.
    """
    prefix = _safe_prefix("success", show_emoji)
    print(colored(f"{prefix} {message}".strip(), "green"))


def info(message: str, show_emoji: bool = True) -> None:
    """
    Prints an info message.
    """
    prefix = _safe_prefix("info", show_emoji)
    print(colored(f"{prefix} {message}".strip(), "magenta"))


def warning(message: str, show_emoji: bool = True) -> None:
    """
    Prints a warning message.
    """
    prefix = _safe_prefix("warning", show_emoji)
    print(colored(f"{prefix} {message}".strip(), "yellow"))


def question(message: str, show_emoji: bool = True) -> str:
    """
    Prints a question message and returns the user's input.
    """
    prefix = _safe_prefix("question", show_emoji)
    return input(colored(f"{prefix} {message}".strip(), "magenta"))
