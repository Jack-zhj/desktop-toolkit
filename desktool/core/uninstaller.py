"""卸载深度清理 —— 卸载程序跑完后，删安装目录、清注册表残留。

为什么需要它：
    绝大多数卸载程序（尤其国产软件）只删自己认识的文件，安装目录里的日志、缓存、
    升级包、残留 DLL 会留下来；注册表里的 Uninstall 项、App Paths、ARPCache 更是常年
    不清理，导致「已卸载但控制面板里还在」。

设计要点：
1. 只删与这个程序确有关联的东西：三处 Uninstall 键（按 DisplayName + 版本匹配）、
   指向安装目录的 App Paths、同名 ARPCache 缓存项；
2. 安装目录先结束占用进程，再删；只读/隐藏/系统文件去属性后重试；
3. 危险路径（盘根、Windows、Program Files 根、用户目录、Desktop/Downloads 等）一律拒绝；
4. 厂商/平台级公共目录（Microsoft、Common Files、Google…）不自动删，报告里说明原因；
5. 无权限的项单独收集，可交给提权子进程（run.py --cleanup-job）重试。
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import tempfile
import time
import winreg
from dataclasses import dataclass, field
from pathlib import Path

from ..log import get
from ..paths import is_admin, local_appdata, program_files, user_profile, windows_dir
from .models import InstalledApp
from .safe_delete import _dir_size as dir_size
from .safe_delete import _on_rm_error, hard_delete, is_dangerous

log = get("uninstaller")

UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
APP_PATHS_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
ARP_CACHE_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Management\ARPCache"

# (显示名, 根键, WOW64 视图)
HIVES: list[tuple[str, int, int]] = [
    ("HKLM", winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
    ("HKLM-32", winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
    ("HKCU", winreg.HKEY_CURRENT_USER, 0),
]

# 直接挂在 Program Files 下、通常代表“一整家厂商/运行库”的目录，不自动删除
GENERIC_DIR_NAMES = {
    "microsoft", "windows", "common files", "program files", "program files (x86)",
    "google", "apple", "mozilla", "intel", "nvidia", "amd", "realtek", "tencent",
    "adobe", "oracle", "java", "python", "dotnet", "microsoft office", "office",
    "steam", "epic games", "windowsapps", "modifiablewindowsapps", "reference assemblies",
}


# ------------------------------------------------------------------ 小工具
def _norm(text: str) -> str:
    return "".join(ch for ch in (text or "").lower() if ch.isalnum())


def _hive(label: str) -> tuple[int, int] | None:
    for name, root, access in HIVES:
        if name.lower() == (label or "").lower():
            return root, access
    return None


def _get(key, name: str) -> str:
    try:
        value, _ = winreg.QueryValueEx(key, name)
        return "" if value is None else str(value)
    except OSError:
        return ""


def _subkeys(key) -> list[str]:
    out: list[str] = []
    i = 0
    while True:
        try:
            out.append(winreg.EnumKey(key, i))
        except OSError:
            break
        i += 1
    return out


def _within(child: Path, parent: Path) -> bool:
    try:
        c = os.path.normcase(os.path.abspath(str(child))).rstrip("\\/")
        p = os.path.normcase(os.path.abspath(str(parent))).rstrip("\\/")
    except OSError:
        return False
    return c != p and c.startswith(p + os.sep)


def _split_exe(cmd: str) -> str:
    from ..services.sysinfo import _split_command

    exe, _args = _split_command(cmd or "")
    return exe


# ------------------------------------------------------------------ 数据模型
@dataclass
class RegTarget:
    """一处注册表残留。"""

    label: str          # HKLM / HKLM-32 / HKCU
    path: str           # 完整子键路径
    reason: str = ""    # 卸载项 / 应用路径 / 缓存项

    @property
    def display(self) -> str:
        return f"{self.label}\\{self.path}"


@dataclass
class DirTarget:
    path: Path
    size: int = 0
    skip: str = ""      # 非空表示不自动删除，并给出原因

    @property
    def ok(self) -> bool:
        return not self.skip


@dataclass
class CleanupPlan:
    app_name: str
    dirs: list[DirTarget] = field(default_factory=list)
    regs: list[RegTarget] = field(default_factory=list)

    @property
    def dir_targets(self) -> list[DirTarget]:
        return [d for d in self.dirs if d.ok]

    @property
    def dir_skipped(self) -> list[DirTarget]:
        return [d for d in self.dirs if not d.ok]

    @property
    def total_size(self) -> int:
        return sum(d.size for d in self.dir_targets)

    @property
    def empty(self) -> bool:
        return not self.dir_targets and not self.regs


@dataclass
class CleanupReport:
    dirs_removed: list[Path] = field(default_factory=list)
    dirs_failed: list[tuple[Path, str]] = field(default_factory=list)
    dirs_skipped: list[tuple[Path, str]] = field(default_factory=list)
    reg_deleted: list[str] = field(default_factory=list)
    reg_missing: list[str] = field(default_factory=list)
    reg_failed: list[tuple[str, str]] = field(default_factory=list)
    need_admin_dirs: list[Path] = field(default_factory=list)
    need_admin_regs: list[RegTarget] = field(default_factory=list)
    killed: list[str] = field(default_factory=list)
    freed: int = 0
    elapsed: float = 0.0

    @property
    def need_admin(self) -> bool:
        return bool(self.need_admin_dirs or self.need_admin_regs)

    @property
    def has_failures(self) -> bool:
        return bool(self.dirs_failed or self.reg_failed or self.need_admin)

    def summary(self) -> str:
        parts: list[str] = []
        if self.dirs_removed:
            parts.append(f"删除安装目录 {len(self.dirs_removed)} 个（释放 {_size_text(self.freed)}）")
        if self.reg_deleted:
            parts.append(f"清理注册表项 {len(self.reg_deleted)} 项")
        if self.reg_missing:
            parts.append(f"{len(self.reg_missing)} 项注册表已不存在")
        if self.killed:
            parts.append(f"结束占用进程 {len(self.killed)} 个")
        if self.dirs_skipped:
            parts.append(f"{len(self.dirs_skipped)} 个目录按规则跳过")
        if self.has_failures:
            need = len(self.need_admin_dirs) + len(self.need_admin_regs)
            if need:
                parts.insert(0, f"失败 {need} 项（需要管理员权限）")
            else:
                parts.insert(0, "有项目没能清理")
        return "；".join(parts) or "没有需要清理的残留"


def _size_text(num: float) -> str:
    from ..paths import human_size

    return human_size(num)


# ------------------------------------------------------------------ 注册表扫描
def find_registry_leftovers(app: InstalledApp, dirs: list[Path] | None = None) -> list[RegTarget]:
    """找出这个程序可能留下的注册表项（只读，不修改）。"""
    out: list[RegTarget] = []
    seen: set[tuple[str, str]] = set()

    def add(label: str, path: str, reason: str) -> None:
        key = (label.lower(), path.lower())
        if key in seen:
            return
        seen.add(key)
        out.append(RegTarget(label, path, reason))

    want = _norm(app.name)
    ver = (app.version or "").strip().lower()

    # 1) 列表读到的那个键，先记上（卸载程序可能删不掉它）
    if app.reg_path and app.hive and _hive(app.hive):
        add(app.hive, app.reg_path, "卸载项")

    # 2) 三处 Uninstall 按名字 + 版本补漏（同一软件常同时存在 64/32/当前用户条目）
    for label, root, access in HIVES:
        try:
            with winreg.OpenKey(root, UNINSTALL_KEY, 0, winreg.KEY_READ | access) as base:
                for name in _subkeys(base):
                    try:
                        with winreg.OpenKey(base, name, 0, winreg.KEY_READ) as sk:
                            display = _get(sk, "DisplayName")
                            dver = _get(sk, "DisplayVersion").strip().lower()
                    except OSError:
                        continue
                    if not display or _norm(display) != want:
                        continue
                    if ver and dver and dver != ver:
                        continue
                    add(label, f"{UNINSTALL_KEY}\\{name}", "卸载项")
        except OSError:
            continue

    # 3) App Paths 指向安装目录的项
    if dirs:
        wanted_dirs = {os.path.normcase(os.path.abspath(str(d))) for d in dirs}
        for label, root, access in HIVES:
            try:
                with winreg.OpenKey(root, APP_PATHS_KEY, 0, winreg.KEY_READ | access) as base:
                    for name in _subkeys(base):
                        try:
                            with winreg.OpenKey(base, name, 0, winreg.KEY_READ) as sk:
                                default = _get(sk, "")
                        except OSError:
                            continue
                        if not default:
                            continue
                        parent = os.path.normcase(os.path.abspath(str(Path(default).parent)))
                        if parent in wanted_dirs:
                            add(label, f"{APP_PATHS_KEY}\\{name}", "应用路径")
            except OSError:
                continue

    # 4) ARPCache 缓存（控制面板「程序和功能」里那层缓存）
    for label, root, access in HIVES:
        try:
            with winreg.OpenKey(root, ARP_CACHE_KEY, 0, winreg.KEY_READ | access) as base:
                for name in _subkeys(base):
                    if _norm(name) == want:
                        add(label, f"{ARP_CACHE_KEY}\\{name}", "缓存项")
        except OSError:
            continue

    return out


# ------------------------------------------------------------------ 目录判定
def _clean_loc(raw: str) -> str:
    s = (raw or "").strip().strip('"').strip()
    while s.startswith("*"):
        s = s[1:].strip()
    while s.endswith("*"):
        s = s[:-1].strip()
    return s


def _exe_dir(cmd: str) -> Path | None:
    exe = _split_exe(cmd)
    if exe and ("\\" in exe or "/" in exe):
        p = Path(exe)
        if p.is_dir():
            return p
        if p.parent.is_dir():
            return p.parent
    return None


def _skip_reason(path: Path) -> str:
    """返回非空表示不该自动删这个目录。"""
    try:
        p = path.resolve()
    except OSError:
        p = path
    if is_dangerous(p):
        return "受保护的系统路径"
    if len(str(p).rstrip("\\/")) <= 3:
        return "盘符根目录"

    low = os.path.normcase(str(p).rstrip("\\/"))
    exact = {os.path.normcase(os.path.abspath(str(x))).rstrip("\\/") for x in
             (windows_dir(), local_appdata(), user_profile(), Path(tempfile.gettempdir()), *program_files())}
    if low in exact:
        return "系统/用户/程序目录本身"
    if low.startswith(os.path.normcase(os.path.abspath(str(windows_dir()))) + os.sep):
        return "位于 Windows 目录内"
    for sub in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "OneDrive",
                "AppData", "AppData\\Local", "AppData\\Roaming", "AppData\\LocalLow"):
        if low == os.path.normcase(os.path.abspath(str(user_profile() / sub))).rstrip("\\/"):
            return f"用户 {sub} 目录"
    if p.name.lower() in GENERIC_DIR_NAMES:
        parents = {os.path.normcase(os.path.abspath(str(pf))).rstrip("\\/") for pf in program_files()}
        if os.path.normcase(os.path.abspath(str(p.parent))).rstrip("\\/") in parents:
            return "疑似厂商/运行库公共目录"
    return ""


def install_dirs_of(app: InstalledApp) -> tuple[list[Path], list[DirTarget]]:
    """返回 (可删除的安装目录, 被跳过的目录及原因)。"""
    cands: list[Path] = []
    loc = _clean_loc(app.location)
    if loc:
        p = Path(loc)
        if p.is_dir():
            cands.append(p)
    d = _exe_dir(app.uninstall)
    if d and d.is_dir():
        cands.append(d)

    # 去重 + 去掉被上层目录包含的子目录（只保留最上层的安装目录）
    uniq: list[Path] = []
    for p in sorted(cands, key=lambda x: len(str(x))):
        if p in uniq:
            continue
        if any(_within(p, q) for q in uniq):
            continue
        uniq.append(p)
    keep: list[Path] = []
    for p in sorted(uniq, key=lambda x: len(str(x))):
        if any(_within(q, p) for q in uniq if q != p):
            continue
        keep.append(p)

    good: list[Path] = []
    skipped: list[DirTarget] = []
    for p in keep:
        reason = _skip_reason(p)
        if reason:
            skipped.append(DirTarget(p, dir_size(p) if p.is_dir() else 0, reason))
        else:
            good.append(p)
    return good, skipped


# ------------------------------------------------------------------ 计划
def make_plan(app: InstalledApp, *, on_progress=None) -> CleanupPlan:
    dirs, skipped = install_dirs_of(app)
    plan = CleanupPlan(app_name=app.name, regs=find_registry_leftovers(app, dirs))
    total = len(dirs)
    for i, d in enumerate(dirs, 1):
        size = dir_size(d)
        plan.dirs.append(DirTarget(d, size))
        if on_progress:
            on_progress(done=i, total=total, current=d.name)
    plan.dirs.extend(skipped)
    return plan


# ------------------------------------------------------------------ 进程
def kill_holders(dirs: list[Path]) -> list[str]:
    """结束从这些目录里启动的进程，否则文件被占用删不掉。"""
    try:
        import psutil
    except ImportError:  # pragma: no cover
        return []
    prefixes = []
    for d in dirs:
        try:
            prefixes.append(os.path.normcase(os.path.abspath(str(d))).rstrip("\\/") + os.sep)
        except OSError:
            continue
    if not prefixes:
        return []
    killed: list[str] = []
    me = os.getpid()
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            if proc.info["pid"] == me:
                continue
            exe = proc.info.get("exe") or ""
            if not exe:
                continue
            if not any(os.path.normcase(exe).startswith(p) for p in prefixes):
                continue
            proc.terminate()
            try:
                proc.wait(1.5)
            except psutil.TimeoutExpired:
                proc.kill()
            killed.append(proc.info.get("name") or exe)
        except Exception:  # noqa: BLE001
            continue
    return killed


def _needs_admin(exc: BaseException) -> bool:
    if isinstance(exc, PermissionError):
        return True
    winerror = getattr(exc, "winerror", None)
    return winerror in (5, 32)


# ------------------------------------------------------------------ 删除目录
def remove_dir(target: DirTarget) -> tuple[bool, int, str, bool]:
    """删除安装目录，返回 (成功, 释放字节, 错误, 是否缺管理员权限)。"""
    p = target.path
    if not p.exists() and not p.is_symlink():
        return True, 0, "", False
    size = target.size or (dir_size(p) if p.is_dir() else 0)
    last = ""
    denied = False
    for attempt in range(3):
        try:
            hard_delete(p)
            return True, size, "", False
        except FileNotFoundError:
            return True, 0, "", False
        except Exception as exc:  # noqa: BLE001
            last = str(exc) or f"{type(exc).__name__}"
            denied = denied or _needs_admin(exc)
            if attempt == 0:
                kill_holders([p])
            time.sleep(0.5 + attempt * 0.5)
    return False, 0, last or "删除失败", denied


def _rmtree_force(path: Path) -> None:
    """提权子进程用：只读/系统属性也强行删。"""

    def onerror(func, p, _exc):  # noqa: ANN001
        try:
            _on_rm_error(func, p, None)
        except Exception:  # noqa: BLE001
            pass

    if path.is_dir():
        shutil.rmtree(path, onerror=onerror)
    elif path.exists():
        path.unlink()


# ------------------------------------------------------------------ 注册表删除
def _delete_branch(label: str, path: str) -> None:
    """递归删掉一个键（先删子键）。权限不足会抛 PermissionError。"""
    hive = _hive(label)
    if not hive:
        raise ValueError(f"未知注册表根键: {label}")
    root, access = hive
    parent_path, _, leaf = path.rpartition("\\")
    if not parent_path or not leaf:
        raise ValueError(f"注册表路径不完整: {path}")
    with winreg.OpenKey(root, parent_path, 0, winreg.KEY_ALL_ACCESS | access) as parent:
        _remove_tree(parent, leaf)


def _remove_tree(parent, leaf: str) -> None:
    with winreg.OpenKey(parent, leaf, 0, winreg.KEY_ALL_ACCESS | winreg.KEY_READ) as key:
        while True:
            try:
                sub = winreg.EnumKey(key, 0)
            except OSError:
                break
            _remove_tree(key, sub)
    winreg.DeleteKey(parent, leaf)


def delete_registry(targets: list[RegTarget], *, on_progress=None) -> tuple[
    list[str], list[str], list[tuple[str, str]], list[RegTarget]
]:
    """删除注册表项，返回 (已删, 已不存在, 失败, 需提权)。"""
    deleted: list[str] = []
    missing: list[str] = []
    failed: list[tuple[str, str]] = []
    need_admin: list[RegTarget] = []
    total = len(targets)
    for i, t in enumerate(targets, 1):
        try:
            _delete_branch(t.label, t.path)
            deleted.append(t.display)
        except FileNotFoundError:
            missing.append(t.display)
        except OSError as exc:
            if _needs_admin(exc):
                need_admin.append(t)
            else:
                failed.append((t.display, str(exc)))
        except Exception as exc:  # noqa: BLE001
            failed.append((t.display, str(exc)))
        if on_progress:
            on_progress(done=i, total=total, current=t.path)
    return deleted, missing, failed, need_admin


# ------------------------------------------------------------------ 执行
def apply_plan(
    plan: CleanupPlan,
    *,
    remove_dirs: bool = True,
    remove_regs: bool = True,
    on_progress=None,
    should_stop=None,
) -> CleanupReport:
    report = CleanupReport()
    t0 = time.perf_counter()
    report.dirs_skipped = [(d.path, d.skip) for d in plan.dir_skipped]

    steps = (len(plan.dir_targets) if remove_dirs else 0) + (len(plan.regs) if remove_regs else 0)
    done = 0

    if remove_dirs and plan.dir_targets:
        if on_progress:
            on_progress(done=0, total=max(steps, 1), current="结束占用进程")
        report.killed = kill_holders([d.path for d in plan.dir_targets])
        for d in plan.dir_targets:
            if should_stop and should_stop():
                break
            ok, freed, err, denied = remove_dir(d)
            if ok:
                report.dirs_removed.append(d.path)
                report.freed += freed
            elif denied:
                report.need_admin_dirs.append(d.path)
            else:
                report.dirs_failed.append((d.path, err))
            done += 1
            if on_progress:
                on_progress(done=done, total=max(steps, 1), current=d.path.name)

    if remove_regs and plan.regs:
        on_progress_cb = None
        if on_progress:
            def on_progress_cb(done=0, total=0, current=""):  # noqa: ANN001
                on_progress(done=min(steps, done + (len(plan.dir_targets) if remove_dirs else 0)),
                            total=max(steps, 1), current=current)

        deleted, missing, failed, need_admin = delete_registry(plan.regs, on_progress=on_progress_cb)
        report.reg_deleted = deleted
        report.reg_missing = missing
        report.reg_failed = failed
        report.need_admin_regs = need_admin

    report.elapsed = time.perf_counter() - t0
    return report


def collect_plan_for(app: InstalledApp, *, on_progress=None) -> CleanupPlan:
    return make_plan(app, on_progress=on_progress)


# ------------------------------------------------------------------ 提权清理
def build_job(report: CleanupReport | None = None, *,
              dirs: list[Path] | None = None,
              regs: list[RegTarget] | None = None) -> dict:
    """把需要管理员权限的项打包成 JSON 任务。"""
    job: dict = {"dirs": [], "regs": []}
    if report is not None:
        job["dirs"] = [str(p) for p in report.need_admin_dirs]
        job["regs"] = [{"label": t.label, "path": t.path} for t in report.need_admin_regs]
    if dirs:
        job["dirs"] = [str(p) for p in dirs]
    if regs:
        job["regs"] = [{"label": t.label, "path": t.path} for t in regs]
    return job


def apply_job(job: dict, *, on_progress=None) -> dict:
    """提权子进程里执行清理，返回结果字典（会被写成 JSON）。"""
    result: dict = {"dirs": [], "regs": [], "killed": []}
    dirs = [Path(str(d)) for d in job.get("dirs", [])]
    if dirs:
        result["killed"] = kill_holders(dirs)
    for i, p in enumerate(dirs, 1):
        try:
            if is_dangerous(p):
                raise PermissionError(f"拒绝删除受保护路径: {p}")
            if p.exists():
                size = dir_size(p)
                _rmtree_force(p)
                result["dirs"].append({"path": str(p), "ok": True, "size": size, "error": ""})
            else:
                result["dirs"].append({"path": str(p), "ok": True, "size": 0, "error": ""})
        except Exception as exc:  # noqa: BLE001
            result["dirs"].append({"path": str(p), "ok": False, "size": 0, "error": str(exc)})
        if on_progress:
            on_progress(done=i, total=len(dirs), current=str(p))

    regs = job.get("regs", []) or []
    for i, item in enumerate(regs, 1):
        label = str(item.get("label", ""))
        path = str(item.get("path", ""))
        try:
            _delete_branch(label, path)
            result["regs"].append({"label": label, "path": path, "ok": True, "error": ""})
        except FileNotFoundError:
            result["regs"].append({"label": label, "path": path, "ok": True, "error": ""})
        except Exception as exc:  # noqa: BLE001
            result["regs"].append({"label": label, "path": path, "ok": False, "error": str(exc)})
        if on_progress:
            on_progress(done=i, total=len(regs), current=path)
    return result


def run_elevated(job: dict, *, timeout: float = 180.0) -> tuple[bool, str, dict | None]:
    """以管理员身份重新启动自己来执行清理（会弹 UAC）。"""
    import sys

    if not job.get("dirs") and not job.get("regs"):
        return False, "没有需要提权的项目", None

    base = Path(tempfile.gettempdir()) / f"desktool_clean_{os.getpid()}_{int(time.time())}"
    job_file = base.with_name(base.name + ".job.json")
    out_file = base.with_name(base.name + ".out.json")
    try:
        job_file.write_text(json.dumps(job, ensure_ascii=False), "utf-8")
    except OSError as exc:
        return False, f"无法写入提权任务：{exc}", None

    if getattr(sys, "frozen", False):
        exe = sys.executable
        params = f'--cleanup-job "{job_file}" --cleanup-result "{out_file}"'
    else:
        script = Path(__file__).resolve().parents[2] / "run.py"
        exe = sys.executable
        params = f'"{script}" --cleanup-job "{job_file}" --cleanup-result "{out_file}"'

    from ctypes import wintypes

    func = ctypes.windll.shell32.ShellExecuteW
    func.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                     wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    func.restype = wintypes.HINSTANCE
    try:
        rc = func(None, "runas", exe, params, None, 1)
    except Exception as exc:  # noqa: BLE001
        return False, f"提权失败：{exc}", None
    code = int(rc) if rc else 0
    if code <= 32:
        return False, f"没有获得管理员权限（code {code}），已跳过 {len(job.get('dirs', [])) + len(job.get('regs', []))} 项", None

    deadline = time.time() + timeout
    while time.time() < deadline:
        if out_file.exists():
            try:
                data = json.loads(out_file.read_text("utf-8"))
                return True, "提权清理完成", data
            except (OSError, json.JSONDecodeError):
                pass
        time.sleep(0.4)
    return False, "提权清理没有在限期内返回结果（可能仍在运行）", None


def admin_hint() -> str:
    return "当前已是管理员" if is_admin() else "当前未以管理员身份运行"
