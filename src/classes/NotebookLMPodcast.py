import json
import os
import shutil
import subprocess
import time
from typing import Iterable, Optional

import requests

from config import (
    get_gcloud_sdk_path,
    get_google_cloud_project,
    get_notebooklm_location,
    get_notebooklm_project_id,
)


class NotebookLMPodcast:
    def __init__(
        self,
        project_id: Optional[str] = None,
        location: Optional[str] = None,
        gcloud_sdk_path: Optional[str] = None,
    ) -> None:
        self.project_id = (project_id or get_notebooklm_project_id() or get_google_cloud_project()).strip()
        self.location = (location or get_notebooklm_location()).strip() or "global"
        self.gcloud_sdk_path = (gcloud_sdk_path or get_gcloud_sdk_path()).strip()
        self.gcloud_cmd = self._resolve_gcloud_cmd()
        self.api_base = "https://discoveryengine.googleapis.com/v1"
        self.api_base_v1alpha = "https://discoveryengine.googleapis.com/v1alpha"

    def _resolve_gcloud_cmd(self) -> str:
        candidates = []
        if self.gcloud_sdk_path:
            candidates.append(os.path.join(self.gcloud_sdk_path, "bin", "gcloud.cmd"))
            candidates.append(os.path.join(self.gcloud_sdk_path, "bin", "gcloud.exe"))

        which_cmd = shutil.which("gcloud.cmd") or shutil.which("gcloud")
        if which_cmd:
            candidates.append(which_cmd)

        candidates.append(r"C:\Users\busuz\AppData\Local\Google\CloudSDKArchive\google-cloud-sdk\bin\gcloud.cmd")

        for candidate in candidates:
            if candidate and os.path.exists(candidate):
                return candidate

        raise RuntimeError(
            "Google Cloud SDK was not found. Run scripts/setup_notebooklm_podcast.ps1 first."
        )

    def _run_gcloud(self, *args: str, check: bool = True) -> str:
        result = subprocess.run(
            [self.gcloud_cmd, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        if check and result.returncode != 0:
            raise RuntimeError((result.stderr or result.stdout).strip() or f"gcloud failed: {' '.join(args)}")
        return (result.stdout or "").strip()

    def get_active_account(self) -> str:
        output = self._run_gcloud("auth", "list", "--format=json")
        accounts = json.loads(output or "[]")
        for account in accounts:
            if account.get("status") == "ACTIVE":
                return str(account.get("account", "")).strip()
        return ""

    def get_access_token(self) -> str:
        token = self._run_gcloud("auth", "print-access-token")
        if not token:
            raise RuntimeError("No Google Cloud access token available. Run gcloud auth login first.")
        return token

    def _authorized_headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.get_access_token()}",
            "Content-Type": "application/json",
        }

    def _post_json(self, url: str, payload: dict, timeout: int = 300) -> dict:
        response = requests.post(
            url,
            headers=self._authorized_headers(),
            json=payload,
            timeout=timeout,
        )
        response.raise_for_status()
        return response.json()

    def _normalize_contexts(self, contexts: Iterable[dict | str]) -> list[dict]:
        normalized: list[dict] = []
        for item in contexts:
            if isinstance(item, str):
                text_value = item.strip()
                if text_value:
                    normalized.append({"text": text_value})
                continue

            if not isinstance(item, dict):
                continue

            if "text" in item:
                text_value = str(item.get("text", "")).strip()
                if text_value:
                    normalized.append({"text": text_value})
                continue

            blob_data = item.get("blob")
            if isinstance(blob_data, str) and blob_data.strip():
                normalized.append({"blob": blob_data.strip()})
                continue

            if isinstance(blob_data, dict) and blob_data.get("data"):
                normalized.append({"blob": str(blob_data.get("data")).strip()})
                continue

            inline_data = item.get("inlineData") or item.get("inline_data")
            if isinstance(inline_data, dict) and inline_data.get("data"):
                normalized.append({"blob": str(inline_data.get("data")).strip()})

        return normalized

    def _normalize_user_contents(self, contexts: Iterable[dict | str]) -> list[dict]:
        user_contents: list[dict] = []
        for item in contexts:
            if isinstance(item, str):
                text_value = item.strip()
                if text_value:
                    user_contents.append(
                        {
                            "textContent": {
                                "sourceName": "Generated context",
                                "content": text_value,
                            }
                        }
                    )
                continue

            if not isinstance(item, dict):
                continue

            if "text" in item:
                text_value = str(item.get("text", "")).strip()
                source_name = str(item.get("sourceName", "Generated context")).strip() or "Generated context"
                if text_value:
                    user_contents.append(
                        {
                            "textContent": {
                                "sourceName": source_name,
                                "content": text_value,
                            }
                        }
                    )
                continue

            text_content = item.get("textContent") or item.get("text_content")
            if isinstance(text_content, dict):
                content_value = str(text_content.get("content", "")).strip()
                source_name = str(text_content.get("sourceName", "Generated context")).strip() or "Generated context"
                if content_value:
                    user_contents.append(
                        {
                            "textContent": {
                                "sourceName": source_name,
                                "content": content_value,
                            }
                        }
                    )

        return user_contents

    def create_notebook(self, title: str) -> dict:
        if not self.project_id:
            raise RuntimeError("NotebookLM project id is not configured.")
        parent = f"projects/{self.project_id}/locations/{self.location}"
        return self._post_json(
            f"{self.api_base_v1alpha}/{parent}/notebooks",
            {"title": title.strip()},
            timeout=120,
        )

    def batch_create_sources(self, notebook_name: str, contexts: Iterable[dict | str]) -> dict:
        user_contents = self._normalize_user_contents(contexts)
        if not user_contents:
            raise RuntimeError("NotebookLM source upload requires at least one valid text context.")
        return self._post_json(
            f"{self.api_base_v1alpha}/{notebook_name}/sources:batchCreate",
            {"userContents": user_contents},
            timeout=180,
        )

    def create_audio_overview(
        self,
        notebook_name: str,
        episode_focus: str = "",
        language_code: str = "en-US",
        source_ids: Optional[Iterable[dict]] = None,
    ) -> dict:
        generation_options: dict = {}
        if episode_focus.strip():
            generation_options["episodeFocus"] = episode_focus.strip()
        if language_code.strip():
            generation_options["languageCode"] = language_code.strip()
        if source_ids:
            normalized_ids = [source_id for source_id in source_ids if source_id]
            if normalized_ids:
                generation_options["sourceIds"] = normalized_ids
        return self._post_json(
            f"{self.api_base_v1alpha}/{notebook_name}/audioOverviews",
            {"generationOptions": generation_options},
            timeout=300,
        )

    def create_audio_overview_from_contexts(
        self,
        contexts: Iterable[dict | str],
        title: str,
        episode_focus: str = "",
        language_code: str = "en-US",
    ) -> dict:
        notebook = self.create_notebook(title=title)
        notebook_name = notebook.get("name", "").strip()
        if not notebook_name:
            raise RuntimeError("NotebookLM did not return a notebook resource name.")

        source_response = self.batch_create_sources(notebook_name, contexts)
        source_ids = [
            source.get("sourceId")
            for source in source_response.get("sources", [])
            if isinstance(source, dict) and source.get("sourceId")
        ]
        audio_response = self.create_audio_overview(
            notebook_name=notebook_name,
            episode_focus=episode_focus,
            language_code=language_code,
            source_ids=source_ids,
        )
        return {
            "notebook": notebook,
            "sources": source_response,
            "audioOverviewResponse": audio_response,
        }

    def create_podcast(
        self,
        contexts: Iterable[dict | str],
        title: str,
        description: str = "",
        focus: str = "",
        length: str = "STANDARD",
        language_code: str = "en-US",
    ) -> dict:
        if not self.project_id:
            raise RuntimeError("NotebookLM project id is not configured.")

        normalized_contexts = self._normalize_contexts(contexts)
        if not normalized_contexts:
            raise RuntimeError("NotebookLM podcast generation requires at least one valid context item.")

        podcast_config = {
            "length": (length or "STANDARD").strip().upper(),
        }
        if focus.strip():
            podcast_config["focus"] = focus.strip()
        if language_code.strip():
            podcast_config["languageCode"] = language_code.strip()

        payload = {
            "podcastConfig": podcast_config,
            "contexts": normalized_contexts,
            "title": title,
            "description": description,
        }
        return self._post_json(
            f"{self.api_base}/projects/{self.project_id}/locations/{self.location}/podcasts",
            payload,
            timeout=300,
        )

    def get_operation(self, operation_name: str) -> dict:
        response = requests.get(
            f"{self.api_base}/{operation_name}",
            headers={"Authorization": f"Bearer {self.get_access_token()}"},
            timeout=120,
        )
        response.raise_for_status()
        return response.json()

    def wait_for_operation(self, operation_name: str, poll_seconds: int = 15, timeout_seconds: int = 1800) -> dict:
        start = time.time()
        while True:
            operation = self.get_operation(operation_name)
            if operation.get("done"):
                return operation
            if time.time() - start > timeout_seconds:
                raise TimeoutError(f"NotebookLM podcast operation timed out: {operation_name}")
            time.sleep(max(5, int(poll_seconds)))

    def download_podcast(self, operation_name: str, output_path: str) -> str:
        response = requests.get(
            f"{self.api_base}/{operation_name}:download?alt=media",
            headers={"Authorization": f"Bearer {self.get_access_token()}"},
            timeout=300,
            stream=True,
        )
        response.raise_for_status()

        with open(output_path, "wb") as fh:
            for chunk in response.iter_content(chunk_size=1024 * 256):
                if chunk:
                    fh.write(chunk)

        return output_path

    def preflight(self) -> dict:
        project_id = self.project_id
        active_account = self.get_active_account()
        access_token = ""
        try:
            access_token = self.get_access_token()
        except Exception:
            access_token = ""

        service_enabled = False
        if project_id:
            try:
                services = self._run_gcloud(
                    "services",
                    "list",
                    "--enabled",
                    "--project",
                    project_id,
                    "--filter=config.name:discoveryengine.googleapis.com",
                    "--format=value(config.name)",
                )
                service_enabled = "discoveryengine.googleapis.com" in services
            except Exception:
                service_enabled = False

        return {
            "gcloud_cmd": self.gcloud_cmd,
            "project_id": project_id,
            "location": self.location,
            "active_account": active_account,
            "has_access_token": bool(access_token),
            "discoveryengine_enabled": service_enabled,
        }
