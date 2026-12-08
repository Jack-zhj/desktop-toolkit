"""主窗口 —— 左侧导航 + 内容区 + 状态栏。

相比 v2 的顶部 9 个拥挤标签，改成侧栏导航：入口更清楚、当前页更明显、
内容区多出一行高度给表格。
"""
from __future__ import annotations

import importlib
import tkinter as tk
from tkinter import messagebox, ttk

from .. import APP_NAME, __version__
from ..config import config
from ..log import get
from ..paths import data_dir, desktop_dir, is_admin, resource_path
from ..services import instance
from . import theme
from .taskrunner import TaskRunner
from .winlock import WindowLock

log = get("app")

# key, 标题, 模块, 类名, 分组
TABS: list[tuple[str, str, str, str]] = [
    ("organize", "桌面整理", "desktool.ui.tabs.organize", "OrganizeTab"),
    ("cleanup", "系统清理", "desktool.ui.tabs.cleanup", "CleanupTab"),
    ("sizes", "空间清单", "desktool.ui.tabs.sizes", "SizeTab"),
    ("search", "文件搜索", "desktool.ui.tabs.search", "SearchTab"),
    ("downloads", "下载整理", "desktool.ui.tabs.downloads", "DownloadsTab"),
    ("installs", "程序卸载", "desktool.ui.tabs.installs", "InstallTab"),
    ("ports", "端口进程", "desktool.ui.tabs.ports", "PortsTab"),
    ("net", "网络测试", "desktool.ui.tabs.net", "NetTab"),
    ("crypto", "文档加密", "desktool.ui.tabs.crypto", "CryptoTab"),
]

GROUPS = {
    "organize": "常用",
    "cleanup": "常用",
    "sizes": "常用",
    "search": "常用",
    "downloads": "常用",
    "ports": "工具",
    "installs": "工具",
    "net": "工具",
    "crypto": "工具",
}

SIDEBAR_W = 194
STATUS_H = 34        # 状态栏固定高度：进度条/取消按钮出现时不改变布局
NAV_H = 36

_F_NORMAL = theme.f(10)
_F_BOLD = theme.f(10, "bold")


class App:
    def __init__(self, *, hidden: bool = False) -> None:
        """hidden=True：先不显示窗口（自检用）。托盘由原生守护进程负责，
        界面进程只在被拉起时存在，关掉窗口整个进程就退出，不吃内存。"""
        theme.enable_dpi_awareness()
        self.root = tk.Tk()
        self.root.title(f"{APP_NAME} v{__version__}")
        self.root.geometry(config.get("ui", "window", "1180x760"))
        self.root.minsize(980, 620)
        self.root.configure(bg=theme.BG)
        self.config = config
        self._quitting = False
        self._last_state = "normal"   # 最近一次非最小化状态（normal / zoomed）
        if hidden:
            self.root.withdraw()
        theme.setup(self.root)
        self._apply_icon()

        self.runner = TaskRunner(self.root)
        self.runner.on_busy_change = self._on_busy

        self._tabs: dict[str, object] = {}
        self._nav: dict[str, NavItem] = {}
        self._current: str | None = None
        self._last_status = ""
        self._last_frac = -1.0
        self._marquee = False

        self._build_status()
        self._build_main()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.bind("<Configure>", self._on_configure, add="+")
        self.root.bind("<Control-l>", lambda _e: self._open_log())
        for i, (key, *_rest) in enumerate(TABS, start=1):
            self.root.bind(f"<Control-Key-{i}>", lambda _e, k=key: self.goto(k))
        self._center()
        # 最大化后禁止鼠标拖动（拖标题栏会被系统还原并跟随鼠标，见 winlock）
        self.winlock = WindowLock(self.root)
        self.winlock.install()
        self.goto("organize")
        self.root.after(200, self._tick)
        log.info(
            "界面启动 %s v%s | admin=%s | dir=%s",
            APP_NAME, __version__, is_admin(), desktop_dir(),
        )

    # ------------------------------------------------------------ 图标
    def _apply_icon(self) -> None:
        ico = resource_path("assets/app.ico")
        if ico.is_file():
            try:
                self.root.iconbitmap(default=str(ico))
            except tk.TclError:
                log.debug("iconbitmap 失败")
        png = resource_path("assets/app_256.png")
        if png.is_file():
            try:
                self._icon_png = tk.PhotoImage(file=str(png))
                self.root.iconphoto(True, self._icon_png)
            except tk.TclError:
                log.debug("iconphoto 失败")

    # ------------------------------------------------------------ 主结构
    def _build_status(self) -> None:
        bar = tk.Frame(self.root, bg=theme.CARD, height=STATUS_H, highlightthickness=0, bd=0)
        bar.pack(fill="x", side="bottom")
        bar.pack_propagate(False)   # 关键：高度固定，子控件出现/消失不会把内容区顶来顶去
        tk.Frame(bar, height=1, bg=theme.BORDER).place(x=0, y=0, relwidth=1)
        inner = tk.Frame(bar, bg=theme.CARD, height=STATUS_H - 1)
        inner.pack(fill="both", expand=True, padx=14, pady=(1, 0))
        inner.pack_propagate(False)

        # 先摆右侧固定区，再摆左侧状态文字：这样状态文字变长只会被裁掉，
        # 不会把右边的按钮/进度槽往左挤（挤一下就是一次可见的跳动）。
        right = tk.Frame(inner, bg=theme.CARD)
        right.pack(side="right")
        theme.label(right, f"v{__version__}", bg=theme.CARD, fg=theme.FAINT, size=8).pack(side="right", padx=(10, 0))
        ttk.Button(right, text="关于", style="CardGhost.TButton", command=self._about).pack(side="right", padx=2)
        ttk.Button(right, text="日志", style="CardGhost.TButton", command=self._open_log).pack(side="right", padx=2)

        # 进度/取消放进固定尺寸的槽位：无论显示与否都占同样的宽度，
        # 状态栏就不会在"任务开始/结束"时整体重排（那一下就是整窗闪动）。
        self.slot = tk.Frame(inner, bg=theme.CARD, width=250, height=STATUS_H - 1)
        self.slot.pack(side="right")
        self.slot.pack_propagate(False)
        self.progress = ttk.Progressbar(self.slot, mode="determinate", length=176)
        self.cancel_btn = ttk.Button(
            self.slot, text="取消", width=5, style="CardGhost.TButton", command=self.cancel_all
        )

        self.status_holder = tk.Frame(inner, bg=theme.CARD)
        self.status_holder.pack(side="left", fill="both", expand=True)
        self.status_var = tk.StringVar(value="就绪")
        self.status_label = theme.label(self.status_holder, "", bg=theme.CARD, fg=theme.MUTED, size=9)
        self.status_label.configure(textvariable=self.status_var)
        self.status_label.pack(side="left")

    def _build_main(self) -> None:
        main = tk.Frame(self.root, bg=theme.BG)
        main.pack(fill="both", expand=True)

        # ---- 侧栏
        side = tk.Frame(main, bg=theme.SIDEBAR, width=SIDEBAR_W)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Frame(main, width=1, bg=theme.BORDER).pack(side="left", fill="y")

        brand = tk.Frame(side, bg=theme.SIDEBAR)
        brand.pack(fill="x", padx=14, pady=(16, 4))
        if getattr(self, "_icon_png", None) is not None:
            try:
                self._logo_small = self._icon_png.subsample(6, 6)  # 256 → 42px
            except tk.TclError:
                self._logo_small = None
            if self._logo_small is not None:
                tk.Label(brand, image=self._logo_small, bg=theme.SIDEBAR, bd=0).pack(
                    side="left", padx=(0, 9)
                )
        mark = tk.Frame(brand, bg=theme.SIDEBAR)
        mark.pack(side="left", fill="x", expand=True)
        theme.label(mark, APP_NAME, bg=theme.SIDEBAR, size=10, weight="bold").pack(anchor="w")
        theme.label(mark, "整理 · 清理 · 排查", bg=theme.SIDEBAR, fg=theme.FAINT, size=8).pack(
            anchor="w", pady=(1, 0)
        )

        nav = tk.Frame(side, bg=theme.SIDEBAR)
        nav.pack(fill="both", expand=True, padx=10, pady=(8, 0))
        last_group = None
        for key, title, _module, _cls in TABS:
            group = GROUPS.get(key, "其他")
            if group != last_group:
                theme.label(
                    nav, group, bg=theme.SIDEBAR, fg=theme.FAINT, size=8
                ).pack(anchor="w", padx=8, pady=(12 if last_group else 2, 4))
                last_group = group
            item = NavItem(nav, key, title, self._on_nav)
            item.pack(fill="x", pady=1)
            self._nav[key] = item

        foot = tk.Frame(side, bg=theme.SIDEBAR)
        foot.pack(fill="x", padx=16, pady=14)
        tk.Frame(foot, height=1, bg=theme.BORDER).pack(fill="x", pady=(0, 10))
        badge = "管理员权限" if is_admin() else "普通权限"
        color = theme.OK if is_admin() else theme.FAINT
        theme.label(foot, f"● {badge}", bg=theme.SIDEBAR, fg=color, size=8).pack(anchor="w")

        # ---- 内容区：所有页签叠在同一格里，靠 tkraise 切换（不 unmap，
        #      否则每次切页内容区都会露出一帧底色，看起来就是"闪一下"）
        self.content = tk.Frame(main, bg=theme.BG)
        self.content.pack(side="left", fill="both", expand=True)
        self.content.grid_rowconfigure(0, weight=1)
        self.content.grid_columnconfigure(0, weight=1)

    # ------------------------------------------------------------ 导航
    def _on_nav(self, key: str) -> None:
        self.goto(key)

    def goto(self, key: str) -> None:
        if key == self._current:
            return
        idx = next((i for i, t in enumerate(TABS) if t[0] == key), None)
        if idx is None:
            return
        _k, _title, module, cls = TABS[idx]
        tab = self._tabs.get(key)
        if tab is None:
            try:
                tab = self._load_tab(key, module, cls)
            except Exception as exc:  # noqa: BLE001
                log.exception("加载页签失败 %s", key)
                messagebox.showerror("页面加载失败", f"{key}：\n{exc}", parent=self.root)
                return
        # 页签一直留在 grid 里，切换只是把目标页签抬到最上层
        tab.tkraise()  # type: ignore[attr-defined]
        self._current = key
        for k, item in self._nav.items():
            item.set_active(k == key)
        try:
            tab.on_show()  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            log.exception("on_show 失败 %s", key)

    def _load_tab(self, key: str, module: str, cls: str):
        mod = importlib.import_module(module)
        tab_cls = getattr(mod, cls)
        tab = tab_cls(self.content, self)
        tab.ensure_built()
        # 叠在同一格里（row 0 / column 0），可见性由 tkraise 决定
        tab.grid(row=0, column=0, sticky="nsew")
        self._tabs[key] = tab
        return tab

    # ------------------------------------------------------------ 状态
    def set_status(self, text: str) -> None:
        if text == self._last_status:      # 文案没变就不重绘（轮询每 60ms 调一次）
            return
        self._last_status = text
        self.status_var.set(text)

    def _show_progress(self) -> None:
        if not self.progress.winfo_ismapped():
            self.progress.pack(side="left", padx=(0, 8), pady=6)

    def set_progress(self, frac: float | None, current: str = "") -> None:
        if frac is None:
            if not self.runner.busy:
                # 没有任务在跑：这是收尾调用，别留下一条一直在跑的进度条
                self._marquee = False
                try:
                    self.progress.stop()
                except tk.TclError:
                    pass
                self.progress.pack_forget()
                if current:
                    self.set_status(current)
                return
            self._show_progress()
            if str(self.progress.cget("mode")) != "indeterminate":
                try:
                    self.progress.stop()
                except tk.TclError:
                    pass
                self.progress.configure(mode="indeterminate")
            if not self._marquee:          # 已经在跑就别重启，否则进度条会一抖一抖
                self.progress.start(18)
                self._marquee = True
        else:
            if self._marquee:
                try:
                    self.progress.stop()
                except tk.TclError:
                    pass
                self._marquee = False
                self.progress.configure(mode="determinate")
            self._show_progress()
            value = max(0.0, min(1.0, frac)) * 100
            if abs(value - self._last_frac) >= 0.5:   # 不足半个百分点不刷新
                self._last_frac = value
                self.progress.configure(value=value)
        if current:
            self.set_status(current)

    def _on_busy(self, busy: bool) -> None:
        if busy:
            if not self.cancel_btn.winfo_ismapped():
                self.cancel_btn.pack(side="right", padx=(6, 0), pady=5)
        else:
            self._marquee = False
            self._last_frac = -1.0
            try:
                self.progress.stop()
            except tk.TclError:
                pass
            # 只卸载槽位里的控件，槽位本身尺寸固定，状态栏与内容区不会跟着变
            self.progress.pack_forget()
            self.cancel_btn.pack_forget()
            if self.status_var.get().endswith("…"):
                self.set_status("完成")

    def set_busy(self, running: bool) -> None:
        self._on_busy(running)

    def cancel_all(self) -> None:
        for tab in self._tabs.values():
            ev = getattr(tab, "stop_event", None)
            if ev is not None:
                ev.set()
        self.set_status("正在取消…")

    # ------------------------------------------------------------ 托盘唤醒
    def _on_configure(self, event=None) -> None:
        """记住最近一次 normal / zoomed：最小化后再唤醒别把最大化窗口压小。"""
        if event is not None and event.widget is not self.root:
            return
        try:
            state = str(self.root.state())
        except tk.TclError:
            return
        if state in ("normal", "zoomed"):
            self._last_state = state

    def _tick(self) -> None:
        """托盘守护进程发来「把窗口叫出来」时，把窗口抬到前台。"""
        try:
            if instance.poll_show():
                self.show_window()
        except Exception:  # noqa: BLE001
            log.exception("唤醒处理失败")
        try:
            self.root.after(300, self._tick)
        except tk.TclError:
            pass

    def show_window(self) -> None:
        try:
            self.root.deiconify()
            if self._last_state == "zoomed":
                # 原来就是最大化：唤醒后继续保持最大化，不要缩回普通尺寸
                self.root.state("zoomed")
            elif self.root.state() not in ("normal", "zoomed"):
                self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            log.debug("显示窗口失败（窗口可能已销毁）")

    def _save_window(self) -> None:
        try:
            if self.root.state() == "normal":
                config.set("ui", "window", self.root.geometry())
            config.save()
        except Exception:  # noqa: BLE001
            log.debug("保存窗口尺寸失败")

    def quit_app(self) -> None:
        """关窗口就是退出进程：托盘图标由原生守护进程继续守着。"""
        if self._quitting:
            return
        self._quitting = True
        self._save_window()
        instance.release()
        try:
            self.winlock.uninstall()   # 先恢复窗口过程再销毁，避免回调悬空
        except Exception:  # noqa: BLE001
            log.debug("卸载窗口锁定失败")
        try:
            self.runner.shutdown()
        except Exception:  # noqa: BLE001
            log.debug("关闭任务线程失败")
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        log.info("退出")

    # ------------------------------------------------------------ 其他
    def _center(self) -> None:
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = min(w, sw - 80)
        h = min(h, sh - 120)
        self.root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")

    def _open_log(self) -> None:
        import os

        p = data_dir() / "logs" / "desktool.log"
        if p.exists():
            os.startfile(str(p))  # noqa: S606
        else:
            self.set_status("暂无日志文件")

    def _about(self) -> None:
        messagebox.showinfo(
            "关于",
            f"{APP_NAME} v{__version__}\n\n"
            "整理 · 清理 · 排查一体化小工具\n"
            "• 整理/删除前可预览，整理后可一键撤销\n"
            "• 密码用 Windows DPAPI 加密存储\n"
            "• 文件加密 AES-256-GCM（PBKDF2 20 万次）\n"
            "• 删除不经过命令行，危险路径强拦截\n"
            "• 托盘常驻用原生守护进程（约 2 MB），界面按需启动\n\n"
            f"数据目录：{data_dir()}\n日志：Ctrl+L",
            parent=self.root,
        )

    def _on_close(self) -> None:
        # 关窗口＝退出界面进程（托盘守护还在），从不弹确认框
        self.quit_app()

    def run(self) -> None:
        self.root.mainloop()


class NavItem(tk.Frame):
    """侧栏导航项：左侧 3px 强调条 + 文字，选中时整块高亮。

    行高固定（pack_propagate(False)），选中态只改颜色与字重，
    不会因为字体变化把整列导航顶来顶去——之前点一下侧栏"闪"就是这里引起的。
    """

    def __init__(self, master, key: str, text: str, on_click) -> None:
        super().__init__(master, bg=theme.SIDEBAR, height=NAV_H, cursor="hand2")
        self.pack_propagate(False)
        self.key = key
        self._on_click = on_click
        self._active = False
        self._bold = False
        self.bar = tk.Frame(self, width=3, bg=theme.SIDEBAR)
        self.bar.pack(side="left", fill="y")
        self.label = tk.Label(
            self, text=text, bg=theme.SIDEBAR, fg=theme.MUTED, font=_F_NORMAL,
            anchor="w", padx=13, pady=0, bd=0,
        )
        self.label.pack(side="left", fill="both", expand=True)
        for w in (self, self.label):
            w.bind("<Button-1>", self._click)
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)

    def _click(self, _e=None) -> None:
        self._on_click(self.key)

    def _enter(self, _e=None) -> None:
        if not self._active:
            self._paint("#f4f6f9", theme.TEXT)

    def _leave(self, _e=None) -> None:
        if not self._active:
            self._paint(theme.SIDEBAR, theme.MUTED)

    def _paint(self, bg: str, fg: str, *, bold: bool = False, bar: str | None = None) -> None:
        """只改真正变化的属性：重复 configure 同样颜色也会触发一次重绘。"""
        if str(self.cget("bg")) != bg:
            self.configure(bg=bg)
        if str(self.label.cget("bg")) != bg or str(self.label.cget("fg")) != fg:
            self.label.configure(bg=bg, fg=fg)
        if self._bold != bold:
            self.label.configure(font=_F_BOLD if bold else _F_NORMAL)
            self._bold = bold
        target = bar or bg
        if str(self.bar.cget("bg")) != target:
            self.bar.configure(bg=target)

    def set_active(self, active: bool) -> None:
        if self._active == active:      # 状态没变就直接返回，切页时不再刷 9 个导航项
            return
        self._active = active
        if active:
            self._paint(theme.ACCENT_SOFT, theme.ACCENT, bold=True, bar=theme.ACCENT)
        else:
            self._paint(theme.SIDEBAR, theme.MUTED, bold=False, bar=theme.SIDEBAR)
