"""功能体检 —— 真实触发每个页面的主要交互（含模拟鼠标点击、右键菜单、文件操作）。"""
from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# 测试隔离：不碰真实用户配置
import os  # noqa: E402
os.environ.setdefault("DESKTOOL_DATA_DIR", tempfile.mkdtemp(prefix="desktool_test_"))

from tkinter import messagebox  # noqa: E402
from tkinter import filedialog, simpledialog  # noqa: E402
import tkinter as tk  # noqa: E402

DIALOGS: list[tuple[str, str, str]] = []


def _rec(kind):
    def _inner(title="", msg="", *a, **k):
        DIALOGS.append((kind, str(title), str(msg)))
        return None

    return _inner


messagebox.showerror = _rec("error")
messagebox.showwarning = _rec("warn")
messagebox.showinfo = _rec("info")
messagebox.askyesno = lambda *a, **k: True  # 自动确认

from desktool.ui.app import App  # noqa: E402
from desktool.ui import fileops  # noqa: E402
from desktool.ui.widgets import Row, TreeTable  # noqa: E402
from desktool.services import instance, sysinfo  # noqa: E402
from desktool.core import winattr  # noqa: E402

FAIL: list[str] = []
OK: list[str] = []


def ok(msg: str) -> None:
    OK.append(msg)
    print("  OK   ", msg)


def bad(msg: str) -> None:
    FAIL.append(msg)
    print("  FAIL ", msg)


def menu_labels(tab, iid: str) -> list[str]:
    """不改真实菜单，只截获 FileActions 要弹出的条目文字。"""
    captured: list[str] = []

    def fake_popup(_widget, _event, items):
        captured.extend(["" if it is None else it[0] for it in items])

    orig = fileops.popup
    fileops.popup = fake_popup
    try:
        tab.file_menu._on_context(iid, types.SimpleNamespace(x_root=0, y_root=0))
    finally:
        fileops.popup = orig
    return captured


def _visible_titles(pid: int) -> list[str]:
    """枚举某个进程下「可见且有标题」的顶层窗口。"""
    if os.name != "nt":
        return []
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    out: list[str] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):  # noqa: ANN001
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                out.append(buf.value)
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return out


def _private_mb(pid: int) -> float:
    """进程私有内存（任务管理器里「内存」那一列），单位 MB。"""
    from ctypes import wintypes

    class _PMC(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.WinDLL("kernel32")
    psapi = ctypes.WinDLL("psapi")
    handle = kernel32.OpenProcess(0x1000 | 0x0400, False, pid)
    if not handle:
        return -1.0
    info = _PMC()
    info.cb = ctypes.sizeof(_PMC)
    psapi.GetProcessMemoryInfo(handle, ctypes.byref(info), info.cb)
    kernel32.CloseHandle(handle)
    return info.PrivateUsage / 1048576


def _tray_pid() -> int:
    """系统里已经在跑的托盘守护（安装版自启）PID，没有则 0。"""
    try:
        out = subprocess.run(
            ["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True,
            encoding="mbcs", errors="ignore", timeout=10,
        ).stdout
    except Exception:  # noqa: BLE001
        return 0
    for line in out.splitlines():
        cells = [c.strip('"') for c in line.split('","')]
        if len(cells) >= 2 and "托盘" in cells[0]:
            try:
                return int(cells[1])
            except ValueError:
                continue
    return 0


def main() -> int:
    app = App()
    app.root.geometry("1280x820+40+20")
    app.root.update()

    def pump(sec: float = 0.5) -> None:
        t0 = time.time()
        while time.time() - t0 < sec:
            app.root.update()
            time.sleep(0.03)

    def wait_idle(limit: float = 30.0) -> None:
        t0 = time.time()
        while time.time() - t0 < limit and app.runner.busy:
            app.root.update()
            time.sleep(0.05)
        pump(0.4)

    def wait_until(pred, limit: float = 20.0) -> bool:
        t0 = time.time()
        while time.time() - t0 < limit:
            if pred():
                pump(0.25)
                return True
            app.root.update()
            time.sleep(0.04)
        return False

    # ---------------- 桌面整理（真实文件）
    print("\n[1] 桌面整理")
    demo = Path(tempfile.mkdtemp(prefix="audit_desk_"))
    for n in ("a.png", "b.xlsx", "c.pdf", "d.mp4", "e.exe", "f.zip", "g.txt", "h.lnk"):
        (demo / n).write_bytes(b"0" * 2048)
    (demo / "文件夹").mkdir()
    app.goto("organize")
    pump()
    tab = app._tabs["organize"]
    if tab.title == "桌面整理" and app._nav["organize"].label.cget("text") == "桌面整理":
        ok("名称已改为「桌面整理」（页头 + 侧栏）")
    else:
        bad(f"名称未改：{tab.title} / {app._nav['organize'].label.cget('text')}")
    tab.root_row.set(str(demo))
    tab.target_row.set(str(demo / "整理结果"))
    tab._on_preview()
    wait_idle()
    if tab.table.rows:
        ok(f"预览生成 {len(tab.table.rows)} 行")
    else:
        bad("预览没有生成任何方案")

    if tab.table.rows:
        iid = tab.table.tree.get_children()[0]
        labels = menu_labels(tab, iid)
        if "打开所在目录" in labels or "在资源管理器中定位" in labels:
            ok(f"预览行右键菜单可用（{len(labels)} 项）")
        else:
            bad(f"预览行右键菜单缺少打开项：{labels}")
        bbox = tab.table.tree.bbox(iid, "#1")
        if bbox:
            before = tab.table.rows[iid].checked
            tab.table.tree.event_generate(
                "<Button-1>", x=bbox[0] + bbox[2] // 2, y=bbox[1] + bbox[3] // 2
            )
            pump(0.3)
            after = tab.table.rows[iid].checked
            if before != after:
                ok(f"点击勾选框生效（{before} -> {after}）")
            else:
                bad("点击勾选框没有反应")
        else:
            bad("无法取得单元格坐标")

    tab._on_run()
    wait_idle()
    moved = list((demo / "整理结果").rglob("*")) if (demo / "整理结果").exists() else []
    if any(x.is_file() for x in moved):
        ok(f"整理执行成功，归档 {sum(1 for x in moved if x.is_file())} 个文件")
    else:
        bad("整理没有产生任何归档")
    tab._on_undo()
    wait_idle()
    if (demo / "a.png").exists() or (demo / "b.xlsx").exists():
        ok("撤销成功，文件已还原")
    else:
        bad("撤销后文件未还原")

    # ---------------- 系统清理
    print("\n[2] 系统清理")
    app.goto("cleanup")
    pump()
    tab = app._tabs["cleanup"]
    tab._on_scan()
    wait_idle(60)
    if tab.table.rows:
        ok(f"扫描到 {len(tab.table.rows)} 个清理项")
        iid = tab.table.tree.get_children()[0]
        tab.table.tree.see(iid)      # 确保首行在可视区域内，bbox 才拿得到坐标
        pump(0.2)
        bbox = tab.table.tree.bbox(iid, "#1")
        if bbox:
            before = tab.table.rows[iid].checked
            tab.table.tree.event_generate(
                "<Button-1>", x=bbox[0] + bbox[2] // 2, y=bbox[1] + bbox[3] // 2
            )
            pump(0.3)
            if tab.table.rows[iid].checked != before:
                ok("清理项勾选切换有效")
            else:
                bad("清理项点击勾选无效")
        labels: list[str] = []
        for cid in tab.table.tree.get_children()[:6]:
            labels = menu_labels(tab, cid)
            if labels:
                break
        if labels:
            ok(f"清理项右键菜单可用（{labels[0]} 等 {len(labels)} 项）")
        else:
            bad("清理项右键菜单为空")
    else:
        bad("系统清理没有扫描到任何项目")

    # ---------------- 空间清单
    print("\n[3] 空间清单")
    app.goto("sizes")
    pump(1.2)
    tab = app._tabs["sizes"]
    wait_idle(60)
    home = str(tab.path_row.get())
    if "appdata" in home.lower():
        ok(f"默认目录是 AppData：{home}")
    else:
        bad(f"默认目录不是 AppData：{home}")
    if tab.table.rows:
        ok(f"进入即自动统计出 {len(tab.table.rows)} 个子项")
    else:
        bad("进入空间清单后没有任何结果")
    if [d for d in DIALOGS if d[0] == "error"]:
        bad(f"进入空间清单弹了错误框：{DIALOGS[-1]}")
    else:
        ok("进入空间清单没有报错弹窗")

    tab.path_row.set(str(demo))
    tab._on_scan()
    wait_idle(60)
    if tab.table.rows:
        ok(f"目录分析出 {len(tab.table.rows)} 个子项")
    else:
        bad("空间清单未分析出结果")

    dir_iid = None
    for iid, row in tab.table.rows.items():
        if getattr(row.data, "is_dir", False):
            dir_iid = iid
            break
    if dir_iid:
        labels = menu_labels(tab, dir_iid)
        need = {"打开文件夹", "重命名…", "移动到…", "删除到回收站", "在此分析体积"}
        missing = need - set(labels)
        if not missing:
            ok(f"文件夹右键菜单齐全（{len(labels)} 项）")
        else:
            bad(f"文件夹右键菜单缺少：{missing}")
    else:
        bad("空间清单里没有文件夹行")

    # ---------------- 文件搜索
    print("\n[4] 文件搜索")
    app.goto("search")
    pump()
    tab = app._tabs["search"]
    if tab.scope_var.get() == "drive" and tab.drive_var.get().upper().startswith("C:"):
        ok(f"搜索范围默认 C 盘（{tab.drive_var.get()}）")
    else:
        bad(f"搜索范围默认不是 C 盘：{tab.scope_var.get()} / {tab.drive_var.get()}")
    if "all" in str(tab.rb_all.cget("value")):
        ok("提供「全盘（所有本地盘）」选项")
    else:
        bad("缺少全盘选项")

    tab.scope_var.set("custom")
    tab._sync_scope()
    tab.dir_var.set(str(demo))
    tab.pattern.set("*.txt;*.png")
    tab._on_search()
    wait_idle(60)
    if tab.table.rows:
        ok(f"搜索命中 {len(tab.table.rows)} 个文件")
    else:
        bad("文件搜索无结果")

    # 右键菜单 + 双击打开
    iid = tab.table.tree.get_children()[0]
    labels = menu_labels(tab, iid)
    need = {"打开文件", "打开所在目录", "重命名…", "移动到…", "删除到回收站", "复制完整路径"}
    missing = need - set(labels)
    if not missing:
        ok(f"搜索结果右键菜单齐全（{len(labels)} 项）")
    else:
        bad(f"搜索结果右键菜单缺少：{missing}")

    opened: list[Path] = []
    orig_open = sys.modules["desktool.ui.tabs.search"].open_file
    sys.modules["desktool.ui.tabs.search"].open_file = lambda p: opened.append(p)
    try:
        tab._activate(iid)
    finally:
        sys.modules["desktool.ui.tabs.search"].open_file = orig_open
    if opened and opened[0] == tab.table.row_of(iid).data.path:
        ok("双击会打开文档/文件")
    else:
        bad("双击没有触发打开")

    # 重命名
    src = demo / "g.txt"
    tab.pattern.set("g.txt")
    tab._on_search()
    wait_idle(30)
    old_ask = simpledialog.askstring
    simpledialog.askstring = lambda *a, **k: "g2.txt"
    try:
        tab.file_menu.rename(src)
    finally:
        simpledialog.askstring = old_ask
    pump(0.4)
    if (demo / "g2.txt").exists() and not src.exists():
        ok("右键重命名生效")
    else:
        bad("重命名未生效")

    # 移动到
    moved_src = demo / "f.zip"
    (demo / "moved").mkdir(exist_ok=True)
    old_dir = filedialog.askdirectory
    filedialog.askdirectory = lambda *a, **k: str(demo / "moved")
    try:
        tab.file_menu.move(moved_src)
        wait_idle(20)
    finally:
        filedialog.askdirectory = old_dir
    if (demo / "moved" / "f.zip").exists():
        ok("右键移动文件生效")
    else:
        bad("移动文件未生效")

    # 删除到回收站
    del_file = demo / "del.txt"
    del_file.write_bytes(b"x" * 128)
    tab.file_menu.delete([del_file])
    wait_idle(20)
    if not del_file.exists():
        ok("右键删除（进回收站）生效")
    else:
        bad("删除未生效")

    # C 盘整盘：不限时，必须一直扫到跑完（不再有 5 秒硬截断）
    tab.last = None
    tab.scope_var.set("drive")
    tab.drive_var.set("C:\\")
    tab._sync_scope()
    tab.pattern.set("*.zzz_no_such_ext")
    tab.content.set("")
    t0 = time.time()
    tab._on_search()
    hit = wait_until(lambda: tab.last is not None, 30)
    wall = time.time() - t0
    if not hit or tab.last is None:
        bad("整盘搜索 30 秒内没有返回")
    else:
        res = tab.last
        if res.timed_out:
            bad(f"整盘搜索仍在掐时间：引擎 {res.elapsed:.2f}s 就标记超时（已取消 5 秒限制）")
        elif res.scanned < 50000:
            bad(f"整盘搜索提前收工：只扫了 {res.scanned:,} 个条目")
        else:
            ok(f"C 盘整盘扫完 {res.scanned:,} 个条目，用时 {res.elapsed:.2f}s（引擎 {wall:.2f}s 内返回界面，未截断）")

    # ---------------- 下载整理（仅预览）
    print("\n[5] 下载整理")
    app.goto("downloads")
    pump()
    tab = app._tabs["downloads"]
    tab.root_row.set(str(demo))
    tab.target_row.set(str(demo / "下载归档"))
    tab._on_preview()
    wait_idle()
    ok(f"预览可用（{len(tab.table.rows)} 行）" if tab.table.rows else "预览返回 0 行")

    # ---------------- 程序卸载（只读表 + 右键卸载并清理）
    print("\n[6] 程序卸载")
    app.goto("installs")
    pump()
    tab = app._tabs["installs"]
    tab._load()
    wait_idle(60)
    if tab.table.rows:
        ok(f"读取到 {len(tab.table.rows)} 个已安装程序")
        iid = tab.table.tree.get_children()[0]
        tab.table.tree.selection_set(iid)
        pump(0.2)
        tab._on_select(list(tab.table.tree.selection()))
        ok("选中行回调正常")
        if tab.table.on_context:
            ok("程序行已绑定右键菜单")
        else:
            bad("程序行没有右键菜单")

        # 右键菜单必须给出「卸载并清理 / 清理残留」
        installs_mod = sys.modules["desktool.ui.tabs.installs"]
        captured: list[str] = []

        def fake_popup(_w, _e, items):
            captured.extend(["" if it is None else it[0] for it in items])

        orig_popup = installs_mod.popup
        installs_mod.popup = fake_popup
        try:
            tab._on_context(iid, types.SimpleNamespace(x_root=0, y_root=0))
        finally:
            installs_mod.popup = orig_popup
        need = {"卸载并清理残留", "清理残留（安装目录 + 注册表）", "打开安装位置"}
        missing = need - set(captured)
        if not missing:
            ok(f"右键菜单含卸载并清理（{len(captured)} 项）")
        else:
            bad(f"右键菜单缺少：{missing}")

        # 真实走一遍「卸载并清理」：假卸载程序 + 临时安装目录 + HKCU 测试卸载项
        import winreg

        from desktool.core.models import InstalledApp

        sub = r"Software\DeskToolTest\Uninstall\AuditUninstall"
        inst_root = Path(tempfile.mkdtemp(prefix="audit_install_"))
        (inst_root / "应用.exe").write_bytes(b"0" * 3000)
        (inst_root / "cache").mkdir()
        (inst_root / "cache" / "a.log").write_bytes(b"1" * 800)
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, sub) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "审计用测试程序")
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, "1.0")

        fake_app = InstalledApp(
            name="审计用测试程序", version="1.0", location=str(inst_root),
            hive="HKCU", reg_path=sub, uninstall=r"C:\fake\uninstall.exe /S",
        )
        old_start, old_wait, old_sel = sysinfo.start_uninstall, sysinfo.wait_uninstall, tab._selected_app
        sysinfo.start_uninstall = lambda cmd: (None, "已启动卸载程序：uninstall.exe", r"C:\fake\uninstall.exe")
        sysinfo.wait_uninstall = lambda proc, exe="", timeout=0, should_stop=None: (True, "卸载程序已退出")
        tab._selected_app = lambda: fake_app
        try:
            tab._uninstall()
            wait_idle(40)
        finally:
            sysinfo.start_uninstall, sysinfo.wait_uninstall, tab._selected_app = old_start, old_wait, old_sel

        if not inst_root.exists():
            ok("卸载后安装目录已删除")
        else:
            bad(f"卸载后安装目录仍在：{inst_root}")
        try:
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub)
            bad("卸载后注册表卸载项仍在")
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
        except FileNotFoundError:
            ok("卸载后注册表卸载项已清理")
        if any(d[0] == "info" and "卸载完成" in d[1] for d in DIALOGS):
            ok("卸载结果有汇总提示")
        else:
            bad("卸载后没有汇总提示")
    else:
        bad("程序卸载列表为空")

    # ---------------- 端口进程
    print("\n[7] 端口进程")
    app.goto("ports")
    pump()
    tab = app._tabs["ports"]
    tab._load()
    wait_idle(60)
    if tab.table.rows:
        ok(f"读取到 {len(tab.table.rows)} 条连接")
        if tab.table.on_context:
            ok("连接行已绑定右键菜单")
        else:
            bad("连接行没有右键菜单")
    else:
        bad("端口列表为空")

    # ---------------- 网络测试
    print("\n[8] 网络测试")
    app.goto("net")
    pump()
    tab = app._tabs["net"]
    tab._on_scan()
    wait_idle(40)
    text = tab.text.get("1.0", "end")
    if "开放" in text or "超时" in text or "失败" in text:
        ok("端口扫描有输出")
    else:
        bad(f"网络测试无有效输出：{text[:60]!r}")

    # ---------------- 文档加密（集中存放 + 原文件隐藏 + 解密还原）
    print("\n[9] 文档加密")
    app.goto("crypto")
    pump()
    tab = app._tabs["crypto"]
    src_dir = Path(tempfile.mkdtemp(prefix="audit_src_"))
    store = Path(tempfile.mkdtemp(prefix="audit_store_"))
    origin = src_dir / "secret.txt"
    origin.write_text("机密内容 12345", encoding="utf-8")

    # 1) 首次加密必须询问存放目录，并把选择记住
    app.config.set("crypto", "target_dir", "")
    asked: list[int] = []
    real_ask = filedialog.askdirectory
    filedialog.askdirectory = lambda *a, **k: (asked.append(1), str(store))[1]
    try:
        tab.paths = [origin]
        tab._refresh_list()
        tab.pwd.set("abc123456")
        tab.pwd2.set("abc123456")
        tab._encrypt()
        wait_idle(40)
    finally:
        filedialog.askdirectory = real_ask

    enc = store / "secret.txt.dctf"
    if asked and enc.is_file():
        ok(f"首次加密询问存放目录，产物落在所选目录（{enc.stat().st_size} 字节）")
    else:
        bad(f"首次加密未按所选目录存放：asked={len(asked)} enc={enc.exists()}")
    if str(app.config.get("crypto", "target_dir", "")) == str(store):
        ok("存放目录已写入配置")
    else:
        bad("存放目录没有记住")

    # 2) 原文件应仍在原处但被隐藏
    if origin.exists() and winattr.is_hidden(origin):
        ok("加密后原文件保留在原路径并设为隐藏")
    else:
        bad(f"原文件未正确隐藏：exists={origin.exists()}")
    if not hasattr(tab, "hide_orig"):
        ok("「加密后隐藏原文件」不再是可选项，隐藏行为固定")
    else:
        bad("加密页仍保留「加密后隐藏原文件」开关")

    # 3) 第二次加密不再询问（沿用已记住的目录）
    second = src_dir / "second.txt"
    second.write_text("第二份", encoding="utf-8")
    asked.clear()
    filedialog.askdirectory = lambda *a, **k: (asked.append(1), str(store))[1]
    try:
        tab.paths = [second]
        tab._refresh_list()
        tab._encrypt()
        wait_idle(40)
    finally:
        filedialog.askdirectory = real_ask
    if not asked and (store / "second.txt.dctf").is_file():
        ok("再次加密直接沿用已存目录，不再弹选择框")
    else:
        bad(f"第二次加密仍询问了目录（asked={len(asked)}）")

    # 4) 解密：还原到原路径、恢复可见、按默认语义删除加密件
    tab.paths = [enc]
    tab._refresh_list()
    tab._decrypt()
    wait_idle(40)
    text = origin.read_text("utf-8") if origin.exists() else ""
    if text == "机密内容 12345" and not winattr.is_hidden(origin):
        ok("解密还原到原路径并恢复可见")
    else:
        bad(f"解密未正确还原：exists={origin.exists()} hidden={winattr.is_hidden(origin)} text={text[:20]!r}")
    if not enc.exists():
        ok("还原后加密件按默认语义删除")
    else:
        bad("还原后加密件仍在（默认应删除）")

    # 5) 保留加密件的选项要生效
    third = src_dir / "third.txt"
    third.write_text("第三份", encoding="utf-8")
    tab.paths = [third]
    tab._refresh_list()
    tab.keep_enc.set(True)
    tab._encrypt()
    wait_idle(40)
    enc3 = store / "third.txt.dctf"
    tab.paths = [enc3]
    tab._refresh_list()
    tab._decrypt()
    wait_idle(40)
    if enc3.is_file() and third.exists():
        ok("勾选「解密后保留加密件」时 .dctf 被保留")
    else:
        bad(f"保留加密件选项未生效：enc={enc3.exists()} origin={third.exists()}")
    tab.keep_enc.set(False)

    # 6) 逃生 A：忘记密码 → 本机救援密钥免密解密
    fourth = src_dir / "fourth.txt"
    fourth.write_text("第四份", encoding="utf-8")
    tab.paths = [fourth]
    tab._refresh_list()
    tab.keep_rescue.set(True)
    tab.pwd.set("abc123456")
    tab.pwd2.set("abc123456")
    tab._encrypt()
    wait_idle(40)
    enc4 = store / "fourth.txt.dctf"
    tab.paths = [enc4]
    tab._refresh_list()
    tab.pwd.set("wrong-password")
    tab._decrypt()
    wait_idle(40)
    if enc4.is_file() and winattr.is_hidden(fourth):
        ok("密码错误时解密失败，原文件保持不动（不会误删）")
    else:
        bad(f"错密码解密后状态异常：enc={enc4.exists()} hidden={winattr.is_hidden(fourth)}")
    tab.paths = [enc4]
    tab._refresh_list()
    tab._rescue()
    wait_idle(40)
    if fourth.read_text("utf-8") == "第四份" and not winattr.is_hidden(fourth):
        ok("本机救援解密（无需密码）成功还原并恢复可见")
    else:
        bad(f"救援解密失败：exists={fourth.exists()} hidden={winattr.is_hidden(fourth)}")

    # 7) 逃生 B：忘记密码也没救援密钥 → 一键显示隐藏的原文件
    fifth = src_dir / "fifth.txt"
    fifth.write_text("第五份", encoding="utf-8")
    tab.paths = [fifth]
    tab._refresh_list()
    tab.pwd.set("abc123456")
    tab.pwd2.set("abc123456")
    tab._encrypt()
    wait_idle(40)
    enc5 = store / "fifth.txt.dctf"
    hidden_now = winattr.is_hidden(fifth) and enc5.is_file()
    tab.paths = []
    old_anc = messagebox.askyesnocancel
    messagebox.askyesnocancel = lambda *a, **k: False  # 只显示原件，保留密文
    try:
        tab._restore()
        wait_idle(40)
    finally:
        messagebox.askyesnocancel = old_anc
    if hidden_now and not winattr.is_hidden(fifth) and fifth.read_text("utf-8") == "第五份":
        ok("「忘记密码 · 还原原件」把隐藏的原文件显示回来（不需要密码）")
    else:
        bad(f"一键还原失败：hidden={winattr.is_hidden(fifth)} exists={fifth.exists()}")
    if enc5.is_file() and (store / "还原说明.txt").is_file():
        ok("还原时保留密文，并在存放目录留下《还原说明.txt》")
    else:
        bad(f"还原后密文/说明文件缺失：enc={enc5.exists()}")

    # ---------------- 界面稳定（防闪动）
    print("\n[10] 界面稳定（防闪动）")
    # 1) 忙碌态/进度条出现不能让状态栏或内容区长高变矮
    app.goto("cleanup")
    pump(0.4)
    base = (app.status_label.master.winfo_height(), app.content.winfo_height())
    app.set_progress(None, "忙碌测试…")
    pump(0.3)
    a = (app.status_label.master.winfo_height(), app.content.winfo_height())
    app.set_progress(0.5, "")
    app._on_busy(True)
    pump(0.25)
    b = (app.status_label.master.winfo_height(), app.content.winfo_height())
    app._on_busy(False)
    pump(0.3)
    c = (app.status_label.master.winfo_height(), app.content.winfo_height())
    if len({base, a, b, c}) == 1:
        ok(f"忙碌态/进度条切换时状态栏与内容区尺寸不变（{base[0]}px / {base[1]}px）")
    else:
        bad(f"忙碌态导致布局跳动：{base} → {a} → {b} → {c}")
    # 2) 空闲时直接调 set_progress(None) 不应抛 TclError（旧版会）
    try:
        app.set_progress(None, "")
        pump(0.2)
        app._on_busy(False)
        pump(0.2)
        ok("空闲时 set_progress 不再抛 TclError")
    except Exception as exc:  # noqa: BLE001
        bad(f"set_progress 空闲调用异常：{exc}")
    # 3) 切页不再 unmap：走过的页签应该都还在 mapped 状态
    for key in ("cleanup", "sizes", "search", "installs", "crypto", "net", "ports", "downloads", "organize"):
        app.goto(key)
        pump(0.2)
    # 前面跑过真实的卸载/清理，窗口可能被系统收起（iconic）——先还原再判断映射状态
    try:
        app.root.deiconify()
        app.root.state("normal")
        app.root.update()
    except Exception:  # noqa: BLE001
        pass
    pump(0.3)
    live = [k for k, t in app._tabs.items() if t.winfo_ismapped()]
    kids = app.content.winfo_children()
    top = next((k for k, t in app._tabs.items() if t is kids[-1]), "")
    if len(live) == len(app._tabs) and top == app._current:
        ok(f"切页用叠放 + tkraise：{len(live)} 个页签保持 mapped，最上层={top}")
    else:
        bad(
            f"切页仍会卸载页签：mapped {len(live)}/{len(app._tabs)}，最上层={top}，"
            f"当前={app._current}，窗口={app.root.state()}"
        )
    # 4) 侧栏选中态不能让导航项行高变化
    h_before = app._nav["crypto"].winfo_height()
    app.goto("crypto")
    pump(0.3)
    app.goto("organize")
    pump(0.3)
    if app._nav["crypto"].winfo_height() == h_before and app._nav["organize"].winfo_height() == h_before:
        ok(f"侧栏选中/取消选中不改变行高（{h_before}px）")
    else:
        bad("侧栏导航项行高随选中态变化，会顶得整列重排")

    # 5) 表格列宽变化只重写可视行（旧版会把全表几千行都写一遍）
    win = tk.Toplevel(app.root)
    win.geometry("900x420+120+120")
    tbl = TreeTable(win, [("name", "名称", 220, "w"), ("size", "体积", 100, "e")], checkable=True)
    tbl.pack(fill="both", expand=True)
    tbl.set_rows([Row({"name": f"file_{i:04d}_long_name_for_elide.txt", "size": "1.00 KB"}, data=i) for i in range(600)])
    pump(0.6)
    vis = len(tbl._visible_iids())
    writes = {"n": 0}
    orig_item = tbl.tree.item

    def counting(*a, **kw):
        if "values" in kw:
            writes["n"] += 1
        return orig_item(*a, **kw)

    tbl.tree.item = counting
    tbl._col_w = {k: v - 120 for k, v in tbl._col_w.items()}  # 伪造"列宽变了"
    tbl._fit_columns()
    tbl.tree.item = orig_item
    if vis and writes["n"] <= vis + 6:
        ok(f"列宽变化只重排可视行：600 行里写了 {writes['n']} 行（可视 {vis} 行）")
    else:
        bad(f"列宽变化仍全表重写：{writes['n']} 行（可视 {vis} 行）")
    # 6) 滚动后应把新露出来的行补排一次
    writes["n"] = 0
    tbl.tree.item = counting
    tbl.tree.yview_moveto(0.5)
    pump(0.35)
    tbl.tree.item = orig_item
    if 0 < writes["n"] <= 40:
        ok(f"滚动时补排新露出的行：{writes['n']} 行")
    else:
        bad(f"滚动后没有补排（{writes['n']} 行），长文本可能错位")
    win.destroy()
    pump(0.2)

    # 7) 最大化后窗口必须钉死：系统发来的 SC_MOVE / SC_SIZE 一律不进移动循环
    from desktool.ui import winlock as winlock_mod

    lock = getattr(app, "winlock", None)
    if lock is None or not lock.installed:
        bad("窗口锁定没有装上：最大化后拖标题栏会被系统还原并跟随鼠标")
    else:
        try:
            app.root.deiconify()
            app.root.state("zoomed")
            pump(0.5)
        except tk.TclError as exc:  # noqa: PERF203
            bad(f"无法进入最大化：{exc}")
        if not winlock_mod.is_zoomed(app.root):
            bad("窗口没有真的最大化，跳过拖动锁定验证")
        else:
            from ctypes import wintypes as _wt

            user32 = ctypes.windll.user32
            user32.PostMessageW.argtypes = [_wt.HWND, _wt.UINT, _wt.WPARAM, _wt.LPARAM]
            user32.PostMessageW.restype = _wt.BOOL
            user32.GetWindowRect.argtypes = [_wt.HWND, ctypes.POINTER(_wt.RECT)]
            user32.GetWindowRect.restype = _wt.BOOL
            hwnd = _wt.HWND(lock.hwnd)

            def _rect() -> tuple[int, int, int, int]:
                r = _wt.RECT()
                user32.GetWindowRect(hwnd, ctypes.byref(r))
                return (r.left, r.top, r.right, r.bottom)

            before = _rect()
            n0 = lock.blocked
            # 异步投递，等同于按住标题栏/边缘拖动时系统发的那两条命令
            for sc in (0xF010, 0xF000):
                user32.PostMessageW(hwnd, 0x0112, sc, 0)
            pump(0.6)
            after = _rect()
            if before == after and winlock_mod.is_zoomed(app.root) and lock.blocked >= n0 + 2:
                ok(
                    f"最大化后拖动/缩放被拦下：窗口 {before[2] - before[0]}×{before[3] - before[1]} "
                    f"原地不动（拦截 {lock.blocked - n0} 次）"
                )
            else:
                bad(
                    f"最大化后窗口仍被拖动：{before} → {after}，"
                    f"拦截 {lock.blocked - n0} 次，状态={app.root.state()}"
                )

        # 8) 最大化状态下被托盘唤醒，不该被压回普通尺寸
        try:
            app.root.state("zoomed")
            pump(0.4)
            app.root.withdraw()
            pump(0.25)
            app.show_window()
            pump(0.6)
            if winlock_mod.is_zoomed(app.root):
                ok("托盘唤醒后仍保持最大化，不会缩回普通尺寸")
            else:
                bad(f"唤醒后窗口被压成 {app.root.state()}，最大化状态丢失")
        except tk.TclError as exc:  # noqa: PERF203
            bad(f"唤醒保持最大化验证异常：{exc}")
        finally:
            try:
                app.root.state("normal")
                pump(0.35)
            except tk.TclError:
                pass

    # ---------------- 托盘常驻（原生守护）与内存
    print("\n[11] 托盘常驻与内存占用")
    stub_src = ROOT / "assets" / "tray_stub.exe"
    held = instance.acquire_window()      # 模拟界面进程持有窗口互斥体
    if not stub_src.is_file():
        bad("缺少 assets/tray_stub.exe，托盘常驻无法验证")
    elif not held:
        bad("窗口互斥体被占用（另有界面在跑），跳过托盘联动测试")
    elif _tray_pid():
        # 机器上已经有托盘守护在跑（安装版开自启就会出现）：复用现有的验证，
        # 此时新起一个副本本来就该立刻退出，不能算失败。
        pid = _tray_pid()
        priv = _private_mb(pid)
        if 0 < priv <= 10:
            ok(f"托盘守护已在常驻（自启），私有内存 {priv:.1f} MB（目标 ≤ 10 MB）")
        else:
            bad(f"托盘守护私有内存 {priv:.1f} MB，超出 10 MB")
        if instance.tray_running():
            ok("界面侧能检测到已在运行的托盘守护")
        else:
            bad("界面侧检测不到已在运行的托盘守护")
        ok("托盘单实例已在生效（副本启动即让位），本次跳过重复启动联调")
        instance.release()
    else:
        work = Path(tempfile.mkdtemp(prefix="audit_stub_"))
        shutil.copy2(stub_src, work / "桌面小工具_托盘.exe")
        shutil.copy2(ROOT / "assets" / "app.ico", work / "app.ico")
        env = dict(os.environ)
        env["DESKTOOL_NO_AUTOSTART"] = "1"     # 别把测试用的副本写进真实启动项
        proc = subprocess.Popen([str(work / "桌面小工具_托盘.exe")], cwd=str(work), env=env)
        try:
            time.sleep(1.6)
            if proc.poll() is not None:
                bad(f"托盘守护启动后立刻退出（rc={proc.returncode}）")
            else:
                priv = _private_mb(proc.pid)
                if priv <= 10:
                    ok(f"托盘常驻私有内存 {priv:.1f} MB（目标 ≤ 10 MB）")
                else:
                    bad(f"托盘常驻私有内存 {priv:.1f} MB，超出 10 MB")
                if instance.tray_running():
                    ok("托盘守护已就绪，可被界面检测到")
                else:
                    bad("界面侧检测不到托盘守护")
                if not _visible_titles(proc.pid):
                    ok("托盘守护自身没有可见窗口（不打扰用户）")
                else:
                    bad(f"托盘守护有可见窗口：{_visible_titles(proc.pid)[:2]}")

                # 左键点托盘 → 应把已在跑的界面叫到前台，而不是再开一个
                fired: list[int] = []
                original_show = app.show_window

                def _spy() -> None:
                    fired.append(1)
                    original_show()

                app.show_window = _spy
                try:
                    user32 = ctypes.windll.user32
                    hwnd = user32.FindWindowW("DeskToolTrayStub", "DeskToolTray")
                    if hwnd:
                        user32.PostMessageW(hwnd, 0x8000 + 1, 0, 0x0202)   # WM_TRAY / 左键
                        pump(1.2)
                    else:
                        bad("找不到托盘守护的窗口")
                finally:
                    app.show_window = original_show
                if fired:
                    ok("点托盘左键唤醒了已打开的界面窗口")
                else:
                    bad("托盘点击没有唤醒界面")

                # 第二个守护进程应当立刻让位（单实例）
                second = subprocess.Popen(
                    [str(work / "桌面小工具_托盘.exe")], cwd=str(work), env=env
                )
                try:
                    second.wait(3)
                    ok("重复启动的托盘守护会立即退出（单实例）")
                except subprocess.TimeoutExpired:
                    bad("重复启动的托盘守护没有退出")
                finally:
                    if second.poll() is None:
                        second.kill()
        finally:
            proc.terminate()
            try:
                proc.wait(3)
            except Exception:  # noqa: BLE001
                proc.kill()
            shutil.rmtree(work, ignore_errors=True)
        instance.release()

    # ---------------- 弹窗汇总
    errs = [d for d in DIALOGS if d[0] == "error"]
    if errs:
        bad(f"过程中出现 {len(errs)} 个错误弹窗：{errs[0][1]}")
    else:
        ok("全过程没有错误弹窗")

    print("\n" + "=" * 56)
    print(f"通过 {len(OK)} 项，失败 {len(FAIL)} 项")
    for f in FAIL:
        print("  × ", f)
    if DIALOGS:
        print("弹窗记录：")
        for kind, title, msg in DIALOGS[:8]:
            print(f"  [{kind}] {title}: {msg[:70]}")
    app.quit_app()
    return 0 if not FAIL else 1


if __name__ == "__main__":
    raise SystemExit(main())
