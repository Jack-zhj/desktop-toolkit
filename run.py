"""启动入口。

架构（为了把「常驻内存」压到 10 MB 以内）：
    ``桌面小工具_托盘.exe``  原生守护进程，2 MB 上下，只负责托盘图标与开机自启
    ``桌面小工具.exe``       界面进程，用户点「显示主窗口」时才拉起，关掉即退出

用法：
    python run.py                     开发调试（直接开界面 + 确保托盘在跑）
    python run.py --window            界面进程（由托盘守护拉起时用）
    python run.py --silent            只起托盘守护，不显示界面（开机自启用）
    桌面小工具.exe --selftest          构建全部页签后写 _selftest.txt 并退出
    桌面小工具.exe --cleanup-job ...   提权清理子进程（内部使用）

打包：python build.py            # onedir，推荐
      python build.py --onefile  # 单文件 exe
"""
from __future__ import annotations

import subprocess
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
    extra: list[str] = []

    messagebox.showerror = lambda t="", m="", *a, **k: errors.append(f"{t}: {m}")
    messagebox.showwarning = lambda t="", m="", *a, **k: errors.append(f"{t}: {m}")
    messagebox.showinfo = lambda *a, **k: None
    messagebox.askyesno = lambda *a, **k: False

    t0 = time.perf_counter()
    try:
        from desktool.services.autostart import stub_exe
        from desktool.ui import base
        from desktool.ui.app import TABS, App

        base.BaseTab.on_show = lambda self: None  # 不触发扫描
        app = App(hidden=True)
        app.root.update()
        t_window = (time.perf_counter() - t0) * 1000

        stub = stub_exe()
        if stub is None:
            extra.append("托盘守护: 缺失（常驻功能不可用）")
        else:
            extra.append(f"托盘守护: {stub.name} {stub.stat().st_size // 1024} KB")

        for key, title, _m, _c in TABS:
            app.goto(key)
            app.root.update()
            if key not in app._tabs:
                errors.append(f"页签未加载: {key}")
            else:
                report.append(f"{key} / {title} ok")
        app.quit_app()
    except Exception as exc:  # noqa: BLE001
        import traceback

        errors.append(f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}")

    total = (time.perf_counter() - t0) * 1000
    lines = [
        f"窗口就绪: {t_window:.0f} ms",
        f"含全部页签: {total:.0f} ms",
        f"页签: {len(report)}/{len(report) + len(errors)}",
        *extra,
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


def _launch_stub() -> int:
    """只起托盘守护（开机自启走这里，全程不显示窗口）。"""
    from desktool.log import get
    from desktool.services.autostart import stub_exe

    stub = stub_exe()
    if stub is None:
        get("main").error("缺少托盘守护程序（桌面小工具_托盘.exe），无法静默驻留")
        return 1
    try:
        subprocess.Popen([str(stub), "--silent"], cwd=str(stub.parent), close_fds=True)
    except OSError as exc:
        get("main").error("启动托盘守护失败：%s", exc)
        return 1
    return 0


def _ensure_stub() -> None:
    """界面启动时顺带确保托盘在跑：关掉窗口后还能从托盘再打开。"""
    from desktool.log import get
    from desktool.services import instance
    from desktool.services.autostart import stub_exe

    if instance.tray_running():
        return
    stub = stub_exe()
    if stub is None:
        get("main").warning("未找到托盘守护程序，界面关闭后将不再驻留")
        return
    try:
        subprocess.Popen([str(stub), "--silent"], cwd=str(stub.parent), close_fds=True)
    except OSError as exc:
        get("main").warning("启动托盘守护失败：%s", exc)


def _launch_window() -> int:
    from desktool.log import get
    from desktool.services import autostart, instance

    # 已经有界面在跑：只把那个窗口叫到前台，绝不开第二个
    if not instance.acquire_window():
        instance.request_show()
        return 0

    _ensure_stub()
    autostart.ensure_default()      # 首次运行默认加入开机启动（便携模式会跳过）

    from desktool.ui.app import App

    app: App | None = None
    try:
        app = App()
        app.run()
    except Exception as exc:  # noqa: BLE001
        import traceback

        get("main").error("启动失败\n%s", traceback.format_exc())
        if app is not None:
            try:
                app.quit_app()
            except Exception:  # noqa: BLE001
                pass
        try:
            from tkinter import messagebox

            messagebox.showerror("启动失败", f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001
            print(f"启动失败: {exc}", file=sys.stderr)
        return 1
    finally:
        instance.release()
    return 0


def main() -> int:
    setup()
    if "--cleanup-job" in sys.argv:
        return _cleanup_job(sys.argv)
    if "--selftest" in sys.argv:
        return _selftest()
    if "--silent" in sys.argv or "--tray" in sys.argv:
        return _launch_stub()
    return _launch_window()      # 默认与 --window 同一路径


if __name__ == "__main__":
    raise SystemExit(main())
