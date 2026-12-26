"""Monitor one or more U 校园 AI course durations and stop at a target."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

DURATION_RE = re.compile(r"(?<!\d)(\d{1,3}):(\d{2}):(\d{2})(?!\d)")


def parse_duration(text: str, label: str | None = None) -> int | None:
    """Read a duration from a report, optionally requiring a nearby course label."""
    lines = text.splitlines()
    candidates: list[str] = []
    if label:
        label_lines = [i for i, line in enumerate(lines) if label.casefold() in line.casefold()]
        for index in label_lines:
            candidates.extend(lines[index: min(len(lines), index + 2)])
    else:
        candidates = [line for line in lines if "时长" in line or "duration" in line.casefold()]
    for line in candidates:
        match = DURATION_RE.search(line)
        if match:
            hours, minutes, seconds = map(int, match.groups())
            if minutes < 60 and seconds < 60:
                return hours * 3600 + minutes * 60 + seconds
    return None


def parse_score(text: str) -> float | None:
    match = re.search(r"综合成绩[^\n]*?当前\s*(\d+(?:\.\d+)?)\s*分", text)
    return float(match.group(1)) if match else None


@dataclass(frozen=True)
class Stage:
    instance: str
    class_id: str
    label: str


def _stage(value: str) -> Stage:
    parts = value.split("|", 2)
    if len(parts) != 3 or not all(part.strip() for part in parts):
        raise argparse.ArgumentTypeError("stage must be INSTANCE|CLASS_ID|COURSE_LABEL")
    return Stage(*(part.strip() for part in parts))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Monitor duration and stop/restart the uai process safely")
    parser.add_argument("--executable", type=Path, default=Path(__file__).resolve().parent.parent / "tools" / "uai.exe")
    parser.add_argument("--grade-id", required=True, help="identifier required by `uai grade`")
    parser.add_argument("--stage", action="append", type=_stage, required=True,
                        help="INSTANCE|CLASS_ID|COURSE_LABEL; repeat for a chain")
    parser.add_argument("--target-hours", type=float, default=5.0)
    parser.add_argument("--target-score", type=float, help="optional score threshold to verify after the last duration stage")
    parser.add_argument("--poll-seconds", type=float, default=60.0)
    parser.add_argument("--restart-on-exit", action="store_true")
    return parser


def _read_report(executable: Path, grade_id: str, env: dict[str, str]) -> str:
    result = subprocess.run([str(executable), "grade", grade_id], env=env, capture_output=True,
                            text=True, encoding="utf-8", errors="replace", timeout=60, check=False)
    if result.returncode:
        raise RuntimeError("grade command failed")
    return result.stdout + "\n" + result.stderr


def _launch(executable: Path, stage: Stage, seconds_left: int, env: dict[str, str]) -> subprocess.Popen:
    hours = max(0.01, seconds_left / 3600 + 0.02)
    command = [str(executable), "study", stage.instance, "--class", stage.class_id,
               "--hours", f"{hours:.3f}", "--dwell-min", "1"]
    return subprocess.Popen(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _stop(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    executable = args.executable.expanduser()
    if not executable.is_file():
        print("uai executable was not found at the supplied path", file=sys.stderr)
        return 2
    if not (os.environ.get("UAI_USER") and os.environ.get("UAI_PASS")):
        print("Set UAI_USER and UAI_PASS in the environment before running this command", file=sys.stderr)
        return 2
    if args.target_hours <= 0 or args.poll_seconds <= 0:
        print("target and poll interval must be positive", file=sys.stderr)
        return 2

    target = round(args.target_hours * 3600)
    if args.target_score is not None and not 0 <= args.target_score <= 100:
        print("--target-score must be between 0 and 100", file=sys.stderr)
        return 2
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    process: subprocess.Popen | None = None
    try:
        for index, stage in enumerate(args.stage):
            while True:
                try:
                    report = _read_report(executable, args.grade_id, env)
                except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
                    print(f"Unable to read grade report ({type(exc).__name__})", file=sys.stderr)
                    time.sleep(args.poll_seconds)
                    continue
                duration = parse_duration(report, stage.label)
                if duration is None and len(args.stage) == 1:
                    duration = parse_duration(report)
                if duration is None:
                    print("Could not find the requested course duration in the grade report", file=sys.stderr)
                    time.sleep(args.poll_seconds)
                    continue
                if duration >= target:
                    if index == len(args.stage) - 1 and args.target_score is not None:
                        score = parse_score(report)
                        if score is None or score < args.target_score:
                            print("Duration target reached; waiting for the score report to refresh")
                            _stop(process)
                            process = None
                            time.sleep(args.poll_seconds)
                            continue
                    print(f"Stage {index + 1} reached target ({duration // 3600:02d}:{duration % 3600 // 60:02d}:{duration % 60:02d})")
                    _stop(process)
                    process = None
                    break
                if process is None or process.poll() is not None:
                    if process is not None and not args.restart_on_exit:
                        print("uai study process exited before the target was reached", file=sys.stderr)
                        return 1
                    _stop(process)
                    process = _launch(executable, stage, target - duration, env)
                    print(f"Monitoring stage {index + 1}; remaining seconds: {target - duration}")
                time.sleep(args.poll_seconds)
        return 0
    except KeyboardInterrupt:
        print("Stopping the study process started by this watcher")
        return 130
    finally:
        _stop(process)


if __name__ == "__main__":
    raise SystemExit(main())
