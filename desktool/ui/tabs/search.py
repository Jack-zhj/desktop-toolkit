"""文件搜索 —— 盘符/全盘 + 片段匹配 + 边扫边出结果；结果支持右键全套文件操作。"""
from __future__ import annotations

import os
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from ...core.models import Entry, SearchResult
from ...core.scanner import search_files
from ...paths import exist_drives, human_size, system_drive
from .. import theme
from ..base import BaseTab
from ..fileops import FileActions, can_open_file, open_file, reveal
from ..widgets import Row, TreeTable, check, form_label

COLS = [
    ("name", "文件名", 250, "w"),
    ("size", "大小", 84, "e"),
    ("mtime", "修改时间", 158, "center"),
    ("dir", "所在目录", 430, "w"),
]


class SearchTab(BaseTab):
    title = "文件搜索"
    key = "search"
    subtitle = (
        "默认搜 C 盘，也可切到全盘或指定目录。文件名按「片段」匹配：输入 发票 就能找到 "
        "增值税发票2024.pdf；多个词用空格隔开表示同时包含。不限时，边扫边出结果；"
        "右键可打开目录、重命名、移动、删除。"
    )
    cfg_section = "search"

    def build(self) -> None:
        self.results: list[Entry] = []
        self.last: SearchResult | None = None
        self._stream: list[Entry] = []
        self._paint_at = 0.0
        self._dead = ""
        self._overflow = 0
        self._hits = 0
        cfg = self.app.config.section(self.cfg_section)

        self.page_header()
        card = self.card(expand=False, pady=(0, 10))
        body = card.body

        # ---- 搜索范围：盘符 / 全盘（第一行），自定义目录（第二行，输入框不拉满）
        scope = tk.Frame(body, bg=theme.CARD)
        scope.pack(fill="x", pady=(0, 8))
        form_label(scope, "搜索范围", width=68).pack(side="left", padx=(0, 12))
        drives = [str(p) for p in exist_drives()] or [str(system_drive())]
        default_drive = str(cfg.get("drive") or "")
        if not default_drive or not Path(default_drive).is_dir():
            default_drive = str(system_drive())
        if default_drive not in drives:
            drives.insert(0, default_drive)
        self.scope_var = tk.StringVar(value=str(cfg.get("scope") or "drive"))
        self.drive_var = tk.StringVar(value=default_drive)
        self.dir_var = tk.StringVar(value=str(cfg.get("dir") or ""))

        self.rb_drive = ttk.Radiobutton(
            scope, text="指定盘符", value="drive", variable=self.scope_var,
            style="Card.TRadiobutton", command=self._sync_scope,
        )
        self.rb_drive.pack(side="left", padx=(0, 8))
        self.drive_box = ttk.Combobox(
            scope, textvariable=self.drive_var, values=drives, width=7, state="readonly",
        )
        self.drive_box.pack(side="left", padx=(0, 22))

        self.rb_all = ttk.Radiobutton(
            scope, text="全盘（所有本地盘）", value="all", variable=self.scope_var,
            style="Card.TRadiobutton", command=self._sync_scope,
        )
        self.rb_all.pack(side="left")

        custom = tk.Frame(body, bg=theme.CARD)
        custom.pack(fill="x", pady=(0, 12))
        tk.Frame(custom, bg=theme.CARD, width=80, height=1).pack(side="left")
        self.rb_custom = ttk.Radiobutton(
            custom, text="自定义目录", value="custom", variable=self.scope_var,
            style="Card.TRadiobutton", command=self._sync_scope,
        )
        self.rb_custom.pack(side="left", padx=(0, 8))
        self.dir_entry = ttk.Entry(custom, textvariable=self.dir_var, width=40)
        self.dir_entry.pack(side="left")
        self.dir_entry.bind("<FocusIn>", lambda _e: self._mark_custom())
        self.browse_btn = ttk.Button(custom, text="浏览", width=6, command=self._browse)
        self.browse_btn.pack(side="left", padx=(8, 0))

        # ---- 条件
        form = tk.Frame(body, bg=theme.CARD)
        form.pack(fill="x")
        specs = [
            ("文件名 / 关键词", 18),
            ("大于 (MB)", 8),
            ("最近 (天)", 8),
            ("包含内容", 16),
            ("结果上限", 8),
        ]
        self.pattern = tk.StringVar(value=str(cfg.get("pattern") or ""))
        self.min_mb = tk.StringVar(value=str(cfg.get("min_mb") or ""))
        self.days = tk.StringVar(value=str(cfg.get("days") or ""))
        self.content = tk.StringVar(value=str(cfg.get("content") or ""))
        self.limit = tk.StringVar(value=str(cfg.get("limit") or 2000))
        variables = [self.pattern, self.min_mb, self.days, self.content, self.limit]
        for i, ((title, width), var) in enumerate(zip(specs, variables)):
            col = tk.Frame(form, bg=theme.CARD)
            col.grid(row=0, column=i, sticky="ew", padx=(0, 10))
            theme.label(col, title, bg=theme.CARD, fg=theme.MUTED, size=8).pack(anchor="w", pady=(0, 4))
            ttk.Entry(col, textvariable=var, width=width).pack(fill="x")
            form.columnconfigure(i, weight=1)

        act = tk.Frame(body, bg=theme.CARD)
        act.pack(fill="x", pady=(12, 0))
        self.include_sys = tk.BooleanVar(value=not bool(cfg.get("skip_system", True)))
        # 先摆右边的按钮再摆左边的勾选/提示：窄窗口下按钮不会被提示文字挤出边界
        ttk.Button(act, text="开始搜索", style="Primary.TButton", command=self._on_search).pack(
            side="right"
        )
        self.stop_btn = ttk.Button(
            act, text="停止", style="CardGhost.TButton", command=self._stop, state="disabled"
        )
        self.stop_btn.pack(side="right", padx=(0, 6))
        check(
            act, "包含系统目录（Windows / AppData，扫描更慢）", self.include_sys,
        ).pack(side="left")
        self.act_hint = theme.label(
            act, "不限时 · 边扫边出结果",
            bg=theme.CARD, fg=theme.FAINT, size=8,
        )
        self.act_hint.pack(side="left", padx=(14, 0))

        # ---- 结果卡
        res = self.card(expand=True, pady=(0, 14))
        bar = tk.Frame(res.body, bg=theme.CARD)
        bar.pack(fill="x", padx=14, pady=(12, 6))
        left = tk.Frame(bar, bg=theme.CARD)
        left.pack(side="left")
        ttk.Button(left, text="打开", style="CardGhost.TButton", command=self._open).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left, text="打开所在目录", style="CardGhost.TButton", command=self._open_dir).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left, text="重命名", style="CardGhost.TButton", command=self._rename).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left, text="移动到", style="CardGhost.TButton", command=self._move).pack(
            side="left", padx=(0, 4)
        )
        ttk.Button(left, text="删除选中", style="Danger.TButton", command=self._delete).pack(
            side="left", padx=(8, 0)
        )
        # 统计单独占一行：命中数/大小/耗时/上限提示都可能很长，挤在按钮右边会被裁掉
        self.summary = theme.label(res.body, "还没有搜索", bg=theme.CARD, fg=theme.MUTED, size=9)
        self.summary.configure(anchor="e")
        self.summary.pack(fill="x", padx=14, pady=(0, 8))

        tk.Frame(res.body, height=1, bg=theme.BORDER).pack(fill="x")

        self.table = TreeTable(
            res.body, COLS, checkable=False, height=8,
            empty_text="填好条件后点「开始搜索」；双击文档直接打开，右键可重命名/移动/删除",
            on_activate=self._activate,
        )
        self.table.pack(fill="both", expand=True)

        self.file_menu = FileActions(
            self,
            resolve=self._path_of,
            selected=lambda: [e.path for e in self._picked()],
            after=self._refresh_after_change,
        )
        self.file_menu.bind(self.table)
        self._sync_scope()

    # ------------------------------------------------------------ 范围
    def _sync_scope(self) -> None:
        mode = self.scope_var.get()
        self.drive_box.configure(state="readonly" if mode == "drive" else "disabled")

    def _mark_custom(self) -> None:
        """点了目录输入框就自动切到「自定义目录」，少一步操作。"""
        if self.scope_var.get() != "custom":
            self.scope_var.set("custom")
            self._sync_scope()

    def _browse(self) -> None:
        from tkinter import filedialog

        p = filedialog.askdirectory(
            initialdir=self.dir_var.get() or str(system_drive()), title="选择搜索目录"
        )
        if p:
            self.dir_var.set(p)
            self.scope_var.set("custom")
            self._sync_scope()

    def _roots(self) -> list[Path]:
        mode = self.scope_var.get()
        if mode == "all":
            return exist_drives()
        if mode == "custom":
            raw = self.dir_var.get().strip()
            return [Path(raw)] if raw else [system_drive()]
        return [Path(self.drive_var.get())]

    # ------------------------------------------------------------ 搜索
    def _on_search(self) -> None:
        roots = self._roots()
        alive = [p for p in roots if p.is_dir()]
        if not alive:
            self.warn("搜索范围里没有可访问的目录，请改用「自定义目录」。")
            return
        if len(alive) != len(roots):
            dead = "、".join(str(p) for p in roots if p not in alive)
            self._dead = dead
        else:
            self._dead = ""
        try:
            min_size = int(float(self.min_mb.get()) * 1024**2) if self.min_mb.get().strip() else 0
            days = float(self.days.get()) if self.days.get().strip() else 0
            limit = max(1, int(self.limit.get() or 2000))
        except ValueError:
            self.warn("「大于」「最近」「上限」需要填数字。")
            return

        self._save_cfg()
        self.stop_event.clear()
        self.stop_btn.configure(state="normal")
        self._stream.clear()
        self._overflow = 0
        self._hits = 0
        self._paint_at = 0.0
        self.table.clear()
        self.status("搜索中…（可随时点停止，结果边扫边出）")
        self.summary.configure(text="搜索中…")
        pat = self.pattern.get().strip()
        needle = self.content.get().strip()
        skip_sys = not self.include_sys.get()
        self.runner.run(
            lambda progress=None, should_stop=None: search_files(
                alive[0], pat, roots=alive, min_size=min_size, newer_days=days,
                limit=limit, budget_sec=0, content=needle, skip_system=skip_sys,
                on_progress=progress,
                on_batch=(lambda items: progress(hits=items)) if progress else None,
                should_stop=should_stop,
            ),
            on_done=self._after_search,
            on_progress=self._on_progress,
            on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _stop(self) -> None:
        self.stop_event.set()
        self.status("正在停止…")
        self.stop_btn.configure(state="disabled")

    def _on_progress(self, done: int = 0, total: int = 0, current: str = "",
                     elapsed: float = 0, hits=None) -> None:
        """扫描线程每批命中都会推过来；限流刷表，避免边扫边卡界面。"""
        if hits:
            self._hits += len(hits)
            self._stream.extend(hits)
        now = time.perf_counter()
        if self._stream and now - self._paint_at >= 0.2:
            self._flush_stream()
        rate = f" · {done / elapsed / 1000:.0f}k/s" if elapsed > 0.4 and done else ""
        self.app.set_progress(
            None, f"已扫描 {done:,} 个条目 · 命中 {self._hits:,} · 用时 {elapsed:.1f}s{rate}"
        )

    def _save_cfg(self) -> None:
        cfg = self.app.config
        cfg.set(self.cfg_section, "scope", self.scope_var.get())
        cfg.set(self.cfg_section, "drive", self.drive_var.get())
        cfg.set(self.cfg_section, "dir", self.dir_var.get())
        cfg.set(self.cfg_section, "pattern", self.pattern.get())
        cfg.set(self.cfg_section, "limit", self.limit.get())
        cfg.set(self.cfg_section, "min_mb", self.min_mb.get())
        cfg.set(self.cfg_section, "days", self.days.get())
        cfg.set(self.cfg_section, "content", self.content.get())
        cfg.set(self.cfg_section, "skip_system", not self.include_sys.get())

    def _flush_stream(self) -> None:
        self._paint_at = time.perf_counter()
        pending, self._stream = self._stream, []
        try:
            cap = max(1, int(self.limit.get() or 2000))
        except ValueError:
            cap = 2000
        room = max(0, cap - len(self.table.rows))
        for e in pending[:room]:
            self.table.add(self._row(e), len(self.table.rows))
        if len(pending) > room:
            self._overflow += len(pending) - room
        self.table._refresh_empty()
        extra = f"（另有 {self._overflow:,} 个未显示）" if self._overflow else ""
        self.summary.configure(text=f"搜索中… 已命中 {len(self.table.rows) + self._overflow:,} 个{extra}")

    def _after_search(self, result: SearchResult) -> None:
        self.stop_btn.configure(state="disabled")
        self.last = result
        self._stream.clear()
        self._hits = len(result.entries)
        self.results = list(result.entries)
        self._render(result.entries)
        total = sum(e.size for e in result.entries)
        parts = [f"命中 {len(result.entries)} 个", human_size(total), f"用时 {result.elapsed:.2f}s"]
        if result.timed_out:
            parts.append("达到时间上限，结果可能不全")
        elif result.hit_limit:
            parts.append("已到结果上限，可调大「结果上限」")
        if getattr(self, "_dead", ""):
            parts.append(f"跳过无法访问的盘：{self._dead}")
        self.summary.configure(text=" · ".join(parts))
        head = "已停止" if result.cancelled else "搜索完成"
        if result.hit_limit:
            tail = f"命中已达上限 {len(result.entries)} 个 · 用时 {result.elapsed:.2f}s"
        else:
            tail = f"命中 {len(result.entries)} 个 · 扫了 {result.scanned:,} 个条目 · 用时 {result.elapsed:.2f}s（不限时）"
        self.app.set_progress(None, "")
        self.status(f"{head}：{tail}")

    def _row(self, e: Entry) -> Row:
        return Row(
            {
                "name": e.path.name,
                "size": human_size(e.size) if not e.is_dir else "",
                "mtime": time.strftime("%Y-%m-%d %H:%M", time.localtime(e.mtime)) if e.mtime else "",
                "dir": str(e.path.parent),
            },
            data=e,
            numeric={"size": float(e.size)},
        )

    def _render(self, entries: list[Entry]) -> None:
        self.table.set_rows([self._row(e) for e in entries])

    # ------------------------------------------------------------ 操作
    def _path_of(self, iid: str) -> Path | None:
        row = self.table.row_of(iid)
        if row and isinstance(row.data, Entry):
            return row.data.path
        return None

    def _picked(self) -> list[Entry]:
        return [r.data for r in self.table.selected() if isinstance(r.data, Entry)]

    def _first_path(self) -> Path | None:
        picked = self._picked()
        return picked[0].path if picked else None

    def _activate(self, iid: str) -> None:
        """双击：目录进去、文档打开、其他类型在资源管理器里定位。"""
        path = self._path_of(iid)
        if path is None:
            return
        try:
            if path.is_dir() or can_open_file(path):
                open_file(path)
            else:
                reveal(path)
        except OSError as exc:
            self.warn(f"打不开：\n{path}\n\n{exc}")

    def _open(self) -> None:
        path = self._first_path()
        if path is None:
            self.info("请先选中一个文件。")
            return
        self._activate(self.table.tree.selection()[0])

    def _open_dir(self) -> None:
        path = self._first_path()
        if path is None:
            self.info("请先选中一个文件。")
            return
        target = path if path.is_dir() else path.parent
        os.startfile(str(target))  # noqa: S606

    def _rename(self) -> None:
        path = self._first_path()
        if path is None:
            self.info("请先选中一个文件。")
            return
        self.file_menu.rename(path)

    def _move(self) -> None:
        path = self._first_path()
        if path is None:
            self.info("请先选中一个文件。")
            return
        self.file_menu.move(path)

    def _delete(self) -> None:
        paths = [p.path for p in self._picked()]
        if not paths:
            self.info("请先选中要删除的文件。")
            return
        self.file_menu.delete(paths)

    def _refresh_after_change(self) -> None:
        """重命名/移动/删除后：把消失的结果剔掉，重新渲染并更新统计。"""
        alive = [e for e in self.results if isinstance(e, Entry) and e.path.exists()]
        self.results = alive
        self._render(alive)
        total = sum(e.size for e in alive)
        self.summary.configure(text=f"命中 {len(alive)} 个 · {human_size(total)}")

    def _on_err(self, exc: BaseException) -> None:
        self.status("搜索失败")
        self.error(f"{type(exc).__name__}: {exc}")

    def on_show(self) -> None:
        self._sync_scope()
