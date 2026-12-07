"""系统信息类服务：端口/进程、已装程序、网络连通性。

原版用 wmic + netstat/tasklist 解析文本，Win11 24H2 已移除 wmic。
本版统一走 psutil + winreg，不再依赖外部命令。
"""
from __future__ import annotations

import ctypes
import os
import shlex
import socket
import subprocess
import time
from pathlib import Path

from ..core.models import InstalledApp, PortRow
from ..log import get
from ..paths import long_path

log = get("sysinfo")

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None  # type: ignore[assignment]


# ------------------------------------------------------------------ 端口/进程
def _proc_info(pid: int) -> tuple[str, str]:
    if not psutil or pid <= 0:
        return "", ""
    try:
        p = psutil.Process(pid)
        name = p.name()
        try:
            exe = p.exe()
        except (psutil.AccessDenied, psutil.NoSuchProcess, OSError):
            exe = ""
        return name, exe
    except Exception:  # noqa: BLE001
        return "", ""


def list_ports(*, kind: str = "inet", listening_only: bool = False) -> list[PortRow]:
    if not psutil:
        return []
    rows: list[PortRow] = []
    cache: dict[int, tuple[str, str]] = {}
    try:
        conns = psutil.net_connections(kind=kind)
    except (psutil.AccessDenied, OSError) as exc:
        log.warning("读取连接失败(需要管理员): %s", exc)
        return []
    for c in conns:
        if listening_only and c.status != psutil.CONN_LISTEN:
            continue
        proto = "TCP" if c.type == socket.SOCK_STREAM else "UDP"
        lip = f"{c.laddr.ip}:{c.laddr.port}" if c.laddr else ""
        rip = f"{c.raddr.ip}:{c.raddr.port}" if c.raddr else ""
        pid = c.pid or 0
        if pid and pid not in cache:
            cache[pid] = _proc_info(pid)
        name, exe = cache.get(pid, ("", ""))
        rows.append(
            PortRow(proto, lip, c.laddr.port if c.laddr else 0, rip, c.status or "", pid, name, exe)
        )
    rows.sort(key=lambda r: (r.port, r.proto))
    return rows


def port_owner(port: int) -> list[PortRow]:
    return [r for r in list_ports() if r.port == port]


def kill_process(pid: int, *, force: bool = False) -> str:
    if not psutil:
        return "psutil 未安装"
    try:
        p = psutil.Process(pid)
        name = p.name()
        if force:
            p.kill()
        else:
            p.terminate()
        p.wait(timeout=3)
        return f"已结束 {name} (PID {pid})"
    except Exception as exc:  # noqa: BLE001
        return f"失败: {exc}"


def process_usage(top: int = 30) -> list[tuple[int, str, float, float]]:
    """(pid, name, cpu%, mem MB)"""
    if not psutil:
        return []
    out = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            mi = p.info.get("memory_info")
            out.append((p.info["pid"], p.info["name"] or "", p.cpu_percent(interval=None),
                        (mi.rss / 1024**2) if mi else 0.0))
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda x: x[3], reverse=True)
    return out[:top]


# ------------------------------------------------------------------ 已装程序
_UNINSTALL_KEYS = [
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM", False),
    (r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall", "HKLM-32", False),
    (r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall", "HKCU", False),
]


def _clean_location(raw: str) -> str:
    """注册表里的 InstallLocation 常见写法：带引号、带通配星号、只写盘符。"""
    s = (raw or "").strip().strip('"').strip()
    while s.startswith("*"):
        s = s[1:].strip()
    while s.endswith("*"):
        s = s[:-1].strip()
    return s


def list_installed_apps() -> list[InstalledApp]:
    import winreg

    apps: list[InstalledApp] = []
    seen: set[str] = set()

    for sub, hive_label, _ in _UNINSTALL_KEYS:
        root = winreg.HKEY_CURRENT_USER if hive_label == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        try:
            with winreg.OpenKey(root, sub) as k:
                count = winreg.QueryInfoKey(k)[0]
                for i in range(count):
                    try:
                        name = winreg.EnumKey(k, i)
                        with winreg.OpenKey(k, name) as sk:
                            def gv(field: str, default: str = "") -> str:
                                try:
                                    v, _ = winreg.QueryValueEx(sk, field)
                                    return str(v) if v is not None else default
                                except OSError:
                                    return default

                            if gv("SystemComponent") == "1":
                                continue
                            display = gv("DisplayName").strip()
                            if not display:
                                continue
                            key = display.lower() + "|" + gv("DisplayVersion")
                            if key in seen:
                                continue
                            seen.add(key)
                            try:
                                size_kb = int(gv("EstimatedSize", "0") or 0)
                            except ValueError:
                                size_kb = 0
                            apps.append(
                                InstalledApp(
                                    name=display,
                                    version=gv("DisplayVersion"),
                                    publisher=gv("Publisher"),
                                    size_kb=size_kb,
                                    uninstall=gv("UninstallString"),
                                    location=_clean_location(gv("InstallLocation")),
                                    hive=hive_label,
                                    reg_path=f"{sub}\\{name}",
                                )
                            )
                    except OSError:
                        continue
        except OSError:
            continue
    apps.sort(key=lambda a: a.name.lower())
    return apps


def _split_command(cmd: str) -> tuple[str, list[str]]:
    """把注册表里的 UninstallString 拆成 (exe, args)，兼容带空格且未加引号的路径。"""
    cmd = cmd.strip()
    if not cmd:
        return "", []
    # 1) 已加引号：取引号内为路径
    if cmd[0] == '"':
        end = cmd.find('"', 1)
        if end > 0:
            return cmd[1:end], shlex.split(cmd[end + 1:], posix=False)
    # 2) 形如 C:\...\uninstall.exe /S —— 找第一个 ".exe" 或 ".msi" 结尾的片段
    lower = cmd.lower()
    for token in (".exe", ".msi"):
        idx = lower.find(token)
        if idx > 0:
            cut = idx + len(token)
            head, tail = cmd[:cut], cmd[cut:]
            if head.endswith('"'):
                head = head[:-1].lstrip('"')
            return head.strip(), shlex.split(tail, posix=False)
    # 3) 只有一个 exe 路径
    if lower.endswith(".exe"):
        return cmd, []
    return cmd, []


def start_uninstall(cmd: str) -> tuple[subprocess.Popen | None, str, str]:
    """启动卸载程序，返回 (进程句柄, 提示, 卸载程序路径)。

    句柄为 None 表示通过 shell 启动、拿不到进程对象，此时改用 exe 路径轮询。
    """
    cmd = cmd.strip()
    if not cmd:
        return None, "该程序未提供卸载命令", ""
    exe, args = _split_command(cmd)
    is_msi = cmd.lower().startswith("msiexec") or cmd.lower().endswith(".msi")
    try:
        if args or is_msi:
            proc = subprocess.Popen([exe, *args], shell=False)  # noqa: S603
            return proc, f"已启动卸载程序：{Path(exe).name}", exe
        os.startfile(long_path(exe))  # noqa: S606
        return None, f"已启动卸载程序：{Path(exe).name}", exe
    except (OSError, ValueError) as exc:
        log.info("直接启动失败，尝试 ShellExecute: %s", exc)
        try:
            rc = ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, " ".join(args), None, 1)
            if rc > 32:
                return None, "已请求管理员权限启动卸载程序", exe
            rc2 = ctypes.windll.shell32.ShellExecuteW(None, "open", exe, " ".join(args), None, 1)
            if rc2 > 32:
                return None, f"已启动卸载程序：{Path(exe).name}", exe
            return None, f"启动失败（code {rc}）", exe
        except Exception as exc2:  # noqa: BLE001
            return None, f"启动失败：{exc2}", exe


def run_uninstall(cmd: str) -> str:
    """执行卸载命令：显式拆出 exe 与参数，绝不 shell=True。"""
    _proc, msg, _exe = start_uninstall(cmd)
    return msg


def _running_by_exe(exe: str) -> bool:
    if not psutil or not exe:
        return False
    target = os.path.normcase(os.path.abspath(exe)) if "\\" in exe else exe.lower()
    for p in psutil.process_iter(["pid", "exe", "name"]):
        try:
            path = p.info.get("exe") or ""
            if path and os.path.normcase(os.path.abspath(path)) == target:
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def wait_uninstall(
    proc: subprocess.Popen | None,
    exe: str = "",
    *,
    timeout: float = 300.0,
    should_stop=None,
) -> tuple[bool, str]:
    """等卸载程序结束（用户在向导里点完）。返回 (是否已结束, 说明)。"""
    t0 = time.perf_counter()
    while True:
        if should_stop and should_stop():
            return False, "已取消等待卸载程序"
        if proc is not None:
            code = proc.poll()
            if code is not None:
                return True, "卸载程序已退出" if code == 0 else f"卸载程序退出码 {code}"
        elif exe and not _running_by_exe(exe):
            return True, "卸载程序已退出"
        if time.perf_counter() - t0 > timeout:
            return False, f"等待 {timeout:.0f}s 后卸载程序仍在运行"
        time.sleep(0.4)


def _exe_dir_from_command(cmd: str) -> Path | None:
    exe, _ = _split_command(cmd or "")
    if exe and "\\" in exe:
        p = Path(exe)
        if p.exists():
            return p.parent
    return None


def reveal_app(app) -> tuple[bool, str]:
    """打开安装位置；InstallLocation 为空时退回到卸载程序所在目录。"""
    loc = (getattr(app, "location", "") or "").strip().strip('"')
    if loc and Path(loc).exists():
        os.startfile(long_path(Path(loc)))  # noqa: S606
        return True, f"已打开 {Path(loc).name}"
    fallback = _exe_dir_from_command(getattr(app, "uninstall", ""))
    if fallback and fallback.exists():
        os.startfile(long_path(fallback))  # noqa: S606
        return True, f"已打开卸载程序所在目录：{fallback}"
    return False, f"「{getattr(app, 'name', '')}」没有记录安装位置，可能已被移动或由系统管理。"


def open_location(path: str) -> str:
    p = Path(path) if path else None
    if not p or not p.exists():
        return "安装位置不存在"
    os.startfile(long_path(p))  # noqa: S606
    return f"已打开 {p}"


# ------------------------------------------------------------------ 网络测试
def resolve(host: str) -> tuple[list[str], float, str]:
    t0 = time.perf_counter()
    try:
        infos = socket.getaddrinfo(host, None)
        ips = sorted({i[4][0] for i in infos})
        return ips, (time.perf_counter() - t0) * 1000, ""
    except socket.gaierror as exc:
        return [], (time.perf_counter() - t0) * 1000, str(exc)


def tcp_ping(host: str, port: int, timeout: float = 2.0) -> tuple[bool, float, str]:
    t0 = time.perf_counter()
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        return True, (time.perf_counter() - t0) * 1000, ""
    except OSError as exc:
        return False, (time.perf_counter() - t0) * 1000, str(exc)
    finally:
        s.close()


def udp_probe(host: str, port: int, timeout: float = 1.0, payload: bytes = b"DCT-PROBE") -> tuple[bool, float, str]:
    """UDP 无连接，能收到回应即判定可达；无回应不能证明不通（记为 unknown）。"""
    t0 = time.perf_counter()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(payload, (host, port))
        try:
            s.recvfrom(1024)
            return True, (time.perf_counter() - t0) * 1000, "收到响应"
        except socket.timeout:
            return False, (time.perf_counter() - t0) * 1000, "无响应（UDP 正常现象，不代表不可达）"
        except ConnectionResetError:
            return False, (time.perf_counter() - t0) * 1000, "端口不可达 (ICMP reset)"
    except OSError as exc:
        return False, (time.perf_counter() - t0) * 1000, str(exc)
    finally:
        s.close()


def port_scan(
    host: str,
    ports: list[int],
    *,
    timeout: float = 1.0,
    on_progress=None,
    should_stop=None,
) -> list[tuple[int, bool, float, str]]:
    out: list[tuple[int, bool, float, str]] = []
    for i, port in enumerate(ports, 1):
        if should_stop and should_stop():
            break
        ok, ms, err = tcp_ping(host, port, timeout)
        out.append((port, ok, ms, err))
        if on_progress:
            on_progress(done=i, total=len(ports), current=str(port))
    return out


def parse_ports(text: str) -> list[int]:
    """支持 `80,443` 与 `1-1024` 混合。"""
    ports: list[int] = []
    for part in text.replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            try:
                a, b = part.split("-", 1)
                lo, hi = int(a), int(b)
                if 1 <= lo <= hi <= 65535:
                    ports.extend(range(lo, hi + 1))
            except ValueError:
                continue
        elif part.isdigit():
            p = int(part)
            if 1 <= p <= 65535:
                ports.append(p)
    # 去重保序
    seen: set[int] = set()
    return [p for p in ports if not (p in seen or seen.add(p))]


def local_ip() -> str:
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"
