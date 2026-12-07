"""通用控件 —— 卡片、页头、工具栏、表格、路径选择。

所有页签共用同一套骨架，保证 9 个页面的间距、字号、按钮高度完全一致。
"""
from __future__ import annotations

import tkinter as tk
from dataclasses import dataclass, field
from tkinter import filedialog, font as tkfont, ttk
from typing import Any, Callable

from . import theme

CHECKED = "☑"
UNCHECKED = "☐"
DOT = "●"

# 统一的度量
GAP = 12          # 卡片之间
PAD = 16          # 卡片内边距
ROW_H = 30
FIELD_W = 68      # 表单标签列宽（像素，不是字符）
FIELD_H = 32      # 表单行高，与输入框/按钮对齐


def elide(text: str, width_px: int, measure=None) -> str:
    """按列宽把过长文本省略，避免文字冲破单元格。

    - 路径类（含 \\ 或 /）从中间省略，保留盘符与文件名；
    - 普通文本从尾部省略，读起来更自然。
    """
    if not text:
        return ""
    is_path = ("\\" in text) or ("/" in text)
    limit = width_px - 12
    if measure is None:
        budget = max(8, int(width_px / 7.2))
        if len(text) <= budget:
            return text
        if is_path:
            head = max(4, int(budget * 0.55))
            tail = max(3, budget - head - 1)
            return text[:head] + "…" + text[-tail:]
        return text[: max(3, budget - 1)] + "…"
    try:
        if measure(text) <= limit:
            return text
    except Exception:  # noqa: BLE001
        return text
    if is_path:
        # 头部（盘符 + 上层目录）占 58%，尾部（文件名）占其余
        head, tail = "", ""
        head_limit = limit * 0.58
        for ch in text:
            if measure(head + ch + "…") > head_limit:
                break
            head += ch
        tail_limit = limit - measure(head + "…")
        for ch in reversed(text):
            if measure(ch + tail) > tail_limit:
                break
            tail = ch + tail
        return f"{head}…{tail}" if head or tail else text[:2]
    cut = text
    while cut and measure(cut + "…") > limit:
        cut = cut[:-1]
    return (cut + "…") if cut else text[:2]


def check(master, text: str, var: tk.BooleanVar, *, bg: str = theme.CARD,
          command=None) -> tk.Checkbutton:
    """原生勾选框：ttk 的 clam 主题在部分机器上会把勾选标记画成交叉，这里统一用 tk。"""
    return tk.Checkbutton(
        master, text=text, variable=var, command=command, bg=bg, fg=theme.TEXT,
        activebackground=bg, activeforeground=theme.TEXT, selectcolor="#ffffff",
        font=theme.f(9), bd=0, highlightthickness=0, anchor="w", padx=0, pady=0,
        cursor="hand2",
    )


# ---------------------------------------------------------------- 卡片
class Card(tk.Frame):
    """白底 + 1px 描边的卡片。内部子控件用 bg=theme.CARD。"""

    def __init__(self, master, padding: int = PAD, **kw: Any) -> None:
        super().__init__(
            master, bg=theme.CARD, bd=0, highlightthickness=1,
            highlightbackground=theme.BORDER, highlightcolor=theme.BORDER, **kw
        )
        self.body = tk.Frame(self, bg=theme.CARD, bd=0, highlightthickness=0)
        self.body.pack(fill="both", expand=True, padx=padding, pady=padding)


class PageHeader(tk.Frame):
    """页面标题 + 说明 + 右侧操作区。

    说明文字按可用宽度自动折行：窗口拉窄时折成两行，而不是被右边界硬切掉半句。
    """

    def __init__(self, master, title: str, subtitle: str = "") -> None:
        super().__init__(master, bg=theme.BG)
        self.sub: tk.Label | None = None
        self._wrap_w = 0
        left = tk.Frame(self, bg=theme.BG)
        left.pack(side="left", fill="x", expand=True)
        self.left = left
        theme.label(left, title, bg=theme.BG, size=15, weight="bold").pack(anchor="w")
        if subtitle:
            self.sub = theme.label(
                left, subtitle, bg=theme.BG, fg=theme.MUTED, size=9, justify="left"
            )
            self.sub.pack(anchor="w", pady=(4, 0), fill="x")
            left.bind("<Configure>", self._on_wrap)
        self.actions = tk.Frame(self, bg=theme.BG)
        self.actions.pack(side="right", anchor="ne")

    def _on_wrap(self, event) -> None:
        if self.sub is None:
            return
        width = max(240, int(event.width) - 6)
        if abs(width - self._wrap_w) < 16:      # 变化不大就不重排，避免拖窗口时抖
            return
        self._wrap_w = width
        self.sub.configure(wraplength=width)


class Toolbar(tk.Frame):
    """卡片顶部的一行操作区：左侧按钮，右侧摘要。"""

    def __init__(self, master, *, bg: str = theme.CARD) -> None:
        super().__init__(master, bg=bg, bd=0, highlightthickness=0)
        self.left = tk.Frame(self, bg=bg)
        self.left.pack(side="left", fill="x", expand=True)
        self.right = tk.Frame(self, bg=bg)
        self.right.pack(side="right")

    def btn(self, text: str, command: Callable, *, style: str = "TButton", padx=(0, 8)) -> ttk.Button:
        b = ttk.Button(self.left, text=text, command=command, style=style)
        b.pack(side="left", padx=padx)
        return b

    def sep(self) -> None:
        line = tk.Frame(self.left, width=1, bg=theme.BORDER)
        line.pack(side="left", fill="y", padx=10, pady=4)

    def note(self, text: str = "") -> ttk.Label:
        lb = ttk.Label(self.right, text=text, style="CardMuted.TLabel")
        lb.pack(side="right")
        return lb


# ---------------------------------------------------------------- 表格
@dataclass
class Row:
    values: dict[str, str]
    data: Any = None
    checked: bool = True
    tags: tuple[str, ...] = ()
    numeric: dict[str, float] = field(default_factory=dict)


class TreeTable(ttk.Frame):
    """表格：首列模拟勾选框、列宽自适应、横竖滚动、空态提示、斑马纹。"""

    def __init__(
        self,
        master,
        columns: list[tuple],
        *,
        checkable: bool = True,
        height: int = 14,
        on_toggle: Callable[[str, bool], None] | None = None,
        on_activate: Callable[[str], None] | None = None,
        on_select: Callable[[list[str]], None] | None = None,
        on_context: Callable[[str, tk.Event], None] | None = None,
        empty_text: str = "",
    ) -> None:
        super().__init__(master, style="Card.TFrame")
        self.columns = [c if len(c) >= 4 else (c[0], c[1], c[2], "w") for c in columns]
        self.checkable = checkable
        self.on_toggle = on_toggle
        self.on_activate = on_activate
        self.on_select = on_select
        self.on_context = on_context
        self.rows: dict[str, Row] = {}
        self._sort_key: str | None = None
        self._sort_rev = False
        self._resize_job: str | None = None
        self._scroll_job: str | None = None
        self._col_min: dict[str, int] = {}
        self._col_w: dict[str, int] = {}
        self._last_w = 0          # 上次重排列宽时的宽度，仅高度变化不再折腾列宽
        self._stale = False       # 列宽改过、但只重排了可视行，滚动时再补
        try:
            self._measure = tkfont.Font(font=theme.f(9)).measure
        except tk.TclError:
            self._measure = None

        keys = [c[0] for c in self.columns]
        if checkable:
            keys = ["chk"] + keys

        self.tree = ttk.Treeview(
            self, columns=keys, show="headings", height=height, selectmode="extended"
        )
        if checkable:
            self.tree.heading("chk", text="")
            self.tree.column("chk", width=38, minwidth=38, stretch=False, anchor="center")
            self._col_min["chk"] = 38
        for key, title, width, anchor in self.columns:
            self.tree.heading(key, text=title, anchor=anchor, command=lambda k=key: self._sort(k))
            self.tree.column(key, width=width, minwidth=max(56, int(width * 0.45)),
                             stretch=False, anchor=anchor)
            self._col_min[key] = max(56, int(width * 0.45))
            self._col_w[key] = int(width)

        vs = ttk.Scrollbar(self, orient="vertical", command=self.tree.yview,
                           style="Card.Slim.Vertical.TScrollbar")
        hs = ttk.Scrollbar(self, orient="horizontal", command=self.tree.xview,
                           style="Card.Slim.Horizontal.TScrollbar")
        self._vs = vs
        self.tree.configure(yscrollcommand=self._on_yscroll, xscrollcommand=hs.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        hs.grid(row=1, column=0, sticky="ew")
        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        self.tree.tag_configure("odd", background=theme.CARD)
        self.tree.tag_configure("even", background=theme.STRIPE)
        self.tree.tag_configure("careful", background="#fdfaf1")
        self.tree.tag_configure("danger", background="#fdf4f4")
        self.tree.tag_configure("muted", foreground=theme.FAINT)

        # 空态
        self._empty = tk.Label(
            self, text=empty_text, bg=theme.CARD, fg=theme.FAINT, font=theme.f(10),
            justify="center",
        )

        self.tree.bind("<Button-1>", self._on_click)
        self.tree.bind("<Double-1>", self._on_double)
        self.tree.bind("<Button-3>", self._on_right)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        self.bind("<Configure>", self._on_resize)
        self._refresh_empty()

    # ------------------------------------------------------------ 列宽
    def _on_resize(self, _event=None) -> None:
        # 只有宽度变了才需要重排列宽；滚动条出现/消失引起的高度变化直接忽略，
        # 否则每次微小的布局抖动都会触发"设列宽 + 重排文本"，看上去就是闪一下。
        try:
            width = self.winfo_width()
        except tk.TclError:
            return
        if width == self._last_w:
            return
        self._last_w = width
        try:
            self._empty.configure(wraplength=max(260, width - 90))
        except tk.TclError:
            pass
        if self._resize_job:
            try:
                self.after_cancel(self._resize_job)
            except tk.TclError:
                pass
        self._resize_job = self.after(140, self._fit_columns)

    def _fit_columns(self) -> None:
        self._resize_job = None
        try:
            avail = self.tree.winfo_width()
        except tk.TclError:
            return
        if avail <= 1:
            return
        if self.checkable:
            avail -= 38
        total = sum(int(c[2]) for c in self.columns)
        if total <= 0:
            return
        # 数字/日期这类居中或右对齐的列按设计宽度固定（它们只放短内容，
        # 跟着窗口一起缩放会把「2026-12-05」压成「2026-...」）；剩余宽度
        # 全部交给名称、路径这类左对齐的文本列去分。
        fixed = [c for c in self.columns if c[3] in ("e", "center")]
        flex = [c for c in self.columns if c[3] not in ("e", "center")] or self.columns
        fixed_w = sum(int(c[2]) for c in fixed)
        flex_base = sum(int(c[2]) for c in flex)
        room = avail - fixed_w
        if room < flex_base * 0.45:
            # 窗口实在太窄：退回整体等比缩放，宁可出横向滚动条也不硬挤
            ratio = avail / total
            widths = {c[0]: max(self._col_min[c[0]], int(int(c[2]) * ratio)) for c in self.columns}
        else:
            ratio = room / flex_base if flex_base else 1.0
            widths = {c[0]: int(c[2]) for c in fixed}
            for c in flex:
                widths[c[0]] = max(self._col_min[c[0]], int(int(c[2]) * ratio))
        # 把因取整剩下的像素全部给最右边那列，避免内容溢出到可视区外
        slack = avail - sum(widths.values()) - 2
        if slack > 0:
            widths[self.columns[-1][0]] += slack
        changed = False
        for key, _title, _w, _a in self.columns:
            if abs(widths[key] - self._col_w.get(key, 0)) > 8:
                changed = True
            self._col_w[key] = widths[key]
            try:
                self.tree.column(key, width=widths[key])
            except tk.TclError:
                return
        if changed:
            # 只重排当前可见的十几行；其余行滚进来时再补（见 _on_yscroll）
            self._stale = True
            self._reelide_visible()

    def _on_yscroll(self, first: str, last: str) -> None:
        """滚动条位置变化：同步滚动条，并给新露出来的行补做文本省略。"""
        self._vs.set(first, last)
        if self._stale and not self._scroll_job:
            self._scroll_job = self.after(90, self._refresh_view)

    def _refresh_view(self) -> None:
        self._scroll_job = None
        self._reelide_visible()

    def _visible_iids(self) -> list[str]:
        kids = self.tree.get_children()
        if not kids:
            return []
        try:
            first, last = self.tree.yview()
        except tk.TclError:
            return list(kids[:40])
        n = len(kids)
        # 上下各多放几行，滚动过程中不会看到"半截没省略"的行
        start = max(0, int(first * n) - 2)
        end = min(n, int(last * n) + 3)
        if end <= start:
            end = min(n, start + 40)
        return list(kids[start:end])

    def _row_values(self, row: Row) -> list[str]:
        values: list[str] = []
        if self.checkable:
            values.append(CHECKED if row.checked else UNCHECKED)
        for c in self.columns:
            values.append(
                elide(row.values.get(c[0], ""), self._col_w.get(c[0], int(c[2])), self._measure)
            )
        return values

    def _reelide_visible(self) -> None:
        """按当前列宽重写可视行的文本（行多时全表重写就是闪动的来源）。"""
        for iid in self._visible_iids():
            row = self.rows.get(iid)
            if row is None:
                continue
            try:
                self.tree.item(iid, values=self._row_values(row))
            except tk.TclError:
                return

    def _rerender(self) -> None:
        """列宽变化后按新宽度重新省略文本（全量，供外部显式调用）。"""
        offset = 1 if self.checkable else 0
        for iid, row in self.rows.items():
            try:
                tpl = list(self.tree.item(iid, "values"))
            except tk.TclError:
                return
            for i, col in enumerate(self.columns):
                raw = row.values.get(col[0], "")
                tpl[i + offset] = elide(raw, self._col_w.get(col[0], 120), self._measure)
            self.tree.item(iid, values=tpl)

    # ------------------------------------------------------------ 数据
    def set_rows(self, rows: list[Row]) -> None:
        self.clear()
        for i, row in enumerate(rows):
            self.add(row, i)
        self._refresh_empty()

    def add(self, row: Row, index: int) -> None:
        base = "even" if index % 2 else "odd"
        tags = (base,) + tuple(row.tags) if row.tags else (base,)
        iid = self.tree.insert("", "end", values=self._row_values(row), tags=tags)
        self.rows[iid] = row

    def clear(self) -> None:
        # 一次调用批量删除：逐行 delete 会触发多次重绘，肉眼就是一片闪
        kids = self.tree.get_children()
        if kids:
            self.tree.delete(*kids)
        self.rows.clear()
        self._stale = False
        self._refresh_empty()

    def _refresh_empty(self) -> None:
        text = self._empty.cget("text")
        if self.rows or not text:
            self._empty.place_forget()
        else:
            self._empty.place(relx=0.5, rely=0.42, anchor="center")

    def set_empty_text(self, text: str) -> None:
        self._empty.configure(text=text)
        self._refresh_empty()

    def update_row(self, iid: str, **values: str) -> None:
        row = self.rows.get(iid)
        if not row:
            return
        row.values.update(values)
        tpl = list(self.tree.item(iid, "values"))
        offset = 1 if self.checkable else 0
        for i, col in enumerate(self.columns):
            if col[0] in values:
                tpl[i + offset] = elide(values[col[0]], self._col_w.get(col[0], 120), self._measure)
        self.tree.item(iid, values=tpl)

    def toggle(self, iid: str, value: bool | None = None) -> None:
        row = self.rows.get(iid)
        if not row:
            return
        row.checked = (not row.checked) if value is None else value
        tpl = list(self.tree.item(iid, "values"))
        tpl[0] = CHECKED if row.checked else UNCHECKED
        self.tree.item(iid, values=tpl)
        if self.on_toggle:
            self.on_toggle(iid, row.checked)

    def set_all(self, value: bool) -> None:
        """批量勾选：只在最后回调一次，避免"全选"时每行都重算一次总计而卡顿闪动。"""
        last, changed = "", False
        for iid in self.tree.get_children():
            row = self.rows.get(iid)
            if row is None or row.checked == value:
                continue
            row.checked = value
            tpl = list(self.tree.item(iid, "values"))
            tpl[0] = CHECKED if value else UNCHECKED
            self.tree.item(iid, values=tpl)
            last, changed = iid, True
        if changed and self.on_toggle:
            self.on_toggle(last, value)

    def checked(self) -> list[Row]:
        return [self.rows[i] for i in self.tree.get_children() if self.rows[i].checked]

    def selected(self) -> list[Row]:
        return [self.rows[i] for i in self.tree.selection() if i in self.rows]

    def all_rows(self) -> list[Row]:
        return [self.rows[i] for i in self.tree.get_children()]

    def delete_rows(self, rows: list[Row]) -> None:
        ids = [iid for iid, r in self.rows.items() if any(r is x for x in rows)]
        for iid in ids:
            self.tree.delete(iid)
            self.rows.pop(iid, None)
        self._refresh_empty()

    def row_of(self, iid: str) -> Row | None:
        return self.rows.get(iid)

    # ------------------------------------------------------------ 交互
    def _on_click(self, event: tk.Event) -> str | None:
        if not self.checkable:
            return None
        # identify_* 是 Treeview 的方法，Event 对象上并没有
        try:
            region = self.tree.identify_region(event.x, event.y)
            column = self.tree.identify_column(event.x)
        except tk.TclError:
            return None
        if region != "cell" or column != "#1":
            return None
        iid = self.tree.identify_row(event.y)
        if iid:
            self.toggle(iid)
            return "break"
        return None

    def _on_double(self, event: tk.Event) -> None:
        if not self.on_activate:
            return
        # 勾选列的双击只用于切换勾选，不触发「打开」
        if self.checkable:
            try:
                if self.tree.identify_column(event.x) == "#1":
                    return
            except tk.TclError:
                return
        iid = self.tree.identify_row(event.y)
        if iid:
            self.on_activate(iid)

    def _on_right(self, event: tk.Event) -> None:
        """右键：先确保被点的行处于选中状态，再交给页签弹菜单。"""
        if not self.on_context:
            return
        iid = self.tree.identify_row(event.y)
        if not iid:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.on_context(iid, event)

    def _on_select(self, _event: tk.Event) -> None:
        if self.on_select:
            self.on_select(list(self.tree.selection()))

    def _sort(self, key: str) -> None:
        if self._sort_key == key:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_key, self._sort_rev = key, False

        def sort_val(iid: str):
            row = self.rows[iid]
            if key in row.numeric:
                return row.numeric[key]
            v = row.values.get(key, "")
            if v.endswith(" B") or v.endswith(" KB") or v.endswith(" MB") or v.endswith(" GB"):
                return _size_to_num(v)
            return v.lower()

        for iid in sorted(self.tree.get_children(), key=sort_val, reverse=self._sort_rev):
            self.tree.move(iid, "", "end")


def _size_to_num(text: str) -> float:
    try:
        num, unit = text.split(" ")
        mult = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}.get(unit, 1)
        return float(num) * mult
    except (ValueError, IndexError):
        return 0.0


# ---------------------------------------------------------------- 路径行
class PathRow(tk.Frame):
    """标签 + 路径输入 + 浏览按钮。

    标签用「像素定宽容器」而不是 Label(width=5)：Tk 的 width 以字符计，
    一个汉字约占两个字符宽，width=5 会把「源目录」这类三字标签裁掉，
    看上去就是文字顶着输入框、挤成一团。
    """

    def __init__(
        self,
        master,
        label: str,
        value: str = "",
        *,
        mode: str = "dir",
        width: int = 46,
        on_change: Callable[[str], None] | None = None,
        bg: str = theme.CARD,
    ) -> None:
        super().__init__(master, bg=bg)
        self.mode = mode
        self.on_change = on_change
        self._label = form_label(self, label, bg=bg, width=FIELD_W, height=FIELD_H)
        self._label.grid(row=0, column=0, sticky="w", padx=(0, 12))
        self.var = tk.StringVar(value=value)
        self.entry = ttk.Entry(self, textvariable=self.var, width=width)
        self.entry.grid(row=0, column=1, sticky="ew")
        ttk.Button(self, text="浏览", width=6, command=self._browse).grid(row=0, column=2, padx=(10, 0))
        self.columnconfigure(0, minsize=FIELD_W)
        self.columnconfigure(1, weight=1)
        if on_change:
            self.var.trace_add("write", lambda *_: on_change(self.var.get()))

    def _browse(self) -> None:
        if self.mode == "dir":
            p = filedialog.askdirectory(initialdir=self.var.get() or None, title="选择目录")
        elif self.mode == "files":
            p = filedialog.askopenfilename(initialdir=self.var.get() or None, title="选择文件")
        else:
            p = filedialog.asksaveasfilename(initialdir=self.var.get() or None, title="保存到")
        if p:
            self.var.set(p)

    def get(self) -> str:
        return self.var.get().strip()

    def set(self, value: str) -> None:
        self.var.set(value)


# ---------------------------------------------------------------- 小部件
def hint(master, text: str, *, bg: str = theme.BG) -> tk.Label:
    fg = theme.MUTED if bg != theme.CARD else theme.MUTED
    return theme.label(master, text, bg=bg, fg=fg, size=9)


def chip(master, text: str, *, fg: str = theme.MUTED, bg: str = "#f1f3f7") -> tk.Label:
    return tk.Label(
        master, text=text, bg=bg, fg=fg, font=theme.f(9), padx=8, pady=2, bd=0,
    )


def field_label(master, text: str, *, bg: str = theme.CARD) -> tk.Label:
    return theme.label(master, text, bg=bg, fg=theme.MUTED, size=9)


def form_label(master, text: str, *, bg: str = theme.CARD, width: int = FIELD_W,
               height: int = FIELD_H) -> tk.Frame:
    """像素定宽的表单标签容器（内部文字垂直居中）。

    中文用 tk.Label(width=N) 对齐时 N 是「字符数」，一个汉字按两格算，
    稍长一点的标签就会被裁掉。这里改成按像素给宽度，并把文字按需居中放置。
    """
    need = width
    try:
        need = max(width, tkfont.Font(font=theme.f(9)).measure(text) + 6)
    except tk.TclError:
        pass
    box = tk.Frame(master, bg=bg, width=need, height=height, bd=0, highlightthickness=0)
    box.pack_propagate(False)
    theme.label(box, text, bg=bg, fg=theme.MUTED, size=9).place(x=0, rely=0.5, anchor="w")
    return box


def section_title(master, text: str, *, bg: str = theme.CARD) -> tk.Label:
    """卡片内的小节标题：「整理位置」「整理方式」。"""
    lb = tk.Label(
        master, text=text, bg=bg, fg=theme.MUTED, font=theme.f(9, "bold"),
        anchor="w", bd=0, padx=0, pady=0,
    )
    return lb
