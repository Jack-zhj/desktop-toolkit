"""桌面整理 —— 把桌面/下载文件夹按类型归档，支持预览、勾选、撤销、右键操作。

界面结构：页头 → 设置卡 → 结果卡（工具条 + 表格）。
"""
from __future__ import annotations

import tempfile
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from ...core.models import OrganizeAction
from ...core.organizer import OrganizeOptions, Organizer, latest_journal
from ...paths import desktop_dir, human_size
from .. import theme
from ..base import BaseTab
from ..fileops import FileActions, can_open_file, open_file, reveal
from ..widgets import PathRow, Row, TreeTable, check, form_label, section_title

COLS = [
    ("name", "名称", 280, "w"),
    ("cat", "类别", 80, "center"),
    ("size", "大小", 88, "e"),
    ("mtime", "修改日期", 100, "center"),
    ("dst", "去处 / 保留原因", 470, "w"),
]


class OrganizeTab(BaseTab):
    title = "桌面整理"
    key = "organize"
    # 桌面整理预览的是“计划”，右键只做查看；下载整理则允许直接改名/移动/删除
    allow_file_edit = False
    subtitle = "把散落在桌面的文件按类型收进「桌面整理」文件夹，执行前可预览、执行后可撤销；右键可打开位置。"
    cfg_section = "organizer"

    def default_root(self) -> Path:
        return desktop_dir()

    def default_sub(self) -> str:
        return "桌面整理"

    def _pick_target(self, saved: str | None, root_default: str) -> str:
        """配置里的目标目录若已失效（临时目录 / 被删除）就回退到默认位置。

        避免上次测试或临时选择把「收纳到」永久指向 %TEMP%。
        """
        fallback = str(Path(root_default) / self.default_sub())
        if not saved:
            return fallback
        p = Path(saved)
        try:
            tmp = Path(tempfile.gettempdir()).resolve()
            if tmp in p.resolve().parents or p.resolve() == tmp:
                return fallback
        except OSError:
            return fallback
        # 目标不存在时，只要父目录还在就沿用（用户可能想新建），否则回退
        if not p.parent.is_dir():
            return fallback
        return saved

    # ------------------------------------------------------------ 界面
    def build(self) -> None:
        self.actions: list[OrganizeAction] = []
        cfg = self.app.config.section(self.cfg_section)
        root_default = str(cfg.get("source_root") or self.default_root())
        self._target_custom = bool(cfg.get("target_root"))

        self.page_header(self.title, self.subtitle)

        # ---- 设置卡：分「整理位置 / 整理方式」两小节，留白统一 16px
        card = self.card(expand=False)
        body = card.body

        top = tk.Frame(body, bg=theme.CARD)
        top.pack(fill="x", padx=16, pady=(14, 14))
        section_title(top, "整理位置").pack(anchor="w", pady=(0, 8))

        self.root_row = PathRow(top, "源目录", root_default, mode="dir")
        self.root_row.pack(fill="x", pady=(0, 10))
        self.root_row.var.trace_add("write", lambda *_: self._sync_target())

        target = self._pick_target(cfg.get("target_root"), root_default)
        self.target_row = PathRow(top, "收纳到", target, mode="dir")
        self.target_row.pack(fill="x")
        self.target_row.var.trace_add("write", lambda *_: setattr(self, "_target_custom", True))

        tk.Frame(body, height=1, bg=theme.BORDER).pack(fill="x")

        opts = tk.Frame(body, bg=theme.CARD)
        opts.pack(fill="x", padx=16, pady=(12, 14))
        section_title(opts, "整理方式").pack(anchor="w", pady=(0, 8))

        # 第一行：方式 / 保留最近。放在一行里但给足间距，窗口拉窄也不会互相压字。
        line1 = tk.Frame(opts, bg=theme.CARD)
        line1.pack(fill="x")
        form_label(line1, "方式", width=46).pack(side="left", padx=(0, 10))
        self.mode_var = tk.StringVar(value="移动" if cfg.get("mode", "move") == "move" else "复制")
        ttk.Combobox(
            line1, textvariable=self.mode_var, values=["移动", "复制"], width=7,
            state="readonly", height=2,
        ).pack(side="left", padx=(0, 28))

        form_label(line1, "保留最近", width=62).pack(side="left", padx=(0, 10))
        self.recent_var = tk.IntVar(value=int(cfg.get("keep_recent_days", 0) or 0))
        ttk.Spinbox(line1, from_=0, to=365, width=5, textvariable=self.recent_var).pack(side="left")
        theme.label(line1, "天内改动过的文件", bg=theme.CARD, fg=theme.MUTED, size=9).pack(
            side="left", padx=(8, 0)
        )

        # 第二行：三个开关，单独一行，勾选框之间留 22px
        line2 = tk.Frame(opts, bg=theme.CARD)
        line2.pack(fill="x", pady=(12, 0))
        self.keep_lnk = tk.BooleanVar(value=bool(cfg.get("keep_shortcuts", True)))
        check(line2, "快捷方式留在桌面", self.keep_lnk).pack(side="left", padx=(0, 22))
        self.group_var = tk.BooleanVar(value=bool(cfg.get("group_by_category", True)))
        check(line2, "按类型分文件夹", self.group_var).pack(side="left", padx=(0, 22))
        self.inc_dirs = tk.BooleanVar(value=bool(cfg.get("include_folders", False)))
        check(line2, "文件夹也整理", self.inc_dirs).pack(side="left")

        # ---- 结果卡
        result = self.card(expand=True, pady=(10, 14))
        bar = tk.Frame(result.body, bg=theme.CARD)
        bar.pack(fill="x", padx=14, pady=(12, 10))
        left = tk.Frame(bar, bg=theme.CARD)
        left.pack(side="left")
        self.btn_preview = ttk.Button(left, text="预览方案", command=self._on_preview)
        self.btn_preview.pack(side="left", padx=(0, 8))
        self.btn_run = ttk.Button(left, text="开始整理", style="Primary.TButton", command=self._on_run)
        self.btn_run.pack(side="left", padx=(0, 8))
        self.btn_undo = ttk.Button(left, text="撤销上次整理", command=self._on_undo)
        self.btn_undo.pack(side="left", padx=(0, 8))
        ttk.Button(left, text="打开收纳目录", style="CardGhost.TButton", command=self._open_target).pack(
            side="left", padx=(4, 0)
        )

        tk.Frame(result.body, height=1, bg=theme.BORDER).pack(fill="x")

        foot = tk.Frame(result.body, bg=theme.CARD)
        foot.pack(fill="x", side="bottom", padx=14, pady=(6, 10))
        # 统计放在底部右侧：工具条按钮多，一行挤不下时会被右边界切掉半句
        self.summary = theme.label(foot, "尚未生成方案", bg=theme.CARD, fg=theme.MUTED, size=9)
        self.summary.pack(side="right")
        ttk.Button(foot, text="全选", style="CardGhost.TButton",
                   command=lambda: self.table.set_all(True)).pack(side="left")
        ttk.Button(foot, text="全不选", style="CardGhost.TButton",
                   command=lambda: self.table.set_all(False)).pack(side="left", padx=(6, 0))
        theme.label(
            foot, "未勾选的条目不会被移动。",
            bg=theme.CARD, fg=theme.FAINT, size=8,
        ).pack(side="left", padx=12)

        self.table = TreeTable(
            result.body, COLS, checkable=True, height=8,
            empty_text="点「预览方案」看整理前后差别，确认无误再点「开始整理」；右键可打开文件位置",
            on_activate=self._activate,
        )
        self.table.pack(fill="both", expand=True)

        # 预览表里的每一行都是真实文件：右键可打开位置、复制路径
        edit = self.allow_file_edit
        self.file_menu = FileActions(
            self,
            resolve=self._path_of,
            after=self._after_file_change if edit else (lambda: None),
            allow_rename=edit,
            allow_move=edit,
            allow_delete=edit,
        )
        self.file_menu.bind(self.table)

        self._refresh_undo_state()

    # ------------------------------------------------------------ 文件定位
    def _path_of(self, iid: str) -> Path | None:
        row = self.table.row_of(iid)
        if row and isinstance(row.data, OrganizeAction):
            return row.data.src
        return None

    def _after_file_change(self) -> None:
        """下载整理里改过文件后，重新生成方案，避免表格停留在旧状态。"""
        self._on_preview()

    def _activate(self, iid: str) -> None:
        path = self._path_of(iid)
        if path is None:
            return
        try:
            (open_file if (path.is_dir() or can_open_file(path)) else reveal)(path)
        except OSError as exc:
            self.warn(f"打不开：\n{path}\n\n{exc}")

    # ------------------------------------------------------------ 选项
    def _sync_target(self) -> None:
        if self._target_custom:
            return
        self.target_row.set(str(Path(self.root_row.get()) / self.default_sub()))

    def _opts(self) -> OrganizeOptions:
        root = Path(self.root_row.get() or self.default_root())
        target = Path(self.target_row.get() or (root / self.default_sub()))
        return OrganizeOptions(
            root=root,
            target_root=target,
            mode="move" if self.mode_var.get() == "移动" else "copy",
            group_by_category=self.group_var.get(),
            keep_shortcuts=self.keep_lnk.get(),
            keep_recent_days=int(self.recent_var.get() or 0),
            include_folders=self.inc_dirs.get(),
        )

    def _persist(self, opt: OrganizeOptions) -> None:
        cfg = opt.to_config()
        self.app.config.set(self.cfg_section, "source_root", str(opt.root))
        for k, v in cfg.items():
            self.app.config.set(self.cfg_section, k, v)
        self.app.config.save()

    # ------------------------------------------------------------ 预览
    def _on_preview(self) -> None:
        opt = self._opts()
        if not Path(opt.root).is_dir():
            self.warn(f"源目录不存在：\n{opt.root}")
            return
        self._persist(opt)
        self.stop_event.clear()
        self.status("正在生成方案…")
        self.summary.configure(text="正在读取…")
        org = Organizer(opt)
        self.runner.run(
            lambda progress=None, should_stop=None: org.plan(
                on_progress=progress, should_stop=should_stop
            ),
            on_done=self._after_plan,
            on_progress=self._on_prog,
            on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _after_plan(self, actions: list[OrganizeAction]) -> None:
        self.actions = actions
        rows: list[Row] = []
        for a in actions:
            if a.is_skip:
                rows.append(
                    Row(
                        {"name": a.src.name, "cat": a.category, "size": "",
                         "mtime": _mtime(a.src), "dst": f"保留：{a.reason}"},
                        data=a, checked=False, tags=("muted",),
                    )
                )
            else:
                rows.append(
                    Row(
                        {"name": a.src.name, "cat": a.category, "size": human_size(a.size),
                         "mtime": _mtime(a.src), "dst": str(a.dst)},
                        data=a, checked=True, numeric={"size": float(a.size)},
                    )
                )
        self.table.set_rows(rows)
        todo = [a for a in actions if not a.is_skip]
        total = sum(a.size for a in todo)
        if todo:
            self.summary.configure(
                text=f"待整理 {len(todo)} 项 · {human_size(total)} · 保留 {len(actions) - len(todo)} 项"
            )
            self.status(f"方案已生成：{len(todo)} 项待整理，确认后点「开始整理」")
        else:
            self.summary.configure(text="没有需要整理的文件")
            self.status("这里已经很整齐了")

    # ------------------------------------------------------------ 执行
    def _on_run(self) -> None:
        opt = self._opts()
        if not Path(opt.root).is_dir():
            self.warn(f"源目录不存在：\n{opt.root}")
            return
        self._persist(opt)

        rows = self.table.all_rows()
        if rows:
            for r in rows:
                if isinstance(r.data, OrganizeAction):
                    r.data.chosen = r.checked
            planned = [r.data for r in rows if isinstance(r.data, OrganizeAction)]
            todo = [a for a in planned if a.chosen and not a.is_skip]
            if not todo:
                self.info("没有勾选任何文件。")
                return
            size = sum(a.size for a in todo)
            if not self.confirm(
                "确认整理",
                f"将把 {len(todo)} 个文件（{human_size(size)}）"
                f"{'移动' if opt.mode == 'move' else '复制'}到：\n{opt.target_root}\n\n"
                "完成后可用「撤销上次整理」还原。",
            ):
                return
        else:
            planned = None
            if not self.confirm(
                "确认整理", f"还没预览，将直接把整目录的文件整理到：\n{opt.target_root}\n\n继续吗？"
            ):
                return

        org = Organizer(opt)
        self.stop_event.clear()
        self.status("正在整理…")
        self.btn_run.configure(state="disabled")

        def task(progress=None, should_stop=None):
            acts = planned if planned is not None else org.plan(
                on_progress=progress, should_stop=should_stop
            )
            return org.execute(acts, on_progress=progress, should_stop=should_stop)

        self.runner.run(
            task, on_done=self._after_run, on_progress=self._on_prog, on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _after_run(self, result) -> None:
        self.btn_run.configure(state="normal")
        msg = f"已整理 {len(result.moved)} 项 · {human_size(result.total_size)}"
        if result.failed:
            msg += f" · 失败 {len(result.failed)} 项"
        self.summary.configure(text=msg)
        self.status(msg + "，可点「撤销上次整理」还原")
        self._refresh_undo_state()
        self.table.clear()
        self.table.set_empty_text("整理完成。想再看一遍？点「预览方案」重新生成。")
        self.actions = []
        if result.failed:
            detail = "\n".join(f"{p.name}: {e}" for p, e in result.failed[:6])
            self.warn(f"{len(result.failed)} 个文件没能移动（多为被占用）：\n\n{detail}")
        if result.journal:
            self.app.config.set("ui", "last_organize_journal", str(result.journal))

    # ------------------------------------------------------------ 撤销
    def _refresh_undo_state(self) -> None:
        j = latest_journal()
        if j:
            self.btn_undo.configure(state="normal")
            self._undo_hint = j
        else:
            self.btn_undo.configure(state="disabled")

    def _on_undo(self) -> None:
        j = latest_journal()
        if not j:
            self.info("没有可撤销的整理记录。")
            return
        try:
            import json

            data = json.loads(Path(j).read_text("utf-8"))
            n = len(data.get("items", []))
        except Exception:  # noqa: BLE001
            n = 0
        if not self.confirm("撤销整理", f"将把 {n} 个文件移回原位置。\n时间：{j.stem}\n\n继续吗？"):
            return
        self.status("正在撤销…")

        def task(progress=None, should_stop=None):
            return Organizer.undo(j)

        self.runner.run(task, on_done=self._after_undo, on_error=self._on_err, stop_event=self.stop_event)

    def _after_undo(self, res) -> None:
        ok, failed = res
        self.status(f"已还原 {ok} 个文件" + (f"，{len(failed)} 个失败" if failed else ""))
        if failed:
            self.warn("\n".join(f"{p.name}: {e}" for p, e in failed[:8]))
        self._on_preview()

    # ------------------------------------------------------------ 其他
    def _open_target(self) -> None:
        import os

        p = Path(self.target_row.get())
        if p.is_dir():
            os.startfile(str(p))  # noqa: S606
        else:
            self.warn(f"目录还不存在，整理后会自动创建：\n{p}")

    def _on_prog(self, done: int = 0, total: int = 0, current: str = "") -> None:
        self.progress(done, total, current)

    def _on_err(self, exc: BaseException) -> None:
        self.btn_run.configure(state="normal")
        self.status("整理失败")
        self.error(f"{type(exc).__name__}: {exc}")

    def on_show(self) -> None:
        self._refresh_undo_state()


def _mtime(p: Path) -> str:
    try:
        return time.strftime("%Y-%m-%d", time.localtime(p.stat().st_mtime))
    except OSError:
        return ""
