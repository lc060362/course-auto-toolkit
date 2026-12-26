"""Discovery and launch helpers for the optional AI desktop edition."""
import json
import subprocess
from pathlib import Path

DEFAULT_AI_ROOT = Path(__file__).resolve().parent.parent / "ucloud_ai"

def resolve_ai_command(config_path, root=DEFAULT_AI_ROOT):
    cfg = {}
    try:
        cfg = json.loads(Path(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    project = Path(cfg.get("ai_helper_path") or root)
    shared = DEFAULT_AI_ROOT.parent / ".venv" / ("Scripts/python.exe" if __import__("os").name == "nt" else "bin/python")
    local = project / ".venv/Scripts/python.exe"
    candidates = [local if local.is_file() else shared, project / "UnipusAI_Helper.py"]
    python, script = candidates
    if not python.is_file():
        raise FileNotFoundError(f"找不到 AI 版 Python 环境：{python}；请设置 config.json 的 ai_helper_path")
    if not script.is_file():
        raise FileNotFoundError(f"找不到 AI 版入口脚本：{script}")
    return [str(python), str(script)]

def launch_ai_helper(config_path):
    try:
        command = resolve_ai_command(config_path)
    except FileNotFoundError as exc:
        print(str(exc))
        return 2
    subprocess.Popen(command, cwd=str(Path(command[1]).parent))
    return 0
