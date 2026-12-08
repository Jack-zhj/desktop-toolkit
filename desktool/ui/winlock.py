"""窗口锁定 —— 最大化之后把窗口钉在原地，鼠标拖不动。

Windows 的默认行为：窗口一旦最大化，只要按住标题栏往下拖，系统会先把窗口
「还原」成普通尺寸，再让它跟着鼠标满屏跑；最大化状态下拖边框也一样会触发
还原。用户感受就是「最大化之后鼠标一动，整个界面就乱飞」。

这里用 SetWindowLongPtr(GWL_WNDPROC) 子类化窗口过程，在窗口处于最大化
（IsZoomed）时丢掉系统发来的 SC_MOVE / SC_SIZE，拖动标题栏和边缘都不会
再有反应。放行的有：还原按钮、双击标题栏、Win+↓、最小化、关闭，
所以窗口只是「拖不动」，不会被锁死。
"""
from __future__ import annotations

import ctypes
import os
import tkinter as tk
from ctypes import wintypes

from ..log import get

log = get("winlock")

WM_SYSCOMMAND = 0x0112
SC_SIZE = 0xF000
SC_MOVE = 0xF010
_SC_MASK = 0xFFF0
GA_ROOT = 2
GWL_WNDPROC = -4

# 64 位下 LRESULT 是 64 位整数，用 c_ssize_t 才对得上；32 位自动退化成 32 位
_LRESULT = ctypes.c_ssize_t
_WNDPROC = (
    ctypes.WINFUNCTYPE(_LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    if os.name == "nt"
    else None
)

_user32 = None
_setlong = None
_load_error = ""


def _load() -> None:
    """绑定 user32 里用到的几个函数（只做一次）。非 Windows 直接跳过。"""
    global _user32, _setlong, _load_error
    if _user32 is not None or _load_error or os.name != "nt":
        return
    try:
        u = ctypes.WinDLL("user32", use_last_error=True)
        u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        u.GetAncestor.restype = wintypes.HWND
        u.IsZoomed.argtypes = [wintypes.HWND]
        u.IsZoomed.restype = wintypes.BOOL
        u.ReleaseCapture.argtypes = []
        u.ReleaseCapture.restype = wintypes.BOOL
        u.CallWindowProcW.argtypes = [
            ctypes.c_void_p, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        ]
        u.CallWindowProcW.restype = _LRESULT
        u.DefWindowProcW.argtypes = [
            wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        ]
        u.DefWindowProcW.restype = _LRESULT
        # 32 位 user32 没有 SetWindowLongPtrW，退回 SetWindowLongW
        setter = getattr(u, "SetWindowLongPtrW", None) or u.SetWindowLongW
        setter.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
        setter.restype = ctypes.c_void_p
        _user32, _setlong = u, setter
    except Exception as exc:  # noqa: BLE001
        _load_error = str(exc)
        log.debug("加载 user32 失败：%s", exc)


def hwnd_of(window: tk.Misc) -> int:
    """取 Tk 窗口对应的顶层 HWND；失败返回 0。"""
    try:
        wid = int(window.winfo_id())
    except (tk.TclError, ValueError):
        return 0
    if not wid:
        return 0
    if _user32 is None:
        return wid
    try:
        top = _user32.GetAncestor(wid, GA_ROOT)
        return int(top or wid)
    except Exception:  # noqa: BLE001
        return wid


def is_zoomed(window: tk.Misc) -> bool:
    """窗口当前是否最大化。"""
    _load()
    if _user32 is None:
        try:
            return str(window.state()) == "zoomed"
        except tk.TclError:
            return False
    hwnd = hwnd_of(window)
    if not hwnd:
        return False
    try:
        return bool(_user32.IsZoomed(hwnd))
    except Exception:  # noqa: BLE001
        return False


class WindowLock:
    """最大化时屏蔽系统的移动/缩放命令。

    用法：构造后 install()，关闭窗口前 uninstall()。install 失败（非 Windows、
    句柄取不到、系统拒绝）只是没锁住，不影响其它功能。
    """

    def __init__(self, window: tk.Misc) -> None:
        self.window = window
        self.hwnd = 0
        self.installed = False
        self.blocked = 0          # 被拦下的拖动次数，测试与排查用
        self._proc = None         # 必须留着引用：回收了就是野指针
        self._old = None

    # ------------------------------------------------------------ 安装
    def install(self) -> bool:
        if self.installed:
            return True
        _load()
        if _user32 is None:
            log.debug("窗口锁定不可用：%s", _load_error or "非 Windows")
            return False
        hwnd = hwnd_of(self.window)
        if not hwnd:
            log.debug("窗口锁定失败：取不到窗口句柄")
            return False
        try:
            proc = _WNDPROC(self._dispatch)
        except Exception as exc:  # noqa: BLE001
            log.debug("创建窗口过程回调失败：%s", exc)
            return False
        try:
            old = _setlong(hwnd, GWL_WNDPROC, ctypes.cast(proc, ctypes.c_void_p))
        except Exception as exc:  # noqa: BLE001
            log.debug("子类化窗口失败：%s", exc)
            return False
        if not old:
            log.debug("子类化窗口失败：SetWindowLongPtr 返回空，err=%s", ctypes.get_last_error())
            return False
        self.hwnd = hwnd
        self._proc = proc
        self._old = old
        self.installed = True
        log.info("窗口锁定已启用（最大化时禁用拖动）")
        return True

    def uninstall(self) -> None:
        """恢复原来的窗口过程。必须在窗口 destroy 之前调用。"""
        if not self.installed:
            return
        self.installed = False
        try:
            if self._old:
                _setlong(self.hwnd, GWL_WNDPROC, ctypes.c_void_p(self._old))
        except Exception:  # noqa: BLE001
            log.debug("恢复窗口过程失败", exc_info=True)
        finally:
            self._old = None
            self._proc = None

    # ------------------------------------------------------------ 消息处理
    def _dispatch(self, hwnd, msg, wparam, lparam):  # noqa: ANN001
        try:
            if msg == WM_SYSCOMMAND and (int(wparam) & _SC_MASK) in (SC_MOVE, SC_SIZE):
                if _user32 is not None and _user32.IsZoomed(hwnd):
                    self.blocked += 1
                    # 系统在发 SC_MOVE 之前已经 SetCapture，这里顺手放开，
                    # 免得鼠标被窗口一直抓着
                    try:
                        _user32.ReleaseCapture()
                    except Exception:  # noqa: BLE001
                        pass
                    return 0
        except Exception:  # noqa: BLE001
            log.debug("窗口过程拦截异常", exc_info=True)
        try:
            if self._old:
                return _user32.CallWindowProcW(self._old, hwnd, msg, wparam, lparam)
            return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)
        except Exception:  # noqa: BLE001
            return 0
