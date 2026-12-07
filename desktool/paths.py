"""路径与环境探测 —— 全部动态获取，不再硬编码 C:\\Users\\Administrator。"""
from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

APP_DIR_NAME = "DeskTool"


# ---------------------------------------------------------------- 应用目录
def data_dir() -> Path:
    """配置/日志/密钥目录。

    DESKTOOL_DATA_DIR 可覆盖（便携模式，或让自动化测试不污染真实配置）。
    """
    override = os.environ.get("DESKTOOL_DATA_DIR")
    if override:
        return Path(override)
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if not base:
        base = str(Path.home() / "AppData" / "Local")
    return Path(base) / APP_DIR_NAME


def config_file() -> Path:
    return data_dir() / "config.json"


def secret_file() -> Path:
    return data_dir() / "secrets.dat"


def journal_dir() -> Path:
    return data_dir() / "journals"


# ------------------------------------------------------------ 系统关键路径
def windows_dir() -> Path:
    return Path(os.environ.get("SystemRoot") or r"C:\Windows")


def system_drive() -> Path:
    drive = os.environ.get("SystemDrive") or "C:"
    return Path(drive + "\\")


def program_files() -> list[Path]:
    out: list[Path] = []
    for var in ("ProgramFiles", "ProgramFiles(x86)", "ProgramW6432"):
        v = os.environ.get(var)
        if v and Path(v) not in out:
            out.append(Path(v))
    return out


def user_profile() -> Path:
    return Path(os.environ.get("USERPROFILE") or Path.home())


def local_appdata() -> Path:
    """%LOCALAPPDATA% —— 空间清单的默认目录（用户级缓存几乎都堆在这里）。"""
    base = os.environ.get("LOCALAPPDATA")
    if base and Path(base).is_dir():
        return Path(base)
    return user_profile() / "AppData" / "Local"


def roaming_appdata() -> Path:
    base = os.environ.get("APPDATA")
    if base and Path(base).is_dir():
        return Path(base)
    return user_profile() / "AppData" / "Roaming"


def _shell_folder(name: str) -> Path | None:
    """从注册表读真实用户目录，兼容 OneDrive 重定向。"""
    try:
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            value, _ = winreg.QueryValueEx(k, name)
        p = Path(os.path.expandvars(str(value)))
        if p.exists():
            return p
    except OSError:
        pass
    return None


def desktop_dir() -> Path:
    p = _shell_folder("Desktop")
    if p:
        return p
    # 兜底：%USERPROFILE%\Desktop 与 %PUBLIC%\Desktop
    cand = user_profile() / "Desktop"
    if cand.exists():
        return cand
    public = os.environ.get("PUBLIC")
    if public and (Path(public) / "Desktop").exists():
        return Path(public) / "Desktop"
    return cand


def downloads_dir() -> Path:
    p = _shell_folder("{374DE290-123F-4565-9164-39C4925E467B}")
    if p:
        return p
    return user_profile() / "Downloads"


def documents_dir() -> Path:
    p = _shell_folder("Personal")
    if p:
        return p
    return user_profile() / "Documents"


def exist_drives() -> list[Path]:
    """动态枚举所有本地盘，替代写死 C:\\ / D:\\。"""
    drives: list[Path] = []
    if os.name == "nt":
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if mask & (1 << i):
                root = Path(f"{chr(65 + i)}:\\")
                # 1 = DRIVE_REMOVABLE, 2 = FIXED ... 只要固定盘
                try:
                    dtype = ctypes.windll.kernel32.GetDriveTypeW(str(root))
                except Exception:
                    dtype = 0
                if dtype in (2, 3):  # FIXED / REMOTE 都纳入
                    drives.append(root)
    if not drives:
        drives = [system_drive()]
    return drives


def is_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def human_size(num: float) -> str:
    num = float(num)
    neg = num < 0
    num = abs(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if num < 1024 or unit == "TB":
            s = f"{num:.0f} {unit}" if unit == "B" else f"{num:.2f} {unit}"
            return ("-" if neg else "") + s
        num /= 1024
    return f"{num:.2f} TB"


def long_path(p: Path | str) -> str:
    """给 Windows API / 删除操作使用的扩展长度路径。"""
    s = str(p)
    if os.name == "nt" and not s.startswith("\\\\?\\") and len(s) > 240:
        if s.startswith("\\\\"):
            return "\\\\?\\UNC\\" + s[2:]
        return "\\\\?\\" + s
    return s


def resource_path(rel: str) -> Path:
    """兼容 PyInstaller 解包目录与源码运行。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    return Path(__file__).resolve().parent.parent / rel
