"""逐页截图（每页独立进程，避免同进程反复 update 的累积副作用）。"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
OUT = HERE / "docs"
OUT.mkdir(exist_ok=True)

TABS = ["organize", "cleanup", "sizes", "search", "downloads", "installs", "ports", "net", "crypto"]
W, H = (sys.argv[1], sys.argv[2]) if len(sys.argv) > 2 else ("1280", "820")

for key in TABS:
    r = subprocess.run(
        [sys.executable, str(HERE / "tools" / "shot_one.py"), key, str(OUT / f"tab_{key}.png"), W, H],
        capture_output=True, text=True, timeout=180,
    )
    lines = (r.stdout or "").strip().splitlines()
    print(lines[-1] if lines else f"{key} 无输出", "| rc=", r.returncode)
    if r.returncode != 0 and r.stderr:
        print("   ", r.stderr.strip().splitlines()[-1][:150])
