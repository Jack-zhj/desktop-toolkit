"""桌面整理端到端测试：驱动真实界面 + 线程调度 + 撤销。"""
from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import os, tempfile  # noqa: E402
os.environ.setdefault("DESKTOOL_DATA_DIR", tempfile.mkdtemp(prefix="desktool_test_"))


def pump(app, cond, timeout: float = 20.0) -> bool:
    t0 = time.time()
    while time.time() - t0 < timeout:
        app.root.update()
        if cond():
            return True
        time.sleep(0.02)
    return False


def main() -> int:
    from tkinter import messagebox

    messagebox.askyesno = lambda *a, **k: True
    errors: list[str] = []
    messagebox.showerror = lambda t="", m="", *a, **k: errors.append(f"{t}: {m}")
    messagebox.showwarning = lambda t="", m="", *a, **k: errors.append(f"{t}: {m}")
    messagebox.showinfo = lambda *a, **k: None

    from desktool.ui.app import App

    app = App()
    app.root.withdraw()
    try:
        app.goto("organize")
        app.root.update()
        tab = app._tabs["organize"]

        with tempfile.TemporaryDirectory() as td:
            desk = Path(td)
            (desk / "截图.png").write_bytes(b"a" * 1000)
            (desk / "报价单.xlsx").write_bytes(b"b" * 2000)
            (desk / "安装包.exe").write_bytes(b"c" * 3000)
            (desk / "备忘录.txt").write_bytes(b"d" * 400)
            (desk / "微信.lnk").write_bytes(b"\0" * 20)
            (desk / "项目资料").mkdir()

            tab.root_row.set(str(desk))
            app.root.update()

            assert Path(tab.target_row.get()) == desk / "桌面整理", tab.target_row.get()

            tab._on_preview()
            assert pump(app, lambda: len(tab.table.rows) > 0), "预览未返回"
            rows = tab.table.all_rows()
            names = {r.values["name"]: r for r in rows}
            assert names["截图.png"].data.category == "图片"
            assert names["微信.lnk"].checked is False, "快捷方式不应被勾选"
            assert names["项目资料"].checked is False
            print(f"  预览：{len(rows)} 行，勾选 {len(tab.table.checked())} 项")

            tab._on_run()
            assert pump(app, lambda: "已整理" in tab.summary.cget("text") and not app.runner.busy), (
                "整理未完成"
            )
            assert (desk / "桌面整理" / "表格" / "报价单.xlsx").exists()
            assert (desk / "桌面整理" / "安装程序" / "安装包.exe").exists()
            assert (desk / "桌面整理" / "文档" / "备忘录.txt").exists()
            assert (desk / "微信.lnk").exists(), "快捷方式必须留在桌面"
            assert (desk / "项目资料").is_dir(), "文件夹必须保留"
            print("  整理：4 个文件已归类，快捷方式/文件夹保留")

            tab._on_undo()
            assert pump(app, lambda: not app.runner.busy and (desk / "截图.png").exists()), (
                "撤销未完成: " + app.status_var.get()
            )
            assert not (desk / "桌面整理" / "图片" / "截图.png").exists()
            print("  撤销：文件已原路返回")

        if errors:
            print("\nUI 报错：")
            for e in errors:
                print(" -", e)
            return 1
    finally:
        app.runner.shutdown()
        try:
            app.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    print("\n桌面整理端到端通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
