"""Run a user-provided uai executable without storing credentials in the repo."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run U 校园 AI edition study commands")
    parser.add_argument("--executable", type=Path, default=Path(__file__).resolve().parent.parent / "tools" / "uai.exe", help="path to uai executable")
    parser.add_argument("--instance", help="course instance identifier for study")
    parser.add_argument("--class-id", help="class identifier for study")
    parser.add_argument("--hours", type=float, default=0.0, help="study duration in hours, or until midnight when zero")
    parser.add_argument("--dwell-min", type=float, default=1.0)
    parser.add_argument("--login-only", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    executable = args.executable.expanduser()
    if not executable.is_file():
        print("uai executable was not found at the supplied path", file=sys.stderr)
        return 2
    if not (os.environ.get("UAI_USER") and os.environ.get("UAI_PASS")):
        print("Set UAI_USER and UAI_PASS in the environment before running this command", file=sys.stderr)
        return 2
    if args.dwell_min <= 0 or args.hours < 0:
        print("--dwell-min must be positive and --hours cannot be negative", file=sys.stderr)
        return 2

    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    command = [str(executable), "login"] if args.login_only else None
    if command is None:
        if not args.instance or not args.class_id:
            print("--instance and --class-id are required unless --login-only is used", file=sys.stderr)
            return 2
        hours = args.hours
        if hours == 0:
            from datetime import datetime, timedelta

            now = datetime.now()
            midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
            hours = max(0.01, (midnight - now).total_seconds() / 3600)
        command = [
            str(executable), "study", args.instance, "--class", args.class_id,
            "--hours", f"{hours:.3f}", "--dwell-min", str(args.dwell_min),
        ]
    try:
        return subprocess.run(command, env=env, check=False).returncode
    except OSError as exc:
        print(f"Unable to start uai ({type(exc).__name__})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
