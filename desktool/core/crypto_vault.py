"""加密存放区 —— 产物集中存放、原文件隐藏、解密还原到原路径。

分工：
    ``dctf``         只管「字节 ↔ 字节」的加解密，不关心文件放哪
    ``crypto_vault`` 管「加密件存到哪、原文件怎么藏、解密回到哪」

索引（解密时据此还原）：
    ``%LOCALAPPDATA%\\DeskTool\\journals\\crypto_index.json``
    ``{加密文件绝对路径: {"origin": 原路径, "hidden": 原文件本来是隐藏的吗}}``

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


def remember(enc: Path, origin: Path, *, was_hidden: bool) -> None:
    """记录「加密文件 → 原文件」的对应关系。"""
    with _lock:
        table = _load()
        table[_key(enc)] = {"origin": str(Path(origin).absolute()), "hidden": bool(was_hidden)}
        _save(table)


def origin_of(enc: Path) -> tuple[Path, bool] | None:
    """查加密文件对应的原路径与原始隐藏状态。"""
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

    hide_original=True  原文件保留在原处、加隐藏属性（解密可原地还原）
    hide_original=False 原文件删除，解密时按索引写回原路径
    """
    res = CryptoResult()
    target_root = Path(out_dir)
    try:
        target_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"存放目录不可用：{target_root}（{exc}）") from exc

    prune_index()
    items = _iter_sources(paths, exclude=target_root)
    total = len(items)
    for idx, (src, rel) in enumerate(items, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx - 1, total=total, current=src.name)
        if src.suffix.lower() == dctf.SUFFIX:
            res.skipped.append((src, "已是加密文件"))
            continue
        try:
            size = src.stat().st_size
            dst = unique_path(target_root / rel.parent / (rel.name + dctf.SUFFIX))
            was_hidden = winattr.is_hidden(src)
            dctf.encrypt_file(src, password, out=dst, keep_original=True)
            if hide_original:
                winattr.set_hidden(src, True)
            else:
                src.unlink()
            winattr.notify_shell(src.parent)
            remember(dst, src, was_hidden=was_hidden)
            res.ok.append(src)
            res.outs.append((src, dst))
            res.bytes_done += size
        except Exception as exc:  # noqa: BLE001
            res.failed.append((src, str(exc)))
    if on_progress:
        on_progress(done=total, total=total, current="")
    return res


# ---------------------------------------------------------------- 解密
def _restore_target(enc: Path) -> tuple[Path, bool]:
    """决定解密写到哪，返回 (目标路径, 是否需要还原成隐藏)。"""
    info = origin_of(enc)
    if info:
        origin, was_hidden = info
        if origin.parent.is_dir() and not origin.is_dir():
            # 原位置还留着我们隐藏的原件 → 直接恢复；否则说明用户后来建了同名文件，另存一份
            if not origin.exists() or winattr.is_hidden(origin):
                return origin, was_hidden
            return unique_path(origin), was_hidden
    fallback = (
        enc.with_suffix("")
        if enc.suffix.lower() == dctf.SUFFIX
        else enc.with_name(enc.name + ".dec")
    )
    return (fallback if not fallback.exists() else unique_path(fallback)), False


def decrypt_paths(
    paths: list[Path],
    password: str,
    *,
    keep_encrypted: bool = False,
    on_progress=None,
    should_stop=None,
) -> CryptoResult:
    """解密：优先还原到加密前的原路径，并把原文件恢复为可见。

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
            dst, restore_hidden = _restore_target(enc)
            dst.parent.mkdir(parents=True, exist_ok=True)
            if dst.exists():
                # 覆盖隐藏件/只读件前先放开这两个属性，否则写入会失败
                attrs = winattr.get_attributes(dst)
                if attrs is not None:
                    cleaned = attrs & ~(winattr.FILE_ATTRIBUTE_READONLY | winattr.FILE_ATTRIBUTE_HIDDEN)
                    if cleaned != attrs:
                        winattr.set_attributes(dst, cleaned)
            dst.write_bytes(plain)
            winattr.set_hidden(dst, restore_hidden)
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
