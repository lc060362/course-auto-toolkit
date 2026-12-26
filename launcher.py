"""Interactive entry point. Configuration stays on the local machine."""
from pathlib import Path
import os
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def main():
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".venv" / "browsers"))
    os.environ.setdefault("SE_CACHE_PATH", str(ROOT / ".venv" / "selenium"))
    os.environ["PATH"] = str(ROOT / ".venv" / "binutils") + os.pathsep + os.environ["PATH"]
    commands = {
        "1": (["-m", "unipus_old", "workbench"], ROOT),
        "2": (["UnipusAI_Helper.py"], ROOT / "ucloud_ai"),
        "3": (["AutoUnipus.py"], ROOT / "vendor" / "AutoUnipus"),
    }
    while True:
        print("\n1 旧版 U 校园工作台\n2 U 校园 AI 工作台\n3 AutoUnipus\n"
              "4 打开学习通脚本目录\n5 UAI 命令行帮助\n0 退出")
        try:
            choice = input("请选择：").strip()
        except (EOFError, KeyboardInterrupt):
            return 0
        if choice == "0":
            return 0
        if choice == "4":
            print(ROOT / "learningtong")
        elif choice == "5":
            if os.name == "nt":
                subprocess.run([str(ROOT / "tools" / "uai.exe"), "--help"], cwd=ROOT)
            else:
                print("Bundled uai.exe requires Windows x86-64.")
        elif choice in commands:
            args, cwd = commands[choice]
            subprocess.run([sys.executable, *args], cwd=cwd)
        else:
            print("无效选项。")


if __name__ == "__main__":
    raise SystemExit(main())