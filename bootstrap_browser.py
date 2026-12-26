"""Prepare and verify repository-local browser and audio tools."""
from pathlib import Path
import os
import shutil

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(VENV / "browsers")
os.environ["SE_CACHE_PATH"] = str(VENV / "selenium")

import imageio_ffmpeg
from playwright.sync_api import sync_playwright
from selenium import webdriver

tools = VENV / "binutils"
tools.mkdir(exist_ok=True)
ffmpeg = tools / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
if not ffmpeg.exists():
    shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), ffmpeg)
os.environ["PATH"] = str(tools) + os.pathsep + os.environ["PATH"]
with sync_playwright() as pw:
    chromium = pw.chromium.executable_path
    browser = pw.chromium.launch(headless=True)
    browser.close()
options = webdriver.ChromeOptions()
options.binary_location = chromium
options.add_argument("--headless=new")
driver = webdriver.Chrome(options=options)
driver.quit()
print("Chromium, Selenium driver and FFmpeg are ready.")