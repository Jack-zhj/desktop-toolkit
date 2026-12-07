"""下载整理 —— 复用桌面整理的引擎，只是默认目录不同。"""
from __future__ import annotations

from pathlib import Path

from ...paths import downloads_dir
from .organize import OrganizeTab


class DownloadsTab(OrganizeTab):
    title = "下载整理"
    key = "downloads"
    subtitle = "下载文件夹往往比桌面更乱：按类型归档到「下载整理」，安装包、压缩包各归各位；右键可改名/移动/删除。"
    cfg_section = "organizer_downloads"
    allow_file_edit = True

    def default_root(self) -> Path:
        return downloads_dir()

    def default_sub(self) -> str:
        return "下载整理"
