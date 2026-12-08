"""扫描与搜索 —— os.scandir + 工作线程直接互相喂目录，替代原先单线程逐条 stat。

本版要点：
- 目录队列由工作线程自己追加，不过主线程中转，省掉「每个目录一个 Future」的开销；
- 编译期匹配 + 命中流式抛给界面（不用等扫完），可随时停止；
- **默认完全不限时**：扫完为止，只有调用方显式给 budget_sec>0 才按墙钟截断；
- 常用目录（桌面/文档/下载…）优先入队，前一两秒就能看到相关结果；
- 跳过 junction 防环，卡住的网络盘不会拖死整次搜索。
"""
from __future__ import annotations

import fnmatch
import os
import queue
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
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


def _skip_dir(name_low: str, parent_low: str, *, skip_system: bool = True) -> bool:
    """是否跳过这个子目录。

    所有 fragment 都含 "appdata"，所以先用一次子串判断挡掉绝大多数目录，
    省去每个目录都拼完整路径再逐条 any() 的开销。
    """
    if name_low in SEARCH_SKIP_ALWAYS:
        return True
    if skip_system and name_low in SEARCH_SKIP_SYSTEM:
        return True
    if "appdata" in name_low or "appdata" in parent_low:
        full = parent_low + "\\" + name_low
        if any(frag in full for frag in SEARCH_SKIP_FRAGMENTS):
            return True
        if skip_system and any(frag in full for frag in SEARCH_SKIP_FRAGMENTS_SYSTEM):
            return True
    return False


def _scan_dir(
    dirpath: str,
    dir_low: str,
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
    """扫描单个目录（工作线程内执行）。返回 (命中, 子目录, 扫描条目数)。

    热路径上的取舍：
    - 名字只 lower 一次，通配符/片段匹配都基于它；
    - Windows 的 scandir 条目自带 stat 缓存，``e.stat()`` 不再多一次系统调用，
      所以只有真命中才取它；
    - 不做 per-entry 路径拼接，只有需要判断 appdata 片段时才拼。
    """
    found: list[Entry] = []
    subdirs: list[str] = []
    scanned = 0
    try:
        it = os.scandir(dirpath)
    except OSError:
        return found, subdirs, 0
    tick = 0
    with it:
        for e in it:
            scanned += 1
            if deadline:
                tick += 1
                if tick >= 512:
                    tick = 0
                    if time.perf_counter() > deadline:
                        break
            try:
                if e.is_dir(follow_symlinks=False):
                    if _is_link(e):
                        continue
                    low = e.name.lower()
                    if _skip_dir(low, dir_low, skip_system=skip_system):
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
                    if not _contains(e.path, content):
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
    workers: int = 0,
) -> SearchResult:
    """按文件名/关键词搜索，边扫边把命中通过 on_batch 抛给界面。

    roots 非空时优先（全盘 = 多个盘根）。
    **budget_sec<=0（默认）表示不限时**，一直扫到目录队列清空为止，
    用户点「停止」时由 should_stop 立刻结束；只有显式给正数才按墙钟截断。

    调度方式：工作线程扫完一个目录后，自己把子目录塞回队列并继续拿下一个，
    主线程只负责收结果、刷界面。比「主线程派发 + 每目录一个 Future」
    少一层往返，目录越碎（源码树、缓存目录）越明显。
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

    n_workers = workers or min(32, max(8, (os.cpu_count() or 4) * 4))
    tasks: queue.SimpleQueue = queue.SimpleQueue()
    cond = threading.Condition()
    state = {"pending": 0, "scanned": 0}     # 已入队但未扫完的目录数 / 已看过的条目数
    buf: list[Entry] = []                    # 待交给界面的新命中
    seeds = _seed_dirs(start, priority=True)
    seen: set[str] = {os.path.normcase(s) for s in seeds}
    stop_flag = threading.Event()

    for seed in seeds:
        tasks.put(seed)
        state["pending"] += 1

    def worker() -> None:
        while True:
            try:
                d = tasks.get(timeout=0.2)
            except queue.Empty:
                if stop_flag.is_set() or state["pending"] <= 0:
                    return
                continue
            if d is None or stop_flag.is_set():
                return
            try:
                files, dirs, cnt = _scan_dir(
                    d, d.lower(), match,
                    skip_system=skip_system, include_dirs=include_dirs,
                    min_size=min_size, max_size=max_size, cutoff=cutoff,
                    content=content, deadline=deadline,
                )
            except Exception as exc:  # noqa: BLE001
                log.debug("目录扫描失败 %s: %s", d, exc)
                files, dirs, cnt = [], [], 0
            with cond:
                state["pending"] -= 1
                state["scanned"] += cnt
                if files:
                    buf.extend(files)
                for sub in dirs:
                    k = os.path.normcase(sub)
                    if k not in seen:
                        seen.add(k)
                        state["pending"] += 1
                        tasks.put(sub)
                cond.notify()

    pool = [threading.Thread(target=worker, daemon=True) for _ in range(n_workers)]
    for th in pool:
        th.start()

    cancelled = False
    last_report = 0.0
    try:
        while True:
            if should_stop and should_stop():
                cancelled = True
                break
            now = time.perf_counter()
            if deadline and now > deadline:
                result.timed_out = True
                break

            with cond:
                if not buf and state["pending"] > 0:
                    cond.wait(0.05)
                fresh, buf[:] = buf[:], []
                pending = state["pending"]
                result.scanned = state["scanned"]

            if fresh:
                result.entries.extend(fresh)
                # 超上限不再提前收工，只留「最新修改的 limit 个」：
                # 整盘搜 *.docx 不会被随便 500 个旧文件占满名额。
                if len(result.entries) > limit:
                    result.hit_limit = True
                    if len(result.entries) > limit * 2:
                        result.entries.sort(key=lambda e: e.mtime, reverse=True)
                        del result.entries[limit:]
                if on_batch:
                    on_batch(fresh)      # 交给界面排队刷新，界面自己限流

            if pending <= 0:
                break
            if on_progress and now - last_report > 0.15:
                last_report = now
                on_progress(
                    done=result.scanned, total=0, current="",
                    elapsed=round(now - t0, 2),
                )
    finally:
        # 先立停止旗，工作线程拿到下一个目录时会直接退出；再用一个总预算收尾，
        # 避免「每个线程各等 0.2 秒」把取消拖成好几秒。
        stop_flag.set()
        for _ in pool:
            tasks.put(None)              # 让阻塞在 get 上的线程立刻醒来
        deadline_join = time.perf_counter() + 0.3
        for th in pool:
            th.join(timeout=max(0.01, deadline_join - time.perf_counter()))

    result.cancelled = cancelled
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


def _contains(path: Path | str, needle: str) -> bool:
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
