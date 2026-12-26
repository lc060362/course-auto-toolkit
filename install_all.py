"""Install the toolkit into a repository-local environment."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def run(*args):
    subprocess.run([str(arg) for arg in args], cwd=ROOT, check=True)


def create_templates():
    for source, target in [
        ("config.example.json", "config.json"),
        ("ucloud_ai/config.example.json", "ucloud_ai/config.json"),
        ("vendor/AutoUnipus/account.example.json", "vendor/AutoUnipus/account.json"),
    ]:
        destination = ROOT / target
        if not destination.exists():
            shutil.copyfile(ROOT / source, destination)
            print("Created", target)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not (3, 10) <= sys.version_info[:2] < (3, 14):
        print("Please use Python 3.10–3.13, preferably 3.12 (64-bit).")
        return 2
    required = ["requirements.txt", "ucloud_ai/requirements.txt",
                "tools/uai.exe", "tools/UAI-LICENSE", "vendor/AutoUnipus/LICENSE"]
    if any(not (ROOT / name).is_file() for name in required):
        print("Incomplete checkout. Download the complete repository.")
        return 2
    if args.check:
        print("Installation files are present.")
        return 0
    try:
        if not PYTHON.exists():
            run(sys.executable, "-m", "venv", VENV)
        run(PYTHON, "-m", "pip", "install", "--disable-pip-version-check",
            "-r", "requirements.txt", "-r", "ucloud_ai/requirements.txt",
            "-r", "vendor/AutoUnipus/requirements.txt", "pytest>=8")
        # Playwright manages its own Chromium download and driver.
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(VENV / "browsers")
        run(PYTHON, "-m", "playwright", "install", "chromium")
        run(PYTHON, "bootstrap_browser.py")
        create_templates()
    except (OSError, subprocess.CalledProcessError) as exc:
        print("Installation failed. Check Python, network access and available disk space.")
        return 1
    print("Installed. Run 启动工具.bat and fill in your own settings.")
    print("The AI edition requires Edge or Chrome and FFmpeg for audio features.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())