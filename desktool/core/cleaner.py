"""清理目标 —— 全部按环境变量 + 注册表动态计算。

相较原版：不再写死 `C:\\Users\\Administrator\\...`、不再依赖 `dism/cleanmgr/wmic`，
删除全部走 safe_delete（无 shell），回收站走 SHEmptyRecycleBinW。
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes
from pathlib import Path

from ..log import get
from ..paths import (
    data_dir,
    desktop_dir,
    downloads_dir,
    is_admin,
    program_files,
    system_drive,
    user_profile,
    windows_dir,
)
from .models import CleanItem, CleanResult
from .safe_delete import _dir_size, delete_path, empty_recycle_bin

log = get("cleaner")

RECYCLE_SENTINEL = Path("::recycle-bin::")


# ---------------------------------------------------------------- 回收站体积
class _RBInfo(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", ctypes.c_longlong),
        ("i64NumItems", ctypes.c_longlong),
    ]


def recycle_bin_size() -> tuple[int, int]:
    try:
        info = _RBInfo()
        info.cbSize = ctypes.sizeof(_RBInfo)
        rc = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if rc == 0:
            return int(info.i64Size), int(info.i64NumItems)
    except Exception as exc:  # noqa: BLE001
        log.debug("查询回收站失败: %s", exc)
    return 0, 0


# ------------------------------------------------------------------ 目标定义
def _local(*parts: str) -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(user_profile() / "AppData" / "Local")
    return Path(base).joinpath(*parts)


def _roaming(*parts: str) -> Path:
    base = os.environ.get("APPDATA") or str(user_profile() / "AppData" / "Roaming")
    return Path(base).joinpath(*parts)


def build_targets() -> list[CleanItem]:
    win = windows_dir()
    tmp = Path(os.environ.get("TEMP") or str(user_profile() / "AppData" / "Local" / "Temp"))
    items: list[CleanItem] = []

    def add(
        name: str,
        path: Path,
        group: str,
        *,
        kind: str = "path",
        pattern: str = "",
        risk: str = "safe",
        admin: bool = False,
        note: str = "",
    ) -> None:
        items.append(
            CleanItem(
                name=name, path=Path(path), group=group, risk=risk,
                needs_admin=admin, kind=kind, pattern=pattern, note=note,
            )
        )

    # --- 临时文件
    add("用户临时目录", tmp, "临时文件", kind="contents", note="正在被程序占用的文件会自动跳过")
    add("系统临时目录", win / "Temp", "临时文件", kind="contents", admin=True)
    add("DeskTool 自身缓存", data_dir() / "cache", "临时文件", kind="contents")
    add("Windows 错误报告", _local("Microsoft", "Windows", "WER"), "临时文件", kind="contents")
    add("应用崩溃转储", _local("CrashDumps"), "临时文件", kind="contents")

    # --- 系统缓存
    add("缩略图缓存", _local("Microsoft", "Windows", "Explorer"),
        "系统缓存", kind="glob", pattern="thumbcache_*.db", risk="careful",
        note="删除后缩略图会重建，不影响文件")
    add("图标缓存", _local("Microsoft", "Windows", "Explorer"),
        "系统缓存", kind="glob", pattern="iconcache_*.db", risk="careful")
    add("IE/系统网络缓存", _local("Microsoft", "Windows", "INetCache"),
        "系统缓存", kind="contents", risk="careful")
    add("字体缓存", _local("Microsoft", "Windows", "FontCache"), "系统缓存", kind="contents")

    # --- 更新与安装残留
    add("Windows 更新下载缓存", win / "SoftwareDistribution" / "Download",
        "系统更新", kind="contents", risk="careful", admin=True,
        note="已安装的更新不受影响，仅删除待安装包")
    add("传递优化缓存",
        win / "ServiceProfiles" / "NetworkService" / "AppData" / "Local" / "Microsoft" / "Windows" / "DeliveryOptimization",
        "系统更新", kind="contents", risk="careful", admin=True)
    add("Windows 日志", win / "Logs" / "CBS", "系统日志", kind="contents", risk="careful", admin=True)
    add("预取数据", win / "Prefetch", "系统日志", kind="contents", risk="careful", admin=True,
        note="删除后首次启动略慢，属正常")
    add("内存转储文件", win / "MEMORY.DMP", "系统日志", risk="careful", admin=True)
    add("小型转储目录", win / "Minidump", "系统日志", kind="contents", risk="careful", admin=True)

    # --- 浏览器缓存
    for label, base in (
        ("Chrome", _local("Google", "Chrome", "User Data")),
        ("Edge", _local("Microsoft", "Edge", "User Data")),
        ("Brave", _local("BraveSoftware", "Brave-Browser", "User Data")),
        ("360 极速", _local("360Chrome", "Chrome", "User Data")),
        ("QQ 浏览器", _local("Tencent", "QQBrowser", "User Data")),
    ):
        if not base.is_dir():
            continue
        for prof in ("Default", "Profile 1", "Profile 2"):
            p = base / prof
            if not p.is_dir():
                continue
            add(f"{label} 缓存 ({prof})", p / "Cache", "浏览器缓存", kind="contents", risk="careful")
            add(f"{label} 代码缓存 ({prof})", p / "Code Cache", "浏览器缓存", kind="contents", risk="careful")
            add(f"{label} GPU 缓存 ({prof})", p / "GPUCache", "浏览器缓存", kind="contents", risk="safe")

    # --- 下载/桌面残留（只列空目录情况由 UI 处理，这里不删用户文件）
    # --- 回收站
    items.append(
        CleanItem(name="回收站", path=RECYCLE_SENTINEL, group="回收站", risk="careful",
                  kind="recycle", note="等同于右键清空回收站")
    )

    # --- 旧系统
    old = system_drive() / "Windows.old"
    if old.is_dir():
        add("旧版 Windows 安装 (Windows.old)", old, "系统更新", risk="danger", admin=True,
            note="不可恢复，将无法回退到上一版本系统")

    return items


def measure(items: list[CleanItem], on_progress=None, should_stop=None) -> list[CleanItem]:
    total = len(items)
    for idx, it in enumerate(items, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx, total=total, current=it.name)
        it.exists = it.kind == "recycle" or it.path.exists()
        if not it.exists:
            it.size = 0
            continue
        try:
            if it.kind == "recycle":
                it.size = recycle_bin_size()[0]
            elif it.kind == "path":
                it.size = _dir_size(it.path) if it.path.is_dir() else it.path.stat().st_size
            elif it.kind == "contents":
                it.size = _children_size(it.path)
            elif it.kind == "glob":
                it.size = sum(f.stat().st_size for f in it.path.glob(it.pattern) if f.is_file())
        except OSError:
            it.size = 0
    return items


def _children_size(d: Path) -> int:
    total = 0
    try:
        with os.scandir(d) as it:
            for e in it:
                try:
                    total += _dir_size(Path(e.path)) if e.is_dir(follow_symlinks=False) else e.stat(
                        follow_symlinks=False
                    ).st_size
                except OSError:
                    continue
    except OSError:
        return 0
    return total


def clean(
    items: list[CleanItem],
    *,
    to_recycle: bool = False,
    on_progress=None,
    should_stop=None,
) -> CleanResult:
    result = CleanResult()
    admin = is_admin()
    todo = [i for i in items if i.exists]
    total = len(todo)

    for idx, it in enumerate(todo, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx, total=total, current=it.name)

        if it.needs_admin and not admin:
            result.failed.append((it.path, "需要管理员权限，已跳过"))
            continue
        try:
            if it.kind == "recycle":
                empty_recycle_bin()
                result.freed += it.size
                result.deleted.append(it.path)
                continue
            before = it.size
            freed = _clean_one(it, to_recycle)
            result.freed += freed if freed else before
            result.deleted.append(it.path)
        except Exception as exc:  # noqa: BLE001
            log.warning("清理失败 %s: %s", it.name, exc)
            result.failed.append((it.path, str(exc)))
    result.freed = max(result.freed, 0)
    return result


def _clean_one(it: CleanItem, to_recycle: bool) -> int:
    """执行单个目标，返回实际释放字节数。"""
    if it.kind == "path":
        size = _dir_size(it.path) if it.path.is_dir() else it.path.stat().st_size
        delete_path(it.path, to_recycle=to_recycle)
        return size

    if it.kind == "contents":
        if not it.path.is_dir():
            return 0
        freed = 0
        for child in list(os.scandir(it.path)):
            p = Path(child.path)
            try:
                freed += _dir_size(p) if p.is_dir() and not p.is_symlink() else p.stat().st_size
            except OSError:
                pass
            try:
                delete_path(p, to_recycle=to_recycle)
            except Exception as exc:  # noqa: BLE001
                log.debug("跳过占用项 %s: %s", p, exc)
        return freed

    if it.kind == "glob":
        freed = 0
        for f in list(it.path.glob(it.pattern)):
            try:
                freed += f.stat().st_size
                delete_path(f, to_recycle=to_recycle)
            except Exception as exc:  # noqa: BLE001
                log.debug("跳过 %s: %s", f, exc)
        return freed

    return 0


def default_selection() -> set[str]:
    """默认只勾选安全项，避免误删。"""
    return {i.name for i in build_targets() if i.risk == "safe"}


def quick_clean_targets() -> list[CleanItem]:
    """一键清理用：临时文件 + 回收站 + 浏览器缓存。"""
    groups = {"临时文件", "回收站", "浏览器缓存"}
    return [i for i in build_targets() if i.group in groups]


def big_folders(min_bytes: int = 200 * 1024**2) -> list[CleanItem]:
    """扫描用户目录与各盘根目录下的大文件夹，供“大文件清单”页使用。"""
    roots = [user_profile(), downloads_dir(), desktop_dir()] + [system_drive()]
    seen: set[str] = set()
    out: list[CleanItem] = []
    for r in roots:
        if not r or not r.is_dir():
            continue
        try:
            with os.scandir(r) as it:
                for e in it:
                    if not e.is_dir(follow_symlinks=False):
                        continue
                    p = Path(e.path)
                    key = os.path.normcase(str(p))
                    if key in seen:
                        continue
                    seen.add(key)
                    sz = _dir_size(p)
                    if sz >= min_bytes:
                        out.append(CleanItem(name=p.name, path=p, group="大文件夹", risk="careful", size=sz))
        except OSError:
            continue
    out.sort(key=lambda x: x.size, reverse=True)
    return out


def program_dirs_big(min_bytes: int = 300 * 1024**2) -> list[CleanItem]:
    out: list[CleanItem] = []
    for pf in program_files():
        if not pf.is_dir():
            continue
        try:
            with os.scandir(pf) as it:
                for e in it:
                    if e.is_dir(follow_symlinks=False):
                        sz = _dir_size(Path(e.path))
                        if sz >= min_bytes:
                            out.append(
                                CleanItem(name=Path(e.path).name, path=Path(e.path),
                                          group="已装程序", risk="danger", size=sz)
                            )
        except OSError:
            continue
    out.sort(key=lambda x: x.size, reverse=True)
    return out
