"""扫描与搜索 —— os.scandir + 线程池，替代原先单线程逐条 stat。

原版问题：全盘扫描单线程、静默在 5 万文件处截断、没有取消机制。
本版：
- 目录批次并行 + 编译期匹配，边扫边把命中流式抛给界面（不用等扫完）；
- 常用目录（桌面/文档/下载…）优先入队，前一两秒就能看到相关结果；
- 默认不设时间上限，由界面「停止」按钮取消；budget_sec>0 时才做墙钟截断；
- 跳过 junction 防环，卡住的网络盘不会拖死整次搜索。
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

# 搜索时永远跳过的目录：全是缓存/系统垃圾，进得去也没人找
SEARCH_SKIP_ALWAYS = {
    "$recycle.bin", "system volume information", "winsxs", "driverstore", "servicing",
    "$windows.~bt", "$windows.~ws", "windows.old", "node_modules", ".git", ".svn", ".hg",
    "__pycache__", ".venv", "venv", "site-packages", ".gradle", ".m2", "package cache",
    "installer", "catroot", "catroot2", "assembly", "mui", "recovery",
}
# 勾了「包含系统目录」就会进来扫的目录（默认跳过，因为它们太大）
SEARCH_SKIP_SYSTEM = {"windows", "windowsapps", "appdata"}
# 命中路径片段的也跳过（单靠目录名会误伤同名普通目录）
SEARCH_SKIP_FRAGMENTS = ("\\appdata\\local\\packages\\",)
SEARCH_SKIP_FRAGMENTS_SYSTEM = ("\\appdata\\",)

# 常用目录优先入队：整盘搜索时前一两秒就能出「跟自己有关」的结果
PRIORITY_DIRS = ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive")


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
_WILD = ("*", "?", "[")


def compile_matcher(patterns: str):
    """把 `*.log;*.tmp;报告*` 编译成一个低开销的匹配函数。

    规则（按用户直觉）：
    - 不带通配符的词按**片段**匹配：``发票`` 能命中 ``增值税发票2024.pdf``；
      多个片段用空格/分号隔开表示「同时包含」（AND）；
    - 带通配符的词按通配符匹配（OR）；两者都有时，片段必须全部命中，
      且至少命中一个通配符模式。
    - 空串或单独的 ``*`` 表示全匹配。

    常见形态走 substring/endswith/startswith（C 实现，比 fnmatch 快一个数量级），
    只有真正复杂通配符才退回正则。
    """
    raw = patterns.replace("；", ";").replace("，", ";").replace(",", ";")
    pats = [p.strip().lower() for p in raw.replace("\t", " ").split(";") if p.strip()]
    # 片段里再按空格拆：多个词 = 同时包含
    tokens: list[str] = []
    for p in pats:
        if any(ch in p for ch in _WILD):
            tokens.append(p)
        else:
            tokens.extend(w for w in p.split() if w)
    if not tokens or "*" in tokens:
        return lambda name: True

    words: list[str] = []
    suffixes: list[str] = []
    prefixes: list[str] = []
    regexes: list[re.Pattern] = []
    for p in tokens:
        if not any(ch in p for ch in _WILD):
            words.append(p)
        elif p.startswith("*") and not any(ch in p[1:] for ch in _WILD):
            suffixes.append(p[1:])
        elif p.endswith("*") and not any(ch in p[:-1] for ch in _WILD):
            prefixes.append(p[:-1])
        else:
            regexes.append(re.compile(fnmatch.translate(p), re.IGNORECASE))

    suf = tuple(suffixes)
    pre = tuple(prefixes)
    has_wild = bool(suf or pre or regexes)

    def match(name: str) -> bool:
        for w in words:  # 片段必须全部命中
            if w not in name:
                return False
        if not has_wild:
            return True
        if suf and name.endswith(suf):
            return True
        if pre and name.startswith(pre):
            return True
        if regexes:
            return any(r.match(name) for r in regexes)
        return False

    return match


def _skip_dir(name_low: str, path_low: str, *, skip_system: bool = True) -> bool:
    if name_low in SEARCH_SKIP_ALWAYS:
        return True
    if any(frag in path_low for frag in SEARCH_SKIP_FRAGMENTS):
        return True
    if skip_system:
        if name_low in SEARCH_SKIP_SYSTEM:
            return True
        if any(frag in path_low for frag in SEARCH_SKIP_FRAGMENTS_SYSTEM):
            return True
    return False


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
                    if _skip_dir(low, e.path.lower(), skip_system=skip_system):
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


def _is_drive_root(p: Path) -> bool:
    """判断是否「盘根」（C:\\、\\\\server\\share\\），而不是盘里的某个目录。"""
    try:
        s = os.path.normcase(os.path.abspath(str(p)))
        a = os.path.normcase(p.anchor)
    except (OSError, ValueError):
        return False
    return bool(a) and s.rstrip("\\/") == a.rstrip("\\/")


def _seed_dirs(start: list[Path], *, priority: bool) -> list[str]:
    """起始目录顺序：先用户常用目录，再盘根。

    BFS 是按队列顺序消费的，所以把「桌面/文档/下载」放最前面，整盘搜索的头
    一两秒命中的就是用户真正在找的东西，而不是 C:\\Temp 里的日志。
    只在搜盘根时才插「常用目录」—— 指定了具体目录就老老实实只搜那里。
    """
    seeds: list[str] = []
    seen: set[str] = set()

    def add(p: Path | str) -> None:
        s = str(p)
        k = os.path.normcase(s)
        if k in seen:
            return
        seen.add(k)
        seeds.append(s)

    drive_roots = {os.path.normcase(p.anchor) for p in start if _is_drive_root(p)}

    def on_searched_drive(cand: Path) -> bool:
        return os.path.normcase(cand.anchor) in drive_roots

    if priority:
        home = Path(os.environ.get("USERPROFILE") or Path.home())
        for name in PRIORITY_DIRS:
            cand = home / name
            if _is_dir(cand) and on_searched_drive(cand):
                add(cand)
        public = os.environ.get("PUBLIC")
        if public:
            cand = Path(public) / "Desktop"
            if _is_dir(cand) and on_searched_drive(cand):
                add(cand)
    for p in start:
        add(p)
    return seeds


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
    budget_sec: float = 0.0,
    on_progress=None,
    should_stop=None,
    content: str = "",
    on_batch=None,
) -> SearchResult:
    """按通配符搜索文件，边扫边把命中通过 on_batch 抛给界面。

    roots 非空时优先（全盘 = 多个盘根）。budget_sec<=0（默认）表示不限时，
    由调用方通过 should_stop 取消；给了正数才按墙钟截断。
    on_batch(found: list[Entry]) 在扫描线程里被调用，界面拿到后自己排队刷新。
    """
    t0 = time.perf_counter()
    deadline = t0 + budget_sec if budget_sec and budget_sec > 0 else None
    start = [Path(p) for p in (roots or [root])]
    start = [p for p in start if _is_dir(p)]
    # 只有「整盘 / 盘根」这种大范围搜索才跳过系统目录；用户明确指定了某个目录，
    # 说明他就是要翻那里（包括 AppData、Windows），照样扫。
    skip_system = bool(skip_system and any(_is_drive_root(p) for p in start))
    match = compile_matcher(patterns)
    cutoff = time.time() - newer_days * 86400 if newer_days > 0 else 0.0
    limit = max(1, int(limit))

    result = SearchResult(roots=start)
    if not start:
        result.elapsed = time.perf_counter() - t0
        return result

    frontier: deque[str] = deque(_seed_dirs(start, priority=True))
    visited: set[str] = {os.path.normcase(s) for s in frontier}
    stop_all = False
    last_report = 0.0
    workers = min(24, max(6, (os.cpu_count() or 4) * 3))

    # 不走 with：撞到预算/取消时必须以 wait=False 收尾，否则会等卡住的网络盘任务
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
            # 没预算时也给一批留 20 秒容错：真有盘卡死就丢掉这几个目录继续推进
            wait_for = None if deadline is None else max(0.02, deadline - time.perf_counter())
            if wait_for is None:
                wait_for = 20.0
            fresh: list[Entry] = []
            consumed: set[int] = set()

            def consume(fut) -> None:
                nonlocal stop_all
                if id(fut) in consumed:
                    return
                consumed.add(id(fut))
                try:
                    files, dirs, cnt = fut.result()
                except Exception as exc:  # noqa: BLE001
                    log.debug("目录扫描失败: %s", exc)
                    return
                result.scanned += cnt
                for e in files:
                    result.entries.append(e)
                    fresh.append(e)
                for d in dirs:
                    k = os.path.normcase(d)
                    if k not in visited:
                        visited.add(k)
                        frontier.append(d)

            try:
                for fut in as_completed(futs, timeout=wait_for):
                    consume(fut)
            except FuturesTimeout:
                # 有目录卡住（网络盘/休眠盘）：把已完成的收下，其余放弃，继续推进
                for fut in futs:
                    if fut.done():
                        consume(fut)
                    else:
                        fut.cancel()

            # 结果超上限不再提前收工，而是只留「最新的 limit 个」：整盘搜 *.docx
            # 也不会被随便 500 个旧文件占满名额。
            if len(result.entries) > limit:
                result.hit_limit = True
                if len(result.entries) > limit * 2:
                    result.entries.sort(key=lambda e: e.mtime, reverse=True)
                    del result.entries[limit:]

            if fresh and on_batch:
                on_batch(fresh)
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
    del result.entries[limit:]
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
