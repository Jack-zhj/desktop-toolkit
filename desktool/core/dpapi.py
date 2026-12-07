"""DPAPI 凭据存储 —— 用 Windows 用户级 DPAPI 加密后落盘。

原来 `_dc_save_config` 把 `目录\\n密码` 明文写进 ~/.desk_crypto_config，
任何能读到该文件（或同步到网盘）的人都能拿到密码。现在：
  - 密码经 CryptProtectData 加密（只有当前 Windows 用户能解）；
  - 落盘前已 base64，配置里不再出现明文。
"""
from __future__ import annotations

import base64
import ctypes
import json
from ctypes import wintypes
from pathlib import Path

from ..log import get
from ..paths import data_dir, secret_file

log = get("dpapi")

CRYPTPROTECT_UI_FORBIDDEN = 0x1


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _DataBlob:
    buf = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))


def protect(data: bytes) -> bytes:
    if not data:
        return b""
    inb = _blob(data)
    outb = _DataBlob()
    ok = ctypes.windll.crypt32.CryptProtectData(
        ctypes.byref(inb), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(outb)
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptProtectData 失败")
    try:
        return ctypes.string_at(outb.pbData, outb.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(outb.pbData)


def unprotect(blob: bytes) -> bytes:
    if not blob:
        return b""
    inb = _blob(blob)
    outb = _DataBlob()
    ok = ctypes.windll.crypt32.CryptUnprotectData(
        ctypes.byref(inb), None, None, None, None, CRYPTPROTECT_UI_FORBIDDEN, ctypes.byref(outb)
    )
    if not ok:
        raise OSError(ctypes.get_last_error(), "CryptUnprotectData 失败")
    try:
        return ctypes.string_at(outb.pbData, outb.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(outb.pbData)


# ------------------------------------------------------------------ 便捷读写
def _load_all() -> dict[str, str]:
    try:
        raw = json.loads(Path(secret_file()).read_text("utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def save_secret(name: str, value: str) -> None:
    data = _load_all()
    data[name] = base64.b64encode(protect(value.encode("utf-8"))).decode("ascii")
    p = Path(secret_file())
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data), "utf-8")
    try:
        p.chmod(0o600)
    except OSError:
        pass


def load_secret(name: str) -> str:
    data = _load_all()
    b64 = data.get(name)
    if not b64:
        return ""
    try:
        return unprotect(base64.b64decode(b64)).decode("utf-8")
    except Exception as exc:  # noqa: BLE001
        log.warning("读取 DPAPI 凭据失败: %s", exc)
        return ""


def forget_secret(name: str) -> None:
    data = _load_all()
    if name in data:
        data.pop(name)
        Path(secret_file()).write_text(json.dumps(data), "utf-8")


def secret_store_ready() -> bool:
    return (data_dir() / "secrets.dat").exists()
