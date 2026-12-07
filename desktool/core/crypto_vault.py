"""加密存放区 —— 产物集中存放、原文件隐藏、解密还原到原路径。

分工：
    ``dctf``         只管「字节 ↔ 字节」的加解密，不关心文件放哪
    ``crypto_vault`` 管「加密件存到哪、原文件怎么藏、解密回到哪」

索引（解密时据此还原）：
    ``%LOCALAPPDATA%\\DeskTool\\journals\\crypto_index.json``
    ``{加密文件绝对路径: {"origin": 原路径, "hidden": 加密前的可见性（仅供参考）}}``

可见性规则（单向）：
    加密 → 原文件隐藏（不删除）
    解密 → 写回原路径，并**一律清掉隐藏位**（无论加密前它是不是隐藏的）

索引丢失（换机器、清了 AppData）时退回默认规则：解密到加密文件同目录、
去掉 ``.dctf`` 后缀，相当于普通的「就地解密」。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import dctf, winattr
from .models import CryptoResult
from ..paths import journal_dir

INDEX_FILE = "crypto_index.json"
MAX_ENTRIES = 20_000

_lock = threading.RLock()


# ---------------------------------------------------------------- 索引
def index_path() -> Path:
    return journal_dir() / INDEX_FILE


def _key(path: Path | str) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _load() -> dict[str, dict]:
    try:
        raw = json.loads(index_path().read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    table = raw.get("map") if isinstance(raw, dict) else None
    return table if isinstance(table, dict) else {}


def _save(table: dict[str, dict]) -> None:
    try:
        journal_dir().mkdir(parents=True, exist_ok=True)
        if len(table) > MAX_ENTRIES:
            table = dict(list(table.items())[-MAX_ENTRIES:])
        index_path().write_text(
            json.dumps({"version": 1, "map": table}, ensure_ascii=False, indent=1), "utf-8"
        )
    except OSError:
        pass


def remember(enc: Path, origin: Path, *, was_hidden: bool = False) -> None:
    """记录「加密文件 → 原文件」的对应关系。"""
    with _lock:
        table = _load()
        table[_key(enc)] = {"origin": str(Path(origin).absolute()), "hidden": bool(was_hidden)}
        _save(table)


def origin_of(enc: Path) -> tuple[Path, bool] | None:
    """查加密文件对应的原路径与加密前的可见性（后者仅供参考）。"""
    with _lock:
        item = _load().get(_key(enc))
    if not isinstance(item, dict) or not item.get("origin"):
        return None
    return Path(str(item["origin"])), bool(item.get("hidden", False))


def forget(enc: Path) -> None:
    with _lock:
        table = _load()
        if table.pop(_key(enc), None) is not None:
            _save(table)


def _encrypted_origin_keys() -> set[str]:
    """一次性取出「还有密文存在」的原文件路径集合，避免在循环里反复读索引。"""
    with _lock:
        table = _load()
    keys: set[str] = set()
    for enc_key, item in table.items():
        if not isinstance(item, dict):
            continue
        origin = str(item.get("origin", ""))
        if origin and Path(enc_key).exists():
            keys.add(_key(origin))
    return keys


def prune_index() -> int:
    """清掉指向已不存在的加密文件的条目，返回删除条数。"""
    with _lock:
        table = _load()
        dead = [k for k in table if not Path(k).exists()]
        if dead:
            for k in dead:
                table.pop(k, None)
            _save(table)
        return len(dead)


# ---------------------------------------------------------------- 路径工具
def unique_path(path: Path) -> Path:
    """同名时追加 (2)(3)…，绝不覆盖已有文件。"""
    p = Path(path)
    if not p.exists():
        return p
    for i in range(2, 1000):
        cand = p.with_name(f"{p.stem} ({i}){p.suffix}")
        if not cand.exists():
            return cand
    raise RuntimeError(f"同名文件过多：{p.name}")


def _iter_sources(paths: list[Path], *, exclude: Path | None = None) -> list[tuple[Path, Path]]:
    """展开成 [(文件, 相对路径)]；单文件的相对路径就是它自己的文件名。"""
    out: list[tuple[Path, Path]] = []
    seen: set[str] = set()
    skip_prefix = _key(exclude) + os.sep if exclude else ""
    for raw in paths:
        p = Path(raw)
        try:
            if p.is_dir():
                for r in p.rglob("*"):
                    if not r.is_file():
                        continue
                    k = _key(r)
                    if k in seen or (skip_prefix and k.startswith(skip_prefix)):
                        continue
                    seen.add(k)
                    out.append((r, r.relative_to(p)))
            elif p.is_file():
                k = _key(p)
                if k not in seen:
                    seen.add(k)
                    out.append((p, Path(p.name)))
        except OSError:
            continue
    return out


def _flatten(paths: list[Path]) -> list[Path]:
    return [f for f, _rel in _iter_sources(paths)]


# ---------------------------------------------------------------- 加密
def encrypt_paths(
    paths: list[Path],
    password: str,
    out_dir: Path,
    *,
    hide_original: bool = True,
    on_progress=None,
    should_stop=None,
) -> CryptoResult:
    """加密到 out_dir：保留源目录的相对结构，原文件隐藏（或按需删除）。

    hide_original=True  原文件保留在原处、加隐藏属性（界面固定用这一支）
    hide_original=False 原文件删除，解密时按索引写回原路径

    两种情况解密后都会恢复可见（见 decrypt_paths）。
    """
    res = CryptoResult()
    target_root = Path(out_dir)
    try:
        target_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"存放目录不可用：{target_root}（{exc}）") from exc

    prune_index()
    items = _iter_sources(paths, exclude=target_root)
    known = _encrypted_origin_keys()
    total = len(items)
    for idx, (src, rel) in enumerate(items, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx - 1, total=total, current=src.name)
        if src.suffix.lower() == dctf.SUFFIX:
            res.skipped.append((src, "已是加密文件"))
            continue
        if winattr.is_hidden(src) and _key(src) in known:
            # 上一轮加密留下的隐藏原件，再加密只会多出一份重复密文
            res.skipped.append((src, "已加密过且尚未还原，跳过"))
            continue
        try:
            size = src.stat().st_size
            dst = unique_path(target_root / rel.parent / (rel.name + dctf.SUFFIX))
            dctf.encrypt_file(src, password, out=dst, keep_original=True)
            if hide_original:
                winattr.set_hidden(src, True)
            else:
                src.unlink()
            winattr.notify_shell(src.parent)
            remember(dst, src)
            res.ok.append(src)
            res.outs.append((src, dst))
            res.bytes_done += size
        except Exception as exc:  # noqa: BLE001
            res.failed.append((src, str(exc)))
    if on_progress:
        on_progress(done=total, total=total, current="")
    return res


# ---------------------------------------------------------------- 解密
def _restore_target(enc: Path) -> Path:
    """决定解密写到哪：优先回到加密前的原路径。"""
    info = origin_of(enc)
    if info:
        origin, _was_hidden = info
        if origin.parent.is_dir() and not origin.is_dir():
            # 原位置还留着我们隐藏的原件 → 直接覆盖；否则说明用户后来建了同名文件，另存一份
            if not origin.exists() or winattr.is_hidden(origin):
                return origin
            return unique_path(origin)
    fallback = (
        enc.with_suffix("")
        if enc.suffix.lower() == dctf.SUFFIX
        else enc.with_name(enc.name + ".dec")
    )
    return fallback if not fallback.exists() else unique_path(fallback)


def decrypt_paths(
    paths: list[Path],
    password: str,
    *,
    keep_encrypted: bool = False,
    on_progress=None,
    should_stop=None,
) -> CryptoResult:
    """解密：还原到加密前的原路径，并**一律恢复为可见**（不保留隐藏属性）。

    keep_encrypted=True 保留 .dctf 文件；否则还原成功后删除它（还原语义）。
    """
    res = CryptoResult()
    files = [f for f in _flatten(paths) if dctf.is_encrypted(f)]
    total = len(files)
    for idx, enc in enumerate(files, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx - 1, total=total, current=enc.name)
        try:
            size = enc.stat().st_size
            plain = dctf.decrypt_bytes(enc.read_bytes(), password)
            dst = _restore_target(enc)
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                # 覆盖隐藏件/只读件前先放开这两个属性，否则写入会失败
                attrs = winattr.get_attributes(dst)
                if attrs is not None:
                    cleaned = attrs & ~(winattr.FILE_ATTRIBUTE_READONLY | winattr.FILE_ATTRIBUTE_HIDDEN)
                    if cleaned != attrs:
                        winattr.set_attributes(dst, cleaned)
            dst.write_bytes(plain)
            # 解密结果一律可见：即使加密前它是隐藏的，也不还原隐藏位
            winattr.set_hidden(dst, False)
            winattr.notify_shell(dst)
            if not keep_encrypted:
                enc.unlink()
                forget(enc)
            res.ok.append(enc)
            res.outs.append((enc, dst))
            res.bytes_done += size
        except Exception as exc:  # noqa: BLE001
            res.failed.append((enc, str(exc)))
    if on_progress:
        on_progress(done=total, total=total, current="")
    return res
