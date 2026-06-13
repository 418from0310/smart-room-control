"""传感器趋势环形缓冲 — 供 main_log Web 折线图使用。"""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime
from typing import Any


class SensorTrendBuffer:
    """按固定间隔记录温度 / 光照，保留最近 5 分钟采样点。"""

    WINDOW_MINUTES = 5

    def __init__(self, *, interval_sec: float = 5.0):
        self.interval_sec = interval_sec
        points = int(self.WINDOW_MINUTES * 60 / interval_sec)
        self.maxlen = max(1, points)
        self._lock = threading.Lock()
        self._labels: deque[str] = deque(maxlen=self.maxlen)
        self._temperature: deque[float | None] = deque(maxlen=self.maxlen)
        self._lux: deque[float | None] = deque(maxlen=self.maxlen)
        self._last_record_at = 0.0

    def maybe_record(self, state: dict[str, Any]) -> bool:
        """距上次采样超过 interval_sec 时写入一条记录。"""
        now = time.time()
        if now - self._last_record_at < self.interval_sec:
            return False

        temp = state.get("temperature")
        lux = state.get("lux")
        label = datetime.now().strftime("%H:%M:%S")

        with self._lock:
            self._labels.append(label)
            self._temperature.append(float(temp) if temp is not None else None)
            self._lux.append(float(lux) if lux is not None else None)
            self._last_record_at = now
        return True

    def snapshot(self, *, dark_threshold: float = 150.0) -> dict[str, Any]:
        with self._lock:
            return {
                "labels": list(self._labels),
                "temperature": list(self._temperature),
                "lux": list(self._lux),
                "interval_sec": self.interval_sec,
                "window_minutes": self.WINDOW_MINUTES,
                "count": len(self._labels),
                "dark_threshold": dark_threshold,
            }

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._labels)
