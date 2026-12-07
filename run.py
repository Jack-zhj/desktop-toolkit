"""启动入口：python run.py

开发调试：python run.py
自检（打包后验证界面能否起来）：桌面小工具.exe --selftest
提权清理（内部使用）：桌面小工具.exe --cleanup-job <job.json> --cleanup-result <result.json>
打包：python build.py            # onedir，推荐
      python build.py --onefile  # 单文件 exe
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from desktool.log import setup  # noqa: E402


def _selftest() -> int:
    """构建全部标签页后立刻退出，把结果写文件（noconsole 下没有 stdout）。"""
    from tkinter import messagebox

    report: list[str] = []
    errors: list[str] = []

    messagebox.showerror = lambda t="", m="", *a, **k: errors.append(f"{t}: {m}")
    messagebox.showwarning = lambda t="", m="", *a, **k: errors.append(f"{t}: {m}")
    messagebox.showinfo = lambda *a, **k: None
    messagebox.askyesno = lambda *a, **k: False

    t0 = time.perf_counter()
    try:
        from desktool.ui import base
        from desktool.ui.app import TABS, App

        base.BaseTab.on_show = lambda self: None  # 不触发扫描
        app = App()
        app.root.withdraw()
        app.root.update()
        t_window = (time.perf_counter() - t0) * 1000

        for key, title, _m, _c in TABS:
            app.goto(key)
            app.root.update()
            if key not in app._tabs:
                errors.append(f"页签未加载: {key}")
            else:
                report.append(f"{key} / {title} ok")
        app.runner.shutdown()
        app.root.destroy()
    except Exception as exc:  # noqa: BLE001
        import traceback

        errors.append(f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}")

    total = (time.perf_counter() - t0) * 1000
    lines = [
        f"窗口就绪: {t_window:.0f} ms",
        f"含全部页签: {total:.0f} ms",
        f"页签: {len(report)}/{len(report) + len(errors)}",
        *report,
    ]
    if errors:
        lines.append("错误:")
        lines += errors
    for target in (Path(sys.argv[0]).resolve().parent, Path(__file__).resolve().parent):
        try:
            (target / "_selftest.txt").write_text("\n".join(lines), "utf-8")
            break
        except OSError:
            continue
    return 1 if errors else 0


def _cleanup_job(argv: list[str]) -> int:
    """提权子进程入口：只做清理，不建界面（由 core/uninstaller.run_elevated 调起）。"""
    import json

    job = out = ""
    for i, item in enumerate(argv):
        if item == "--cleanup-job" and i + 1 < len(argv):
            job = argv[i + 1]
        elif item == "--cleanup-result" and i + 1 < len(argv):
            out = argv[i + 1]
    if not job or not out:
        return 2
    try:
        from desktool.core.uninstaller import apply_job

        data = json.loads(Path(job).read_text("utf-8"))
        result = apply_job(data)
        result["ok"] = all(d.get("ok") for d in result.get("dirs", [])) and all(
            r.get("ok") for r in result.get("regs", [])
        )
        Path(out).write_text(json.dumps(result, ensure_ascii=False), "utf-8")
        return 0
    except Exception as exc:  # noqa: BLE001
        try:
            Path(out).write_text(
                json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False),
                "utf-8",
            )
        except OSError:
            pass
        return 1


def main() -> int:
    setup()
    if "--cleanup-job" in sys.argv:
        return _cleanup_job(sys.argv)
    if "--selftest" in sys.argv:
        return _selftest()

    from desktool.ui.app import App

    try:
        App().run()
    except Exception as exc:  # noqa: BLE001
        import traceback

        from desktool.log import get

        get("main").error("启动失败\n%s", traceback.format_exc())
        try:
            from tkinter import messagebox

            messagebox.showerror("启动失败", f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001
            print(f"启动失败: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
