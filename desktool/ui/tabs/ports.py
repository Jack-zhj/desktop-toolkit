"""端口与进程 —— psutil 直读，替代 wmic / netstat 文本解析。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...core.models import PortRow
from ...paths import is_admin
from ...services import sysinfo
from .. import theme
from ..base import BaseTab
from ..fileops import open_dir_of, popup, reveal
from ..widgets import Row, TreeTable, check, form_label

COLS = [
    ("port", "端口", 68, "e"),
    ("proto", "协议", 58, "center"),
    ("status", "状态", 96, "center"),
    ("process", "进程", 150, "w"),
    ("pid", "PID", 66, "e"),
    ("local", "本地地址", 160, "w"),
    ("remote", "远端地址", 160, "w"),
    ("exe", "可执行文件", 340, "w"),
]

RISKY_PORTS = {21: "FTP", 23: "Telnet", 135: "RPC", 139: "NetBIOS", 445: "SMB", 3389: "远程桌面", 5900: "VNC"}


class PortsTab(BaseTab):
    title = "端口进程"
    key = "ports"
    subtitle = "列出当前 TCP/UDP 连接与监听端口，并对应到进程与可执行路径。"

    def build(self) -> None:
        self.rows_data: list[PortRow] = []

        self.page_header()
        card = self.card(expand=True, pady=(0, 14))

        bar = tk.Frame(card.body, bg=theme.CARD)
        bar.pack(fill="x", padx=16, pady=(12, 8))
        left = tk.Frame(bar, bg=theme.CARD)
        left.pack(side="left")
        ttk.Button(left, text="刷新", style="Primary.TButton", command=self._load).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(left, text="结束进程", style="Danger.TButton", command=self._kill).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(left, text="复制一行", style="CardGhost.TButton", command=self._copy).pack(
            side="left", padx=(0, 14)
        )
        self.listen_var = tk.BooleanVar(value=True)
        check(left, "只看监听端口", self.listen_var, command=self._load).pack(side="left")

        self.summary = theme.label(bar, "", bg=theme.CARD, fg=theme.MUTED, size=9)
        self.summary.pack(side="right")

        # 筛选单独一行：和按钮挤在同一行时，窗口一窄标签就被整个吃掉
        flt = tk.Frame(card.body, bg=theme.CARD)
        flt.pack(fill="x", padx=16, pady=(0, 10))
        form_label(flt, "筛选", width=46).pack(side="left", padx=(0, 10))
        self.filter_var = tk.StringVar()
        ttk.Entry(flt, textvariable=self.filter_var).pack(side="left", fill="x", expand=True)
        theme.label(
            flt, "端口 / 进程名 / 地址，输入即筛选", bg=theme.CARD, fg=theme.FAINT, size=8
        ).pack(side="left", padx=(12, 0))
        self.filter_var.trace_add("write", lambda *_: self._apply_filter())

        tk.Frame(card.body, height=1, bg=theme.BORDER).pack(fill="x")

        foot = tk.Frame(card.body, bg=theme.CARD)
        foot.pack(fill="x", side="bottom", padx=14, pady=(6, 10))
        theme.label(
            foot,
            "带黄色底的行是常见高危端口（FTP/Telnet/SMB/远程桌面等）。"
            + ("" if is_admin() else "普通权限下列表可能不完整。"),
            bg=theme.CARD, fg=theme.FAINT, size=8,
        ).pack(side="left")

        self.table = TreeTable(
            card.body, COLS, checkable=False, height=8,
            empty_text="点「刷新」读取当前连接",
        )
        self.table.pack(fill="both", expand=True)
        self.table.on_context = self._on_context

    def _on_context(self, iid: str, event) -> None:
        row = self.table.row_of(iid)
        r = row.data if row and isinstance(row.data, PortRow) else None
        if not r:
            return
        from pathlib import Path

        exe = Path(r.exe) if r.exe else None
        items = []
        if exe and exe.exists():
            items.append(("打开文件所在目录", lambda p=exe: open_dir_of(p)))
            items.append(("在资源管理器中定位", lambda p=exe: reveal(p)))
            items.append(("复制可执行文件路径", lambda p=exe: self._copy_text(str(p))))
            items.append(None)
        items.append(("复制这一行", self._copy))
        if r.pid > 0:
            items.append(None)
            items.append(("结束进程", self._kill))
        if items:
            popup(self, event, items)

    def _copy_text(self, text: str) -> None:
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(text)
        self.status("已复制到剪贴板")

    def _load(self) -> None:
        self.status("正在读取连接…")
        self.summary.configure(text="读取中…")
        only = self.listen_var.get()
        self.runner.run(
            lambda progress=None, should_stop=None: sysinfo.list_ports(listening_only=only),
            on_done=self._after_load,
            on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _after_load(self, rows: list[PortRow]) -> None:
        self.rows_data = rows
        self._apply_filter()
        if rows:
            self.status(f"共 {len(rows)} 条连接")
        else:
            self.table.set_empty_text("没有读到连接。若以普通权限运行，可能被系统限制。")
            self.status("没有读到连接（可能需要管理员权限）")

    def _apply_filter(self) -> None:
        kw = self.filter_var.get().strip().lower()
        if kw.isdigit():
            sel = [r for r in self.rows_data if r.port == int(kw) or r.pid == int(kw)]
        elif kw:
            sel = [r for r in self.rows_data if kw in f"{r.process} {r.exe} {r.local}".lower()]
        else:
            sel = self.rows_data

        out: list[Row] = []
        for r in sel:
            tags = ("careful",) if r.status == "LISTEN" and r.port in RISKY_PORTS else ()
            out.append(
                Row(
                    {
                        "port": str(r.port), "proto": r.proto, "status": r.status,
                        "process": r.process, "pid": str(r.pid) if r.pid else "",
                        "local": r.local, "remote": r.remote, "exe": r.exe,
                    },
                    data=r,
                    tags=tags,
                    numeric={"port": float(r.port), "pid": float(r.pid)},
                )
            )
        self.table.set_rows(out)
        self.summary.configure(text=f"{len(out)} / {len(self.rows_data)}")

    def _kill(self) -> None:
        sel = self.table.selected()
        if not sel or not isinstance(sel[0].data, PortRow):
            self.info("请先选中一行。")
            return
        r = sel[0].data
        if r.pid <= 0:
            self.warn("这一行没有对应进程（可能是系统保留端口）。")
            return
        if not self.confirm(
            "结束进程", f"结束「{r.process or '未知进程'}」(PID {r.pid})？\n未保存的数据可能丢失。",
            danger=True,
        ):
            return
        self.status(sysinfo.kill_process(r.pid))
        self.app.root.after(900, self._load)

    def _copy(self) -> None:
        sel = self.table.selected()
        if not sel or not isinstance(sel[0].data, PortRow):
            self.info("请先选中一行。")
            return
        r = sel[0].data
        text = f"{r.proto}\t{r.local}\t{r.remote}\t{r.status}\t{r.pid}\t{r.process}\t{r.exe}"
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(text)
        self.status("已复制到剪贴板")

    def on_show(self) -> None:
        if not self.rows_data:
            self._load()

    def _on_err(self, exc: BaseException) -> None:
        self.status("读取失败")
        self.error(f"{type(exc).__name__}: {exc}\n\n提示：读取全部连接通常需要管理员权限。")
