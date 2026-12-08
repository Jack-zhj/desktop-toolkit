"""配置读写（JSON，位于 %LOCALAPPDATA%\\DeskTool\\config.json）。"""
from __future__ import annotations

import json
import threading
from typing import Any

from .paths import config_file, data_dir

_lock = threading.RLock()

DEFAULTS: dict[str, Any] = {
    # 桌面整理
    "organizer": {
        "target_root": "",  # 空 = 桌面\\桌面整理
        "mode": "move",  # move | copy
        "group_by_category": True,
        "keep_shortcuts": True,  # 快捷方式留在桌面
        "keep_recent_days": 0,  # >0 时近 N 天修改的文件不动
        "include_folders": False,
        "skip_hidden": True,
    },
    # 文件搜索：默认 C 盘，边扫边出结果（不限时，可随时停止）
    "search": {
        "scope": "drive",  # drive | all | custom
        "drive": "",
        "dir": "",
        "pattern": "",          # 空 = 不按名字过滤；否则按片段/通配符匹配
        "limit": 2000,
        "min_mb": "",
        "days": "",
        "content": "",
        "skip_system": True,    # 跳过 Windows / AppData 等系统目录
    },
    # 空间清单：默认 AppData
    "sizes": {
        "root": "",
    },
    # 清理
    "cleaner": {
        "to_recycle": False,  # 默认直删（临时文件进回收站没意义）
    },
    # 文档加密：存放目录第一次加密时询问，之后沿用
    "crypto": {
        "target_dir": "",          # 加密件集中存放目录（空 = 还没问过）
        "hide_original": True,     # 加密后隐藏原文件（固定行为，仅作旧配置兼容）
        "keep_encrypted": False,   # 解密还原后是否保留 .dctf
        "keep_rescue": True,       # 记住救援密钥（DPAPI 保护，忘密码可免密解密）
    },
    # 界面
    "ui": {
        "window": "1200x780",
        "last_dir": "",
        "confirm_before_run": True,
    },
}


class Config:
    def __init__(self) -> None:
        self._data: dict[str, Any] = json.loads(json.dumps(DEFAULTS))
        self.load()

    # ---------------------------------------------------------- 读写
    def load(self) -> None:
        with _lock:
            try:
                raw = json.loads(config_file().read_text("utf-8"))
            except (OSError, ValueError):
                return
            if isinstance(raw, dict):
                self._data = _merge(self._data, raw)

    def save(self) -> None:
        with _lock:
            try:
                data_dir().mkdir(parents=True, exist_ok=True)
                config_file().write_text(
                    json.dumps(self._data, ensure_ascii=False, indent=2), "utf-8"
                )
            except OSError:
                pass

    # ---------------------------------------------------------- 访问
    def get(self, section: str, key: str, default: Any = None) -> Any:
        with _lock:
            return self._data.get(section, {}).get(key, default)

    def set(self, section: str, key: str, value: Any) -> None:
        with _lock:
            self._data.setdefault(section, {})[key] = value

    def section(self, name: str) -> dict[str, Any]:
        with _lock:
            return dict(self._data.get(name, {}))


def _merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


config = Config()
