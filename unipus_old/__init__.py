"""旧版 U 校园 CLI。"""

# Use the repository-local Playwright browser installed by install_all.py.
import os as _os
from pathlib import Path as _Path
_browser_dir = _Path(__file__).resolve().parent.parent / ".venv" / "browsers"
if _browser_dir.is_dir():
    _os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(_browser_dir))