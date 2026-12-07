"""文件操作 —— 打开 / 定位 / 重命名 / 移动 / 删除 + 统一右键菜单。

设计要求（对应这轮反馈）：
1. 所有表格里的文件都能右键「打开所在目录」，文档类还能直接打开；
2. 右键还能重命名、移动、删除（走回收站，不是直接抹掉）；
3. 删除/移动这类可能耗时的动作交给 TaskRunner，绝不卡住界面。

菜单用原生 tk.Menu 但按主题重绘，避免和 ttk 的 clam 主题打架。
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, simpledialog

from ..core.safe_delete import delete_path
from . import theme

# 可以直接双击打开的“文档类”扩展名（含常见图片/音视频，双击即用默认程序打开）
DOC_EXTS = frozenset(
    """.txt .md .markdown .rtf .log .csv .tsv
    .pdf .doc .docx .dot .dotx .wps .wpt .odt .ott
    .xls .xlsx .xlsm .xlt .et .ods .numbers
    .ppt .pptx .pps .pot .dps .odp .key
    .epub .mobi .azw3 .djvu
    .html .htm .mht .xml .json .yaml .yml .ini .cfg .conf
    .py .js .ts .java .c .h .cpp .cs .go .rs .php .sql .sh .ps1 .bat .cmd
    .jpg .jpeg .png .gif .bmp .webp .svg .ico .tif .tiff .heic
    .mp3 .wav .flac .aac .m4a .mp4 .mkv .avi .mov .wmv .flv"""
    .replace("\n", " ")
    .split()
)

OPENABLE_EXTS = DOC_EXTS | {
    ".zip", ".rar", ".7z", ".tar", ".gz", ".iso", ".exe", ".msi", ".apk",
}


def can_open_file(path: Path) -> bool:
    """双击/「打开」是否安全：只放行文档、媒体和压缩包，避免误触可执行文件。"""
    return path.suffix.lower() in OPENABLE_EXTS


def invalid_name_reason(name: str) -> str:
    """Windows 文件名合法性检查，返回空串表示可用。"""
    if not name or not name.strip():
        return "文件名不能为空"
    if name.strip() in {".", ".."}:
        return "文件名不能是 . 或 .."
    for ch in '<>:"/\\|?*':
        if ch in name:
            return f"文件名不能包含 {ch}"
    if name.endswith((" ", ".")):
        return "文件名不能以空格或点结尾"
    stem = name.split(".")[0].upper()
    if stem in {"CON", "PRN", "AUX", "NUL"} or (
        len(stem) == 4 and stem[:3] in {"COM", "LPT"} and stem[3].isdigit()
    ):
        return f"「{stem}」是系统保留名"
    return ""


def unique_path(target: Path) -> Path:
    """目标已存在时自动加 (2)(3) 后缀，不覆盖别人的文件。"""
    if not target.exists():
        return target
    stem, suffix, parent = target.stem, target.suffix, target.parent
    for i in range(2, 1000):
        cand = parent / f"{stem} ({i}){suffix}"
        if not cand.exists():
            return cand
    return parent / f"{stem} ({os.getpid()}){suffix}"


# ------------------------------------------------------------------ 菜单
MenuItem = tuple[str, Callable[[], None] | None]


def popup(widget: tk.Misc, event: tk.Event, items: list[MenuItem | None]) -> None:
    """在鼠标位置弹出与主题一致的菜单。items 里的 None 表示分隔线。"""
    menu = tk.Menu(
        widget.winfo_toplevel(), tearoff=0, bg=theme.CARD, fg=theme.TEXT,
        activebackground=theme.ACCENT_SOFT, activeforeground=theme.ACCENT,
        activeborderwidth=0, bd=0, relief="flat", font=theme.f(9),
    )
    for item in items:
        if item is None:
            menu.add_separator()
            continue
        label, cmd = item
        if cmd is None:
            menu.add_separator()
            continue
        menu.add_command(label=label, command=cmd, font=theme.f(9))
    try:
        menu.tk_popup(event.x_root, event.y_root)
    finally:
        try:
            menu.grab_release()
        except tk.TclError:
            pass


# ------------------------------------------------------------------ 基础动作
def open_dir_of(path: Path) -> None:
    """打开文件所在目录；目录本身则直接打开它。"""
    target = path if path.is_dir() else path.parent
    os.startfile(str(target))  # noqa: S606


def open_file(path: Path) -> None:
    if not path.exists():
        raise FileNotFoundError(str(path))
    os.startfile(str(path))  # noqa: S606


def reveal(path: Path) -> None:
    """在资源管理器里选中该项（文件或文件夹都适用）。"""
    if not path.exists():
        raise FileNotFoundError(str(path))
    subprocess.Popen(["explorer", "/select,", str(path)])  # noqa: S603,S607


def move_one(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    target = unique_path(dest_dir / src.name)
    shutil.move(str(src), str(target))
    return target


# ------------------------------------------------------------------ 表格动作集
class FileActions:
    """把「一个表格里的文件」变成一套完整的右键菜单。

    参数：
        tab        BaseTab（借用它的 status/confirm/warn/runner）
        resolve    iid -> Path | None
        selected   返回当前选中的所有 Path（批量删除用）
        after      操作完成后刷新表格
        extra      iid -> 额外菜单项（页签自定义，如「在此分析」）
        allow_rename / allow_move / allow_delete  控制是否提供对应项
    """

    def __init__(
        self,
        tab,
        resolve: Callable[[str], Path | None],
        *,
        selected: Callable[[], list[Path]] | None = None,
        after: Callable[[], None] | None = None,
        extra: Callable[[str], list[MenuItem | None]] | None = None,
        allow_rename: bool = True,
        allow_move: bool = True,
        allow_delete: bool = True,
    ) -> None:
        self.tab = tab
        self.resolve = resolve
        self.selected = selected or (lambda: [])
        self.after = after or (lambda: None)
        self.extra = extra
        self.allow_rename = allow_rename
        self.allow_move = allow_move
        self.allow_delete = allow_delete

    # ---------------------------------------------------------- 绑定
    def bind(self, table) -> None:
        """把右键回调挂到 TreeTable 上（表格本身负责选中被点的行）。"""
        table.on_context = self._on_context

    # ---------------------------------------------------------- 菜单
    def _on_context(self, iid: str, event: tk.Event) -> None:
        path = self.resolve(iid)
        items: list[MenuItem | None] = []
        if path is not None:
            if path.is_dir():
                items.append(("打开文件夹", lambda p=path: self._safe(open_file, p)))
                items.append(("在资源管理器中定位", lambda p=path: self._safe(reveal, p)))
            else:
                label = "打开文件" if can_open_file(path) else "用默认程序打开"
                items.append((label, lambda p=path: self._safe(open_file, p)))
                items.append(("打开所在目录", lambda p=path: self._safe(open_dir_of, p)))
                items.append(("在资源管理器中定位", lambda p=path: self._safe(reveal, p)))
            items.append(None)
            if self.allow_rename:
                items.append(("重命名…", lambda p=path: self._rename(p)))
            if self.allow_move:
                items.append(("移动到…", lambda p=path: self._move(p)))
            items.append(("复制完整路径", lambda p=path: self._copy([p])))
            if self.allow_delete:
                items.append(None)
                items.append(("删除到回收站", lambda p=path: self._delete([p])))
        if self.extra:
            extra_items = self.extra(iid)
            if extra_items:
                if items:
                    items.append(None)
                items.extend(extra_items)
        if not items:
            return
        popup(self.tab, event, items)

    # ---------------------------------------------------------- 对外动作
    def rename(self, path: Path) -> None:
        self._rename(path)

    def move(self, path: Path) -> None:
        self._move(path)

    def delete(self, paths: list[Path]) -> None:
        self._delete(paths)

    # ---------------------------------------------------------- 单项动作
    def _safe(self, fn: Callable[[Path], None], path: Path) -> None:
        try:
            fn(path)
        except FileNotFoundError:
            self.tab.status("文件已经不在了")
            self.after()
        except OSError as exc:
            self.tab.warn(f"打不开：\n{path}\n\n{exc}")

    def _copy(self, paths: list[Path]) -> None:
        text = "\n".join(str(p) for p in paths)
        top = self.tab.winfo_toplevel()
        top.clipboard_clear()
        top.clipboard_append(text)
        self.tab.status(f"已复制 {len(paths)} 条路径")

    def _rename(self, path: Path) -> None:
        new = simpledialog.askstring(
            "重命名", f"新名称（原：{path.name}）", initialvalue=path.name,
            parent=self.tab.winfo_toplevel(),
        )
        if new is None:
            return
        new = new.strip()
        if new == path.name:
            return
        reason = invalid_name_reason(new)
        if reason:
            self.tab.warn(reason)
            return
        target = path.with_name(new)
        if target.exists():
            self.tab.warn(f"当前目录已经有「{new}」了，换个名字吧。")
            return
        try:
            path.rename(target)
        except OSError as exc:
            self.tab.warn(f"重命名失败：\n{exc}")
            return
        self.tab.status(f"已重命名为 {new}")
        self.after()

    def _move(self, path: Path) -> None:
        dest = filedialog.askdirectory(
            title="移动到哪里", initialdir=str(path.parent), mustexist=True,
            parent=self.tab.winfo_toplevel(),
        )
        if not dest:
            return
        dest_dir = Path(dest)
        if dest_dir.resolve() == path.parent.resolve():
            self.tab.status("目标就是当前目录，不需要移动")
            return
        self.tab.status(f"正在移动 {path.name} …")
        self.tab.runner.run(
            lambda progress=None, should_stop=None: move_one(path, dest_dir),
            on_done=lambda target: self._after_move(path, target),
            on_error=lambda exc: self._on_error("移动失败", path, exc),
            stop_event=self.tab.stop_event,
        )

    def _after_move(self, src: Path, target: Path) -> None:
        self.tab.status(f"已移动：{src.name} → {target.parent}")
        self.after()

    def _delete(self, paths: list[Path]) -> None:
        paths = [p for p in paths if p.exists() or p.is_symlink()]
        if not paths:
            self.tab.status("选中的项目已经不存在")
            self.after()
            return
        names = "\n".join(f"· {p.name}" for p in paths[:8])
        more = f"\n…… 另有 {len(paths) - 8} 项" if len(paths) > 8 else ""
        if not self.tab.confirm(
            "删除到回收站",
            f"将把 {len(paths)} 项移入回收站（可再还原）：\n{names}{more}\n\n继续吗？",
            danger=True,
        ):
            return
        self.tab.status(f"正在删除 {len(paths)} 项 …")

        def task(progress=None, should_stop=None):
            ok, failed = 0, []
            for i, p in enumerate(paths, 1):
                if should_stop and should_stop():
                    break
                try:
                    delete_path(p, to_recycle=True)
                    ok += 1
                except Exception as exc:  # noqa: BLE001
                    failed.append((p, str(exc)))
                if progress:
                    progress(done=i, total=len(paths), current=p.name)
            return ok, failed

        self.tab.runner.run(
            task,
            on_done=self._after_delete,
            on_progress=self.tab.progress,
            on_error=lambda exc: self._on_error("删除失败", paths[0], exc),
            stop_event=self.tab.stop_event,
        )

    def _after_delete(self, result) -> None:
        ok, failed = result
        msg = f"已删除 {ok} 项到回收站"
        if failed:
            msg += f"，{len(failed)} 项失败"
        self.tab.status(msg)
        if failed:
            detail = "\n".join(f"{p.name}: {e}" for p, e in failed[:6])
            self.tab.warn(f"{len(failed)} 项没能删除：\n\n{detail}")
        self.after()

    def _on_error(self, title: str, path: Path, exc: BaseException) -> None:
        self.tab.status(title)
        self.tab.warn(f"{title}：\n{path}\n\n{type(exc).__name__}: {exc}")
        self.after()
