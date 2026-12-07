"""DCTF v2 文件加密格式。

v1（原工具）: MD5(密码) 作 AES-128-CBC 密钥，无盐、无迭代、无 MAC —— 可离线爆破且密文可篡改。
v2（本版）  : PBKDF2-HMAC-SHA256(200k) 派生 32 字节密钥 + AES-256-GCM（AEAD），
              盐与 nonce 随机，头部作为 AAD 参与认证，密码错/文件被改都会校验失败。

文件布局（v2）:
    [0:4]   b"DCTF"
    [4]     0x02
    [5:21]  salt (16)
    [21:33] nonce (12)
    [33:]   AES-GCM 密文（含 16 字节 tag）

v1 仍可解密（只读兼容），用于处理旧数据。
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from Crypto.Cipher import AES
from Crypto.Hash import SHA256
from Crypto.Protocol.KDF import PBKDF2

MAGIC = b"DCTF"
VERSION = 2
SALT_LEN = 16
NONCE_LEN = 12
KEY_LEN = 32
ITERATIONS = 200_000
SUFFIX = ".dctf"
MAX_INMEMORY = 1 << 31  # 2 GiB 上限保护


def _key(password: str, salt: bytes) -> bytes:
    return PBKDF2(
        password.encode("utf-8"), salt, dkLen=KEY_LEN, count=ITERATIONS, hmac_hash_module=SHA256
    )


def is_encrypted(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(4) == MAGIC
    except OSError:
        return False


def encrypt_bytes(data: bytes, password: str) -> bytes:
    salt = os.urandom(SALT_LEN)
    nonce = os.urandom(NONCE_LEN)
    header = MAGIC + bytes([VERSION]) + salt + nonce
    cipher = AES.new(_key(password, salt), AES.MODE_GCM, nonce=nonce)
    cipher.update(header)
    body, tag = cipher.encrypt_and_digest(data)
    return header + body + tag


def decrypt_bytes(blob: bytes, password: str) -> bytes:
    if blob[:4] == MAGIC:
        ver = blob[4]
        if ver != VERSION:
            raise ValueError(f"不支持的文件版本: {ver}")
        salt = blob[5 : 5 + SALT_LEN]
        nonce = blob[5 + SALT_LEN : 5 + SALT_LEN + NONCE_LEN]
        header = blob[: 5 + SALT_LEN + NONCE_LEN]
        body = blob[len(header) :]
        if len(body) < 16:
            raise ValueError("文件已损坏（长度不足）")
        cipher = AES.new(_key(password, salt), AES.MODE_GCM, nonce=nonce)
        cipher.update(header)
        try:
            return cipher.decrypt_and_verify(body[:-16], body[-16:])
        except ValueError as exc:
            raise ValueError("密码错误或文件已被篡改") from exc
    return _decrypt_v1(blob, password)


def _decrypt_v1(blob: bytes, password: str) -> bytes:
    """旧格式尽力兼容：MD5 密钥 + AES-CBC，前 16 字节为 IV。"""
    if len(blob) < 32:
        raise ValueError("不是有效的加密文件")
    key = hashlib.md5(password.encode("utf-8")).digest()
    iv, body = blob[:16], blob[16:]
    if len(body) % 16:
        raise ValueError("不是有效的加密文件（长度非法）")
    try:
        plain = AES.new(key, AES.MODE_CBC, iv=iv).decrypt(body)
    except ValueError as exc:
        raise ValueError("旧版文件解密失败") from exc
    pad = plain[-1] if plain else 0
    if 1 <= pad <= 16 and plain.endswith(bytes([pad]) * pad):
        plain = plain[:-pad]
    return plain


# ------------------------------------------------------------------ 文件级
def _out_name(path: Path, decrypt: bool) -> Path:
    if decrypt:
        if path.suffix.lower() == SUFFIX:
            return path.with_suffix("")
        return path.with_name(path.name + ".dec")
    return path.with_name(path.name + SUFFIX)


def encrypt_file(
    path: Path, password: str, *, keep_original: bool = True, out: Path | None = None
) -> Path:
    """加密单个文件。

    out 为空时写到同目录（追加 .dctf）；指定 out 时按调用方给的路径写，
    目录不存在会自动创建（加密文件集中存放时用）。
    """
    p = Path(path)
    size = p.stat().st_size
    if size > MAX_INMEMORY:
        raise ValueError(f"文件过大（{size} 字节），请分卷处理")
    blob = encrypt_bytes(p.read_bytes(), password)
    if out is None:
        target = _out_name(p, decrypt=False)
        if target.exists():
            target = target.with_name(target.name + ".2")
    else:
        target = Path(out)
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(blob)
    if not keep_original:
        p.unlink()
    return target


def decrypt_file(
    path: Path, password: str, *, keep_original: bool = True, out: Path | None = None
) -> Path:
    """解密单个文件；out 指定还原目标（如原路径），空则写到同目录。"""
    p = Path(path)
    blob = p.read_bytes()
    plain = decrypt_bytes(blob, password)
    if out is None:
        target = _out_name(p, decrypt=True)
        if target.exists():
            target = target.with_name(target.name + ".2")
    else:
        target = Path(out)
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(plain)
    if not keep_original:
        p.unlink()
    return target


def encrypt_tree(  # noqa: C901
    paths: list[Path],
    password: str,
    *,
    keep_original: bool = True,
    on_progress=None,
    should_stop=None,
):
    """批量加密，返回 (成功, 失败, 字节数)。"""
    from .models import CryptoResult

    files = _expand(paths)
    res = CryptoResult()
    total = len(files)
    for idx, f in enumerate(files, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx, total=total, current=f.name)
        try:
            encrypt_file(f, password, keep_original=keep_original)
            res.ok.append(f)
            res.bytes_done += f.stat().st_size
        except Exception as exc:  # noqa: BLE001
            res.failed.append((f, str(exc)))
    return res


def decrypt_tree(
    paths: list[Path],
    password: str,
    *,
    keep_original: bool = True,
    on_progress=None,
    should_stop=None,
):
    from .models import CryptoResult

    files = [f for f in _expand(paths) if is_encrypted(f)]
    res = CryptoResult()
    total = len(files)
    for idx, f in enumerate(files, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx, total=total, current=f.name)
        try:
            decrypt_file(f, password, keep_original=keep_original)
            res.ok.append(f)
            res.bytes_done += f.stat().st_size
        except Exception as exc:  # noqa: BLE001
            res.failed.append((f, str(exc)))
    return res


def _expand(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    for raw in paths:
        p = Path(raw)
        if p.is_dir():
            for r in p.rglob("*"):
                try:
                    if r.is_file():
                        out.append(r)
                except OSError:
                    continue
        elif p.is_file():
            out.append(p)
    return out
