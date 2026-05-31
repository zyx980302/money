#!/usr/bin/env python3
import json
import os
import subprocess
import sys


ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT_DIR, "config.json")
DEFAULT_GCLOUD = r"C:\Users\busuz\AppData\Local\Google\CloudSDKArchive\google-cloud-sdk\bin\gcloud.cmd"


def ok(msg: str) -> None:
    print(f"[OK] {msg}")


def warn(msg: str) -> None:
    print(f"[WARN] {msg}")


def fail(msg: str) -> None:
    print(f"[FAIL] {msg}")


def run_gcloud(gcloud_cmd: str, *args: str) -> tuple[int, str]:
    result = subprocess.run(
        [gcloud_cmd, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return result.returncode, (result.stdout or result.stderr or "").strip()


def main() -> int:
    if not os.path.exists(CONFIG_PATH):
        fail(f"Missing config file: {CONFIG_PATH}")
        return 1

    with open(CONFIG_PATH, "r", encoding="utf-8-sig") as fh:
        cfg = json.load(fh)

    gcloud_root = str(cfg.get("gcloud_sdk_path", "")).strip()
    gcloud_cmd = os.path.join(gcloud_root, "bin", "gcloud.cmd") if gcloud_root else DEFAULT_GCLOUD
    project_id = str(cfg.get("notebooklm_project_id", "")).strip() or str(cfg.get("google_cloud_project", "")).strip()
    location = str(cfg.get("notebooklm_location", "global")).strip() or "global"

    failures = 0

    if os.path.exists(gcloud_cmd):
        ok(f"gcloud found at {gcloud_cmd}")
    else:
        fail(f"gcloud not found at {gcloud_cmd}")
        return 1

    code, output = run_gcloud(gcloud_cmd, "version")
    if code == 0:
        ok(output.splitlines()[0])
    else:
        fail(f"Unable to run gcloud version: {output}")
        failures += 1

    code, output = run_gcloud(gcloud_cmd, "auth", "list", "--format=json")
    active_account = ""
    if code == 0:
        try:
            accounts = json.loads(output or "[]")
            for account in accounts:
                if account.get("status") == "ACTIVE":
                    active_account = str(account.get("account", "")).strip()
                    break
        except Exception:
            pass

    if active_account:
        ok(f"Active gcloud account: {active_account}")
    else:
        fail("No active gcloud account found. Run scripts/setup_notebooklm_podcast.ps1.")
        failures += 1

    if project_id:
        ok(f"NotebookLM project id configured: {project_id}")
    else:
        fail("google_cloud_project / notebooklm_project_id is empty in config.json")
        failures += 1

    ok(f"NotebookLM location: {location}")

    code, output = run_gcloud(gcloud_cmd, "auth", "print-access-token")
    if code == 0 and output:
        ok("Access token is available")
    else:
        fail("No gcloud access token available. Complete gcloud auth login first.")
        failures += 1

    if project_id:
        code, output = run_gcloud(
            gcloud_cmd,
            "services",
            "list",
            "--enabled",
            "--project",
            project_id,
            "--filter=config.name:discoveryengine.googleapis.com",
            "--format=value(config.name)",
        )
        if code == 0 and "discoveryengine.googleapis.com" in output:
            ok("Discovery Engine API is enabled")
        else:
            fail("Discovery Engine API is not enabled on the configured project")
            failures += 1

    if failures:
        print("")
        print(f"NotebookLM preflight completed with {failures} blocking issue(s).")
        return 1

    print("")
    print("NotebookLM Podcast API preflight passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
