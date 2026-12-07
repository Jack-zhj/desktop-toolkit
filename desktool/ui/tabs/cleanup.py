"""系统清理 —— 目标全部动态探测，删除不经过命令行。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ...core import cleaner
from ...core.models import CleanItem
from ...paths import human_size, is_admin
from .. import theme
from ..base import BaseTab
from ..fileops import FileActions
from ..widgets import Row, TreeTable, check

COLS = [
    ("name", "清理项", 300, "w"),
    ("group", "分组", 96, "center"),
    ("risk", "风险", 80, "center"),
    ("size", "可释放", 96, "e"),
    ("path", "位置", 460, "w"),
]

RISK_TEXT = {"safe": "安全", "careful": "⚠ 谨慎", "danger": "⚠ 危险"}


class CleanupTab(BaseTab):
    title = "系统清理"
    key = "cleanup"
    subtitle = "只列出真实存在的缓存与临时文件；默认只勾选安全项，标「谨慎/危险」的请逐项确认。"

    def build(self) -> None:
        self.items: list[CleanItem] = []

        self.page_header()
        card = self.card(expand=True, pady=(0, 14))

        bar = tk.Frame(card.body, bg=theme.CARD)
        bar.pack(fill="x", padx=14, pady=(12, 10))
        left = tk.Frame(bar, bg=theme.CARD)
        left.pack(side="left")

        self.btn_scan = ttk.Button(left, text="扫描", style="Primary.TButton", command=self._on_scan)
        self.btn_scan.pack(side="left", padx=(0, 8))
        self.btn_clean = ttk.Button(left, text="清理选中项", style="Danger.TButton", command=self._on_clean)
        self.btn_clean.pack(side="left", padx=(0, 8))
        ttk.Button(left, text="只勾安全项", style="CardGhost.TButton",
                   command=self._select_safe).pack(side="left", padx=(4, 0))
        ttk.Button(left, text="全选", style="CardGhost.TButton",
                   command=lambda: self.table.set_all(True)).pack(side="left", padx=(2, 0))
        ttk.Button(left, text="全不选", style="CardGhost.TButton",
                   command=lambda: self.table.set_all(False)).pack(side="left", padx=(2, 0))

        self.total_label = theme.label(bar, "尚未扫描", bg=theme.CARD, fg=theme.MUTED, size=9)
        self.total_label.pack(side="right")

        tk.Frame(card.body, height=1, bg=theme.BORDER).pack(fill="x")

        foot = tk.Frame(card.body, bg=theme.CARD)
        foot.pack(fill="x", side="bottom", padx=14, pady=(6, 10))
        self.recycle_var = tk.BooleanVar(value=bool(self.app.config.get("cleaner", "to_recycle", False)))
        check(
            foot, "删除到回收站（更稳妥，但要手动清空才真正释放空间）", self.recycle_var
        ).pack(side="left")
        self.note_label = theme.label(
            foot,
            "选中某一行可在这里看到它的说明。" if is_admin() else "普通权限下需要管理员权限的项目会自动跳过。",
            bg=theme.CARD, fg=theme.FAINT, size=8,
        )
        self.note_label.pack(side="left", padx=12)

        self.table = TreeTable(
            card.body, COLS, checkable=True, height=8,
            empty_text="点「扫描」检测可清理的缓存与临时文件（不会删除任何东西）",
            on_toggle=lambda *_: self._update_total(),
            on_select=lambda _s: self._show_note(),
        )
        self.table.pack(fill="both", expand=True)

        # 右键：打开清理项所在位置（回收站这类虚拟项不提供）
        self.file_menu = FileActions(
            self, resolve=self._path_of, after=self._refresh_quiet,
            allow_rename=False, allow_move=False, allow_delete=False,
        )
        self.file_menu.bind(self.table)

    def _path_of(self, iid: str):
        row = self.table.row_of(iid)
        if row and isinstance(row.data, CleanItem) and row.data.kind != "recycle":
            return row.data.path
        return None

    def _refresh_quiet(self) -> None:
        self._update_total()

    # ------------------------------------------------------------ 扫描
    def _on_scan(self) -> None:
        self.stop_event.clear()
        self.status("正在扫描可清理项…")
        self.btn_scan.configure(state="disabled")
        self.total_label.configure(text="扫描中…")
        items = cleaner.build_targets()
        self.runner.run(
            lambda progress=None, should_stop=None: cleaner.measure(
                items, on_progress=progress, should_stop=should_stop
            ),
            on_done=self._after_scan,
            on_progress=self.progress,
            on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _after_scan(self, items: list[CleanItem]) -> None:
        self.btn_scan.configure(state="normal")
        self.items = [i for i in items if i.exists]
        default = cleaner.default_selection()
        rows: list[Row] = []
        for it in self.items:
            rows.append(
                Row(
                    {
                        "name": it.name,
                        "group": it.group,
                        "risk": RISK_TEXT.get(it.risk, it.risk),
                        "size": human_size(it.size),
                        "path": str(it.path) if it.kind != "recycle" else "（系统回收站）",
                    },
                    data=it,
                    checked=it.risk == "safe" and it.name in default,
                    tags=(it.risk,) if it.risk != "safe" else (),
                    numeric={"size": float(it.size)},
                )
            )
        self.table.set_rows(rows)
        self._update_total()
        total = sum(i.size for i in self.items)
        self.status(f"扫描完成：{len(self.items)} 项，可释放约 {human_size(total)}")

    def _show_note(self) -> None:
        sel = self.table.selected()
        if not sel or not isinstance(sel[0].data, CleanItem):
            return
        it = sel[0].data
        parts = []
        if it.note:
            parts.append(it.note)
        if it.needs_admin and not is_admin():
            parts.append("需要管理员权限")
        self.note_label.configure(text=" · ".join(parts) if parts else "无特别说明")

    def _select_safe(self) -> None:
        for iid in self.table.tree.get_children():
            row = self.table.row_of(iid)
            if row and isinstance(row.data, CleanItem):
                self.table.toggle(iid, row.data.risk == "safe")
        self._update_total()

    def _update_total(self) -> None:
        picked = self.table.checked()
        size = sum(r.data.size for r in picked if isinstance(r.data, CleanItem))
        if not self.items:
            self.total_label.configure(text="尚未扫描")
            return
        self.total_label.configure(text=f"已选 {len(picked)} 项 · 可释放 {human_size(size)}")

    # ------------------------------------------------------------ 清理
    def _on_clean(self) -> None:
        picked = [r.data for r in self.table.checked() if isinstance(r.data, CleanItem)]
        if not picked:
            self.info("还没有勾选任何项目。")
            return
        size = sum(i.size for i in picked)
        risky = [i for i in picked if i.risk != "safe"]
        msg = f"将清理 {len(picked)} 项，预计释放 {human_size(size)}。"
        if risky:
            msg += "\n\n其中包含风险项：\n" + "\n".join(f"· {i.name}" for i in risky[:6])
        if not self.confirm("确认清理", msg + "\n\n继续吗？", danger=bool(risky)):
            return

        to_recycle = self.recycle_var.get()
        self.app.config.set("cleaner", "to_recycle", to_recycle)
        self.stop_event.clear()
        self.status("正在清理…")
        self.btn_clean.configure(state="disabled")
        self.runner.run(
            lambda progress=None, should_stop=None: cleaner.clean(
                picked, to_recycle=to_recycle, on_progress=progress, should_stop=should_stop
            ),
            on_done=self._after_clean,
            on_progress=self.progress,
            on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _after_clean(self, result) -> None:
        self.btn_clean.configure(state="normal")
        msg = f"已清理 {len(result.deleted)} 项，释放约 {human_size(result.freed)}"
        if result.failed:
            msg += f"，{len(result.failed)} 项跳过（被占用或无权限）"
        self.status(msg)
        self._on_scan()

    def on_show(self) -> None:
        if not self.items:
            self._on_scan()

    def _on_err(self, exc: BaseException) -> None:
        self.btn_scan.configure(state="normal")
        self.btn_clean.configure(state="normal")
        self.status("出错了")
        self.error(f"{type(exc).__name__}: {exc}")
