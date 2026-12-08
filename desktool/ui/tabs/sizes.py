"""空间清单 —— 默认从 AppData 开始，双击文件夹逐层下钻，右键可完整操作。

这一版重点修「切到空间清单就报错」：默认目录动态取 %LOCALAPPDATA%，
读不到时只在页内给一句温和提示，不弹错误框；上一个统计任务的结果用令牌丢弃，
绝不会两次扫描互相覆盖。
"""
from __future__ import annotations

import os
import threading
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from ...core.models import Entry
from ...core.scanner import size_map
from ...paths import human_size, local_appdata, roaming_appdata, system_drive, user_profile
from .. import theme
from ..base import BaseTab
from ..fileops import FileActions, can_open_file, open_file, reveal
from ..widgets import PathRow, Row, TreeTable

COLS = [
    ("name", "名称", 320, "w"),
    ("type", "类型", 78, "center"),
    ("size", "体积", 100, "e"),
    ("pct", "占比", 76, "e"),
    ("path", "完整路径", 460, "w"),
]


class SizeTab(BaseTab):
    title = "空间清单"
    key = "sizes"
    subtitle = "默认从 AppData 开始；双击文件夹继续下钻，右键可打开、重命名、移动、删除。"
    cfg_section = "sizes"

    def build(self) -> None:
        self.entries: list[Entry] = []
        self._total = 0
        self._token = 0
        self._scanning = False

        self.page_header()
        card = self.card(expand=True, pady=(0, 14))

        top = tk.Frame(card.body, bg=theme.CARD)
        top.pack(fill="x", padx=16, pady=(14, 12))
        # 先放右侧的「分析」和快捷位置，再让路径行吃掉剩余宽度：
        # 反过来的话路径输入框会把下拉框挤成一条缝（只剩个 "A"）。
        ttk.Button(top, text="分析", style="Primary.TButton", command=self._on_scan).pack(
            side="right", padx=(10, 0)
        )
        self.quick = ttk.Combobox(top, values=self._quick_labels(), state="readonly", width=14)
        self.quick.set(self._quick_default())
        self.quick.pack(side="right", padx=(10, 0))
        self.quick.bind("<<ComboboxSelected>>", self._on_quick)

        self.path_row = PathRow(top, "目录", self._start_dir(), mode="dir")
        self.path_row.pack(side="left", fill="x", expand=True)

        tk.Frame(card.body, height=1, bg=theme.BORDER).pack(fill="x")

        bar = tk.Frame(card.body, bg=theme.CARD)
        bar.pack(fill="x", padx=16, pady=(10, 8))
        left = tk.Frame(bar, bg=theme.CARD)
        left.pack(side="left")
        ttk.Button(left, text="上一级", style="CardGhost.TButton", command=self._up).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left, text="打开目录", style="CardGhost.TButton", command=self._open).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left, text="重命名", style="CardGhost.TButton", command=self._rename).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left, text="移动到", style="CardGhost.TButton", command=self._move).pack(
            side="left", padx=(0, 4)
        )
        # 与其它扁平工具条按钮同高，避免一排按钮里冒出一个更高的方块
        ttk.Button(left, text="删除选中", style="CardDanger.TButton", command=self._delete).pack(
            side="left", padx=(10, 0)
        )

        foot = tk.Frame(card.body, bg=theme.CARD)
        foot.pack(fill="x", side="bottom", padx=16, pady=(6, 10))
        # 统计放底部：工具条按钮已占满一行，再塞右侧文字会被边界切掉
        self.summary = theme.label(foot, "尚未分析", bg=theme.CARD, fg=theme.MUTED, size=9)
        self.summary.pack(side="right")
        theme.label(
            foot, "双击进入下一层；删除走回收站。",
            bg=theme.CARD, fg=theme.FAINT, size=8,
        ).pack(side="left")

        self.table = TreeTable(
            card.body, COLS, checkable=False, height=8,
            empty_text="正在准备… 点「分析」统计当前目录下每个子项的体积",
            on_activate=self._drill,
        )
        self.table.pack(fill="both", expand=True)

        self.file_menu = FileActions(
            self,
            resolve=self._path_of,
            selected=lambda: [e.path for e in self._picked()],
            after=self._refresh_after_change,
            extra=self._extra_menu,
        )
        self.file_menu.bind(self.table)

    # ------------------------------------------------------------ 位置
    @staticmethod
    def _quick_labels() -> list[str]:
        return ["AppData（Local）", "AppData（Roaming）", "用户目录", "系统盘 C:"]

    @staticmethod
    def _quick_path(label: str) -> Path:
        return {
            "AppData（Local）": local_appdata(),
            "AppData（Roaming）": roaming_appdata(),
            "用户目录": user_profile(),
            "系统盘 C:": system_drive(),
        }.get(label, local_appdata())

    def _quick_default(self) -> str:
        return "AppData（Local）"

    def _start_dir(self) -> str:
        saved = str(self.app.config.get(self.cfg_section, "root", "") or "")
        if saved and Path(saved).is_dir():
            return saved
        return str(local_appdata())

    def _on_quick(self, _event=None) -> None:
        self.path_row.set(str(self._quick_path(self.quick.get())))
        self._on_scan()

    # ------------------------------------------------------------ 扫描
    def _on_scan(self, auto: bool = False) -> None:
        root = Path(self.path_row.get())
        if not root.is_dir():
            # 只在用户主动点「分析」时提示，自动进入时静默回退，不弹框
            if auto:
                self.path_row.set(str(local_appdata()))
                root = Path(self.path_row.get())
            if not root.is_dir():
                self.status("这个目录不存在")
                self.summary.configure(text="目录不存在，换一个位置试试")
                return
        self.app.config.set(self.cfg_section, "root", str(root))
        self._token += 1
        token = self._token
        self._scanning = True
        self.stop_event.set()  # 取消上一次
        self.stop_event = threading.Event()
        self.status(f"正在统计 {root} …")
        self.summary.configure(text="统计中…（可点右下角「取消」）")
        self.runner.run(
            lambda progress=None, should_stop=None: size_map(
                root, on_progress=progress, should_stop=should_stop
            ),
            on_done=lambda entries: self._after_scan(entries, token),
            on_progress=self.progress,
            on_error=lambda exc: self._on_err(exc, token),
            stop_event=self.stop_event,
        )

    def _after_scan(self, entries: list[Entry], token: int | None = None) -> None:
        if token is not None and token != self._token:
            return  # 已有更新的统计，丢弃旧结果
        self._scanning = False
        self.entries = entries
        total = sum(e.size for e in entries)
        self._total = total
        rows: list[Row] = []
        for e in entries:
            pct = f"{(e.size / total * 100):.1f}%" if total else "0%"
            rows.append(
                Row(
                    {
                        "name": e.path.name,
                        "type": "文件夹" if e.is_dir else (os.path.splitext(e.path.name)[1] or "文件"),
                        "size": human_size(e.size),
                        "pct": pct,
                        "path": str(e.path),
                    },
                    data=e,
                    numeric={"size": float(e.size)},
                )
            )
        self.table.set_rows(rows)
        if entries:
            self.summary.configure(text=f"{len(entries)} 个子项 · 共 {human_size(total)}")
            self.status(f"统计完成：{human_size(total)}")
        else:
            self.summary.configure(text="这里没有可统计的子项（可能是空目录或没有权限）")
            self.status("没有读到子项，换个目录或点「上一级」看看")

    # ------------------------------------------------------------ 交互
    def _path_of(self, iid: str) -> Path | None:
        row = self.table.row_of(iid)
        if row and isinstance(row.data, Entry):
            return row.data.path
        return None

    def _picked(self) -> list[Entry]:
        return [r.data for r in self.table.selected() if isinstance(r.data, Entry)]

    def _first(self) -> Entry | None:
        picked = self._picked()
        return picked[0] if picked else None

    def _drill(self, iid: str) -> None:
        entry = None
        row = self.table.row_of(iid)
        if row and isinstance(row.data, Entry):
            entry = row.data
        if entry is None:
            return
        if entry.is_dir:
            self.path_row.set(str(entry.path))
            self._on_scan()
            return
        try:
            (open_file if can_open_file(entry.path) else reveal)(entry.path)
        except OSError as exc:
            self.warn(f"打不开：\n{entry.path}\n\n{exc}")

    def _up(self) -> None:
        p = Path(self.path_row.get())
        if p.parent != p:
            self.path_row.set(str(p.parent))
            self._on_scan()

    def _open(self) -> None:
        entry = self._first()
        p = entry.path if entry else Path(self.path_row.get())
        if p.is_dir():
            os.startfile(str(p))  # noqa: S606
        else:
            p = p.parent
            os.startfile(str(p))  # noqa: S606

    def _rename(self) -> None:
        entry = self._first()
        if not entry:
            self.info("请先在列表里选中一项。")
            return
        self.file_menu.rename(entry.path)

    def _move(self) -> None:
        entry = self._first()
        if not entry:
            self.info("请先在列表里选中一项。")
            return
        self.file_menu.move(entry.path)

    def _extra_menu(self, iid: str) -> list:
        entry = None
        row = self.table.row_of(iid)
        if row and isinstance(row.data, Entry):
            entry = row.data
        if entry is None or not entry.is_dir:
            return []
        return [("在此分析体积", lambda p=entry.path: self._analyze(p))]

    def _analyze(self, path: Path) -> None:
        self.path_row.set(str(path))
        self._on_scan()

    def _delete(self) -> None:
        picked = self._picked()
        if not picked:
            self.info("请先在列表里选中一项或多项。")
            return
        self.file_menu.delete([e.path for e in picked])

    def _refresh_after_change(self) -> None:
        self._on_scan()

    def on_show(self) -> None:
        """首次进入自动统计 AppData；有结果就不再重复跑。"""
        if self.entries or self._scanning:
            return
        if not Path(self.path_row.get()).is_dir():
            self.path_row.set(str(local_appdata()))
        self.summary.configure(text="正在读取 AppData …")
        self._on_scan(auto=True)

    def _on_err(self, exc: BaseException, token: int | None = None) -> None:
        if token is not None and token != self._token:
            return
        self._scanning = False
        self.status("统计时遇到问题，已停止")
        self.summary.configure(text="读取受阻（多为权限问题），可换一个目录或点「上一级」")
