"""桌面整理 / 下载文件夹。

流程与安全约定：
1. `plan()` 只读，生成待办清单供 UI 预览（默认勾选、可取消）；
2. `execute()` 才落地，逐项 try/except，失败不影响其余项；
3. 每次执行写一份 journal（%LOCALAPPDATA%\\DeskTool\\journals），支持一键撤销；
4. 目标目录永远建在源目录之下（桌面\\桌面整理），不会把文件搬出用户视野。
"""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from ..log import get
from ..paths import desktop_dir, journal_dir
from .models import OrganizeAction, OrganizeResult
from .safe_delete import _dir_size

log = get("organizer")

OTHER = "其他"
FOLDER_CAT = "文件夹"

# 类别 -> 扩展名（顺序即桌面文件夹排序）
CATEGORIES: dict[str, tuple[str, ...]] = {
    "图片": (
        ".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".ico", ".heic",
        ".tif", ".tiff", ".psd", ".raw", ".cr2", ".nef", ".jfif", ".avif",
    ),
    "视频": (
        ".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".rmvb",
        ".rm", ".ts", ".mpg", ".mpeg", ".3gp",
    ),
    "音频": (
        ".mp3", ".wav", ".flac", ".aac", ".ogg", ".wma", ".m4a", ".ape", ".mid", ".midi",
    ),
    "文档": (
        ".doc", ".docx", ".pdf", ".txt", ".md", ".rtf", ".odt", ".wps", ".pages",
        ".tex", ".log", ".html", ".htm",
    ),
    "表格": (".xls", ".xlsx", ".xlsm", ".csv", ".et", ".ods", ".tsv"),
    "演示文稿": (".ppt", ".pptx", ".pps", ".ppsx", ".dps", ".odp", ".key"),
    "压缩包": (
        ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".zst", ".iso",
        ".cab", ".tar.gz", ".tgz",
    ),
    "安装程序": (".exe", ".msi", ".msix", ".appx", ".appxbundle", ".msu"),
    "代码": (
        ".py", ".pyw", ".js", ".ts", ".jsx", ".tsx", ".java", ".c", ".h", ".cpp",
        ".hpp", ".cs", ".go", ".rs", ".php", ".rb", ".sql", ".json", ".xml", ".yml",
        ".yaml", ".toml", ".ini", ".bat", ".cmd", ".ps1", ".sh", ".vue", ".css", ".scss",
    ),
    "电子书": (".epub", ".mobi", ".azw3", ".djvu", ".chm", ".fb2"),
    "字体": (".ttf", ".otf", ".woff", ".woff2", ".ttc"),
    "镜像种子": (".torrent", ".img", ".vhd", ".vhdx", ".dmg"),
}

_EXT_INDEX: dict[str, str] = {}
for _cat, _exts in CATEGORIES.items():
    for _e in _exts:
        _EXT_INDEX[_e] = _cat

KEEP_EVERYWHERE = {"desktop.ini", "thumbs.db", ".ds_store"}
SHORTCUT_EXTS = {".lnk", ".url", ".pif"}


def category_of(name: str) -> str:
    low = name.lower()
    # 双扩展名优先（.tar.gz）
    for two in (low[-7:], low[-4:], low[-3:]):
        if two in _EXT_INDEX:
            return _EXT_INDEX[two]
    ext = os.path.splitext(low)[1]
    return _EXT_INDEX.get(ext, OTHER)


@dataclass
class OrganizeOptions:
    root: Path = None  # type: ignore[assignment]
    target_root: Path = None  # type: ignore[assignment]
    mode: str = "move"  # move | copy
    group_by_category: bool = True
    keep_shortcuts: bool = True
    keep_recent_days: int = 0
    include_folders: bool = False
    skip_hidden: bool = True

    def __post_init__(self) -> None:
        if self.root is None:
            self.root = desktop_dir()
        if self.target_root is None:
            self.target_root = Path(self.root) / "桌面整理"

    @classmethod
    def from_config(cls, cfg: dict, root: Path | None = None) -> "OrganizeOptions":
        r = Path(root) if root else desktop_dir()
        target = cfg.get("target_root") or ""
        return cls(
            root=r,
            target_root=Path(target) if target else r / "桌面整理",
            mode=cfg.get("mode", "move"),
            group_by_category=bool(cfg.get("group_by_category", True)),
            keep_shortcuts=bool(cfg.get("keep_shortcuts", True)),
            keep_recent_days=int(cfg.get("keep_recent_days", 0) or 0),
            include_folders=bool(cfg.get("include_folders", False)),
            skip_hidden=bool(cfg.get("skip_hidden", True)),
        )

    def to_config(self) -> dict:
        return {
            "target_root": str(self.target_root) if self.target_root != self.root / "桌面整理" else "",
            "mode": self.mode,
            "group_by_category": self.group_by_category,
            "keep_shortcuts": self.keep_shortcuts,
            "keep_recent_days": self.keep_recent_days,
            "include_folders": self.include_folders,
            "skip_hidden": self.skip_hidden,
        }


class Organizer:
    def __init__(self, options: OrganizeOptions) -> None:
        self.opt = options

    # ------------------------------------------------------------ 计划
    def plan(self, on_progress=None, should_stop=None) -> list[OrganizeAction]:
        root = Path(self.opt.root)
        target = Path(self.opt.target_root)
        actions: list[OrganizeAction] = []
        if not root.is_dir():
            return actions

        keep_roots = {os.path.normcase(str(target)), os.path.normcase(str(root))}
        cutoff = time.time() - self.opt.keep_recent_days * 86400 if self.opt.keep_recent_days > 0 else 0

        try:
            entries = list(os.scandir(root))
        except OSError as exc:
            log.warning("扫描桌面失败: %s", exc)
            return actions

        total = len(entries)
        for idx, e in enumerate(entries, 1):
            if should_stop and should_stop():
                break
            if on_progress:
                on_progress(done=idx, total=total, current=e.name)
            try:
                name = e.name
                if name.lower() in KEEP_EVERYWHERE:
                    actions.append(OrganizeAction(Path(e.path), OTHER, reason="系统文件"))
                    continue
                norm = os.path.normcase(e.path)
                if norm in keep_roots:
                    actions.append(OrganizeAction(Path(e.path), OTHER, reason="收纳目标目录"))
                    continue

                is_dir = e.is_dir(follow_symlinks=False)
                if is_dir:
                    if not self.opt.include_folders:
                        actions.append(OrganizeAction(Path(e.path), FOLDER_CAT, reason="保留文件夹"))
                        continue
                    cat = FOLDER_CAT
                    size = 0
                else:
                    ext = os.path.splitext(name.lower())[1]
                    if self.opt.keep_shortcuts and ext in SHORTCUT_EXTS:
                        actions.append(OrganizeAction(Path(e.path), OTHER, reason="快捷方式"))
                        continue
                    if self.opt.skip_hidden and (e.stat(follow_symlinks=False).st_file_attributes & 0x6):
                        actions.append(OrganizeAction(Path(e.path), OTHER, reason="隐藏/系统文件"))
                        continue
                    st = e.stat(follow_symlinks=False)
                    if cutoff and st.st_mtime >= cutoff:
                        actions.append(
                            OrganizeAction(Path(e.path), category_of(name), size=st.st_size,
                                           reason=f"最近 {self.opt.keep_recent_days} 天内使用")
                        )
                        continue
                    size = st.st_size
                    cat = category_of(name)

                sub = cat if self.opt.group_by_category else ""
                dst = target / sub / name if sub else target / name
                actions.append(OrganizeAction(Path(e.path), cat, size=size, dst=dst))
            except OSError as exc:
                actions.append(OrganizeAction(Path(e.path), OTHER, reason=f"读取失败: {exc}"))
        return actions

    # ------------------------------------------------------------ 执行
    def execute(self, actions: list[OrganizeAction], on_progress=None, should_stop=None) -> OrganizeResult:
        todo = [a for a in actions if a.chosen and not a.is_skip]
        result = OrganizeResult()
        journal: list[dict] = []
        total = len(todo)

        for idx, act in enumerate(todo, 1):
            if should_stop and should_stop():
                break
            if on_progress:
                on_progress(done=idx, total=total, current=act.src.name)
            try:
                dst = self._resolve_conflict(act.dst or Path(self.opt.target_root) / act.src.name)
                dst.parent.mkdir(parents=True, exist_ok=True)
                if self.opt.mode == "copy":
                    if act.src.is_dir():
                        shutil.copytree(act.src, dst)
                    else:
                        shutil.copy2(act.src, dst)
                else:
                    shutil.move(str(act.src), str(dst))
                result.moved.append((act.src, dst))
                result.total_size += act.size
                journal.append(
                    {"src": str(act.src), "dst": str(dst), "mode": self.opt.mode, "dir": act.src.is_dir()}
                )
            except Exception as exc:  # noqa: BLE001
                log.warning("整理失败 %s: %s", act.src, exc)
                result.failed.append((act.src, str(exc)))

        for act in actions:
            if act.is_skip or not act.chosen:
                result.skipped.append((act.src, act.reason or "未勾选"))

        if journal:
            result.journal = self._write_journal(journal)
        return result

    # ------------------------------------------------------------ 撤销
    @staticmethod
    def undo(journal_path: Path | str) -> tuple[int, list[tuple[Path, str]]]:
        data = json.loads(Path(journal_path).read_text("utf-8"))
        ok = 0
        failed: list[tuple[Path, str]] = []
        for item in reversed(data.get("items", [])):
            src, dst = Path(item["src"]), Path(item["dst"])
            mode = item.get("mode", "move")
            try:
                if not dst.exists():
                    continue
                if mode == "copy":
                    if item.get("dir"):
                        shutil.rmtree(dst, ignore_errors=True)
                    else:
                        dst.unlink(missing_ok=True)
                else:
                    target = src
                    if target.exists():
                        target = _unique_path(target)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(dst), str(target))
                ok += 1
            except Exception as exc:  # noqa: BLE001
                failed.append((dst, str(exc)))
        return ok, failed

    # ------------------------------------------------------------ 内部
    def _write_journal(self, items: list[dict]) -> Path:
        try:
            d = journal_dir()
            d.mkdir(parents=True, exist_ok=True)
            p = d / f"organize_{time.strftime('%Y%m%d_%H%M%S')}.json"
            p.write_text(
                json.dumps(
                    {
                        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "root": str(self.opt.root),
                        "target": str(self.opt.target_root),
                        "mode": self.opt.mode,
                        "items": items,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                "utf-8",
            )
            return p
        except OSError as exc:
            log.warning("写整理日志失败: %s", exc)
            return None  # type: ignore[return-value]

    @staticmethod
    def _resolve_conflict(dst: Path) -> Path:
        if not dst.exists():
            return dst
        return _unique_path(dst)


def _unique_path(path: Path) -> Path:
    """同名冲突时追加 (2) (3) …，最多 999。"""
    parent, stem, suffix = path.parent, path.stem, path.suffix
    for i in range(2, 1000):
        cand = parent / f"{stem} ({i}){suffix}"
        if not cand.exists():
            return cand
    return parent / f"{stem} ({int(time.time())}){suffix}"


def latest_journal() -> Path | None:
    d = journal_dir()
    if not d.is_dir():
        return None
    files = sorted(d.glob("organize_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def dir_size(path: Path) -> int:
    try:
        return _dir_size(Path(path))
    except OSError:
        return 0
