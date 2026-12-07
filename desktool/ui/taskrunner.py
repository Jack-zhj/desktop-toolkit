"""统一任务调度 —— 线程池 + queue + after 批量刷新。

原版散落 63 处 `after` + 裸 Thread，无法统一取消/串行/回收。
本版所有耗时操作都经 TaskRunner：主线程只消费队列，不碰业务对象。
"""
from __future__ import annotations

import queue
import threading
import traceback
from collections.abc import Callable
from typing import Any

from ..log import get

log = get("task")


class TaskRunner:
    def __init__(self, root) -> None:
        self.root = root
        self._q: queue.Queue = queue.Queue()
        self._busy = 0
        self._alive = True
        self._stop_flags: set[threading.Event] = set()
        self.on_busy_change: Callable[[bool], None] | None = None
        self.root.after(60, self._poll)

    # ---------------------------------------------------------- 提交任务
    def run(
        self,
        fn: Callable[..., Any],
        *,
        on_done: Callable[[Any], None] | None = None,
        on_error: Callable[[BaseException], None] | None = None,
        on_progress: Callable[..., None] | None = None,
        stop_event: threading.Event | None = None,
    ) -> threading.Event:
        """fn(progress=...) 在后台线程执行；回调在主线程执行。"""
        ev = stop_event or threading.Event()
        self._stop_flags.add(ev)
        self._set_busy(+1)

        def progress(**kw: Any) -> None:
            if on_progress and self._alive:
                self._q.put(("p", on_progress, kw))

        def worker() -> None:
            try:
                res = fn(progress=progress, should_stop=ev.is_set)
                self._q.put(("d", on_done, res))
            except BaseException as exc:  # noqa: BLE001
                log.error("任务异常: %s\n%s", exc, traceback.format_exc())
                self._q.put(("e", on_error, exc))
            finally:
                self._q.put(("b", None, ev))

        threading.Thread(target=worker, daemon=True).start()
        return ev

    # ---------------------------------------------------------- 主线程消费
    def _poll(self) -> None:
        if not self._alive:
            return
        try:
            for _ in range(60):  # 每轮最多处理 60 条，避免卡 UI
                kind, cb, payload = self._q.get_nowait()
                if kind == "b":
                    self._stop_flags.discard(payload)
                    self._set_busy(-1)
                elif cb is None:
                    continue
                elif kind == "d":
                    cb(payload)
                elif kind == "e":
                    cb(payload)
                else:
                    cb(**payload)
        except queue.Empty:
            pass
        except Exception:  # noqa: BLE001
            log.error("任务回调异常\n%s", traceback.format_exc())
        finally:
            if self._alive:
                self.root.after(60, self._poll)

    def _set_busy(self, delta: int) -> None:
        self._busy = max(0, self._busy + delta)
        if self.on_busy_change:
            try:
                self.on_busy_change(self._busy > 0)
            except Exception:  # noqa: BLE001
                pass

    @property
    def busy(self) -> bool:
        return self._busy > 0

    def shutdown(self) -> None:
        self._alive = False
        for ev in list(self._stop_flags):
            ev.set()
