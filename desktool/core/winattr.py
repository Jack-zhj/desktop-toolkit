"""Windows 文件属性读写 —— 隐藏/只读属性的设置与清除。

加密后把原文件设为隐藏（不删除），解密还原时再清掉隐藏位，
因此这里只做「属性位」操作，不碰文件内容。
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

from ..paths import long_path

FILE_ATTRIBUTE_READONLY = 0x1
FILE_ATTRIBUTE_HIDDEN = 0x2
FILE_ATTRIBUTE_SYSTEM = 0x4

_INVALID = 0xFFFFFFFF
_SHCNE_UPDATEITEM = 0x00002000
_SHCNF_PATHW = 0x0005


def _usable() -> bool:
    return os.name == "nt"


def get_attributes(path: Path | str) -> int | None:
    """读取文件属性；失败返回 None（非 Windows 也返回 None）。"""
    if not _usable():
        return None
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(long_path(path)))
    except Exception:  # noqa: BLE001
        return None
    if attrs == _INVALID or attrs < 0:
        return None
    return int(attrs)


def set_attributes(path: Path | str, attrs: int) -> bool:
    if not _usable():
        return False
    try:
        return bool(ctypes.windll.kernel32.SetFileAttributesW(str(long_path(path)), int(attrs)))
    except Exception:  # noqa: BLE001
        return False


def is_hidden(path: Path | str) -> bool:
    attrs = get_attributes(path)
    return bool(attrs is not None and attrs & FILE_ATTRIBUTE_HIDDEN)


def set_hidden(path: Path | str, hidden: bool = True) -> bool:
    """设置/清除隐藏属性，保留其它属性位。文件不存在或失败返回 False。"""
    attrs = get_attributes(path)
    if attrs is None:
        return False
    new = (attrs | FILE_ATTRIBUTE_HIDDEN) if hidden else (attrs & ~FILE_ATTRIBUTE_HIDDEN)
    if new == attrs:
        return True
    return set_attributes(path, new)


def notify_shell(path: Path | str) -> None:
    """通知资源管理器刷新该条目，免得用户按 F5 才看见变化。"""
    if not _usable():
        return
    try:
        ctypes.windll.shell32.SHChangeNotify(
            _SHCNE_UPDATEITEM, _SHCNF_PATHW, str(long_path(path)), None
        )
    except Exception:  # noqa: BLE001
        pass
