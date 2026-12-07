"""DeskTool v2 —— 桌面小工具重构版。

分层：
    core     纯逻辑，不依赖 Tk，可单测
    services 业务编排，输入/输出为 dataclass
    ui       Tk 视图层，只负责渲染与事件
"""

__version__ = "2.0.0"
APP_NAME = "桌面小工具"
