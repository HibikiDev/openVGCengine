













from __future__ import annotations

import json
import os
import statistics
import subprocess
import sys
import tempfile

RESTART_CODE = 75
CHILD_ENV = "VGC_TRAIN_CHILD"
FILE_ENV = "VGC_RESTART_FILE"
FLAGS = ("--restart-after-read", "--slow-restart", "--restart-at-update")


class SlowGuard:





    def __init__(self, factor: float, warm: int = 5, base_n: int = 30, window: int = 8, min_updates: int = 60):
        self.factor, self.warm, self.base_n, self.window, self.min_updates = factor, warm, base_n, window, min_updates
        self.seen: list[float] = []
        self.base: float | None = None

    def add(self, update_s: float) -> bool:
        if self.factor <= 0:
            return False
        self.seen.append(float(update_s))
        n = len(self.seen)
        if self.base is None and n >= self.warm + self.base_n:
            self.base = statistics.median(self.seen[self.warm:self.warm + self.base_n])
        if self.base is None or n < self.min_updates:
            return False
        return statistics.median(self.seen[-self.window:]) > self.factor * self.base


def wanted(argv: list[str]) -> bool:

    for flag in FLAGS:
        if flag in argv:
            i = argv.index(flag)
            if i + 1 < len(argv) and argv[i + 1] not in ("0", "0.0"):
                return True
    return False


def with_minutes(argv: list[str], minutes: float) -> list[str]:

    out = list(argv)
    value = f"{minutes:.2f}"
    if "--minutes" in out:
        out[out.index("--minutes") + 1] = value
    else:
        out += ["--minutes", value]
    return out


def ask(minutes_left: float, reason: str) -> None:

    path = os.environ.get(FILE_ENV)
    if path:
        with open(path, "w", encoding="utf8") as f:
            json.dump({"minutes_left": minutes_left, "reason": reason}, f)


def supervise(script: str, argv: list[str], call=subprocess.call, limit: int = 1000) -> int:

    marker = os.path.join(tempfile.gettempdir(), f"vgc_restart_{os.getpid()}.json")
    env = dict(os.environ, **{CHILD_ENV: "1", FILE_ENV: marker})
    code = 0
    for n in range(limit):
        if os.path.exists(marker):
            os.remove(marker)
        code = call([sys.executable, "-u", script, *argv], env=env)
        if code != RESTART_CODE:
            return code
        try:
            with open(marker, encoding="utf8") as f:
                left = json.load(f)
        except (OSError, ValueError):
            print("restart guard: the child asked for a restart without saying how long is left - the job ends here", flush=True)
            return 0
        if left["minutes_left"] < 1:
            return 0
        print(f"restart guard: restart {n + 1} ({left['reason']}); {left['minutes_left']:.0f} minutes left", flush=True)
        argv = with_minutes(argv, left["minutes_left"])
        if "--resume" not in argv:
            argv = argv + ["--resume"]
    return code
