"""开机自启（HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run）。

自启指向的是**托盘守护进程**（原生小 exe，约 2 MB），不是界面进程——
开机后只有它待命，用户点托盘才拉起界面。

两条约定：
- 首次运行默认写入启动项（``ensure_default``），用户取消过就不再自动加回来
  —— 用 ``HKCU\\Software\\DeskTool\\AutostartConfigured`` 这个标记区分
  「从没配过」和「用户主动关掉」，托盘守护进程用的是同一个标记；
- 便携/测试模式（``DESKTOOL_DATA_DIR``）一律不碰注册表。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .. import APP_NAME
from ..log import get

log = get("autostart")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = APP_NAME
MARK_KEY = r"Software\DeskTool"
MARK_NAME = "AutostartConfigured"
SILENT_FLAG = "--silent"

STUB_NAME = "桌面小工具_托盘.exe"
STUB_ALIASES = (STUB_NAME, "托盘.exe")
_UNSET = object()


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def stub_exe() -> Path | None:
    """托盘守护程序的位置：打包后在同目录，开发时看 build/dist。"""
    if getattr(sys, "frozen", False):
        base = Path(sys.executable).resolve().parent
        for name in STUB_ALIASES:
            candidate = base / name
            if candidate.is_file():
                return candidate
        return None
    root = _project_root()
    for candidate in (
        root / "assets" / "tray_stub.exe",
        root / "build" / "stub" / "托盘.exe",
        root / "dist" / "桌面小工具" / STUB_NAME,
    ):
        if candidate.is_file():
            return candidate
    return None


def command(
    *,
    frozen: bool | None = None,
    exe: str | Path | None = None,
    script: str | Path | None = None,
    stub: str | Path | None | object = _UNSET,
) -> str:
    """自启命令行：有托盘守护就指向它，否则退回「界面进程 + --silent」。

    ``stub=None`` 表示明确不用守护（测试用），不传则自动查找。
    """
    if stub is _UNSET:
        stub_path = stub_exe()
    else:
        stub_path = Path(stub) if stub else None
    if stub_path is not None:
        # 守护进程也带 --silent：开机时若已有实例在跑，第二次启动只会安静退出，
        # 不会把界面窗口弹出来（守护侧按这个参数决定是否唤醒界面）
        return f'"{stub_path}" {SILENT_FLAG}'

    is_frozen = getattr(sys, "frozen", False) if frozen is None else bool(frozen)
    if is_frozen:
        return f'"{Path(exe or sys.executable)}" {SILENT_FLAG}'
    py = Path(exe or sys.executable)
    pyw = py.with_name("pythonw.exe")     # 源码模式不要留控制台窗口
    if pyw.is_file():
        py = pyw
    entry = Path(script) if script else _project_root() / "run.py"
    return f'"{py}" "{entry}" {SILENT_FLAG}'


def portable() -> bool:
    """便携/测试模式：数据目录被重定向时不碰真实注册表。"""
    return os.name != "nt" or bool(os.environ.get("DESKTOOL_DATA_DIR"))


# ---------------------------------------------------------------- 启动项
def is_enabled(key: str = RUN_KEY, value: str = VALUE_NAME) -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            winreg.QueryValueEx(handle, value)
        return True
    except OSError:
        return False


def enable(key: str = RUN_KEY, value: str = VALUE_NAME, cmd: str | None = None) -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, value, 0, winreg.REG_SZ, cmd or command())
        return True
    except OSError as exc:
        log.warning("写开机启动项失败：%s", exc)
        return False


def disable(key: str = RUN_KEY, value: str = VALUE_NAME) -> bool:
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.DeleteValue(handle, value)
        return True
    except FileNotFoundError:
        return True
    except OSError as exc:
        log.warning("删除开机启动项失败：%s", exc)
        return False


def sync(enabled: bool, *, key: str = RUN_KEY, value: str = VALUE_NAME) -> bool:
    """把注册表状态对齐到期望值（exe 挪位置后自启路径也会跟着更新）。"""
    return enable(key, value) if enabled else disable(key, value)


# ---------------------------------------------------------------- 默认开启
def is_configured() -> bool:
    """用户（或首次运行）是否已经做过选择。托盘守护进程写的是同一个标记。"""
    if os.name != "nt":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, MARK_KEY) as handle:
            winreg.QueryValueEx(handle, MARK_NAME)
        return True
    except OSError:
        return False


def mark_configured() -> None:
    if os.name != "nt":
        return
    import winreg

    try:
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, MARK_KEY, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, MARK_NAME, 0, winreg.REG_DWORD, 1)
    except OSError as exc:
        log.debug("写自启标记失败：%s", exc)


def stored_command(key: str = RUN_KEY, value: str = VALUE_NAME) -> str:
    if os.name != "nt":
        return ""
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            data, _kind = winreg.QueryValueEx(handle, value)
        return str(data)
    except OSError:
        return ""


def ensure_default() -> bool:
    """首次运行默认加入开机启动；用户关过就尊重用户的选择。"""
    if portable():
        return False
    if is_configured():
        if not is_enabled():
            return False
        # 程序目录被挪过：把启动项里的路径更新到当前位置
        if stored_command() != command():
            enable()
            log.info("开机启动：路径已更新为 %s", command())
        return True
    ok = enable()
    mark_configured()
    log.info("开机启动：已默认加入（%s）", command())
    return ok
