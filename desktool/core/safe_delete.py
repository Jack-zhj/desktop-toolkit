"""安全删除 —— 替代原先 30 处 `rd /s /q "..."` 与 `del /f /q "..."`。

三条原则：
1. 永不经过 shell，路径以参数/API 传入，杜绝命令注入；
2. 危险路径（盘根、Windows 目录、Program Files、用户目录根）直接拒绝；
3. 默认走回收站（SHFileOperationW + FOF_ALLOWUNDO），需要直删时显式声明。
"""
from __future__ import annotations

import ctypes
import os
import shutil
import stat
from ctypes import wintypes
from pathlib import Path

from ..paths import long_path, program_files, system_drive, user_profile, windows_dir
from .models import CleanResult

FILE_ATTRIBUTE_READONLY = 0x1
FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4
INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF

FO_DELETE = 0x0003
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
FOF_NOCONFIRMMKDIR = 0x0200

SHERB_NOCONFIRMATION = 0x1
SHERB_NOPROGRESSUI = 0x2
SHERB_NOSOUND = 0x4


class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_uint16),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def recycle(paths_: list[Path]) -> None:
    """批量移入回收站。"""
    if not paths_:
        return
    # pFrom 需要双 \0 结尾的多字符串
    buf = "\0".join(long_path(p) for p in paths_) + "\0\0"
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = buf
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_NOCONFIRMMKDIR
    rc = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    if rc != 0:
        raise OSError(rc, f"回收站操作失败 (code {rc})")
    if op.fAnyOperationsAborted:
        raise OSError(0, "操作被中止")


def empty_recycle_bin() -> None:
    flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
    rc = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
    # 0 成功；0x8000FFFF 表示回收站已空
    if rc not in (0, -2147418113, 0x8000FFFF):
        raise OSError(rc, f"清空回收站失败 (code {rc})")


def _on_rm_error(func, path, exc_info):  # noqa: ANN001
    """只读/隐藏/系统属性导致删除失败时，去属性重试一次。"""
    try:
        ctypes.windll.kernel32.SetFileAttributesW(long_path(path), 0x80)  # NORMAL
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        raise


def hard_delete(path: Path) -> None:
    p = Path(path)
    if p.is_symlink() or p.is_file():
        try:
            os.remove(p)
        except PermissionError:
            _on_rm_error(os.remove, str(p), None)
        return
    if p.is_dir():
        shutil.rmtree(p, onerror=_on_rm_error)
        return
    raise FileNotFoundError(str(p))


# ------------------------------------------------------------------ 危险拦截
_ALWAYS_FORBIDDEN: set[str] = set()


def _build_forbidden() -> set[str]:
    if _ALWAYS_FORBIDDEN:
        return _ALWAYS_FORBIDDEN
    items = {
        system_drive(),
        windows_dir(),
        user_profile(),
        Path.home(),
    }
    for pf in program_files():
        items.add(pf)
        items.add(pf / "Common Files")
    for sub in ("System32", "SysWOW64", "WinSxS", "System", "Fonts"):
        items.add(windows_dir() / sub)
    for sub in ("Desktop", "Documents", "Downloads", "AppData", "Pictures", "Videos", "Music"):
        items.add(user_profile() / sub)
        items.add(user_profile() / sub / "Desktop")
    _ALWAYS_FORBIDDEN.update(str(p).rstrip("\\/").lower() for p in items if p)
    return _ALWAYS_FORBIDDEN


def is_dangerous(path: Path | str) -> bool:
    """判断是否属于禁止直接删除的路径（本身或父级系统目录）。"""
    try:
        s = str(Path(path).resolve()).rstrip("\\/").lower()
    except OSError:
        s = str(path).rstrip("\\/").lower()
    if not s:
        return True
    forbidden = _build_forbidden()
    if s in forbidden:
        return True
    # 路径过短（C:\ 或 C:\xx）一律拦
    if len(s) <= 3:
        return True
    return False


# ------------------------------------------------------------------ 统一入口
def delete_path(path: Path, *, to_recycle: bool = True) -> None:
    """单个路径的安全删除。"""
    p = Path(path)
    if is_dangerous(p):
        raise PermissionError(f"拒绝删除受保护路径: {p}")
    if not p.exists() and not p.is_symlink():
        raise FileNotFoundError(str(p))
    if to_recycle:
        recycle([p])
    else:
        hard_delete(p)


def delete_many(
    items,
    *,
    to_recycle: bool = True,
    on_progress=None,
) -> CleanResult:
    """批量删除，逐项捕获异常并按项回报。

    items 可为 Path 列表或带 .path 的对象。
    """
    result = CleanResult()
    paths_ = [getattr(it, "path", it) for it in items]
    total = len(paths_)
    for idx, raw in enumerate(paths_, 1):
        p = Path(raw)
        size = 0
        try:
            size = _dir_size(p) if p.is_dir() else (p.stat().st_size if p.exists() else 0)
            delete_path(p, to_recycle=to_recycle)
            result.deleted.append(p)
            result.freed += size
        except Exception as exc:  # noqa: BLE001
            result.failed.append((p, str(exc)))
        if on_progress:
            on_progress(done=idx, total=total, current=str(p))
    return result


def _dir_size(root: Path, budget_entries: int = 200_000) -> int:
    """快速求目录体积，跳过重解析点，带条目上限防止卡死。"""
    total = 0
    seen = 0
    stack = [str(root)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for e in it:
                    seen += 1
                    if seen > budget_entries:
                        return total
                    try:
                        if e.is_dir(follow_symlinks=False):
                            if getattr(e, "is_junction", lambda: False)():
                                continue
                            stack.append(e.path)
                        else:
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total
