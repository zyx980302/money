import re
import base64
import json
import time
import os
import ctypes
import shutil
import subprocess
import traceback
import textwrap
import requests
import assemblyai as aai
from collections import Counter
import xml.etree.ElementTree as ET
from PIL import Image

from utils import *
from cache import *
from .NotebookLMPodcast import NotebookLMPodcast
from .Tts import TTS
from browser import create_firefox_driver
from llm_provider import generate_text
from config import *
from status import *
from uuid import uuid4
from constants import *
from typing import Callable, List, Optional
from moviepy.editor import (
    AudioFileClip,
    ColorClip,
    CompositeAudioClip,
    CompositeVideoClip,
    ImageClip,
    TextClip,
    VideoFileClip,
    afx,
    concatenate_videoclips,
)
from termcolor import colored
from moviepy.video.fx.all import crop
from moviepy.config import change_settings
from proglog import ProgressBarLogger
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from moviepy.video.tools.subtitles import SubtitlesClip
from datetime import datetime

# Set ImageMagick Path
change_settings({"IMAGEMAGICK_BINARY": get_imagemagick_path()})

# Pillow 10+ removed Image.ANTIALIAS, but MoviePy 1.0.3 still references it.
if not hasattr(Image, "ANTIALIAS") and hasattr(Image, "Resampling"):
    Image.ANTIALIAS = Image.Resampling.LANCZOS


class RenderProgressLogger(ProgressBarLogger):
    def __init__(self, callback: Optional[Callable[[int, str], None]], start_progress: int, end_progress: int):
        super().__init__()
        self.progress_callback = callback
        self.start_progress = start_progress
        self.end_progress = max(start_progress, end_progress)
        self._last_progress = -1

    def bars_callback(self, bar, attr, value, old_value=None):
        super().bars_callback(bar, attr, value, old_value)
        if self.progress_callback is None or bar != "t":
            return

        bar_state = self.bars.get(bar, {})
        total = bar_state.get("total") or 0
        index = bar_state.get("index") or 0
        if total <= 0:
            return

        ratio = max(0.0, min(1.0, float(index) / float(total)))
        progress = self.start_progress + int((self.end_progress - self.start_progress) * ratio)
        if progress != self._last_progress:
            self._last_progress = progress
            self.progress_callback(progress, f"Rendering final video... {int(ratio * 100)}%")


PODCAST_FEMALE_VOICES = ["Bella", "Luna", "Rosie", "Kiki"]
PODCAST_MALE_VOICES = ["Hugo", "Jasper", "Bruno", "Leo"]
PODCAST_NEUTRAL_VOICES = ["Bella", "Hugo", "Luna", "Jasper"]


class YouTube:
    """
    Class for YouTube Automation.

    Steps to create a YouTube video:
    1. Generate a topic [DONE]
    2. Generate a script [DONE]
    3. Generate metadata (Title, Description, Tags) [DONE]
    4. Generate AI Image Prompts [DONE]
    4. Generate Images based on generated Prompts [DONE]
    5. Convert Text-to-Speech [DONE]
    6. Show images each for n seconds, n: Duration of TTS / Amount of images [DONE]
    7. Combine Concatenated Images with the Text-to-Speech [DONE]
    """

    def __init__(
        self,
        account_uuid: str,
        account_nickname: str,
        fp_profile_path: str,
        niche: str,
        language: str,
        progress_callback: Optional[Callable[[int, str], None]] = None,
        batch_context: Optional[dict] = None,
    ) -> None:
        """
        Constructor for YouTube Class.

        Args:
            account_uuid (str): The unique identifier for the YouTube account.
            account_nickname (str): The nickname for the YouTube account.
            fp_profile_path (str): Path to the firefox profile that is logged into the specificed YouTube Account.
            niche (str): The niche of the provided YouTube Channel.
            language (str): The language of the Automation.

        Returns:
            None
        """
        self._account_uuid: str = account_uuid
        self._account_nickname: str = account_nickname
        self._fp_profile_path: str = fp_profile_path
        self._niche: str = niche
        self._language: str = language
        self._progress_callback = progress_callback
        self._batch_context = batch_context or {}

        if not os.path.isdir(self._fp_profile_path):
            raise ValueError(
                f"Firefox profile path does not exist or is not a directory: {self._fp_profile_path}"
            )

        self.browser = None
        self.reset_generation_state()

    def emit_progress(self, progress: int, message: str) -> None:
        """
        Sends granular progress updates back to callers such as the control panel.
        """
        if self._progress_callback is not None:
            self._progress_callback(progress, message)

    @property
    def niche(self) -> str:
        """
        Getter Method for the niche.

        Returns:
            niche (str): The niche
        """
        return self._niche

    @property
    def language(self) -> str:
        """
        Getter Method for the language to use.

        Returns:
            language (str): The language
        """
        return self._language

    def is_podcast_mode(self) -> bool:
        raw_label = f"{self._account_nickname} {self._niche}"
        account_id = str(getattr(self, "_account_uuid", "")).lower()
        label = raw_label.lower()
        return (
            "podcast" in account_id
            or any(token in label for token in ("podcast", "roundtable", "panel", "debate"))
        )

    def get_podcast_brand_profile(self) -> dict:
        return {
            "channel_name": get_podcast_channel_name(),
            "channel_tagline": get_podcast_channel_tagline(),
            "host_name": get_podcast_host_name(),
            "host_role": get_podcast_host_role(),
            "host_gender": self._normalize_gender(get_podcast_host_gender()),
            "host_voice": get_podcast_host_voice(),
        }

    def get_podcast_panelists(self) -> List[dict]:
        brand = self.get_podcast_brand_profile()
        return [
            {
                "speaker": brand["host_name"],
                "role": brand["host_role"],
                "gender": brand["host_gender"],
                "voice": brand["host_voice"],
                "is_host": True,
            },
            {
                "speaker": "Ethan Cole",
                "role": "Policy Analyst",
                "gender": "male",
                "voice": "Hugo",
                "is_host": False,
            },
            {
                "speaker": "Zoe Bennett",
                "role": "Markets Reporter",
                "gender": "female",
                "voice": "Luna",
                "is_host": False,
            },
            {
                "speaker": "Marcus Hale",
                "role": "National Security Commentator",
                "gender": "male",
                "voice": "Jasper",
                "is_host": False,
            },
        ]

    def _get_podcast_guests(self, participants: Optional[List[dict]] = None) -> List[dict]:
        source = participants or self.podcast_participants or self.get_podcast_panelists()
        return [participant for participant in source if not participant.get("is_host")]

    def _get_guest_name_list(self, participants: Optional[List[dict]] = None, limit: int = 3) -> List[str]:
        names = []
        for guest in self._get_podcast_guests(participants):
            name = str(guest.get("speaker", "")).strip()
            if name:
                names.append(name)
        return names[: max(1, limit)]

    def _format_guest_name_list(self, names: List[str]) -> str:
        cleaned = [str(name).strip() for name in names if str(name).strip()]
        if not cleaned:
            return ""
        if len(cleaned) == 1:
            return cleaned[0]
        if len(cleaned) == 2:
            return f"{cleaned[0]} and {cleaned[1]}"
        return f"{', '.join(cleaned[:-1])}, and {cleaned[-1]}"

    def _ensure_podcast_title_has_guest_names(self, raw_title: str, participants: Optional[List[dict]] = None) -> str:
        title = re.sub(r"\s+", " ", str(raw_title or "").strip().strip('"'))
        guest_names = self._get_guest_name_list(participants, limit=3)
        if not title:
            title = self._truncate_text(self.subject or "Big Shots' Take Roundtable", 78)
        if not guest_names:
            return self._truncate_text(title, 100)

        guests_blob = ", ".join(guest_names[:-1] + ([f"& {guest_names[-1]}"] if len(guest_names) > 1 else []))
        normalized_title = title.lower()
        if all(name.lower() not in normalized_title for name in guest_names):
            title = f"{title} | {guests_blob}"

        if len(title) <= 100:
            return title

        shortened_guests = ", ".join(guest_names[:2])
        if shortened_guests and all(name.lower() not in normalized_title for name in guest_names[:2]):
            title = f"{self._truncate_text(raw_title, 78)} | {shortened_guests}"

        return self._truncate_text(title, 100)

    def _build_podcast_hero_image_prompt(self, participants: Optional[List[dict]], topic: str) -> str:
        brand = self.podcast_brand or self.get_podcast_brand_profile()
        host_name = brand.get("host_name", "Maya")
        guest_names = self._format_guest_name_list(self._get_guest_name_list(participants, limit=4))
        topic_text = self._truncate_text(topic, 150)
        guest_phrase = f"featured guests {guest_names}, " if guest_names else ""
        return self._truncate_text(
            (
                "premium current-affairs video podcast hero frame, cinematic studio lighting, "
                f"host {host_name} leading a roundtable discussion on {topic_text}, "
                f"{guest_phrase}broadcast-grade composition, confident eye contact, "
                "editorial photography, dramatic but realistic atmosphere, no text, no watermark"
            ),
            220,
        )

    def _speaker_key(self, value: str) -> str:
        return re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", str(value or "").strip().lower())

    def _normalize_gender(self, value: str) -> str:
        normalized = str(value or "").strip().lower()
        if normalized in {"female", "woman", "women", "f", "girl", "女士", "女性", "女"}:
            return "female"
        if normalized in {"male", "man", "men", "m", "boy", "先生", "男性", "男"}:
            return "male"
        return "unknown"

    def _voice_pool_for_gender(self, gender: str) -> List[str]:
        normalized_gender = self._normalize_gender(gender)
        if normalized_gender == "female":
            return PODCAST_FEMALE_VOICES[:]
        if normalized_gender == "male":
            return PODCAST_MALE_VOICES[:]
        return PODCAST_NEUTRAL_VOICES[:]

    def _resolve_podcast_gender_map(self, participants: List[dict], topic: str) -> dict:
        unresolved = [
            {
                "speaker": str(participant.get("speaker", "")).strip(),
                "role": str(participant.get("role", "")).strip(),
            }
            for participant in participants
            if participant.get("speaker") and self._normalize_gender(participant.get("gender")) == "unknown"
        ]
        if not unresolved:
            return {}

        try:
            prompt = f"""
            Determine the likely gender for the public figures below, based on widely known public information.
            Return ONLY valid JSON mapping each speaker name to one of: male, female, unknown.
            If you are not confident, return unknown.

            Topic context: {topic}
            Participants:
            {json.dumps(unresolved, ensure_ascii=False)}
            """
            resolved = self._extract_json_object(self.generate_gemini_text(prompt))
            if isinstance(resolved, dict):
                return {
                    str(name).strip(): self._normalize_gender(gender)
                    for name, gender in resolved.items()
                    if str(name).strip()
                }
        except Exception as exc:
            warning(f"Failed to resolve podcast guest genders with Gemini. Using fallback voice mapping: {exc}")

        return {}

    def _assign_podcast_voices(self, participants: List[dict], brand: dict) -> List[dict]:
        assigned = []
        used_voices = set()
        host_name = str(brand.get("host_name", "")).strip()
        host_voice = str(brand.get("host_voice", "Bella")).strip() or "Bella"

        for participant in participants:
            record = dict(participant)
            speaker = str(record.get("speaker", "")).strip()
            gender = self._normalize_gender(record.get("gender"))
            is_host = bool(record.get("is_host")) or speaker == host_name

            if is_host:
                record["is_host"] = True
                record["voice"] = host_voice
                record["gender"] = self._normalize_gender(record.get("gender") or brand.get("host_gender"))
                used_voices.add(host_voice)
                assigned.append(record)
                continue

            preferred_voice = str(record.get("voice", "")).strip()
            voice_pool = self._voice_pool_for_gender(gender)
            selected_voice = preferred_voice if preferred_voice in voice_pool else ""

            if not selected_voice:
                for candidate_voice in voice_pool:
                    if candidate_voice not in used_voices:
                        selected_voice = candidate_voice
                        break

            if not selected_voice:
                selected_voice = voice_pool[0] if voice_pool else host_voice

            record["voice"] = selected_voice
            record["gender"] = gender
            used_voices.add(selected_voice)
            assigned.append(record)

        return assigned

    def _normalize_podcast_participants(self, package: dict, brand: dict, topic: str) -> List[dict]:
        participants = []
        host = package.get("host")
        if isinstance(host, dict):
            participants.append(
                {
                    "speaker": str(host.get("speaker", "")).strip() or brand["host_name"],
                    "role": str(host.get("role", "")).strip() or brand["host_role"],
                    "gender": self._normalize_gender(host.get("gender") or brand["host_gender"]),
                    "voice": str(host.get("voice", "")).strip() or brand["host_voice"],
                    "is_host": True,
                }
            )
        else:
            participants.append(
                {
                    "speaker": brand["host_name"],
                    "role": brand["host_role"],
                    "gender": brand["host_gender"],
                    "voice": brand["host_voice"],
                    "is_host": True,
                }
            )

        for guest in package.get("panelists", []):
            if not isinstance(guest, dict):
                continue
            speaker = str(guest.get("speaker", "")).strip()
            role = str(guest.get("role", "")).strip()
            if not speaker or not role:
                continue
            if self._speaker_key(speaker) == self._speaker_key(brand["host_name"]):
                continue
            participants.append(
                {
                    "speaker": speaker,
                    "role": role,
                    "gender": self._normalize_gender(guest.get("gender")),
                    "voice": str(guest.get("voice", "")).strip(),
                    "why_chosen": self._truncate_text(str(guest.get("why_chosen", "")).strip(), 180),
                    "is_host": False,
                }
            )

        if len(participants) <= 1:
            participants = self.get_podcast_panelists()

        gender_map = self._resolve_podcast_gender_map(participants, topic)
        for participant in participants:
            speaker = participant.get("speaker", "")
            if self._normalize_gender(participant.get("gender")) == "unknown":
                participant["gender"] = gender_map.get(speaker, participant.get("gender", "unknown"))
            participant["gender"] = self._normalize_gender(participant.get("gender"))

        return self._assign_podcast_voices(participants, brand)

    def _build_podcast_intro_turn(self, host: dict, guests: List[dict], topic: str, brand: dict) -> dict:
        guest_block = ", ".join([str(guest["speaker"]).strip() for guest in guests[:4] if guest.get("speaker")])
        guest_sentence = f"Joining me are {guest_block}. " if guest_block else ""
        clean_topic = self._truncate_text(str(topic or "").strip().rstrip(".!?"), 170)
        intro_text = (
            f"Welcome to {brand['channel_name']}. {brand['channel_tagline']} I'm {host['speaker']}, and today we're unpacking {clean_topic}. "
            f"{guest_sentence}Let's get into what actually matters here."
        ).strip()
        return {
            "speaker": host["speaker"],
            "role": host["role"],
            "gender": host["gender"],
            "voice": host["voice"],
            "is_host": True,
            "text": self._truncate_text(intro_text, 420),
        }

    def _build_podcast_outro_turn(self, host: dict, topic: str, brand: dict) -> dict:
        clean_topic = self._truncate_text(str(topic or "").strip().rstrip(".!?"), 170)
        outro_text = (
            f"That's today's {brand['channel_name']} on {clean_topic}. If you want more big names, bold opinions, and real "
            f"conversations about the hottest stories shaping America and the world, subscribe and we'll see you in the next episode."
        )
        return {
            "speaker": host["speaker"],
            "role": host["role"],
            "gender": host["gender"],
            "voice": host["voice"],
            "is_host": True,
            "text": self._truncate_text(outro_text, 420),
        }

    def _build_podcast_cold_open_turn(self, host: dict, topic: str) -> dict:
        clean_topic = self._truncate_text(str(topic or "").strip().rstrip(".!?"), 150)
        text = (
            f"Before we start, here's the blunt truth. {clean_topic}. "
            f"And the fight over what happens next could hit markets, policy, and power all at once."
        )
        return {
            "speaker": host["speaker"],
            "role": host["role"],
            "gender": host["gender"],
            "voice": host["voice"],
            "is_host": True,
            "segment": "cold_open",
            "text": self._truncate_text(text, 360),
        }

    def _podcast_role_style(self, turn: dict, index: int, total_turns: int) -> dict:
        role = str(turn.get("role", "")).lower()
        is_host = bool(turn.get("is_host"))
        style = {
            "speed": 1.05,
            "pause_ms": 150,
            "delivery_style": "confident, conversational, and direct",
        }

        if is_host:
            style.update({"speed": 1.07, "pause_ms": 170, "delivery_style": "sharp moderator cadence"})
            if index == 0:
                style.update({"speed": 1.08, "pause_ms": 210, "delivery_style": "cold open teaser"})
            elif index == 1:
                style.update({"speed": 1.07, "pause_ms": 190, "delivery_style": "welcoming branded intro"})
            elif index == max(0, total_turns - 1):
                style.update({"speed": 1.05, "pause_ms": 210, "delivery_style": "clean closing sign-off"})
        elif "markets" in role or "reporter" in role:
            style.update({"speed": 1.07, "pause_ms": 140, "delivery_style": "fast, crisp, newsroom energy"})
        elif "policy" in role or "econom" in role or "analyst" in role:
            style.update({"speed": 1.04, "pause_ms": 160, "delivery_style": "calm, analytical, systems-first"})
        elif "security" in role or "commentator" in role:
            style.update({"speed": 1.03, "pause_ms": 170, "delivery_style": "grave, strategic, high-stakes"})

        return style

    def _humanize_podcast_tts_text(self, text: str, turn: dict, style: dict) -> str:
        spoken = re.sub(r"\s+", " ", str(text or "").strip())
        if str(self.language).lower().startswith("english"):
            spoken = re.sub(r"[\u4e00-\u9fff]+", " ", spoken)
        spoken = spoken.replace(" - ", ", ").replace(";", ", ").replace(":", ", ")
        spoken = re.sub(r"\((.*?)\)", r"\1", spoken)
        spoken = re.sub(r"\s+,", ",", spoken)
        spoken = re.sub(r"\bHowever,\s*", "But ", spoken)
        spoken = re.sub(r"\bMoreover,\s*", "And ", spoken)
        spoken = re.sub(r"\bTherefore,\s*", "So ", spoken)
        spoken = re.sub(r"\bIn other words,\s*", "Put simply, ", spoken)
        spoken = re.sub(r"\bit is\b", "it's", spoken, flags=re.IGNORECASE)
        spoken = re.sub(r"\bthat is\b", "that's", spoken, flags=re.IGNORECASE)
        spoken = re.sub(r"\bdo not\b", "don't", spoken, flags=re.IGNORECASE)
        spoken = re.sub(r"\bcannot\b", "can't", spoken, flags=re.IGNORECASE)
        spoken = re.sub(r"\bwill not\b", "won't", spoken, flags=re.IGNORECASE)

        is_host = bool(turn.get("is_host"))
        role = str(turn.get("role", "")).lower()

        if is_host and not spoken.lower().startswith(("welcome", "before we start", "that's today's")):
            if "?" in spoken:
                spoken = re.sub(r"^", "Look, ", spoken, count=1) if len(spoken.split()) > 14 else spoken
            elif len(spoken.split()) > 22 and not spoken.lower().startswith(("look,", "here's", "so,")):
                spoken = f"Here's the thing, {spoken[0].lower() + spoken[1:]}" if len(spoken) > 1 else spoken
        elif "markets" in role or "reporter" in role:
            spoken = re.sub(r"\bmeanwhile\b", "at the same time", spoken, flags=re.IGNORECASE)
        elif "policy" in role or "analyst" in role:
            spoken = re.sub(r"\bthe key point is\b", "the real issue is", spoken, flags=re.IGNORECASE)
        elif "security" in role or "commentator" in role:
            spoken = re.sub(r"\bthis means\b", "the risk is", spoken, flags=re.IGNORECASE)

        if spoken and spoken[-1] not in ".!?":
            spoken += "."
        return self._truncate_text(spoken, 420)

    def _prepare_turn_for_tts(self, turn: dict, index: int, total_turns: int) -> dict:
        prepared = dict(turn)
        base_text = re.sub(r"\s+", " ", str(prepared.get("text", "")).strip())
        if str(self.language).lower().startswith("english"):
            base_text = re.sub(r"[\u4e00-\u9fff]+", " ", base_text)
            base_text = re.sub(r"\s+", " ", base_text).strip()
        style = self._podcast_role_style(prepared, index, total_turns)
        spoken_text = self._humanize_podcast_tts_text(base_text, prepared, style)

        speed = float(style["speed"])
        pause_ms = int(style["pause_ms"])
        if len(spoken_text.split()) > 40:
            speed = max(1.03, speed - 0.01)
            pause_ms += 20
        elif len(spoken_text.split()) < 18:
            speed = min(1.09, speed + 0.01)

        prepared["text"] = base_text if base_text and base_text[-1] in ".!?" else (base_text + "." if base_text else "")
        prepared["tts_text"] = spoken_text
        prepared["speed"] = round(speed, 2)
        prepared["pause_ms"] = int(pause_ms)
        prepared["delivery_style"] = style["delivery_style"]
        return prepared

    def _normalize_podcast_turns(self, turns: List[dict], participants: List[dict], topic: str, brand: dict) -> List[dict]:
        participant_map = {self._speaker_key(participant["speaker"]): participant for participant in participants}
        host = next((participant for participant in participants if participant.get("is_host")), participants[0])
        normalized_turns = []

        for turn in turns:
            if not isinstance(turn, dict):
                continue

            raw_speaker = str(turn.get("speaker", "")).strip()
            text = self._truncate_text(str(turn.get("text", "")).strip(), 420)
            if not raw_speaker or not text:
                continue

            if raw_speaker in {"主持", "主持人"}:
                raw_speaker = host["speaker"]
            raw_key = self._speaker_key(raw_speaker)
            matched = participant_map.get(raw_key)
            if matched is None and raw_key in {"host", "moderator", "主持", "主持人"}:
                matched = host
            if matched is None:
                matched = next(
                    (
                        participant
                        for key, participant in participant_map.items()
                        if raw_key and (raw_key in key or key in raw_key)
                    ),
                    None,
                )
            if matched is None:
                continue

            normalized_turns.append(
                {
                    "speaker": matched["speaker"],
                    "role": matched["role"],
                    "gender": matched["gender"],
                    "voice": matched["voice"],
                    "is_host": matched.get("is_host", False),
                    "segment": "discussion",
                    "text": text,
                }
            )

        if len(normalized_turns) < 8:
            raise RuntimeError("Gemini podcast package did not return enough usable dialogue turns.")

        intro_markers = ("welcome", "joining me", "today we're", "today we are", "before we start", "big shots")
        outro_markers = ("that's today's", "thanks for watching", "see you in the next", "subscribe")

        while normalized_turns and normalized_turns[0]["speaker"] == host["speaker"]:
            lead_text = normalized_turns[0]["text"].lower()
            if any(marker in lead_text for marker in intro_markers):
                normalized_turns = normalized_turns[1:]
                continue
            break

        while normalized_turns and normalized_turns[-1]["speaker"] == host["speaker"]:
            tail_text = normalized_turns[-1]["text"].lower()
            if any(marker in tail_text for marker in outro_markers):
                normalized_turns = normalized_turns[:-1]
                continue
            break

        cleaned_turns = []
        for idx, turn in enumerate(normalized_turns):
            turn_text = turn["text"].lower()
            if idx < 4 and turn["speaker"] == host["speaker"] and any(marker in turn_text for marker in intro_markers):
                continue
            cleaned_turns.append(turn)
        normalized_turns = cleaned_turns

        cold_open_turn = self._build_podcast_cold_open_turn(host, topic)
        intro_turn = self._build_podcast_intro_turn(
            host,
            [participant for participant in participants if not participant.get("is_host")],
            topic,
            brand,
        )
        intro_turn["segment"] = "intro"
        outro_turn = self._build_podcast_outro_turn(host, topic, brand)
        outro_turn["segment"] = "outro"
        episode_turns = [cold_open_turn, intro_turn] + normalized_turns[:22] + [outro_turn]
        return [
            self._prepare_turn_for_tts(turn, index, len(episode_turns))
            for index, turn in enumerate(episode_turns)
        ]

    def _make_text_clip(
        self,
        text: str,
        fontsize: int,
        size: tuple[int, int],
        color: str = "white",
        stroke_color: str = "black",
        stroke_width: int = 2,
        method: str = "caption",
        align: str = "center",
        interline: int = 0,
    ):
        return TextClip(
            text,
            font=self._overlay_font_path(),
            fontsize=fontsize,
            color=color,
            stroke_color=stroke_color,
            stroke_width=stroke_width,
            size=size,
            method=method,
            align=align,
            interline=interline,
        )

    def _overlay_font_path(self) -> str:
        windows_font = os.path.join(os.environ.get("WINDIR", "C:\\Windows"), "Fonts", "arialbd.ttf")
        if os.path.exists(windows_font):
            return windows_font
        return os.path.join(get_fonts_dir(), get_font())

    def _get_podcast_overlay_timing(self, target_duration: float) -> dict:
        intro_duration = min(3.2, max(2.4, target_duration * 0.045))
        outro_duration = min(4.0, max(2.8, target_duration * 0.06))
        outro_start = max(intro_duration + 1.0, target_duration - outro_duration)
        content_start = intro_duration
        content_end = max(content_start, outro_start)
        return {
            "intro_duration": intro_duration,
            "outro_duration": outro_duration,
            "outro_start": outro_start,
            "content_start": content_start,
            "content_end": content_end,
            "content_duration": max(0.0, content_end - content_start),
        }

    def _build_podcast_show_bug_clips(self, render_width: int, render_height: int, target_duration: float) -> List:
        brand = self.podcast_brand or self.get_podcast_brand_profile()
        subject = self._truncate_text(self.subject, 90)
        timing = self._get_podcast_overlay_timing(target_duration)
        content_start = timing["content_start"]
        content_duration = timing["content_duration"]
        if content_duration <= 0:
            return []

        bug_bg = (
            ColorClip((440, 60), color=(7, 10, 20))
            .set_opacity(0.62)
            .set_start(content_start)
            .set_duration(content_duration)
            .set_pos((36, 28))
        )
        bug_accent = (
            ColorClip((8, 60), color=(227, 38, 54))
            .set_start(content_start)
            .set_duration(content_duration)
            .set_pos((36, 28))
        )
        bug_title = (
            self._make_text_clip(brand["channel_name"], 30, (388, 34), color="#FFFFFF", stroke_width=1)
            .set_start(content_start)
            .set_duration(content_duration)
            .set_pos((54, 33))
        )
        bug_subtitle = (
            self._make_text_clip("Roundtable Podcast", 18, (388, 24), color="#FF5A66", stroke_width=1)
            .set_start(content_start)
            .set_duration(content_duration)
            .set_pos((54, 64))
        )

        topic_bg = (
            ColorClip((520, 54), color=(12, 16, 28))
            .set_opacity(0.50)
            .set_start(content_start)
            .set_duration(content_duration)
            .set_pos((max(36, render_width - 556), 32))
        )
        topic_text = (
            self._make_text_clip(subject, 22, (484, 34), color="#FFFFFF", stroke_width=1)
            .set_start(content_start)
            .set_duration(content_duration)
            .set_pos((max(54, render_width - 536), 42))
        )

        return [bug_bg, bug_accent, bug_title, bug_subtitle, topic_bg, topic_text]

    def _build_podcast_intro_outro_card_clips(self, render_width: int, render_height: int, target_duration: float) -> List:
        brand = self.podcast_brand or self.get_podcast_brand_profile()
        host_name = brand.get("host_name", "Maya")
        guest_names = self._get_guest_name_list(self.podcast_participants, limit=4)
        guest_label = "Featuring this episode"
        guest_roster = self._truncate_text(
            "\n".join([f"Host: {host_name}"] + guest_names) if guest_names else f"Host: {host_name}",
            160,
        )
        timing = self._get_podcast_overlay_timing(target_duration)
        intro_duration = timing["intro_duration"]
        outro_duration = timing["outro_duration"]
        outro_start = timing["outro_start"]

        intro_overlay = (
            ColorClip((render_width, render_height), color=(6, 8, 15))
            .set_opacity(0.48)
            .set_start(0)
            .set_duration(intro_duration)
        )
        intro_title = (
            self._make_text_clip(brand["channel_name"], 64, (render_width - 260, 90), color="#FFFFFF", stroke_width=2)
            .set_start(0.15)
            .set_duration(max(0.2, intro_duration - 0.15))
            .set_pos(("center", max(80, render_height // 2 - 250)))
        )
        intro_subject = (
            self._make_text_clip(self._truncate_text(self.subject, 90), 34, (render_width - 360, 90), color="#FF5A66", stroke_width=1)
            .set_start(0.25)
            .set_duration(max(0.2, intro_duration - 0.25))
            .set_pos(("center", max(160, render_height // 2 - 120)))
        )
        intro_tagline = (
            self._make_text_clip(brand["channel_tagline"], 22, (render_width - 420, 52), color="#FFFFFF", stroke_width=1)
            .set_start(0.45)
            .set_duration(max(0.2, intro_duration - 0.45))
            .set_pos(("center", max(245, render_height // 2 - 25)))
        )
        intro_guest_panel = (
            ColorClip((min(render_width - 220, 920), 210), color=(8, 12, 22))
            .set_opacity(0.76)
            .set_start(0.55)
            .set_duration(max(0.2, intro_duration - 0.55))
            .set_pos(("center", max(320, render_height // 2 + 52)))
        )
        intro_guest_label = (
            self._make_text_clip(guest_label, 28, (render_width - 420, 40), color="#FF5A66", stroke_width=2, method="label")
            .set_start(0.6)
            .set_duration(max(0.2, intro_duration - 0.6))
            .set_pos(("center", max(340, render_height // 2 + 72)))
        )
        intro_guests = (
            self._make_text_clip(guest_roster, 30, (render_width - 440, 150), color="#FFFFFF", stroke_width=2, interline=-2)
            .set_start(0.7)
            .set_duration(max(0.2, intro_duration - 0.7))
            .set_pos(("center", max(382, render_height // 2 + 112)))
        )

        outro_overlay = (
            ColorClip((render_width, render_height), color=(6, 8, 15))
            .set_opacity(0.40)
            .set_start(outro_start)
            .set_duration(outro_duration)
        )
        outro_title = (
            self._make_text_clip("Thanks for watching", 72, (render_width - 280, 100), color="#FFFFFF", stroke_width=2)
            .set_start(outro_start)
            .set_duration(outro_duration)
            .set_pos(("center", max(160, render_height // 2 - 90)))
        )
        outro_channel = (
            self._make_text_clip(brand["channel_name"], 56, (render_width - 280, 90), color="#FF5A66", stroke_width=1)
            .set_start(outro_start + 0.2)
            .set_duration(max(0.2, outro_duration - 0.2))
            .set_pos(("center", max(250, render_height // 2 + 10)))
        )
        outro_cta = (
            self._make_text_clip("Subscribe for more big names, bold opinions, and real conversations.", 28, (render_width - 320, 80), color="#FFFFFF", stroke_width=1)
            .set_start(outro_start + 0.4)
            .set_duration(max(0.2, outro_duration - 0.4))
            .set_pos(("center", max(340, render_height // 2 + 110)))
        )

        return [
            intro_overlay,
            intro_title,
            intro_subject,
            intro_tagline,
            intro_guest_panel,
            intro_guest_label,
            intro_guests,
            outro_overlay,
            outro_title,
            outro_channel,
            outro_cta,
        ]

    def _build_podcast_speaker_label_clips(self, render_width: int, render_height: int) -> List:
        return []

    def build_podcast_visual_overlays(self, render_width: int, render_height: int, target_duration: float) -> List:
        if not self.is_podcast_mode():
            return []
        # Keep podcast visuals clean and readable: only the bottom subtitle band should render.
        # Intro/outro dark cards and floating title bugs made the first seconds look dim and cluttered.
        return []

    def _subtitle_max_chars(self) -> int:
        if self.is_podcast_mode():
            return 28 if self.content_format == "long" else 26
        return 16 if self.content_format == "long" else 10

    def _build_subtitle_generator(self, render_width: int):
        if self.is_podcast_mode():
            return lambda txt: TextClip(
                txt,
                font=self._overlay_font_path(),
                fontsize=54 if self.content_format == "long" else 60,
                color="#FFFFFF",
                stroke_color="black",
                stroke_width=4,
                size=(max(980, render_width - 280), 200 if self.content_format == "long" else 240),
                method="caption",
            )
        return lambda txt: TextClip(
            txt,
            font=os.path.join(get_fonts_dir(), get_font()),
            fontsize=72 if self.content_format == "long" else 100,
            color="#FFFF00",
            stroke_color="black",
            stroke_width=4 if self.content_format == "long" else 5,
            size=(max(820, render_width - 200), 220 if self.content_format == "long" else 320),
            method="caption",
        )

    def _subtitle_position(self, render_height: int):
        if self.is_podcast_mode():
            return ("center", max(120, render_height - 240))
        return ("center", "center") if self.content_format == "long" else ("center", "bottom")

    def _build_podcast_display_timeline(self, max_chars: Optional[int] = None, max_lines: int = 2) -> List[dict]:
        max_chars = max_chars or self._subtitle_max_chars()
        display_entries = []

        for entry in self.dialogue_timeline:
            speaker = str(entry.get("speaker", "Speaker")).strip() or "Speaker"
            body = str(entry.get("text", "")).strip()
            raw_start = float(entry.get("start", 0.0))
            raw_end = float(entry.get("end", raw_start))
            if not body or raw_end <= raw_start:
                continue

            wrapped_lines = textwrap.wrap(
                body,
                width=max_chars,
                break_long_words=False,
                break_on_hyphens=False,
            ) or [body]

            groups = [
                "\n".join(wrapped_lines[index : index + max_lines])
                for index in range(0, len(wrapped_lines), max_lines)
            ]

            if len(groups) == 1:
                display_entries.append(
                    {
                        "speaker": speaker,
                        "text": groups[0],
                        "start": raw_start,
                        "end": raw_end,
                    }
                )
                continue

            total_chars = sum(max(1, len(group.replace("\n", " "))) for group in groups)
            cursor = raw_start
            total_duration = raw_end - raw_start

            for group_index, group in enumerate(groups):
                if group_index == len(groups) - 1:
                    chunk_end = raw_end
                else:
                    char_weight = max(1, len(group.replace("\n", " "))) / float(total_chars)
                    chunk_end = min(raw_end, cursor + (total_duration * char_weight))

                display_entries.append(
                    {
                        "speaker": speaker,
                        "text": group,
                        "start": cursor,
                        "end": chunk_end,
                    }
                )
                cursor = chunk_end

        return display_entries

    def _build_podcast_subtitle_clips(self, render_width: int, render_height: int, target_duration: float) -> List:
        if not self.dialogue_timeline:
            return []

        max_chars = self._subtitle_max_chars()
        clips = []
        box_width = min(render_width - 140, 1380)
        box_x = max(32, int((render_width - box_width) / 2))
        base_y = render_height - 258

        for entry in self._build_podcast_display_timeline(max_chars=max_chars, max_lines=2):
            raw_start = float(entry.get("start", 0.0))
            raw_end = float(entry.get("end", raw_start))
            start = max(0.0, raw_start)
            end = min(target_duration, raw_end)
            if end <= start:
                continue

            speaker = str(entry.get("speaker", "Speaker")).strip() or "Speaker"
            body = str(entry.get("text", "")).strip()
            if not body:
                continue

            wrapped = body.splitlines() or [body]
            body_text = "\n".join(wrapped)
            header_height = 70
            body_height = 84 + (len(wrapped) * 42)
            total_height = header_height + body_height
            y = max(104, base_y - max(0, (len(wrapped) - 2) * 26))
            duration = max(0.15, end - start)

            bg = (
                ColorClip((box_width, total_height), color=(0, 0, 0))
                .set_start(start)
                .set_duration(duration)
                .set_pos((box_x, y))
            )
            divider = (
                ColorClip((box_width - 48, 2), color=(255, 255, 255))
                .set_opacity(0.16)
                .set_start(start)
                .set_duration(duration)
                .set_pos((box_x + 24, y + 58))
            )
            speaker_clip = (
                self._make_text_clip(
                    speaker,
                    34 if self.content_format == "long" else 40,
                    (box_width - 72, 42),
                    color="#F4F4F4",
                    stroke_width=1,
                    method="label",
                    align="West",
                )
                .set_start(start)
                .set_duration(duration)
                .set_pos((box_x + 28, y + 14))
            )
            body_clip = (
                self._make_text_clip(
                    body_text,
                    48 if self.content_format == "long" else 54,
                    (box_width - 72, body_height),
                    color="#FFFFFF",
                    stroke_width=1,
                    stroke_color="#101010",
                    align="West",
                    interline=6,
                )
                .set_start(start)
                .set_duration(duration)
                .set_pos((box_x + 28, y + 74))
            )
            clips.extend([bg, divider, speaker_clip, body_clip])

        return clips

    def reset_generation_state(self) -> None:
        """
        Resets generated assets for a new video creation run.
        """
        self.images: List[str] = []
        self.image_prompts: List[str] = []
        self.video_path: str = ""
        self.tts_path: str = ""
        self.subject: str = ""
        self.script: str = ""
        self.metadata: dict = {}
        self.output_copies: List[str] = []
        self.marketing_assets: dict = {}
        self.marketing_files: List[str] = []
        self.generated_video_segments: List[str] = []
        self.subtitle_path: str = ""
        self.strategy_context: dict = {}
        self.strategy_files: List[str] = []
        self.content_format: str = "long"
        self.render_size: tuple[int, int] = (1920, 1080)
        self.visual_aspect_ratio: str = "16:9"
        self.target_sentence_length: int = max(24, int(get_script_sentence_length()))
        self.podcast_turns: List[dict] = []
        self.podcast_participants: List[dict] = []
        self.podcast_brand: dict = {}
        self.dialogue_timeline: List[dict] = []
        self.notebooklm_audio_overview: dict = {}
        self.notebooklm_files: List[str] = []

    def ensure_browser(self):
        """
        Lazily creates the Firefox webdriver only when upload/browser automation is needed.
        """
        if self.browser is None:
            self.browser = create_firefox_driver(
                self._fp_profile_path,
                browser_name=f"YouTube browser ({self._account_nickname})",
            )
        return self.browser

    def close_browser(self) -> None:
        """
        Closes the webdriver if it is open.
        """
        if self.browser is not None:
            try:
                self.browser.quit()
            finally:
                self.browser = None

    def generate_response(self, prompt: str, model_name: str = None) -> str:
        """
        Generates an LLM Response based on a prompt and the user-provided model.

        Args:
            prompt (str): The prompt to use in the text generation.

        Returns:
            response (str): The generated AI Repsonse.
        """
        return generate_text(prompt, model_name=model_name)

    def generate_gemini_text(self, prompt: str) -> str:
        """
        Generates text with Gemini for analytics/strategy tasks so this path does not
        depend on the local Ollama runtime.

        Args:
            prompt (str): Prompt to send to Gemini

        Returns:
            response (str): Text response
        """
        api_key = get_gemini_api_key()
        if not api_key:
            raise RuntimeError("gemini_api_key is not configured.")

        try:
            from google import genai
        except ImportError as exc:
            raise RuntimeError(
                "google-genai is not installed. Run 'pip install -r requirements.txt' first."
            ) from exc

        client = genai.Client(api_key=api_key)
        model = get_gemini_strategy_model()
        retries = 4
        last_error = None

        for attempt in range(1, retries + 1):
            try:
                response = client.models.generate_content(
                    model=model,
                    contents=prompt,
                )
                text = getattr(response, "text", "") or ""
                if text.strip():
                    return text.strip()

                candidates = []
                for candidate in getattr(response, "candidates", []) or []:
                    content = getattr(candidate, "content", None)
                    parts = getattr(content, "parts", None) if content else None
                    for part in parts or []:
                        part_text = getattr(part, "text", "") or ""
                        if part_text.strip():
                            candidates.append(part_text.strip())

                if candidates:
                    return "\n".join(candidates).strip()

                raise RuntimeError("Gemini returned no text for strategy analysis.")
            except Exception as exc:
                last_error = exc
                if attempt >= retries:
                    break

                backoff = 2 ** attempt
                warning(
                    f"Gemini text generation attempt {attempt}/{retries} failed: {exc}. "
                    f"Retrying in {backoff}s..."
                )
                time.sleep(backoff)

        raise RuntimeError(f"Gemini text generation failed after {retries} attempts: {last_error}")

    def _truncate_text(self, value: str, max_chars: int = 1800) -> str:
        cleaned = re.sub(r"\s+", " ", value or "").strip()
        if len(cleaned) <= max_chars:
            return cleaned
        return cleaned[: max_chars - 3].rstrip() + "..."

    def _extract_json_object(self, value: str) -> dict:
        if not value:
            return {}

        value = value.strip()
        try:
            return json.loads(value)
        except Exception:
            pass

        match = re.search(r"\{.*\}", value, flags=re.DOTALL)
        if not match:
            return {}

        try:
            return json.loads(match.group(0))
        except Exception:
            return {}

    def _normalize_strategy_list(self, value, fallback: List[str], max_items: int = 6, max_chars: int = 120) -> List[str]:
        if isinstance(value, list):
            items = value
        elif isinstance(value, str):
            parsed = []
            try:
                parsed_json = json.loads(value)
                if isinstance(parsed_json, list):
                    parsed = parsed_json
            except Exception:
                parsed = [part.strip(" -•\t") for part in re.split(r"[\n;|]+", value) if part.strip()]
            items = parsed
        else:
            items = []

        cleaned = [self._truncate_text(str(item), max_chars) for item in items if str(item).strip()]
        return cleaned[:max_items] or fallback[:max_items]

    def _normalize_strategy_text(self, value, fallback: str, max_chars: int = 600) -> str:
        if isinstance(value, dict):
            text = json.dumps(value, ensure_ascii=False)
        elif isinstance(value, list):
            text = " | ".join(str(item) for item in value if str(item).strip())
        else:
            text = str(value or "").strip()

        if text.startswith("[") and text.endswith("]"):
            normalized_list = self._normalize_strategy_list(text, [], max_items=6, max_chars=120)
            text = " | ".join(normalized_list)

        return self._truncate_text(text or fallback, max_chars)

    def _extract_title_keywords(self, videos: List[dict], limit: int = 8) -> List[str]:
        stop_words = {
            "the", "and", "for", "that", "with", "from", "into", "this", "your", "their",
            "were", "what", "when", "where", "about", "after", "before", "under", "over",
            "history", "video", "revealed", "story", "ancient", "long", "hidden", "secret",
            "true", "how", "why", "who", "youtube", "girls",
        }
        counter = Counter()
        for video in videos:
            title = str(video.get("title", "")).lower()
            for token in re.findall(r"[a-z0-9']+", title):
                if len(token) < 4 or token in stop_words:
                    continue
                counter[token] += 1
        return [word for word, _ in counter.most_common(limit)]

    def _extract_interesting_lines(self, text: str, limit: int = 20) -> List[str]:
        markers = (
            "views", "watch time", "subscribers", "subscribed", "impressions", "ctr",
            "audience", "returning", "unique viewers", "age", "gender", "geography",
            "top videos", "top content", "content", "when your viewers", "watching",
            "average view duration", "traffic source", "new viewers",
        )
        lines = []
        for raw_line in (text or "").splitlines():
            line = re.sub(r"\s+", " ", raw_line).strip(" -:\t")
            if len(line) < 3:
                continue
            lowered = line.lower()
            if any(marker in lowered for marker in markers):
                lines.append(line)

        deduped = []
        seen = set()
        for line in lines:
            key = line.lower()
            if key in seen:
                continue
            seen.add(key)
            deduped.append(self._truncate_text(line, 180))
            if len(deduped) >= limit:
                break
        return deduped

    def _collect_studio_page_snapshot(self, url: str, label: str) -> dict:
        driver = self.ensure_browser()
        driver.get(url)
        time.sleep(6)
        body_text = ""
        page_source = ""
        try:
            body_text = driver.find_element(By.TAG_NAME, "body").text or ""
        except Exception:
            body_text = ""
        try:
            page_source = driver.page_source or ""
        except Exception:
            page_source = ""

        combined_text = "\n".join([body_text, page_source])
        return {
            "label": label,
            "url": url,
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "interesting_lines": self._extract_interesting_lines(combined_text),
            "raw_excerpt": self._truncate_text(body_text, 2500),
        }

    def _build_fallback_strategy(self, recent_videos: List[dict], snapshots: List[dict], top_keywords: List[str], trend_headlines: List[str]) -> dict:
        snapshot_lines = []
        for snapshot in snapshots:
            snapshot_lines.extend(snapshot.get("interesting_lines", []))

        recent_formats = [str(video.get("content_format", "long")).lower() for video in recent_videos]
        short_count = sum(1 for fmt in recent_formats if fmt == "short")
        long_count = sum(1 for fmt in recent_formats if fmt != "short")
        next_format = "short" if long_count > short_count else "long"

        return {
            "audience_profile": "History viewers who respond to emotionally charged, concrete stories with named people, places, and consequences.",
            "winning_topics": top_keywords[:5] or ["wars", "empires", "industrial scandals", "disasters"],
            "avoid_topics": ["generic motivation", "DIY", "modern lifestyle filler", "broad unspecific facts"],
            "title_patterns": [
                "Use a sharp conflict or hidden-truth angle",
                "Lead with the surprising outcome, not the setup",
                "Prefer named people, places, disasters, lawsuits, or battles",
            ],
            "retention_hooks": [
                "Open with the strangest or most unfair fact in the first sentence",
                "Escalate with dates, names, and irreversible consequences",
                "End on a legacy, legal shift, or historical twist",
            ],
            "trend_topics": trend_headlines[:6],
            "niche_expansion_topics": [
                "current geopolitics explained with historical context",
                "science or medicine scandals",
                "industrial disasters and coverups",
                "mysteries connected to current headlines",
            ],
            "next_format": next_format,
            "recommended_mix_long": 6,
            "recommended_mix_short": 4,
            "next_video_brief": self._truncate_text(
                "Prioritize specific historical scandals, wars, industrial tragedies, legal battles, and vanished expeditions. "
                f"Lean into these recurring keywords when possible: {', '.join(top_keywords[:5]) or 'wars, scandals, disappearances'}. "
                f"Blend in trend signals when relevant: {' | '.join(trend_headlines[:4])}. "
                f"Signals seen in Studio snapshots: {' | '.join(snapshot_lines[:6])}",
                600,
            ),
        }

    def _save_strategy_context(self, strategy_context: dict) -> List[str]:
        analytics_dir = get_analytics_output_dir()
        os.makedirs(analytics_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_nickname = re.sub(r"[^a-zA-Z0-9_-]+", "_", self._account_nickname).strip("_") or "youtube"
        base_name = f"{timestamp}_{safe_nickname}_strategy"

        json_path = os.path.join(analytics_dir, f"{base_name}.json")
        latest_path = os.path.join(analytics_dir, f"{safe_nickname}_latest_strategy.json")
        txt_path = os.path.join(analytics_dir, f"{base_name}.txt")

        with open(json_path, "w", encoding="utf-8") as file:
            json.dump(strategy_context, file, indent=2, ensure_ascii=False)
        shutil.copy2(json_path, latest_path)

        analysis = strategy_context.get("analysis", {})
        summary = "\n".join(
            [
                f"Audience Profile: {analysis.get('audience_profile', '')}",
                f"Winning Topics: {', '.join(analysis.get('winning_topics', []))}",
                f"Avoid Topics: {', '.join(analysis.get('avoid_topics', []))}",
                f"Trend Topics: {', '.join(analysis.get('trend_topics', []))}",
                f"Niche Expansion Topics: {', '.join(analysis.get('niche_expansion_topics', []))}",
                f"Recommended Mix: long={analysis.get('recommended_mix_long', 0)}, short={analysis.get('recommended_mix_short', 0)}",
                f"Next Format: {analysis.get('next_format', 'long')}",
                f"Title Patterns: {' | '.join(analysis.get('title_patterns', []))}",
                f"Retention Hooks: {' | '.join(analysis.get('retention_hooks', []))}",
                f"Next Video Brief: {analysis.get('next_video_brief', '')}",
            ]
        ).strip()
        with open(txt_path, "w", encoding="utf-8") as file:
            file.write(summary)

        return [os.path.abspath(json_path), os.path.abspath(latest_path), os.path.abspath(txt_path)]

    def build_strategy_prompt_block(self) -> str:
        analysis = self.strategy_context.get("analysis", {})
        if not analysis:
            return ""

        recent_titles = self.strategy_context.get("recent_titles", [])
        return textwrap.dedent(
            f"""
            Use this YouTube Studio-informed strategy context:
            Audience profile: {analysis.get("audience_profile", "")}
            Winning topics: {", ".join(analysis.get("winning_topics", []))}
            Avoid topics: {", ".join(analysis.get("avoid_topics", []))}
            Title patterns: {" | ".join(analysis.get("title_patterns", []))}
            Retention hooks: {" | ".join(analysis.get("retention_hooks", []))}
            Current trend topics: {" | ".join(analysis.get("trend_topics", []))}
            Niche expansion topics: {" | ".join(analysis.get("niche_expansion_topics", []))}
            Recommended format mix: long={analysis.get("recommended_mix_long", 0)}, short={analysis.get("recommended_mix_short", 0)}
            Next recommended format: {analysis.get("next_format", "long")}
            Next-video brief: {analysis.get("next_video_brief", "")}
            Recent uploaded titles to avoid repeating too closely: {" | ".join(recent_titles[:8])}
            Optimize for public watch time, returning viewers, subscriber conversion, and intelligent short-vs-long allocation.
            """
        ).strip()

    def fetch_trend_signals(self, limit: int = 12) -> List[str]:
        """
        Pulls recent headline signals so topic generation can react to current attention,
        not only historical channel patterns.
        """
        feeds = [
            "https://news.google.com/rss?hl=en-US&gl=US&ceid=US:en",
            "https://news.google.com/rss/headlines/section/topic/NATION?hl=en-US&gl=US&ceid=US:en",
            "https://news.google.com/rss/headlines/section/topic/BUSINESS?hl=en-US&gl=US&ceid=US:en",
            "https://news.google.com/rss/headlines/section/topic/TECHNOLOGY?hl=en-US&gl=US&ceid=US:en",
            "https://news.google.com/rss/headlines/section/topic/WORLD?hl=en-US&gl=US&ceid=US:en",
        ]
        headlines = []

        for feed_url in feeds:
            try:
                response = requests.get(feed_url, timeout=15)
                response.raise_for_status()
                root = ET.fromstring(response.text)
                for item in root.findall(".//item/title"):
                    title = re.sub(r"\s+", " ", item.text or "").strip()
                    if not title or title.lower() == "google news":
                        continue
                    headlines.append(title)
                    if len(headlines) >= limit:
                        break
            except Exception as exc:
                warning(f"Failed to fetch trend feed '{feed_url}': {exc}")
            if len(headlines) >= limit:
                break

        deduped = []
        seen = set()
        for headline in headlines:
            key = headline.lower()
            if key in seen:
                continue
            seen.add(key)
            deduped.append(self._truncate_text(headline, 140))
            if len(deduped) >= limit:
                break
        return deduped

    def apply_content_plan(self, analysis: dict) -> None:
        if self.is_podcast_mode():
            self.content_format = "long"
            self.render_size = (1920, 1080)
            self.visual_aspect_ratio = "16:9"
            self.target_sentence_length = max(28, int(get_script_sentence_length()))
            return

        next_format = str(analysis.get("next_format", "long")).strip().lower()
        if next_format not in {"short", "long"}:
            next_format = "long"

        self.content_format = next_format
        if next_format == "short":
            self.render_size = (1080, 1920)
            self.visual_aspect_ratio = "9:16"
            self.target_sentence_length = 10
        else:
            self.render_size = (1920, 1080)
            self.visual_aspect_ratio = "16:9"
            self.target_sentence_length = max(24, int(get_script_sentence_length()))

    def analyze_channel_strategy(self) -> dict:
        if not get_youtube_strategy_enabled():
            self.strategy_context = {}
            return {}

        self.emit_progress(3, "Collecting YouTube Studio analytics...")
        recent_videos = list(reversed(self.get_videos()))[-get_youtube_strategy_lookback_count():]
        recent_titles = [
            self._truncate_text(str(video.get("title", "")).strip().strip('"'), 100)
            for video in recent_videos
            if str(video.get("title", "")).strip()
        ]
        top_keywords = self._extract_title_keywords(recent_videos)
        trend_headlines = self.fetch_trend_signals()
        snapshots = []

        try:
            channel_id = self.get_channel_id()
            snapshot_targets = [
                (f"https://studio.youtube.com/channel/{channel_id}/analytics/tab-overview/period-default", "overview"),
                (f"https://studio.youtube.com/channel/{channel_id}/analytics/tab-content/period-default", "content"),
                (f"https://studio.youtube.com/channel/{channel_id}/analytics/tab-audience/period-default", "audience"),
            ]
            for index, (url, label) in enumerate(snapshot_targets, start=1):
                self.emit_progress(3 + index, f"Reading YouTube Studio {label} analytics...")
                snapshots.append(self._collect_studio_page_snapshot(url, label))
        except Exception as exc:
            warning(f"Failed to collect full YouTube Studio analytics snapshot: {exc}")
            snapshots = []

        fallback_analysis = self._build_fallback_strategy(recent_videos, snapshots, top_keywords, trend_headlines)
        analysis = fallback_analysis

        try:
            strategy_prompt = f"""
            You are a YouTube growth strategist focused on speeding up monetization through the right mix of Shorts and long-form videos.
            Analyze the channel context below and return ONLY valid JSON with these keys:
            audience_profile, winning_topics, avoid_topics, title_patterns, retention_hooks, trend_topics, niche_expansion_topics, next_format, recommended_mix_long, recommended_mix_short, next_video_brief

            Requirements:
            - Each list must contain 3 to 6 short items.
            - Base your recommendations on public watch time, returning viewers, subscriber growth, and whether Shorts or long-form should be used next.
            - The channel can expand beyond pure history if trends and audience fit suggest adjacent documentary, mystery, geopolitics, scandal, science, or culture topics.
            - Choose next_format as either "short" or "long".
            - recommended_mix_long and recommended_mix_short must be integers that sum to 10.
            - Avoid generic advice.

            Recent uploaded titles:
            {json.dumps(recent_titles[:12], ensure_ascii=False)}

            Top repeated title keywords:
            {json.dumps(top_keywords[:8], ensure_ascii=False)}

            Recent uploaded formats:
            {json.dumps([str(video.get("content_format", "long")).lower() for video in recent_videos][-12:], ensure_ascii=False)}

            Current batch context:
            {json.dumps(self._batch_context, ensure_ascii=False)}

            Current trend headlines:
            {json.dumps(trend_headlines[:10], ensure_ascii=False)}

            Studio snapshots:
            {json.dumps(snapshots[:3], ensure_ascii=False)}
            """
            llm_analysis = self._extract_json_object(self.generate_gemini_text(strategy_prompt))
            if llm_analysis:
                analysis = {
                    "audience_profile": self._normalize_strategy_text(llm_analysis.get("audience_profile"), fallback_analysis["audience_profile"], max_chars=350),
                    "winning_topics": self._normalize_strategy_list(llm_analysis.get("winning_topics"), fallback_analysis["winning_topics"], max_chars=80),
                    "avoid_topics": self._normalize_strategy_list(llm_analysis.get("avoid_topics"), fallback_analysis["avoid_topics"], max_chars=80),
                    "title_patterns": self._normalize_strategy_list(llm_analysis.get("title_patterns"), fallback_analysis["title_patterns"], max_chars=120),
                    "retention_hooks": self._normalize_strategy_list(llm_analysis.get("retention_hooks"), fallback_analysis["retention_hooks"], max_chars=120),
                    "trend_topics": self._normalize_strategy_list(llm_analysis.get("trend_topics"), fallback_analysis["trend_topics"], max_chars=100),
                    "niche_expansion_topics": self._normalize_strategy_list(llm_analysis.get("niche_expansion_topics"), fallback_analysis["niche_expansion_topics"], max_chars=100),
                    "next_format": str(llm_analysis.get("next_format", fallback_analysis["next_format"])).strip().lower(),
                    "recommended_mix_long": max(0, min(10, int(llm_analysis.get("recommended_mix_long", fallback_analysis["recommended_mix_long"]) or fallback_analysis["recommended_mix_long"]))),
                    "recommended_mix_short": max(0, min(10, int(llm_analysis.get("recommended_mix_short", fallback_analysis["recommended_mix_short"]) or fallback_analysis["recommended_mix_short"]))),
                    "next_video_brief": self._normalize_strategy_text(llm_analysis.get("next_video_brief"), fallback_analysis["next_video_brief"], max_chars=600),
                }
                mix_total = analysis["recommended_mix_long"] + analysis["recommended_mix_short"]
                if mix_total != 10:
                    analysis["recommended_mix_long"] = fallback_analysis["recommended_mix_long"]
                    analysis["recommended_mix_short"] = fallback_analysis["recommended_mix_short"]
                if analysis["next_format"] not in {"short", "long"}:
                    analysis["next_format"] = fallback_analysis["next_format"]
        except Exception as exc:
            warning(f"Failed to build Gemini strategy summary from analytics. Using fallback analysis: {exc}")

        self.strategy_context = {
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "channel_id": getattr(self, "channel_id", ""),
            "recent_titles": recent_titles,
            "top_title_keywords": top_keywords,
            "trend_headlines": trend_headlines,
            "recent_videos": recent_videos[-12:],
            "snapshots": snapshots,
            "analysis": analysis,
        }
        self.strategy_files = self._save_strategy_context(self.strategy_context)
        self.apply_content_plan(analysis)
        self.emit_progress(6, "Channel strategy ready")
        return self.strategy_context

    def generate_podcast_package(self) -> dict:
        brand = self.get_podcast_brand_profile()
        trend_headlines = self.strategy_context.get("trend_headlines") or self.fetch_trend_signals(limit=16)
        strategy_block = self.build_strategy_prompt_block()
        fallback_panel = json.dumps(self.get_podcast_panelists(), ensure_ascii=False)
        brand_block = json.dumps(brand, ensure_ascii=False)

        prompt = f"""
        You are producing a premium current-affairs roundtable video podcast for a US-focused audience.
        Use the current trend signals and channel strategy to pick one globally important topic with strong US attention and advertising value.

        Return ONLY valid JSON with keys:
        topic, title, description, host, panelists, turns, image_prompts

        Requirements:
        - topic: one sharp topic sentence.
        - title: one highly clickable YouTube long-form title under 110 characters, and it must include 1 to 3 guest names.
        - description: 3 to 6 lines, search-friendly, no markdown, no bullet list, and it should sound like a serious current-affairs podcast episode.
        - host: one object with keys speaker, role, gender.
        - Use this fixed channel host identity for the show: {brand_block}
        - panelists: 3 to 4 guests, preferably real public figures whose viewpoints are widely documented and relevant to the topic. Each guest must have keys speaker, role, gender, why_chosen.
        - Make each guest sound like a different kind of thinker, not interchangeable commentators.
        - genders must be male or female when widely known; otherwise use unknown.
        - turns: 18 to 24 dialogue turns.
        - Each turn must be an object with keys speaker and text.
        - Speakers must only come from the host and panelists you define.
        - Structure the episode like a real show: a sharp cold open, a host-led intro, a clash of viewpoints, follow-up challenge questions, then a crisp closing takeaway.
        - The first turn must be the host opening the episode like a real podcast.
        - The final turn must be the host closing the episode with a crisp takeaway and sign-off.
        - The conversation must feel like a real roundtable: disagreement, analysis, follow-ups, and synthesis.
        - Make the discussion deep, sharp, and useful. Include concrete facts, mechanisms, stakes, tradeoffs, timelines, or actors.
        - Expand duration through substance, not through slow delivery. Give each guest enough room to make a real case, challenge another person, and respond.
        - Most turns should be 2 or 3 spoken sentences, not one short sentence.
        - Avoid bland consensus. Make the viewpoints distinct but credible.
        - Write like people actually speak on a serious podcast, not like a textbook or essay.
        - Use natural spoken cadence: contrast, short punchy clauses, occasional rhetorical beats, and clear reactions.
        - Avoid robotic list-reading, stiff transitions, and over-formal phrasing.
        - Keep guest views aligned with their broadly known public positions. Do not invent private anecdotes or fake direct quotations.
        - The episode should prioritize current global hot issues, especially topics relevant to US viewers, markets, policy, technology, geopolitics, business, or culture.
        - image_prompts: 10 to 14 detailed cinematic prompts related to the topic, with no text in image.
        - The first image prompt must be a strong hero composition featuring the host and the named guests in a premium studio or editorial-news setting.
        - Visual prompts should match a premium studio-news or policy-documentary style, not history-only imagery.
        - If you cannot confidently choose real public figures, fall back to this panel structure: {fallback_panel}

        Current US/global trend headlines:
        {json.dumps(trend_headlines[:16], ensure_ascii=False)}

        Channel strategy:
        {strategy_block}
        """

        package = self._extract_json_object(self.generate_gemini_text(prompt))
        if not package:
            raise RuntimeError("Gemini did not return a valid podcast package JSON.")

        title = self._truncate_text(str(package.get("title", "")).strip().strip('"'), 110)
        description = self._truncate_text(str(package.get("description", "")).strip(), 1200)
        topic = self._truncate_text(str(package.get("topic", "")).strip(), 260)
        if not topic:
            topic = trend_headlines[0] if trend_headlines else "A major global issue shaping the United States right now"

        participants = self._normalize_podcast_participants(package, brand, topic)
        turns = self._normalize_podcast_turns(package.get("turns", []), participants, topic, brand)

        image_prompts = []
        for prompt_item in package.get("image_prompts", []):
            prompt_text = self._truncate_text(str(prompt_item).strip(), 220)
            if prompt_text:
                image_prompts.append(prompt_text)
        if not image_prompts:
            image_prompts = trend_headlines[:10]

        title = self._ensure_podcast_title_has_guest_names(title, participants)

        hero_prompt = self._build_podcast_hero_image_prompt(participants, topic)
        if hero_prompt:
            image_prompts = [hero_prompt] + [prompt for prompt in image_prompts if prompt != hero_prompt]

        self.subject = topic
        self.podcast_brand = brand
        self.podcast_participants = participants
        self.podcast_turns = turns
        self.script = "\n\n".join([f"{turn['speaker']}: {turn['text']}" for turn in turns])
        self.image_prompts = image_prompts[:14]
        self.metadata = {"title": title, "description": description}
        return {
            "topic": self.subject,
            "brand": self.podcast_brand,
            "participants": self.podcast_participants,
            "turns": self.podcast_turns,
            "image_prompts": self.image_prompts,
            "title": title,
            "description": description,
        }

    def generate_topic(self) -> str:
        """
        Generates a topic based on the YouTube Channel niche.

        Returns:
            topic (str): The generated topic.
        """
        strategy_block = self.build_strategy_prompt_block()
        completion = self.generate_response(
            f"""
            Generate one highly clickable YouTube video topic in English.
            Primary niche: {self.niche}
            Target format for this run: {self.content_format}
            The topic can be history, geopolitics, mystery, scandal, science, culture, documentary-style true events, or another adjacent trend-supported explainer angle if the strategy block supports it.
            It must be specific, concrete, and emotionally compelling.
            If target format is long, it must support a 2 to 6 minute narrative video.
            If target format is short, it must support a 20 to 60 second highly punchy script.
            Avoid generic DIY, lifestyle, gardening, productivity, or low-stakes consumer filler.
            Avoid repeating the channel's most recent angles too closely.
            {strategy_block}
            Return exactly one sentence and nothing else.
            """
        )

        if not completion:
            error("Failed to generate Topic.")

        self.subject = completion
        self.emit_progress(8, f"Topic selected: {self.subject}")

        return completion

    def generate_script(self) -> str:
        """
        Generate a script for a video, depending on the subject of the video, the number of paragraphs, and the AI model.

        Returns:
            script (str): The script of the video.
        """
        sentence_length = self.target_sentence_length
        strategy_block = self.build_strategy_prompt_block()
        prompt = f"""
        Generate a script for a YouTube video in exactly {sentence_length} sentences, depending on the subject of the video.
        Format target: {self.content_format}

        The script is to be returned as a string with the specified number of paragraphs.

        Here is an example of a string:
        "This is an example string."

        Do not under any circumstance reference this prompt in your response.

        Get straight to the point, but build tension and narrative momentum like a strong documentary voiceover.
        Each sentence should add one concrete factual detail.
        Include at least one specific name, place, date, institution, or event when relevant.
        If the target format is long, cover setup, escalation, climax, and aftermath.
        If the target format is short, front-load the strongest hook, compress the middle, and end on a sharp twist or payoff.
        End with a memorable takeaway or final twist, not a bland summary.

        Obviously, the script should be related to the subject of the video.
        
        YOU MUST NOT EXCEED THE {sentence_length} SENTENCES LIMIT.
        MAKE SURE THE {sentence_length} SENTENCES ARE NATURAL TO NARRATE AND SUITABLE FOR THE TARGET FORMAT.
        YOU MUST NOT INCLUDE ANY TYPE OF MARKDOWN OR FORMATTING IN THE SCRIPT, NEVER USE A TITLE.
        YOU MUST WRITE THE SCRIPT IN THE LANGUAGE SPECIFIED IN [LANGUAGE].
        ONLY RETURN THE RAW CONTENT OF THE SCRIPT. DO NOT INCLUDE "VOICEOVER", "NARRATOR" OR SIMILAR INDICATORS OF WHAT SHOULD BE SPOKEN AT THE BEGINNING OF EACH PARAGRAPH OR LINE. YOU MUST NOT MENTION THE PROMPT, OR ANYTHING ABOUT THE SCRIPT ITSELF. ALSO, NEVER TALK ABOUT THE AMOUNT OF PARAGRAPHS OR LINES. JUST WRITE THE SCRIPT
        
        Subject: {self.subject}
        Language: {self.language}
        {strategy_block}
        """
        completion = self.generate_response(prompt)

        # Apply regex to remove *
        completion = re.sub(r"\*", "", completion)

        if not completion:
            error("The generated script is empty.")
            return

        if len(completion) > 5000:
            if get_verbose():
                warning("Generated Script is too long. Retrying...")
            return self.generate_script()

        self.script = completion

        return completion

    def generate_metadata(self) -> dict:
        """
        Generates video metadata for the to-be-uploaded YouTube video.

        Returns:
            metadata (dict): The generated metadata.
        """
        strategy_block = self.build_strategy_prompt_block()
        title = self.generate_response(
            f"""
            Generate a punchy YouTube title for this topic: {self.subject}
            Requirements:
            - under 90 characters
            - strong curiosity
            - suitable for a {self.content_format} video
            - if target format is short, you may include #shorts
            - if target format is long, do not use #shorts
            - align with the title patterns and audience interests in the strategy block
            {strategy_block}
            Return only the title.
            """
        )

        if len(title) > 90:
            if get_verbose():
                warning("Generated Title is too long. Retrying...")
            return self.generate_metadata()

        description = self.generate_response(
            f"""
            Generate a YouTube description for this YouTube video.
            Subject: {self.subject}
            Script: {self.script}
            Requirements:
            - 3 to 6 lines
            - optimized for search, curiosity, and retention
            - no markdown
            - include 3 to 5 relevant hashtags
            - include #shorts only if target format is short
            - mention at least one historical keyword from the script
            - reflect the audience profile and retention hooks from the strategy block
            {strategy_block}
            Return only the description.
            """
        )

        self.metadata = {"title": title, "description": description}

        return self.metadata

    def generate_prompts(self) -> List[str]:
        """
        Generates AI Image Prompts based on the provided Video Script.

        Returns:
            image_prompts (List[str]): Generated List of image prompts.
        """
        if self.content_format == "short":
            n_prompts = 8
        else:
            n_prompts = max(8, min(16, max(12, int(self.target_sentence_length)) + 2))

        prompt = f"""
        Generate {n_prompts} Image Prompts for AI Image Generation,
        depending on the subject of a video.
        Subject: {self.subject}

        The image prompts are to be returned as
        a JSON-Array of strings.

        Each search term should consist of a full sentence,
        always add the main subject of the video.
        Every prompt must be visually historical and cinematic.
        Avoid modern home decor, DIY craft, business, software, and product photography unless the subject truly requires it.
        Favor scenes with people, artifacts, cities, maps, wars, ships, palaces, libraries, temples, ruins, parchment, or ancient tools.
        Keep the visual emphasis aligned with the best-performing audience signals in the strategy block below.
        {self.build_strategy_prompt_block()}

        Be emotional and use interesting adjectives to make the
        Image Prompt as detailed as possible.

        YOU MUST ONLY RETURN THE JSON-ARRAY OF STRINGS.
        YOU MUST NOT RETURN ANYTHING ELSE.
        YOU MUST NOT RETURN THE SCRIPT.

        The search terms must be related to the subject of the video.
        Here is an example of a JSON-Array of strings:
        ["image prompt 1", "image prompt 2", "image prompt 3"]

        For context, here is the full text:
        {self.script}
        """

        completion = (
            str(self.generate_response(prompt))
            .replace("```json", "")
            .replace("```", "")
        )

        image_prompts = []

        if "image_prompts" in completion:
            image_prompts = json.loads(completion)["image_prompts"]
        else:
            try:
                image_prompts = json.loads(completion)
                if get_verbose():
                    info(f" => Generated Image Prompts: {image_prompts}")
                self.emit_progress(30, f"Generated {len(image_prompts)} image prompts")
            except Exception:
                if get_verbose():
                    warning(
                        "LLM returned an unformatted response. Attempting to clean..."
                    )

                # Get everything between [ and ], and turn it into a list
                r = re.compile(r"\[.*\]")
                image_prompts = r.findall(completion)
                if len(image_prompts) == 0:
                    if get_verbose():
                        warning("Failed to generate Image Prompts. Retrying...")
                    return self.generate_prompts()

        if isinstance(image_prompts, list) and len(image_prompts) == 1 and isinstance(image_prompts[0], str):
            cleaned = image_prompts[0].strip()
            if cleaned.startswith("[") and cleaned.endswith("]"):
                try:
                    image_prompts = json.loads(cleaned)
                except Exception:
                    pass

        flattened_prompts = []
        for prompt_item in image_prompts:
            if isinstance(prompt_item, str):
                cleaned_item = prompt_item.strip()
                if cleaned_item.startswith("[") and cleaned_item.endswith("]"):
                    try:
                        nested_items = json.loads(cleaned_item)
                        if isinstance(nested_items, list):
                            flattened_prompts.extend(
                                [nested for nested in nested_items if isinstance(nested, str) and nested.strip()]
                            )
                            continue
                    except Exception:
                        pass
                if cleaned_item:
                    flattened_prompts.append(cleaned_item)
            elif isinstance(prompt_item, list):
                flattened_prompts.extend(
                    [nested for nested in prompt_item if isinstance(nested, str) and nested.strip()]
                )

        if flattened_prompts:
            image_prompts = flattened_prompts

        if len(image_prompts) > n_prompts:
            image_prompts = image_prompts[: int(n_prompts)]

        self.image_prompts = image_prompts

        success(f"Generated {len(image_prompts)} Image Prompts.")

        return image_prompts

    def build_affiliate_appendix(self) -> str:
        """
        Builds a compliant affiliate CTA block for the YouTube description.

        Returns:
            text (str): Description appendix, or empty string if affiliate is not configured
        """
        affiliate_link = get_affiliate_link()
        landing_page = get_affiliate_landing_page()
        destination_url = landing_page or affiliate_link

        if not destination_url:
            return ""

        product_name = get_affiliate_product_name() or "recommended resource"
        cta = get_affiliate_cta()
        disclosure = get_affiliate_disclosure()

        lines = [
            "",
            cta,
            f"Recommended: {product_name}",
            f"Link: {destination_url}",
        ]

        if affiliate_link and landing_page:
            lines.append(f"Direct product link: {affiliate_link}")

        if disclosure:
            lines.append(disclosure)

        return "\n".join(lines)

    def generate_affiliate_assets(self) -> dict:
        """
        Generates reusable affiliate marketing copy for the current video.

        Returns:
            assets (dict): Marketing asset bundle
        """
        affiliate_link = get_affiliate_link()
        landing_page = get_affiliate_landing_page()
        destination_url = landing_page or affiliate_link
        product_name = get_affiliate_product_name() or "recommended resource"
        disclosure = get_affiliate_disclosure()
        cta = get_affiliate_cta()

        assets = {
            "enabled": bool(destination_url),
            "product_name": product_name,
            "destination_url": destination_url,
            "affiliate_link": affiliate_link,
            "landing_page": landing_page,
            "disclosure": disclosure,
            "cta": cta,
            "description_appendix": self.build_affiliate_appendix(),
            "short_hook": "",
            "pinned_comment": "",
            "landing_page_blurb": "",
        }

        if not destination_url:
            self.marketing_assets = assets
            return assets

        prompt = f"""
        You are helping monetize a YouTube history video.
        Create a JSON object with keys "short_hook", "pinned_comment", and "landing_page_blurb".
        Keep the tone natural, direct, and non-spammy.
        Mention the product "{product_name}" naturally.
        Use this subject: {self.subject}
        Use this script for context: {self.script}
        The CTA is: {cta}
        The destination URL is: {destination_url}
        The disclosure is: {disclosure}
        Requirements:
        - short_hook: one sentence under 110 characters
        - pinned_comment: 2-3 short lines with the link and disclosure
        - landing_page_blurb: 2 concise paragraphs selling the click without hype
        Return only valid JSON.
        """

        try:
            completion = (
                str(self.generate_response(prompt))
                .replace("```json", "")
                .replace("```", "")
                .strip()
            )
            generated = json.loads(completion)
            assets["short_hook"] = str(generated.get("short_hook", "")).strip()
            assets["pinned_comment"] = str(generated.get("pinned_comment", "")).strip()
            assets["landing_page_blurb"] = str(generated.get("landing_page_blurb", "")).strip()
        except Exception as exc:
            warning(f"Failed to generate custom affiliate assets with LLM. Using fallback templates: {exc}")
            assets["short_hook"] = f"{self.subject} - tool link in the description."
            assets["pinned_comment"] = "\n".join(
                [
                    cta,
                    f"Link: {destination_url}",
                    disclosure,
                ]
            ).strip()
            assets["landing_page_blurb"] = textwrap.dedent(
                f"""
                If you want to act on this video right away, start with {product_name}.

                Use this link to learn more: {destination_url}
                """
            ).strip()

        self.marketing_assets = assets
        return assets

    def _podcast_prefers_notebooklm_audio(self) -> bool:
        return False

    def _build_notebooklm_audio_contexts(self) -> List[dict]:
        brand = self.podcast_brand or self.get_podcast_brand_profile()
        host_name = brand.get("host_name", "Host")
        channel_name = brand.get("channel_name", "Big Shots' Take")
        participants = self.podcast_participants or []
        guests = [participant for participant in participants if not participant.get("is_host")]
        guest_lines = []
        for guest in guests:
            guest_lines.append(
                f"{guest.get('speaker', 'Guest')} - {guest.get('role', 'Panelist')} - gender: {guest.get('gender', 'unknown')}"
            )

        turn_outline = []
        for turn in self.podcast_turns[:24]:
            speaker = str(turn.get("speaker", "")).strip()
            text = str(turn.get("text", "")).strip()
            if speaker and text:
                turn_outline.append(f"{speaker}: {text}")

        contexts = [
            {
                "text": textwrap.dedent(
                    f"""
                    Show: {channel_name}
                    Tagline: {brand.get('channel_tagline', '')}
                    Topic: {self.subject}
                    Host: {host_name} ({brand.get('host_role', 'Host')})
                    Guests:
                    {"\n".join(guest_lines) if guest_lines else "Use the defined panel."}
                    """
                ).strip(),
                "sourceName": "Show brief",
            },
            {
                "text": textwrap.dedent(
                    f"""
                    Create a premium current-affairs roundtable discussion for YouTube.
                    Keep the host consistent as {host_name}.
                    The audio should feel like a real podcast: sharp, informed, conversational, and high-energy without sounding theatrical.
                    Preserve the overall guest lineup and topic focus.
                    Make the opening feel like a real branded show open and end with a crisp closing sign-off.
                    """
                ).strip(),
                "sourceName": "Production notes",
            },
        ]

        if self.script.strip():
            contexts.append(
                {
                    "text": self.script.strip(),
                    "sourceName": "Reference roundtable script",
                }
            )

        if turn_outline:
            contexts.append(
                {
                    "text": "\n".join(turn_outline),
                    "sourceName": "Speaker outline",
                }
            )

        return contexts

    def _save_notebooklm_audio_manifest(self, payload: dict) -> List[str]:
        analytics_dir = get_analytics_output_dir()
        os.makedirs(analytics_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_nickname = re.sub(r"[^a-zA-Z0-9_-]+", "_", self._account_nickname).strip("_") or "youtube"
        base_name = f"{timestamp}_{safe_nickname}_notebooklm_audio"
        output_path = os.path.join(analytics_dir, f"{base_name}.json")

        with open(output_path, "w", encoding="utf-8") as file:
            json.dump(payload, file, indent=2, ensure_ascii=False)

        return [os.path.abspath(output_path)]

    def prepare_notebooklm_audio_overview(self) -> dict:
        client = NotebookLMPodcast()
        contexts = self._build_notebooklm_audio_contexts()
        focus = (
            f"Create a concise but substantive premium roundtable on {self.subject}. "
            f"Keep {self.podcast_brand.get('host_name', 'the host')} consistent, make the exchange sound natural, "
            "and keep the insight density high."
        )
        response = client.create_audio_overview_from_contexts(
            contexts=contexts,
            title=self.metadata.get("title", "") or self.subject or "Big Shots' Take",
            episode_focus=focus,
            language_code="en-US",
        )

        notebook = response.get("notebook", {}) if isinstance(response, dict) else {}
        audio_overview_response = response.get("audioOverviewResponse", {}) if isinstance(response, dict) else {}
        audio_overview = audio_overview_response.get("audioOverview", {}) if isinstance(audio_overview_response, dict) else {}

        notebook_id = str(notebook.get("notebookId", "")).strip()
        overview_name = str(audio_overview.get("name", "")).strip()
        state = {
            "provider": "notebooklm_audio_overview",
            "project_id": client.project_id,
            "location": client.location,
            "topic": self.subject,
            "title": self.metadata.get("title", ""),
            "notebook": notebook,
            "audio_overview": audio_overview,
            "audio_overview_response": audio_overview_response,
            "status": str(audio_overview.get("status", "")).strip(),
            "resource_name": overview_name,
            "notebook_url": f"https://notebooklm.google.com/notebook/{notebook_id}" if notebook_id else "",
            "download_ready": False,
            "note": (
                "NotebookLM Audio Overview creation succeeded, but this pipeline still falls back to local TTS "
                "because Google has not exposed a direct downloadable audio file endpoint in this project flow."
            ),
        }
        self.notebooklm_audio_overview = state
        self.notebooklm_files = self._save_notebooklm_audio_manifest(state)
        return state

    def save_marketing_assets(self) -> List[str]:
        """
        Saves generated affiliate marketing assets alongside video outputs.

        Returns:
            paths (List[str]): Written file paths
        """
        if not self.marketing_assets:
            return []

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_nickname = re.sub(r"[^a-zA-Z0-9_-]+", "_", self._account_nickname).strip("_") or "youtube"
        base_name = f"{timestamp}_{safe_nickname}"
        marketing_dir = get_marketing_output_dir()
        os.makedirs(marketing_dir, exist_ok=True)

        bundle = {
            "content_format": self.content_format,
            "subject": self.subject,
            "script": self.script,
            "podcast_brand": self.podcast_brand,
            "podcast_participants": self.podcast_participants,
            "podcast_turns": self.podcast_turns,
            "notebooklm_audio_overview": self.notebooklm_audio_overview,
            "notebooklm_files": self.notebooklm_files,
            "title": self.metadata.get("title", ""),
            "description": self.metadata.get("description", ""),
            "marketing_assets": self.marketing_assets,
            "video_path": self.video_path,
            "output_copies": self.output_copies,
        }

        written_files = []

        json_path = os.path.join(marketing_dir, f"{base_name}_marketing.json")
        with open(json_path, "w", encoding="utf-8") as file:
            json.dump(bundle, file, indent=2, ensure_ascii=False)
        written_files.append(os.path.abspath(json_path))

        summary_path = os.path.join(marketing_dir, f"{base_name}_marketing.txt")
        summary = "\n\n".join(
            [
                f"Title:\n{self.metadata.get('title', '')}",
                f"Description:\n{self.metadata.get('description', '')}",
                f"Video Hook:\n{self.marketing_assets.get('short_hook', '')}",
                f"Pinned Comment:\n{self.marketing_assets.get('pinned_comment', '')}",
                f"Landing Page Blurb:\n{self.marketing_assets.get('landing_page_blurb', '')}",
            ]
        ).strip()
        with open(summary_path, "w", encoding="utf-8") as file:
            file.write(summary)
        written_files.append(os.path.abspath(summary_path))

        self.marketing_files = written_files
        for file_path in written_files:
            success(f'Marketing asset saved to "{file_path}"')
        return written_files

    def _persist_image(self, image_bytes: bytes, provider_label: str) -> str:
        """
        Writes generated image bytes to a PNG file in .mp.

        Args:
            image_bytes (bytes): Image payload
            provider_label (str): Label for logging

        Returns:
            path (str): Absolute image path
        """
        image_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".png")

        with open(image_path, "wb") as image_file:
            image_file.write(image_bytes)

        if get_verbose():
            info(f' => Wrote image from {provider_label} to "{image_path}"')

        self.images.append(image_path)
        return image_path

    def generate_image_nanobanana2(self, prompt: str) -> str:
        """
        Generates an AI Image using Nano Banana 2 API (Gemini image API).

        Args:
            prompt (str): Prompt for image generation

        Returns:
            path (str): The path to the generated image.
        """
        print(f"Generating Image using Nano Banana 2 API: {prompt}")

        api_key = get_nanobanana2_api_key()
        if not api_key:
            error("nanobanana2_api_key is not configured.")
            return None

        base_url = get_nanobanana2_api_base_url().rstrip("/")
        model = get_nanobanana2_model()
        aspect_ratio = self.visual_aspect_ratio or get_nanobanana2_aspect_ratio()

        endpoint = f"{base_url}/models/{model}:generateContent"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["IMAGE"],
                "imageConfig": {"aspectRatio": aspect_ratio},
            },
        }

        retries = max(1, get_image_generation_retries())
        base_backoff = max(1, get_image_generation_backoff_seconds())

        for attempt in range(1, retries + 1):
            try:
                response = requests.post(
                    endpoint,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json=payload,
                    timeout=300,
                )

                if response.status_code == 429:
                    raise RuntimeError(
                        f"Gemini image API rate limited the request with HTTP 429 on attempt {attempt}/{retries}."
                    )

                response.raise_for_status()
                body = response.json()

                candidates = body.get("candidates", [])
                for candidate in candidates:
                    content = candidate.get("content", {})
                    for part in content.get("parts", []):
                        inline_data = part.get("inlineData") or part.get("inline_data")
                        if not inline_data:
                            continue
                        data = inline_data.get("data")
                        mime_type = inline_data.get("mimeType") or inline_data.get("mime_type", "")
                        if data and str(mime_type).startswith("image/"):
                            image_bytes = base64.b64decode(data)
                            return self._persist_image(image_bytes, "Nano Banana 2 API")

                    finish_reason = candidate.get("finishReason") or candidate.get("finish_reason")
                    if finish_reason == "NO_IMAGE":
                        raise RuntimeError(
                            f"Gemini finished with NO_IMAGE on attempt {attempt}/{retries}."
                        )

                raise RuntimeError(
                    f"Gemini image API did not return an image payload on attempt {attempt}/{retries}. Response: {body}"
                )
            except Exception as exc:
                if attempt >= retries:
                    error(f"Image generation failed for prompt '{prompt}': {exc}")
                    return None

                wait_seconds = base_backoff * attempt
                warning(
                    f"Image generation attempt {attempt}/{retries} failed for prompt '{prompt}': {exc}. "
                    f"Retrying in {wait_seconds}s..."
                )
                time.sleep(wait_seconds)

        return None

    def generate_image(self, prompt: str) -> str:
        """
        Generates an AI Image based on the given prompt using Nano Banana 2.

        Args:
            prompt (str): Reference for image generation

        Returns:
            path (str): The path to the generated image.
        """
        return self.generate_image_nanobanana2(prompt)

    def generate_images_from_prompts(self) -> List[str]:
        """
        Generates still images for the current script using Nano Banana 2.

        Returns:
            paths (List[str]): Existing generated image paths
        """
        self.images = []
        prompts = self.image_prompts or self.generate_prompts()
        if not prompts:
            raise RuntimeError("Image fallback could not continue because no image prompts were generated.")

        for index, prompt in enumerate(prompts, start=1):
            info(f"Generating fallback image {index}/{len(prompts)}...", False)
            self.emit_progress(30 + int((index / max(1, len(prompts))) * 20), f"Generating image {index}/{len(prompts)}")
            image_path = self.generate_image(prompt)

        existing_images = [path for path in self.images if path and os.path.exists(path)]
        self.images = existing_images

        if len(existing_images) < max(2, len(prompts) // 2):
            raise RuntimeError(
                f"Image fallback generated only {len(existing_images)} usable images from {len(prompts)} prompts."
            )

        success(f"Image fallback generated {len(existing_images)} usable images.")
        return existing_images

    def _split_script_into_segments(self) -> List[str]:
        """
        Splits the generated script into narration segments.

        Returns:
            segments (List[str]): Clean sentence-level segments
        """
        raw_segments = re.split(r"(?<=[.!?])\s+", self.script.strip())
        segments = [segment.strip() for segment in raw_segments if segment and segment.strip()]
        return segments or [self.script.strip()]

    def _build_gemini_video_prompt(self, segment: str, index: int, total: int) -> str:
        """
        Builds a cinematic Veo prompt for a single script segment.
        """
        return textwrap.dedent(
            f"""
            Create a cinematic documentary-style video shot for a YouTube and TikTok video.
            Subject: {self.subject}
            Segment {index + 1} of {total}: {segment}

            Requirements:
            - realistic or cinematic reenactment
            - {self.visual_aspect_ratio} composition
            - rich motion, camera movement, atmosphere, and period details
            - no subtitles, no captions, no on-screen text, no watermarks
            - no random unrelated modern objects unless the subject truly requires them
            """
        ).strip()

    def generate_video_segment_with_gemini(self, prompt: str) -> str:
        """
        Generates a video segment directly with Gemini/Veo.

        Args:
            prompt (str): Prompt for the segment

        Returns:
            path (str): Local mp4 path
        """
        api_key = get_gemini_api_key()
        if not api_key:
            raise RuntimeError("gemini_api_key is not configured.")

        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:
            raise RuntimeError(
                "google-genai is not installed. Run 'pip install -r requirements.txt' first."
            ) from exc

        client = genai.Client(api_key=api_key)
        model = get_gemini_video_model()
        poll_seconds = max(3, get_gemini_video_poll_seconds())
        retries = max(1, get_image_generation_retries())
        base_backoff = max(3, get_image_generation_backoff_seconds())
        last_error = None

        for attempt in range(1, retries + 1):
            try:
                info(
                    f"Generating video segment with Gemini model {model} "
                    f"(attempt {attempt}/{retries})...",
                    False,
                )
                operation = client.models.generate_videos(
                    model=model,
                    prompt=prompt,
                    config=types.GenerateVideosConfig(aspect_ratio=self.visual_aspect_ratio or get_nanobanana2_aspect_ratio()),
                )

                while not operation.done:
                    time.sleep(poll_seconds)
                    operation = client.operations.get(operation)

                if getattr(operation, "error", None):
                    raise RuntimeError(f"Gemini video generation failed: {operation.error}")

                response = getattr(operation, "response", None)
                generated_videos = getattr(response, "generated_videos", None) if response else None
                if not generated_videos:
                    raise RuntimeError("Gemini video generation returned no video payload.")

                video_asset = generated_videos[0]
                client.files.download(file=video_asset.video)

                output_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".mp4")
                video_asset.video.save(output_path)
                self.generated_video_segments.append(output_path)
                success(f'Generated Gemini video segment at "{output_path}"')
                return output_path
            except Exception as exc:
                last_error = exc
                error_text = str(exc)
                is_retryable = any(
                    marker in error_text
                    for marker in (
                        "429",
                        "RESOURCE_EXHAUSTED",
                        "Too Many Requests",
                        "quota",
                        "temporarily unavailable",
                    )
                )
                if attempt >= retries or not is_retryable:
                    raise RuntimeError(
                        f"Gemini video generation failed on attempt {attempt}/{retries}: {error_text}"
                    ) from exc

                backoff = base_backoff * (2 ** (attempt - 1))
                warning(
                    f"Gemini video generation hit a retryable limit on attempt {attempt}/{retries}: "
                    f"{error_text}. Retrying in {backoff}s..."
                )
                time.sleep(backoff)

        raise RuntimeError(f"Gemini video generation failed after retries: {last_error}")

    def generate_video_segments(self) -> List[str]:
        """
        Generates one Veo clip per script segment.

        Returns:
            paths (List[str]): Generated clip paths
        """
        self.generated_video_segments = []
        segments = self._split_script_into_segments()
        for index, segment in enumerate(segments):
            prompt = self._build_gemini_video_prompt(segment, index, len(segments))
            try:
                self.generate_video_segment_with_gemini(prompt)
            except Exception as exc:
                raise RuntimeError(
                    f"Gemini video segment generation stopped at segment {index + 1}/{len(segments)}: {exc}"
                ) from exc

        if not self.generated_video_segments:
            raise RuntimeError("Gemini video generation produced no usable segments.")

        return self.generated_video_segments

    def should_fallback_to_images(self, exc: Exception) -> bool:
        """
        Determines whether Veo/Gemini video generation errors should automatically fall
        back to the Nano Banana 2 image pipeline.
        """
        error_text = str(exc)
        return any(
            marker in error_text
            for marker in (
                "429",
                "RESOURCE_EXHAUSTED",
                "quota",
                "Too Many Requests",
                "temporarily unavailable",
                "no video payload",
            )
        )

    def generate_script_to_speech(self, tts_instance: TTS) -> str:
        """
        Converts the generated script into speech using Gemini TTS and returns the path to the wav file.

        Args:
            tts_instance (tts): Instance of TTS Class.

        Returns:
            path_to_wav (str): Path to generated audio (WAV Format).
        """
        path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".wav")

        if self.podcast_turns:
            result = tts_instance.synthesize_dialogue(self.podcast_turns, path)
            self.tts_path = result["path"]
            self.dialogue_timeline = result.get("timeline", [])
            if get_verbose():
                info(f' => Wrote roundtable TTS to "{path}"')
            self.emit_progress(55, "Roundtable voiceover generated")
            return path

        # Clean script, remove every character that is not a word character, a space, a period, a question mark, or an exclamation mark.
        self.script = re.sub(r"[^\w\s.?!]", "", self.script)

        tts_instance.synthesize(self.script, path)

        self.tts_path = path
        self.dialogue_timeline = []

        if get_verbose():
            info(f' => Wrote TTS to "{path}"')
        self.emit_progress(55, "Voiceover generated")

        return path

    def add_video(self, video: dict) -> None:
        """
        Adds a video to the cache.

        Args:
            video (dict): The video to add

        Returns:
            None
        """
        videos = self.get_videos()
        videos.append(video)

        cache = get_youtube_cache_path()

        with open(cache, "r", encoding="utf-8") as file:
            previous_json = json.loads(file.read())

            # Find our account
            accounts = previous_json["accounts"]
            for account in accounts:
                if account["id"] == self._account_uuid:
                    account["videos"].append(video)

            # Commit changes
            with open(cache, "w", encoding="utf-8") as f:
                f.write(json.dumps(previous_json, ensure_ascii=False))

    def generate_subtitles(self, audio_path: str) -> str:
        """
        Generates subtitles for the audio using the configured STT provider.

        Args:
            audio_path (str): The path to the audio file.

        Returns:
            path (str): The path to the generated SRT File.
        """
        if self.dialogue_timeline:
            return self.generate_named_subtitles_from_timeline()

        provider = str(get_stt_provider() or "local_whisper").lower()

        if provider == "local_whisper":
            return self.generate_subtitles_local_whisper(audio_path)

        if provider == "third_party_assemblyai":
            return self.generate_subtitles_assemblyai(audio_path)

        warning(f"Unknown stt_provider '{provider}'. Falling back to local_whisper.")
        return self.generate_subtitles_local_whisper(audio_path)

    def generate_named_subtitles_from_timeline(self) -> str:
        """
        Generates subtitles directly from roundtable dialogue timing, preserving speaker names.
        """
        lines = []
        for index, entry in enumerate(self._build_podcast_display_timeline(max_lines=2), start=1):
            speaker = str(entry.get("speaker", "Speaker")).strip() or "Speaker"
            subtitle_text = str(entry.get("text", "")).strip()
            lines.append(str(index))
            lines.append(
                f"{self._format_srt_timestamp(entry['start'])} --> {self._format_srt_timestamp(entry['end'])}"
            )
            lines.append(f">> {speaker}")
            lines.extend(subtitle_text.splitlines())
            lines.append("")

        subtitles = "\n".join(lines)
        srt_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".srt")
        with open(srt_path, "w", encoding="utf-8") as file:
            file.write(subtitles)

        self.subtitle_path = srt_path
        return srt_path

    def generate_subtitles_assemblyai(self, audio_path: str) -> str:
        """
        Generates subtitles using AssemblyAI.

        Args:
            audio_path (str): Audio file path

        Returns:
            path (str): Path to SRT file
        """
        aai.settings.api_key = get_assemblyai_api_key()
        config = aai.TranscriptionConfig()
        transcriber = aai.Transcriber(config=config)
        transcript = transcriber.transcribe(audio_path)
        subtitles = transcript.export_subtitles_srt()

        srt_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".srt")

        with open(srt_path, "w") as file:
            file.write(subtitles)

        self.subtitle_path = srt_path
        return srt_path

    def _format_srt_timestamp(self, seconds: float) -> str:
        """
        Formats a timestamp in seconds to SRT format.

        Args:
            seconds (float): Seconds

        Returns:
            ts (str): HH:MM:SS,mmm
        """
        total_millis = max(0, int(round(seconds * 1000)))
        hours = total_millis // 3600000
        minutes = (total_millis % 3600000) // 60000
        secs = (total_millis % 60000) // 1000
        millis = total_millis % 1000
        return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"

    def generate_subtitles_local_whisper(self, audio_path: str) -> str:
        """
        Generates subtitles using local Whisper (faster-whisper).

        Args:
            audio_path (str): Audio file path

        Returns:
            path (str): Path to SRT file
        """
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            error(
                "Local STT selected but 'faster-whisper' is not installed. "
                "Install it or switch stt_provider to third_party_assemblyai."
            )
            raise

        try:
            model = WhisperModel(
                get_whisper_model(),
                device=get_whisper_device(),
                compute_type=get_whisper_compute_type(),
            )
            segments, _ = model.transcribe(audio_path, vad_filter=True)
        except Exception as exc:
            warning(
                f"Primary Whisper transcription failed with device={get_whisper_device()} "
                f"and compute_type={get_whisper_compute_type()}: {exc}. Retrying on CPU int8..."
            )
            model = WhisperModel(
                get_whisper_model(),
                device="cpu",
                compute_type="int8",
            )
            segments, _ = model.transcribe(audio_path, vad_filter=True)

        lines = []
        for idx, segment in enumerate(segments, start=1):
            start = self._format_srt_timestamp(segment.start)
            end = self._format_srt_timestamp(segment.end)
            text = str(segment.text).strip()

            if not text:
                continue

            lines.append(str(idx))
            lines.append(f"{start} --> {end}")
            lines.append(text)
            lines.append("")

        subtitles = "\n".join(lines)
        srt_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".srt")
        with open(srt_path, "w", encoding="utf-8") as file:
            file.write(subtitles)

        self.subtitle_path = srt_path
        return srt_path

    def combine(self) -> str:
        """
        Combines everything into the final video.

        Returns:
            path (str): The path to the generated MP4 File.
        """
        combined_image_path = os.path.join(ROOT_DIR, ".mp", str(uuid4()) + ".mp4")
        threads = get_threads()
        tts_clip = AudioFileClip(self.tts_path)
        max_duration = tts_clip.duration
        render_width, render_height = self.render_size

        if self.generated_video_segments:
            return self.combine_generated_video_segments(tts_clip, combined_image_path, threads)

        existing_images = [image_path for image_path in self.images if os.path.exists(image_path)]

        missing_images = [image_path for image_path in self.images if not os.path.exists(image_path)]
        for missing_image in missing_images:
            warning(f"Skipping missing image during combine: {missing_image}")

        if not existing_images:
            raise RuntimeError(
                "Video generation stopped because no valid image files were available for combine(). "
                "Check Gemini logs above and confirm images still exist in .mp."
            )

        target_duration = round(max_duration, 3)
        req_dur = target_duration / len(existing_images)

        generator = self._build_subtitle_generator(render_width)

        print(colored("[+] Combining images...", "blue"))
        self.emit_progress(58, "Combining images into final video")

        clips = []
        tot_dur = 0
        # Add downloaded clips over and over until the duration of the audio (max_duration) has been reached
        while tot_dur < max_duration:
            for image_path in existing_images:
                clip = ImageClip(image_path)
                clip.duration = req_dur
                clip = clip.set_fps(30)

                # Not all images are same size,
                # so we need to resize them
                target_ratio = render_width / render_height
                if round((clip.w / clip.h), 4) < round(target_ratio, 4):
                    if get_verbose():
                        info(f" => Resizing Image: {image_path} to {render_width}x{render_height}")
                    clip = crop(
                        clip,
                        width=clip.w,
                        height=round(clip.w / target_ratio),
                        x_center=clip.w / 2,
                        y_center=clip.h / 2,
                    )
                else:
                    if get_verbose():
                        info(f" => Resizing Image: {image_path} to {render_width}x{render_height}")
                    clip = crop(
                        clip,
                        width=round(target_ratio * clip.h),
                        height=clip.h,
                        x_center=clip.w / 2,
                        y_center=clip.h / 2,
                    )
                clip = clip.resize((render_width, render_height))

                # FX (Fade In)
                # clip = clip.fadein(2)

                clips.append(clip)
                tot_dur += clip.duration

        final_clip = concatenate_videoclips(clips, method="compose")
        final_clip = final_clip.subclip(0, min(final_clip.duration, target_duration)).set_fps(30)
        random_song = choose_song_for_context(self.subject, self.script)

        subtitles = None
        subtitle_overlays = []
        try:
            subtitles_path = self.generate_subtitles(self.tts_path)
            equalize_subtitles(subtitles_path, self._subtitle_max_chars())
            if self.is_podcast_mode() and self.dialogue_timeline:
                subtitle_overlays = self._build_podcast_subtitle_clips(render_width, render_height, target_duration)
            else:
                subtitles = SubtitlesClip(subtitles_path, generator)
                subtitle_pos = self._subtitle_position(render_height)
                subtitles = subtitles.set_pos(subtitle_pos).set_duration(target_duration)
            self.emit_progress(60, "Speaker subtitles generated")
        except Exception as e:
            warning(f"Failed to generate subtitles, continuing without subtitles: {e}")

        audio_tracks = [tts_clip.set_fps(44100)]
        random_song_clip = None
        if random_song and os.path.exists(random_song):
            random_song_clip = self.build_bgm_clip(random_song, target_duration, volume=0.1)
            audio_tracks.append(random_song_clip)
        else:
            warning("Background music unavailable. Writing video with TTS audio only.")

        comp_audio = CompositeAudioClip(audio_tracks).set_duration(target_duration)

        final_clip = final_clip.set_audio(comp_audio)
        final_clip = final_clip.set_duration(target_duration)

        podcast_overlays = self.build_podcast_visual_overlays(render_width, render_height, target_duration)
        podcast_overlays = subtitle_overlays + podcast_overlays
        if subtitles is not None:
            podcast_overlays.insert(0, subtitles)
        if podcast_overlays:
            final_clip = CompositeVideoClip([final_clip] + podcast_overlays, size=(render_width, render_height)).set_duration(target_duration)

        self.write_verified_video(
            clip=final_clip,
            output_path=combined_image_path,
            threads=threads,
            target_duration=target_duration,
        )

        success(f'Wrote Video to "{combined_image_path}"')

        if random_song_clip is not None:
            random_song_clip.close()
        final_clip.close()
        tts_clip.close()
        if subtitles is not None:
            subtitles.close()
        for overlay in podcast_overlays:
            try:
                overlay.close()
            except Exception:
                pass
        for clip in clips:
            clip.close()

        return combined_image_path

    def combine_generated_video_segments(self, tts_clip, output_path: str, threads: int) -> str:
        """
        Combines Gemini-generated video segments with TTS, optional music, and subtitles.
        """
        render_width, render_height = self.render_size
        video_paths = [
            segment_path
            for segment_path in self.generated_video_segments
            if os.path.exists(segment_path)
        ]
        if not video_paths:
            raise RuntimeError("No generated video segments were found for combine().")

        target_duration = round(tts_clip.duration, 3)
        clips = []
        total_duration = 0.0
        path_index = 0

        while total_duration < target_duration and video_paths:
            video_path = video_paths[path_index % len(video_paths)]
            clip = VideoFileClip(video_path).without_audio().resize(width=render_width).set_fps(30)
            if clip.h < render_height:
                clip = clip.resize(height=render_height)
            clip = crop(
                clip,
                width=render_width,
                height=render_height,
                x_center=clip.w / 2,
                y_center=clip.h / 2,
            )
            clips.append(clip)
            total_duration += clip.duration
            path_index += 1

        final_clip = concatenate_videoclips(clips, method="compose")
        final_clip = final_clip.subclip(0, min(final_clip.duration, target_duration)).set_fps(30)

        generator = self._build_subtitle_generator(render_width)

        subtitles = None
        subtitle_overlays = []
        try:
            subtitles_path = self.generate_subtitles(self.tts_path)
            equalize_subtitles(subtitles_path, self._subtitle_max_chars())
            if self.is_podcast_mode() and self.dialogue_timeline:
                subtitle_overlays = self._build_podcast_subtitle_clips(render_width, render_height, target_duration)
            else:
                subtitles = SubtitlesClip(subtitles_path, generator)
                subtitle_pos = self._subtitle_position(render_height)
                subtitles = subtitles.set_pos(subtitle_pos).set_duration(target_duration)
            self.emit_progress(60, "Speaker subtitles generated")
        except Exception as exc:
            warning(f"Failed to generate subtitles, continuing without subtitles: {exc}")

        audio_tracks = [tts_clip.set_fps(44100)]
        random_song = choose_song_for_context(self.subject, self.script)
        random_song_clip = None
        if random_song and os.path.exists(random_song):
            random_song_clip = self.build_bgm_clip(random_song, target_duration, volume=0.08)
            audio_tracks.append(random_song_clip)
        else:
            warning("Background music unavailable. Writing video with TTS audio only.")

        final_clip = final_clip.set_audio(CompositeAudioClip(audio_tracks).set_duration(target_duration))
        final_clip = final_clip.set_duration(target_duration)

        podcast_overlays = self.build_podcast_visual_overlays(render_width, render_height, target_duration)
        podcast_overlays = subtitle_overlays + podcast_overlays
        if subtitles is not None:
            podcast_overlays.insert(0, subtitles)
        if podcast_overlays:
            final_clip = CompositeVideoClip([final_clip] + podcast_overlays, size=(render_width, render_height)).set_duration(target_duration)

        self.write_verified_video(
            clip=final_clip,
            output_path=output_path,
            threads=threads,
            target_duration=target_duration,
        )
        success(f'Wrote Video to "{output_path}"')

        if subtitles is not None:
            subtitles.close()
        if random_song_clip is not None:
            random_song_clip.close()
        final_clip.close()
        for overlay in podcast_overlays:
            try:
                overlay.close()
            except Exception:
                pass
        for clip in clips:
            clip.close()
        tts_clip.close()

        return output_path

    def build_bgm_clip(self, song_path: str, target_duration: float, volume: float = 0.08):
        """
        Builds a background music clip aligned exactly to the final video duration.
        """
        bgm_clip = AudioFileClip(song_path).set_fps(44100)
        if bgm_clip.duration <= 0:
            raise RuntimeError(f"Invalid background music file duration: {song_path}")

        loops = max(1, int(target_duration // bgm_clip.duration) + 1)
        bgm_clip = afx.audio_loop(bgm_clip, duration=target_duration)
        bgm_clip = bgm_clip.subclip(0, target_duration)
        bgm_clip = bgm_clip.fx(afx.volumex, volume)
        return bgm_clip

    def _enable_max_render_performance(self, threads: int) -> int:
        """
        Normalizes the render thread count and boosts process priority on Windows so
        MoviePy/ffmpeg can use the machine's full available performance.
        """
        normalized_threads = max(1, int(threads or 0) or (os.cpu_count() or 1))

        if os.name == "nt":
            try:
                process_handle = ctypes.windll.kernel32.GetCurrentProcess()
                HIGH_PRIORITY_CLASS = 0x00000080
                ctypes.windll.kernel32.SetPriorityClass(process_handle, HIGH_PRIORITY_CLASS)
                if get_verbose():
                    info(
                        f" => Enabled Windows high-priority render mode with {normalized_threads} threads"
                    )
            except Exception as exc:
                warning(f"Failed to raise Windows render priority: {exc}")

        return normalized_threads

    def write_verified_video(self, clip, output_path: str, threads: int, target_duration: float) -> None:
        """
        Writes the final video with stable encoding settings and validates that the file
        can still be decoded near the end.
        """
        threads = self._enable_max_render_performance(threads)
        clip = clip.set_duration(target_duration).set_fps(30)
        self.emit_progress(60, "Preparing final render...")
        render_logger = RenderProgressLogger(self._progress_callback, 61, 78)
        clip.write_videofile(
            output_path,
            threads=threads,
            fps=30,
            codec="libx264",
            audio_codec="aac",
            logger=render_logger,
            temp_audiofile=os.path.join(ROOT_DIR, ".mp", f"{uuid4()}_temp_audio.m4a"),
            remove_temp=True,
            ffmpeg_params=[
                "-threads",
                str(threads),
                "-pix_fmt",
                "yuv420p",
                "-movflags",
                "+faststart",
                "-shortest",
            ],
        )
        self.emit_progress(79, "Validating rendered video...")

        if self.validate_video_file(output_path):
            return

        warning(
            "Initial output validation failed near the end of the video. "
            "Attempting a repair re-encode for stable playback..."
        )
        self.emit_progress(80, "Repairing rendered video...")
        self.reencode_video_file(output_path, threads)
        self.emit_progress(84, "Re-validating repaired video...")
        if not self.validate_video_file(output_path):
            raise RuntimeError(
                f"Final video '{output_path}' still fails playback validation after repair."
            )

    def validate_video_file(self, video_path: str) -> bool:
        """
        Ensures the rendered output is decodable near the start, middle, and end.
        """
        clip = None
        try:
            clip = VideoFileClip(video_path)
            checkpoints = [0.1, max(0.1, clip.duration / 2), max(0.1, clip.duration - 0.25)]
            for checkpoint in checkpoints:
                clip.get_frame(checkpoint)
            return True
        except Exception as exc:
            warning(f"Video validation failed for '{video_path}': {exc}")
            return False
        finally:
            if clip is not None:
                clip.close()

    def reencode_video_file(self, video_path: str, threads: int) -> None:
        """
        Re-encodes a rendered file with ffmpeg if MoviePy's first output is not stable.
        """
        try:
            from imageio_ffmpeg import get_ffmpeg_exe

            ffmpeg_exe = get_ffmpeg_exe()
        except Exception:
            ffmpeg_exe = "ffmpeg"

        repaired_path = f"{video_path}.repaired.mp4"
        command = [
            ffmpeg_exe,
            "-y",
            "-i",
            video_path,
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-r",
            "30",
            "-c:a",
            "aac",
            "-movflags",
            "+faststart",
            "-threads",
            str(max(1, threads)),
            repaired_path,
        ]
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0 or not os.path.exists(repaired_path):
            raise RuntimeError(
                f"ffmpeg repair re-encode failed for '{video_path}': "
                f"{(result.stderr or result.stdout).strip()}"
            )

        os.replace(repaired_path, video_path)

    def backup_video(self, source_path: str) -> List[str]:
        """
        Copies the generated video into stable output and backup directories.

        Args:
            source_path (str): Generated mp4 path

        Returns:
            paths (List[str]): Copied backup paths
        """
        if not source_path or not os.path.exists(source_path):
            raise FileNotFoundError(f"Cannot back up missing video file: {source_path}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_nickname = re.sub(r"[^a-zA-Z0-9_-]+", "_", self._account_nickname).strip("_") or "youtube"
        filename = f"{timestamp}_{safe_nickname}.mp4"
        backup_paths = []

        for target_dir in (get_output_dir(), get_backup_videos_dir()):
            os.makedirs(target_dir, exist_ok=True)
            target_path = os.path.join(target_dir, filename)
            shutil.copy2(source_path, target_path)
            backup_paths.append(os.path.abspath(target_path))
            success(f'Backed up generated video to "{target_path}"')
        if backup_paths:
            self.emit_progress(63, "Stable backups saved")

        self.output_copies = backup_paths
        return backup_paths

    def cleanup_generated_assets(self) -> None:
        """
        Deletes generated local media and asset files after successful multi-platform upload.
        """
        cleanup_paths = []
        cleanup_paths.extend(self.generated_video_segments)
        cleanup_paths.extend(self.images)
        cleanup_paths.extend(self.output_copies)
        cleanup_paths.extend(self.marketing_files)
        cleanup_paths.extend(
            [
                self.video_path,
                self.tts_path,
                self.subtitle_path,
            ]
        )

        removed = 0
        for path in cleanup_paths:
            if not path:
                continue
            if os.path.exists(path) and os.path.isfile(path):
                try:
                    os.remove(path)
                    removed += 1
                except Exception as exc:
                    warning(f"Failed to delete generated file '{path}': {exc}")

        if removed:
            success(f"Deleted {removed} local generated files after successful uploads.")

    def generate_video(self, tts_instance: TTS) -> str:
        """
        Generates a YouTube long-form video based on the provided niche and language.

        Args:
            tts_instance (TTS): Instance of TTS Class.

        Returns:
            path (str): The path to the generated MP4 File.
        """
        self.reset_generation_state()

        if get_youtube_strategy_enabled():
            self.analyze_channel_strategy()

        if self.is_podcast_mode():
            self.emit_progress(6, "Generating podcast roundtable package...")
            self.generate_podcast_package()
        else:
            # Generate the Topic
            self.emit_progress(6, f"Generating {self.content_format} topic...")
            self.generate_topic()

            # Generate the Script
            self.emit_progress(12, f"Writing {self.content_format} script...")
            self.generate_script()

            # Generate the Metadata
            self.emit_progress(18, f"Generating {self.content_format} title and description...")
            self.generate_metadata()

        self.generate_affiliate_assets()
        description_appendix = self.marketing_assets.get("description_appendix", "")
        if description_appendix:
            self.metadata["description"] = (
                f"{self.metadata.get('description', '').strip()}\n{description_appendix}"
            ).strip()

        configured_visual_mode = get_visual_generation_mode()
        visual_mode = configured_visual_mode

        if configured_visual_mode == "nanobanana2_images":
            self.emit_progress(24, "Generating image prompts...")
            if not self.image_prompts:
                self.generate_prompts()
            self.emit_progress(28, "Generating visuals...")
            self.generate_images_from_prompts()
        else:
            try:
                self.generate_video_segments()
                visual_mode = "gemini_video"
            except Exception as exc:
                if configured_visual_mode == "gemini_video" and not self.should_fallback_to_images(exc):
                    raise

                warning(
                    f"Gemini/Veo video generation is unavailable for this run: {exc}. "
                    "Falling back to Nano Banana 2 image generation."
                )
                self.generated_video_segments = []
                self.image_prompts = []
                self.images = []
                self.generate_prompts()
                self.generate_images_from_prompts()
                visual_mode = "nanobanana2_images"

        info(f"Visual generation mode selected: {visual_mode}", False)

        # Generate the TTS
        self.generate_script_to_speech(tts_instance)

        # Combine everything
        path = self.combine()

        if get_verbose():
            info(f" => Generated Video: {path}")

        self.video_path = os.path.abspath(path)
        self.backup_video(self.video_path)
        self.save_marketing_assets()

        return path

    def get_channel_id(self) -> str:
        """
        Gets the Channel ID of the YouTube Account.

        Returns:
            channel_id (str): The Channel ID.
        """
        if getattr(self, "channel_id", ""):
            return self.channel_id

        driver = self.ensure_browser()
        driver.get("https://studio.youtube.com")
        time.sleep(4)
        candidates = [driver.current_url, getattr(driver, "page_source", "")]
        channel_id = ""
        for candidate in candidates:
            match = re.search(r"/channel/([^/?\"'>]+)", candidate or "")
            if match:
                channel_id = match.group(1)
                break

        if not channel_id:
            raise RuntimeError("Could not resolve YouTube Studio channel ID from the logged-in profile.")

        self.channel_id = channel_id

        return channel_id

    def _write_youtube_upload_debug(self, exc: Exception | None = None) -> None:
        """
        Persists the current YouTube upload page state for post-mortem debugging.
        """
        analytics_dir = get_analytics_output_dir()
        os.makedirs(analytics_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_nickname = re.sub(r"[^a-zA-Z0-9_-]+", "_", self._account_nickname).strip("_") or "youtube"
        base_name = f"{timestamp}_{safe_nickname}_youtube_upload_debug"

        driver = self.browser
        payload = {
            "timestamp": datetime.now().isoformat(timespec="seconds"),
            "account_nickname": self._account_nickname,
            "content_format": self.content_format,
            "video_path": self.video_path,
            "title": self.metadata.get("title", ""),
            "description": self.metadata.get("description", ""),
            "url": "",
            "exception": str(exc) if exc else "",
            "traceback": traceback.format_exc() if exc else "",
            "body_excerpt": "",
        }

        if driver is not None:
            try:
                payload["url"] = driver.current_url
            except Exception:
                pass
            try:
                body_text = driver.find_element(By.TAG_NAME, "body").text or ""
                payload["body_excerpt"] = self._truncate_text(body_text, 6000)
            except Exception:
                pass
            try:
                screenshot_path = os.path.join(analytics_dir, f"{base_name}.png")
                driver.save_screenshot(screenshot_path)
                payload["screenshot"] = os.path.abspath(screenshot_path)
            except Exception:
                pass
            try:
                html_path = os.path.join(analytics_dir, f"{base_name}.html")
                with open(html_path, "w", encoding="utf-8") as file:
                    file.write(driver.page_source or "")
                payload["html"] = os.path.abspath(html_path)
            except Exception:
                pass

        debug_path = os.path.join(analytics_dir, f"{base_name}.json")
        with open(debug_path, "w", encoding="utf-8") as file:
            json.dump(payload, file, indent=2, ensure_ascii=False)
        warning(f"YouTube upload debug snapshot written to '{debug_path}'")

    def _get_youtube_upload_body_text(self) -> str:
        driver = self.browser
        if driver is None:
            return ""
        try:
            return (driver.find_element(By.TAG_NAME, "body").text or "").strip()
        except Exception:
            return ""

    def _youtube_daily_limit_message(self) -> str:
        body_text = self._get_youtube_upload_body_text()
        lowered = body_text.lower()
        if any(
            marker in lowered
            for marker in (
                "daily upload limit",
                "daily upload quota",
                "reached your daily upload limit",
                "upload limit",
            )
        ):
            return "YouTube upload blocked: this channel has reached its daily upload limit."

        if any(
            marker in body_text
            for marker in (
                "已達每日上傳數量上限",
                "已达到每日上传数量上限",
                "每日上传数量上限",
                "每天上传数量上限",
            )
        ):
            return "YouTube upload blocked: this channel has reached its daily upload limit."

        return ""

    def _raise_if_youtube_upload_limit_hit(self) -> None:
        message = self._youtube_daily_limit_message()
        if message:
            raise RuntimeError(message)

    def _wait_for_youtube_upload_scrim_to_clear(self, timeout: int = 45) -> None:
        driver = self.browser
        if driver is None:
            return

        end_time = time.time() + max(5, timeout)
        while time.time() < end_time:
            self._raise_if_youtube_upload_limit_hit()
            scrims = driver.find_elements(By.CSS_SELECTOR, "div.dialog-scrim.style-scope.ytcp-uploads-dialog")
            visible_scrim = False
            for scrim in scrims:
                try:
                    if scrim.is_displayed():
                        visible_scrim = True
                        break
                except Exception:
                    continue
            if not visible_scrim:
                return
            time.sleep(1)

        self._raise_if_youtube_upload_limit_hit()

    def _wait_for_upload_textboxes(self, timeout: int = 60):
        driver = self.browser
        if driver is None:
            raise RuntimeError("YouTube browser is not initialized.")

        end_time = time.time() + max(10, timeout)
        last_count = 0
        while time.time() < end_time:
            self._raise_if_youtube_upload_limit_hit()
            textboxes = driver.find_elements(By.ID, YOUTUBE_TEXTBOX_ID)
            if len(textboxes) >= 2:
                self._wait_for_youtube_upload_scrim_to_clear(timeout=10)
                return textboxes
            last_count = len(textboxes)
            time.sleep(1)

        raise RuntimeError(f"YouTube upload page did not expose editable title/description textboxes in time. Found {last_count}.")

    def _click_youtube_element(self, element, description: str = "YouTube element") -> None:
        """
        Clicks a YouTube Studio element with scroll and JS fallbacks that work better in Firefox.
        """
        if element is None:
            raise RuntimeError(f"{description} was not found.")

        self._wait_for_youtube_upload_scrim_to_clear(timeout=20)
        try:
            self.browser.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
                element,
            )
            time.sleep(0.5)
        except Exception:
            pass

        try:
            element.click()
            return
        except Exception:
            pass

        try:
            self.browser.execute_script("arguments[0].click();", element)
            return
        except Exception:
            pass

        try:
            self.browser.execute_script(
                """
                const el = arguments[0];
                const host = el.closest('tp-yt-paper-radio-button, tp-yt-paper-button, ytcp-button');
                if (host) {
                  host.click();
                  return;
                }
                el.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, view: window}));
                """,
                element,
            )
            return
        except Exception as exc:
            raise RuntimeError(f"Could not click {description}: {exc}") from exc

    def _normalize_youtube_upload_title(self, title: str) -> str:
        """
        YouTube Studio rejects titles over 100 characters on upload. Normalize and clamp before upload.
        """
        cleaned = re.sub(r"\s+", " ", str(title or "").strip().strip('"'))
        return self._truncate_text(cleaned, 100)

    def _normalize_youtube_match_text(self, value: str) -> str:
        """
        Normalizes YouTube titles for exact matching across Studio list rows and edit pages.
        """
        return re.sub(r"\s+", " ", str(value or "").replace("\u200b", " ").strip().strip('"')).strip().lower()

    def _extract_youtube_video_id(self, href: str) -> str:
        href = str(href or "").strip()
        if not href:
            return ""

        watch_match = re.search(r"[?&]v=([A-Za-z0-9_-]{6,})", href)
        if watch_match:
            return watch_match.group(1)

        studio_match = re.search(r"/video/([A-Za-z0-9_-]{6,})(?:/|$)", href)
        if studio_match:
            return studio_match.group(1)

        short_match = re.search(r"youtu\.be/([A-Za-z0-9_-]{6,})", href)
        if short_match:
            return short_match.group(1)

        return ""

    def _extract_youtube_studio_row_title(self, row) -> str:
        selectors = [
            "#video-title",
            "a#video-title-link",
            "yt-formatted-string#video-title",
            "a[title]",
        ]

        for selector in selectors:
            try:
                elements = row.find_elements(By.CSS_SELECTOR, selector)
            except Exception:
                continue

            for element in elements:
                candidate = (
                    element.get_attribute("title")
                    or element.get_attribute("aria-label")
                    or element.text
                    or element.get_attribute("textContent")
                    or ""
                )
                candidate = re.sub(r"\s+", " ", str(candidate).strip())
                if candidate:
                    return candidate

        row_text = re.sub(r"\s+\n", "\n", row.text or "")
        for line in row_text.splitlines():
            cleaned_line = re.sub(r"\s+", " ", line.strip())
            if cleaned_line:
                return cleaned_line

        return ""

    def _extract_youtube_studio_row_href(self, row) -> str:
        try:
            anchors = row.find_elements(By.TAG_NAME, "a")
        except Exception:
            return ""

        href_candidates = [
            (anchor.get_attribute("href") or "").strip()
            for anchor in anchors
            if (anchor.get_attribute("href") or "").strip()
        ]

        preferred_edit_href = next(
            (href for href in href_candidates if "/video/" in href and "/edit" in href),
            "",
        )
        if preferred_edit_href:
            return preferred_edit_href

        preferred_studio_href = next(
            (href for href in href_candidates if "/video/" in href),
            "",
        )
        if preferred_studio_href:
            return preferred_studio_href

        return next((href for href in href_candidates if "watch?v=" in href), "")

    def _find_uploaded_video_candidate(self, expected_title: str, timeout: int = 90) -> tuple[str, str]:
        driver = self.browser
        if driver is None:
            raise RuntimeError("YouTube browser is not initialized.")

        studio_pages = [
            f"https://studio.youtube.com/channel/{self.channel_id}/videos/upload",
            f"https://studio.youtube.com/channel/{self.channel_id}/videos",
        ]
        expected_normalized = self._normalize_youtube_match_text(expected_title)
        deadline = time.time() + max(20, timeout)

        while time.time() < deadline:
            for studio_page in studio_pages:
                driver.get(studio_page)
                time.sleep(4)

                videos = driver.find_elements(By.TAG_NAME, "ytcp-video-row")
                for row in videos:
                    row_title = self._extract_youtube_studio_row_title(row)
                    if not row_title:
                        continue

                    row_title_normalized = self._normalize_youtube_match_text(row_title)
                    if expected_normalized and row_title_normalized != expected_normalized:
                        continue

                    matched_href = self._extract_youtube_studio_row_href(row)
                    if matched_href:
                        return matched_href, row_title

            time.sleep(5)

        return "", ""

    def _verify_uploaded_video_candidate(self, candidate_href: str, expected_title: str, timeout: int = 45) -> str:
        driver = self.browser
        if driver is None:
            raise RuntimeError("YouTube browser is not initialized.")

        video_id = self._extract_youtube_video_id(candidate_href)
        if not video_id:
            raise RuntimeError(f"Could not extract a YouTube video ID from candidate href: {candidate_href}")

        expected_normalized = self._normalize_youtube_match_text(expected_title)
        edit_url = (
            candidate_href
            if "/video/" in candidate_href
            else f"https://studio.youtube.com/video/{video_id}/edit"
        )

        deadline = time.time() + max(15, timeout)
        seen_titles = []

        while time.time() < deadline:
            driver.get(edit_url)
            time.sleep(4)

            title_values = []
            try:
                title_values = driver.execute_script(
                    """
                    return Array.from(document.querySelectorAll('ytcp-social-suggestions-textbox #textbox'))
                      .map(el => (el.innerText || el.textContent || '').trim())
                      .filter(Boolean);
                    """
                ) or []
            except Exception:
                title_values = []

            normalized_titles = []
            for title_value in title_values:
                normalized = self._normalize_youtube_match_text(title_value)
                if normalized:
                    normalized_titles.append(normalized)
                    if normalized not in seen_titles:
                        seen_titles.append(normalized)

            if expected_normalized and expected_normalized in normalized_titles:
                return build_url(video_id)

            time.sleep(3)

        raise RuntimeError(
            "YouTube Studio exposed a candidate video ID, but the edit page title did not match the "
            f"uploaded title. expected='{expected_title}' seen={seen_titles}"
        )

    def _wait_for_visibility_options(self, target_visibility: str = "public", timeout: int = 45):
        """
        Waits until the final YouTube visibility step is interactive.
        """
        driver = self.browser
        if driver is None:
            raise RuntimeError("YouTube browser is not initialized.")

        end_time = time.time() + max(10, timeout)
        while time.time() < end_time:
            self._wait_for_youtube_upload_scrim_to_clear(timeout=10)
            radio_button = self._find_visibility_option(target_visibility=target_visibility)
            try:
                done_button = driver.find_element(By.ID, YOUTUBE_DONE_BUTTON_ID)
            except Exception:
                done_button = None
            if radio_button is not None and done_button is not None:
                return radio_button, done_button
            time.sleep(1)

        raise RuntimeError(
            f"YouTube visibility options did not become interactive in time for '{target_visibility}'."
        )

    def _find_visibility_option(self, target_visibility: str = "public"):
        """
        Finds the requested visibility option on the final YouTube upload step.
        """
        driver = self.browser
        if driver is None:
            return None

        visibility = str(target_visibility or "public").strip().lower()
        label_map = {
            "public": {
                "name": "PUBLIC",
                "labels": ["Public", "公開", "公开"],
                "fallback_index": 0,
            },
            "private": {
                "name": "PRIVATE",
                "labels": ["Private", "私人", "私密"],
                "fallback_index": 1,
            },
            "unlisted": {
                "name": "UNLISTED",
                "labels": ["Unlisted", "不公開", "不公开"],
                "fallback_index": 2,
            },
        }
        target = label_map.get(visibility, label_map["public"])

        xpath_candidates = [f"//tp-yt-paper-radio-button[@name='{target['name']}']"]
        for label in target["labels"]:
            xpath_candidates.append(
                f"//tp-yt-paper-radio-button[.//div[contains(normalize-space(.), '{label}')]]"
            )
            xpath_candidates.append(
                f"//tp-yt-paper-radio-button[.//*[contains(normalize-space(.), '{label}')]]"
            )

        for xpath in xpath_candidates:
            try:
                elements = driver.find_elements(By.XPATH, xpath)
                for element in elements:
                    if element.is_displayed():
                        return element
            except Exception:
                continue

        try:
            radio_buttons = driver.find_elements(By.XPATH, YOUTUBE_RADIO_BUTTON_XPATH)
            if len(radio_buttons) >= 3:
                fallback_index = int(target["fallback_index"])
                if 0 <= fallback_index < len(radio_buttons):
                    return radio_buttons[fallback_index]
        except Exception:
            pass

        return None

        xpath_candidates = [
            "//tp-yt-paper-radio-button[@name='UNLISTED']",
            "//tp-yt-paper-radio-button[.//div[contains(normalize-space(.), 'Unlisted')]]",
            "//tp-yt-paper-radio-button[.//*[contains(normalize-space(.), 'Unlisted')]]",
            "//tp-yt-paper-radio-button[.//div[contains(normalize-space(.), '不公開')]]",
            "//tp-yt-paper-radio-button[.//div[contains(normalize-space(.), '不公开')]]",
        ]

        for xpath in xpath_candidates:
            try:
                elements = driver.find_elements(By.XPATH, xpath)
                for element in elements:
                    if element.is_displayed():
                        return element
            except Exception:
                continue

        try:
            radio_buttons = driver.find_elements(By.XPATH, YOUTUBE_RADIO_BUTTON_XPATH)
            if len(radio_buttons) >= 3:
                return radio_buttons[2]
        except Exception:
            pass

        return None

    def upload_video(self) -> bool:
        """
        Uploads the video to YouTube.

        Returns:
            success (bool): Whether the upload was successful or not.
        """
        if not getattr(self, "video_path", ""):
            error("No generated video is loaded for upload. Generate a video first.")
            return False
        if not getattr(self, "metadata", None):
            error("No generated metadata is available for upload. Generate the video in this run before uploading.")
            return False

        try:
            self.get_channel_id()

            driver = self.ensure_browser()
            verbose = get_verbose()
            upload_title = self._normalize_youtube_upload_title(self.metadata.get("title", ""))
            self.metadata["title"] = upload_title

            # Go to youtube.com/upload
            driver.get("https://www.youtube.com/upload")

            # Set video file
            FILE_PICKER_TAG = "ytcp-uploads-file-picker"
            file_picker = driver.find_element(By.TAG_NAME, FILE_PICKER_TAG)
            INPUT_TAG = "input"
            file_input = file_picker.find_element(By.TAG_NAME, INPUT_TAG)
            file_input.send_keys(self.video_path)

            # Wait for upload to finish
            time.sleep(5)
            self._raise_if_youtube_upload_limit_hit()
            self._wait_for_youtube_upload_scrim_to_clear(timeout=20)

            # Set title
            textboxes = self._wait_for_upload_textboxes(timeout=60)

            title_el = textboxes[0]
            description_el = textboxes[-1]

            if verbose:
                info("\t=> Setting title...")

            self._replace_textbox_value(title_el, upload_title)

            if verbose:
                info("\t=> Setting description...")

            # Set description
            time.sleep(2)
            self._wait_for_youtube_upload_scrim_to_clear(timeout=20)
            self._replace_textbox_value(description_el, self.metadata["description"])

            time.sleep(0.5)

            # Set `made for kids` option
            if verbose:
                info("\t=> Setting `made for kids` option...")

            is_for_kids_checkbox = driver.find_element(
                By.NAME, YOUTUBE_MADE_FOR_KIDS_NAME
            )
            is_not_for_kids_checkbox = driver.find_element(
                By.NAME, YOUTUBE_NOT_MADE_FOR_KIDS_NAME
            )

            if not get_is_for_kids():
                is_not_for_kids_checkbox.click()
            else:
                is_for_kids_checkbox.click()

            time.sleep(0.5)

            # Click next
            if verbose:
                info("\t=> Clicking next...")

            next_button = driver.find_element(By.ID, YOUTUBE_NEXT_BUTTON_ID)
            next_button.click()

            # Click next again
            if verbose:
                info("\t=> Clicking next again...")
            next_button = driver.find_element(By.ID, YOUTUBE_NEXT_BUTTON_ID)
            next_button.click()

            # Wait for 2 seconds
            time.sleep(2)

            # Click next again
            if verbose:
                info("\t=> Clicking next again...")
            next_button = driver.find_element(By.ID, YOUTUBE_NEXT_BUTTON_ID)
            next_button.click()

            # Set as public
            if verbose:
                info("\t=> Setting as public...")

            radio_button, done_button = self._wait_for_visibility_options(
                target_visibility="public",
                timeout=45,
            )
            self._click_youtube_element(radio_button, "YouTube public visibility option")

            if verbose:
                info("\t=> Clicking done button...")

            self._click_youtube_element(done_button, "YouTube done button")

            # Wait for 2 seconds
            time.sleep(2)

            # Get latest video
            if verbose:
                info("\t=> Getting video URL...")

            matched_href, matched_title = self._find_uploaded_video_candidate(upload_title, timeout=90)
            url = ""

            if matched_href:
                if verbose:
                    info(
                        f"\t=> Verifying uploaded video candidate: href={matched_href} title={matched_title}"
                    )
                url = self._verify_uploaded_video_candidate(matched_href, upload_title, timeout=45)
                self.uploaded_video_url = url
                if verbose:
                    success(f" => Uploaded Video: {url}")
            else:
                raise RuntimeError(
                    "YouTube Studio did not expose an exact title match for the uploaded video in time after upload "
                    "completed. Treating this as a failed upload to avoid a false-positive success state."
                )

            # Add video to cache
            self.add_video(
                {
                    "content_format": self.content_format,
                    "title": self.metadata["title"],
                    "description": self.metadata["description"],
                    "marketing_assets": self.marketing_assets,
                    "marketing_files": self.marketing_files,
                    "url": url,
                    "date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
            )

            # Close the browser
            return True
        except Exception as exc:
            self._write_youtube_upload_debug(exc)
            error(f"YouTube upload failed: {exc}")
            error(traceback.format_exc(), show_emoji=False)
            return False
        finally:
            self.close_browser()

    def _replace_textbox_value(self, element, value: str) -> None:
        """
        Replaces text in YouTube Studio editable fields without using clear(),
        which is blocked by CSP in some Firefox builds.

        Args:
            element: Selenium WebElement for the textbox.
            value (str): Desired text value.
        """
        self._wait_for_youtube_upload_scrim_to_clear(timeout=20)
        try:
            self.browser.execute_script(
                "arguments[0].scrollIntoView({block: 'center', inline: 'nearest'});",
                element,
            )
        except Exception:
            pass
        try:
            element.click()
        except Exception:
            self.browser.execute_script("arguments[0].click();", element)
        time.sleep(0.5)
        element.send_keys(Keys.CONTROL, "a")
        time.sleep(0.2)
        element.send_keys(Keys.DELETE)
        time.sleep(0.2)
        element.send_keys(value)

    def get_videos(self) -> List[dict]:
        """
        Gets the uploaded videos from the YouTube Channel.

        Returns:
            videos (List[dict]): The uploaded videos.
        """
        if not os.path.exists(get_youtube_cache_path()):
            # Create the cache file
            with open(get_youtube_cache_path(), "w", encoding="utf-8") as file:
                json.dump({"accounts": []}, file, indent=4)
            return []

        videos = []
        # Read the cache file
        with open(get_youtube_cache_path(), "r", encoding="utf-8") as file:
            previous_json = json.loads(file.read())
            # Find our account
            accounts = previous_json["accounts"]
            for account in accounts:
                if account["id"] == self._account_uuid:
                    videos = account["videos"]

        return videos
