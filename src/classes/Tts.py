import base64
import os
import re
import subprocess
import tempfile
import time
import warnings

import numpy as np
import requests
import soundfile as sf

from config import (
    ROOT_DIR,
    get_gcloud_sdk_path,
    get_gemini_tts_model,
    get_google_cloud_project,
    get_tts_provider,
    get_tts_voice,
)

DEFAULT_GEMINI_TTS_MODEL = "gemini-2.5-pro-tts"
TTS_SAMPLE_RATE = 24000
GEMINI_PROVIDER_ALIASES = {"gemini_tts", "gemini_2_5_tts", "google_gemini_tts"}
RETRYABLE_STATUS_CODES = {401, 408, 429, 500, 502, 503, 504}

GEMINI_VOICE_MAP = {
    "Bella": "Kore",
    "Luna": "Leda",
    "Rosie": "Callirrhoe",
    "Kiki": "Aoede",
    "Hugo": "Charon",
    "Jasper": "Puck",
    "Bruno": "Achird",
    "Leo": "Fenrir",
}


class TTS:
    def __init__(self) -> None:
        self._voice = get_tts_voice()
        configured_provider = str(get_tts_provider()).strip().lower()
        if configured_provider not in GEMINI_PROVIDER_ALIASES:
            warnings.warn(
                f"Only gemini_tts is supported now. Ignoring configured provider '{configured_provider or 'empty'}'."
            )

        self._provider = "gemini_tts"
        self._model_name = get_gemini_tts_model() or DEFAULT_GEMINI_TTS_MODEL
        self._google_project = get_google_cloud_project().strip()
        self._gcloud_cmd = self._resolve_gcloud_cmd()
        self._access_token = ""
        self._access_token_ts = 0.0

        if not self._google_project:
            raise RuntimeError("google_cloud_project is not configured for Gemini TTS.")

    @property
    def available_voices(self):
        return sorted(GEMINI_VOICE_MAP.keys())

    def _build_silence(self, pause_ms: int):
        pause_samples = int(TTS_SAMPLE_RATE * max(0, pause_ms) / 1000.0)
        if pause_samples <= 0:
            return np.zeros(0, dtype=np.float32)
        return np.zeros(pause_samples, dtype=np.float32)

    def _resolve_gemini_voice(self, voice: str) -> str:
        cleaned = str(voice or self._voice).strip() or self._voice
        return GEMINI_VOICE_MAP.get(cleaned, cleaned)

    def _resolve_gcloud_cmd(self) -> str:
        configured_root = get_gcloud_sdk_path().strip()
        candidates = []
        if configured_root:
            candidates.append(os.path.join(configured_root, "bin", "gcloud.cmd"))
            candidates.append(os.path.join(configured_root, "bin", "gcloud.exe"))
        candidates.append(r"C:\Users\busuz\AppData\Local\Google\CloudSDKArchive\google-cloud-sdk\bin\gcloud.cmd")

        for candidate in candidates:
            if candidate and os.path.exists(candidate):
                return candidate

        raise RuntimeError("Google Cloud SDK could not be found.")

    def _run_gcloud(self, *args: str) -> str:
        result = subprocess.run(
            [self._gcloud_cmd, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout).strip() or f"gcloud {' '.join(args)} failed")
        return (result.stdout or "").strip()

    def _get_gcloud_access_token(self, force_refresh: bool = False) -> str:
        now = time.time()
        if not force_refresh and self._access_token and (now - self._access_token_ts) < 2700:
            return self._access_token

        token = self._run_gcloud("auth", "application-default", "print-access-token")
        if not token:
            token = self._run_gcloud("auth", "print-access-token")
        if not token:
            raise RuntimeError("No Google Cloud access token is available for Gemini TTS.")

        self._access_token = token
        self._access_token_ts = now
        return token

    def _build_gemini_tts_headers(self, force_refresh: bool = False) -> dict:
        return {
            "Authorization": f"Bearer {self._get_gcloud_access_token(force_refresh=force_refresh)}",
            "x-goog-user-project": self._google_project,
            "Content-Type": "application/json",
        }

    def _post_gemini_tts_payload(self, payload: dict) -> dict:
        last_error = None

        for attempt in range(1, 4):
            force_refresh = attempt > 1
            try:
                response = requests.post(
                    "https://texttospeech.googleapis.com/v1/text:synthesize",
                    headers=self._build_gemini_tts_headers(force_refresh=force_refresh),
                    json=payload,
                    timeout=300,
                )
            except requests.RequestException as exc:
                last_error = exc
                if attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise RuntimeError(f"Gemini TTS request failed after {attempt} attempts: {exc}") from exc

            if response.ok:
                return response.json()

            body_text = (response.text or "").strip()
            last_error = RuntimeError(
                f"Gemini TTS request failed with HTTP {response.status_code}: {body_text or 'empty response body'}"
            )

            if response.status_code in RETRYABLE_STATUS_CODES and attempt < 3:
                time.sleep(2 ** attempt)
                continue

            raise last_error

        raise last_error or RuntimeError("Gemini TTS request failed with an unknown error.")

    def _synthesize_gemini_payload(self, payload: dict) -> np.ndarray:
        body = self._post_gemini_tts_payload(payload)
        audio_content = str(body.get("audioContent", "")).strip()
        if not audio_content:
            raise RuntimeError(f"Gemini TTS did not return audioContent. Response: {body}")

        temp_dir = os.path.join(ROOT_DIR, ".mp")
        os.makedirs(temp_dir, exist_ok=True)

        with tempfile.NamedTemporaryFile(delete=False, suffix=".wav", dir=temp_dir) as temp_wav:
            temp_path = temp_wav.name
            temp_wav.write(base64.b64decode(audio_content))

        try:
            return self._read_audio_array(temp_path)
        finally:
            if os.path.exists(temp_path):
                os.remove(temp_path)

    def _build_gemini_dialogue_prompt(self) -> str:
        return (
            "Read the following dialogue exactly as written. "
            "This is a premium current-affairs roundtable podcast. "
            "Keep a natural human speaking pace, clear turn-taking, and distinct speaker personalities. "
            "Do not paraphrase, add extra words, or skip any lines."
        )

    def _sanitize_gemini_speaker_alias(self, speaker: str, seen_aliases: set[str]) -> str:
        base_alias = re.sub(r"[^A-Za-z0-9]", "", str(speaker or "").strip()) or "Speaker"
        alias = base_alias
        suffix = 2
        while alias in seen_aliases:
            alias = f"{base_alias}{suffix}"
            suffix += 1
        seen_aliases.add(alias)
        return alias

    def _build_gemini_single_speaker_prompt(self, turn: dict | None = None, speed: float = 1.05) -> str:
        turn = turn or {}
        role = str(turn.get("role", "")).strip()
        delivery_style = str(turn.get("delivery_style", "")).strip()
        speaker = str(turn.get("speaker", "")).strip()
        if speed >= 1.08:
            pace = "slightly brisk and energetic"
        elif speed >= 1.05:
            pace = "natural and confident"
        else:
            pace = "measured but not slow"

        prompt_parts = [
            "Read the following exactly as written for a premium current-affairs video podcast.",
            f"Keep the pace {pace}.",
            "Sound natural, human, and conversational.",
            "Do not paraphrase, add filler, or skip any words.",
        ]
        if speaker:
            prompt_parts.insert(1, f"The speaker is {speaker}.")
        if role:
            prompt_parts.insert(2, f"The role is {role}.")
        if delivery_style:
            prompt_parts.insert(3, f"Delivery style: {delivery_style}.")
        return " ".join(prompt_parts)

    def _synthesize_gemini_text_audio(self, text: str, voice: str, prompt: str | None = None) -> np.ndarray:
        payload = {
            "input": {
                "prompt": prompt or "Read the following exactly as written in a natural, polished podcast voice.",
                "text": text,
            },
            "voice": {
                "languageCode": "en-US",
                "name": self._resolve_gemini_voice(voice),
                "modelName": self._model_name or DEFAULT_GEMINI_TTS_MODEL,
            },
            "audioConfig": {
                "audioEncoding": "LINEAR16",
                "sampleRateHertz": TTS_SAMPLE_RATE,
            },
        }
        return self._synthesize_gemini_payload(payload)

    def _synthesize_gemini_dialogue_chunk(self, turns) -> np.ndarray:
        speaker_configs = []
        seen_aliases = set()
        speaker_alias_map = {}
        markup_turns = []

        for turn in turns:
            speaker = str(turn.get("speaker", "Speaker")).strip() or "Speaker"
            voice = str(turn.get("voice") or self._voice).strip() or self._voice
            tts_text = str(turn.get("tts_text") or turn.get("text", "")).strip()
            if not tts_text:
                continue
            alias = speaker_alias_map.get(speaker)
            if not alias:
                alias = self._sanitize_gemini_speaker_alias(speaker, seen_aliases)
                speaker_alias_map[speaker] = alias
                speaker_configs.append(
                    {
                        "speakerAlias": alias,
                        "speakerId": self._resolve_gemini_voice(voice),
                    }
                )
            markup_turns.append({"speaker": alias, "text": tts_text})

        if not markup_turns:
            return np.zeros(0, dtype=np.float32)

        payload = {
            "input": {
                "prompt": self._build_gemini_dialogue_prompt(),
                "multiSpeakerMarkup": {
                    "turns": markup_turns,
                },
            },
            "voice": {
                "languageCode": "en-US",
                "modelName": self._model_name or DEFAULT_GEMINI_TTS_MODEL,
                "multiSpeakerVoiceConfig": {
                    "speakerVoiceConfigs": speaker_configs,
                },
            },
            "audioConfig": {
                "audioEncoding": "LINEAR16",
                "sampleRateHertz": TTS_SAMPLE_RATE,
            },
        }
        return self._synthesize_gemini_payload(payload)

    def _read_audio_array(self, path: str) -> np.ndarray:
        audio, _ = sf.read(path, dtype="float32")
        if isinstance(audio, np.ndarray) and audio.ndim == 2:
            audio = audio.mean(axis=1)
        return np.asarray(audio, dtype=np.float32)

    def synthesize(self, text, output_file=os.path.join(ROOT_DIR, ".mp", "audio.wav"), voice=None, speed=1.0):
        active_voice = voice or self._voice
        audio = self._synthesize_gemini_text_audio(
            text,
            active_voice,
            prompt=self._build_gemini_single_speaker_prompt(
                {"delivery_style": "natural polished narration"},
                speed=float(speed or 1.0),
            ),
        )
        sf.write(output_file, audio, TTS_SAMPLE_RATE)
        return output_file

    def synthesize_dialogue(
        self,
        turns,
        output_file=os.path.join(ROOT_DIR, ".mp", "audio.wav"),
        pause_ms: int = 220,
    ):
        combined = []
        timeline = []
        cursor = 0.0

        for index, turn in enumerate(turns):
            subtitle_text = str(turn.get("text", "")).strip()
            tts_text = str(turn.get("tts_text") or subtitle_text).strip()
            if not subtitle_text or not tts_text:
                continue

            voice = str(turn.get("voice") or self._voice).strip() or self._voice
            speed = float(turn.get("speed", 1.0) or 1.0)
            turn_pause_ms = int(turn.get("pause_ms", pause_ms) or pause_ms)
            silence = self._build_silence(turn_pause_ms)

            try:
                audio = self._synthesize_gemini_text_audio(
                    tts_text,
                    voice,
                    prompt=self._build_gemini_single_speaker_prompt(turn, speed=speed),
                )
            except Exception as exc:
                speaker = str(turn.get("speaker", "Speaker")).strip() or "Speaker"
                raise RuntimeError(
                    "Gemini TTS dialogue synthesis failed "
                    f"at turn {index + 1} ({speaker}, voice={voice}, model={self._model_name}): {exc}"
                ) from exc

            duration = len(audio) / float(TTS_SAMPLE_RATE)
            start = cursor
            end = start + duration
            timeline.append(
                {
                    "index": len(timeline) + 1,
                    "speaker": str(turn.get("speaker", "Speaker")).strip() or "Speaker",
                    "voice": voice,
                    "text": subtitle_text,
                    "start": start,
                    "end": end,
                }
            )

            combined.append(audio)
            cursor = end

            if index < len(turns) - 1 and len(silence) > 0:
                combined.append(silence)
                cursor += len(silence) / float(TTS_SAMPLE_RATE)

        if not combined:
            raise ValueError("No dialogue turns could be synthesized.")

        audio = np.concatenate(combined)
        sf.write(output_file, audio, TTS_SAMPLE_RATE)
        return {"path": output_file, "timeline": timeline, "duration": cursor}
