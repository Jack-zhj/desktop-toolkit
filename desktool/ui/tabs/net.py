"""网络连通性测试 —— TCP 握手延迟、UDP 探测、端口扫描。"""
from __future__ import annotations

import statistics
import tkinter as tk
from tkinter import ttk

from ...services import sysinfo
from .. import theme
from ..base import BaseTab

FIELD_W = 16


class NetTab(BaseTab):
    title = "网络测试"
    key = "net"
    subtitle = "TCP 以握手是否成功判断可达并统计延迟；UDP 无响应属正常现象，不代表不通。"

    def build(self) -> None:
        self.page_header()

        # ---- 参数卡：拆成两行，长标签不再互相压字
        card = self.card(expand=False, pady=(0, 10))
        body = card.body
        form = tk.Frame(body, bg=theme.CARD)
        form.pack(fill="x", padx=16, pady=(14, 0))

        self.host = tk.StringVar(value="www.baidu.com")
        self.port = tk.StringVar(value="443")
        self.proto = tk.StringVar(value="TCP")
        self.timeout = tk.StringVar(value="2")
        self.count = tk.StringVar(value="4")

        def field(row: tk.Frame, title: str, kind: str, var, width: int, padx_right: int = 16):
            col = tk.Frame(row, bg=theme.CARD)
            col.pack(side="left", padx=(0, padx_right))
            theme.label(col, title, bg=theme.CARD, fg=theme.MUTED, size=8).pack(anchor="w", pady=(0, 5))
            if kind == "combo":
                w = ttk.Combobox(
                    col, textvariable=var, values=["TCP", "UDP"], width=width, state="readonly"
                )
            else:
                w = ttk.Entry(col, textvariable=var, width=width)
            w.pack(anchor="w")
            return w

        row1 = tk.Frame(form, bg=theme.CARD)
        row1.pack(fill="x")
        field(row1, "主机 / 域名", "entry", self.host, 26)
        field(row1, "端口", "entry", self.port, 20)
        field(row1, "协议", "combo", self.proto, 8, 0)

        row2 = tk.Frame(form, bg=theme.CARD)
        row2.pack(fill="x", pady=(10, 0))
        field(row2, "超时（秒）", "entry", self.timeout, 7)
        field(row2, "次数", "entry", self.count, 7, 0)
        theme.label(
            row2, "端口支持 80,443 或 1-1024 区间；TCP 看握手，UDP 无响应不代表不通。",
            bg=theme.CARD, fg=theme.FAINT, size=8,
        ).pack(side="left", padx=(6, 0), pady=(14, 0))

        act = tk.Frame(body, bg=theme.CARD)
        act.pack(fill="x", padx=16, pady=(14, 14))
        ttk.Button(act, text="开始测试", style="Primary.TButton", command=self._on_test).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(act, text="解析域名", command=self._on_resolve).pack(side="left", padx=(0, 8))
        ttk.Button(act, text="端口扫描", command=self._on_scan).pack(side="left", padx=(0, 8))
        ttk.Button(act, text="清空输出", style="CardGhost.TButton", command=self._clear).pack(
            side="left", padx=(6, 0)
        )
        self.summary = theme.label(
            act, f"本机 IP：{sysinfo.local_ip()}", bg=theme.CARD, fg=theme.MUTED, size=9
        )
        self.summary.pack(side="right")

        # ---- 输出卡
        res = self.card(expand=True, pady=(0, 14))
        head = tk.Frame(res.body, bg=theme.CARD)
        head.pack(fill="x", padx=14, pady=(10, 8))
        theme.label(head, "测试输出", bg=theme.CARD, size=9, weight="bold").pack(side="left")

        box = tk.Frame(res.body, bg=theme.CARD)
        box.pack(fill="both", expand=True, padx=14, pady=(0, 14))
        self.text = tk.Text(
            box, wrap="none", height=14, relief="flat", borderwidth=1,
            highlightthickness=1, highlightbackground=theme.BORDER, highlightcolor=theme.BORDER,
            background="#fbfcfd", foreground=theme.TEXT, insertbackground=theme.TEXT,
            font=(theme.MONO, 10), padx=10, pady=8, spacing1=2, spacing3=2,
        )
        vs = ttk.Scrollbar(box, orient="vertical", command=self.text.yview,
                           style="Card.Slim.Vertical.TScrollbar")
        self.text.configure(yscrollcommand=vs.set)
        self.text.grid(row=0, column=0, sticky="nsew")
        vs.grid(row=0, column=1, sticky="ns")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)

        self.text.tag_configure("dim", foreground=theme.MUTED)
        self.text.tag_configure("ok", foreground=theme.OK)
        self.text.tag_configure("bad", foreground=theme.DANGER)
        self.text.tag_configure("head", foreground=theme.ACCENT, font=(theme.MONO, 10, "bold"))

        self._log("就绪。填好主机与端口后点「开始测试」。", "dim")

    # ------------------------------------------------------------ 输出
    def _log(self, line: str, tag: str = "") -> None:
        self.text.insert("end", line + "\n", tag)
        self.text.see("end")

    def _clear(self) -> None:
        self.text.delete("1.0", "end")

    # ------------------------------------------------------------ 测试
    def _on_test(self) -> None:
        host = self.host.get().strip()
        if not host:
            self.warn("请填写主机名或 IP。")
            return
        try:
            port = sysinfo.parse_ports(self.port.get())[0]
            timeout = float(self.timeout.get())
            count = max(1, min(50, int(self.count.get())))
        except (IndexError, ValueError):
            self.warn("端口 / 超时 / 次数填写有误。")
            return

        proto = self.proto.get()
        self.stop_event.clear()
        self.status(f"测试 {host}:{port} ({proto}) …")
        self._log(f"\n=== {host}:{port} {proto} × {count} ===", "head")

        def task(progress=None, should_stop=None):
            samples: list[float] = []
            okc = 0
            for i in range(count):
                if should_stop and should_stop():
                    break
                if proto == "TCP":
                    ok, ms, err = sysinfo.tcp_ping(host, port, timeout)
                else:
                    ok, ms, err = sysinfo.udp_probe(host, port, timeout)
                samples.append(ms)
                okc += 1 if ok else 0
                if progress:
                    progress(done=i + 1, total=count, current=f"{ms:.1f} ms")
            return okc, samples, proto

        self.runner.run(task, on_done=self._after_test, on_progress=self.progress,
                        on_error=self._on_err, stop_event=self.stop_event)

    def _after_test(self, payload) -> None:
        okc, samples, proto = payload
        n = len(samples)
        if not n:
            self._log("已取消。", "dim")
            return
        avg = statistics.fmean(samples)
        line = (
            f"成功 {okc}/{n} · 丢包 {(1 - okc / n) * 100:.0f}% · "
            f"最快 {min(samples):.1f} / 平均 {avg:.1f} / 最慢 {max(samples):.1f} ms"
        )
        self._log(line, "ok" if okc == n else "bad")
        if proto == "UDP":
            self._log("（UDP 无响应属正常现象，不能据此判断不通）", "dim")
        self.summary.configure(text=line)
        self.status(line)

    def _on_resolve(self) -> None:
        host = self.host.get().strip()
        if not host:
            return
        ips, ms, err = sysinfo.resolve(host)
        if err:
            self._log(f"解析失败：{err}", "bad")
        else:
            self._log(f"解析 {host} → {', '.join(ips)}（{ms:.1f} ms）", "ok")

    def _on_scan(self) -> None:
        host = self.host.get().strip()
        ports = sysinfo.parse_ports(self.port.get())
        if not host or not ports:
            self.warn("请填写主机与端口（支持 80,443 或 1-1024）。")
            return
        if len(ports) > 2000:
            if not self.confirm("端口较多", f"将扫描 {len(ports)} 个端口，可能耗时较久。继续？"):
                return
        try:
            timeout = float(self.timeout.get())
        except ValueError:
            timeout = 1.0

        self.stop_event.clear()
        self._log(f"\n=== 端口扫描 {host} · {len(ports)} 个 ===", "head")
        self.runner.run(
            lambda progress=None, should_stop=None: sysinfo.port_scan(
                host, ports, timeout=timeout, on_progress=progress, should_stop=should_stop
            ),
            on_done=self._after_scan,
            on_progress=self.progress,
            on_error=self._on_err,
            stop_event=self.stop_event,
        )

    def _after_scan(self, rows) -> None:
        open_ports = [r for r in rows if r[1]]
        for port, ok, ms, err in rows:
            if ok:
                self._log(f"  {port:>5}  开放   {ms:.1f} ms", "ok")
        self._log(f"开放 {len(open_ports)} / {len(rows)}", "dim")
        self.status(f"扫描完成：开放 {len(open_ports)} 个")

    def _on_err(self, exc: BaseException) -> None:
        self._log(f"错误：{type(exc).__name__}: {exc}", "bad")
        self.status("测试失败")
