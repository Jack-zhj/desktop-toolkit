"""程序卸载 —— 读注册表，不依赖 wmic；卸载后自动清注册表残留并删除安装目录。"""
from __future__ import annotations

import time
import tkinter as tk
from tkinter import ttk

from ...core import uninstaller
from ...core.models import InstalledApp
from ...core.uninstaller import CleanupPlan, CleanupReport
from ...paths import human_size
from ...services import sysinfo
from .. import theme
from ..base import BaseTab
from ..fileops import popup
from ..widgets import Row, TreeTable, form_label

COLS = [
    ("name", "程序名称", 330, "w"),
    ("version", "版本", 110, "center"),
    ("publisher", "发布者", 190, "w"),
    ("size", "占用", 96, "e"),
    ("location", "安装位置", 400, "w"),
]

UNINSTALL_TIMEOUT = 300.0   # 等用户在卸载向导里点完的上限（秒）


class InstallTab(BaseTab):
    title = "程序卸载"
    key = "installs"
    subtitle = "卸载会等卸载程序结束后，删除安装目录并清理注册表残留；右键可只卸载或只清残留。"

    def build(self) -> None:
        self.apps: list[InstalledApp] = []
        self._last_report: CleanupReport | None = None

        self.page_header()
        card = self.card(expand=True, pady=(0, 14))

        bar = tk.Frame(card.body, bg=theme.CARD)
        bar.pack(fill="x", padx=16, pady=(12, 8))
        left = tk.Frame(bar, bg=theme.CARD)
        left.pack(side="left")
        self.btn_un = ttk.Button(
            left, text="卸载并清理", style="Danger.TButton", command=self._uninstall, state="disabled"
        )
        self.btn_un.pack(side="left", padx=(0, 8))
        self.btn_loc = ttk.Button(
            left, text="打开安装位置", style="CardGhost.TButton", command=self._open_loc, state="disabled"
        )
        self.btn_loc.pack(side="left", padx=(0, 8))
        ttk.Button(left, text="刷新列表", style="CardGhost.TButton", command=self._load).pack(side="left")

        self.summary = theme.label(bar, "", bg=theme.CARD, fg=theme.MUTED, size=9)
        self.summary.pack(side="right")

        # 筛选独占一行，避免和按钮抢宽度
        flt = tk.Frame(card.body, bg=theme.CARD)
        flt.pack(fill="x", padx=16, pady=(0, 10))
        form_label(flt, "筛选", width=46).pack(side="left", padx=(0, 10))
        self.filter_var = tk.StringVar()
        ttk.Entry(flt, textvariable=self.filter_var).pack(side="left", fill="x", expand=True)
        theme.label(
            flt, "按名称 / 版本 / 发布者过滤", bg=theme.CARD, fg=theme.FAINT, size=8
        ).pack(side="left", padx=(12, 0))
        self.filter_var.trace_add("write", lambda *_: self._apply_filter())

        tk.Frame(card.body, height=1, bg=theme.BORDER).pack(fill="x")

        foot = tk.Frame(card.body, bg=theme.CARD)
        foot.pack(fill="x", side="bottom", padx=16, pady=(6, 10))
        theme.label(
            foot,
            "卸载结束后会删除安装目录、清理注册表残留（需管理员权限时会询问）。",
            bg=theme.CARD, fg=theme.FAINT, size=8,
        ).pack(side="left")

        self.table = TreeTable(
            card.body, COLS, checkable=False, height=8,
            empty_text="点「刷新列表」读取已安装程序",
            on_select=self._on_select,
            on_activate=lambda iid: self._open_loc(),
        )
        self.table.pack(fill="both", expand=True)
        self.table.on_context = self._on_context

    # ------------------------------------------------------------ 右键
    def _on_context(self, iid: str, event) -> None:
        row = self.table.row_of(iid)
        app_ = row.data if row and isinstance(row.data, InstalledApp) else None
        if not app_:
            return
        items = []
        if app_.uninstall:
            items.append(("卸载并清理残留", self._uninstall))
            items.append(("仅运行卸载程序", self._uninstall_only))
        else:
            items.append(("没有卸载命令，只清理残留", self._clean_only))
        items.append(("清理残留（安装目录 + 注册表）", self._clean_only))
        items.append(None)
        items.append(("打开安装位置", self._open_loc))
        items.append(("复制安装路径", lambda: self._copy_loc(app_)))
        popup(self, event, items)

    def _copy_loc(self, app_) -> None:
        target = app_.location or app_.name
        self.app.root.clipboard_clear()
        self.app.root.clipboard_append(target)
        self.status("已复制安装路径" if app_.location else "该程序没有记录安装路径，已复制名称")

    # ------------------------------------------------------------ 数据
    def _load(self) -> None:
        self.status("正在读取已安装程序…")
        self.summary.configure(text="读取中…")
        self.runner.run(
            lambda progress=None, should_stop=None: sysinfo.list_installed_apps(),
            on_done=self._after_load,
            on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _after_load(self, apps: list[InstalledApp]) -> None:
        self.apps = apps
        self._apply_filter()
        self.status(f"共 {len(apps)} 个已安装程序")

    def _apply_filter(self) -> None:
        kw = self.filter_var.get().strip().lower()
        rows: list[Row] = []
        for a in self.apps:
            if kw and kw not in f"{a.name} {a.publisher} {a.version}".lower():
                continue
            rows.append(
                Row(
                    {
                        "name": a.name,
                        "version": a.version,
                        "publisher": a.publisher,
                        "size": human_size(a.size_kb * 1024) if a.size_kb else "",
                        "location": a.location or "—",
                    },
                    data=a,
                    numeric={"size": float(a.size_kb)},
                )
            )
        self.table.set_rows(rows)
        self.summary.configure(text=f"{len(rows)} / {len(self.apps)}")

    def _on_select(self, _sel: list[str]) -> None:
        has = bool(self.table.selected())
        self.btn_un.configure(state="normal" if has else "disabled")
        self.btn_loc.configure(state="normal" if has else "disabled")

    # ------------------------------------------------------------ 选中项
    def _selected_app(self) -> InstalledApp | None:
        sel = self.table.selected()
        if not sel:
            return None
        data = sel[0].data
        return data if isinstance(data, InstalledApp) else None

    # ------------------------------------------------------------ 计划文案
    def _plan_detail(self, app_: InstalledApp, plan: CleanupPlan, *, run_setup: bool) -> str:
        lines: list[str] = []
        if run_setup:
            lines.append("① 启动卸载程序（如弹出向导，请按提示完成）")
            lines.append(f"    {app_.uninstall}")
            lines.append("")
            lines.append("② 卸载程序退出后，删除安装目录：")
        else:
            lines.append("① 删除安装目录：")

        if plan.dir_targets:
            for d in plan.dir_targets:
                lines.append(f"    · {d.path}（{human_size(d.size)}）")
        else:
            lines.append("    · 没有可安全删除的安装目录")

        for d in plan.dir_skipped:
            lines.append(f"    × 已跳过 {d.path}：{d.skip}")

        lines.append("")
        tag = "③" if run_setup else "②"
        if plan.regs:
            lines.append(f"{tag} 清理注册表残留 {len(plan.regs)} 项")
            for r in plan.regs[:6]:
                lines.append(f"    · [{r.reason}] {r.display}")
            if len(plan.regs) > 6:
                lines.append(f"    · …… 另有 {len(plan.regs) - 6} 项")
        else:
            lines.append(f"{tag} 没有发现注册表残留")
        return "\n".join(lines)

    # ------------------------------------------------------------ 卸载
    def _uninstall(self) -> None:
        self._start(run_setup=True, cleanup=True)

    def _uninstall_only(self) -> None:
        self._start(run_setup=True, cleanup=False)

    def _clean_only(self) -> None:
        self._start(run_setup=False, cleanup=True)

    def _start(self, *, run_setup: bool, cleanup: bool) -> None:
        app_ = self._selected_app()
        if not app_:
            self.info("请先选中一个程序。")
            return
        if run_setup and not app_.uninstall:
            if not self.confirm(
                "没有卸载命令",
                f"「{app_.name}」在注册表里没有 UninstallString，无法自动运行卸载程序。\n\n"
                "是否只清理它的安装目录和注册表残留？",
                danger=True,
            ):
                return
            run_setup = False

        if not cleanup:
            if not self.confirm(
                "确认卸载",
                f"将启动「{app_.name}」的卸载程序：\n\n{app_.uninstall}\n\n"
                "本次只运行卸载程序，不自动删除安装目录和注册表。",
                danger=True,
            ):
                return
            self._launch(app_, None, run_setup=True, cleanup=False)
            return

        self.status("正在分析残留（安装目录 / 注册表）…")
        self.runner.run(
            lambda progress=None, should_stop=None: uninstaller.make_plan(app_, on_progress=progress),
            on_done=lambda plan: self._confirm_and_run(app_, plan, run_setup=run_setup),
            on_error=self._on_err,
            on_progress=self.progress,
            stop_event=self.stop_event,
        )

    def _confirm_and_run(self, app_: InstalledApp, plan: CleanupPlan, *, run_setup: bool) -> None:
        if plan.empty:
            if not self.confirm(
                "没有可清理的残留",
                "没有发现可清理的安装目录或注册表残留。\n\n只运行卸载程序吗？",
                danger=True,
            ):
                self.status("已取消")
                return
        title = "确认卸载并清理" if run_setup else "确认清理残留"
        head = (
            f"「{app_.name}」将执行以下操作，删除后不可恢复：\n\n" if run_setup
            else f"将清理「{app_.name}」的残留，删除后不可恢复：\n\n"
        )
        if not self.confirm(title, head + self._plan_detail(app_, plan, run_setup=run_setup), danger=True):
            self.status("已取消")
            return
        self._launch(app_, plan, run_setup=run_setup, cleanup=True)

    def _launch(
        self, app_: InstalledApp, plan: CleanupPlan | None, *, run_setup: bool, cleanup: bool
    ) -> None:
        self.status("卸载中，请勿关闭程序…")
        self.btn_un.configure(state="disabled")

        def task(progress=None, should_stop=None):
            out: dict = {"msg": "", "wait": "", "report": None, "aborted_wait": False}
            if run_setup:
                proc, msg, exe = sysinfo.start_uninstall(app_.uninstall)
                out["msg"] = msg
                if progress:
                    progress(done=0, total=0, current="等待卸载程序结束…")
                if proc is None and ("失败" in msg or "取消" in msg):
                    return out
                finished, wmsg = sysinfo.wait_uninstall(
                    proc, exe, timeout=UNINSTALL_TIMEOUT, should_stop=should_stop
                )
                out["wait"] = wmsg
                if not finished:
                    out["aborted_wait"] = True
                    return out
                time.sleep(0.8)   # 给卸载程序收尾、释放句柄

            if cleanup:
                # 重新扫描：卸载程序可能已经删掉一部分
                fresh = uninstaller.make_plan(app_)
                out["report"] = uninstaller.apply_plan(
                    fresh, on_progress=progress, should_stop=should_stop
                )
            return out

        self.runner.run(
            task,
            on_done=self._after_uninstall,
            on_error=self._on_err,
            on_progress=self.progress,
            stop_event=self.stop_event,
        )

    # ------------------------------------------------------------ 结果
    def _after_uninstall(self, out: dict) -> None:
        self.app.set_progress(None, "")
        self.btn_un.configure(state="normal" if self.table.selected() else "disabled")

        if out.get("aborted_wait"):
            self.status("卸载程序仍在运行，已跳过自动清理")
            self.warn(
                "卸载程序还没有退出，为避免文件被占用，这次没有自动清理。\n\n"
                f"{out.get('wait', '')}\n\n"
                "关闭卸载向导后，右键该程序选择「清理残留（安装目录 + 注册表）」即可补上。"
            )
            self._load()
            return

        report: CleanupReport | None = out.get("report")
        if report is None:
            msg = out.get("msg") or "已启动卸载程序"
            self.status(msg)
            if any(word in msg for word in ("失败", "取消")):
                self.warn(f"{msg}\n\n卸载程序没有启动成功，本次没有删除任何文件。")
            self._load()
            return

        self._last_report = report
        self.status(report.summary())
        self._show_report(report, out.get("msg", ""), out.get("wait", ""))

        if report.need_admin:
            need = len(report.need_admin_dirs) + len(report.need_admin_regs)
            if self.confirm(
                "需要管理员权限",
                f"还有 {need} 项因权限不足没有删掉（多在 Program Files / HKLM 下）。\n\n"
                "要不要以管理员身份再清理一次？会弹出 UAC 授权窗口。",
            ):
                self._elevate(report)

        self._load()

    def _show_report(self, report: CleanupReport, msg: str, wait: str) -> None:
        lines: list[str] = []
        if msg:
            lines.append(msg)
        if wait:
            lines.append(wait)
        lines.append("")

        for p in report.dirs_removed:
            lines.append(f"· 已删除目录：{p}")
        if report.dirs_removed:
            lines.append(f"  合计释放 {human_size(report.freed)}")
        if report.killed:
            lines.append(f"· 结束占用进程：{'、'.join(report.killed[:5])}")
        if report.reg_deleted:
            lines.append(f"· 已清理注册表 {len(report.reg_deleted)} 项：")
            for item in report.reg_deleted[:6]:
                lines.append(f"    {item}")
            if len(report.reg_deleted) > 6:
                lines.append(f"    …… 另有 {len(report.reg_deleted) - 6} 项")
        if report.reg_missing:
            lines.append(f"· {len(report.reg_missing)} 项注册表已不存在（无需处理）")

        for p, why in report.dirs_skipped:
            lines.append(f"· 已跳过：{p}\n   原因：{why}")
        for p, err in report.dirs_failed:
            lines.append(f"· 删除失败：{p}\n   {err}")
        for item, err in report.reg_failed:
            lines.append(f"· 注册表删除失败：{item}\n   {err}")
        for p in report.need_admin_dirs:
            lines.append(f"· 需要管理员权限（目录）：{p}")
        for t in report.need_admin_regs:
            lines.append(f"· 需要管理员权限（注册表）：{t.display}")

        if not report.dirs_removed and not report.reg_deleted and not report.has_failures:
            lines.append("没有需要清理的残留，卸载程序已经处理干净了。")

        text = "\n".join(lines)
        if report.has_failures:
            self.warn(text, title="卸载完成（有残留未清理）")
        else:
            self.info(text, title="卸载完成")

    # ------------------------------------------------------------ 提权
    def _elevate(self, report: CleanupReport) -> None:
        job = uninstaller.build_job(report)
        self.status("正在请求管理员权限…")

        def task(progress=None, should_stop=None):
            return uninstaller.run_elevated(job)

        self.runner.run(
            task,
            on_done=self._after_elevate,
            on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _after_elevate(self, result) -> None:
        ok, msg, data = result
        if not ok or not data:
            self.status(msg)
            self.warn(f"{msg}\n\n可稍后以管理员身份重新运行本程序再清理。")
            return

        dirs_ok = [d for d in data.get("dirs", []) if d.get("ok")]
        dirs_bad = [d for d in data.get("dirs", []) if not d.get("ok")]
        regs_ok = [r for r in data.get("regs", []) if r.get("ok")]
        regs_bad = [r for r in data.get("regs", []) if not r.get("ok")]
        freed = sum(int(d.get("size") or 0) for d in dirs_ok)

        lines = [msg]
        if dirs_ok:
            lines.append(f"· 管理员权限下删除目录 {len(dirs_ok)} 个，释放 {human_size(freed)}")
        if regs_ok:
            lines.append(f"· 清理注册表 {len(regs_ok)} 项")
        for d in dirs_bad:
            lines.append(f"· 仍未删掉：{d.get('path')}\n   {d.get('error')}")
        for r in regs_bad:
            lines.append(f"· 仍未删掉：{r.get('label')}\\{r.get('path')}\n   {r.get('error')}")
        text = "\n".join(lines)
        if dirs_bad or regs_bad:
            self.warn(text, title="管理员清理结果")
        else:
            self.info(text, title="管理员清理完成")
        self.status("管理员清理完成" if not (dirs_bad or regs_bad) else "部分项目仍未清理")
        self._load()

    # ------------------------------------------------------------ 其他
    def _open_loc(self) -> None:
        app_ = self._selected_app()
        if not app_:
            self.info("请先选中一个程序。")
            return
        ok, msg = sysinfo.reveal_app(app_)
        self.status(msg)
        if not ok:
            self.warn(msg)

    def on_show(self) -> None:
        if not self.apps:
            self._load()

    def _on_err(self, exc: BaseException) -> None:
        self.app.set_progress(None, "")
        self.status("操作失败")
        self.error(f"{type(exc).__name__}: {exc}")
