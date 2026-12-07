"""扫描与搜索 —— os.scandir + 线程池，替代原先单线程逐条 stat。

原版问题：全盘扫描单线程、静默在 5 万文件处截断、没有取消机制。
本版：
- 搜索改为「目录批次并行 + 编译期匹配 + 时间预算」，整盘 5 秒内必返回；
- 可取消、可限速、目录体积并行统计、跳过 junction 防环。
"""
from __future__ import annotations

import fnmatch
import os
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from concurrent.futures import TimeoutError as FuturesTimeout
from pathlib import Path

from ..log import get
from .models import Entry, SearchResult
from .safe_delete import _dir_size

log = get("scanner")

SKIP_DIR_NAMES = {
    "$recycle.bin", "system volume information", "windows", "winsxs", "$windows.~bt",
    "$windows.~ws", "node_modules", ".git", "__pycache__", "appdata",
}

# 搜索时跳过的“又大又没用”的目录：整盘 5 秒的关键之一
SEARCH_SKIP_DIRS = {
    "$recycle.bin", "system volume information", "recovery", "$windows.~bt",
    "$windows.~ws", "windows", "winsxs", "windows.old", "windowsapps",
    "node_modules", ".git", ".svn", ".hg", "__pycache__", ".venv", "venv",
    "site-packages", ".gradle", ".m2", "package cache", "installer",
    "servicing", "driverstore", "assembly", "mui", "catroot", "catroot2",
}
# 命中路径片段的也跳过（单靠目录名会误伤同名普通目录）
SEARCH_SKIP_FRAGMENTS = ("\\appdata\\local\\packages\\",)


def _is_link(entry: os.DirEntry) -> bool:
    try:
        if entry.is_symlink():
            return True
        return getattr(entry, "is_junction", lambda: False)()
    except OSError:
        return True


def size_map(
    root: Path | str,
    *,
    on_progress=None,
    should_stop=None,
    workers: int = 8,
    max_items: int = 5000,
) -> list[Entry]:
    """统计 root 下每个一级子项的体积（目录递归），并行执行。"""
    root = Path(root)
    out: list[Entry] = []
    try:
        children = [e for e in os.scandir(root)]
    except OSError as exc:
        log.warning("无法读取 %s: %s", root, exc)
        return out

    dirs: list[os.DirEntry] = []
    for e in children:
        try:
            if e.is_dir(follow_symlinks=False) and not _is_link(e):
                dirs.append(e)
            elif e.is_file(follow_symlinks=False):
                st = e.stat(follow_symlinks=False)
                out.append(Entry(Path(e.path), st.st_size, False, 1, st.st_mtime))
        except OSError:
            continue

    total = len(dirs)
    done = 0
    lock = threading.Lock()

    def work(e: os.DirEntry) -> Entry:
        p = Path(e.path)
        size = _dir_size(p)
        return Entry(p, size, True, 0, e.stat(follow_symlinks=False).st_mtime if _safe(e) else 0)

    if dirs:
        with ThreadPoolExecutor(max_workers=min(workers, len(dirs))) as ex:
            futs = {ex.submit(work, e): e for e in dirs}
            for fut in as_completed(futs):
                with lock:
                    done += 1
                if should_stop and should_stop():
                    for f in futs:
                        f.cancel()
                    break
                try:
                    out.append(fut.result())
                except Exception as exc:  # noqa: BLE001
                    log.debug("统计失败: %s", exc)
                if on_progress and (done % 2 == 0 or done == total):
                    on_progress(done=done, total=total, current=futs[fut].name)

    out.sort(key=lambda x: x.size, reverse=True)
    return out[:max_items]


def _safe(e: os.DirEntry) -> bool:
    try:
        return True
    except OSError:
        return False


# ------------------------------------------------------------------ 匹配器
def compile_matcher(patterns: str):
    """把 `*.log;*.tmp;报告*` 编译成一个低开销的匹配函数。

    常见形态走 endswith/startswith（C 实现，比 fnmatch 快一个数量级），
    只有真正带通配符的才退回正则。
    """
    pats = [
        p.strip().lower()
        for p in patterns.replace("；", ";").replace("，", ";").replace(",", ";").split(";")
        if p.strip()
    ]
    if not pats or "*" in pats:
        return lambda name: True

    exact: set[str] = set()
    suffixes: list[str] = []
    prefixes: list[str] = []
    regexes: list[re.Pattern] = []
    for p in pats:
        simple = not any(ch in p for ch in "*?[")
        if simple:
            exact.add(p)
        elif p.startswith("*") and not any(ch in p[1:] for ch in "*?["):
            suffixes.append(p[1:])
        elif p.endswith("*") and not any(ch in p[:-1] for ch in "*?["):
            prefixes.append(p[:-1])
        else:
            regexes.append(re.compile(fnmatch.translate(p), re.IGNORECASE))

    suf = tuple(suffixes)
    pre = tuple(prefixes)

    def match(name: str) -> bool:
        if name in exact:
            return True
        if suf and name.endswith(suf):
            return True
        if pre and name.startswith(pre):
            return True
        if regexes:
            return any(r.match(name) for r in regexes)
        return False

    return match


def _skip_dir(name_low: str, path_low: str) -> bool:
    if name_low in SEARCH_SKIP_DIRS:
        return True
    return any(frag in path_low for frag in SEARCH_SKIP_FRAGMENTS)


# ------------------------------------------------------------------ 搜索
def _scan_dir(
    dirpath: str,
    match,
    *,
    skip_system: bool,
    include_dirs: bool,
    min_size: int,
    max_size: int,
    cutoff: float,
    content: str,
    deadline: float | None,
) -> tuple[list[Entry], list[str], int]:
    """扫描单个目录（工作线程内执行）。返回 (命中, 子目录, 扫描条目数)。"""
    found: list[Entry] = []
    subdirs: list[str] = []
    scanned = 0
    try:
        it = os.scandir(dirpath)
    except OSError:
        return found, subdirs, 0
    with it:
        for e in it:
            scanned += 1
            if scanned % 512 == 0 and deadline and time.perf_counter() > deadline:
                break
            try:
                if e.is_dir(follow_symlinks=False):
                    if _is_link(e):
                        continue
                    low = e.name.lower()
                    if skip_system and _skip_dir(low, e.path.lower()):
                        continue
                    if include_dirs and match(low):
                        st = e.stat(follow_symlinks=False)
                        found.append(Entry(Path(e.path), 0, True, 0, st.st_mtime))
                    subdirs.append(e.path)
                    continue

                low = e.name.lower()
                if not match(low):
                    continue
                st = e.stat(follow_symlinks=False)
                if min_size and st.st_size < min_size:
                    continue
                if max_size and st.st_size > max_size:
                    continue
                if cutoff and st.st_mtime < cutoff:
                    continue
                if content:
                    if st.st_size > 4 * 1024 * 1024:
                        continue
                    if not _contains(Path(e.path), content):
                        continue
                found.append(Entry(Path(e.path), st.st_size, False, 1, st.st_mtime))
            except OSError:
                continue
    return found, subdirs, scanned


def search_files(
    root: Path | str,
    patterns: str,
    *,
    roots: list[Path] | None = None,
    min_size: int = 0,
    max_size: int = 0,
    newer_days: float = 0,
    include_dirs: bool = False,
    skip_system: bool = True,
    limit: int = 2000,
    budget_sec: float = 5.0,
    on_progress=None,
    should_stop=None,
    content: str = "",
) -> SearchResult:
    """按通配符搜索文件，整盘也能在预算时间内返回。

    roots 非空时优先（全盘 = 多个盘根）；budget_sec 为墙钟预算，撞到就带着
    已有结果返回，界面据此提示「已返回部分结果」。
    """
    t0 = time.perf_counter()
    deadline = t0 + budget_sec if budget_sec and budget_sec > 0 else None
    start = [Path(p) for p in (roots or [root])]
    start = [p for p in start if _is_dir(p)]
    match = compile_matcher(patterns)
    cutoff = time.time() - newer_days * 86400 if newer_days > 0 else 0.0
    limit = max(1, int(limit))

    result = SearchResult(roots=start)
    if not start:
        result.elapsed = time.perf_counter() - t0
        return result

    frontier: deque[str] = deque(str(p) for p in start)
    stop_all = False
    last_report = 0.0
    workers = min(16, max(4, (os.cpu_count() or 4) * 2))

    # 不走 with：撞到预算时必须以 wait=False 收尾，否则会等卡住的网络盘任务
    ex = ThreadPoolExecutor(max_workers=workers)
    try:
        while frontier:
            if should_stop and should_stop():
                break
            now = time.perf_counter()
            if deadline and now > deadline:
                result.timed_out = True
                break

            batch = [frontier.popleft() for _ in range(min(len(frontier), 512))]
            futs = [
                ex.submit(
                    _scan_dir, d, match,
                    skip_system=skip_system, include_dirs=include_dirs,
                    min_size=min_size, max_size=max_size, cutoff=cutoff,
                    content=content, deadline=deadline,
                )
                for d in batch
            ]
            wait_for = None if deadline is None else max(0.02, deadline - time.perf_counter())
            try:
                for fut in as_completed(futs, timeout=wait_for):
                    try:
                        files, dirs, cnt = fut.result()
                    except Exception as exc:  # noqa: BLE001
                        log.debug("目录扫描失败: %s", exc)
                        continue
                    result.scanned += cnt
                    result.entries.extend(files)
                    frontier.extend(dirs)
                    if len(result.entries) >= limit:
                        del result.entries[limit:]
                        result.hit_limit = True
                        stop_all = True
                        break
            except FuturesTimeout:
                # 有目录卡住（网络盘/休眠盘）也必须按时返回
                result.timed_out = True
                break
            if stop_all:
                break
            if deadline and time.perf_counter() > deadline:
                result.timed_out = True
                break
            if on_progress and now - last_report > 0.15:
                last_report = now
                on_progress(
                    done=result.scanned, total=0,
                    current=batch[-1] if batch else "",
                    elapsed=round(time.perf_counter() - t0, 2),
                )
    finally:
        ex.shutdown(wait=False, cancel_futures=True)

    result.entries.sort(key=lambda e: (e.mtime, e.path.name.lower()), reverse=True)
    result.elapsed = time.perf_counter() - t0
    if on_progress:
        on_progress(done=result.scanned, total=0, current="", elapsed=round(result.elapsed, 2))
    return result


def _is_dir(p: Path) -> bool:
    try:
        return p.is_dir()
    except OSError:
        return False


def _contains(path: Path, needle: str) -> bool:
    try:
        with open(path, "rb") as f:
            chunk = f.read(4 * 1024 * 1024)
        return needle.encode("utf-8") in chunk or needle.encode("gbk", "ignore") in chunk
    except OSError:
        return False


def find_duplicates(
    root: Path | str,
    *,
    min_size: int = 1024 * 1024,
    on_progress=None,
    should_stop=None,
) -> list[list[Path]]:
    """按 (大小, 前 4KB 摘要) 快速筛重，返回重复组。"""
    import hashlib

    buckets: dict[tuple[int, bytes], list[Path]] = {}
    root = Path(root)
    scanned = 0
    for dirpath, dirnames, filenames in os.walk(root):
        if should_stop and should_stop():
            break
        dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIR_NAMES]
        for name in filenames:
            p = Path(dirpath) / name
            scanned += 1
            if on_progress and scanned % 500 == 0:
                on_progress(done=scanned, total=0, current=name)
            try:
                st = p.stat()
                if st.st_size < min_size:
                    continue
                with open(p, "rb") as f:
                    head = f.read(4096)
                key = (st.st_size, hashlib.md5(head).digest())
                buckets.setdefault(key, []).append(p)
            except OSError:
                continue
    return [v for v in buckets.values() if len(v) > 1]
