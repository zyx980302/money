import os
import sys
import json
import time
import textwrap
import srt_equalizer

from termcolor import colored

ROOT_DIR = os.path.dirname(sys.path[0])

def _read_config_json(max_attempts: int = 5, delay_seconds: float = 0.15) -> dict:
    config_path = os.path.join(ROOT_DIR, "config.json")
    last_error = None

    for attempt in range(max_attempts):
        try:
            with open(config_path, "r", encoding="utf-8-sig") as file:
                raw_content = file.read()
            if raw_content.strip():
                return json.loads(raw_content)
            last_error = ValueError("config.json is temporarily empty")
        except Exception as exc:
            last_error = exc

        if attempt < max_attempts - 1:
            time.sleep(delay_seconds)

    if last_error:
        raise last_error

    raise RuntimeError(f"Unable to read config file: {config_path}")

def assert_folder_structure() -> None:
    """
    Make sure that the nessecary folder structure is present.

    Returns:
        None
    """
    for directory in (
        os.path.join(ROOT_DIR, ".mp"),
        os.path.join(ROOT_DIR, ".mp_backup_videos"),
        os.path.join(ROOT_DIR, "output"),
        os.path.join(ROOT_DIR, "output", "marketing"),
        os.path.join(ROOT_DIR, "output", "analytics"),
    ):
        if not os.path.exists(directory):
            if get_verbose():
                print(colored(f"=> Creating folder at {directory}", "green"))
            os.makedirs(directory)

def get_first_time_running() -> bool:
    """
    Checks if the program is running for the first time by checking if .mp folder exists.

    Returns:
        exists (bool): True if the program is running for the first time, False otherwise
    """
    return not os.path.exists(os.path.join(ROOT_DIR, ".mp"))

def get_email_credentials() -> dict:
    """
    Gets the email credentials from the config file.

    Returns:
        credentials (dict): The email credentials
    """
    return _read_config_json()["email"]

def get_verbose() -> bool:
    """
    Gets the verbose flag from the config file.

    Returns:
        verbose (bool): The verbose flag
    """
    return bool(_read_config_json()["verbose"])

def get_firefox_profile_path() -> str:
    """
    Gets the path to the Firefox profile.

    Returns:
        path (str): The path to the Firefox profile
    """
    return _read_config_json()["firefox_profile"]

def get_headless() -> bool:
    """
    Gets the headless flag from the config file.

    Returns:
        headless (bool): The headless flag
    """
    return bool(_read_config_json()["headless"])

def get_ollama_base_url() -> str:
    """
    Gets the Ollama base URL.

    Returns:
        url (str): The Ollama base URL
    """
    return _read_config_json().get("ollama_base_url", "http://127.0.0.1:11434")

def get_ollama_model() -> str:
    """
    Gets the Ollama model name from the config file.

    Returns:
        model (str): The Ollama model name, or empty string if not set.
    """
    return _read_config_json().get("ollama_model", "")

def get_twitter_language() -> str:
    """
    Gets the Twitter language from the config file.

    Returns:
        language (str): The Twitter language
    """
    return _read_config_json()["twitter_language"]

def get_x_post_character_limit() -> int:
    """
    Gets the character limit for X posts.

    Returns:
        limit (int): Maximum post length
    """
    return int(_read_config_json().get("x_post_character_limit", 280))

def get_social_promo_cn() -> str:
    """
    Gets the Chinese social CTA appended to monetized social posts.

    Returns:
        promo (str): Chinese promo text
    """
    default_value = (
        "Moomoo SG\u65b0\u5ba2\u793c\u5305\uff1a\u9001\u60a8S$1,764*\u65b0\u5ba2\u5956\u52b1 & "
        "S$2,500*\u8f6c\u4ed3\u5956\u52b1\uff0c\u7acb\u5373\u5f00\u542f\u6295\u8d44\u4e4b\u65c5>> "
        "https://j.moomoo.com/0AK7KO"
    )
    return _read_config_json().get("social_promo_cn", default_value).strip()

def get_social_promo_en() -> str:
    """
    Gets the English social CTA appended to monetized social posts.

    Returns:
        promo (str): English promo text
    """
    default_value = (
        "Moomoo SG welcome rewards + transfer bonus: "
        "https://j.moomoo.com/0AK7KO"
    )
    return _read_config_json().get("social_promo_en", default_value).strip()

def get_nanobanana2_api_base_url() -> str:
    """
    Gets the Nano Banana 2 (Gemini image) API base URL.

    Returns:
        url (str): API base URL
    """
    return _read_config_json().get(
        "nanobanana2_api_base_url",
        "https://generativelanguage.googleapis.com/v1beta",
    )

def get_nanobanana2_api_key() -> str:
    """
    Gets the Nano Banana 2 API key.

    Returns:
        key (str): API key
    """
    parsed = _read_config_json()
    primary = parsed.get("gemini_api_key", "").strip()
    legacy = parsed.get("nanobanana2_api_key", "").strip()
    return primary or legacy or os.environ.get("GEMINI_API_KEY", "").strip()

def get_gemini_api_key() -> str:
    """
    Gets the Gemini API key.

    Returns:
        key (str): API key
    """
    parsed = _read_config_json()
    configured = parsed.get("gemini_api_key", "").strip()
    fallback = parsed.get("nanobanana2_api_key", "").strip()
    return configured or fallback or os.environ.get("GEMINI_API_KEY", "").strip()

def get_gemini_strategy_model() -> str:
    """
    Gets the Gemini model used for YouTube Studio analytics analysis.

    Returns:
        model (str): Model name
    """
    return _read_config_json().get("gemini_strategy_model", "gemini-2.5-flash").strip() or "gemini-2.5-flash"

def get_gemini_tts_model() -> str:
    """
    Gets the Gemini 2.5 TTS model identifier.

    Returns:
        model (str): Gemini TTS model
    """
    parsed = _read_config_json()
    configured = str(parsed.get("gemini_tts_model", "")).strip()
    if configured:
        return configured

    fallback = str(parsed.get("tts_model", "")).strip()
    if fallback and fallback.startswith("gemini-2.5-") and fallback.endswith("-tts"):
        return fallback

    return "gemini-2.5-pro-tts"

def get_gcloud_sdk_path() -> str:
    """
    Gets the path to the Google Cloud SDK installation root.

    Returns:
        path (str): Absolute path to google-cloud-sdk root, or empty string
    """
    return _read_config_json().get("gcloud_sdk_path", "").strip()

def get_google_cloud_project() -> str:
    """
    Gets the configured Google Cloud project id.

    Returns:
        project_id (str): Project id
    """
    return _read_config_json().get("google_cloud_project", "").strip()

def get_notebooklm_project_id() -> str:
    """
    Gets the NotebookLM Podcast API project id.

    Returns:
        project_id (str): Project id
    """
    parsed = _read_config_json()
    return parsed.get("notebooklm_project_id", "").strip() or parsed.get("google_cloud_project", "").strip()

def get_notebooklm_location() -> str:
    """
    Gets the NotebookLM Podcast API location.

    Returns:
        location (str): Location, defaults to global
    """
    return _read_config_json().get("notebooklm_location", "global").strip() or "global"

def get_nanobanana2_model() -> str:
    """
    Gets the Nano Banana 2 model name.

    Returns:
        model (str): Model name
    """
    return _read_config_json().get("nanobanana2_model", "gemini-3.1-flash-image-preview")

def get_nanobanana2_aspect_ratio() -> str:
    """
    Gets the aspect ratio for Nano Banana 2 image generation.

    Returns:
        ratio (str): Aspect ratio
    """
    configured = str(_read_config_json().get("nanobanana2_aspect_ratio", "16:9")).strip()
    if configured in {"9:16", "1:1"}:
        return "16:9"
    return configured or "16:9"

def get_visual_generation_mode() -> str:
    """
    Gets the preferred visual generation mode.

    Returns:
        mode (str): "nanobanana2_images", "gemini_video", or "auto"
    """
    return _read_config_json().get("visual_generation_mode", "nanobanana2_images").strip().lower()

def get_wan_image_api_key() -> str:
    """
    Gets the WAN image API key.

    Returns:
        key (str): API key
    """
    parsed = _read_config_json()
    configured = parsed.get("wan_image_api_key", "").strip()
    return configured or os.environ.get("WAN_IMAGE_API_KEY", "").strip()

def get_wan_image_base_url() -> str:
    """
    Gets the WAN image API base URL.

    Returns:
        url (str): API base URL
    """
    return _read_config_json().get("wan_image_base_url", "https://dashscope.aliyuncs.com/api/v1").rstrip("/")

def get_wan_image_model() -> str:
    """
    Gets the WAN image model name.

    Returns:
        model (str): Model name
    """
    return _read_config_json().get("wan_image_model", "wan2.6-t2i")

def get_wan_image_size() -> str:
    """
    Gets the WAN image output size.

    Returns:
        size (str): Output size
    """
    return _read_config_json().get("wan_image_size", "1280*1280")

def get_threads() -> int:
    """
    Gets the amount of threads to use for example when writing to a file with MoviePy.

    Returns:
        threads (int): Amount of threads
    """
    configured = int(_read_config_json().get("threads", 0) or 0)
    if configured > 0:
        return configured
    return max(1, os.cpu_count() or 1)
    
def get_zip_url() -> str:
    """
    Gets the URL to the zip file containing the songs.

    Returns:
        url (str): The URL to the zip file
    """
    return _read_config_json()["zip_url"]

def get_is_for_kids() -> bool:
    """
    Gets the is for kids flag from the config file.

    Returns:
        is_for_kids (bool): The is for kids flag
    """
    return _read_config_json()["is_for_kids"]

def get_google_maps_scraper_zip_url() -> str:
    """
    Gets the URL to the zip file containing the Google Maps scraper.

    Returns:
        url (str): The URL to the zip file
    """
    return _read_config_json()["google_maps_scraper"]

def get_google_maps_scraper_niche() -> str:
    """
    Gets the niche for the Google Maps scraper.

    Returns:
        niche (str): The niche
    """
    return _read_config_json()["google_maps_scraper_niche"]

def get_scraper_timeout() -> int:
    """
    Gets the timeout for the scraper.

    Returns:
        timeout (int): The timeout
    """
    return _read_config_json()["scraper_timeout"] or 300

def get_outreach_message_subject() -> str:
    """
    Gets the outreach message subject.

    Returns:
        subject (str): The outreach message subject
    """
    return _read_config_json()["outreach_message_subject"]
    
def get_outreach_message_body_file() -> str:
    """
    Gets the outreach message body file.

    Returns:
        file (str): The outreach message body file
    """
    return _read_config_json()["outreach_message_body_file"]

def get_tts_voice() -> str:
    """
    Gets the TTS voice from the config file.

    Returns:
        voice (str): The TTS voice
    """
    return _read_config_json().get("tts_voice", "Jasper")

def get_tts_provider() -> str:
    """
    Gets the active TTS backend from the config file.

    Returns:
        provider (str): The TTS backend name
    """
    configured = str(_read_config_json().get("tts_provider", "gemini_tts")).strip().lower()
    if configured in {"gemini_tts", "gemini_2_5_tts", "google_gemini_tts"}:
        return "gemini_tts"
    return "gemini_tts"

def get_tts_model() -> str:
    """
    Gets the TTS model identifier from the config file.

    Returns:
        model (str): The TTS model identifier
    """
    return _read_config_json().get("tts_model", "KittenML/kitten-tts-mini-0.8").strip() or "KittenML/kitten-tts-mini-0.8"

def get_assemblyai_api_key() -> str:
    """
    Gets the AssemblyAI API key.

    Returns:
        key (str): The AssemblyAI API key
    """
    return _read_config_json()["assembly_ai_api_key"]

def get_stt_provider() -> str:
    """
    Gets the configured STT provider.

    Returns:
        provider (str): The STT provider
    """
    return _read_config_json().get("stt_provider", "local_whisper")

def get_whisper_model() -> str:
    """
    Gets the local Whisper model name.

    Returns:
        model (str): Whisper model name
    """
    return _read_config_json().get("whisper_model", "base")

def get_whisper_device() -> str:
    """
    Gets the target device for Whisper inference.

    Returns:
        device (str): Whisper device
    """
    return _read_config_json().get("whisper_device", "auto")

def get_whisper_compute_type() -> str:
    """
    Gets the compute type for Whisper inference.

    Returns:
        compute_type (str): Whisper compute type
    """
    return _read_config_json().get("whisper_compute_type", "int8")
    
def equalize_subtitles(srt_path: str, max_chars: int = 10) -> None:
    """
    Equalizes the subtitles in a SRT file.

    Args:
        srt_path (str): The path to the SRT file
        max_chars (int): The maximum amount of characters in a subtitle

    Returns:
        None
    """
    try:
        with open(srt_path, "r", encoding="utf-8") as file:
            content = file.read()
    except Exception:
        return

    blocks = [block for block in content.split("\n\n") if block.strip()]
    rewritten_blocks = []

    for block in blocks:
        lines = [line.rstrip("\r") for line in block.splitlines()]
        if len(lines) < 3:
            rewritten_blocks.append(block.strip())
            continue

        index_line = lines[0]
        timing_line = lines[1]
        payload_lines = [part.strip() for part in lines[2:] if part.strip()]
        if not payload_lines:
            rewritten_blocks.append("\n".join([index_line, timing_line]).strip())
            continue

        speaker_line = None
        if payload_lines[0].startswith(">> "):
            speaker_line = payload_lines[0]
            payload_lines = payload_lines[1:]

        text_line = " ".join(payload_lines).strip()
        wrapped_lines = textwrap.wrap(
            text_line,
            width=max(1, int(max_chars)),
            break_long_words=False,
            break_on_hyphens=False,
        ) or [text_line]

        content_lines = ([speaker_line] if speaker_line else []) + wrapped_lines

        rewritten_blocks.append(
            "\n".join([index_line, timing_line] + content_lines).strip()
        )

    with open(srt_path, "w", encoding="utf-8") as file:
        file.write("\n\n".join(rewritten_blocks).strip() + "\n")
    
def get_font() -> str:
    """
    Gets the font from the config file.

    Returns:
        font (str): The font
    """
    return _read_config_json()["font"]

def get_fonts_dir() -> str:
    """
    Gets the fonts directory.

    Returns:
        dir (str): The fonts directory
    """
    return os.path.join(ROOT_DIR, "fonts")

def get_imagemagick_path() -> str:
    """
    Gets the path to ImageMagick.

    Returns:
        path (str): The path to ImageMagick
    """
    return _read_config_json()["imagemagick_path"]

def get_script_sentence_length() -> int:
    """
    Gets the forced script's sentence length.
    In case there is no sentence length in config, returns a longer
    long-form default.

    Returns:
        length (int): Length of script's sentence
    """
    config_json = _read_config_json()
    if config_json.get("script_sentence_length") is not None:
        return config_json["script_sentence_length"]
    return 24

def get_output_dir() -> str:
    """
    Gets the stable output directory used for completed videos.

    Returns:
        path (str): Output directory path
    """
    return os.path.join(ROOT_DIR, "output")

def get_backup_videos_dir() -> str:
    """
    Gets the backup directory used for generated videos.

    Returns:
        path (str): Backup directory path
    """
    return os.path.join(ROOT_DIR, ".mp_backup_videos")

def get_firefox_binary_path() -> str:
    """
    Gets the Firefox binary path from config or common Windows install locations.

    Returns:
        path (str): Firefox binary path, or empty string if not found
    """
    configured = _read_config_json().get("firefox_binary_path", "").strip()

    if configured:
        return configured

    if os.name == "nt":
        candidates = [
            os.path.join(os.environ.get("PROGRAMFILES", ""), "Mozilla Firefox", "firefox.exe"),
            os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), "Mozilla Firefox", "firefox.exe"),
        ]
        for candidate in candidates:
            if candidate and os.path.exists(candidate):
                return candidate

    return ""

def get_image_generation_retries() -> int:
    """
    Gets the retry count for Gemini image generation.

    Returns:
        retries (int): Number of retries
    """
    return int(_read_config_json().get("image_generation_retries", 4))

def get_image_generation_backoff_seconds() -> int:
    """
    Gets the base backoff for Gemini image generation.

    Returns:
        seconds (int): Base backoff in seconds
    """
    return int(_read_config_json().get("image_generation_backoff_seconds", 4))

def get_affiliate_link() -> str:
    """
    Gets the default affiliate link used in generated marketing assets.

    Returns:
        link (str): Affiliate link or empty string
    """
    return _read_config_json().get("affiliate_link", "").strip()

def get_affiliate_product_name() -> str:
    """
    Gets the product name used in generated marketing assets.

    Returns:
        name (str): Product name or empty string
    """
    return _read_config_json().get("affiliate_product_name", "").strip()

def get_affiliate_cta() -> str:
    """
    Gets the CTA template used for generated marketing assets.

    Returns:
        text (str): CTA text
    """
    return _read_config_json().get(
        "affiliate_cta",
        "Check the recommended tool in the description.",
    ).strip()

def get_affiliate_disclosure() -> str:
    """
    Gets the affiliate disclosure text.

    Returns:
        text (str): Disclosure text
    """
    return _read_config_json().get(
        "affiliate_disclosure",
        "Disclosure: I may earn a commission from qualifying purchases.",
    ).strip()

def get_affiliate_landing_page() -> str:
    """
    Gets the optional landing page used before the affiliate link.

    Returns:
        url (str): Landing page URL or empty string
    """
    return _read_config_json().get("affiliate_landing_page", "").strip()

def get_marketing_output_dir() -> str:
    """
    Gets the directory used for generated marketing assets.

    Returns:
        path (str): Marketing output directory
    """
    return os.path.join(ROOT_DIR, "output", "marketing")

def get_analytics_output_dir() -> str:
    """
    Gets the directory used for generated YouTube analytics snapshots.

    Returns:
        path (str): Analytics output directory
    """
    return os.path.join(ROOT_DIR, "output", "analytics")

def get_youtube_strategy_enabled() -> bool:
    """
    Gets whether YouTube Studio-guided strategy generation is enabled.

    Returns:
        enabled (bool): Feature flag
    """
    return bool(_read_config_json().get("youtube_strategy_enabled", True))

def get_youtube_strategy_lookback_count() -> int:
    """
    Gets how many recent cached uploads should be considered for strategy analysis.

    Returns:
        count (int): Recent video count
    """
    return max(5, int(_read_config_json().get("youtube_strategy_lookback_count", 12)))

def get_batch_history_upload_count() -> int:
    """
    Gets the default number of history videos to batch upload.

    Returns:
        count (int): Upload count
    """
    return int(_read_config_json().get("batch_history_upload_count", 3))

def get_auto_upload_check_minutes() -> int:
    """
    Gets the interval in minutes between automatic upload readiness checks.

    Returns:
        minutes (int): Polling interval
    """
    return int(_read_config_json().get("auto_upload_check_minutes", 60))

def get_gemini_video_model() -> str:
    """
    Gets the Gemini/Veo video generation model.

    Returns:
        model (str): Model name
    """
    return _read_config_json().get("gemini_video_model", "veo-3.0-fast-generate-001")

def get_gemini_video_poll_seconds() -> int:
    """
    Gets the polling interval for Gemini video generation operations.

    Returns:
        seconds (int): Poll interval
    """
    return int(_read_config_json().get("gemini_video_poll_seconds", 10))

def get_huggingface_token() -> str:
    """
    Gets the Hugging Face token from config or environment.

    Returns:
        token (str): Token or empty string
    """
    configured = _read_config_json().get("huggingface_token", "").strip()

    return (
        configured
        or os.environ.get("HF_TOKEN", "").strip()
        or os.environ.get("HUGGINGFACE_HUB_TOKEN", "").strip()
    )

def get_podcast_channel_name() -> str:
    """
    Gets the branded channel name used for podcast-mode intros and outros.

    Returns:
        name (str): Channel name
    """
    return _read_config_json().get("podcast_channel_name", "Big Shots' Take").strip() or "Big Shots' Take"

def get_podcast_channel_tagline() -> str:
    """
    Gets the branded tagline used for podcast-mode intros and outros.

    Returns:
        tagline (str): Channel tagline
    """
    default_value = "Big names, bold opinions, and real conversations about the hottest topics in the world right now."
    return _read_config_json().get("podcast_channel_tagline", default_value).strip() or default_value

def get_podcast_host_name() -> str:
    """
    Gets the default podcast host name.

    Returns:
        name (str): Host name
    """
    return _read_config_json().get("podcast_host_name", "Maya").strip() or "Maya"

def get_podcast_host_role() -> str:
    """
    Gets the default podcast host role label.

    Returns:
        role (str): Host role
    """
    return _read_config_json().get("podcast_host_role", "Host").strip() or "Host"

def get_podcast_host_gender() -> str:
    """
    Gets the default podcast host gender for voice selection.

    Returns:
        gender (str): Host gender
    """
    return _read_config_json().get("podcast_host_gender", "female").strip() or "female"

def get_podcast_host_voice() -> str:
    """
    Gets the fixed TTS voice used for the podcast host.

    Returns:
        voice (str): Voice name
    """
    return _read_config_json().get("podcast_host_voice", "Bella").strip() or "Bella"

def get_podcast_audio_provider() -> str:
    """
    Gets the podcast audio backend strategy.

    Returns:
        provider (str): Podcast audio mode
    """
    return _read_config_json().get("podcast_audio_provider", "scripted_gemini_tts").strip().lower() or "scripted_gemini_tts"
