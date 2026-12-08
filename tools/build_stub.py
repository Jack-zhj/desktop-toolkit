"""编译托盘守护程序（assets/tray_stub.exe）。

为什么要单独编译：CPython 空进程私有内存就有 13 MB，
「右下角常驻不超过 10 MB」只能用原生程序实现，界面仍走 Python。

编译需要 zig（任选一种）：
    pip install ziglang         # 之后本脚本会自动找到
    set ZIG=D:\\path\\zig.exe    # 或用环境变量指定
没有 zig 也能用：仓库里已带编译好的 assets/tray_stub.exe。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "tools" / "tray_stub.c"
OUT = ROOT / "assets" / "tray_stub.exe"


def find_zig() -> str | None:
    env = os.environ.get("ZIG")
    if env and Path(env).is_file():
        return env
    which = shutil.which("zig")
    if which:
        return which
    try:
        import ziglang  # type: ignore[import-not-found]

        candidate = Path(ziglang.__file__).parent / "zig.exe"
        if candidate.is_file():
            return str(candidate)
    except Exception:  # noqa: BLE001
        pass
    return None


def main() -> int:
    zig = find_zig()
    if not zig:
        if OUT.is_file():
            print(f"未找到 zig，沿用已有 {OUT.name}（{OUT.stat().st_size // 1024} KB）")
            print("装 ziglang 后可重编：pip install ziglang && python tools/build_stub.py")
            return 0
        print("未找到 zig，且 assets/tray_stub.exe 不存在：pip install ziglang")
        return 1

    args = [
        zig, "cc",
        "-target", "x86_64-windows-gnu",
        "-O2", "-s",
        "-Wl,--subsystem,windows",
        "-o", str(OUT),
        str(SRC),
        "-lkernel32", "-luser32", "-lshell32", "-ladvapi32",
    ]
    result = subprocess.run(args)
    if result.returncode != 0:
        print("编译失败")
        return result.returncode
    print(f"托盘守护：{OUT}  {OUT.stat().st_size // 1024} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main())
