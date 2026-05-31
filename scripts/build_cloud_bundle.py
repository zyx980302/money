import json
import os
import shutil
import zipfile
from datetime import datetime
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
OUTPUT_DIR = ROOT_DIR / "output" / "cloud_bundle"

PROJECT_INCLUDE_DIRS = [
    "src",
    "scripts",
    "docs",
    "assets",
    "fonts",
]

PROJECT_INCLUDE_FILES = [
    "requirements.txt",
    "config.example.json",
    "config.json",
    "README.md",
    "AGENTS.md",
]

OUTPUT_INCLUDE_FILES = [
    "output/marketing/20260324_jackfinance_english_content.json",
    "output/marketing/20260324_jackfinance_hot_articles_batch.json",
    "output/marketing/20260324_jackfinance_series_map.md",
    "output/marketing/pdf_keyword_hits.txt",
    "output/marketing/pdf_samples.txt",
]

PRIVATE_INCLUDE_FILES = [
    ".mp/twitter.json",
]


def safe_add_file(zip_file: zipfile.ZipFile, path: Path, arcname: str) -> None:
    if path.exists() and path.is_file():
        zip_file.write(path, arcname)


def safe_add_tree(zip_file: zipfile.ZipFile, directory: Path, prefix: str) -> None:
    if not directory.exists():
        return
    for path in directory.rglob("*"):
        if path.is_dir():
            continue
        if "__pycache__" in path.parts:
            continue
        if path.suffix.lower() in {".mp4", ".log", ".pid", ".pyc"}:
            continue
        arcname = str(Path(prefix) / path.relative_to(directory))
        zip_file.write(path, arcname)


def build_project_bundle(bundle_path: Path) -> None:
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        for relative_dir in PROJECT_INCLUDE_DIRS:
            safe_add_tree(zip_file, ROOT_DIR / relative_dir, relative_dir)

        for relative_file in PROJECT_INCLUDE_FILES:
            safe_add_file(zip_file, ROOT_DIR / relative_file, relative_file)

        for relative_file in OUTPUT_INCLUDE_FILES:
            safe_add_file(zip_file, ROOT_DIR / relative_file, relative_file)

        for relative_file in PRIVATE_INCLUDE_FILES:
            safe_add_file(zip_file, ROOT_DIR / relative_file, relative_file)


def build_firefox_profile_bundle(profile_path: Path, bundle_path: Path) -> None:
    with zipfile.ZipFile(bundle_path, "w", compression=zipfile.ZIP_DEFLATED) as zip_file:
        for path in profile_path.rglob("*"):
            if path.is_dir():
                continue
            if path.name in {"parent.lock", "lock"}:
                continue
            arcname = str(path.relative_to(profile_path))
            zip_file.write(path, arcname)


def write_manifest(manifest_path: Path, firefox_profile_path: Path, project_zip: Path, profile_zip: Path) -> None:
    content = f"""# Cloud Bundle Manifest

Created: {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

## Files

- Project bundle: {project_zip.name}
- Firefox profile bundle: {profile_zip.name}

## Notes

- This project is currently designed to run on a Windows cloud host because long-form X article publishing depends on Firefox browser automation.
- After extraction on the cloud host, update `config.json` so `firefox_profile` points to the extracted cloud profile path.
- Install Firefox on the cloud host before running the scheduler.
- The local Firefox profile bundled here came from:
  - {firefox_profile_path}
"""
    manifest_path.write_text(content, encoding="utf-8")


def main() -> None:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    config_path = ROOT_DIR / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))
    firefox_profile_path = Path(config["firefox_profile"])
    if not firefox_profile_path.exists():
        raise FileNotFoundError(f"Firefox profile does not exist: {firefox_profile_path}")

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    project_zip = OUTPUT_DIR / f"jackfinance_cloud_project_{timestamp}.zip"
    profile_zip = OUTPUT_DIR / f"jackfinance_firefox_profile_{timestamp}.zip"
    manifest_path = OUTPUT_DIR / f"jackfinance_cloud_manifest_{timestamp}.md"

    build_project_bundle(project_zip)
    build_firefox_profile_bundle(firefox_profile_path, profile_zip)
    write_manifest(manifest_path, firefox_profile_path, project_zip, profile_zip)

    print(project_zip)
    print(profile_zip)
    print(manifest_path)


if __name__ == "__main__":
    main()
