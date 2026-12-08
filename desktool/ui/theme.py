"""界面主题 —— 一套克制、统一的设计变量与 ttk 样式。

设计原则：
1. 只有一个强调色（蓝），其余全部是中性灰阶，颜色只用来表达风险与状态；
2. 层级靠「背景 + 1px 描边 + 间距」表达，不靠彩块；
3. 所有可点击元素高度一致（32px），字号只有 4 档。
"""
from __future__ import annotations

import ctypes
import sys
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk

# ---------------------------------------------------------------- 颜色
BG = "#f5f6f8"          # 窗口底色
SIDEBAR = "#ffffff"     # 侧栏
CARD = "#ffffff"        # 卡片
BORDER = "#e6e8ed"      # 描边
BORDER_STRONG = "#d6dae1"
TEXT = "#1b1f26"
MUTED = "#697180"
FAINT = "#9aa2af"
ACCENT = "#2563eb"
ACCENT_HOVER = "#1d4ed8"
ACCENT_SOFT = "#eaf1ff"
OK = "#12833b"
WARN = "#b45309"
DANGER = "#c02626"
DANGER_SOFT = "#fdf0f0"
ROW_HOVER = "#f3f6fb"
STRIPE = "#fafbfc"
HEAD = "#f7f8fa"

TAG_STYLES = {
    "danger": (DANGER, "#fdf2f2"),
    "careful": (WARN, "#fdf8ec"),
    "safe": (OK, CARD),
    "muted": (FAINT, CARD),
}

# ---------------------------------------------------------------- 字体
FAMILY = "Microsoft YaHei UI"
MONO = "Consolas"


def enable_dpi_awareness() -> None:
    """Per-Monitor V2 优先，失败逐级回退，避免高分屏发虚。"""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass


def pick_font(root: tk.Misc) -> str:
    global FAMILY
    try:
        families = set(tkfont.families(root))
    except tk.TclError:
        return FAMILY
    for name in ("Microsoft YaHei UI", "微软雅黑", "Microsoft YaHei", "Segoe UI", "Tahoma"):
        if name in families:
            FAMILY = name
            return name
    return "TkDefaultFont"


def f(size: int, weight: str = "normal") -> tuple:
    return (FAMILY, size, weight) if weight != "normal" else (FAMILY, size)


def setup(root: tk.Tk) -> ttk.Style:
    family = pick_font(root)

    for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkTooltipFont"):
        try:
            tkfont.nametofont(name).configure(family=family, size=10)
        except tk.TclError:
            pass

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    root.configure(bg=BG)
    style.configure(".", background=BG, foreground=TEXT, font=f(10))
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=CARD)
    style.configure("Side.TFrame", background=SIDEBAR)
    style.configure("Status.TFrame", background=CARD)

    # --- 标签
    style.configure("TLabel", background=BG, foreground=TEXT, font=f(10))
    style.configure("Muted.TLabel", background=BG, foreground=MUTED, font=f(9))
    style.configure("Faint.TLabel", background=BG, foreground=FAINT, font=f(9))
    style.configure("Card.TLabel", background=CARD, foreground=TEXT, font=f(10))
    style.configure("CardMuted.TLabel", background=CARD, foreground=MUTED, font=f(9))
    style.configure("CardFaint.TLabel", background=CARD, foreground=FAINT, font=f(9))
    style.configure("H1.TLabel", background=BG, foreground=TEXT, font=f(16, "bold"))
    style.configure("H2.TLabel", background=CARD, foreground=TEXT, font=f(10, "bold"))
    style.configure("Sub.TLabel", background=BG, foreground=MUTED, font=f(9))
    style.configure("Stat.TLabel", background=CARD, foreground=TEXT, font=f(15, "bold"))
    style.configure("StatCap.TLabel", background=CARD, foreground=MUTED, font=f(9))
    style.configure("Accent.TLabel", background=CARD, foreground=ACCENT, font=f(10, "bold"))

    # --- 按钮：统一 32px 高
    # width=0 很关键：Windows 的 vista 主题默认给 TButton 设了 -width -11
    # （「最少 11 字符宽」），于是「打开」这种两个字的按钮也被撑到 117px，
    # 一排按钮之间全是空白，看着又松又乱。置 0 后按钮按文字自然收缩，
    # 子样式（Primary/Danger/CardGhost…）都从这里继承。
    style.configure(
        "TButton", width=0, padding=(13, 6), background=CARD, foreground=TEXT,
        bordercolor=BORDER_STRONG, lightcolor=CARD, darkcolor=CARD,
        relief="solid", borderwidth=1, focusthickness=0, font=f(10),
    )
    style.map(
        "TButton",
        background=[("pressed", "#eef1f5"), ("active", "#f4f6f9"), ("disabled", "#f6f7f9")],
        foreground=[("disabled", FAINT)],
        bordercolor=[("disabled", BORDER)],
    )
    style.configure(
        "Primary.TButton", padding=(15, 6), background=ACCENT, foreground="#ffffff",
        bordercolor=ACCENT, lightcolor=ACCENT, darkcolor=ACCENT, relief="solid",
        borderwidth=1, focusthickness=0, font=f(10),
    )
    style.map(
        "Primary.TButton",
        background=[("pressed", ACCENT_HOVER), ("active", "#3b74ee"), ("disabled", "#b9c9ef")],
        bordercolor=[("pressed", ACCENT_HOVER), ("active", "#3b74ee"), ("disabled", "#b9c9ef")],
        foreground=[("disabled", "#f4f7ff")],
    )
    style.configure(
        "Danger.TButton", padding=(13, 6), background=CARD, foreground=DANGER,
        bordercolor="#e8c4c4", lightcolor=CARD, darkcolor=CARD, relief="solid",
        borderwidth=1, focusthickness=0, font=f(10),
    )
    style.map(
        "Danger.TButton",
        background=[("pressed", "#fbe9e9"), ("active", DANGER_SOFT), ("disabled", "#f6f7f9")],
        foreground=[("disabled", "#d8b4b4")],
        bordercolor=[("disabled", BORDER)],
    )
    style.configure(
        "Ghost.TButton", padding=(9, 5), background=BG, foreground=MUTED,
        bordercolor=BG, lightcolor=BG, darkcolor=BG, relief="flat", borderwidth=0,
        focusthickness=0, font=f(9),
    )
    style.map(
        "Ghost.TButton",
        background=[("active", "#eceff3"), ("pressed", "#e4e8ee")],
        foreground=[("active", TEXT)],
    )
    style.configure(
        "CardGhost.TButton", padding=(9, 5), background=CARD, foreground=MUTED,
        bordercolor=CARD, lightcolor=CARD, darkcolor=CARD, relief="flat", borderwidth=0,
        focusthickness=0, font=f(9),
    )
    style.map(
        "CardGhost.TButton",
        background=[("active", "#eef1f5"), ("pressed", "#e6eaf0")],
        foreground=[("active", TEXT)],
    )
    # 工具条里的「删除」：和 CardGhost 同高度、同内距，只是描边与文字用红色，
    # 避免一排扁平按钮里突然冒出一个高 6px 的方块。
    style.configure(
        "CardDanger.TButton", padding=(9, 5), background=CARD, foreground=DANGER,
        bordercolor="#f0d2d2", lightcolor=CARD, darkcolor=CARD, relief="solid",
        borderwidth=1, focusthickness=0, font=f(9),
    )
    style.map(
        "CardDanger.TButton",
        background=[("pressed", "#fbe9e9"), ("active", DANGER_SOFT), ("disabled", CARD)],
        foreground=[("disabled", "#d8b4b4")],
        bordercolor=[("active", "#e5b8b8"), ("disabled", BORDER)],
    )

    # --- 输入
    style.configure(
        "TEntry", fieldbackground=CARD, foreground=TEXT, bordercolor=BORDER_STRONG,
        lightcolor=BORDER_STRONG, darkcolor=BORDER_STRONG, insertcolor=TEXT,
        padding=(8, 5), relief="solid", borderwidth=1,
    )
    # 置灰（disabled）时给一层浅灰底：搜索页「目录路径」在「全盘/指定盘符」下
    # 是失效的，只有底色明显变灰，用户才看得出这行当前不生效
    style.map(
        "TEntry",
        bordercolor=[("focus", ACCENT), ("disabled", BORDER)],
        lightcolor=[("focus", ACCENT), ("disabled", BORDER)],
        # clam 主题在 disabled 时用的是 background 而不是 fieldbackground，两个都写
        background=[("disabled", "#f2f4f7")],
        fieldbackground=[("disabled", "#f2f4f7")],
        foreground=[("disabled", FAINT)],
    )
    style.configure(
        "TCombobox", fieldbackground=CARD, background=CARD, foreground=TEXT,
        bordercolor=BORDER_STRONG, lightcolor=BORDER_STRONG, darkcolor=BORDER_STRONG,
        arrowcolor=MUTED, padding=(8, 5), relief="solid", borderwidth=1,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", CARD)],
        bordercolor=[("focus", ACCENT)],
        selectbackground=[("!focus", CARD)],
        selectforeground=[("!focus", TEXT)],
    )
    style.configure(
        "TSpinbox", fieldbackground=CARD, background=CARD, foreground=TEXT,
        bordercolor=BORDER_STRONG, arrowcolor=MUTED, padding=(6, 4),
        relief="solid", borderwidth=1,
    )

    # --- 勾选
    for name, bg in (("TCheckbutton", BG), ("Card.TCheckbutton", CARD)):
        style.configure(name, background=bg, foreground=TEXT, font=f(9), focuscolor=bg, padding=(0, 2))
        style.map(name, background=[("active", bg)], foreground=[("disabled", FAINT)])
    for name, bg in (("TRadiobutton", BG), ("Card.TRadiobutton", CARD)):
        style.configure(name, background=bg, foreground=TEXT, font=f(9), focuscolor=bg)
        style.map(name, background=[("active", bg)])

    # --- 表格
    style.configure(
        "Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT,
        rowheight=30, borderwidth=0, relief="flat", font=f(9),
    )
    style.map(
        "Treeview",
        background=[("selected", ACCENT_SOFT)],
        foreground=[("selected", TEXT)],
    )
    style.configure(
        "Treeview.Heading", background=HEAD, foreground=MUTED, relief="flat",
        padding=(8, 8), font=f(9, "bold"), bordercolor=BORDER,
    )
    style.map("Treeview.Heading", background=[("active", "#eef1f5")], foreground=[("active", TEXT)])

    # --- 滚动条（细）
    for orient in ("Vertical", "Horizontal"):
        style.configure(
            f"Slim.{orient}.TScrollbar", background="#ccd3dd", troughcolor=BG,
            bordercolor=BG, arrowcolor=BG, arrowsize=0, width=10, relief="flat",
        )
        style.map(
            f"Slim.{orient}.TScrollbar",
            background=[("active", "#aab4c2"), ("pressed", "#9aa5b4")],
        )
    style.configure("Card.Slim.Vertical.TScrollbar", troughcolor=CARD, bordercolor=CARD)
    style.configure("Card.Slim.Horizontal.TScrollbar", troughcolor=CARD, bordercolor=CARD)

    # --- 进度条
    style.configure("TProgressbar", background=ACCENT, troughcolor="#e8ebf0", borderwidth=0, thickness=6)
    style.configure("TSeparator", background=BORDER)

    style.configure("Status.TLabel", background=CARD, foreground=MUTED, font=f(9))
    style.configure("StatusOk.TLabel", background=CARD, foreground=OK, font=f(9))
    style.configure("StatusErr.TLabel", background=CARD, foreground=DANGER, font=f(9))
    return style


# ---------------------------------------------------------------- 原生控件辅助
def label(master, text: str, *, bg: str = CARD, fg: str = TEXT, size: int = 9,
          weight: str = "normal", **kw) -> tk.Label:
    return tk.Label(
        master, text=text, bg=bg, fg=fg, font=f(size, weight), anchor="w",
        bd=0, padx=0, pady=0, **kw
    )


def hline(master, *, color: str = BORDER) -> tk.Frame:
    return tk.Frame(master, height=1, bg=color, bd=0, highlightthickness=0)
