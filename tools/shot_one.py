"""在独立进程里只截一个页签 —— 避免同进程反复 update 累积副作用。

用法: python tools/shot_one.py <tab_key> <outfile> [w] [h]
"""
from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 测试隔离：不碰真实用户配置
import os, tempfile  # noqa: E402
os.environ.setdefault("DESKTOOL_DATA_DIR", tempfile.mkdtemp(prefix="desktool_test_"))
os.environ.setdefault("DESKTOOL_NO_TRAY", "1")   # 截图不需要托盘图标

from tkinter import messagebox  # noqa: E402

messagebox.askyesno = lambda *a, **k: False
messagebox.showerror = lambda *a, **k: None
messagebox.showinfo = lambda *a, **k: None
messagebox.showwarning = lambda *a, **k: None

from desktool.ui.app import App  # noqa: E402
from tools.grab_window import grab  # noqa: E402

user32 = ctypes.WinDLL("user32")
user32.GetWindowRect.argtypes = [ctypes.wintypes.HWND, ctypes.POINTER(ctypes.wintypes.RECT)]
user32.GetAncestor.argtypes = [ctypes.wintypes.HWND, ctypes.c_uint]
user32.GetAncestor.restype = ctypes.wintypes.HWND


def main() -> int:
    key = sys.argv[1]
    out = Path(sys.argv[2])
    w, h = (int(sys.argv[3]), int(sys.argv[4])) if len(sys.argv) > 4 else (1280, 820)

    app = App()
    app.root.geometry(f"{w}x{h}+40+20")
    app.root.update()
    app.root.lift()
    app.root.attributes("-topmost", True)

    def pump(sec: float) -> None:
        t0 = time.time()
        while time.time() - t0 < sec:
            app.root.update()
            time.sleep(0.03)

    pump(0.6)
    app.goto(key)
    pump(0.8)
    tab = app._tabs.get(key)
    if tab is None:
        print(f"skip {key}")
        return 2
    for act in ("_on_preview", "_on_scan", "_on_search", "_load", "_refresh"):
        fn = getattr(tab, act, None)
        if fn:
            try:
                fn()
            except Exception as exc:  # noqa: BLE001
                print(f"  action error {key} {act}: {exc}")
            break
    t0 = time.time()
    while time.time() - t0 < 20 and app.runner.busy:
        app.root.update()
        time.sleep(0.05)
    # 别让输入框抢焦点：否则中文输入法的候选框会一起被截进图里
    app.root.focus_set()
    pump(0.8)

    # 机器繁忙时（扫描整盘等）窗口可能被系统收进最小化，截图前先还原
    def restore() -> None:
        try:
            app.root.deiconify()
            app.root.state("normal")
            app.root.lift()
            app.root.attributes("-topmost", True)
            app.root.update()
        except Exception:  # noqa: BLE001
            pass

    restore()
    # 远程会话 / 窗口重映射时 GetWindowRect 可能瞬时不正确，重试几次
    img = None
    for attempt in range(8):
        hwnd = user32.GetAncestor(app.root.winfo_id(), 2)
        try:
            cand = grab(hwnd)
        except Exception as exc:  # noqa: BLE001
            print(f"  grab {attempt} 失败: {exc}")
            cand = None
        if cand is not None and cand.size[0] >= 800 and cand.size[1] >= 500:
            # 排除全黑/全白（PrintWindow 对某些状态会给出空白位图）
            sample = cand.resize((40, 30)).convert("RGB").getdata()
            if len(set(sample)) > 12:
                img = cand
                break
        restore()
        time.sleep(0.4)
    if img is None:
        # 兜底：按 Tk 自报坐标从屏幕上裁（先确保窗口在前）
        from PIL import ImageGrab as _Grab
        app.root.deiconify()
        app.root.lift()
        app.root.update()
        time.sleep(0.6)
        x, y = app.root.winfo_rootx(), app.root.winfo_rooty()
        w, hgt = app.root.winfo_width(), app.root.winfo_height()
        img = _Grab.grab(bbox=(x, y, x + w, y + hgt))
        print(f"  fallback ImageGrab {img.size}")
    out.parent.mkdir(parents=True, exist_ok=True)
    img.save(out)
    print(f"{key} saved {img.size}")

    app.quit_app()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
