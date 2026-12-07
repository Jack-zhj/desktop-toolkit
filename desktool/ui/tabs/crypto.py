"""文档加解密 —— DCTF v2（PBKDF2 + AES-256-GCM），密码用 DPAPI 记住。

加密件统一存到用户选定的「存放目录」（首次询问一次，之后沿用）；
加密后原文件设为隐藏而非删除，解密时按索引还原回原路径并恢复可见。
"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, ttk

from ...core import crypto_vault, dpapi, winattr
from ...paths import documents_dir, human_size
from .. import theme
from ..base import BaseTab
from ..widgets import check

SECRET_KEY = "docvault"


class CryptoTab(BaseTab):
    title = "文档加密"
    key = "crypto"
    subtitle = "PBKDF2-HMAC-SHA256(20 万次) + AES-256-GCM；加密件集中存放，原文件隐藏，解密按原路径还原。"

    def build(self) -> None:
        self.paths: list[Path] = []

        self.page_header()

        body = tk.Frame(self, bg=theme.BG)
        body.pack(fill="both", expand=True, padx=18, pady=(0, 14))
        body.columnconfigure(0, weight=3, uniform="c")
        body.columnconfigure(1, weight=2, uniform="c")
        body.rowconfigure(0, weight=1)

        # ---- 左：文件列表
        left = tk.Frame(
            body, bg=theme.CARD, highlightthickness=1, highlightbackground=theme.BORDER
        )
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 10))

        lbar = tk.Frame(left, bg=theme.CARD)
        lbar.pack(fill="x", padx=14, pady=(12, 10))
        ttk.Button(lbar, text="添加文件", command=self._add_files).pack(side="left", padx=(0, 6))
        ttk.Button(lbar, text="添加目录", command=self._add_dir).pack(side="left", padx=(0, 6))
        ttk.Button(lbar, text="移除选中", style="CardGhost.TButton", command=self._remove).pack(
            side="left"
        )
        tk.Frame(left, height=1, bg=theme.BORDER).pack(fill="x")

        lb_box = tk.Frame(left, bg=theme.CARD)
        lb_box.pack(fill="both", expand=True, padx=14, pady=(10, 6))
        self.listbox = tk.Listbox(
            lb_box, selectmode="extended", relief="flat", borderwidth=0,
            highlightthickness=1, highlightbackground=theme.BORDER, highlightcolor=theme.ACCENT,
            activestyle="none", bg=theme.CARD, fg=theme.TEXT,
            selectbackground=theme.ACCENT_SOFT, selectforeground=theme.TEXT,
            font=theme.f(9), bd=0,
        )
        vs = ttk.Scrollbar(lb_box, orient="vertical", command=self.listbox.yview,
                           style="Card.Slim.Vertical.TScrollbar")
        self.listbox.configure(yscrollcommand=vs.set)
        self.listbox.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        lb_box.rowconfigure(0, weight=1)
        lb_box.columnconfigure(0, weight=1)

        crow = tk.Frame(left, bg=theme.CARD)
        crow.pack(fill="x", padx=14, pady=(0, 8))
        ttk.Button(crow, text="清空列表", style="CardGhost.TButton", command=self._clear_list).pack(
            side="right"
        )
        self.count_label = theme.label(crow, "还没有选择文件", bg=theme.CARD, fg=theme.MUTED, size=9)
        self.count_label.pack(side="left")

        # 存放位置放在左栏底部：一行放得下，长路径也能完整显示
        srow = tk.Frame(left, bg=theme.CARD)
        srow.pack(fill="x", padx=14, pady=(0, 10))
        theme.label(srow, "加密文件存到", bg=theme.CARD, fg=theme.MUTED, size=9).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(
            srow, text="更改", width=5, style="CardGhost.TButton", command=self._choose_target
        ).pack(side="right", padx=(8, 0))
        self.target_var = tk.StringVar(value=self._target_display())
        ttk.Entry(srow, textvariable=self.target_var, state="readonly").pack(
            side="left", fill="x", expand=True
        )

        # ---- 右：密码与操作
        right = tk.Frame(
            body, bg=theme.CARD, highlightthickness=1, highlightbackground=theme.BORDER
        )
        right.grid(row=0, column=1, sticky="nsew")
        inner = tk.Frame(right, bg=theme.CARD)
        inner.pack(fill="both", expand=True, padx=16, pady=12)

        # 密码
        head = tk.Frame(inner, bg=theme.CARD)
        head.pack(fill="x", pady=(0, 6))
        theme.label(head, "加密密码", bg=theme.CARD, size=9, weight="bold").pack(side="left")
        theme.label(head, "至少 6 位", bg=theme.CARD, fg=theme.FAINT, size=8).pack(side="right")

        self.pwd = tk.StringVar(value=dpapi.load_secret(SECRET_KEY))
        self.pwd_entry = ttk.Entry(inner, textvariable=self.pwd, show="●")
        self.pwd_entry.pack(fill="x")
        theme.label(inner, "确认密码", bg=theme.CARD, fg=theme.MUTED, size=8).pack(
            anchor="w", pady=(8, 3)
        )
        self.pwd2 = tk.StringVar(value=self.pwd.get())
        ttk.Entry(inner, textvariable=self.pwd2, show="●").pack(fill="x")

        # 选项
        opts = tk.Frame(inner, bg=theme.CARD)
        opts.pack(fill="x", pady=(9, 0))
        line1 = tk.Frame(opts, bg=theme.CARD)
        line1.pack(fill="x")
        self.show_pwd = tk.BooleanVar(value=False)
        check(line1, "显示密码", self.show_pwd, command=self._toggle_pwd).pack(side="left", padx=(0, 16))
        self.remember = tk.BooleanVar(value=bool(self.pwd.get()))
        check(line1, "记住密码", self.remember).pack(side="left")
        line2 = tk.Frame(opts, bg=theme.CARD)
        line2.pack(fill="x", pady=(5, 0))
        self.hide_orig = tk.BooleanVar(
            value=bool(self.app.config.get("crypto", "hide_original", True))
        )
        check(line2, "加密后隐藏原文件", self.hide_orig).pack(side="left")
        line3 = tk.Frame(opts, bg=theme.CARD)
        line3.pack(fill="x", pady=(5, 0))
        self.keep_enc = tk.BooleanVar(
            value=bool(self.app.config.get("crypto", "keep_encrypted", False))
        )
        check(line3, "解密后保留加密件", self.keep_enc).pack(side="left")

        tk.Frame(inner, height=1, bg=theme.BORDER).pack(fill="x", pady=10)

        ttk.Button(inner, text="加密选中", style="Primary.TButton", command=self._encrypt).pack(
            fill="x"
        )
        ttk.Button(inner, text="解密选中", command=self._decrypt).pack(fill="x", pady=(6, 0))
        ttk.Button(inner, text="忘记已保存的密码", style="CardGhost.TButton", command=self._forget).pack(
            fill="x", pady=(6, 0)
        )
        hint = theme.label(
            inner, "加密件按原目录结构存放；隐藏的原文件可在解密后自动恢复。",
            bg=theme.CARD, fg=theme.FAINT, size=8, wraplength=200, justify="left",
        )
        hint.pack(anchor="w", pady=(7, 0))
        inner.bind("<Configure>", lambda e: hint.configure(wraplength=max(120, e.width - 4)))

        # ---- 下：处理记录
        log_card = tk.Frame(body, bg=theme.CARD, highlightthickness=1, highlightbackground=theme.BORDER)
        log_card.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(10, 0))
        head = tk.Frame(log_card, bg=theme.CARD)
        head.pack(fill="x", padx=12, pady=(8, 4))
        theme.label(head, "处理记录", bg=theme.CARD, size=9, weight="bold").pack(side="left")
        ttk.Button(head, text="清空", style="CardGhost.TButton",
                   command=self._clear_log).pack(side="right")

        self.log_box = tk.Text(
            log_card, height=4, wrap="word", relief="flat", borderwidth=0,
            highlightthickness=0, background=theme.CARD, foreground=theme.MUTED,
            font=(theme.MONO, 9), padx=12, pady=4,
        )
        self.log_box.pack(fill="both", expand=True, padx=2, pady=(0, 6))
        self.log_box.configure(state="normal")

    # ------------------------------------------------------------ 存放目录
    def _target_display(self) -> str:
        saved = str(self.app.config.get("crypto", "target_dir", "") or "")
        if saved and Path(saved).is_dir():
            return saved
        return "未设置（首次加密时选择）"

    def _choose_target(self) -> Path | None:
        saved = str(self.app.config.get("crypto", "target_dir", "") or "")
        initial = saved if saved and Path(saved).is_dir() else str(documents_dir())
        chosen = filedialog.askdirectory(
            parent=self.app.root, title="选择加密文件的存放目录", initialdir=initial, mustexist=True
        )
        if not chosen:
            return None
        target = Path(chosen)
        self.app.config.set("crypto", "target_dir", str(target))
        self.app.config.save()
        self.target_var.set(str(target))
        self._log(f"加密文件存放目录：{target}")
        return target

    def _ensure_target(self) -> Path | None:
        """已存过就直接用，没存过才问一次。"""
        saved = str(self.app.config.get("crypto", "target_dir", "") or "")
        if saved and Path(saved).is_dir():
            return Path(saved)
        return self._choose_target()

    # ------------------------------------------------------------ 列表
    def _refresh_list(self) -> None:
        self.listbox.delete(0, "end")
        for p in self.paths:
            try:
                size = human_size(p.stat().st_size) if p.is_file() else "文件夹"
            except OSError:
                size = "?"
            mark = " · 隐藏" if p.is_file() and winattr.is_hidden(p) else ""
            self.listbox.insert("end", f"{p.name}{mark}    —  {size}    {p.parent}")
        total = 0
        for p in self.paths:
            try:
                total += p.stat().st_size if p.is_file() else 0
            except OSError:
                pass
        self.count_label.configure(
            text=f"已选 {len(self.paths)} 个条目 · 约 {human_size(total)}"
            if self.paths else "还没有选择文件"
        )

    def _add_files(self) -> None:
        files = filedialog.askopenfilenames(parent=self.app.root, title="选择要处理的文件")
        for f in files:
            p = Path(f)
            if p not in self.paths:
                self.paths.append(p)
        self._refresh_list()

    def _add_dir(self) -> None:
        d = filedialog.askdirectory(parent=self.app.root, title="选择目录（递归处理其中所有文件）")
        if d:
            p = Path(d)
            if p not in self.paths:
                self.paths.append(p)
            self._refresh_list()

    def _remove(self) -> None:
        idxs = sorted(self.listbox.curselection(), reverse=True)
        for i in idxs:
            self.paths.pop(i)
        self._refresh_list()

    def _clear_list(self) -> None:
        self.paths.clear()
        self._refresh_list()

    def _toggle_pwd(self) -> None:
        self.pwd_entry.configure(show="" if self.show_pwd.get() else "●")

    def _clear_log(self) -> None:
        self.log_box.delete("1.0", "end")

    # ------------------------------------------------------------ 操作
    def _password(self, need_confirm: bool) -> str | None:
        pwd = self.pwd.get()
        if len(pwd) < 6:
            self.warn("密码至少 6 位。")
            return None
        if need_confirm and pwd != self.pwd2.get():
            self.warn("两次输入的密码不一致。")
            return None
        return pwd

    def _encrypt(self) -> None:
        if not self.paths:
            self.info("请先在左侧添加文件或目录。")
            return
        pwd = self._password(True)
        if not pwd:
            return
        target = self._ensure_target()
        if not target:
            self.info("未选择加密文件的存放目录，已取消。")
            return
        hide = bool(self.hide_orig.get())
        tail = "原文件将被隐藏（不删除）" if hide else "原文件将被删除"
        if not self.confirm(
            "确认加密",
            f"将加密 {len(self.paths)} 个条目（目录会递归处理）。\n\n"
            f"加密件存放：{target}\n{tail}。\n继续吗？",
        ):
            return
        self._save_secret(pwd)
        self.app.config.set("crypto", "hide_original", hide)
        self.app.config.set("crypto", "keep_encrypted", bool(self.keep_enc.get()))
        self.app.config.save()
        self.stop_event.clear()
        self._log(f"开始加密：{len(self.paths)} 个条目 → {target}…")
        self.runner.run(
            lambda progress=None, should_stop=None: crypto_vault.encrypt_paths(
                list(self.paths), pwd, target,
                hide_original=hide, on_progress=progress, should_stop=should_stop,
            ),
            on_done=lambda res: self._after(res, "加密"), on_progress=self.progress,
            on_error=self._on_err, stop_event=self.stop_event,
        )

    def _decrypt(self) -> None:
        if not self.paths:
            self.info("请先在左侧添加文件或目录。")
            return
        pwd = self._password(False)
        if not pwd:
            return
        keep = bool(self.keep_enc.get())
        self.stop_event.clear()
        self._log("开始解密：优先还原到加密前的原路径…")
        self.runner.run(
            lambda progress=None, should_stop=None: crypto_vault.decrypt_paths(
                list(self.paths), pwd, keep_encrypted=keep,
                on_progress=progress, should_stop=should_stop,
            ),
            on_done=lambda res: self._after(res, "解密"), on_progress=self.progress,
            on_error=self._on_err, stop_event=self.stop_event,
        )

    def _after(self, res, action: str) -> None:
        msg = f"{action}成功 {len(res.ok)} 个，失败 {len(res.failed)} 个，处理 {human_size(res.bytes_done)}"
        self._log(msg)
        for src, dst in res.outs[:8]:
            self._log(f"  → {dst}")
        if len(res.outs) > 8:
            self._log(f"  … 另有 {len(res.outs) - 8} 个")
        for p, err in res.failed[:10]:
            self._log(f"  × {p.name}：{err}")
        for p, why in res.skipped[:5]:
            self._log(f"  - 跳过 {p.name}：{why}")
        self.status(msg)
        self.paths = [p for p in self.paths if p.exists()]
        self._refresh_list()

    def _save_secret(self, pwd: str) -> None:
        try:
            if self.remember.get():
                dpapi.save_secret(SECRET_KEY, pwd)
            else:
                dpapi.forget_secret(SECRET_KEY)
        except Exception as exc:  # noqa: BLE001
            self._log(f"保存密码失败：{exc}")

    def _forget(self) -> None:
        dpapi.forget_secret(SECRET_KEY)
        self.pwd.set("")
        self.pwd2.set("")
        self.remember.set(False)
        self._log("已清除本机保存的密码。")

    def _log(self, line: str) -> None:
        self.log_box.insert("end", line + "\n")
        self.log_box.see("end")

    def _on_err(self, exc: BaseException) -> None:
        self._log(f"错误：{type(exc).__name__}: {exc}")
        self.status("操作失败")
