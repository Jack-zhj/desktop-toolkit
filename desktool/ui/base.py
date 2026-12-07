"""BaseTab：所有页签的公共骨架。

统一结构（9 个页面共用，间距与字号不允许各自发挥）：
    ┌ 页头：标题 + 说明 + 右侧操作 ───────────────┐
    ┌ 卡片：工具条 / 条件区 ─────────────────────┐
    │                                               │
    │ 表格或内容区（自动撑满剩余高度）               │
    └───────────────────────────────────────────────┘
"""
from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox, ttk

from . import theme
from .widgets import Card, PageHeader, Toolbar, TreeTable, hint


class BaseTab(ttk.Frame):
    title: str = ""
    key: str = ""
    subtitle: str = ""

    def __init__(self, master, app) -> None:
        super().__init__(master, style="TFrame", padding=(0, 0))
        self.app = app
        self.runner = app.runner
        self.stop_event = threading.Event()
        self._built = False
        self._body: tk.Frame | None = None

    # ------------------------------------------------------------ 生命周期
    def build(self) -> None:  # pragma: no cover - 由子类实现
        raise NotImplementedError

    def on_show(self) -> None:  # pragma: no cover
        pass

    def ensure_built(self) -> None:
        if not self._built:
            self.build()
            self._built = True

    # ------------------------------------------------------------ 页面骨架
    def page_header(self, title: str = "", subtitle: str = "", *, actions: bool = False) -> PageHeader:
        head = PageHeader(self, title or self.title, subtitle or self.subtitle)
        head.pack(fill="x", padx=18, pady=(16, 12))
        if actions:
            return head
        return head

    def card(self, *, expand: bool = True, padx: int = 18, pady: int = (0, 16)) -> Card:
        card = Card(self, padding=0)
        card.pack(fill="both" if expand else "x", expand=expand, padx=padx, pady=pady)
        return card

    def toolbar(self, card: Card, *, pad: int = (14, 12)) -> Toolbar:
        bar = Toolbar(card.body, bg=theme.CARD)
        bar.pack(fill="x", padx=pad[0], pady=pad[1])
        return bar

    def divider(self, parent) -> None:
        tk.Frame(parent, height=1, bg=theme.BORDER).pack(fill="x")

    def make_table(
        self,
        parent,
        columns: list[tuple],
        *,
        checkable: bool = False,
        empty_text: str = "暂无数据，点上方按钮开始",
        on_activate=None,
        pad: int = 0,
    ) -> TreeTable:
        table = TreeTable(
            parent, columns, checkable=checkable, height=16,
            on_activate=on_activate, empty_text=empty_text,
        )
        table.set_empty_text(empty_text)
        table.pack(fill="both", expand=True, padx=pad, pady=(0, pad))
        return table

    def footer_hint(self, parent, text: str) -> tk.Label:
        lb = hint(parent, text, bg=theme.CARD)
        lb.pack(anchor="w", padx=14, pady=(0, 10))
        return lb

    # ------------------------------------------------------------ 便捷方法
    def status(self, text: str) -> None:
        self.app.set_status(text)

    def progress(self, done: int, total: int, current: str = "") -> None:
        frac = (done / total) if total else None
        self.app.set_progress(frac, current or "")

    def confirm(self, title: str, msg: str, *, danger: bool = False) -> bool:
        if not self.app.config.get("ui", "confirm_before_run", True):
            return True
        return bool(messagebox.askyesno(title, msg, parent=self.app.root, icon="warning" if danger else "question"))

    def info(self, msg: str, title: str = "提示") -> None:
        messagebox.showinfo(title, msg, parent=self.app.root)

    def warn(self, msg: str, title: str = "提示") -> None:
        messagebox.showwarning(title, msg, parent=self.app.root)

    def error(self, msg: str, title: str = "出错了") -> None:
        messagebox.showerror(title, msg, parent=self.app.root)

    def busy(self, running: bool) -> None:
        self.app.set_busy(running)

    # 兼容旧调用
    def header(self, text: str, sub: str = "") -> tk.Frame:
        box = tk.Frame(self, bg=theme.BG)
        theme.label(box, text, bg=theme.BG, size=13, weight="bold").pack(anchor="w")
        if sub:
            theme.label(box, sub, bg=theme.BG, fg=theme.MUTED, size=9, wraplength=900).pack(
                anchor="w", pady=(3, 0)
            )
        return box


def labeled_entry(master, label: str, var: tk.StringVar, width: int = 16, row: int = 0, col: int = 0):
    ttk.Label(master, text=label, style="Card.TLabel").grid(
        row=row, column=col, sticky="e", padx=(0, 6), pady=3
    )
    e = ttk.Entry(master, textvariable=var, width=width)
    e.grid(row=row, column=col + 1, sticky="w", pady=3, padx=(0, 14))
    return e
