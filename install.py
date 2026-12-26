"""UnipusUnified Windows 一键安装脚本：创建 .venv、安装依赖、准备配置模板。"""

from __future__ import annotations

import argparse
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def _run(cmd):
    print("> " + " ".join(str(x) for x in cmd))
    return subprocess.run(cmd).returncode


def _find_edge():
    candidates = [
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    return next((p for p in candidates if p.is_file()), None)


def main(argv=None):
    parser = argparse.ArgumentParser(description="UnipusUnified 安装程序")
    parser.add_argument("--check", action="store_true", help="只检查环境和文件，不实际安装")
    args = parser.parse_args(argv)
    print("UnipusUnified 安装程序")
    print(f"Python: {platform.python_version()} ({sys.executable})")
    if sys.version_info < (3, 10):
        print("Python 版本过低：需要 Python 3.10 或更高版本（推荐 3.12 64 位）。")
        return 2
    for name in ("requirements.txt", "config.example.json", "UnipusUnified.bat"):
        if not (ROOT / name).exists():
            print(f"安装包不完整，缺少 {name}。请重新解压整个 ZIP。")
            return 2
    if args.check:
        print("检查通过：Python 版本与安装文件齐全。")
        return 0

    venv_dir = ROOT / ".venv"
    venv_python = venv_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not venv_python.exists():
        print("正在创建独立虚拟环境 .venv ...")
        rc = _run([sys.executable, "-m", "venv", str(venv_dir)])
        if rc != 0:
            print("创建 .venv 失败：请确认 Python 安装包含 venv 模块，且目录可写。")
            return rc or 1
    if not venv_python.exists():
        print(f"找不到虚拟环境解释器：{venv_python}")
        return 2

    print("正在安装运行依赖（requests、playwright）...")
    print("如失败，请检查网络；本机若需代理，请为 pip 设置 HTTPS_PROXY 后重试。")
    rc = _run([str(venv_python), "-m", "pip", "install", "--disable-pip-version-check", "-r", str(ROOT / "requirements.txt")])
    if rc != 0:
        print("依赖安装失败。已创建 .venv；修复网络后重新运行 安装.bat 即可。")
        return rc or 1
    rc = _run([str(venv_python), "-c", "import requests, playwright; print('依赖导入成功')"])
    if rc != 0:
        print("依赖安装后仍无法导入，请检查 .venv 是否完整。")
        return rc or 1

    cfg = ROOT / "config.json"
    if not cfg.exists():
        shutil.copyfile(ROOT / "config.example.json", cfg)
        print("已创建 config.json（配置模板）。")
    else:
        print("检测到已有 config.json，保持不动。")

    edge = _find_edge()
    if edge:
        print(f"已找到 Microsoft Edge：{edge}")
    else:
        print("提示：未找到 Microsoft Edge。请安装 Edge，或运行 .venv\\Scripts\\python.exe -m playwright install msedge")

    print("\n安装完成。下一步：")
    print("1) 双击 打开配置.bat，填写 U 校园账号密码与 DeepSeek API Key。")
    print("2) 双击 UnipusUnified.bat 打开旧版工作台（或 UnipusUnified.bat ai 启动 AI 版）。")
    print("3) 第一次使用请先 login/自动登录，再 scan 课程目录。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
