import os
import re
import random
import zipfile
import requests
import platform
import subprocess

from status import *
from config import *

DEFAULT_SONG_ARCHIVE_URLS = []


def close_running_selenium_instances() -> None:
    """
    Closes any running Selenium instances.

    Returns:
        None
    """
    try:
        info(" => Closing running Selenium instances...")

        if platform.system() == "Windows":
            powershell_script = r"""
$targets = @()
$targets += Get-CimInstance Win32_Process -Filter "Name = 'geckodriver.exe'" -ErrorAction SilentlyContinue
$targets += Get-CimInstance Win32_Process -Filter "Name = 'firefox.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
        ($_.CommandLine -like '*-marionette*') -or
        ($_.CommandLine -like '*--marionette*')
    }

$targets |
    Sort-Object ProcessId -Unique |
    ForEach-Object {
        try {
            Stop-Process -Id $_.ProcessId -Force -ErrorAction Stop
        } catch {
        }
    }
"""
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", powershell_script],
                check=False,
                capture_output=True,
                text=True,
            )
        else:
            subprocess.run(["pkill", "-f", "geckodriver"], check=False)
            subprocess.run(["pkill", "-f", "firefox.*-marionette"], check=False)

        success(" => Closed running Selenium instances.")

    except Exception as e:
        error(f"Error occurred while closing running Selenium instances: {str(e)}")


def build_url(youtube_video_id: str) -> str:
    """
    Builds the URL to the YouTube video.

    Args:
        youtube_video_id (str): The YouTube video ID.

    Returns:
        url (str): The URL to the YouTube video.
    """
    return f"https://www.youtube.com/watch?v={youtube_video_id}"


def rem_temp_files() -> None:
    """
    Removes temporary files in the `.mp` directory.

    Returns:
        None
    """
    # Path to the `.mp` directory
    mp_dir = os.path.join(ROOT_DIR, ".mp")

    if not os.path.isdir(mp_dir):
        return

    removable_suffixes = (".tmp", ".temp", ".part", ".crdownload")

    for file in os.listdir(mp_dir):
        if file.endswith(removable_suffixes):
            os.remove(os.path.join(mp_dir, file))


def fetch_songs() -> None:
    """
    Downloads songs into songs/ directory to use with geneated videos.

    Returns:
        None
    """
    try:
        info(f" => Fetching songs...")

        files_dir = os.path.join(ROOT_DIR, "Songs")
        if not os.path.exists(files_dir):
            os.mkdir(files_dir)
            if get_verbose():
                info(f" => Created directory: {files_dir}")
        else:
            existing_audio_files = [
                name
                for name in os.listdir(files_dir)
                if os.path.isfile(os.path.join(files_dir, name))
                and name.lower().endswith((".mp3", ".wav", ".m4a", ".aac", ".ogg"))
            ]
            if len(existing_audio_files) > 0:
                return

        configured_url = get_zip_url().strip()
        download_urls = [configured_url] if configured_url else []
        download_urls.extend(DEFAULT_SONG_ARCHIVE_URLS)

        archive_path = os.path.join(files_dir, "songs.zip")
        downloaded = False

        for download_url in download_urls:
            try:
                response = requests.get(download_url, timeout=60)
                response.raise_for_status()

                with open(archive_path, "wb") as file:
                    file.write(response.content)

                SAFE_EXTENSIONS = (".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac")
                with zipfile.ZipFile(archive_path, "r") as zf:
                    for member in zf.namelist():
                        basename = os.path.basename(member)
                        if not basename or not basename.lower().endswith(SAFE_EXTENSIONS):
                            warning(f"Skipping non-audio file in archive: {member}")
                            continue
                        if ".." in member or member.startswith("/"):
                            warning(f"Skipping suspicious path in archive: {member}")
                            continue
                        zf.extract(member, files_dir)

                downloaded = True
                break
            except Exception as err:
                warning(f"Failed to fetch songs from {download_url}: {err}")

        if not downloaded:
            raise RuntimeError(
                "Could not download a valid songs archive from any configured URL"
            )

        # Remove the zip file
        if os.path.exists(archive_path):
            os.remove(archive_path)

        success(" => Downloaded Songs to ../Songs.")

    except Exception as e:
        error(f"Error occurred while fetching songs: {str(e)}")


def choose_random_song() -> str:
    """
    Chooses a random song from the songs/ directory.

    Returns:
        str: The path to the chosen song.
    """
    try:
        songs_dir = os.path.join(ROOT_DIR, "Songs")
        songs = [
            name
            for name in os.listdir(songs_dir)
            if os.path.isfile(os.path.join(songs_dir, name))
            and name.lower().endswith((".mp3", ".wav", ".m4a", ".aac", ".ogg"))
        ]
        if len(songs) == 0:
            warning("No background music found in Songs directory. Continuing with TTS only.")
            return None
        song = random.choice(songs)
        success(f" => Chose song: {song}")
        return os.path.join(ROOT_DIR, "Songs", song)
    except Exception as e:
        warning(f"Error occurred while choosing random song: {str(e)}")
        return None


def choose_song_for_context(subject: str = "", script: str = "") -> str:
    """
    Chooses background music that better matches the video's topic and tone.

    War / battle content prefers more intense tracks.
    Historical events / human stories prefer softer, warmer tracks.
    """
    try:
        songs_dir = os.path.join(ROOT_DIR, "Songs")
        songs = [
            name
            for name in os.listdir(songs_dir)
            if os.path.isfile(os.path.join(songs_dir, name))
            and name.lower().endswith((".mp3", ".wav", ".m4a", ".aac", ".ogg"))
        ]
        if not songs:
            warning("No background music found in Songs directory. Continuing with TTS only.")
            return None

        combined_text = f"{subject} {script}".lower()
        combined_text = re.sub(r"[^a-z0-9\s-]", " ", combined_text)

        war_keywords = {
            "war", "battle", "siege", "invasion", "empire", "army", "navy", "soldier",
            "tank", "assassin", "assassination", "revolt", "revolution", "massacre",
            "conquest", "front", "weapon", "bomb", "ww1", "ww2", "rome fell", "fall",
        }
        warm_keywords = {
            "love", "family", "culture", "tradition", "artist", "music", "poet",
            "inventor", "discovery", "found", "founded", "rescued", "survived",
            "letters", "queen", "king", "child", "wedding", "friendship",
            "city", "library", "temple", "journey", "explorer",
        }
        mystery_keywords = {
            "mystery", "secret", "unknown", "lost", "hidden", "legend", "myth",
            "disappeared", "vanished", "unsolved", "strange", "curse",
        }

        def has_any(keywords):
            return any(keyword in combined_text for keyword in keywords)

        mood = "neutral"
        if has_any(war_keywords):
            mood = "war"
        elif has_any(warm_keywords):
            mood = "warm"
        elif has_any(mystery_keywords):
            mood = "mystery"

        song_groups = {
            "war": [
                "Cinematic_Battle_Drums.mp3",
                "Cinematic_Battle_Drums.wav",
                "Minimal_Tech_Bed.mp3",
                "Minimal_Tech_Bed.wav",
                "Bright_Promo_Loop.mp3",
                "Bright_Promo_Loop.wav",
            ],
            "warm": [
                "Warm_Historical_Piano.mp3",
                "Warm_Historical_Piano.wav",
                "Soft_Piano_Style_Pad.mp3",
                "Soft_Piano_Style_Pad.wav",
                "Calm_Ambient_Bed.mp3",
                "Calm_Ambient_Bed.wav",
            ],
            "mystery": [
                "LoFi_Explainer_Bed.mp3",
                "LoFi_Explainer_Bed.wav",
                "Minimal_Tech_Bed.mp3",
                "Minimal_Tech_Bed.wav",
                "Calm_Ambient_Bed.mp3",
                "Calm_Ambient_Bed.wav",
            ],
            "neutral": [
                "Travel_Vlog_Backing.mp3",
                "Travel_Vlog_Backing.wav",
                "LoFi_Explainer_Bed.mp3",
                "LoFi_Explainer_Bed.wav",
                "Cheerful_Ad_Cut.mp3",
                "Cheerful_Ad_Cut.wav",
            ],
        }

        preferred = [
            os.path.join(songs_dir, song_name)
            for song_name in song_groups[mood]
            if os.path.exists(os.path.join(songs_dir, song_name))
        ]

        if not preferred:
            preferred = [os.path.join(songs_dir, song_name) for song_name in songs]

        selected_song = random.choice(preferred)
        success(f" => Chose {mood} song: {os.path.basename(selected_song)}")
        return selected_song
    except Exception as e:
        warning(f"Error occurred while choosing contextual song: {str(e)}")
        return choose_random_song()
