"""数据模型 —— 用 dataclass 替代原先 sz/path/chk/del/ld 这类短键字典。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CleanItem:
    """一个可清理目标。

    kind:
        path     删除该路径本身
        contents 只删除目录内的子项（保留目录）
        glob     删除目录内匹配 pattern 的文件
        recycle  清空回收站
    """

    name: str
    path: Path
    group: str
    risk: str = "safe"  # safe | careful | danger
    needs_admin: bool = False
    size: int = 0
    exists: bool = True
    kind: str = "path"
    pattern: str = ""
    note: str = ""

    @property
    def risk_label(self) -> str:
        return {"safe": "安全", "careful": "谨慎", "danger": "危险"}.get(self.risk, self.risk)


@dataclass
class CleanResult:
    deleted: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    freed: int = 0

    @property
    def ok(self) -> bool:
        return not self.failed


@dataclass
class OrganizeAction:
    """整理动作：把 src 归入 category 类别。"""

    src: Path
    category: str
    size: int = 0
    dst: Path | None = None
    reason: str = ""  # 保留原因（非空表示不动作）
    chosen: bool = True

    @property
    def is_skip(self) -> bool:
        return bool(self.reason)


@dataclass
class OrganizeResult:
    moved: list[tuple[Path, Path]] = field(default_factory=list)
    skipped: list[tuple[Path, str]] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    total_size: int = 0
    journal: Path | None = None


@dataclass
class Entry:
    """目录条目（文件清单/搜索共用）。"""

    path: Path
    size: int
    is_dir: bool = False
    count: int = 0
    mtime: float = 0.0


@dataclass
class SearchResult:
    """一次搜索的结果与度量（用于界面显示「用时 / 是否截断」）。"""

    entries: list[Entry] = field(default_factory=list)
    scanned: int = 0
    elapsed: float = 0.0
    timed_out: bool = False   # 撞到时间预算（默认不限时，只有显式给预算才会有）
    hit_limit: bool = False   # 撞到结果条数上限
    cancelled: bool = False   # 用户中途点了「停止」
    roots: list[Path] = field(default_factory=list)

    @property
    def truncated(self) -> bool:
        return self.timed_out or self.hit_limit


@dataclass
class PortRow:
    proto: str
    local: str
    port: int
    remote: str = ""
    status: str = ""
    pid: int = 0
    process: str = ""
    exe: str = ""


@dataclass
class InstalledApp:
    name: str
    version: str = ""
    publisher: str = ""
    size_kb: int = 0
    uninstall: str = ""
    location: str = ""
    hive: str = ""          # HKLM / HKLM-32 / HKCU
    reg_path: str = ""      # 完整卸载项子键路径，卸载后用于清残留


@dataclass
class CryptoResult:
    ok: list[Path] = field(default_factory=list)
    failed: list[tuple[Path, str]] = field(default_factory=list)
    bytes_done: int = 0
    outs: list[tuple[Path, Path]] = field(default_factory=list)      # (源文件, 结果文件)
    skipped: list[tuple[Path, str]] = field(default_factory=list)    # (文件, 跳过原因)
