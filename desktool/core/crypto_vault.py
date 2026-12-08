"""加密存放区 —— 产物集中存放、原文件隐藏、解密还原到原路径。

分工：
    ``dctf``         只管「字节 ↔ 字节」的加解密，不关心文件放哪
    ``crypto_vault`` 管「加密件存到哪、原文件怎么藏、解密回到哪、忘了密码怎么救」

索引（解密时据此还原）：
    ``%LOCALAPPDATA%\\DeskTool\\journals\\crypto_index.json``
    ``{加密文件绝对路径: {"origin": 原路径, "hidden": 加密前可见性,
                            "rk": DPAPI 包起来的救援密钥（可为空）}}``

可见性规则（单向）：
    加密 → 原文件隐藏（不删除）
    解密 → 写回原路径，并**一律清掉隐藏位**（无论加密前它是不是隐藏的）

三重逃生：
    1. 原文件只是隐藏、从不删除 —— 「一键还原」随时把它们显示回来；
    2. 加密时把每份文件的 AES 密钥用 DPAPI（本机+本账户）加密后存进索引，
       忘记密码也能「免密解密」；
    3. 存放目录里写一份 `还原说明.txt`，索引丢了也能照着手工恢复。
"""
from __future__ import annotations

import base64
import json
import os
import threading
from pathlib import Path

from . import dctf, dpapi, winattr
from .models import CryptoResult
from ..paths import journal_dir

INDEX_FILE = "crypto_index.json"
NOTE_FILE = "还原说明.txt"
MAX_ENTRIES = 20_000

NOTE_TEXT = """DeskTool 加密文件还原说明
====================================

1) 用工具还原（推荐）
   打开「桌面小工具 → 文档加密」，把这里的 .dctf 文件加进左侧列表，输入密码点「解密选中」。
   解密成功后文件会自动回到加密前的位置，并恢复可见。

2) 忘记密码怎么办
   原文件在加密时只是被设为「隐藏」，并没有删除：
     - 在资源管理器里打开「查看 → 显示 → 隐藏的项目」即可看到；
     - 或回工具点「忘记密码 · 还原原文件」，一键把原件显示回来。
   另外，加密时若勾选了「记住救援密钥」，本机本账户可以点「本机救援解密」直接解开，
   不需要密码（换电脑或重装系统后该密钥失效）。

3) 手动解密
   .dctf 是 DCTF v2 格式：DCTF + 版本(0x02) + 16 字节 salt + 12 字节 nonce + AES-256-GCM 密文。
   密钥 = PBKDF2-HMAC-SHA256(密码, salt, 200000 次, 32 字节)，头部 33 字节作为 AAD。

请把本文件与加密文件放在一起妥善保存。
"""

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
            json.dumps({"version": 2, "map": table}, ensure_ascii=False, indent=1), "utf-8"
        )
    except OSError:
        pass


def remember(enc: Path, origin: Path, *, was_hidden: bool = False, rescue: str = "") -> None:
    """记录「加密文件 → 原文件」的对应关系（rescue 为 DPAPI 包好的救援密钥）。"""
    with _lock:
        table = _load()
        table[_key(enc)] = {
            "origin": str(Path(origin).absolute()),
            "hidden": bool(was_hidden),
            "rk": rescue or "",
        }
        _save(table)


def origin_of(enc: Path) -> tuple[Path, bool] | None:
    """查加密文件对应的原路径与加密前的可见性（后者仅供参考）。"""
    with _lock:
        item = _load().get(_key(enc))
    if not isinstance(item, dict) or not item.get("origin"):
        return None
    return Path(str(item["origin"])), bool(item.get("hidden", False))


def rescue_of(enc: Path) -> bytes | None:
    """取回该文件的本机救援密钥（32 字节）；没有则 None。"""
    with _lock:
        item = _load().get(_key(enc))
    if not isinstance(item, dict) or not item.get("rk"):
        return None
    try:
        key = dpapi.unprotect(base64.b64decode(str(item["rk"])))
    except Exception:  # noqa: BLE001  换了机器/账户
        return None
    return key or None


def encrypted_of(origin: Path) -> Path | None:
    """反查：原文件（可能还藏着）对应的加密文件。"""
    target = _key(origin)
    with _lock:
        table = _load()
    for enc_key, item in table.items():
        if not isinstance(item, dict):
            continue
        if _key(str(item.get("origin", ""))) == target:
            enc = Path(enc_key)
            if enc.exists():
                return enc
    return None


def forget(enc: Path) -> None:
    with _lock:
        table = _load()
        if table.pop(_key(enc), None) is not None:
            _save(table)


def entries() -> list[tuple[Path, dict]]:
    """当前索引里所有「加密文件还在」的条目。"""
    with _lock:
        table = _load()
    out: list[tuple[Path, dict]] = []
    for enc_key, item in table.items():
        if isinstance(item, dict) and Path(enc_key).exists():
            out.append((Path(enc_key), item))
    return out


def _encrypted_origin_keys() -> set[str]:
    """一次性取出「还有密文存在」的原文件路径集合，避免在循环里反复读索引。"""
    keys: set[str] = set()
    for enc, item in entries():
        origin = str(item.get("origin", ""))
        if origin:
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


def _decrypt_sources(paths: list[Path]) -> tuple[list[Path], list[tuple[Path, str]]]:
    """把用户选的路径解析成「真正的密文列表」。

    支持三种选法：直接选 .dctf、选存放目录、选了还藏着的原文件（靠索引反查密文）。
    返回 (密文, 跳过项及原因)。
    """
    encs: list[Path] = []
    skipped: list[tuple[Path, str]] = []
    seen: set[str] = set()

    def add(enc: Path) -> None:
        k = _key(enc)
        if k not in seen:
            seen.add(k)
            encs.append(enc)

    for f in _flatten(paths):
        if dctf.is_encrypted(f):
            add(f)
            continue
        enc = encrypted_of(f)
        if enc is not None:
            add(enc)
            continue
        skipped.append((f, "不是加密文件（也没找到对应密文）"))
    return encs, skipped


def write_recovery_note(out_dir: Path) -> Path | None:
    """在存放目录写一份「还原说明」，索引丢失时仍能照着做。"""
    try:
        note = Path(out_dir) / NOTE_FILE
        if not note.exists():
            note.write_text(NOTE_TEXT, "utf-8")
        return note
    except OSError:
        return None


# ---------------------------------------------------------------- 加密
def encrypt_paths(
    paths: list[Path],
    password: str,
    out_dir: Path,
    *,
    hide_original: bool = True,
    keep_rescue: bool = True,
    on_progress=None,
    should_stop=None,
) -> CryptoResult:
    """加密到 out_dir：保留源目录的相对结构，原文件隐藏（或按需删除）。

    hide_original=True     原文件保留在原处、加隐藏属性（界面固定用这一支）
    hide_original=False    原文件删除，解密时按索引写回原路径
    keep_rescue=True       把每份文件的密钥用 DPAPI 包起来存进索引，忘记密码也能救

    两种情况解密后都会恢复可见（见 decrypt_paths）。
    """
    res = CryptoResult()
    target_root = Path(out_dir)
    try:
        target_root.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"存放目录不可用：{target_root}（{exc}）") from exc
    write_recovery_note(target_root)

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
            holder: dict[str, bytes] = {}
            dctf.encrypt_file(
                src, password, out=dst, keep_original=True,
                on_key=(lambda k: holder.__setitem__("k", k)) if keep_rescue else None,
            )
            hidden_before = winattr.is_hidden(src)
            if hide_original:
                winattr.set_hidden(src, True)
            else:
                src.unlink()
            rescue = ""
            if keep_rescue and holder.get("k"):
                try:
                    rescue = base64.b64encode(dpapi.protect(holder["k"])).decode("ascii")
                except Exception:  # noqa: BLE001
                    rescue = ""
            remember(dst, src, was_hidden=hidden_before, rescue=rescue)
            winattr.notify_shell(src.parent)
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


def _write_plain(dst: Path, plain: bytes) -> None:
    """把明文写回目标路径：先放开隐藏/只读位，写完再确保可见。"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        attrs = winattr.get_attributes(dst)
        if attrs is not None:
            cleaned = attrs & ~(winattr.FILE_ATTRIBUTE_READONLY | winattr.FILE_ATTRIBUTE_HIDDEN)
            if cleaned != attrs:
                winattr.set_attributes(dst, cleaned)
    dst.write_bytes(plain)
    # 解密结果一律可见：即使加密前它是隐藏的，也不还原隐藏位
    winattr.set_hidden(dst, False)
    winattr.notify_shell(dst)
    winattr.notify_shell(dst.parent)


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
    选中的若是「还藏着的原文件」，会自动反查出对应密文再解密。
    """
    res = CryptoResult()
    files, skipped = _decrypt_sources(paths)
    res.skipped.extend(skipped)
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
            _write_plain(dst, plain)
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


# ---------------------------------------------------------------- 逃生
def restore_originals(
    paths: list[Path] | None = None,
    *,
    delete_encrypted: bool = False,
    on_progress=None,
    should_stop=None,
) -> CryptoResult:
    """一键还原：把还藏着的原文件重新显示出来（不需要密码）。

    paths 为空表示处理索引里所有条目；给了路径则只处理这些路径之下的。
    加密时原文件从没被删除，所以忘密码也能靠它拿回明文。
    """
    res = CryptoResult()
    wanted: list[str] = []
    for raw in paths or []:
        p = raw if isinstance(raw, Path) else Path(raw)
        try:
            wanted.append(_key(p))
        except OSError:
            continue

    def in_scope(candidate: Path) -> bool:
        if not wanted:
            return True
        k = _key(candidate)
        return any(k == w or k.startswith(w + os.sep) for w in wanted)

    todo = [
        (enc, Path(str(item.get("origin", ""))))
        for enc, item in entries()
        if item.get("origin") and in_scope(Path(str(item["origin"])))
    ]
    total = len(todo)
    for idx, (enc, origin) in enumerate(todo, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx - 1, total=total, current=origin.name)
        if not origin.exists():
            res.failed.append((origin, "原文件已不在原处，只能尝试密码/救援解密"))
            continue
        try:
            winattr.set_hidden(origin, False)
            winattr.notify_shell(origin)
            res.ok.append(origin)
            res.outs.append((enc, origin))
            if delete_encrypted and enc.exists():
                enc.unlink()
                forget(enc)
        except Exception as exc:  # noqa: BLE001
            res.failed.append((origin, str(exc)))
    if on_progress:
        on_progress(done=total, total=total, current="")
    return res


def rescue_decrypt(
    paths: list[Path] | None = None,
    *,
    keep_encrypted: bool = False,
    on_progress=None,
    should_stop=None,
) -> CryptoResult:
    """免密解密：用 DPAPI 包着的救援密钥直接解开（限本机、本 Windows 账户）。"""
    res = CryptoResult()
    targets: list[Path] = []
    if paths:
        encs, skipped = _decrypt_sources(paths)
        res.skipped.extend(skipped)
        targets = encs
    else:
        targets = [enc for enc, _item in entries()]

    total = len(targets)
    for idx, enc in enumerate(targets, 1):
        if should_stop and should_stop():
            break
        if on_progress:
            on_progress(done=idx - 1, total=total, current=enc.name)
        try:
            if not dctf.is_encrypted(enc):
                res.skipped.append((enc, "不是加密文件"))
                continue
            key = rescue_of(enc)
            if not key:
                res.failed.append((enc, "没有本机救援密钥（未勾选或换了电脑/账户）"))
                continue
            size = enc.stat().st_size
            plain = dctf.decrypt_with_key(enc.read_bytes(), key)
            dst = _restore_target(enc)
            _write_plain(dst, plain)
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


def vault_stats() -> dict[str, int]:
    """给界面显示用：还有多少份密文、多少份原件还藏着、多少份带救援密钥。"""
    total = hidden = rescue = 0
    for _enc, item in entries():
        total += 1
        origin = Path(str(item.get("origin", "")))
        if origin and origin.exists() and winattr.is_hidden(origin):
            hidden += 1
        if item.get("rk"):
            rescue += 1
    return {"total": total, "hidden": hidden, "rescue": rescue}
