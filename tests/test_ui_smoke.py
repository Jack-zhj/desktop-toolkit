"""界面冒烟测试：真正构建全部标签页，捕获 Tk 层异常。

不触发任何扫描/删除（on_show 被打桩），只验证控件树能建起来。
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import os, tempfile  # noqa: E402
os.environ.setdefault("DESKTOOL_DATA_DIR", tempfile.mkdtemp(prefix="desktool_test_"))

ERRORS: list[str] = []


def main() -> int:
    from tkinter import messagebox

    def fake(kind):
        def _inner(title="", msg="", *a, **k):
            ERRORS.append(f"[{kind}] {title}: {msg}")
            return False

        return _inner

    messagebox.showerror = fake("error")
    messagebox.showwarning = fake("warn")
    messagebox.showinfo = fake("info")
    messagebox.askyesno = fake("ask")

    from desktool.ui import base

    base.BaseTab.on_show = lambda self: None  # 避免自动扫描

    from desktool.ui.app import TABS, App

    app = App()
    app.root.withdraw()
    try:
        for key, title, _mod, _cls in TABS:
            app.goto(key)
            app.root.update_idletasks()
            app.root.update()
            tab = app._tabs.get(key)
            if tab is None:
                ERRORS.append(f"标签页未加载: {key}")
                continue
            kids = len(tab.winfo_children())
            print(f"  {key:10s} {title:8s} 控件组={kids:2d}  OK")
        # 走真实退出路径（含停托盘、保存配置）
        app.quit_app()
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        return 2
    finally:
        try:
            app.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    if ERRORS:
        print("\n发现问题:")
        for e in ERRORS:
            print(" -", e)
        return 1
    print("\n全部标签页构建通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
