"""进程间的三件小事：谁在跑、把窗口叫出来、谁该退出。

配合 ``托盘守护.exe``（tools/tray_stub.c 编译出来的原生程序）：
    托盘常驻进程 → 拿 TRAY_MUTEX，点「显示主窗口」时拉起界面或发唤醒事件
    界面进程     → 拿 WINDOW_MUTEX，轮询 SHOW_EVENT，收到就把窗口抬到前台

命名必须与 C 端一致，改名字两边一起改。
"""
from __future__ import annotations

import ctypes
import os
from ctypes import wintypes

from ..log import get

log = get("instance")

TRAY_MUTEX = "Local\\DeskTool-Tray-v2"
WINDOW_MUTEX = "Local\\DeskTool-Window-v2"
SHOW_EVENT = "Local\\DeskTool-ShowRequest-v2"

_ERROR_ALREADY_EXISTS = 183
_EVENT_MODIFY_STATE = 0x0002
_WAIT_OBJECT_0 = 0x0

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateMutexW.restype = wintypes.HANDLE
_kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenMutexW.restype = wintypes.HANDLE
_kernel32.CreateEventW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.CreateEventW.restype = wintypes.HANDLE
_kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_kernel32.OpenEventW.restype = wintypes.HANDLE
_kernel32.SetEvent.argtypes = [wintypes.HANDLE]
_kernel32.SetEvent.restype = wintypes.BOOL
_kernel32.ResetEvent.argtypes = [wintypes.HANDLE]
_kernel32.ResetEvent.restype = wintypes.BOOL
_kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_kernel32.WaitForSingleObject.restype = wintypes.DWORD
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.CloseHandle.restype = wintypes.BOOL

_window_mutex = None      # 进程活着的期间必须一直持有
_show_event = None


def _take_mutex(name: str):
    if os.name != "nt":
        return None
    handle = _kernel32.CreateMutexW(None, True, name)
    if not handle:
        return None
    return handle


def acquire_window() -> bool:
    """拿窗口互斥体；已经有一个界面在跑时返回 False。"""
    global _window_mutex
    if os.name != "nt":
        return True
    handle = _take_mutex(WINDOW_MUTEX)
    if not handle:
        return True                     # 拿不到就当没锁，宁可多开也别打不开
    if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        return False
    _window_mutex = handle
    # 唤醒事件由界面进程创建并一直持有：托盘那边只负责 SetEvent，
    # 若它自己建完就关，事件对象被销毁，信号也就丢了。
    _show_event = _kernel32.CreateEventW(None, True, False, SHOW_EVENT)
    return True


def window_running() -> bool:
    """界面上有没有窗口进程在跑（托盘守护用它决定「拉起」还是「唤醒」）。"""
    if os.name != "nt":
        return False
    handle = _kernel32.OpenMutexW(0x00100000, False, WINDOW_MUTEX)   # SYNCHRONIZE
    if not handle:
        return False
    _kernel32.CloseHandle(handle)
    return True


def tray_running() -> bool:
    """托盘守护进程在不在（界面用它决定要不要顺手把守护拉起来）。"""
    if os.name != "nt":
        return False
    handle = _kernel32.OpenMutexW(0x00100000, False, TRAY_MUTEX)
    if not handle:
        return False
    _kernel32.CloseHandle(handle)
    return True


def request_show() -> bool:
    """请已经在跑的界面把窗口显示出来。"""
    if os.name != "nt":
        return False
    handle = _kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, SHOW_EVENT)
    if not handle:
        handle = _kernel32.CreateEventW(None, True, False, SHOW_EVENT)
    if not handle:
        return False
    try:
        return bool(_kernel32.SetEvent(handle))
    finally:
        _kernel32.CloseHandle(handle)


def poll_show() -> bool:
    """界面进程在 Tk 轮询里调用：托盘是不是在敲门。"""
    global _show_event
    if os.name != "nt":
        return False
    if not _show_event:
        _show_event = _kernel32.CreateEventW(None, True, False, SHOW_EVENT)
        if not _show_event:
            return False
    if _kernel32.WaitForSingleObject(_show_event, 0) == _WAIT_OBJECT_0:
        _kernel32.ResetEvent(_show_event)
        return True
    return False


def release() -> None:
    global _window_mutex, _show_event
    if os.name != "nt":
        return
    for name in ("_window_mutex", "_show_event"):
        handle = globals()[name]
        if handle:
            _kernel32.CloseHandle(handle)
            globals()[name] = None
